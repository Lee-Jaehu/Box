"""실계좌 주문 승인. 사람이 승인하고, 주문 직전에 다시 확인한 결과를 적는 데까지만 한다. docs/15

실계좌로 주문을 보내는 코드는 없다. 그래서 여기서 받는 승인은 모두 연습(approval.practice)이고, DB도 연습 승인으로 주문을 만들지 못하게 막는다.
승인은 '최대 이만큼, 이 가격까지'라는 상한이다. 수량은 주문 직전에 한도를 다시 계산해 승인 수량과 견준 작은 값으로 정한다.
"""

import logging
from datetime import date, datetime, time

from psycopg.types.json import Jsonb

from . import account, cal, db, forecast_view, scorecard, views
from .config import KST
from .http import ApiError
from .model.rules import FEE, STAGES, VALUE_SHARE, MarketRules
from .trade import book
from .trade import view as paper
from .trade.broker import PaperBroker
from .trade.trader import FIRST, FRESH, LAST

log = logging.getLogger("stockdash")

OPENS = time(21, 10)                   # 전날 이때부터 예약 승인. 21:00에 저장하는 예측과 청산 판정이 끝난 뒤다
STAGE = STAGES["SMALL"]                # 소액 실전: 모두 500만 원, 종목마다 100만 원
PAST = 60                              # 화면에 보이는 지난 승인
LATE = "확인 시간 초과"
_quote = PaperBroker.ask               # 호가 조회는 계좌와 상관없어 같은 함수를 쓴다. 주소도 앱키도 넘겨준 쪽의 것이다


class Refused(Exception):
    """받을 수 없는 승인. code는 화면에 줄 HTTP 상태다."""

    def __init__(self, text: str, code: int = 409):
        super().__init__(text)
        self.code = code


# ───────────── 승인할 수 있는 때와 종목 ─────────────
def window(conn, run: dict) -> dict:
    start = cal.get(conn, run["trade_date"])["open_at"]
    return {"opens": datetime.combine(run["last_day"], OPENS, KST), "first": start + FIRST, "until": start + LAST}


def phase(w: dict, now: datetime) -> str:
    return "WAIT" if now < w["opens"] else "RESERVED" if now < w["first"] else "NOW" if now < w["until"] else "CLOSED"


def state(conn) -> dict:
    return conn.execute("SELECT state, reasons FROM system_state ORDER BY id DESC LIMIT 1").fetchone() or {"state": "OK", "reasons": []}


def no_buy(conn, run: dict) -> str | None:
    """그날 새로 사지 않는 이유. 승인할 때와 주문 직전에 같은 것을 본다."""
    s = state(conn)
    return (" · ".join(s["reasons"]) if s["state"] != "OK" else None) or run["no_buy"] or (None if scorecard.on_time(run) else "예측 저장 시각 초과") \
        or next((f"개장 시각 미확인 · {run['trade_date']:%-m월 %-d일}" for w in cal.warnings(conn, run["trade_date"]) if w.startswith(str(run["trade_date"]))), None) \
        or ("최근 60거래일 예측 성과 기준 미달" if scorecard.monitor(conn, run["version"])["flags"] else None)


def held(conn, version: str) -> list[dict]:
    return conn.execute("SELECT * FROM position WHERE version = %s AND closed_on IS NULL AND qty > 0 ORDER BY symbol", (version,)).fetchall()


def room(conn, run: dict) -> dict:
    """남은 금액과 자리. 살아 있는 매수 승인은 상한까지 다 산다고 보고 뺀다."""
    own = held(conn, run["version"])
    r = conn.execute("SELECT count(*) AS n, coalesce(sum(max_qty * price_bound), 0)::bigint AS used FROM approval WHERE trade_date = %s AND version = %s AND side = 'BUY' AND revoked_at IS NULL",
                     (run["trade_date"], run["version"])).fetchone()
    return {"total": STAGE.total, "symbol": STAGE.per_symbol, "slots": STAGE.slots, "left": max(0, STAGE.total - sum(p["cost_amount"] for p in own) - r["used"]),
            "slots_left": max(0, STAGE.slots - len(own) - r["n"])}


