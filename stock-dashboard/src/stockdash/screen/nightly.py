"""밤마다 조건 자료를 새로 만들고, 저장한 조건에 그날 걸린 종목을 적는다."""

from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from .. import cal, fin
from ..brain import data
from ..collect import last_finished
from ..http import LimitReached
from ..jobs import Collector
from ..model import features, panel
from . import exam, fields
from .exam import Cube

KEEP = 2                       # 화면이 앞의 묶음을 읽는 동안 새 묶음이 들어와도 되게 둘을 둔다


def run(c: Collector, again: bool = False) -> bool:
    day = last_finished(c)
    try:
        ok = c.run("fin", c.today, lambda: fin.daily(c), once=not again)
    except LimitReached:                 # 재무 자료를 못 받아도 어제까지의 것으로 만든다
        ok = False
    return c.run("screen", day, lambda: make(c.conn, day), once=not again) and ok


def inputs(conn, day: date) -> dict:
    p = panel.load(conn, day)
    names = {r["symbol"]: r["name"] for r in conn.execute(
        "SELECT DISTINCT ON (symbol) symbol, name FROM price_raw WHERE name IS NOT NULL ORDER BY symbol, trade_date DESC")}
    opens = {pd.Timestamp(r["trade_date"]): r["open"] for r in conn.execute(
        "SELECT DISTINCT ON (trade_date) trade_date, open::float8 AS open FROM index_raw WHERE index_code = 'KOSPI' ORDER BY trade_date, revision DESC") if r["open"]}
    reports = fin.known(conn)
    return {"p": p, "names": [names.get(str(s)) or str(s) for s in p.symbols], "group": data.groups_of(conn, p.symbols), "flows": data.flows(conn, p),
            "events": data.events(conn, p.days, p.symbols), "fin": fin.as_of(reports, p.days, p.symbols) if reports else {},
            "index_open": pd.Series(opens, dtype=float).reindex(p.days).to_numpy()}


def make(conn, day: date) -> dict:
    return put(conn, day, fields.build(**inputs(conn, day)))


def put(conn, day: date, made: dict) -> dict:
    """묶음을 저장하고, 저장한 조건마다 그날 걸린 종목을 적는다."""
    parts = made["parts"] | exam.market(made["parts"])
    info = made["info"] | {"parts": {k: [v.dtype.str, list(v.shape)] for k, v in parts.items()}}
    with conn.transaction():
        conn.execute("DELETE FROM screen_set WHERE as_of = %s", (day,))
        conn.execute("INSERT INTO screen_set (as_of, info) VALUES (%s, %s)", (day, Jsonb(info)))
        for k, v in parts.items():
            conn.execute("INSERT INTO screen_part (as_of, part, body) VALUES (%s, %s, %b)", (day, k, v.tobytes()))
        conn.execute("DELETE FROM screen_set WHERE as_of < (SELECT min(as_of) FROM (SELECT as_of FROM screen_set ORDER BY as_of DESC LIMIT %s) x) "
                     "AND as_of IS DISTINCT FROM (SELECT as_of FROM sim_run WHERE status = 'DONE' AND plan->>'mode' = 'verify' ORDER BY id DESC LIMIT 1)", (KEEP,))      # 마지막 검증 실험은 다시 돌려 볼 수 있게
        kept = track(conn, Cube(info, parts))
    return {"rows": len(parts["t"]), "fields": len(info["cover"]), "hits": kept}


def track(conn, c: Cube) -> int:
    """저장한 날부터 빠진 날까지 모두 채운다. 이미 적은 날은 다시 계산해 달라져도 고치지 않는다. 숨긴 조건도 계속 적는다."""
    n = 0
    for s in conn.execute("SELECT id, conds, as_of FROM screen_saved ORDER BY id").fetchall():
        have = {str(r["trade_date"]) for r in conn.execute("SELECT trade_date FROM screen_hit WHERE saved_id = %s", (s["id"],))}
        todo = [t for t, d in enumerate(c.info["days"]) if d >= str(s["as_of"]) and d not in have]
        if not todo or any(f"f:{x['f']}" not in c.parts for x in s["conds"]):       # 그 정보가 없으면 빈 목록이 아니라 모르는 날이다
            continue
        t, col = c.hits(s["conds"])
        for at in todo:
            conn.execute("INSERT INTO screen_hit (saved_id, trade_date, symbols) VALUES (%s, %s, %s)", (s["id"], c.day(at), [c.info["symbols"][i] for i in col[t == at]]))
            n += 1
    return n


# ───────────── 점검 ─────────────
def leaks(got: dict, t: int) -> list[str]:
    """t번째 날 뒤를 지우고 다시 만들어 값이 달라진 정보의 이름"""
    p, e = got["p"], got["events"]
    ok, cut_p = features.eligible(p), p.upto(t)
    cut = {k: v for k, v in fields.values(cut_p, features.eligible(cut_p), got["group"], {k: v[:t + 1] for k, v in got["flows"].items()}, e[e["day"] <= t],
                                          {k: v[:t + 1] for k, v in got["fin"].items()})}
    return [k for k, v in fields.values(p, ok, got["group"], got["flows"], e, got["fin"]) if k not in cut and np.isfinite(v[:t + 1]).any() and not k.startswith("ev_")
            or k in cut and not np.array_equal(np.asarray(v)[:t + 1], cut[k], equal_nan=True)]


