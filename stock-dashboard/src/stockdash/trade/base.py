"""주문 프로그램과 감시 프로그램이 함께 쓰는 틀: 하루의 시각표, 반복, 증권사와의 연결, 살아 있다는 소식.

두 프로그램은 서로를 부르지 않는다. DB에 적힌 것만 보고 움직이므로 어느 쪽이 먼저 꺼지거나 켜져도 된다.
"""

import hashlib
import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from .. import cal, db
from ..config import KST, ROOT, redact
from ..http import ApiError
from ..model.rules import MarketRules
from . import book

log = logging.getLogger("stockdash")

PLAN = timedelta(minutes=50)       # 개장 50분 전부터 계획을 세운다. 07:30에 받는 거래 제한과 공시가 들어온 뒤다
READY = timedelta(minutes=20)      # 개장 20분 전에 계좌와 맞춰 본다
FIRST, SECOND, LAST = (timedelta(minutes=m) for m in (10, 15, 20))                 # 개장 뒤: 첫 주문, 남은 매도 다시, 모두 취소
CLOSE = tuple(timedelta(minutes=m) for m in (20, 15, 11))                          # 마감 전: 같은 순서. 동시호가가 시작되기 전에 끝난다
OVER = timedelta(minutes=10)       # 마감 10분 뒤에 마지막으로 맞춰 보고 하루를 닫는다
SILENT = timedelta(seconds=30)     # 상대 프로그램의 소식이 이만큼 없으면 꺼진 것으로 본다. DB의 paper_order_send()와 같은 값이다
AWAY = timedelta(seconds=30)       # 증권사와 이만큼 끊기면 모두 멈춘다
WAITED = timedelta(minutes=10)     # 정지 말고는 이보다 오래된 요청을 따르지 않는다
TOO_OLD = "요청 뒤 10분이 지나 처리하지 않음"
USER_HALT = "직접 정지"

# 고장 훈련을 통과했다고 말하려면 이 파일들이 그때와 같아야 한다
FILES = (*(f"src/stockdash/trade/{f}.py" for f in ("base", "book", "broker", "guard", "trader")), "src/stockdash/kis.py", "src/stockdash/http.py", "db/014_paper.sql", "db/020_paper_guard.sql")


def code() -> str:
    """주문과 감시 코드의 해시"""
    h = hashlib.sha256()
    for f in FILES:
        h.update((ROOT / f).read_bytes())
    return h.hexdigest()


def trading(day: dict, now: datetime) -> bool:
    """주문이 나갈 수 있는 때: 개장부터 20분 뒤까지, 마감 20분 전부터 11분 전까지"""
    return day["open_at"] <= now < day["open_at"] + LAST or day["close_at"] - CLOSE[0] <= now < day["close_at"] - CLOSE[-1]


class Program:
    name = ""                      # ORDER 또는 GUARD
    title = ""
    lock = ""

    def __init__(self, conn, broker, *, now: Callable[[], datetime] = lambda: datetime.now(KST), sleep: Callable[[float], None] = time.sleep,
                 secrets: list[str] = (), rules: MarketRules | None = None):
        self.conn, self.broker, self.now, self.sleep = conn, broker, now, sleep
        self.secrets, self.rules, self.code = list(secrets), rules or MarketRules(), code()
        self.contact: datetime | None = None         # 증권사가 마지막으로 답한 시각
        self.away: datetime | None = None            # 끊긴 시각
        self.failed: datetime | None = None          # 마지막으로 실패한 시각
        self.needs: str | None = None                # 감시가 주문 프로그램에 부탁하는 것: 토큰
        self.note: str | None = None

    # ───────────── 반복 ─────────────
    def run(self) -> None:
        with db.lock(self.conn, self.lock):
            log.info("모의투자 %s 프로그램을 시작합니다", self.title)
            self.start()
            while True:
                try:
                    wait = self.step()
                except cal.CalendarGap as e:
                    log.error("모의투자: %s", e)
                    self.beat()
                    wait = 5
                self.sleep(wait)

    def start(self) -> None:
        """켤 때 한 번"""

    def step(self) -> float:
        """한 가지 일을 하고 다음까지 쉴 시간(초)을 돌려준다."""
        self.note = None
        try:
            wait = self._step()
        except ApiError as e:
            wait = self._failed(e)
        except book.Mismatch as e:
            self.stop(f"주문 내역 불일치: {e}")
            wait = 5
        self.beat()
        return wait

    def _step(self) -> float:
        raise NotImplementedError

    def stop(self, reason: str) -> None:
        """모두 멈춘다. 감시는 바로 적고, 주문은 감시에 요청한다."""
        raise NotImplementedError

    def beat(self) -> None:
        book.beat(self.conn, self.name, self.now(), self.contact, self.away is None and self.needs is None, self.code, self.note, self.needs)

    def partner(self) -> dict | None:
        """상대 프로그램의 소식. 30초 안의 것만 돌려준다."""
        b = book.beats(self.conn).get("GUARD" if self.name == "ORDER" else "ORDER")
        return b if b and self.now() - b["at"] <= SILENT else None

    # ───────────── 증권사와의 연결 ─────────────
    def _call(self, name: str, *args):
        """조회 하나. 끊긴 시간을 재고, 조회가 이어지는 동안에도 소식을 남긴다."""
        try:
            out = getattr(self.broker, name)(*args)
        except ApiError as e:
            if e.code == "NETWORK" or e.code.startswith("HTTP5"):
                now = self.now()
                self.away = self.away if self.away and self.failed and now - self.failed < timedelta(minutes=1) else now
                self.failed = now
            self.needs = e.code if e.code in ("TOKEN", "NEW_TOKEN") else self.needs
            raise
        self.contact, self.away, self.needs = self.now(), None, None
        self.beat()
        return out

    def _failed(self, e: ApiError) -> float:
        self.note = redact(str(e), self.secrets)[:200]
        log.log(logging.INFO if e.code == "TOKEN" else logging.ERROR, "모의투자 조회 실패: %s", self.note)          # 하루의 첫 토큰은 부탁하고 기다린다
        if self.away and self.now() - self.away >= AWAY and book.run_now(self.conn):
            self.stop("증권사 연결 끊김")
        return 3
