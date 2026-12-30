"""모의투자 화면이 쓰는 자료. 읽기만 하고, 바꾸는 것은 요청 한 줄(paper_ask)뿐이다."""

from datetime import date, datetime, timedelta

from psycopg.types.json import Jsonb

from .. import cal, db
from ..config import KST
from ..model.rules import MarketRules
from ..surge import watch
from ..views import num
from . import book, drill, plan
from .base import CLOSE, FIRST, LAST, SECOND
from .guard import LOSS

ALIVE = timedelta(minutes=1)
NEED_DAYS, NEED_TRIPS = 20, 20     # 소액 실전으로 가는 조건: 대조가 모두 맞은 거래일, 사서 판 건수
PROGRAMS = {"ORDER": "주문", "GUARD": "감시"}
KINDS = ("START", "END", "HALT", "RELEASE", "SKIP", "NOT_SENT")


class Refused(Exception):
    """화면에서 받을 수 없는 요청"""


# ───────────── 요청 ─────────────
def request(conn, kind: str, body: dict, note: str | None) -> int:
    if db.demo_now(conn):
        raise Refused("예시 자료에서는 주문 프로그램이 동작하지 않음")
    if kind not in KINDS:
        raise Refused("알 수 없는 요청")
    if kind == "RELEASE" and len((note or "").strip()) < 5:
        raise Refused("해제 사유를 5자 이상 입력")
    if len(note or "") > 200:
        raise Refused("사유는 200자까지 입력")
    if kind != "HALT" and conn.execute("SELECT 1 FROM paper_ask WHERE done_at IS NULL AND kind = %s AND body = %s", (kind, Jsonb(body))).fetchone():
        raise Refused("같은 요청을 처리하는 중")
    return conn.execute("INSERT INTO paper_ask (kind, body, note) VALUES (%s, %s, %s) RETURNING id", (kind, Jsonb(body), (note or "").strip() or None)).fetchone()["id"]


# ───────────── 화면 ─────────────
def page(conn, now: datetime) -> dict:
    beats, run = book.beats(conn), book.run_now(conn)
    out = {"at": now, "beats": {k: k in beats and {"at": beats[k]["at"], "alive": now - beats[k]["at"] <= ALIVE, "ready": beats[k]["ready"], "note": beats[k]["note"]} or None for k in PROGRAMS},
           "same": len({b["code"] for b in beats.values()}) < 2,
           "state": book.state(conn), "drills": drill.results(conn), "limit": {"total": plan.LIMIT.total, "symbol": plan.LIMIT.per_symbol, "slots": plan.LIMIT.slots, "loss": LOSS},
           "asks": conn.execute("SELECT id, kind, body, note, at, done_at, ok, result FROM paper_ask WHERE source = 'USER' AND (done_at IS NULL OR done_at > %s) ORDER BY id DESC LIMIT 5", (now - timedelta(minutes=10),)).fetchall(),
           "run": None, "choices": [] if run else plan.choices(conn, now), "past": _past(conn)}
    if run:
        out |= {"run": _run(conn, run)} | _day(conn, run, now) | {"held": _held(conn, run, now), "recon": _recon(conn, run), "trades": _trades(conn, run), "curve": _curve(conn, run),
                                                                  "checks": checks(conn, run), "log": _log(conn, run)}
        out["kpi"] = _kpi(conn, run, out["held"], now)
    return out


