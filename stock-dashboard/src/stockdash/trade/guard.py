"""감시 프로그램. 계속 켜 두면 모의 계좌와 기록을 견주고, 어긋나면 멈추고, 사람이 요청하면 다시 맞춰 본 뒤 푼다.

상태(정상, 매수 정지, 전체 정지)는 이 프로그램만 적는다. 주문 기능은 없다. 이 프로그램의 소식이 30초 끊기면 DB가 새 주문을 막는다.
견주는 것은 주문 프로그램이 적은 보유 기록이 아니라 체결만 더한 수다. 주문 프로그램이 잘못 적어도 드러나야 한다.
"""

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta

from .. import cal, db
from ..config import KST, redact
from ..http import ApiError
from . import book
from .base import OVER, PLAN, READY, SILENT, TOO_OLD, USER_HALT, WAITED, Program, trading
from .broker import PaperReader

log = logging.getLogger("stockdash")

RECON = timedelta(minutes=10)      # 장중에 이만큼마다 맞춰 본다
WATCH = timedelta(seconds=10)      # 주문이 나가는 동안에는 주문 내역을 이만큼마다 본다
AGREE = timedelta(seconds=5)       # 다르게 보여도 이만큼 뒤에 다시 보고 정한다. 체결과 잔고가 같은 순간에 바뀌지 않을 수 있다
LOSS = 0.02                        # 하루에 운용 금액의 2%를 잃으면 그날은 더 사지 않는다
SKEW = 2                           # 초. 증권사의 시계와 이보다 다르면 사지 않는다
REFUSALS = 3                       # 같은 이유로 이만큼 거절되면 그날은 더 사지 않는다
CLOCK, LOST_MONEY, REFUSED, SILENCE = "증권사와 시계 2초 넘게 차이", "하루 손실 2% 초과", "같은 이유의 주문 거절 3번", "주문 프로그램 신호 없음"


