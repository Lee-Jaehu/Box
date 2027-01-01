"""주문 프로그램. 계속 켜 두면 정한 시각에 팔고 사고, 체결을 확인하고, 남은 주문을 취소한다.

다음에 할 일은 언제나 DB에 적힌 상태와 지금 시각으로만 정한다. 그래서 어디서 꺼져도 다시 켜면 이어진다.
지키는 것: 주문은 한 번만 보낸다. 들어갔는지 모르는 주문이 있으면 새 주문을 보내지 않는다. 감시 프로그램(guard.py)의 소식이 없으면 보내지 않는다.
이상을 찾으면 스스로 상태를 바꾸지 않고 감시에 정지를 요청한다. 처리되기 전이라도 요청한 순간부터 주문은 나가지 않는다.
"""

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta

from psycopg.types.json import Jsonb

from .. import cal, db
from ..config import redact
from ..http import ApiError
from ..jobs import NotReady
from ..model.rules import FEE, VALUE_SHARE
from ..prices import StaleData
from . import book, plan
from .base import CLOSE, FIRST, LAST, OVER, PLAN, READY, SECOND, TOO_OLD, USER_HALT, WAITED, Program, code
from .broker import BEFORE, Ask, PaperBroker, Refused, Row, Unclear, plain

log = logging.getLogger("stockdash")

JUDGED = timedelta(seconds=30)     # 판정한 지 이보다 지났으면 보내지 않는다
FRESH = timedelta(seconds=60)      # 이보다 오래된 호가로는 주문하지 않는다
MATCH = (timedelta(seconds=5), timedelta(seconds=60))                              # 답을 못 받은 주문을 찾을 때 보는 시각: 보낸 때의 5초 전부터 60초 뒤까지
LOOKS, LOOK_FOR = 4, timedelta(minutes=2)                                          # 네 번, 2분 동안 찾아도 없으면 사람이 확인한다
LOST_FOR = timedelta(minutes=10)   # 들어갔는지 모르는 채로 이만큼 지나면 모두 멈춘다
SYNC = timedelta(seconds=3)
AGAIN = timedelta(seconds=15)      # 취소를 다시 요청하는 간격
RENEW = timedelta(minutes=2)       # 토큰을 새로 받는 간격
ATTEMPTS = 3
STEPS_DOWN = 2                     # 두 번째 매도는 매수 1호가보다 두 호가 낮게
NO_GUARD = "감시 프로그램 신호 없음"