def _run(conn, run: dict) -> dict:
    return {k: run[k] for k in ("id", "strategy", "name", "kind", "capital", "per_symbol", "started_on")} | {
        "slots": run["capital"] // run["per_symbol"], "closing": run["closing_at"] is not None, "why": run["evidence"].get("checks", [])}


def _day(conn, run: dict, now: datetime) -> dict:
    """오늘의 시각표와 계획. 장이 없는 날이면 마지막 계획을 보인다."""
    r = conn.execute("SELECT * FROM trading_calendar WHERE trade_date = %s", (now.date(),)).fetchone()
    times = None
    if r and r["is_open"]:
        times = {"open": r["open_at"], "close": r["close_at"], "sell": [r["close_at"] - t for t in CLOSE], "first": r["open_at"] + FIRST, "second": r["open_at"] + SECOND, "last": r["open_at"] + LAST}
    d = conn.execute("SELECT * FROM paper_day WHERE run_id = %s ORDER BY day DESC LIMIT 1", (run["id"],)).fetchone()
    if d is None:
        return {"times": times, "day": None, "plan": []}
    orders = book.orders(conn, run, d["day"])
    paid = {r["order_id"]: r["a"] / r["q"] for r in conn.execute("SELECT order_id, sum(amount)::float8 AS a, sum(qty)::float8 AS q FROM paper_fill WHERE order_id = ANY(%s) GROUP BY 1", ([o["id"] for o in orders],))}
    rows = [p | {"orders": [{k: o[k] for k in ("id", "attempt", "qty", "price", "filled", "canceled", "rejected", "status", "note", "sent_at", "binding", "limits")} | {"paid": num(paid.get(o["id"]), 2)}
                            for o in orders if (o["symbol"], o["side"]) == (p["symbol"], p["side"])]} for p in book.plan(conn, run, d["day"])]
    return {"times": times, "day": {k: d[k] for k in ("day", "planned_at", "no_buy", "checked_at", "done_at")} | {"today": d["day"] == now.date()}, "plan": rows}


def _prices(conn, run: dict) -> tuple[dict[str, float], datetime | None]:
    """마지막 대조 때 모의 계좌가 준 가격"""
    r = conn.execute("SELECT items, at FROM paper_recon WHERE run_id = %s ORDER BY id DESC LIMIT 1", (run["id"],)).fetchone()
    return ({i["symbol"]: i["price"] for i in r["items"] if i.get("price")}, r["at"]) if r else ({}, None)


def _net(buy: float, sell: float, day: date, rules: MarketRules) -> float:
    """수수료와 세금 추정값을 뺀 손익"""
    return sell - buy - book.fees("BUY", buy, day, rules) - book.fees("SELL", sell, day, rules)


def _held(conn, run: dict, now: datetime) -> list[dict]:
    (price, _), rules, out, surge = _prices(conn, run), MarketRules(), [], run["strategy"].startswith("surge:")
    for h in book.held(conn, run):
        p, days = price.get(h["symbol"]), len(cal.open_days(conn, h["opened_on"], now.date()))
        net = None if p is None else _net(h["cost"], p * h["qty"], now.date(), rules)
        out.append({"symbol": h["symbol"], "name": h["name"], "qty": h["qty"], "avg": num(h["avg"], 2), "opened_on": h["opened_on"], "days": days, "price": p, "value": None if p is None else round(p * h["qty"]),
                    "net": None if net is None else round(net), "ret": None if net is None else num(net / h["cost"], 6), "stop": num(h["stop"], 0), "limit": watch.HOLD if surge else None})
    return out


def _kpi(conn, run: dict, held: list[dict], now: datetime) -> dict:
    cash, before = book.cash(conn, run, MarketRules()), conn.execute("SELECT cash + stock AS v FROM paper_day WHERE run_id = %s AND done_at IS NOT NULL AND day < %s ORDER BY day DESC LIMIT 1", (run["id"], now.date())).fetchone()
    base = before["v"] if before else run["capital"]
    stock = None if any(h["value"] is None for h in held) else sum(h["value"] for h in held)
    worth = None if stock is None else cash + stock
    return {"worth": worth, "cash": cash, "stock": stock, "cum": None if worth is None else num(worth / run["capital"] - 1, 6), "today": None if worth is None else num(worth / base - 1, 6),
            "today_won": None if worth is None else worth - base, "slots": len(held), "priced_at": _prices(conn, run)[1]}


def _recon(conn, run: dict) -> dict:
    last = conn.execute("SELECT why, items, wrong, strangers, ok, at FROM paper_recon WHERE run_id = %s ORDER BY id DESC LIMIT 1", (run["id"],)).fetchone()
    n = conn.execute("SELECT count(*) AS n, count(*) FILTER (WHERE NOT ok) AS bad FROM paper_recon WHERE run_id = %s", (run["id"],)).fetchone()
    cash = conn.execute("SELECT day, cash, broker_cash FROM paper_day WHERE run_id = %s AND done_at IS NOT NULL ORDER BY day DESC LIMIT 1", (run["id"],)).fetchone()
    return {"last": last and last | {"items": [i for i in last["items"] if book.differs(i)], "count": len(last["items"])}, "n": n["n"], "bad": n["bad"], "cash": cash}


def _trades(conn, run: dict) -> dict:
    """끝난 매매. 판 기록 없이 닫은 것은 세지 않는다."""
    rules, rows = MarketRules(), []
    for r in conn.execute("SELECT * FROM paper_position WHERE run_id = %s AND closed_on IS NOT NULL AND qty = 0 ORDER BY closed_on DESC, id DESC", (run["id"],)):
        net = _net(r["buy_amount"], r["sell_amount"], r["closed_on"], rules)
        rows.append({"symbol": r["symbol"], "name": r["name"], "opened_on": r["opened_on"], "closed_on": r["closed_on"], "days": len(cal.open_days(conn, r["opened_on"], r["closed_on"])),
                     "buy": r["buy_amount"], "net": round(net), "ret": num(net / r["buy_amount"], 6)})
    wins = [r for r in rows if r["net"] > 0]
    return {"n": len(rows), "wins": len(wins), "mean": num(sum(r["ret"] for r in rows) / len(rows), 6) if rows else None, "net": sum(r["net"] for r in rows), "rows": rows[:50]}


def _curve(conn, run: dict) -> list[dict]:
    rows = conn.execute("SELECT day, cash + stock AS v FROM paper_day WHERE run_id = %s AND done_at IS NOT NULL ORDER BY day", (run["id"],)).fetchall()
    return [{"d": r["day"].isoformat(), "v": r["v"]} for r in rows]


def checks(conn, run: dict) -> dict:
    """소액 실전으로 넘어가는 조건. 수익률은 넣지 않는다: 모의 체결은 실제 체결률과 다르다. 연습은 모두 채워도 심사에 쓰지 않는다."""
    one = lambda sql: conn.execute(sql, (run["id"],)).fetchone()["n"]
    days = one("SELECT count(*) AS n FROM paper_day d WHERE run_id = %s AND done_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM paper_recon r WHERE r.run_id = d.run_id AND r.day = d.day AND NOT ok)")
    trips = one("SELECT count(*) AS n FROM paper_position WHERE run_id = %s AND closed_on IS NOT NULL AND qty = 0")
    wrong = one("SELECT count(*) AS n FROM paper_recon WHERE run_id = %s AND wrong > 0")
    twice = conn.execute("SELECT count(*) AS n FROM paper_state WHERE at >= %s AND state = 'FULL_HALT' AND ('중복 주문 의심' = ANY(reasons) OR '프로그램 밖의 주문 발견' = ANY(reasons))", (run["started_at"],)).fetchone()["n"]
    passed = sum(bool(d["ok"]) for d in drill.results(conn))
    rows = [{"id": "days", "value": days, "need": NEED_DAYS, "ok": days >= NEED_DAYS}, {"id": "trips", "value": trips, "need": NEED_TRIPS, "ok": trips >= NEED_TRIPS},
            {"id": "wrong", "value": wrong, "need": 0, "ok": wrong == 0}, {"id": "twice", "value": twice, "need": 0, "ok": twice == 0},
            {"id": "drills", "value": passed, "need": len(drill.DRILLS), "ok": passed == len(drill.DRILLS)}]
    return {"rows": rows, "counts": run["kind"] == "PAPER", "ready": run["kind"] == "PAPER" and all(r["ok"] for r in rows)}


def _log(conn, run: dict, most: int = 40) -> list[dict]:
    """최근에 일어난 일: 주문의 상태 변화, 정지와 해제, 화면의 요청"""
    skip = ["ACCEPTED", "LOOKED", "CANCEL"]              # 결과가 나오기 전의 단계는 화면에서 뺀다. 표에는 모두 남는다
    rows = conn.execute("SELECT e.at, 'ORDER' AS what, e.kind, p.name, o.side, e.body, NULL AS note FROM paper_event e JOIN paper_order o ON o.id = e.order_id JOIN paper_plan p USING (run_id, day, symbol, side) "
                        "WHERE o.run_id = %s AND e.kind <> ALL(%s) ORDER BY e.id DESC LIMIT %s", (run["id"], skip, most)).fetchall()
    rows += conn.execute("SELECT at, 'STATE' AS what, state AS kind, NULL AS name, NULL AS side, jsonb_build_object('reasons', reasons) AS body, note FROM paper_state WHERE at >= %s ORDER BY id DESC LIMIT %s", (run["started_at"], most)).fetchall()
    rows += conn.execute("SELECT done_at AS at, 'ASK' AS what, kind, NULL AS name, NULL AS side, jsonb_build_object('ok', ok, 'result', result) AS body, note FROM paper_ask WHERE source = 'USER' AND done_at >= %s ORDER BY id DESC LIMIT %s", (run["started_at"], most)).fetchall()
    return sorted(rows, key=lambda r: r["at"], reverse=True)[:most]


def _past(conn) -> list[dict]:
    """끝낸 운용"""
    return [{"id": r["id"], "name": r["name"], "kind": r["kind"], "from": r["started_on"], "to": r["ended_at"].astimezone(KST).date(), "days": r["days"], "trips": r["trips"],
             "cum": None if r["v"] is None else num(r["v"] / r["capital"] - 1, 6)} for r in conn.execute(
        "SELECT r.*, (SELECT count(*) FROM paper_day d WHERE d.run_id = r.id AND done_at IS NOT NULL) AS days, (SELECT count(*) FROM paper_position p WHERE p.run_id = r.id AND p.qty = 0) AS trips, "
        "(SELECT cash + stock FROM paper_day d WHERE d.run_id = r.id AND done_at IS NOT NULL ORDER BY day DESC LIMIT 1) AS v FROM paper_run r WHERE ended_at IS NOT NULL ORDER BY id DESC LIMIT 10")]


# ───────────── 다른 화면에서 쓰는 것 ─────────────
def trouble(conn, now: datetime) -> tuple[str, str] | None:
    """홈의 확인할 일. 운용 중일 때만 본다."""
    run = book.run_now(conn)
    if run is None:
        return None
    s = book.state(conn)
    if s["state"] == "FULL_HALT":
        return "모의투자 전체 정지", " · ".join(s["reasons"])
    if conn.execute("SELECT 1 FROM paper_order WHERE status = 'NEEDS_USER'").fetchone():
        return "모의투자 주문 확인 필요", "접수 여부를 모르는 주문이 있음"
    day = conn.execute("SELECT * FROM trading_calendar WHERE trade_date = %s AND is_open", (now.date(),)).fetchone()
    if day and day["open_at"] - timedelta(minutes=20) <= now <= day["close_at"] and (off := silent(conn, now)):
        return f"모의투자 {'·'.join(off)} 프로그램 꺼짐", "켜질 때까지 매수·매도 없음"
    return None


def silent(conn, now: datetime) -> list[str]:
    """꺼진 프로그램의 이름"""
    beats = book.beats(conn)
    return [name for k, name in PROGRAMS.items() if k not in beats or now - beats[k]["at"] > ALIVE]


def last_beat(conn) -> datetime | None:
    """두 프로그램 가운데 더 오래된 소식"""
    r = conn.execute("SELECT min(at) AS at FROM paper_beat").fetchone()
    return r["at"]
