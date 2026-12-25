"""정기보고서의 재무 자료. 그날까지 공시된 값만 그날의 값으로 쓴다.

OpenDART의 주요 계정은 회사와 기간을 물으면 '지금' 값을 준다. 뒤에 정정된 보고서면 고친 값이 온다.
그래서 정정 공시가 있던 보고서는 정정한 날부터만 쓴다. 처음 값을 모르는 동안은 비워 둔다.
"""

import logging
import re
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .config import KST
from .http import ApiError
from .jobs import Collector, QualityError
from .parse import payload_hash, to_date, to_num
from .universe import is_common_by_rule

log = logging.getLogger("stockdash")

MONTHS = {"11013": 3, "11012": 6, "11014": 9, "11011": 12}       # 보고서 → 사업연도의 몇 달째까지인지. 1분기, 반기, 3분기, 사업보고서
ACCOUNTS = {"매출액": "sales", "영업이익": "op", "당기순이익": "net", "자산총계": "assets", "부채총계": "debt", "자본총계": "equity"}
FLOWS = ("sales", "op", "net")                                   # 기간 동안 쌓이는 금액. 나머지는 그날의 잔액이다
COLS = ("symbol", "corp_code", "year", "code", "fs", "rcept_no", "rcept_dt", *(k for f in FLOWS for k in (f, f"{f}_was")), "assets", "debt", "equity")
BATCH = 50                     # 한 번에 묻는 회사 수
FIRST = (2018, "11011")        # 2020년 1월에 최근 4분기 합을 내려면 2018년 사업보고서부터 있어야 한다
LOOK_BACK = timedelta(days=14)
STALE = 200                    # 공시한 지 이만큼(달력 날짜) 지나면 새 보고서가 빠진 것으로 보고 쓰지 않는다
REPORT = r"(사업|반기|분기)보고서 \((\d{4})\.(\d{2})\)"
METRICS = ("sales_g", "op_g", "op_state", "margin", "debt", "roe", "net4", "equity")


# ───────────── 응답 읽기 ─────────────
def parse(raw: list[dict], symbols: dict[str, str]) -> list[dict]:
    """회사마다 한 줄. 연결 재무제표가 있으면 그것을, 없으면 별도를 쓴다."""
    by: dict[tuple, dict] = defaultdict(dict)
    for r in raw:
        key = next((v for k, v in ACCOUNTS.items() if re.sub(r"\s", "", r["account_nm"]).startswith(k)), None)
        if key and r["fs_div"] in ("CFS", "OFS") and r["corp_code"] in symbols:
            by[r["corp_code"], r["fs_div"], r["rcept_no"]].setdefault(key, r)
    out: dict[str, dict] = {}
    for (corp, fs, no), cell in sorted(by.items(), key=lambda x: (x[0][0], x[0][1] != "CFS")):
        if corp in out or "assets" not in cell:
            continue
        any_ = cell["assets"]
        code, row = any_["reprt_code"], {"symbol": symbols[corp], "corp_code": corp, "year": int(any_["bsns_year"]), "code": any_["reprt_code"],
                                         "fs": fs, "rcept_no": no, "rcept_dt": to_date(no)}
        for k in FLOWS:
            row[k], row[f"{k}_was"] = (_since_january(cell.get(k), p, code) for p in ("thstrm", "frmtrm"))
        for k in ("assets", "debt", "equity"):
            row[k] = to_num(cell[k]["thstrm_amount"]) if k in cell else None
        row["quarter"] = to_num(cell["sales"]["thstrm_amount"]) if "sales" in cell else None
        out[corp] = row
    return list(out.values())


def _since_january(cell: dict | None, term: str, code: str):
    """사업연도 처음부터의 누적. 반기와 3분기 보고서의 amount는 석 달 치라, 누적 칸이 비어 있으면 모르는 값으로 둔다."""
    if cell is None:
        return None
    total = to_num(cell.get(f"{term}_add_amount"))
    return total if total is not None or code in ("11012", "11014") else to_num(cell[f"{term}_amount"])


def check(rows: list[dict]) -> None:
    """칸의 뜻을 잘못 읽었으면 저장하지 않는다. 자산 = 부채 + 자본이고, 누적 매출은 석 달 치보다 작을 수 없다."""
    full = [r for r in rows if r["assets"] and r["debt"] is not None and r["equity"] is not None]
    off = sum(abs(r["debt"] + r["equity"] - r["assets"]) > abs(r["assets"]) / 100 for r in full)
    half = [r for r in rows if r["code"] in ("11012", "11014") and r["sales"] and r["quarter"]]
    short = sum(r["sales"] < r["quarter"] for r in half)
    if rows and len(full) < len(rows) * 0.5 or off > max(1, len(full) * 0.1):
        raise QualityError(f"재무 자료 {len(rows)}개 가운데 자산이 부채와 자본의 합과 다른 것이 {off}개입니다")
    if short > max(1, len(half) * 0.1):
        raise QualityError(f"누적 매출이 석 달 치보다 작은 회사가 {len(half)}개 중 {short}개입니다. 칸의 뜻이 바뀌었을 수 있습니다")