class Trader(Program):
    name, title, lock = "ORDER", "주문", "paper"
    ASKS = ("START", "END", "SKIP", "NOT_SENT")

    def __init__(self, conn, broker: PaperBroker, *, planner: Callable = plan.make, **kw):
        super().__init__(conn, broker, **kw)
        self.planner = planner
        self.synced: datetime | None = None
        self.replan: datetime | None = None
        self.renewed: datetime | None = None

    def start(self) -> None:
        """꺼져 있던 사이를 정리한다. 보내지 않은 주문은 버리고, 답을 못 받은 주문은 다시 보내지 않고 찾는다."""
        for o in book.unfinished(self.conn):
            if o["status"] == "SAVED":
                book.mark(self.conn, o["id"], "NOT_SENT", self.now(), note="보내기 전에 프로그램이 꺼짐")
            elif o["status"] == "SENT":
                self._lost(o, "답을 받기 전에 프로그램이 꺼짐")
        self.beat()

    # ───────────── 한 걸음 ─────────────
    def _step(self) -> float:
        guard = self.partner()
        self._token(guard)
        if self._pressed():                          # 감시가 꺼져 있어도 취소는 한다
            self._cancel(book.unfinished(self.conn), self.now())
        for a in book.asks(self.conn):
            if a["kind"] in self.ASKS:
                self._ask(a)
        run, now = book.run_now(self.conn), self.now()
        self._sync(now)
        if run is None:
            return 5
        book.adopt(self.conn, run, now)
        day = cal.get(self.conn, now.date())
        if not day["is_open"] or now < day["open_at"] - PLAN:
            return 5
        today, info = day["trade_date"], book.day_of(self.conn, run, day["trade_date"])
        if info is None:
            if now >= day["close_at"] or not self._plan(run, day, now):
                return 5
            info = book.day_of(self.conn, run, today)
        if info["done_at"]:                          # 감시가 마감 대조를 끝냈다
            if run["closing_at"] and not book.held(self.conn, run) and not book.unfinished(self.conn):
                book.end(self.conn, run, now)
            return 5
        if now < day["open_at"] - READY or now >= day["close_at"] + OVER:
            return 5
        if self._trade(run, day, info, now):
            return 0
        return 1 if book.unfinished(self.conn) or self._soon(day, now) else 5

    @staticmethod
    def _soon(day: dict, now: datetime) -> bool:
        return any(t - timedelta(seconds=10) <= now < t for t in (day["open_at"] + FIRST, day["open_at"] + SECOND, day["close_at"] - CLOSE[0], day["close_at"] - CLOSE[1]))

    def _token(self, guard: dict | None) -> None:
        """감시가 쓸 토큰이 없거나 막혔으면 받아 둔다."""
        if guard and guard["needs"] and (self.renewed is None or self.now() - self.renewed >= RENEW):
            self.renewed = self.now()
            self.broker.token(renew=guard["needs"] == "NEW_TOKEN")

    def _pressed(self) -> bool:
        s = book.state(self.conn)
        return "" in book.halting(self.conn) or s["state"] == "FULL_HALT" and USER_HALT in s["reasons"]

    def _closed(self, info: dict) -> str | None:
        """지금 새 주문을 보낼 수 없는 까닭. DB도 보내기 직전에 같은 것을 본다."""
        guard = self.partner()
        if book.state(self.conn)["state"] == "FULL_HALT" or book.halting(self.conn):
            return "전체 정지"
        if guard is None or not guard["ready"]:
            return NO_GUARD if guard is None else "감시 프로그램의 증권사 조회 실패"
        if guard["code"] != self.code:
            return "주문과 감시 프로그램의 버전이 다름"
        return None if info["checked_at"] else "계좌 대조 전"

    def stop(self, reason: str) -> None:
        """감시에 정지를 요청한다. 같은 까닭으로 이미 멈췄거나 요청했으면 다시 하지 않는다."""
        if reason not in book.state(self.conn)["reasons"] and reason not in book.halting(self.conn):
            log.error("모의투자 정지 요청: %s", reason)
            book.ask_halt(self.conn, reason, self.now())

    # ───────────── 화면과 명령의 요청 ─────────────
    def _ask(self, a: dict) -> None:
        if self.now() - a["at"] > WAITED:                # 꺼져 있던 동안 쌓인 요청. 그때의 판단이 지금도 맞는지 알 수 없다
            book.answer(self.conn, a, False, TOO_OLD, self.now())
            return
        try:
            ok, text = True, getattr(self, "_do_" + a["kind"].lower())(a["body"], a["note"] or "")
        except (ApiError, ValueError) as e:
            ok, text = False, redact(str(e), self.secrets)[:200]
        book.answer(self.conn, a, ok, text, self.now())

    def _do_start(self, body: dict, note: str) -> str:
        from .drill import missing
        if book.run_now(self.conn):
            raise ValueError("이미 운용 중인 전략이 있음")
        if book.unfinished(self.conn):
            raise ValueError("끝나지 않은 주문이 있음")
        if self.code != code():
            raise ValueError("프로그램 파일이 바뀌었음. 주문과 감시 프로그램을 다시 켠 뒤 시작")
        if (guard := self.partner()) is None or guard["code"] != self.code:
            raise ValueError("감시 프로그램이 꺼져 있거나 버전이 다름")
        if left := missing(self.conn):
            raise ValueError(f"고장 훈련 미통과: {', '.join(left)}")
        now = self.now()
        pick = next((c for c in plan.choices(self.conn, now) if c["id"] == body.get("strategy")), None)
        if pick is None:
            raise ValueError("고를 수 없는 전략")
        have, today = self._call("holdings"), now.date()
        if have["rows"]:
            raise ValueError(f"모의 계좌에 보유 종목 {len(have['rows'])}개가 있음. 모두 정리한 뒤 시작")
        if cal.get(self.conn, today)["is_open"] and book.strangers(self.conn, today, self._call("orders", today)):
            raise ValueError("오늘 이 프로그램 밖에서 낸 주문이 있음. 다음 거래일에 시작")
        slot = plan.LIMIT.per_symbol
        capital = min(plan.LIMIT.total, have["cash"] // slot * slot)
        if capital < slot:
            raise ValueError(f"모의 계좌의 현금이 {slot:,}원보다 적음")
        kind = "PAPER" if pick["ready"] else "PRACTICE"
        with self.conn.transaction():
            book.start(self.conn, pick["id"], pick["name"], kind, capital, slot, {"checks": pick["checks"]}, today, now)
            if kind == "PAPER":
                self.conn.execute("INSERT INTO stage_history (version, stage, reason, evidence, decided_by, at) VALUES (%s, 'PAPER', '관찰 조건을 채워 모의투자를 시작함', %s, 'USER', %s)",
                                  (pick["id"].split(":", 1)[1], Jsonb({"checks": pick["checks"]}), now))
        return "모의투자 시작" if kind == "PAPER" else "연습 시작"

    def _do_end(self, body: dict, note: str) -> str:
        run = self._need_run()
        if not body.get("now"):
            book.closing(self.conn, run, self.now())
            self._drop_buys(run, "모의투자 종료 중")
            if not book.held(self.conn, run) and not book.unfinished(self.conn) and ((d := book.day_of(self.conn, run, self.now().date())) is None or d["done_at"]):
                book.end(self.conn, run, self.now())
                return "종료"
            return "종료 예약. 보유 종목은 다음 매도 시각에 모두 매도"
        if book.unfinished(self.conn):
            raise ValueError("끝나지 않은 주문이 있음. 취소된 뒤 다시 요청")
        n = len(book.held(self.conn, run))
        book.end(self.conn, run, self.now())
        return f"즉시 종료. 매도하지 않은 {n}종목은 성적에서 제외" if n else "종료"

    def _do_skip(self, body: dict, note: str) -> str:
        run, today = self._need_run(), self.now().date()
        symbol = str(body.get("symbol"))
        if any(o["symbol"] == symbol and o["side"] == "BUY" and o["status"] != "NOT_SENT" for o in book.orders(self.conn, run, today)):
            raise ValueError("이미 주문한 종목")
        if not book.skip(self.conn, run, today, symbol, "BUY", "직접 제외"):
            raise ValueError("오늘의 매수 계획에 없는 종목")
        return "오늘 매수에서 제외"

    def _do_not_sent(self, body: dict, note: str) -> str:
        """사람이 증권사 앱에서 주문이 없는 것을 보고 누른다. 그래도 한 번 더 찾아보고 없을 때만 바꾼다."""
        self._sync(self.now(), force=True)
        o = next((o for o in book.unfinished(self.conn) if o["id"] == body.get("order")), None)
        if o is None or o["status"] != "NEEDS_USER":
            raise ValueError("확인을 기다리는 주문이 아님")
        if self._matches(o, self._call("orders", o["day"])):
            raise ValueError("주문 내역에 같은 주문이 있음")
        book.mark(self.conn, o["id"], "NOT_SENT", self.now(), note="접수되지 않은 것을 직접 확인")
        return "접수되지 않은 주문으로 기록"

    def _need_run(self) -> dict:
        if (run := book.run_now(self.conn)) is None:
            raise ValueError("운용 중인 전략이 없음")
        return run

    # ───────────── 하루 ─────────────
    def _plan(self, run: dict, day: dict, now: datetime) -> bool:
        late = now >= day["open_at"] + FIRST
        if self.replan and now < self.replan and not late:
            return False
        today = day["trade_date"]
        try:
            rows, no_buy = self.planner(self.conn, run, today, book.held(self.conn, run), late)
        except (NotReady, StaleData, ValueError) as e:
            if not late:
                self.replan, self.note = now + timedelta(minutes=1), f"계획 대기: {e}"
                return False
            rows, no_buy = [], f"계획을 세우지 못함: {e}"
            db.alert(self.conn, "ACTION", "모의투자: 오늘의 계획을 세우지 못했습니다")
        book.save_plan(self.conn, run, today, rows, no_buy, now)
        self.replan = None
        log.info("모의투자 계획 %s: 매수 %s, 매도 %s", today, sum(r["side"] == "BUY" for r in rows), sum(r["side"] == "SELL" for r in rows))
        return True

    # ───────────── 주문 상태 맞추기 ─────────────
    def _sync(self, now: datetime, force: bool = False) -> None:
        todo = book.unfinished(self.conn)
        if not todo or not force and self.synced and now - self.synced < SYNC:
            return
        for day in sorted({o["day"] for o in todo}):
            rows = self._call("orders", day)
            now = self.now()
            by_no, over = {plain(r.no): r for r in rows}, now >= cal.get(self.conn, day)["close_at"] + OVER
            for o in [o for o in todo if o["day"] == day]:
                if o["status"] in book.LOST:
                    self._find(o, rows, now)
                    continue
                if not (r := by_no.get(plain(o["broker_no"]))):
                    if o["status"] in book.LIVE and now - o["sent_at"] > LOOK_FOR:
                        self.stop("접수된 주문이 주문 내역에 없음")
                    continue
                book.absorb(self.conn, o, r, now)
                if over and r.left > 0 and book.get(self.conn, o["id"])["filled"] == r.filled:         # 그날 주문은 장이 끝나면 없어진다
                    book.mark(self.conn, o["id"], "CANCELED", now, canceled=o["qty"] - r.filled - r.rejected, note="장 마감으로 소멸")
                    book.event(self.conn, o["id"], "EXPIRED", {"left": r.left}, now)
        self.synced = self.now()

    def _matches(self, o: dict, rows: list[Row]) -> list[Row]:
        """답을 못 받은 주문일 수 있는 것: 종목, 방향, 수량, 가격이 같고 보낸 시각과 가깝고 다른 주문과 이어지지 않은 것"""
        lo, hi = o["sent_at"] - MATCH[0], o["sent_at"] + MATCH[1]
        return [r for r in book.strangers(self.conn, o["day"], rows) if (r.symbol, r.side, r.qty, r.price) == (o["symbol"], o["side"], o["qty"], o["price"]) and (r.at is None or lo <= r.at <= hi)]

    def _find(self, o: dict, rows: list[Row], now: datetime) -> None:
        found = self._matches(o, rows)
        if len(found) == 1:
            book.absorb(self.conn, o, found[0], now)
            return
        if len(found) > 1:
            if o["status"] == "UNKNOWN":
                book.mark(self.conn, o["id"], "NEEDS_USER", now, note="같은 주문이 둘 이상 있음")
            self.stop("중복 주문 의심")
            return
        book.event(self.conn, o["id"], "LOOKED", {}, now)
        if o["status"] == "UNKNOWN" and now - o["sent_at"] >= LOOK_FOR and len(book.events(self.conn, o["id"], "LOOKED")) >= LOOKS:
            book.mark(self.conn, o["id"], "NEEDS_USER", now, note="주문 내역에서 찾지 못함")
            db.alert(self.conn, "ACTION", "모의투자: 접수 여부를 직접 확인할 주문이 있습니다")
        if now - o["sent_at"] >= LOST_FOR:
            self.stop("접수 미확인 10분 초과")

    def _lost(self, o: dict, why: str) -> None:
        book.mark(self.conn, o["id"], "UNKNOWN", self.now(), note=why[:200])
        book.event(self.conn, o["id"], "UNKNOWN", {"why": why}, self.now())

    def _cancel(self, orders: list[dict], now: datetime) -> bool:
        """남은 수량을 모두 취소한다. 요청만 하고, 취소됐는지는 주문 내역으로 확인한다."""
        did = False
        for o in orders:
            if o["status"] not in book.LIVE:
                continue
            asked = book.events(self.conn, o["id"], "CANCEL")
            if asked and now - asked[-1] < AGAIN:
                continue
            if o["status"] != "CANCELING":
                book.mark(self.conn, o["id"], "CANCELING", now)
            book.event(self.conn, o["id"], "CANCEL", {}, now)
            did = True
            try:
                self.broker.cancel(o["broker_org"] or "", o["broker_no"])
            except (Refused, Unclear) as e:          # 이미 체결됐거나 답이 없다. 다음 조회가 말해 준다
                book.event(self.conn, o["id"], "CANCEL_FAILED", {"why": redact(str(e), self.secrets)[:200]}, self.now())
        return did

    # ───────────── 주문 ─────────────
    def _trade(self, run: dict, day: dict, info: dict, now: datetime) -> bool:
        """지금 할 주문이나 취소를 하나 한다. 했으면 참"""
        today, rows = day["trade_date"], book.plan(self.conn, run, day["trade_date"])
        orders = book.orders(self.conn, run, today)
        by = {(p["symbol"], p["side"]): [o for o in orders if (o["symbol"], o["side"]) == (p["symbol"], p["side"])] for p in rows}
        times = {"OPEN": tuple(day["open_at"] + t for t in (FIRST, SECOND, LAST)), "CLOSE": tuple(day["close_at"] - t for t in CLOSE)}
        closed = self._closed(info)
        stop = closed is not None or any(o["status"] in book.LOST for o in orders)
        for part, (first, second, last) in times.items():
            mine = [p for p in rows if p["part"] == part]
            if not mine or now < first:
                continue
            if now >= last:
                self._too_late(run, today, mine, by, info, closed)
                if self._cancel([o for p in mine for o in by[p["symbol"], p["side"]]], now):
                    return True
                continue
            sells = [p for p in mine if p["side"] == "SELL"]
            if now >= second and self._cancel([o for p in sells for o in by[p["symbol"], "SELL"] if o["created_at"] < second], now):
                return True
            if stop:
                continue
            for p in sells:
                if self._sell(run, today, p, by[p["symbol"], "SELL"], second if now >= second else first, now >= second):
                    return True
            for p in mine:
                if p["side"] == "BUY" and p["result"] is None and self._buy(run, today, p, by[p["symbol"], "BUY"], info):
                    return True
        return False

    def _too_late(self, run: dict, today: date, rows: list[dict], by: dict, info: dict, closed: str | None) -> None:
        s = book.state(self.conn)["state"]
        for p in rows:
            if p["result"] is None and all(o["status"] == "NOT_SENT" for o in by[p["symbol"], p["side"]]):
                buy = p["side"] == "BUY"
                book.skip(self.conn, run, today, p["symbol"], p["side"], closed or ("매수 정지" if buy and s == "BUY_HALT" else info["no_buy"] if buy and info["no_buy"] else "주문 시간 지남"))

    def _drop_buys(self, run: dict, why: str) -> None:
        today = self.now().date()
        done = {o["symbol"] for o in book.orders(self.conn, run, today) if o["side"] == "BUY" and o["status"] != "NOT_SENT"}
        for p in book.plan(self.conn, run, today):
            if p["side"] == "BUY" and p["symbol"] not in done:
                book.skip(self.conn, run, today, p["symbol"], "BUY", why)

    def _quote(self, symbol: str, side: str) -> Ask | None:
        """주문에 쓸 호가. 오래됐으면 이번에는 넘기고 다음에 다시 본다."""
        q = self._call("ask", symbol)
        return q if q.at and self.now() - q.at <= FRESH and (q.ask if side == "BUY" else q.bid) > 0 else None

    def _market(self, symbol: str, today: date) -> str:
        return self.conn.execute("SELECT market FROM security_master WHERE symbol = %s AND as_of <= %s ORDER BY as_of DESC LIMIT 1", (symbol, today)).fetchone()["market"]

    def _sell(self, run: dict, today: date, p: dict, done: list[dict], since: datetime, second: bool) -> bool:
        if any(o["status"] in book.OPEN or o["status"] != "NOT_SENT" and o["created_at"] >= since for o in done) or len(done) >= ATTEMPTS:
            return False
        own = next((h for h in book.held(self.conn, run) if h["symbol"] == p["symbol"]), None)
        if own is None:
            return False
        at = self.now()
        if (q := self._quote(p["symbol"], "SELL")) is None:
            return False
        price = q.bid
        if second:
            market = self._market(p["symbol"], today)
            for _ in range(STEPS_DOWN):
                price -= self.rules.tick(price - 1, today, market)
            low = int(self.rules.limits(q.base, today, market)[0]) if q.base else q.bid      # 기준가를 모르면 하한가도 모르므로 매수 1호가로 낸다
            price = max(price, low)
        return self._place(run, today, p, len(done) + 1, own["qty"], price, {"held": own["qty"]}, "held", at)

    def _buy(self, run: dict, today: date, p: dict, done: list[dict], info: dict) -> bool:
        if info["no_buy"] or book.state(self.conn)["state"] != "OK" or any(o["status"] != "NOT_SENT" for o in done) or len(done) >= ATTEMPTS:
            return False
        at = self.now()
        if (q := self._quote(p["symbol"], "BUY")) is None:
            return False
        why = "매도 1호가가 매수 상한 초과" if q.ask > p["cap"] else "전일 종가 대비 하락폭 초과" if p["low"] and q.ask < p["low"] else None
        if why:
            return book.skip(self.conn, run, today, p["symbol"], "BUY", why)
        money, slots = book.room(self.conn, run, today)
        if not slots:
            return book.skip(self.conn, run, today, p["symbol"], "BUY", "빈자리 없음")
        last = cal.prev_open(self.conn, today)
        limits = {"symbol": run["per_symbol"], "total": money, "cash": self._call("cash", p["symbol"], q.ask),
                  "volume": int(book.turnover(self.conn, [p["symbol"]], last).get(p["symbol"], 0) * VALUE_SHARE)}
        binding = min(limits, key=limits.get)
        qty = int(limits[binding] // (q.ask * (1 + FEE)))
        if qty < 1:
            return book.skip(self.conn, run, today, p["symbol"], "BUY", "한도 안에서 1주를 살 수 없음")
        return self._place(run, today, p, len(done) + 1, qty, q.ask, limits, binding, at)

    def _place(self, run: dict, today: date, p: dict, attempt: int, qty: int, price: int, limits: dict, binding: str, judged: datetime) -> bool:
        """적고, 확인하고, 한 번만 보낸다. 적은 뒤 꺼지면 보내지 않은 것이 확실하고, 보낸 뒤 꺼지면 찾아야 하는 주문이 된다."""
        self.broker.ready()                          # 토큰과 차례를 먼저 받는다. DB가 확인한 뒤에는 기다리지 않고 보낸다
        order = book.create(self.conn, run, today, p, attempt, qty, price, limits, binding, judged)
        now = self.now()
        try:
            if now - judged > JUDGED:
                raise book.Blocked("판정 뒤 30초 초과")
            if not book.claim(self.conn, order, now):
                return True
        except book.Blocked as e:
            book.mark(self.conn, order, "NOT_SENT", now, note=str(e))
            return True
        o = {"id": order, "qty": qty}
        try:
            org, no = self.broker.order(p["side"], p["symbol"], qty, price)
        except Refused as e:
            text = redact(str(e).split("] ", 1)[-1], self.secrets)
            book.refused(self.conn, o, e.code, text, self.now())
            if e.code in BEFORE and e.code != "EGW00201":                # 토큰만 새로 받는다. 이 주문은 다시 보내지 않는다
                self.broker.token(renew=True)
            return True
        except Unclear as e:
            self._lost(o, redact(str(e), self.secrets))
            return True
        self.contact, self.away = self.now(), None
        book.accepted(self.conn, order, org, no, self.now())
        return True
