"""장중에 잔고와 현재가를 받고, 1분마다 움직임을 나눠 DB에 적는다. 화면은 DB만 읽고 증권사에 접속하지 않는다."""

import logging
import time
from datetime import timedelta

from . import account, approve, cal, collect, db, us
from .brain import split
from .config import ConfigError, redact
from .http import ApiError
from .jobs import Collector, QualityError

log = logging.getLogger("stockdash")

INTERVAL = 10                          # 초
AROUND = timedelta(minutes=10)         # 개장 앞뒤로 더 도는 시간
ALERT_AFTER = 6                        # 연달아 실패하면 알린다
US_EVERY = timedelta(minutes=10)       # 미국 주식 잔고를 받는 간격
EVERY = {"움직임 나누기": timedelta(minutes=1), "새 공시": timedelta(minutes=1), "뉴스 제목": timedelta(minutes=5)}
REST = timedelta(minutes=5)            # 위의 것이 실패했을 때 쉬는 시간


def save_quotes(conn, rows: list[dict], day, at) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO quote_now (symbol, trade_date, at, price, base, open, high, low, volume, value) "
            "VALUES (%(symbol)s, %(day)s, %(at)s, %(price)s, %(base)s, %(open)s, %(high)s, %(low)s, %(volume)s, "
            "%(value)s) ON CONFLICT (symbol) DO UPDATE SET trade_date = EXCLUDED.trade_date, at = EXCLUDED.at, "
            "price = EXCLUDED.price, base = EXCLUDED.base, open = EXCLUDED.open, high = EXCLUDED.high, "
            "low = EXCLUDED.low, volume = EXCLUDED.volume, value = EXCLUDED.value",
            [{**r, "day": day, "at": at} for r in rows])


class Watcher:
    def __init__(self, collector: Collector):
        self.c, self.conn, self.failures = collector, collector.conn, 0
        self.us_tried, self.us_failures = None, 0
        # 아래 작업이 오래 붙잡으면 잔고가 늦어진다. 짧게 해 보고 안 되면 쉰다
        self.quick = Collector(collector.conn, collector.settings, collector.now, {**collector._http_kw, "attempts": 2})
        self.minute, self.next_at = split.Minute(self.quick), {}

    def tick(self) -> str:
        """한 번 돌고 무엇을 했는지 돌려준다."""
        now, today = self.c.now(), self.c.today
        day = cal.get(self.conn, today)
        if day["is_open"] and day["open_at"] - AROUND <= now <= day["close_at"] + AROUND:
            self._balance(now)
            if now >= day["open_at"]:
                self._quotes(today, now)
            return "장중"
        if day["is_open"] and now > day["close_at"] + AROUND and not self._closed(today):
            self.c.account_close(today)
            return "마감"
        if account.load_now(self.conn) is None:
            self._balance(now)
            return "첫 잔고"
        return "쉼"

    def _balance(self, now) -> None:
        account.save_now(self.conn, account.parse(self.c.kis.balance()), now)

    def _quotes(self, today, now) -> None:
        if symbols := split.watching(self.conn, now):
            save_quotes(self.conn, self.c.kis.quotes(symbols), today, now)

    def _closed(self, day) -> bool:
        return self.conn.execute("SELECT 1 FROM account_daily WHERE trade_date = %s", (day,)).fetchone() is not None

    def moves(self) -> None:
        """새 공시와 뉴스 제목을 받고 움직임을 나눈다. 실패해도 잔고와 현재가를 막지 않는다."""
        now = self.c.now()
        day = cal.get(self.conn, self.c.today)
        if not day["is_open"] or not day["open_at"] <= now <= day["close_at"]:
            return
        work = {"새 공시": lambda: collect.new_filings(self.quick), "뉴스 제목": lambda: collect.news(self.quick),
                "움직임 나누기": lambda: self.minute.step(day, now)}
        for name, do in work.items():
            if now < self.next_at.get(name, now) or (name == "새 공시" and not self.c.settings.dart_key):
                continue
            try:
                do()
                self.next_at[name] = now + EVERY[name]
            except (ApiError, ConfigError, QualityError, cal.CalendarGap) as e:
                self.next_at[name] = now + REST
                log.error("%s 실패: %s", name, redact(f"{type(e).__name__}: {e}", self.c.settings.secrets))

    def us(self, session: bool) -> bool:
        """미국 주식 잔고. 실패해도 국내 잔고를 막지 않고, 국장이 열린 동안에는 처음 한 번만 받는다."""
        now = self.c.now()
        if not self.c.settings.kis_us_account or (self.us_tried and now - self.us_tried < US_EVERY):
            return False
        if session and us.last_at(self.conn):
            return False
        self.us_tried = now
        try:
            us.save(self.conn, us.parse({k: self.c.kis_us.us_balance(code) for k, code in us.KINDS.items()}), now)
        except (ApiError, ConfigError, KeyError) as e:
            self.us_failures += 1
            text = redact(f"{type(e).__name__}: {e}", self.c.settings.secrets)
            log.error("미국 주식 잔고 %s번째 실패: %s", self.us_failures, text)
            if self.us_failures == ALERT_AFTER:
                db.alert(self.conn, "ACTION", f"미국 주식 잔고를 받지 못하고 있습니다: {text[:200]}")
            return False
        self.us_failures = 0
        if not session:
            self._us_bars(now)
        return True

    def _us_bars(self, now) -> None:
        """보유한 미국 주식의 일봉. 화면에만 쓰므로 실패해도 알리지 않는다. 화면이 언제 받은 자료인지 적는다."""
        saved = {r["symbol"]: r for r in self.conn.execute("SELECT symbol, market, at FROM us_bars")}
        for symbol in us.held(self.conn):
            old = saved.get(symbol, {"market": None, "at": None})
            if not us.due(old["at"], now):
                continue
            try:
                us.save_bars(self.conn, symbol, *self.c.kis_us.us_bars(symbol, old["market"]), now)
            except ApiError as e:
                log.error("%s의 일봉을 받지 못했습니다: %s", symbol, redact(str(e), self.c.settings.secrets))
                if e.retry:            # 연결이 안 된다. 나머지도 기다리다 끝나므로 다음에 다시 한다
                    return

    def step(self) -> int:
        """tick을 한 번 하고 다음까지 쉴 시간(초)을 돌려준다. 실패가 이어지면 간격을 늘린다."""
        try:
            did = self.tick()
        except (ApiError, cal.CalendarGap) as e:
            self.failures += 1
            text = redact(f"{type(e).__name__}: {e}", self.c.settings.secrets)
            log.error("잔고·현재가 %s번째 실패: %s", self.failures, text)
            if self.failures == ALERT_AFTER:
                db.alert(self.conn, "ACTION", f"잔고와 현재가를 받지 못하고 있습니다: {text[:200]}")
            return min(INTERVAL * 2 ** min(self.failures - 1, 5), 300)
        self.failures = 0
        if did == "장중":
            approve.recheck(self.conn, self.quick.kis, self.c.now())       # 시각이 정해진 일이라 오래 걸릴 수 있는 것보다 먼저 한다
            self.moves()
        self.us(session=did == "장중")
        return INTERVAL if did == "장중" else 30

    def run(self) -> None:
        with db.lock(self.conn, "watch"):
            log.info("잔고와 현재가를 받기 시작합니다")
            while True:
                time.sleep(self.step())