def verify(conn, today: date, days: int = 20, out=print) -> bool:
    """④단계가 끝났다는 증거: 미래 자료가 섞이지 않고, 재무 칸의 뜻이 맞고, 매일 밤 새로 만들어진다."""
    head = conn.execute("SELECT as_of, info FROM screen_set ORDER BY as_of DESC LIMIT 1").fetchone()
    if head is None:
        out("조건 자료가 없습니다. `stockdash screen`을 먼저 실행하세요")
        return False
    good = True

    def line(ok: bool, text: str) -> None:
        nonlocal good
        good &= ok
        out(f"{'✓' if ok else '✗'} {text}")

    got = inputs(conn, head["as_of"])
    T = len(got["p"].days)
    at = [T // 2, T * 3 // 4, T - 6]
    bad = sorted({k for t in at for k in leaks(got, t)} | {k for t in at for k in fin.leaks(conn, got["p"].days, got["p"].symbols, t)})
    line(not bad, f"날짜 {len(at)}곳에서 뒤를 지우고 다시 계산: " + (f"값이 달라진 정보 {', '.join(bad)}" if bad else "모두 같음"))
    ok, text = accounts_ok(conn)
    line(ok, f"재무 자료: {text}")
    opened = cal.open_days(conn, head["info"]["days"][0], today)[-days - 1:-1]
    ran = {r["run_date"] for r in conn.execute("SELECT DISTINCT run_date FROM job_run WHERE job = 'screen' AND status = 'OK'")}
    miss = [d for d in opened if d not in ran]
    line(len(opened) >= days and not miss, f"최근 {len(opened)}거래일 가운데 만들지 못한 날 {len(miss)}일" + (f" ({', '.join(map(str, miss[:5]))})" if miss else ""))
    low = [f"{fields.FIELD[k].name} {v:.0%}" for k, v in head["info"]["cover"].items() if v < 0.5]
    gone = [f.name for f in fields.FIELDS if f.id not in head["info"]["cover"]]
    out(f"  값이 절반도 없는 정보: {', '.join(low) or '없음'}\n  자료가 없어 쓰지 못하는 정보: {', '.join(gone) or '없음'}")
    n = conn.execute("SELECT (SELECT count(*) FROM screen_test) AS tests, (SELECT count(*) FROM screen_saved) AS saved, "
                     "(SELECT count(*) FROM screen_saved WHERE verdict = '확인') AS sure").fetchone()
    out(f"  시험한 조건 {n['tests']}개, 저장 {n['saved']}개, 확인 {n['sure']}개")
    out("\n이 단계를 끝내도 됩니다." if good else "\n아직 끝나지 않았습니다. ✗ 표시한 것을 먼저 해결하세요.")
    return good


def accounts_ok(conn) -> tuple[bool, str]:
    """매출이 사업연도 안에서 쌓이는지로 '누적' 칸을 제대로 읽었는지 본다. 석 달 치를 잘못 읽었으면 반기가 1분기의 두 배가 되지 않는다."""
    rows = conn.execute("""
        WITH a AS (SELECT DISTINCT ON (symbol, year, code) symbol, year, code, fs, sales, sales_was FROM fin_report WHERE sales > 0 ORDER BY symbol, year, code, id DESC)
        SELECT y.code, percentile_cont(0.5) WITHIN GROUP (ORDER BY (y.sales / q.sales)::float8) AS times, count(*) AS n FROM a q JOIN a y USING (symbol, year, fs)
        WHERE q.code = '11013' AND y.code <> '11013' GROUP BY y.code""").fetchall()
    was = conn.execute("""
        WITH a AS (SELECT DISTINCT ON (symbol, year, code) symbol, year, code, fs, sales, sales_was FROM fin_report WHERE sales > 0 ORDER BY symbol, year, code, id DESC)
        SELECT count(*) AS n, count(*) FILTER (WHERE abs(b.sales_was / a.sales - 1) < 0.05) AS same FROM a JOIN a b ON b.symbol = a.symbol AND b.year = a.year + 1
          AND b.code = a.code AND b.fs = a.fs WHERE b.sales_was > 0""").fetchone()
    want = {"11012": 2, "11014": 3, "11011": 4}
    seen = {r["code"]: r["times"] for r in rows if r["n"] >= 30}
    if len(seen) < 3 or was["n"] < 30:
        return False, "견줄 만큼 받지 못했습니다. `stockdash history --fill`로 2018년부터 받으세요"
    ok = all(abs(seen[k] / v - 1) < 0.2 for k, v in want.items()) and was["same"] / was["n"] > 0.7
    return ok, ("1분기 매출 대비 " + ", ".join(f"{fin.MONTHS[k]}개월 {seen[k]:.1f}배" for k in want)
                + f", 이듬해 보고서에 적힌 전년 매출과 같은 비율 {was['same'] / was['n']:.0%}")


def shorter(got: dict, t: int) -> dict:
    """t번째 날까지만 남긴 입력. 예시 자료가 날마다 만든 것처럼 이어 갈 때 쓴다."""
    e = got["events"]
    return got | {"p": replace(got["p"].upto(t)), "flows": {k: v[:t + 1] for k, v in got["flows"].items()}, "events": e[e["day"] <= t],
                  "fin": {k: v[:t + 1] for k, v in got["fin"].items()}, "index_open": got["index_open"][:t + 1]}
