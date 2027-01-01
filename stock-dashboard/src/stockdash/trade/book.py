"""모의투자의 장부. 표를 읽고 쓰는 일은 모두 여기에 모은다. 상태 하나를 바꿀 때마다 바로 저장하므로 프로그램이 꺼져도 어디까지 했는지 남는다."""

import math
from datetime import date, datetime, timedelta

from psycopg.errors import RaiseException
from psycopg.types.json import Jsonb

from ..model.rules import FEE, STOP_ATR, MarketRules
from .broker import Row, plain

OPEN = ("SAVED", "SENT", "ACCEPTED", "PARTIAL", "CANCELING", "UNKNOWN", "NEEDS_USER")
LIVE = ("ACCEPTED", "PARTIAL", "CANCELING")            # 증권사가 받아 아직 끝나지 않은 주문
LOST = ("UNKNOWN", "NEEDS_USER")                       # 들어갔는지 모르는 주문


class Mismatch(ValueError):
    """증권사의 주문 내용이 내 기록과 맞지 않는다. 고치지 않고 모두 멈춘다."""


class Blocked(Exception):
    """DB가 보내지 못하게 했다. 글은 그 까닭이다."""


# ───────────── 운용 ─────────────
def run_now(conn) -> dict | None:
    return conn.execute("SELECT * FROM paper_run WHERE ended_at IS NULL").fetchone()


def start(conn, strategy: str, name: str, kind: str, capital: int, per_symbol: int, evidence: dict, day: date, at: datetime) -> int:
    return conn.execute("INSERT INTO paper_run (strategy, name, kind, capital, per_symbol, evidence, started_on, started_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (strategy, name, kind, capital, per_symbol, Jsonb(evidence), day, at)).fetchone()["id"]


def closing(conn, run: dict, at: datetime) -> None:
    conn.execute("UPDATE paper_run SET closing_at = %s WHERE id = %s AND closing_at IS NULL", (at, run["id"]))


def last_recon(conn, run: dict, why: str | None = None) -> datetime | None:
    return conn.execute("SELECT max(at) AS at FROM paper_recon WHERE run_id = %s AND (%s::text IS NULL OR why = %s)", (run["id"], why, why)).fetchone()["at"]


def end(conn, run: dict, at: datetime) -> None:
    """끝낸다. 남은 보유 종목이 있으면 판 기록 없이 닫고 성적에서 뺀다."""
    with conn.transaction():
        conn.execute("UPDATE paper_position SET closed_on = %s WHERE run_id = %s AND closed_on IS NULL", (at.date(), run["id"]))
        conn.execute("UPDATE paper_run SET closing_at = coalesce(closing_at, %s), ended_at = %s WHERE id = %s", (at, at, run["id"]))


def day_of(conn, run: dict, day: date) -> dict | None:
    return conn.execute("SELECT * FROM paper_day WHERE run_id = %s AND day = %s", (run["id"], day)).fetchone()


def save_plan(conn, run: dict, day: date, rows: list[dict], no_buy: str | None, at: datetime) -> None:
    with conn.transaction():
        conn.execute("INSERT INTO paper_day (run_id, day, planned_at, no_buy) VALUES (%s, %s, %s, %s)", (run["id"], day, at, no_buy))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO paper_plan (run_id, day, symbol, side, name, part, rank, reasons, close, cap, low, detail) VALUES "
                            "(%(run)s, %(day)s, %(symbol)s, %(side)s, %(name)s, %(part)s, %(rank)s, %(reasons)s, %(close)s, %(cap)s, %(low)s, %(detail)s)",
                            [{"cap": None, "low": None} | r | {"run": run["id"], "day": day, "detail": Jsonb(r["detail"])} for r in rows])


def plan(conn, run: dict, day: date) -> list[dict]:
    return conn.execute("SELECT symbol, side, name, part, rank, reasons, close::float8 AS close, cap::int AS cap, low::float8 AS low, detail, result FROM paper_plan "
                        "WHERE run_id = %s AND day = %s ORDER BY side DESC, rank, symbol", (run["id"], day)).fetchall()


def checked(conn, run: dict, day: date, at: datetime) -> None:
    conn.execute("UPDATE paper_day SET checked_at = %s WHERE run_id = %s AND day = %s", (at, run["id"], day))


