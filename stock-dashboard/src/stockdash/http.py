"""조회 전용 HTTP. 호출 간격, 제한 시간, 재시도를 한곳에서 지킨다."""

import os
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from .config import redact


class ApiError(Exception):
    def __init__(self, code: str, message: str, retry: bool = False):
        super().__init__(f"[{code}] {message}")
        self.code, self.retry = code, retry


class NotReady(Exception):
    """아직 자료가 올라오지 않았다. 나중에 다시 하면 된다."""


class LimitReached(ApiError):
    """하루 호출 한도를 다 썼다. 오늘은 다시 부르지 않는다."""


class Http:
    def __init__(self, base_url: str = "", *, per_second: float, timeout: float, secrets: list[str],
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, attempts: int = 4,
                 turns: Path | None = None, wall: Callable[[], datetime] | None = None):
        """turns: 같은 앱키를 쓰는 프로그램들이 차례를 나누는 파일. wall: 주면 응답에 적힌 시각과 이 시계의 차이를 잰다."""
        self.base = base_url
        self._client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self._interval = 1 / per_second
        self._secrets, self._sleep, self._clock = secrets, sleep, clock
        self._attempts = attempts
        self._next_at = 0.0
        self._turns, self._wall, self._mine = turns, wall, False
        self.calls = 0
        self.skews: deque[float] = deque(maxlen=2)      # 증권사 시계 − 이 시계(초). 마지막 두 번

    def take_turn(self) -> None:
        """차례를 미리 받아 둔다. 다음 요청은 기다리지 않고 바로 나간다."""
        self._wait_turn()
        self._mine = True

    def _wait_turn(self) -> None:
        if self._mine:
            self._mine = False
            return
        if self._turns:
            self._share_turn(self._turns)
            return
        now = self._clock()
        if now < self._next_at:
            self._sleep(self._next_at - now)
            now = self._next_at
        self._next_at = now + self._interval

    def _share_turn(self, path: Path) -> None:
        """마지막으로 부른 시각을 파일에 두고 프로그램끼리 간격을 지킨다. 기다리는 동안에도 파일을 잠가 순서가 섞이지 않는다."""
        import fcntl
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            text = f.read()
            wait = float(text or 0) + self._interval - self._clock()
            if 0 < wait <= self._interval:               # 기계를 다시 켜면 시계가 처음부터 센다. 간격보다 길면 옛 기록이다
                self._sleep(wait)
            f.seek(0)
            f.truncate()
            f.write(repr(self._clock()))

    def _measure(self, res: httpx.Response, sent: datetime) -> None:
        """응답의 Date는 1초 단위라 0.5초를 더해 가운데로 본다. 2초 넘게 걸린 응답으로는 재지 않는다."""
        got = self._wall()
        try:
            theirs = parsedate_to_datetime(res.headers["date"])
        except (KeyError, ValueError):
            return
        if theirs.tzinfo and (took := (got - sent).total_seconds()) <= 2:
            self.skews.append((theirs - sent).total_seconds() + 0.5 - took / 2)

    def request(self, method: str, url: str, check: Callable[[httpx.Response], None], attempts: int | None = None, **kw) -> httpx.Response:
        """check는 응답이 틀렸을 때 ApiError를 던진다. retry가 참일 때만 다시 부른다. 두 번 보내면 안 되는 요청은 attempts=1로 부른다."""
        most = attempts or self._attempts
        for attempt in range(1, most + 1):
            self._wait_turn()
            self.calls += 1
            sent = self._wall() if self._wall else None
            try:
                res = self._client.request(method, url, **kw)
                if sent:
                    self._measure(res, sent)
                check(res)
                return res
            except httpx.TransportError as e:
                # 예외 문구와 연결된 요청에 키가 들어 있을 수 있어 종류만 남기고 원인을 끊는다
                error = ApiError("NETWORK", type(e).__name__, retry=True)
            except ApiError as e:
                error = type(e)(e.code, redact(str(e).split("] ", 1)[-1], self._secrets), e.retry)
            if not error.retry or attempt == most:
                raise error from None
            self._sleep(2 ** (attempt - 1))
        raise AssertionError("도달하지 않는다")


def check_status(res: httpx.Response) -> None:
    if res.status_code != 200:
        raise ApiError(f"HTTP{res.status_code}", res.text[:200], retry=res.status_code == 429 or res.status_code >= 500)
