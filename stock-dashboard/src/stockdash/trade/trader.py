"""주문 프로그램. 계속 켜 두면 정한 시각에 팔고 사고, 체결을 확인하고, 모의 계좌와 수량을 맞춰 본다.

다음에 할 일은 언제나 DB에 적힌 상태와 지금 시각으로만 정한다. 그래서 어디서 꺼져도 다시 켜면 이어진다.
지키는 것: 주문은 한 번만 보낸다. 들어갔는지 모르는 주문이 있으면 새 주문을 보내지 않는다. 수량이 다르면 모두 멈춘다.
"""

import logging
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta

from psycopg.types.json import Jsonb

from .. import cal, db
from ..config import KST, redact
from ..http import ApiError
from ..jobs import NotReady
from ..model.rules import FEE, VALUE_SHARE, MarketRules
from ..prices import StaleData
from . import book, plan
from .broker import BEFORE, Ask, PaperBroker, Refused, Row, Unclear, plain

log = logging.getLogger("stockdash")

PLAN = timedelta(minutes=50)       # 개장 50분 전부터 계획을 세운다. 07:30에 받는 거래 제한과 공시가 들어온 뒤다
READY = timedelta(minutes=20)      # 개장 20분 전에 계좌와 맞춰 본다
FIRST, SECOND, LAST = (timedelta(minutes=m) for m in (10, 15, 20))                 # 개장 뒤: 첫 주문, 남은 매도 다시, 모두 취소
CLOSE = tuple(timedelta(minutes=m) for m in (20, 15, 11))                          # 마감 전: 같은 순서. 동시호가가 시작되기 전에 끝난다
OVER = timedelta(minutes=10)       # 마감 10분 뒤에 마지막으로 맞춰 보고 하루를 닫는다
JUDGED = timedelta(seconds=30)     # 판정한 지 이보다 지났으면 보내지 않는다
FRESH = timedelta(seconds=60)      # 이보다 오래된 호가로는 주문하지 않는다
MATCH = (timedelta(seconds=5), timedelta(seconds=60))                              # 답을 못 받은 주문을 찾을 때 보는 시각: 보낸 때의 5초 전부터 60초 뒤까지
LOOKS, LOOK_FOR = 4, timedelta(minutes=2)                                          # 네 번, 2분 동안 찾아도 없으면 사람이 확인한다
LOST_FOR = timedelta(minutes=10)   # 들어갔는지 모르는 채로 이만큼 지나면 모두 멈춘다
AWAY = timedelta(seconds=30)       # 증권사와 이만큼 끊기면 모두 멈춘다
RECON = timedelta(minutes=10)
SYNC = timedelta(seconds=3)
AGAIN = timedelta(seconds=15)      # 취소를 다시 요청하는 간격
LOSS = 0.02                        # 하루에 운용 금액의 2%를 잃으면 그날은 더 사지 않는다
WAITED = timedelta(minutes=10)     # 정지 말고는 이보다 오래된 요청을 따르지 않는다
ATTEMPTS = 3
STEPS_DOWN = 2                     # 두 번째 매도는 매수 1호가보다 두 호가 낮게