def buys(conn, run: dict) -> list[dict]:
    """모델 선정 종목과 살 수 있는 최대 수량. blocked가 있으면 승인할 수 없다."""
    rows = conn.execute("SELECT p.symbol, p.rank, p.prob::float8 AS prob, p.exp_net::float8 AS exp, p.entry_cap::int AS cap, f.base_close::float8 AS close FROM prediction p "
                        "JOIN price_range_forecast f ON (f.trade_date, f.version, f.symbol, f.horizon) = (p.trade_date, p.version, p.symbol, 1) "
                        "WHERE p.trade_date = %s AND p.version = %s AND p.is_candidate ORDER BY p.rank", (run["trade_date"], run["version"])).fetchall()
    extra, mine = forecast_view.today(conn, run, "SMALL", [r["symbol"] for r in rows]), {p["symbol"] for p in held(conn, run["version"])}
    out = []
    for r in rows:
        x = extra[r["symbol"]]
        why = ", ".join(x["blocked"]) or ("보유 중" if r["symbol"] in mine else "종목 한도로 1주 매수 불가" if x["size"]["qty"] < 1 else None)
        out.append(r | {"side": "BUY", "name": views.name_of(conn, r["symbol"]), "qty": x["size"]["qty"], "binding": x["size"]["binding"], "news": x["news"], "ex_dates": x["ex_dates"], "blocked": why})
    return out


def sells(conn, run: dict) -> list[dict]:
    """전날 저녁의 청산 판정에서 '매도'로 나온 보유 종목"""
    rows = conn.execute("SELECT e.symbol, e.reasons, e.close::float8 AS close, e.stop_price::float8 AS stop, e.holding_days AS days, p.qty, p.cost_amount::float8 / p.qty AS avg FROM exit_decision e "
                        "JOIN position p ON p.version = e.version AND p.symbol = e.symbol AND p.closed_on IS NULL AND p.qty > 0 "
                        "WHERE e.decided_for = %s AND e.version = %s AND e.decision = 'SELL' ORDER BY e.symbol", (run["trade_date"], run["version"])).fetchall()
    return [r | {"side": "SELL", "name": views.name_of(conn, r["symbol"]), "blocked": None} for r in rows]