def close_day(conn, run: dict, day: date, cash: int, stock: int, broker_cash: int, at: datetime) -> None:
    conn.execute("UPDATE paper_day SET cash = %s, stock = %s, broker_cash = %s, done_at = %s WHERE run_id = %s AND day = %s", (cash, stock, broker_cash, at, run["id"], day))


def worth(conn, run: dict) -> int:
    """마지막으로 마감한 날의 평가액. 없으면 운용 금액"""
    r = conn.execute("SELECT cash + stock AS v FROM paper_day WHERE run_id = %s AND done_at IS NOT NULL ORDER BY day DESC LIMIT 1", (run["id"],)).fetchone()
    return r["v"] if r else run["capital"]


def skip(conn, run: dict, day: date, symbol: str, side: str, why: str) -> bool:
    """주문하지 않은 이유를 적는다. 이미 적은 것은 바꾸지 않는다."""
    return conn.execute("UPDATE paper_plan SET result = %s WHERE run_id = %s AND day = %s AND symbol = %s AND side = %s AND result IS NULL",
                        (why, run["id"], day, symbol, side)).rowcount == 1


# ───────────── 주문 ─────────────
def orders(conn, run: dict, day: date) -> list[dict]:
    return conn.execute("SELECT * FROM paper_order WHERE run_id = %s AND day = %s ORDER BY id", (run["id"], day)).fetchall()


def unfinished(conn) -> list[dict]:
    return conn.execute("SELECT * FROM paper_order WHERE status = ANY(%s) ORDER BY id", (list(OPEN),)).fetchall()


def reserve(price: int, qty: int) -> int:
    """사는 데 필요한 돈. 수수료까지 넣고 올린다."""
    return math.ceil(price * qty * (1 + FEE))