def save(conn, rows: list[dict]) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(f"INSERT INTO fin_report ({', '.join(COLS)}, payload_hash) VALUES ({', '.join(['%s'] * (len(COLS) + 1))}) ON CONFLICT DO NOTHING",
                        [(*(r[c] for c in COLS), payload_hash({c: r[c] for c in COLS})) for r in rows])
        return cur.rowcount if rows else 0


# ───────────── 받기 ─────────────
def asks(report_nm: str) -> list[tuple[int, str]]:
    """공시 이름으로 짐작한 (사업연도, 보고서). 12월에 끝나지 않는 회사는 사업연도를 이름만으로 모르므로 앞뒤를 함께 묻는다."""
    m = re.search(REPORT, report_nm)
    if not m:
        return []
    kind, year, month = m[1], int(m[2]), int(m[3])
    codes = {"사업": ["11011"], "반기": ["11012"], "분기": ["11013", "11014"]}[kind]
    usual = [c for c in codes if MONTHS[c] == month]
    return [(year, usual[0])] if usual else [(y, c) for y in (year, year - 1) for c in codes]


def daily(c: Collector) -> dict:
    """최근에 나온 정기보고서 가운데 아직 받지 못한 것. 자료가 하루 이틀 늦게 올라와도 다시 묻는다."""
    left = c.conn.execute(
        "SELECT symbol, corp_code, report_nm FROM disclosure d WHERE report_nm ~ %s AND rcept_dt >= %s AND right(symbol, 1) = '0' "
        "AND NOT EXISTS (SELECT 1 FROM fin_report f WHERE f.rcept_no = d.rcept_no)", (REPORT, c.today - LOOK_BACK)).fetchall()
    want: dict[tuple[int, str], dict[str, str]] = defaultdict(dict)
    for r in left:
        for key in asks(r["report_nm"]):
            want[key][r["corp_code"]] = r["symbol"]
    saved = sum(_fetch(c, *key, corps) for key, corps in sorted(want.items()))
    return {"asked": len({r["symbol"] for r in left}), "saved": saved}