class Trader:
    def __init__(self, conn, broker: PaperBroker, *, now: Callable[[], datetime] = lambda: datetime.now(KST), sleep: Callable[[float], None] = time.sleep,
                 planner: Callable = plan.make, tell: Callable[[str, str], object] | None = None, secrets: list[str] = (), rules: MarketRules | None = None):
        self.conn, self.broker, self.now, self.sleep, self.planner, self.tell = conn, broker, now, sleep, planner, tell
        self.secrets, self.rules = list(secrets), rules or MarketRules()
        self.contact: datetime | None = None         # 증권사가 마지막으로 답한 시각
        self.away: datetime | None = None            # 끊긴 시각
        self.failed: datetime | None = None          # 마지막으로 실패한 시각
        self.synced: datetime | None = None
        self.replan: datetime | None = None
        self.note: str | None = None

    # ───────────── 반복 ─────────────
    def run(self) -> None:
        with db.lock(self.conn, "paper"):
            log.info("모의투자 주문 프로그램을 시작합니다")
            self.recover()
            while True:
                try:
                    wait = self.step()
                except cal.CalendarGap as e:
                    log.error("모의투자: %s", e)
                    wait = 60
                self.sleep(wait)

    def recover(self) -> None:
        """꺼져 있던 사이를 정리한다. 보내지 않은 주문은 버리고, 답을 못 받은 주문은 다시 보내지 않고 찾는다."""
        for o in book.unfinished(self.conn):
            if o["status"] == "SAVED":
                book.mark(self.conn, o["id"], "NOT_SENT", self.now(), note="보내기 전에 프로그램이 꺼짐")
            elif o["status"] == "SENT":
                self._lost(o, "답을 받기 전에 프로그램이 꺼짐")

    def step(self) -> float:
        """한 가지 일을 하고 다음까지 쉴 시간(초)을 돌려준다."""
        self.note = None
        try:
            wait = self._step()
        except ApiError as e:
            wait = self._failed(e)
        except book.Mismatch as e:
            self.halt("FULL_HALT", f"주문 내역 불일치: {e}")
            wait = 5
        book.beat(self.conn, self.now(), self.contact, self.away is None, self.note)
        return wait

    def _step(self) -> float:
        for a in book.asks(self.conn):
            self._ask(a)
        run, now = book.run_now(self.conn), self.now()
        self._sync(now)
        if run is None:
            return 5
        day = cal.get(self.conn, now.date())
        if not day["is_open"] or now < day["open_at"] - PLAN:
            return 5
        today, info = day["trade_date"], book.day_of(self.conn, run, day["trade_date"])
        if info is None:
            if now >= day["close_at"] or not self._plan(run, day, now):
                return 5
            info = book.day_of(self.conn, run, today)
        if info["done_at"] or now < day["open_at"] - READY:
            return 5
        if now >= day["close_at"] + OVER:
            self._finish(run, today)
            return 5
        stopped = book.state(self.conn)["state"] == "FULL_HALT"
        if info["checked_at"] is None and not stopped and not self._check(run, today, "개장 전" if now < day["open_at"] else "주문 전"):
            return 5
        if self._trade(run, day, info, now):
            return 0
        self._routine(run, today, now)
        return 1 if book.unfinished(self.conn) or self._soon(day, now) else 5

    @staticmethod
    def _soon(day: dict, now: datetime) -> bool:
        return any(t - timedelta(seconds=10) <= now < t for t in (day["open_at"] + FIRST, day["open_at"] + SECOND, day["close_at"] - CLOSE[0], day["close_at"] - CLOSE[1]))

    # ───────────── 증권사와의 연결 ─────────────
    def _call(self, name: str, *args):
        """조회 하나. 끊긴 시간을 잰다."""
        try:
            out = getattr(self.broker, name)(*args)
        except ApiError as e:
            if e.code == "NETWORK" or e.code.startswith("HTTP5"):
                now = self.now()
                self.away = self.away if self.away and self.failed and now - self.failed < timedelta(minutes=1) else now
                self.failed = now
            raise
        self.contact, self.away = self.now(), None
        return out

    def _failed(self, e: ApiError) -> float:
        self.note = redact(str(e), self.secrets)[:200]
        log.error("모의투자 조회 실패: %s", self.note)
        if self.away and self.now() - self.away >= AWAY and book.run_now(self.conn):
            self.halt("FULL_HALT", "증권사 연결 끊김")
        return 3

    # ───────────── 정지 ─────────────
    def halt(self, new: str, reason: str) -> None:
        s = book.state(self.conn)
        if reason in s["reasons"] or s["state"] == "FULL_HALT" and new == "BUY_HALT":
            return
        now = self.now()
        both = s["reasons"] + [reason] if s["state"] != "OK" else [reason]
        book.set_state(self.conn, new, both, now)
        word = "전체 정지" if new == "FULL_HALT" else "매수 정지"
        log.error("모의투자 %s: %s", word, reason)
        db.alert(self.conn, "CRITICAL" if new == "FULL_HALT" else "ACTION", f"모의투자 {word}: {reason}")
        if new == "FULL_HALT" and self.tell:
            try:
                self.tell("모의투자 전체 정지", "모의투자가 멈췄습니다. 이유와 해제는 대시보드에서 확인하세요.\n")
            except OSError as e:                     # 메일을 못 보내도 정지는 이미 저장했다
                log.error("모의투자 알림 메일 실패: %s", type(e).__name__)

    # ───────────── 화면과 명령의 요청 ─────────────
    def _ask(self, a: dict) -> None:
        if a["kind"] != "HALT" and self.now() - a["at"] > WAITED:                # 꺼져 있던 동안 쌓인 요청. 그때의 판단이 지금도 맞는지 알 수 없다
            book.answer(self.conn, a, False, "요청 뒤 10분이 지나 처리하지 않음", self.now())
            return
        try:
            ok, text = True, getattr(self, "_do_" + a["kind"].lower())(a["body"], a["note"] or "")
        except (ApiError, ValueError) as e:
            ok, text = False, redact(str(e), self.secrets)[:200]
        book.answer(self.conn, a, ok, text, self.now())

    def _do_halt(self, body: dict, note: str) -> str:
        self.halt("FULL_HALT", "직접 정지")
        self._cancel(book.unfinished(self.conn), self.now())
        return "전체 정지, 미체결 주문 취소 요청"

    def _do_start(self, body: dict, note: str) -> str:
        from .drill import missing
        if book.run_now(self.conn):
            raise ValueError("이미 운용 중인 전략이 있음")
        if book.unfinished(self.conn):
            raise ValueError("끝나지 않은 주문이 있음")
        if left := missing(self.conn):
            raise ValueError(f"고장 훈련 미통과: {', '.join(left)}")
        now = self.now()
        pick = next((c for c in plan.choices(self.conn, now) if c["id"] == body.get("strategy")), None)
        if pick is None:
            raise ValueError("고를 수 없는 전략")
        have, today = self._call("holdings"), now.date()
        if have["rows"]:
            raise ValueError(f"모의 계좌에 보유 종목 {len(have['rows'])}개가 있음. 모두 정리한 뒤 시작")
        if cal.get(self.conn, today)["is_open"] and self._strangers(today, self._call("orders", today)):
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
            if book.state(self.conn)["state"] == "BUY_HALT":
                book.set_state(self.conn, "OK", [], now)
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

    def _do_release(self, body: dict, note: str) -> str:
        s, run, now = book.state(self.conn), book.run_now(self.conn), self.now()
        if s["state"] == "OK":
            raise ValueError("정지 상태가 아님")
        if len(note.strip()) < 5:
            raise ValueError("해제 사유를 5자 이상 적어야 함")
        if run and s["state"] == "FULL_HALT":
            self._sync(now, force=True)
            if any(o["status"] in book.LOST for o in book.unfinished(self.conn)):
                raise ValueError("접수 여부를 모르는 주문이 남아 있음")
            today = now.date()
            rows, have = self._call("orders", today) if cal.get(self.conn, today)["is_open"] else [], self._call("holdings")
            strange = self._strangers(today, rows)
            items = self._compare(run, have)
            wrong = [i for i in items if i["mine"] != i["broker"]]
            if wrong and not body.get("adopt"):
                raise ValueError(f"수량이 다른 종목이 {len(wrong)}개 남아 있음")
            for i in wrong:
                if not i["mine"] or not i["broker"]:
                    raise ValueError("한쪽에만 있는 종목은 수량을 맞출 수 없음. 즉시 종료한 뒤 계좌를 정리하고 다시 시작")
            with self.conn.transaction():
                for i in wrong:
                    book.adopt(self.conn, run, i["symbol"], i["broker"], now)
                for r in strange:
                    book.event(self.conn, None, "STRANGER", {"day": str(today), "no": r.no}, now)
                book.recon(self.conn, run, today, "해제", self._compare(run, have), 0, now)
        book.set_state(self.conn, "OK", [], now, "USER", note.strip())
        return "정지 해제"

    def _need_run(self) -> dict:
        if (run := book.run_now(self.conn)) is None:
            raise ValueError("운용 중인 전략이 없음")
        return run

    # ───────────── 하루 ─────────────
    def _plan(self, run: dict, day: dict, now: datetime) -> bool:
        late = now >= day["open_at"] + FIRST
        if self.replan and now < self.replan and not late:
            return False
        s, today = book.state(self.conn), day["trade_date"]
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
        if s["state"] == "BUY_HALT" and s["at"].astimezone(KST).date() < today:           # 매수 정지는 다음 거래일에 풀린다
            book.set_state(self.conn, "OK", [], now)
        log.info("모의투자 계획 %s: 매수 %s, 매도 %s", today, sum(r["side"] == "BUY" for r in rows), sum(r["side"] == "SELL" for r in rows))
        return True

    def _finish(self, run: dict, today: date) -> None:
        """장이 끝난 뒤 마지막으로 맞춰 보고 평가액을 적는다."""
        if book.unfinished(self.conn):
            self._sync(self.now(), force=True)       # 오늘 주문은 장이 끝나 모두 닫힌다. 접수 여부를 모르는 주문만 남는다
        last = book.last_recon(self.conn, run, "마감 뒤")
        if last and self.now() - last < RECON:
            return
        have = self._recon(run, today, "마감 뒤")
        price = {r["symbol"]: r["price"] for r in have["rows"]}
        mine = book.held(self.conn, run)
        if any(h["symbol"] not in price for h in mine):
            return                                   # 전체 정지됐다. 값을 모르는 종목이 있으면 평가액을 적지 않는다
        book.close_day(self.conn, run, today, book.cash(self.conn, run, self.rules), sum(h["qty"] * price[h["symbol"]] for h in mine), have["cash"], self.now())
        if run["closing_at"] and not mine and not book.unfinished(self.conn):
            book.end(self.conn, run, self.now())

    def _check(self, run: dict, today: date, why: str) -> bool:
        """오늘 첫 주문 전의 대조. 수량이 맞아야 주문을 시작한다."""
        if any(o["status"] in book.LOST for o in book.unfinished(self.conn)):
            return False
        self._recon(run, today, why)
        if book.state(self.conn)["state"] == "FULL_HALT":
            return False
        book.checked(self.conn, run, today, self.now())
        return True

    def _routine(self, run: dict, today: date, now: datetime) -> None:
        """체결이 끝난 직후와 10분마다의 대조. 움직이는 주문이 있을 때는 수량이 잠깐 어긋나므로 기다린다."""
        if book.unfinished(self.conn):
            return
        last = book.last_recon(self.conn, run)
        fill = self.conn.execute("SELECT max(f.at) AS at FROM paper_fill f JOIN paper_order o ON o.id = f.order_id WHERE o.run_id = %s", (run["id"],)).fetchone()["at"]
        if last is None or now - last >= RECON or fill and fill > last:
            self._recon(run, today, "체결 뒤" if last and fill and fill > last else "정기")

    # ───────────── 대조 ─────────────
    def _compare(self, run: dict, have: dict) -> list[dict]:
        mine, theirs = {h["symbol"]: h for h in book.held(self.conn, run)}, {r["symbol"]: r for r in have["rows"]}
        return [{"symbol": s, "name": (mine.get(s) or theirs[s])["name"], "mine": mine[s]["qty"] if s in mine else 0, "broker": theirs[s]["qty"] if s in theirs else 0,
                 "price": theirs[s]["price"] if s in theirs else None}
                for s in sorted({*mine, *theirs})]

    def _strangers(self, day: date, rows: list[Row]) -> list[Row]:
        mine = book.known(self.conn, day)
        return [r for r in rows if not r.origin and plain(r.no) not in mine]

    def _recon(self, run: dict, today: date, why: str) -> dict:
        for again in (False, True):
            if again:
                self.sleep(5)                        # 체결과 잔고가 같은 순간에 바뀌지 않을 수 있어 한 번 더 본다
            self._sync(self.now(), force=True)
            rows, have = self._call("orders", today), self._call("holdings")
            items = self._compare(run, have)
            strange = [] if any(o["status"] in book.LOST for o in book.unfinished(self.conn)) else self._strangers(today, rows)
            if not strange and all(i["mine"] == i["broker"] for i in items):
                break
        now = self.now()
        if not book.recon(self.conn, run, today, why, items, len(strange), now):
            if any(i["mine"] != i["broker"] for i in items):
                self.halt("FULL_HALT", "보유 수량 불일치")
            if strange:
                self.halt("FULL_HALT", "프로그램 밖의 주문 발견")
            return have
        price = {r["symbol"]: r["price"] for r in have["rows"]}
        value = book.cash(self.conn, run, self.rules) + sum(h["qty"] * price[h["symbol"]] for h in book.held(self.conn, run))
        if value - book.worth(self.conn, run) <= -LOSS * run["capital"]:
            self.halt("BUY_HALT", "하루 손실 2% 초과")
        return have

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
                        self.halt("FULL_HALT", "접수된 주문이 주문 내역에 없음")
                    continue
                book.absorb(self.conn, o, r, now)
                if over and r.left > 0 and book.get(self.conn, o["id"])["filled"] == r.filled:         # 그날 주문은 장이 끝나면 없어진다
                    book.mark(self.conn, o["id"], "CANCELED", now, canceled=o["qty"] - r.filled - r.rejected, note="장 마감으로 소멸")
                    book.event(self.conn, o["id"], "EXPIRED", {"left": r.left}, now)
        self.synced = self.now()

    def _matches(self, o: dict, rows: list[Row]) -> list[Row]:
        """답을 못 받은 주문일 수 있는 것: 종목, 방향, 수량, 가격이 같고 보낸 시각과 가깝고 다른 주문과 이어지지 않은 것"""
        lo, hi = o["sent_at"] - MATCH[0], o["sent_at"] + MATCH[1]
        return [r for r in self._strangers(o["day"], rows) if (r.symbol, r.side, r.qty, r.price) == (o["symbol"], o["side"], o["qty"], o["price"]) and (r.at is None or lo <= r.at <= hi)]

    def _find(self, o: dict, rows: list[Row], now: datetime) -> None:
        found = self._matches(o, rows)
        if len(found) == 1:
            book.absorb(self.conn, o, found[0], now)
            return
        if len(found) > 1:
            if o["status"] == "UNKNOWN":
                book.mark(self.conn, o["id"], "NEEDS_USER", now, note="같은 주문이 둘 이상 있음")
            self.halt("FULL_HALT", "중복 주문 의심")
            return
        book.event(self.conn, o["id"], "LOOKED", {}, now)
        if o["status"] == "UNKNOWN" and now - o["sent_at"] >= LOOK_FOR and len(book.events(self.conn, o["id"], "LOOKED")) >= LOOKS:
            book.mark(self.conn, o["id"], "NEEDS_USER", now, note="주문 내역에서 찾지 못함")
            db.alert(self.conn, "ACTION", "모의투자: 접수 여부를 직접 확인할 주문이 있습니다")
        if now - o["sent_at"] >= LOST_FOR:
            self.halt("FULL_HALT", "접수 미확인 10분 초과")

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
        stop = book.state(self.conn)["state"] == "FULL_HALT" or any(o["status"] in book.LOST for o in orders)
        for part, (first, second, last) in times.items():
            mine = [p for p in rows if p["part"] == part]
            if not mine or now < first:
                continue
            if now >= last:
                self._too_late(run, today, mine, by, info)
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

    def _too_late(self, run: dict, today: date, rows: list[dict], by: dict, info: dict) -> None:
        s = book.state(self.conn)["state"]
        for p in rows:
            if p["result"] is None and all(o["status"] == "NOT_SENT" for o in by[p["symbol"], p["side"]]):
                buy = p["side"] == "BUY"
                book.skip(self.conn, run, today, p["symbol"], p["side"], "전체 정지" if s == "FULL_HALT" else "매수 정지" if buy and s == "BUY_HALT" else info["no_buy"] if buy and info["no_buy"] else "주문 시간 지남")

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
        order = book.create(self.conn, run, today, p, attempt, qty, price, limits, binding, judged)
        now = self.now()
        why = "정지 요청" if any(a["kind"] == "HALT" for a in book.asks(self.conn)) else "판정 뒤 30초 초과" if now - judged > JUDGED else None
        if why:
            book.mark(self.conn, order, "NOT_SENT", now, note=why)
            return True
        if not book.claim(self.conn, order, now):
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
