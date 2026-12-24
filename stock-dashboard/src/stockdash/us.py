"""미국 주식 잔고와 일봉. 미니스탁과 일반 해외주식 계좌를 읽기만 한다. 예측과 주문에는 쓰지 않는다."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from .config import KST
from .http import ApiError
from .parse import to_num

NEW_YORK = ZoneInfo("America/New_York")
KINDS = {"MINI": "02", "STOCK": "01"}      # 증권사의 조회구분: 미니스탁, 일반 해외주식
STALE_AFTER = timedelta(hours=12)          # 국장이 열린 동안에는 쉬므로 그보다 길게 둔다
OPEN, SETTLED = time(9, 30), time(16, 15)  # 뉴욕 시각. 정규장 시작, 종가가 정해졌다고 보는 때


def _num(row: dict, key: str) -> float:
    n = to_num(row.get(key))
    if n is None:
        raise ApiError("US_FORMAT", f"미국 주식 잔고 응답에 {key} 값이 없습니다")
    return float(n)


def parse(raw: dict[str, list[dict]]) -> dict:
    """화면과 저장에 쓰는 모양. 단위나 뜻이 다르면 틀린 금액을 보여주는 대신 멈춘다."""
    rows = []
    for kind, items in raw.items():
        for r in items:
            qty, value, cost = _num(r, "ccld_qty_smtl1"), _num(r, "frcr_evlu_amt2"), _num(r, "frcr_pchs_amt")
            if qty == 0 and value == 0:
                continue                   # 다 판 종목
            symbol, price, rate = r["pdno"].strip(), _num(r, "ovrs_now_pric1"), _num(r, "bass_exrt")
            if (r.get("buy_crcy_cd") or "").strip() != "USD":
                raise ApiError("US_FORMAT", f"{symbol}의 통화가 달러가 아닙니다")
            # 평가금액이 원화로 오거나 소수점 수량이 잘려 오면 여기서 드러난다
            if qty <= 0 or price <= 0 or rate <= 0 or abs(qty * price - value) > 0.05 + 0.01 * value:
                raise ApiError("US_FORMAT", f"{symbol}의 수량 × 현재가가 평가금액과 다릅니다")
            rows.append({"symbol": symbol, "name": (r.get("prdt_name") or symbol).strip(), "kind": kind, "qty": qty,
                         "price": price, "rate": rate, "value": value, "cost": cost,
                         "cost_krw": round(float(to_num(r.get("pchs_rmnd_wcrc_amt")) or 0)) or None})
    return {"rows": rows}


def _krw(rows: list[dict]) -> tuple[int, int | None]:
    costs = [r["cost_krw"] for r in rows]
    return round(sum(r["value"] * r["rate"] for r in rows)), None if None in costs else sum(costs)


def day_of(at: datetime) -> date:
    """이 시각의 잔고를 적을 뉴욕 날짜. 주말이면 금요일이다."""
    d = at.astimezone(NEW_YORK).date()
    return d - timedelta(days=max(0, d.weekday() - 4))


def save(conn, body: dict, at: datetime) -> None:
    conn.execute(
        "INSERT INTO us_daily (day, at, value_krw, cost_krw, body) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (day) DO "
        "UPDATE SET at = EXCLUDED.at, value_krw = EXCLUDED.value_krw, cost_krw = EXCLUDED.cost_krw, body = EXCLUDED.body",
        (day_of(at), at, *_krw(body["rows"]), Jsonb(body)))


def last_at(conn) -> datetime | None:
    return conn.execute("SELECT max(at) AS at FROM us_daily").fetchone()["at"]


def _rate(value: float, cost: float | None) -> float | None:
    return round(value / cost - 1, 6) if cost else None


def view(conn) -> dict | None:
    """화면 자료. 한 번도 받지 않았으면 None이다. 세금과 수수료는 빼지 않는다."""
    days = conn.execute("SELECT day, at, value_krw, cost_krw, body FROM us_daily ORDER BY day DESC LIMIT 120").fetchall()
    if not days:
        return None
    now, rows = days[0], []
    for r in now["body"]["rows"]:
        krw = r["value"] * r["rate"]
        rows.append({
            "symbol": r["symbol"], "name": r["name"], "kind": r["kind"], "qty": r["qty"], "price": r["price"],
            "avg": round(r["cost"] / r["qty"], 4), "value": round(r["value"], 2), "value_krw": round(krw),
            "pnl_krw": round(krw - r["cost_krw"]) if r["cost_krw"] else None,
            "pct": _rate(r["value"], r["cost"]), "pct_krw": _rate(krw, r["cost_krw"])})
    rows.sort(key=lambda r: -r["value_krw"])
    value, cost = sum(r["value"] for r in now["body"]["rows"]), sum(r["cost"] for r in now["body"]["rows"])
    return {
        "at": now["at"].astimezone(KST).isoformat(), "rows": rows, "value_krw": now["value_krw"], "value": round(value, 2),
        "pnl_krw": now["value_krw"] - now["cost_krw"] if now["cost_krw"] else None,
        "pct": _rate(value, cost), "pct_krw": _rate(now["value_krw"], now["cost_krw"]),
        "rate": now["body"]["rows"][0]["rate"] if rows else None,
        "days": [{"d": d["day"].isoformat(), "value": d["value_krw"], "cost": d["cost_krw"]} for d in reversed(days)]}


def held(conn) -> dict[str, dict]:
    """지금 가진 종목. 같은 종목이 두 계좌에 있으면 합친다."""
    now = conn.execute("SELECT body FROM us_daily ORDER BY day DESC LIMIT 1").fetchone()
    out: dict[str, dict] = {}
    for r in now["body"]["rows"] if now else []:
        h = out.setdefault(r["symbol"], {"name": r["name"], "rate": r["rate"], "qty": 0, "value": 0, "cost": 0, "cost_krw": 0})
        for k in ("qty", "value", "cost"):
            h[k] += r[k]
        h["cost_krw"] = h["cost_krw"] + r["cost_krw"] if h["cost_krw"] is not None and r["cost_krw"] else None
    return out


# ───────────── 일봉 ─────────────
def settled(now: datetime) -> datetime:
    """가장 최근에 종가가 정해진 때. 미국 휴장일은 따지지 않는다. 그날은 같은 일봉을 다시 받을 뿐이다."""
    ny = now.astimezone(NEW_YORK)
    d = ny.date() - timedelta(days=ny.time() < SETTLED)
    return datetime.combine(d - timedelta(days=max(0, d.weekday() - 4)), SETTLED, NEW_YORK)


def due(at: datetime | None, now: datetime) -> bool:
    """at에 받은 일봉을 다시 받을 때인가: 정규장이 열려 있거나, 받은 뒤에 장이 끝났다."""
    ny = now.astimezone(NEW_YORK)
    return at is None or at < settled(now) or (ny.weekday() < 5 and OPEN <= ny.time() < SETTLED)


def save_bars(conn, symbol: str, market: str, rows: list[dict], at: datetime) -> None:
    ny = at.astimezone(NEW_YORK)
    last = ny.date() - timedelta(days=ny.time() < OPEN)      # 장이 열리기 전에 오는 오늘 줄은 쓰지 않는다
    bars = []
    for r in rows:
        if r["trade_date"] > last:
            continue
        o, h, low, c = (float(r[k] or 0) for k in ("open", "high", "low", "close"))
        # 거래가 없던 날은 시가·고가·저가가 0으로 온다. 장중 시가는 다음 날 고쳐지므로 고가·저가 밖으로 나올 수 있다
        traded = [max(o, h, c), min(o, low, c)] if o and h and low else [None, None]
        bars.append([r["trade_date"].isoformat(), o if traded[0] else None, *traded, c, r["volume"]])
    if not bars:
        raise ApiError("EMPTY", "쓸 수 있는 일봉이 없습니다")
    conn.execute("INSERT INTO us_bars (symbol, market, at, bars) VALUES (%s, %s, %s, %s) ON CONFLICT (symbol) DO UPDATE "
                 "SET market = EXCLUDED.market, at = EXCLUDED.at, bars = EXCLUDED.bars", (symbol, market, at, Jsonb(bars)))


def is_live(day: date, at: datetime) -> bool:
    """at에 받은 day의 일봉이 아직 움직이던 값인가."""
    ny = at.astimezone(NEW_YORK)
    return day == ny.date() and ny.time() < SETTLED


def position(h: dict) -> dict:
    """차트 화면에 붙이는 내 보유."""
    krw = h["value"] * h["rate"]
    return {"qty": h["qty"], "avg": round(h["cost"] / h["qty"], 4), "rate": h["rate"], "pct": _rate(h["value"], h["cost"]),
            "pnl_krw": round(krw - h["cost_krw"]) if h["cost_krw"] else None, "pct_krw": _rate(krw, h["cost_krw"])}