def probe(dart, year: int) -> dict:
    """응답의 칸을 실제로 한 번 확인한다. 매출이 1년 동안 쌓이는 모양인지까지 본다."""
    got = {}
    for code, months in MONTHS.items():
        rows = parse(dart.accounts(["00126380"], year, code), {"00126380": "005930"})
        check(rows)
        if not rows or None in (rows[0]["sales"], rows[0]["sales_was"], rows[0]["equity"]):
            raise ApiError("FIELDS", f"{year}년 {months}개월 보고서에서 누적 매출이나 자본을 읽지 못했습니다")
        got[months] = rows[0]
    if not all(0.7 < got[m]["sales"] / got[3]["sales"] / (m // 3) < 1.5 for m in (6, 9, 12)):
        raise ApiError("FIELDS", "매출이 사업연도 처음부터 쌓인 금액이 아닌 것으로 보입니다")
    return got


def _fetch(c: Collector, year: int, code: str, corps: dict[str, str]) -> int:
    ids, rows = sorted(corps), []
    for i in range(0, len(ids), BATCH):
        rows += parse(c.dart.accounts(ids[i:i + BATCH], year, code), corps)
    check(rows)
    return save(c.conn, rows)


def fill(c: Collector) -> bool:
    """2018년 사업보고서부터 어제까지 끝난 기간 모두. 상장폐지된 회사도 고유번호를 알면 받는다. 끊기면 남은 기간부터 이어 간다.

    아직 내지 않은 보고서는 비어 있고, 그 뒤에 나오는 것은 daily()가 받는다.
    """
    todo = [(y, k) for y in range(FIRST[0], c.today.year + 1) for k in MONTHS
            if (y, MONTHS[k]) >= (FIRST[0], MONTHS[FIRST[1]]) and _ended(y, k) < c.today]
    todo = [x for x in todo if not c.done(f"history_fin_{x[1]}", _ended(*x))]
    if not todo:
        return True
    corps: dict[str, str] = {}

    def who() -> dict:
        names = {r["symbol"]: r["name"] or "" for r in c.conn.execute("SELECT symbol, max(name) AS name FROM price_raw WHERE source = 'DATA_GO_KR' GROUP BY symbol")}
        known = {r["symbol"]: r["corp_code"] for r in c.conn.execute("SELECT DISTINCT ON (symbol) symbol, corp_code FROM disclosure ORDER BY symbol, rcept_dt DESC")}
        want = [s for s, n in names.items() if is_common_by_rule(s, n)]
        more = c.dart.corp_codes()
        corps.update({(known.get(s) or more[s]): s for s in want if s in known or s in more})
        if want and not corps:
            raise QualityError(f"종목 {len(want)}개 가운데 회사 고유번호를 찾은 것이 없습니다")
        return {"companies": len(corps), "unknown": len(want) - len(corps)}

    if not c.run("history_fin_corps", c.today, who):
        return False
    ok = [c.run(f"history_fin_{k}", _ended(y, k), lambda y=y, k=k: {"saved": _fetch(c, y, k, corps)}) for y, k in todo]
    return all(ok)


def _ended(year: int, code: str) -> date:
    """12월에 끝나는 회사를 기준으로 한 기간의 끝"""
    return date(year, MONTHS[code], 31 if MONTHS[code] in (3, 12) else 30)


# ───────────── 그날 알 수 있던 값 ─────────────
def known(conn) -> list[dict]:
    """보고서마다 알 수 있게 된 날(on)을 붙인다. 그 뒤에 정정됐으면 우리가 가진 것은 고친 값이므로 정정한 날이다."""
    filed: dict[tuple[str, str], list[date]] = defaultdict(list)
    base: dict[str, tuple[str, str]] = {}
    for r in conn.execute("SELECT rcept_no, symbol, report_nm, rcept_dt FROM disclosure WHERE report_nm ~ %s", (REPORT,)):
        key = base[r["rcept_no"]] = r["symbol"], re.search(REPORT, r["report_nm"])[0]
        filed[key].append(r["rcept_dt"])
    rows, seen = conn.execute("SELECT * FROM fin_report ORDER BY symbol, year, code, id").fetchall(), set()
    for r in rows:
        got = r["received_at"].astimezone(KST).date()
        r["on"] = max([r["rcept_dt"], *(d for d in filed.get(base.get(r["rcept_no"]), []) if d <= got)])
        if r["rcept_no"] in seen:             # 같은 보고서의 값이 전에 받은 것과 다르다. 언제 바뀌었는지 모르므로 새로 받은 날부터 쓴다
            r["on"] = max(r["on"], got)
        seen.add(r["rcept_no"])
    return rows


def measure(row: dict, last_year: dict | None) -> tuple[float, ...]:
    """METRICS 순서. 분모가 0이거나 음수라 뜻이 없는 비율은 비운다."""
    v = {k: None if row[k] is None else float(row[k]) for k in (*FLOWS, *(f"{f}_was" for f in FLOWS), "assets", "debt", "equity")}
    nan = float("nan")
    ratio = lambda a, b: a / b if a is not None and b is not None and b > 0 else nan
    four = {}
    for k in FLOWS:                           # 최근 4분기 합 = 지난 사업연도 + 올해 누적 − 전년 같은 기간의 누적
        if row["code"] == "11011":
            four[k] = v[k]
        else:
            y = last_year[k] if last_year and last_year["fs"] == row["fs"] else None
            four[k] = None if None in (y, v[k], v[f"{k}_was"]) else float(y) + v[k] - v[f"{k}_was"]
    # screen/fields.py의 STATES 순서: 흑자 지속, 흑자 전환, 적자 전환, 적자 지속
    state = nan if v["op"] is None or v["op_was"] is None else float((0 if v["op_was"] > 0 else 1) if v["op"] > 0 else 2 if v["op_was"] > 0 else 3)
    return (ratio(v["sales"], v["sales_was"]) - 1, ratio(v["op"], v["op_was"]) - 1, state, ratio(four["op"], four["sales"]), ratio(v["debt"], v["equity"]),
            ratio(four["net"], v["equity"]), nan if four["net"] is None else four["net"], nan if v["equity"] is None else v["equity"])


def as_of(rows: list[dict], days: pd.DatetimeIndex, symbols: np.ndarray) -> dict[str, np.ndarray]:
    """(거래일 × 종목). 공시한 날의 저녁에는 아직 자료가 없을 수 있어 다음 거래일부터 쓴다."""
    out = {k: np.full((len(days), len(symbols)), np.nan, dtype=np.float32) for k in METRICS}
    where = {str(s): i for i, s in enumerate(symbols)}
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["symbol"]].append(r)
    for symbol, mine in by.items():
        if symbol not in where:
            continue
        mine.sort(key=lambda r: (r["on"], r["year"], MONTHS[r["code"]], r["id"]))
        have: dict[tuple[int, int], dict] = {}
        for n, r in enumerate(mine):
            have[r["year"], MONTHS[r["code"]]] = r
            year, month = max(have)
            a = days.searchsorted(pd.Timestamp(r["on"]), side="right")
            b = days.searchsorted(pd.Timestamp(mine[n + 1]["on"]), side="right") if n + 1 < len(mine) else len(days)
            now = have[year, month]
            b = min(b, days.searchsorted(pd.Timestamp(now["on"] + timedelta(days=STALE)), side="right"))
            if a < b:
                for k, v in zip(METRICS, measure(now, have.get((year - 1, 12))), strict=True):
                    out[k][a:b, where[symbol]] = v
    return out


def leaks(conn, days: pd.DatetimeIndex, symbols: np.ndarray, t: int) -> list[str]:
    """t번째 날 뒤에 알려진 보고서를 지우고 다시 계산해 달라진 것의 이름"""
    rows = known(conn)
    full, cut = as_of(rows, days, symbols), as_of([r for r in rows if r["on"] <= days[t].date()], days[:t + 1], symbols)
    return [k for k in METRICS if not np.array_equal(full[k][:t + 1], cut[k], equal_nan=True)]