class Guard(Program):
    name, title, lock = "GUARD", "감시", "paper-guard"
    ASKS = ("HALT", "RELEASE")

    def __init__(self, conn, broker: PaperReader, *, tell: Callable[[str, str], object] | None = None, **kw):
        super().__init__(conn, broker, **kw)
        self.tell, self.born = tell, self.now()
        self.doubt: datetime | None = None           # 다르게 보인 때
        self.watched: datetime | None = None

    def start(self) -> None:
        if book.state(self.conn)["at"] is None:      # 상태를 적은 적이 없으면 DB는 정지로 본다
            book.set_state(self.conn, "OK", [], self.now())
        self.beat()

    # ───────────── 한 걸음 ─────────────
    def _step(self) -> float:
        for a in book.asks(self.conn):
            if a["kind"] in self.ASKS:
                self._ask(a)
        run, now = book.run_now(self.conn), self.now()
        day = cal.get(self.conn, now.date()) if run else None
        self._lift(day, now)
        if run is None:
            self.doubt = None
            return 5
        if not day["is_open"] or now < day["open_at"] - PLAN:
            return 5
        self._clock()
        self._partner(day, now)
        self._refusals(day["trade_date"])
        today, info = day["trade_date"], book.day_of(self.conn, run, day["trade_date"])
        if info is None or info["done_at"] or now < day["open_at"] - READY:
            return 5
        if now >= day["close_at"] + OVER:
            self._finish(run, today)
            return 1 if self.doubt else 5
        stopped = book.state(self.conn)["state"] == "FULL_HALT"
        if info["checked_at"] is None and not stopped:
            self._check(run, today, "개장 전" if now < day["open_at"] else "주문 전")
        elif not stopped and not self.doubt and trading(day, now) and (self.watched is None or now - self.watched >= WATCH):
            self._watch(run, today)
        else:
            self._routine(run, today, now)
        return 1 if self.doubt else 3 if book.unfinished(self.conn) else 5

    # ───────────── 정지 ─────────────
    def stop(self, reason: str) -> None:
        self.halt("FULL_HALT", reason)

    def halt(self, new: str, reason: str) -> None:
        s = book.state(self.conn)
        if reason in s["reasons"] or s["state"] == "FULL_HALT" and new == "BUY_HALT":
            return
        book.set_state(self.conn, new, s["reasons"] + [reason], self.now())
        word = "전체 정지" if new == "FULL_HALT" else "매수 정지"
        log.error("모의투자 %s: %s", word, reason)
        db.alert(self.conn, "CRITICAL" if new == "FULL_HALT" else "ACTION", f"모의투자 {word}: {reason}")
        if new == "FULL_HALT" and self.tell:
            try:
                self.tell("모의투자 전체 정지", "모의투자가 멈췄습니다. 이유와 해제는 대시보드에서 확인하세요.\n")
            except OSError as e:                     # 메일을 못 보내도 정지는 이미 저장했다
                log.error("모의투자 알림 메일 실패: %s", type(e).__name__)

    def _lift(self, day: dict | None, now: datetime) -> None:
        """매수 정지를 푼다. 시계는 맞는 것을 두 번 보면, 나머지는 다음 거래일 아침에. 전체 정지는 사람만 푼다."""
        s = book.state(self.conn)
        if s["state"] != "BUY_HALT":
            return
        morning = day is None or day["is_open"] and now >= day["open_at"] - PLAN and s["at"].astimezone(KST).date() < day["trade_date"]
        skews = self.broker.skews
        right = len(skews) == 2 and all(abs(x) <= SKEW for x in skews)
        left = [r for r in s["reasons"] if not (right if r == CLOCK else morning)]
        if left != s["reasons"]:
            book.set_state(self.conn, "BUY_HALT" if left else "OK", left, now)

    def _clock(self) -> None:
        """주문 시각과 호가가 묵었는지를 이 기계의 시계로 정한다. 틀렸으면 사지 않는다. 한 번은 응답이 늦은 것일 수 있어 잇달아 두 번 본다."""
        skews = self.broker.skews
        if len(skews) == 2 and all(abs(x) > SKEW for x in skews):
            self.halt("BUY_HALT", CLOCK)

    def _partner(self, day: dict, now: datetime) -> None:
        """주문이 나가는 때에 주문 프로그램이 조용하면 멈춘다. 이 프로그램도 막 켜졌으면 상대가 켜질 틈을 준다."""
        if trading(day, now) and now - self.born > SILENT and self.partner() is None:
            self.stop(SILENCE)

    def _refusals(self, today: date) -> None:
        """마지막으로 정상이 된 뒤 오늘 거절된 주문을 이유마다 센다."""
        r = self.conn.execute("SELECT 1 FROM paper_event e JOIN paper_order o ON o.id = e.order_id WHERE e.kind = 'REJECTED' AND o.day = %s "
                              "AND e.at > coalesce((SELECT max(at) FROM paper_state WHERE state = 'OK'), '-infinity') GROUP BY e.body->>'code' HAVING count(*) >= %s", (today, REFUSALS)).fetchone()
        if r:
            self.halt("BUY_HALT", REFUSED)

    # ───────────── 화면과 주문 프로그램의 요청 ─────────────
    def _ask(self, a: dict) -> None:
        if a["kind"] == "HALT":                      # 오래됐어도 따른다
            self.stop(a["body"].get("reason", "") if a["source"] == "ORDER" else USER_HALT)
            ok, text = True, "전체 정지, 미체결 주문 취소 요청" if a["source"] == "USER" else "전체 정지"
        elif self.now() - a["at"] > WAITED:
            ok, text = False, TOO_OLD
        else:
            try:
                ok, text = True, self._release(a["body"], a["note"] or "")
            except (ApiError, ValueError) as e:
                ok, text = False, redact(str(e), self.secrets)[:200]
        book.answer(self.conn, a, ok, text, self.now())

    def _release(self, body: dict, note: str) -> str:
        s, run = book.state(self.conn), book.run_now(self.conn)
        if s["state"] == "OK":
            raise ValueError("정지 상태가 아님")
        if len(note.strip()) < 5:
            raise ValueError("해제 사유를 5자 이상 적어야 함")
        if run and s["state"] == "FULL_HALT":
            if self.partner() is None:
                raise ValueError("주문 프로그램이 꺼져 있음. 켠 뒤 다시 해제")
            if any(o["status"] in book.LOST for o in book.unfinished(self.conn)):
                raise ValueError("접수 여부를 모르는 주문이 남아 있음")
            today = self.now().date()
            rows, have = self._call("orders", today) if cal.get(self.conn, today)["is_open"] else [], self._call("holdings")
            strange, items, now = book.strangers(self.conn, today, rows), book.compare(self.conn, run, have["rows"]), self.now()
            wrong = [i for i in items if book.differs(i)]
            if wrong and not body.get("adopt"):
                raise ValueError(f"수량이 다른 종목이 {len(wrong)}개 남아 있음")
            for i in wrong:
                if not i["mine"] or not i["broker"]:
                    raise ValueError("한쪽에만 있는 종목은 수량을 맞출 수 없음. 즉시 종료한 뒤 계좌를 정리하고 다시 시작")
                if i["mine"] != i["kept"]:
                    raise ValueError("체결 합계와 보유 기록이 서로 다름. 즉시 종료한 뒤 계좌를 정리하고 다시 시작")
            with self.conn.transaction():
                for i in wrong:
                    book.adjust(self.conn, run, i["symbol"], i["broker"] - i["mine"], now)
                for r in strange:
                    book.event(self.conn, None, "STRANGER", {"day": str(today), "no": r.no}, now)
                book.recon(self.conn, run, today, "해제", book.compare(self.conn, run, have["rows"]), 0, now)
        book.set_state(self.conn, "OK", [], self.now(), "USER", note.strip())
        self.doubt = None
        return "정지 해제"

    # ───────────── 대조 ─────────────
    def _check(self, run: dict, today: date, why: str) -> None:
        """오늘 첫 주문 전의 대조. 수량이 맞아야 주문을 시작한다."""
        if not book.unfinished(self.conn) and self._recon(run, today, why) and book.state(self.conn)["state"] != "FULL_HALT":
            book.checked(self.conn, run, today, self.now())

    def _watch(self, run: dict, today: date) -> None:
        """주문이 나가는 동안 내가 보내지 않은 주문이 있는지 본다."""
        rows = self._call("orders", today)
        self.watched = self.now()
        if not self._in_flight() and book.strangers(self.conn, today, rows):
            self._recon(run, today, "주문 감시")

    def _routine(self, run: dict, today: date, now: datetime) -> None:
        """체결이 끝난 직후와 10분마다의 대조. 움직이는 주문이 있을 때는 수량이 잠깐 어긋나므로 기다린다."""
        if book.unfinished(self.conn) and not self.doubt:
            return
        last, fill = book.last_recon(self.conn, run), self._last_fill(run)
        if self.doubt or last is None or now - last >= RECON or fill and fill > last:
            self._recon(run, today, "체결 뒤" if last and fill and fill > last else "정기")

    def _finish(self, run: dict, today: date) -> None:
        """장이 끝난 뒤 마지막으로 맞춰 보고 평가액을 적는다. 오늘의 주문을 주문 프로그램이 모두 닫은 다음에 한다."""
        if any(o["status"] not in book.LOST for o in book.unfinished(self.conn)):
            return
        last = book.last_recon(self.conn, run, "마감 뒤")
        if last and self.now() - last < RECON or not (have := self._recon(run, today, "마감 뒤")):
            return
        price, mine = {r["symbol"]: r["price"] for r in have["rows"]}, book.held(self.conn, run)
        if any(h["symbol"] not in price for h in mine):
            return                                   # 전체 정지됐다. 값을 모르는 종목이 있으면 평가액을 적지 않는다
        book.close_day(self.conn, run, today, book.cash(self.conn, run, self.rules), sum(h["qty"] * price[h["symbol"]] for h in mine), have["cash"], self.now())

    def _in_flight(self) -> bool:
        """증권사에 있을지 모르는데 주문번호를 아직 모르는 주문. 이것이 있으면 낯선 주문을 가릴 수 없다."""
        return any(o["status"] == "SENT" or o["status"] in book.LOST for o in book.unfinished(self.conn))

    def _last_fill(self, run: dict) -> datetime | None:
        return self.conn.execute("SELECT max(f.at) AS at FROM paper_fill f JOIN paper_order o ON o.id = f.order_id WHERE o.run_id = %s", (run["id"],)).fetchone()["at"]

    def _recon(self, run: dict, today: date, why: str) -> dict | None:
        """맞춰 보고 결과를 적는다. 다르게 보이면 5초 뒤에 한 번 더 보고, 그때까지는 아무것도 돌려주지 않는다.

        증권사를 먼저 읽고 기록을 나중에 읽는다. 그 사이에 나간 주문이 낯선 주문으로 보이지 않게 하려는 것이다.
        """
        if self.doubt and self.now() - self.doubt < AGREE:
            return None
        rows, have = self._call("orders", today), self._call("holdings")
        strange = [] if self._in_flight() else book.strangers(self.conn, today, rows)
        moving = any(o["status"] not in book.LOST for o in book.unfinished(self.conn))
        items, fill, now = [] if moving else book.compare(self.conn, run, have["rows"]), self._last_fill(run), self.now()
        wrong = any(map(book.differs, items))
        if (strange or wrong) and (self.doubt is None or fill and fill > self.doubt):          # 그사이 체결됐으면 처음부터 다시 본다
            self.doubt = now
            return None
        self.doubt = None
        if moving and not strange:
            return None                              # 수량을 견주지 못했으므로 맞았다고 적지 않는다
        ok = book.recon(self.conn, run, today, why, items, len(strange), now)
        if wrong:
            self.stop("보유 수량 불일치")
        if strange:
            self.stop("프로그램 밖의 주문 발견")
        price, mine = {r["symbol"]: r["price"] for r in have["rows"]}, book.held(self.conn, run)
        if ok and not moving:
            value = book.cash(self.conn, run, self.rules) + sum(h["qty"] * price[h["symbol"]] for h in mine)
            if value - book.worth(self.conn, run) <= -LOSS * run["capital"]:
                self.halt("BUY_HALT", LOST_MONEY)
        return have
