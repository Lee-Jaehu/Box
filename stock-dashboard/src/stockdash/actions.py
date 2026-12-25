"""권리 변동. 가격에서 찾은 조정계수를 예탁원 일정과 맞춰 본다."""

from datetime import date, timedelta

import pandas as pd
from psycopg.types.json import Jsonb

from . import cal
from .parse import to_date, to_num
from .prices import with_factors

TOLERANCE = 0.01      # 기준가를 호가 단위로 맞추면서 생기는 차이
MATCH_DAYS = 5        # 정지 뒤 재개가 예정일보다 며칠 늦을 수 있다
DATE_FIELD = {"RIGHTS": "right_dt", "BONUS": "right_dt", "SPLIT": "list_dt", "CAP_REDUCTION": "list_dt",
              "MERGER": "list_dt"}


def schedule_rows(conn, kind: str, raw: list[dict]) -> list[dict]:
    out = []
    for r in raw:
        if kind == "STOCK_DIV":
            if not (to_num(r.get("stk_divi_rate")) or 0) > 0:
                continue  # 현금배당은 기준가를 바꾸지 않는다. dividend_rows가 따로 모은다
            ex = _dividend_ex_date(conn, to_date(r.get("record_date")))
        else:
            ex = to_date(r.get(DATE_FIELD[kind]))
        out.append({"symbol": r["sht_cd"].strip(), "kind": kind, "ex_date": ex, "payload": r})
    return out


def dividend_rows(conn, raw: list[dict]) -> list[dict]:
    """현금배당 일정. 아침 요약에만 쓴다. 금액이 0으로 오면 아직 정하지 않은 것으로 본다."""
    out = []
    for r in raw:
        record, amount = to_date(r.get("record_date")), to_num(r.get("per_sto_divi_amt"))
        if record is None or (to_num(r.get("stk_divi_rate")) or 0) > 0 and not amount:
            continue
        out.append({"symbol": r["sht_cd"].strip(), "record_date": record, "ex_date": _dividend_ex_date(conn, record),
                    "pay_date": to_date(r.get("divi_pay_dt")), "amount": amount if amount and amount > 0 else None, "payload": r})
    return out


def _dividend_ex_date(conn, record: date | None) -> date | None:
    """기준일까지 결제가 끝나야 하므로, 기준일 이전 마지막 거래일의 바로 앞 거래일이 배당락일이다."""
    if record is None:
        return None
    try:
        last = record if cal.get(conn, record)["is_open"] else cal.prev_open(conn, record)
        return cal.prev_open(conn, last)
    except cal.CalendarGap:
        return None


def expected_factors(kind: str, p: dict, prev_close: float, shares_ratio: float | None) -> list[float]:
    """일정으로 계산한 조정계수 후보. 비율의 단위(배수인지 %인지)가 확인되지 않아 둘 다 만든다.

    두 단위의 결과는 서로 크게 달라서 가격과 1% 안에서 맞는 쪽은 하나뿐이다.
    """
    def num(key):
        return float(to_num(p.get(key)) or 0)

    if kind == "BONUS" and (r := num("fix_rate")) > 0:
        return [1 / (1 + r), 1 / (1 + r / 100)]
    if kind == "STOCK_DIV" and (r := num("stk_divi_rate")) > 0:
        return [1 / (1 + r / 100)]
    if kind == "RIGHTS" and (r := num("fix_rate")) > 0 and (price := num("fix_price")) > 0:
        return [(prev_close + price * x) / (1 + x) / prev_close for x in (r, r / 100)]
    if kind == "SPLIT" and num("inter_bf_face_amt") > 0 and num("inter_af_face_amt") > 0:
        return [num("inter_af_face_amt") / num("inter_bf_face_amt")]
    if kind == "CAP_REDUCTION" and shares_ratio:
        return [shares_ratio]  # 감자 비율의 뜻이 확인되지 않아 상장주식수의 변화로 본다
    return []                  # 합병·분할은 계산하지 않는다. 사람이 확인한다


def detect(conn, prices: pd.DataFrame, since: date | None = None) -> dict:
    """조정계수가 1이 아닌 날을 DETECTED로 넣고, 일정과 맞으면 CONFIRMED를 더한다."""
    df = with_factors(prices)
    df["shares_ratio"] = df.groupby("symbol")["shares"].shift() / df["shares"]
    hits = df[(df["base"] - df["prev_close"]).abs() > 1e-9]
    if since:
        hits = hits[hits["trade_date"] >= pd.Timestamp(since)]
    # 권리락 표시가 있는데 가격에는 흔적이 없으면 전일 대비의 뜻이 다르다는 신호다
    odd = df[df["ex_code"].isin(["01", "04", "06"]) & (df["factor"] == 1) & df["prev_close"].notna()]
    n = {"detected": 0, "confirmed": 0, "waiting": [], "odd": odd["symbol"].tolist()}
    with conn.transaction():
        for h in hits.itertuples():
            day, factor = h.trade_date.date(), round(h.factor, 10)
            now = conn.execute("SELECT status, factor::float8 AS factor FROM corp_action_now "
                               "WHERE symbol = %s AND ex_date = %s", (h.symbol, day)).fetchone()
            same = now and abs(now["factor"] - factor) < 1e-9
            if same and now["status"] != "DETECTED":
                continue
            fact = {"prev_close": h.prev_close, "close": h.close, "diff": h.diff, "price_source": h.source}
            if not same:
                _add(conn, h.symbol, "UNKNOWN", day, factor, "DETECTED", "PRICE", fact)
                n["detected"] += 1
            ratio = None if pd.isna(h.shares_ratio) else h.shares_ratio
            if match := _match(conn, h.symbol, day, factor, h.prev_close, ratio):
                sid, kind, expected = match
                _add(conn, h.symbol, kind, day, factor, "CONFIRMED", "KSD",
                     {**fact, "schedule_id": sid, "expected": expected})
                n["confirmed"] += 1
            else:
                n["waiting"].append(f"{h.symbol} {day}")
    return n


def _match(conn, symbol, day, factor, prev_close, shares_ratio):
    rows = conn.execute("SELECT id, kind, payload FROM corp_schedule WHERE symbol = %s AND ex_date BETWEEN %s AND %s "
                        "ORDER BY id DESC", (symbol, day - timedelta(days=MATCH_DAYS), day)).fetchall()
    for r in rows:
        for e in expected_factors(r["kind"], r["payload"], prev_close, shares_ratio):
            if abs(e / factor - 1) <= TOLERANCE:
                return r["id"], r["kind"], e
    return None


def _add(conn, symbol, kind, day, factor, status, source, payload):
    conn.execute("INSERT INTO corp_action (symbol, kind, ex_date, factor, status, source, payload) "
                 "VALUES (%s,%s,%s,%s,%s,%s,%s)", (symbol, kind, day, factor, status, source, Jsonb(payload)))


def decide(conn, symbol: str, day: date, status: str, note: str) -> None:
    """합병·분할처럼 자동으로 맞춰 볼 수 없는 것을 사람이 확인한다."""
    now = conn.execute("SELECT * FROM corp_action_now WHERE symbol = %s AND ex_date = %s", (symbol, day)).fetchone()
    if not now:
        raise ValueError(f"{symbol} {day}에 찾은 권리 변동이 없습니다")
    if not note.strip():
        raise ValueError("확인한 근거를 적어야 합니다")
    _add(conn, symbol, now["kind"], day, now["factor"], status, "USER", {"note": note})