def create(conn, run: dict, day: date, plan_row: dict, attempt: int, qty: int, price: int, limits: dict, binding: str, at: datetime) -> int:
    return conn.execute(
        "INSERT INTO paper_order (run_id, day, symbol, side, attempt, qty, price, reserved, limits, binding, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (run["id"], day, plan_row["symbol"], plan_row["side"], attempt, qty, price, reserve(price, qty) if plan_row["side"] == "BUY" else 0, Jsonb(limits), binding, at)).fetchone()["id"]


def claim(conn, order: int, at: datetime) -> bool:
    """전송 직전에 부른다. DB가 정지, 감시의 소식, 시각을 다시 본다. 한 행이 바뀌었을 때만 보내야 한다. 두 번째 부름은 거짓이다."""
    try:
        return conn.execute("UPDATE paper_order SET status = 'SENT', sent_at = %s WHERE id = %s AND status = 'SAVED'", (at, order)).rowcount == 1
    except RaiseException as e:
        raise Blocked(e.diag.message_primary) from None


def event(conn, order: int | None, kind: str, body: dict, at: datetime) -> None:
    conn.execute("INSERT INTO paper_event (order_id, kind, body, at) VALUES (%s, %s, %s, %s)", (order, kind, Jsonb(body), at))


def events(conn, order: int, kind: str) -> list[datetime]:
    return [r["at"] for r in conn.execute("SELECT at FROM paper_event WHERE order_id = %s AND kind = %s ORDER BY id", (order, kind))]


def get(conn, order: int) -> dict:
    return conn.execute("SELECT * FROM paper_order WHERE id = %s", (order,)).fetchone()


def mark(conn, order: int, status: str, at: datetime, **cols) -> None:
    names = "".join(f", {k} = %({k})s" for k in cols)              # 칸 이름은 이 파일을 부르는 코드에만 있다
    conn.execute(f"UPDATE paper_order SET status = %(status)s, closed_at = CASE WHEN %(status)s = ANY(%(open)s) THEN NULL ELSE %(at)s END{names} WHERE id = %(id)s",
                 cols | {"status": status, "open": list(OPEN), "at": at, "id": order})


def accepted(conn, order: int, org: str, no: str, at: datetime) -> None:
    mark(conn, order, "ACCEPTED", at, broker_org=org, broker_no=no)
    event(conn, order, "ACCEPTED", {"no": no}, at)


def refused(conn, o: dict, code: str, text: str, at: datetime) -> None:
    mark(conn, o["id"], "REJECTED", at, rejected=o["qty"], note=f"{text} ({code})"[:200])
    event(conn, o["id"], "REJECTED", {"code": code, "text": text}, at)


def absorb(conn, o: dict, r: Row, at: datetime) -> int:
    """증권사가 아는 상태를 옮겨 적고 새로 체결된 수량을 돌려준다. 체결과 보유 수량은 한 묶음으로 바꾼다."""
    if (r.symbol, r.side, r.qty) != (o["symbol"], o["side"], o["qty"]):
        raise Mismatch("종목, 방향, 수량이 다름")
    with conn.transaction():
        o = conn.execute("SELECT * FROM paper_order WHERE id = %s FOR UPDATE", (o["id"],)).fetchone()
        known = conn.execute("SELECT coalesce(sum(amount), 0)::bigint AS a FROM paper_fill WHERE order_id = %s", (o["id"],)).fetchone()["a"]
        new, amount = r.filled - o["filled"], r.amount - known
        if new < 0 or new > 0 and amount <= 0:                       # 수량만 먼저 바뀐 응답이거나 늦게 온 옛 응답. 다음 조회에서 맞춘다
            return 0
        never = r.rejected and not r.filled and not r.canceled and o["status"] != "CANCELING"
        status = ("FILLED" if r.filled == o["qty"] else "REJECTED" if never else "CANCELED") if not r.left else \
            "CANCELING" if o["status"] == "CANCELING" else "PARTIAL" if r.filled else "ACCEPTED"
        if status == o["status"] and not new and o["broker_no"]:
            return 0
        mark(conn, o["id"], status, at, filled=r.filled, canceled=r.canceled, rejected=r.rejected, broker_no=o["broker_no"] or r.no, broker_org=o["broker_org"] or r.org)
        event(conn, o["id"], status, {"filled": r.filled, "canceled": r.canceled, "rejected": r.rejected, "no": r.no}, at)
        if new:
            conn.execute("INSERT INTO paper_fill (order_id, cum, qty, amount, at) VALUES (%s, %s, %s, %s, %s)", (o["id"], r.filled, new, amount, at))
            _move(conn, o, new, amount)
    return new


def _move(conn, o: dict, qty: int, amount: int) -> None:
    if o["side"] == "SELL":
        n = conn.execute("UPDATE paper_position SET qty = qty - %(q)s, sell_amount = sell_amount + %(a)s, closed_on = CASE WHEN qty = %(q)s THEN %(d)s::date END "
                         "WHERE symbol = %(s)s AND closed_on IS NULL", {"q": qty, "a": amount, "d": o["day"], "s": o["symbol"]}).rowcount
        if n != 1:
            raise Mismatch("보유 기록보다 많이 팔림")
        return
    p = conn.execute("SELECT name, detail->>'atr' AS atr FROM paper_plan WHERE run_id = %s AND day = %s AND symbol = %s AND side = 'BUY'", (o["run_id"], o["day"], o["symbol"])).fetchone()
    conn.execute("INSERT INTO paper_position (run_id, symbol, name, opened_on, qty, bought, buy_amount, atr) VALUES (%(r)s, %(s)s, %(n)s, %(d)s, %(q)s, %(q)s, %(a)s, %(atr)s) "
                 "ON CONFLICT (symbol) WHERE closed_on IS NULL DO UPDATE SET qty = paper_position.qty + EXCLUDED.qty, bought = paper_position.bought + EXCLUDED.bought, "
                 "buy_amount = paper_position.buy_amount + EXCLUDED.buy_amount",
                 {"r": o["run_id"], "s": o["symbol"], "n": p["name"], "d": o["day"], "q": qty, "a": amount, "atr": p["atr"]})


# ───────────── 보유와 돈 ─────────────
def held(conn, run: dict) -> list[dict]:
    rows = conn.execute("SELECT *, (buy_amount * qty / bought)::bigint AS cost FROM paper_position WHERE run_id = %s AND closed_on IS NULL ORDER BY symbol", (run["id"],)).fetchall()
    return [r | {"avg": r["buy_amount"] / r["bought"], "stop": None if r["atr"] is None else r["buy_amount"] / r["bought"] - STOP_ATR * float(r["atr"])} for r in rows]


def fees(side: str, amount: int, day: date, rules: MarketRules) -> float:
    """수수료와 세금의 추정값. 모의 계좌가 실제로 떼는 금액과 다를 수 있다."""
    return amount * (FEE + (rules.tax(day) if side == "SELL" else 0))


def cash(conn, run: dict, rules: MarketRules, before: date | None = None) -> int:
    """운용 금액에서 산 돈을 빼고 판 돈을 더한 현금(수수료와 세금 추정값 차감). before를 주면 그날 전까지"""
    left = float(run["capital"])
    for r in conn.execute("SELECT o.side, o.day, sum(f.amount)::bigint AS amount FROM paper_fill f JOIN paper_order o ON o.id = f.order_id "
                          "WHERE o.run_id = %s AND (%s::date IS NULL OR o.day < %s) GROUP BY o.side, o.day", (run["id"], before, before)):
        left += (r["amount"] if r["side"] == "SELL" else -r["amount"]) - fees(r["side"], r["amount"], r["day"], rules)
    return round(left)


def room(conn, run: dict, day: date) -> tuple[int, int]:
    """(더 살 수 있는 금액, 남은 자리). 오늘 판 종목의 돈과 자리는 내일부터 쓴다."""
    r = conn.execute("SELECT coalesce(sum(CASE WHEN closed_on IS NULL THEN buy_amount * qty / bought ELSE buy_amount END), 0)::bigint AS used, count(*) AS n FROM paper_position "
                     "WHERE run_id = %s AND (closed_on IS NULL OR closed_on = %s)", (run["id"], day)).fetchone()
    wait = conn.execute("SELECT coalesce(sum(ceil(reserved::numeric * (qty - filled - canceled - rejected) / qty)), 0)::bigint AS money, "
                        "count(*) FILTER (WHERE filled = 0) AS n FROM paper_order WHERE run_id = %s AND side = 'BUY' AND status = ANY(%s)", (run["id"], list(OPEN))).fetchone()
    return max(0, run["capital"] - r["used"] - wait["money"]), max(0, run["capital"] // run["per_symbol"] - r["n"] - wait["n"])


def adjust(conn, run: dict, symbol: str, qty: int, at: datetime) -> None:
    """감시가 적는다: 무상증자나 분할로 바뀐 수량. 보유 기록은 주문 프로그램이 adopt()로 옮긴다."""
    conn.execute("INSERT INTO paper_adjust (run_id, symbol, qty, at) VALUES (%s, %s, %s, %s)", (run["id"], symbol, qty, at))


def adopt(conn, run: dict, at: datetime) -> None:
    """맞추기로 한 수량을 보유 기록에 옮긴다. 산 금액은 그대로이므로 평균 매입가가 따라 바뀐다."""
    for a in conn.execute("SELECT * FROM paper_adjust WHERE run_id = %s AND applied_at IS NULL ORDER BY id", (run["id"],)).fetchall():
        p = next(p for p in held(conn, run) if p["symbol"] == a["symbol"])
        qty = p["qty"] + a["qty"]
        with conn.transaction():
            conn.execute("UPDATE paper_position SET qty = %s, bought = greatest(%s, round(bought::numeric * %s / %s)::int), atr = atr * %s / %s WHERE id = %s", (qty, qty, qty, p["qty"], p["qty"], qty, p["id"]))
            conn.execute("UPDATE paper_adjust SET applied_at = %s WHERE id = %s", (at, a["id"]))
            event(conn, None, "ADOPT", {"symbol": a["symbol"], "from": p["qty"], "to": qty}, at)


def compare(conn, run: dict, theirs: list[dict]) -> list[dict]:
    """종목마다 셋을 나란히 놓는다: 체결만 더한 수(mine), 증권사(broker), 주문 프로그램의 보유 기록(kept). 셋이 모두 같아야 맞은 것이다."""
    mine = {r["symbol"]: r["qty"] for r in conn.execute("SELECT symbol, qty FROM paper_holding WHERE run_id = %s", (run["id"],))}
    wait = {r["symbol"]: r["qty"] for r in conn.execute("SELECT symbol, sum(qty)::int AS qty FROM paper_adjust WHERE run_id = %s AND applied_at IS NULL GROUP BY 1", (run["id"],))}
    kept, have = {h["symbol"]: h for h in held(conn, run)}, {r["symbol"]: r for r in theirs}
    return [{"symbol": s, "name": (kept.get(s) or have.get(s) or {"name": s})["name"], "mine": mine.get(s, 0), "broker": have[s]["qty"] if s in have else 0,
             "kept": (kept[s]["qty"] if s in kept else 0) + wait.get(s, 0), "price": have[s]["price"] if s in have else None} for s in sorted({*mine, *kept, *have})]


def differs(i: dict) -> bool:
    return not i["mine"] == i["broker"] == i.get("kept", i["mine"])


# ───────────── 상태, 요청, 신호 ─────────────
def state(conn) -> dict:
    return conn.execute("SELECT state, reasons, note, by, at FROM paper_state ORDER BY id DESC LIMIT 1").fetchone() or {"state": "OK", "reasons": [], "note": None, "by": "SYSTEM", "at": None}


def set_state(conn, new: str, reasons: list[str], at: datetime, by: str = "SYSTEM", note: str | None = None) -> None:
    conn.execute("INSERT INTO paper_state (state, reasons, note, by, at) VALUES (%s, %s, %s, %s, %s)", (new, reasons, note, by, at))


def asks(conn) -> list[dict]:
    """처리하지 않은 요청. 긴급 정지가 언제나 먼저다."""
    return conn.execute("SELECT * FROM paper_ask WHERE done_at IS NULL ORDER BY kind <> 'HALT', id").fetchall()


def answer(conn, ask: dict, ok: bool, text: str, at: datetime) -> None:
    conn.execute("UPDATE paper_ask SET done_at = %s, ok = %s, result = %s WHERE id = %s", (at, ok, text, ask["id"]))


def halting(conn) -> list[str]:
    """아직 감시가 처리하지 않은 정지 요청의 까닭. 하나라도 있으면 정지한 것과 같다."""
    return [a["body"].get("reason", "") if a["source"] == "ORDER" else "" for a in asks(conn) if a["kind"] == "HALT"]


def ask_halt(conn, reason: str, at: datetime) -> None:
    conn.execute("INSERT INTO paper_ask (kind, source, body, at) VALUES ('HALT', 'ORDER', %s, %s)", (Jsonb({"reason": reason}), at))


def beat(conn, program: str, at: datetime, contact: datetime | None, ready: bool, code: str, note: str | None, needs: str | None) -> None:
    conn.execute("INSERT INTO paper_beat (program, at, contact_at, ready, code, note, needs) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (program) DO UPDATE SET at = EXCLUDED.at, "
                 "contact_at = EXCLUDED.contact_at, ready = EXCLUDED.ready, code = EXCLUDED.code, note = EXCLUDED.note, needs = EXCLUDED.needs", (program, at, contact, ready, code, note, needs))


def beats(conn) -> dict[str, dict]:
    return {r["program"]: r for r in conn.execute("SELECT * FROM paper_beat")}


def known(conn, day: date) -> set[str]:
    """내가 아는 그날의 주문번호: 보낸 주문과, 사람이 확인하고 넘긴 프로그램 밖의 주문"""
    return {plain(r["no"]) for r in conn.execute("SELECT broker_no AS no FROM paper_order WHERE day = %s AND broker_no IS NOT NULL UNION ALL "
                                                 "SELECT body->>'no' FROM paper_event WHERE kind = 'STRANGER' AND body->>'day' = %s", (day, str(day)))}


def strangers(conn, day: date, rows: list[Row]) -> list[Row]:
    """내가 보내지 않은 주문"""
    mine = known(conn, day)
    return [r for r in rows if not r.origin and plain(r.no) not in mine]


def recon(conn, run: dict, day: date, why: str, items: list[dict], strangers: int, at: datetime) -> bool:
    wrong = sum(map(differs, items))
    conn.execute("INSERT INTO paper_recon (run_id, day, why, items, wrong, strangers, at) VALUES (%s, %s, %s, %s, %s, %s, %s)", (run["id"], day, why, Jsonb(items), wrong, strangers, at))
    return not wrong and not strangers


# ───────────── 거래대금 ─────────────
def turnover(conn, symbols: list[str], last: date) -> dict[str, float]:
    """20거래일 평균 거래대금. 거래가 없던 날도 0원으로 쳐서 20으로 나눈다."""
    days = conn.execute("SELECT trade_date AS d FROM trading_calendar WHERE is_open AND trade_date <= %s ORDER BY 1 DESC LIMIT 20", (last,)).fetchall()
    since = days[-1]["d"] if days else last - timedelta(days=30)
    return {r["symbol"]: float(r["v"] or 0) / 20 for r in conn.execute(
        "SELECT symbol, sum(value) AS v FROM (SELECT DISTINCT ON (symbol, trade_date) symbol, value FROM price_raw WHERE symbol = ANY(%s) AND trade_date BETWEEN %s AND %s "
        "ORDER BY symbol, trade_date, source = 'DATA_GO_KR' DESC, revision DESC) x GROUP BY symbol", (symbols, since, last))}