# ───────────── 승인과 취소 ─────────────
def grant(conn, now: datetime, who: str, day: date, items: list[dict]) -> None:
    """고른 종목을 한 번에 승인한다. 하나라도 받을 수 없으면 아무것도 적지 않는다. day는 화면에 보이던 거래일이다."""
    if not items or len({(i["symbol"], i["side"]) for i in items}) != len(items):
        raise Refused("승인할 종목 없음 또는 중복", 400)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('stockdash:approve'))")       # PC와 휴대폰이 함께 눌러도 한도를 차례로 계산한다
        run = forecast_view.latest(conn)
        if run is None or run["trade_date"] != day:
            raise Refused("예측 갱신됨 · 새 종목 확인 후 다시 승인")
        w = window(conn, run)
        if (at := phase(w, now)) not in ("RESERVED", "NOW"):
            raise Refused("승인 가능 시간 아님")
        offers = {(o["symbol"], o["side"]): o for o in sells(conn, run) + buys(conn, run)}
        left, stop, full = room(conn, run), no_buy(conn, run) if any(i["side"] == "BUY" for i in items) else None, state(conn)["state"] == "FULL_HALT"
        spent = 0
        for i in items:
            o = offers.get((i["symbol"], i["side"]))
            if o is None:
                raise Refused("모델 선정 종목 또는 매도 대상 아님")
            name = o["name"]
            if full:
                raise Refused("전체 정지 중")
            if conn.execute("SELECT 1 FROM approval WHERE trade_date = %s AND version = %s AND symbol = %s AND side = %s AND revoked_at IS NULL", (day, run["version"], i["symbol"], i["side"])).fetchone():
                raise Refused(f"{name} 이미 승인됨")
            if i["side"] == "BUY":
                if why := stop or o["blocked"]:
                    raise Refused(f"{name} 승인 불가 · {why}")
                if i["price_bound"] is None or not 0 < i["price_bound"] <= o["cap"] or i["price_bound"] != MarketRules().floor(i["price_bound"], day, _market(conn, i["symbol"])):
                    raise Refused(f"{name} 매수 상한 오류", 400)
                spent += i["max_qty"] * i["price_bound"]
            if not 1 <= i["max_qty"] <= o["qty"]:
                raise Refused(f"{name} 최대 수량 {o['qty']:,}주 초과", 400)
        if spent > left["left"]:
            raise Refused(f"전체 한도 초과 · 남은 금액 {left['left']:,}원")
        if sum(i["side"] == "BUY" for i in items) > left["slots_left"]:
            raise Refused(f"보유 종목 수 한도 초과 · 남은 자리 {left['slots_left']}개")
        for i in items:
            o = offers[i["symbol"], i["side"]]
            seen = {k: o[k] for k in ("rank", "exp", "prob", "cap", "qty", "news", "reasons", "close") if k in o} | {"name": o["name"]}
            conn.execute("INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, granted_at, expires_at, seen) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                         (day, run["version"], i["symbol"], i["side"], i["max_qty"], i["price_bound"] if i["side"] == "BUY" else None, at, who, now, w["until"], Jsonb(seen)))


def revoke(conn, now: datetime, number: int) -> None:
    """확인하기 전까지만 거둘 수 있다."""
    with conn.transaction():
        r = conn.execute("SELECT revoked_at, expires_at FROM approval WHERE id = %s FOR NO KEY UPDATE", (number,)).fetchone()
        if r is None:
            raise Refused("승인 기록 없음", 404)
        if r["revoked_at"]:
            return
        if r["expires_at"] <= now or conn.execute("SELECT 1 FROM approval_check WHERE approval_id = %s", (number,)).fetchone():
            raise Refused("주문 직전 확인이 끝나 취소 불가")
        conn.execute("UPDATE approval SET revoked_at = %s WHERE id = %s", (now, number))


# ───────────── 주문 직전의 재확인 ─────────────
def recheck(conn, kis, now: datetime) -> int:
    """개장 10분 뒤부터 20분까지, 살아 있는 승인을 하나씩 다시 본다. 호가나 잔고를 못 받으면 다음에 다시 하고, 끝까지 못 받으면 그렇게 적는다. 적은 건수를 돌려준다."""
    rows = conn.execute("SELECT a.*, a.price_bound::int AS bound FROM approval a LEFT JOIN approval_check c ON c.approval_id = a.id WHERE a.trade_date = %s AND a.revoked_at IS NULL AND c.approval_id IS NULL "
                        "ORDER BY a.side = 'BUY', (a.seen->>'rank')::int, a.id", (now.astimezone(KST).date(),)).fetchall()
    if not rows:
        return 0
    start = cal.get(conn, rows[0]["trade_date"])["open_at"]
    if now < start + FIRST:
        return 0
    done, stops = 0, {}
    for a in rows:
        if now >= start + LAST:
            got = {"reason": LATE}
        else:
            if a["version"] not in stops:
                stops[a["version"]] = _day(conn, a)
            try:
                got = (_sell if a["side"] == "SELL" else _buy)(conn, kis, a, stops[a["version"]], now)
            except ApiError as e:
                log.warning("승인 %s의 호가를 받지 못했습니다: %s", a["id"], e.code)
                continue
        if got:
            done += _keep(conn, a["id"], now, got)
    return done


def _keep(conn, number: int, now: datetime, got: dict) -> int:
    with conn.transaction():
        # 이 사이에 취소했으면 적지 않는다
        if not conn.execute("SELECT 1 FROM approval WHERE id = %s AND revoked_at IS NULL FOR UPDATE", (number,)).fetchone():
            return 0
        conn.execute("INSERT INTO approval_check (approval_id, at, reason, price, qty, binding, limits) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                     (number, now, got.get("reason"), got.get("price"), got.get("qty"), got.get("binding"), Jsonb(got.get("limits", {}))))
    return 1


def _day(conn, a: dict) -> dict:
    """종목과 상관없이 그날 전체에 걸리는 것. 예측이 07:50에 확정한 그대로인지도 본다."""
    from .model import observe  # 학습 도구까지 불러와 무거우므로 승인이 있는 날에만 부른다
    day, version = a["trade_date"], a["version"]
    run = conn.execute("SELECT * FROM prediction_run WHERE trade_date = %s AND version = %s", (day, version)).fetchone()
    kept = conn.execute("SELECT digest FROM prediction_digest WHERE trade_date = %s AND version = %s", (day, version)).fetchone()
    changed = "예측 확정 기록 없음" if kept is None else "확정한 예측과 다름" if observe.digest(conn, day, version)[0] != kept["digest"] else None
    return {"run": run, "changed": changed, "no_buy": no_buy(conn, run), "full": state(conn)["state"] == "FULL_HALT"}


def _account(conn, now: datetime) -> dict | None:
    acct = account.load_now(conn)
    return acct["body"] if acct and now - acct["at"] <= FRESH else None


def _fresh(kis, symbol: str, now: datetime):
    q = _quote(kis, symbol)
    return q if q.at and now - q.at <= FRESH else None


def _buy(conn, kis, a: dict, d: dict, now: datetime) -> dict | None:
    symbol, day = a["symbol"], a["trade_date"]
    news = conn.execute("SELECT report_nm FROM disclosure WHERE symbol = %s AND received_at > %s AND rcept_dt >= %s ORDER BY rcept_no LIMIT 1", (symbol, a["granted_at"], d["run"]["last_day"])).fetchone()
    limits = views.restrictions(conn, [symbol]).get(symbol)
    ex = conn.execute("SELECT 1 FROM corp_schedule WHERE symbol = %s AND ex_date = %s", (symbol, day)).fetchone()
    why = d["changed"] or d["no_buy"] or (f"거래 제한 · {', '.join(limits)}" if limits else "권리락" if ex else f"승인 후 새 공시 · {news['report_nm'].strip()}" if news else None)
    if why:
        return {"reason": why}
    acct, q = _account(conn, now), _fresh(kis, symbol, now)
    if acct is None or q is None or q.ask <= 0:
        return None
    if q.ask > a["bound"]:
        return {"reason": f"매도 1호가 {q.ask:,}원 · 매수 상한 초과"}
    own = held(conn, a["version"])
    r = conn.execute("SELECT count(*) AS n, coalesce(sum(c.price::bigint * c.qty), 0)::bigint AS used FROM approval_check c JOIN approval b ON b.id = c.approval_id WHERE b.trade_date = %s AND b.side = 'BUY' AND c.reason IS NULL", (day,)).fetchone()
    if any(p["symbol"] == symbol for p in own):
        return {"reason": "보유 중"}
    if len(own) + r["n"] >= STAGE.slots:
        return {"reason": "보유 종목 수 한도"}
    money = {"symbol": STAGE.per_symbol, "total": STAGE.total - sum(p["cost_amount"] for p in own) - r["used"], "cash": acct["cash"] - r["used"],
             "volume": int(book.turnover(conn, [symbol], d["run"]["last_day"]).get(symbol, 0) * VALUE_SHARE)}
    qty = {"approved": a["max_qty"]} | {k: max(0, int(v // (q.ask * (1 + FEE)))) for k, v in money.items()}
    binding = min(qty, key=qty.get)
    if qty[binding] < 1:
        return {"reason": {"cash": "예수금 부족", "total": "전체 한도 소진"}.get(binding, "한도 안에서 1주 매수 불가")}
    return {"price": q.ask, "qty": qty[binding], "binding": binding, "limits": money}


def _sell(conn, kis, a: dict, d: dict, now: datetime) -> dict | None:
    if d["full"]:
        return {"reason": "전체 정지"}
    own = next((p for p in held(conn, a["version"]) if p["symbol"] == a["symbol"]), None)
    if own is None:
        return {"reason": "보유 수량 없음"}
    acct, q = _account(conn, now), _fresh(kis, a["symbol"], now)
    if acct is None or q is None or q.bid <= 0:
        return None
    have = sum(h["qty"] for h in acct["holdings"] if h["symbol"] == a["symbol"])
    if have != own["qty"]:
        return {"reason": f"보유 수량 불일치 · 기록 {own['qty']:,}주, 계좌 {have:,}주"}
    return {"price": q.bid, "qty": min(a["max_qty"], own["qty"]), "binding": "approved" if a["max_qty"] < own["qty"] else "held", "limits": {}}


def _market(conn, symbol: str) -> str:
    return conn.execute("SELECT market FROM security_master WHERE symbol = %s ORDER BY as_of DESC LIMIT 1", (symbol,)).fetchone()["market"]


# ───────────── 화면 ─────────────
def page(conn, now: datetime) -> dict:
    run = forecast_view.latest(conn)
    out = {"at": now, "day": None, "past": _records(conn, "a.trade_date < %s", (run["trade_date"],)) if run else [], "gate": _gate(conn, now, run)}
    if run is None or not forecast_view.is_current(conn, run, now):
        return out
    w, s = window(conn, run), state(conn)
    return out | {"day": run["trade_date"], "phase": phase(w, now), **w, "saved_at": run["saved_at"], "halt": s if s["state"] != "OK" else None, "no_buy": no_buy(conn, run), "room": room(conn, run),
                  "buys": buys(conn, run), "sells": sells(conn, run), "given": _records(conn, "a.trade_date = %s", (run["trade_date"],))}


def _records(conn, where: str, args: tuple) -> list[dict]:
    return conn.execute("SELECT a.id, a.trade_date AS day, a.symbol, a.side, a.max_qty, a.price_bound::int AS bound, a.kind, a.granted_by AS by, a.granted_at AS at, a.revoked_at, a.seen->>'name' AS name, "
                        "c.at AS checked_at, c.reason, c.price, c.qty, c.binding FROM approval a LEFT JOIN approval_check c ON c.approval_id = a.id "
                        f"WHERE {where} ORDER BY a.trade_date DESC, a.id DESC LIMIT {PAST}", args).fetchall()


def _gate(conn, now: datetime, run: dict | None) -> list[dict]:
    """실계좌 주문을 시작하기 전에 채워야 하는 것. 여기서 켜고 끄지 않는다."""
    seen = scorecard.progress(conn, run["version"], now) if run else None
    trade = book.run_now(conn)
    test = paper.checks(conn, trade)["rows"] if trade and trade["kind"] == "PAPER" else []
    n = conn.execute("SELECT count(DISTINCT a.trade_date) AS n FROM approval a JOIN approval_check c ON c.approval_id = a.id WHERE c.reason IS DISTINCT FROM %s", (LATE,)).fetchone()["n"]
    return [{"id": "observe", "value": sum(bool(c["ok"]) for c in seen["checks"]) if seen else 0, "need": 4}, {"id": "paper", "value": sum(bool(c["ok"]) for c in test), "need": 5},
            {"id": "practice", "value": n, "need": None}, {"id": "sender", "value": 0, "need": 1}]


def todo(conn, now: datetime) -> tuple[str, str] | None:
    """홈의 확인할 일. 확인할 시간이 지났는데 아무것도 적히지 않은 오늘의 승인"""
    if db.demo_now(conn):                  # 예시 자료에는 확인할 프로그램이 없다
        return None
    n = conn.execute("SELECT count(*) AS n FROM approval a LEFT JOIN approval_check c ON c.approval_id = a.id WHERE a.trade_date = %s AND a.revoked_at IS NULL AND a.expires_at < %s "
                     "AND (c.approval_id IS NULL OR c.reason = %s)", (now.date(), now, LATE)).fetchone()["n"]
    return ("승인 종목 주문 직전 확인 누락", f"{n}건 · 잔고·현재가 수신 프로그램 상태 확인 필요") if n else None
