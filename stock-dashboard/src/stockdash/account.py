"""증권사 잔고를 읽어 저장하고, 날마다의 기록으로 수익률을 계산한다."""

from datetime import date, datetime

from psycopg.types.json import Jsonb

from . import cal
from .http import ApiError
from .parse import to_int, to_num


def _won(row: dict, key: str) -> int:
    n = to_int(row.get(key))
    if n is None:
        raise ApiError("BALANCE_FORMAT", f"잔고 응답에 {key} 값이 없습니다")
    return n


def parse(raw: dict) -> dict:
    """화면과 저장에 쓰는 모양. 필요한 값이 없으면 0으로 채우지 않고 멈춘다."""
    holdings = []
    for r in raw["holdings"]:
        qty = _won(r, "hldg_qty")
        if qty == 0:
            continue  # 오늘 다 판 종목은 수량 0으로 며칠 더 온다
        holdings.append({
            "symbol": r["pdno"].strip(), "name": r["prdt_name"].strip(), "qty": qty,
            "avg": float(to_num(r.get("pchs_avg_pric")) or 0), "cost": _won(r, "pchs_amt"), "price": _won(r, "prpr"),
            "value": _won(r, "evlu_amt"), "pnl": _won(r, "evlu_pfls_amt"), "bought_today": _won(r, "thdt_buyqty"),
        })
    s = raw["summary"]
    return {
        "holdings": holdings, "total": _won(s, "tot_evlu_amt"), "stock": _won(s, "scts_evlu_amt"),
        "cash": _won(s, "prvs_rcdl_excc_amt"), "cost": _won(s, "pchs_amt_smtl_amt"),
        "buy_amt": _won(s, "thdt_buy_amt"), "sell_amt": _won(s, "thdt_sll_amt"),
        "cost_amt": to_int(s.get("thdt_tlex_amt")) or 0,
    }


def check(a: dict) -> list[dict]:
    """종목별로 직접 더한 값과 증권사가 준 합계를 1원까지 견준다."""
    pairs = [
        ("주식 평가 합계", sum(h["qty"] * h["price"] for h in a["holdings"]), a["stock"]),
        ("매입 합계", sum(h["cost"] for h in a["holdings"]), a["cost"]),
        ("주식 + 현금", a["stock"] + a["cash"], a["total"]),
    ]
    return [{"item": n, "mine": m, "broker": b, "diff": m - b} for n, m, b in pairs]


def save_now(conn, a: dict, at: datetime) -> None:
    conn.execute("INSERT INTO account_now (id, at, body) VALUES (1, %s, %s) "
                 "ON CONFLICT (id) DO UPDATE SET at = EXCLUDED.at, body = EXCLUDED.body", (at, Jsonb(a)))


def save_day(conn, day: date, a: dict, at: datetime) -> None:
    conn.execute(
        "INSERT INTO account_daily (trade_date, total, stock, cash, buy_amt, sell_amt, cost_amt, body, at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (trade_date) DO UPDATE SET total = EXCLUDED.total, "
        "stock = EXCLUDED.stock, cash = EXCLUDED.cash, buy_amt = EXCLUDED.buy_amt, sell_amt = EXCLUDED.sell_amt, "
        "cost_amt = EXCLUDED.cost_amt, body = EXCLUDED.body, at = EXCLUDED.at",
        (day, a["total"], a["stock"], a["cash"], a["buy_amt"], a["sell_amt"], a["cost_amt"], Jsonb(a), at))
    for c in check(a):
        conn.execute("INSERT INTO recon_result (item, mine, broker, at) VALUES (%s, %s, %s, %s)",
                     (f"{day} {c['item']}", c["mine"], c["broker"], at))


def load_now(conn) -> dict | None:
    return conn.execute("SELECT at, body FROM account_now").fetchone()


def add_flow(conn, day: date, kind: str, amount: int, note: str) -> None:
    if amount <= 0:
        raise ValueError("금액은 0보다 커야 합니다. 출금도 양수로 적습니다")
    conn.execute("INSERT INTO cash_flow (flow_date, kind, amount, note) VALUES (%s, %s, %s, %s)",
                 (day, kind, -amount if kind == "WITHDRAW" else amount, note))


def series(conn) -> list[dict]:
    """날마다의 총평가금액과 수익률. 입출금은 수익에서 뺀다.

    매매로 설명되지 않는 현금 변화가 있으면 unexplained에 금액을 넣고 그날 수익률을 비운다.
    입금을 수익으로 잘못 보여주지 않기 위해서다.
    """
    days = conn.execute("SELECT trade_date, total, stock, cash, buy_amt, sell_amt, cost_amt FROM account_daily "
                        "ORDER BY trade_date").fetchall()
    flows = conn.execute("SELECT flow_date, kind, amount FROM cash_flow").fetchall()
    index = {r["trade_date"]: float(r["close"]) for r in conn.execute(
        "SELECT DISTINCT ON (trade_date) trade_date, close FROM index_raw WHERE index_code = 'KOSPI' "
        "ORDER BY trade_date, revision DESC")}
    out = []
    for prev, d in zip([None, *days], days, strict=False):
        row = {"date": d["trade_date"], "total": d["total"], "flow": 0, "ret": None, "kospi": None, "unexplained": 0}
        if prev:
            between = [f for f in flows if prev["trade_date"] < f["flow_date"] <= d["trade_date"]]
            row["flow"] = sum(f["amount"] for f in between if f["kind"] in ("DEPOSIT", "WITHDRAW"))
            if _adjacent(conn, prev["trade_date"], d["trade_date"]):
                traded = d["sell_amt"] - d["buy_amt"] - d["cost_amt"]
                gap = d["cash"] - prev["cash"] - traded - sum(f["amount"] for f in between)
                # 수수료와 세금은 다음 날 확정되므로 그만큼의 차이는 넘어간다
                if abs(gap) > 1000 + 0.005 * (d["buy_amt"] + d["sell_amt"]):
                    row["unexplained"] = gap
            if not row["unexplained"] and prev["total"] > 0:
                row["ret"] = (d["total"] - row["flow"]) / prev["total"] - 1
            if (a := index.get(prev["trade_date"])) and (b := index.get(d["trade_date"])):
                row["kospi"] = b / a - 1
        out.append(row)
    return out


def _adjacent(conn, a: date, b: date) -> bool:
    try:
        return cal.next_open(conn, a) == b
    except cal.CalendarGap:
        return False


def chain(rets: list[float | None]) -> float | None:
    """하루 수익률을 이어 붙인다. 하나라도 비면 모른다고 답한다."""
    total = 1.0
    for r in rets:
        if r is None:
            return None
        total *= 1 + r
    return total - 1


def weekly(days: list[dict], count: int = 8) -> list[dict]:
    weeks: dict[tuple, list[dict]] = {}
    for d in days[1:]:  # 첫날은 견줄 어제가 없다
        weeks.setdefault(d["date"].isocalendar()[:2], []).append(d)
    return [{"from": w[0]["date"], "to": w[-1]["date"], "mine": chain([d["ret"] for d in w]),
             "kospi": chain([d["kospi"] for d in w])} for w in list(weeks.values())[-count:]]
