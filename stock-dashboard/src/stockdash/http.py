"""조회 전용 HTTP. 호출 간격, 제한 시간, 재시도를 한곳에서 지킨다."""

import time
from collections.abc import Callable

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
                 clock: Callable[[], float] = time.monotonic, attempts: int = 4):
        self.base = base_url
        self._client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self._interval = 1 / per_second
        self._secrets, self._sleep, self._clock = secrets, sleep, clock
        self._attempts = attempts
        self._next_at = 0.0
        self.calls = 0

    def _wait_turn(self) -> None:
        now = self._clock()
        if now < self._next_at:
            self._sleep(self._next_at - now)
            now = self._next_at
        self._next_at = now + self._interval

    def request(self, method: str, url: str, check: Callable[[httpx.Response], None], attempts: int | None = None, **kw) -> httpx.Response:
        """check는 응답이 틀렸을 때 ApiError를 던진다. retry가 참일 때만 다시 부른다. 두 번 보내면 안 되는 요청은 attempts=1로 부른다."""
        most = attempts or self._attempts
        for attempt in range(1, most + 1):
            self._wait_turn()
            self.calls += 1
            try:
                res = self._client.request(method, url, **kw)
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
