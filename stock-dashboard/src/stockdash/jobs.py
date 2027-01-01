"""수집 작업. 하나씩 job_run에 남기고, 실패해도 다음 작업은 계속한다."""

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import cached_property

from psycopg.types.json import Jsonb

from . import account, actions, cal, db, universe
from .config import KST, Settings, load_hours, redact
from .dart import Dart
from .data_go import DataGo
from .feeds import Treasury
from .http import ApiError, LimitReached, NotReady
from .kis import SCHEDULES, Kis
from .prices import adjust, load_prices

log = logging.getLogger("stockdash")

FIRST_DAY = date(2020, 1, 2)          # 공식 시세가 시작되는 날
SETTLED_AFTER_CLOSE = timedelta(hours=3)  # 시간외 거래까지 끝난 뒤에 받는다


class QualityError(Exception):
    """받은 자료가 이상해 저장하지 않는다."""


class Collector:
    def __init__(self, conn, settings: Settings, now: Callable[[], datetime] = lambda: datetime.now(KST),
                 http_kw: dict | None = None):
        self.conn, self.settings, self.now = conn, settings, now
        self._http_kw = http_kw or {}

    # 키가 없는 출처는 그 출처를 쓰는 작업만 실패하게, 쓸 때 만든다
    @cached_property
    def kis(self) -> Kis:
        return Kis(self.settings, now=self.now, **self._http_kw)

    @cached_property
    def kis_us(self) -> Kis:
        return Kis(self.settings.for_us(), now=self.now, **self._http_kw)

    @cached_property
    def data_go(self) -> DataGo:
        return DataGo(self.settings, **self._http_kw)

    @cached_property
    def dart(self) -> Dart:
        return Dart(self.settings, **self._http_kw)

    @cached_property
    def treasury(self) -> Treasury:
        return Treasury(**self._http_kw)

    @property
    def today(self) -> date:
        return self.now().date()

    # ───────────── 작업 기록 ─────────────
    def run(self, job: str, run_date: date, work: Callable[[], dict], once: bool = False) -> bool:
        """작업 하나를 실행하고 성공 여부를 돌려준다. once면 이미 성공한 날은 건너뛴다."""
        with db.lock(self.conn, job):
            self.conn.execute(
                "UPDATE job_run SET status = 'FAILED', finished_at = now(), detail = %s "
                "WHERE job = %s AND status = 'RUNNING'", (Jsonb({"error": "중간에 꺼졌습니다"}), job))
            if once and self.done(job, run_date):
                return True
            started = self.conn.execute(
                "INSERT INTO job_run (job, run_date, status, started_at) VALUES (%s, %s, 'RUNNING', clock_timestamp()) "
                "RETURNING started_at", (job, run_date)).fetchone()["started_at"]
            try:
                detail, status = work() or {}, "OK"
            except LimitReached as e:
                self._finish(job, run_date, started, "FAILED", {"error": str(e), "limit": True})
                raise
            except Exception as e:  # noqa: BLE001 - 어떤 실패든 기록하고 다음 작업으로 간다
                text = redact(f"{type(e).__name__}: {e}", self.settings.secrets)
                detail, status = {"error": text, "not_ready": isinstance(e, NotReady)}, "FAILED"
            self._finish(job, run_date, started, status, detail)
        (log.info if status == "OK" else log.error)("%s %s %s %s", job, run_date, status, detail)
        if status == "FAILED" and not detail["not_ready"]:
            db.alert(self.conn, "ACTION", f"{job} {run_date} 실패: {detail['error'][:200]}")
        return status == "OK"

    def _finish(self, job, run_date, started, status, detail):
        self.conn.execute("UPDATE job_run SET status = %s, detail = %s, finished_at = clock_timestamp() "
                          "WHERE job = %s AND run_date = %s AND started_at = %s",
                          (status, Jsonb(detail), job, run_date, started))

    def done(self, job: str, run_date: date) -> bool:
        return self.conn.execute("SELECT 1 FROM job_run WHERE job = %s AND run_date = %s AND status = 'OK' LIMIT 1",
                                 (job, run_date)).fetchone() is not None

    # ───────────── 달력 ─────────────
    def calendar(self) -> dict:
        """앞으로의 개장일. 지난 달력과 이어지도록 2주 전부터 받는다."""
        days = self.kis.holidays(self.today - timedelta(days=14))
        if self.today not in days:
            raise QualityError("휴장일 응답에 오늘이 없습니다")
        n = cal.save_days(self.conn, days, load_hours(self.settings.hours_file), "KIS 휴장일")
        for w in cal.warnings(self.conn, self.today):
            db.alert(self.conn, "ACTION", w)
        return {"days": n, "until": str(max(days))}

    def past_calendar(self, start: date, end: date) -> dict:
        """지난 거래일. 코스피 지수가 있는 날을 거래일로 본다. 공식 시세와 출처가 달라 빠진 날을 찾을 수 있다."""
        bars = self.kis.index_bars("KOSPI", start, end)
        if not bars:
            raise QualityError("지수 일봉이 비었습니다")
        opened = {b["trade_date"] for b in bars}
        last = max(opened)
        if (min(opened) - start).days > 14 or (end - last).days > 12:
            raise QualityError(f"지수가 {min(opened)}~{last}만 있습니다")
        # 마지막 지수 날짜 뒤는 아직 모르는 날이므로 휴장으로 적지 않는다
        days = {start + timedelta(i): (start + timedelta(i)) in opened for i in range((last - start).days + 1)}
        days.pop(self.today, None)
        n = cal.save_days(self.conn, days, load_hours(self.settings.hours_file), "KIS 코스피 지수")
        db.save_index(self.conn, [b for b in bars if b["trade_date"] < self.today])
        return {"days": n, "open": len(opened)}

    # ───────────── 공식 시세 ─────────────
    def official_prices(self, day: date) -> dict:
        rows = self.data_go.prices(day)
        problems = check_prices(rows)
        before = self.conn.execute(
            "SELECT count(DISTINCT symbol) AS n FROM price_raw WHERE source = 'DATA_GO_KR' AND trade_date = "
            "(SELECT max(trade_date) FROM price_raw WHERE source = 'DATA_GO_KR' AND trade_date < %s)",
            (day,)).fetchone()["n"]
        if len(rows) < before * 0.9:
            raise QualityError(f"{day}: 종목이 {before}개에서 {len(rows)}개로 줄었습니다")
        saved = db.save_prices(self.conn, rows)
        if problems:
            db.alert(self.conn, "ACTION", f"{day} 공식 시세에 이상한 값 {len(problems)}건: {', '.join(problems[:5])}")
        return {"rows": len(rows), "saved": saved, "problems": problems[:50]}

    def missing_official(self, start: date, end: date) -> list[date]:
        have = {r["trade_date"] for r in self.conn.execute(
            "SELECT DISTINCT trade_date FROM price_raw WHERE source = 'DATA_GO_KR' AND trade_date BETWEEN %s AND %s",
            (start, end))}
        return [d for d in cal.open_days(self.conn, start, end) if d not in have]

    # ───────────── 증권사 일봉 ─────────────
    def evening_prices(self, day: date) -> dict:
        """장이 끝난 날의 원주가. 중간에 끊겨도 받은 종목은 남고, 다시 돌리면 나머지만 받는다."""
        c = cal.get(self.conn, day)
        if not c["is_open"]:
            return {"skipped": "휴장"}
        if self.now() < c["close_at"] + SETTLED_AFTER_CLOSE:
            raise NotReady("시간외 거래가 끝난 뒤에 받습니다")
        symbols = [r["symbol"] for r in self.conn.execute("""
            SELECT symbol FROM price_raw WHERE source = 'DATA_GO_KR' AND trade_date =
              (SELECT max(trade_date) FROM price_raw WHERE source = 'DATA_GO_KR' AND trade_date < %(d)s)
            UNION SELECT symbol FROM security_master WHERE group_code IN ('ST', 'FS', 'DR', 'RT', 'IF') AND as_of =
              (SELECT max(as_of) FROM security_master WHERE as_of <= %(d)s)
            EXCEPT SELECT symbol FROM price_raw WHERE source = 'KIS' AND trade_date = %(d)s
            ORDER BY 1""", {"d": day})]
        rows, no_bar, failed = [], [], []
        saved = 0
        for i, symbol in enumerate(symbols, 1):
            try:
                bar = next((b for b in self.kis.daily_bars(symbol, day - timedelta(days=7), day)
                            if b["trade_date"] == day), None)
                rows.append(bar) if bar else no_bar.append(symbol)
            except ApiError as e:
                failed.append(f"{symbol} {e.code}")
                if len(failed) > 20 and len(failed) > i / 2:
                    raise QualityError(f"절반 넘게 실패해 멈췄습니다: {failed[-1]}") from None
            if len(rows) >= 200 or i == len(symbols):
                problems = check_prices(rows, need_market=False) if rows else []
                if problems:
                    raise QualityError(f"이상한 값: {', '.join(problems[:5])}")
                saved += db.save_prices(self.conn, rows)
                rows = []
        if failed:
            raise QualityError(f"{len(symbols)}개 중 {len(failed)}개를 받지 못했습니다: {', '.join(failed[:5])}")
        if symbols and len(no_bar) > len(symbols) * 0.05 and len(no_bar) > 20:
            raise QualityError(f"{len(no_bar)}개 종목에 {day} 일봉이 없습니다")
        return {"symbols": len(symbols), "saved": saved, "no_bar": no_bar[:50]}

    def index(self, day: date) -> dict:
        if not cal.get(self.conn, day)["is_open"]:
            return {"skipped": "휴장"}
        rows = [b for m in ("KOSPI", "KOSDAQ") for b in self.kis.index_bars(m, day - timedelta(days=10), day)]
        if {r["index_code"] for r in rows if r["trade_date"] == day} != {"KOSPI", "KOSDAQ"}:
            raise NotReady(f"{day} 지수가 아직 없습니다")
        return {"saved": db.save_index(self.conn, rows)}

    def index_history(self, start: date, end: date) -> dict:
        rows = [b for m in ("KOSPI", "KOSDAQ") for b in self.kis.index_bars(m, start, end)]
        return {"saved": db.save_index(self.conn, [r for r in rows if r["trade_date"] < self.today])}

    # ───────────── 종목 파일, 공시, 권리 ─────────────
    def master(self) -> dict:
        rows = [r for m in ("KOSPI", "KOSDAQ") for r in self.kis.master(m)]
        stocks = [r for r in rows if r["group_code"] == "ST"]
        for m in ("KOSPI", "KOSDAQ"):
            if sum(r["market"] == m for r in stocks) < 500:
                raise QualityError(f"{m} 종목이 500개보다 적습니다")
        saved = db.save_master(self.conn, self.today, rows)
        return {"rows": len(rows), "saved": saved, "restricted": self._save_restrictions(stocks)}

    def _save_restrictions(self, stocks: list[dict]) -> int:
        """거래 제한이 바뀐 종목만 새 행으로 남긴다."""
        last = {r["symbol"]: r["reasons"] for r in self.conn.execute(
            "SELECT DISTINCT ON (symbol) symbol, reasons FROM restriction ORDER BY symbol, id DESC")}
        n = 0
        with self.conn.transaction():
            for r in stocks:
                reasons = [t for t, on in [
                    ("거래정지", r["is_halted"]), ("정리매매", r["is_delisting"]), ("관리종목", r["is_managed"]),
                    ("투자경고", r["warn_code"] == "02"), ("투자위험", r["warn_code"] == "03"),
                    ("단기과열", r["overheat_code"] in ("2", "3"))] if on]
                if reasons != last.get(r["symbol"], []):
                    self.conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) "
                                      "VALUES (%s, %s, %s, %s, %s)",
                                      (r["symbol"], self.now(), bool(reasons), reasons, Jsonb({"name": r["name"]})))
                    n += 1
        return n

    def disclosures(self, start: date, end: date) -> dict:
        rows = self.dart.disclosures(start, end)
        usable = {d: cal.next_open(self.conn, d) for d in {r["rcept_dt"] for r in rows}}
        for r in rows:
            r["usable_from"] = usable[r["rcept_dt"]]
        return {"rows": len(rows), "saved": db.save_disclosures(self.conn, rows)}

    def schedules(self, start: date, end: date) -> dict:
        found = {}
        for kind in SCHEDULES:
            raw = self.kis.schedules(kind, start, end)
            found[kind] = db.save_schedules(self.conn, actions.schedule_rows(self.conn, kind, raw))
            if kind == "STOCK_DIV":                        # 같은 응답에 현금배당도 들어 있다
                found["CASH_DIV"] = db.save_dividends(self.conn, actions.dividend_rows(self.conn, raw))
        return found

    def corp_actions(self, since: date) -> dict:
        """since부터 새로 생긴 권리 변동을 찾는다.

        오래 정지됐다가 재개한 종목도 정지 전 종가와 견줄 수 있게 400일 앞부터 읽고,
        메모리를 아끼려고 종목을 나눠 읽는다.
        """
        last = self.conn.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"]
        if last is None:
            raise NotReady("저장한 시세가 없습니다")
        symbols = [r["symbol"] for r in self.conn.execute(
            "SELECT DISTINCT symbol FROM price_raw WHERE trade_date >= %s ORDER BY 1", (since,))]
        n = {"detected": 0, "confirmed": 0, "waiting": [], "odd": []}
        for i in range(0, len(symbols), 300):
            df = load_prices(self.conn, last, since=since - timedelta(days=400), symbols=symbols[i:i + 300])
            for key, value in actions.detect(self.conn, df, since).items():
                n[key] += value
        if n["waiting"]:
            db.alert(self.conn, "ACTION", f"확인할 권리 변동 {len(n['waiting'])}건: {', '.join(n['waiting'][:5])}")
        if n["odd"]:
            db.alert(self.conn, "ACTION", f"권리락 표시와 전일 대비가 맞지 않음: {', '.join(n['odd'][:5])}")
        return {**n, "waiting": n["waiting"][:50], "odd": n["odd"][:50]}

    # ───────────── 화면에 쓰는 하루 요약 ─────────────
    def breadth(self, last: date, count: int = 250) -> dict:
        """대상 종목의 20일 평균 위 비율과 10% 넘게 움직인 수. 빠진 날과 마지막 이틀을 계산한다."""
        have = {r["trade_date"] for r in self.conn.execute("SELECT trade_date FROM breadth_daily")}
        priced = {r["trade_date"] for r in self.conn.execute(
            "SELECT DISTINCT trade_date FROM price_raw WHERE trade_date BETWEEN %s AND %s",
            (last - timedelta(days=count * 3 // 2 + 40), last))}
        days = [d for d in cal.open_days(self.conn, min(priced, default=last), last) if d in priced]
        todo = [d for i, d in enumerate(days) if i >= 20 and (d not in have or i >= len(days) - 2)][-count:]
        for d in todo:
            db.save_breadth(self.conn, d, breadth_of(self.conn, d, days))
        return {"days": len(todo)}

    def account_close(self, day: date) -> dict:
        """마감 뒤의 잔고를 하루 기록으로 남긴다."""
        c = cal.get(self.conn, day)
        if not c["is_open"]:
            return {"skipped": "휴장"}
        if self.now() < c["close_at"]:
            raise NotReady("장이 끝난 뒤에 저장합니다")
        a = account.parse(self.kis.balance())
        account.save_now(self.conn, a, self.now())
        account.save_day(self.conn, day, a, self.now())
        bad = [c for c in account.check(a) if c["diff"]]
        if bad:
            db.alert(self.conn, "ACTION", f"{day} 잔고 합계가 맞지 않음: "
                     + ", ".join(f"{c['item']} {c['diff']:+,}원" for c in bad))
        return {"checks": len(bad)}

    def compare(self, day: date) -> dict:
        """증권사 종가와 다음 날 들어온 공식 종가를 견준다. 한 종목이라도 다르면 실패다."""
        r = compare_closes(self.conn, day)
        if r["both"] == 0:
            raise NotReady(f"{day}: 두 출처가 모두 있는 종목이 없습니다")
        if r["diff"]:
            raise QualityError(f"{day} 종가가 다른 종목 {len(r['diff'])}개: {', '.join(r['diff'][:5])}. 예측을 다시 계산해야 합니다")
        return r

    # ───────────── 묶음 (6.1 하루 일정) ─────────────
    def morning(self) -> bool:
        """06:30 토큰과 달력"""
        return all([
            self.run("token", self.today, lambda: {"renewed": bool(self.kis.token(renew=True))}),
            self.run("calendar", self.today, self.calendar, once=True),
        ])

    def prep(self) -> bool:
        """07:30 거래 제한과 공시"""
        t = self.today
        return all([
            self.run("master", t, self.master),
            self.run("disclosures", t, lambda: self.disclosures(t - timedelta(days=4), t)),
        ])

    def official(self) -> bool:
        """13:30 지난 거래일의 공식 시세. 며칠 빠졌으면 빠진 날도 함께 받는다."""
        t = self.today
        last = cal.prev_open(self.conn, t)
        ok = [self.run("prices_official", d, lambda d=d: self.official_prices(d))
              for d in self.missing_official(last - timedelta(days=10), last)]
        ok.append(self.run("schedules", t, lambda: self.schedules(t - timedelta(days=30), t + timedelta(days=30))))
        ok.append(self.run("corp_actions", t, lambda: self.corp_actions(t - timedelta(days=30))))
        ok.append(self.run("compare", last, lambda: self.compare(last), once=True))
        return all(ok)

    def evening(self) -> bool:
        """20:30 당일 시세, 지수, 공시"""
        t = self.today
        return all([
            self.run("prices_evening", t, lambda: self.evening_prices(t)),
            self.run("index", t, lambda: self.index(t)),
            self.run("disclosures", t, lambda: self.disclosures(t, t)),
            self.run("corp_actions", t, lambda: self.corp_actions(t - timedelta(days=30))),
            self.run("breadth", t, lambda: self.breadth(t)),
            not self.settings.kis_account or self.run("account_close", t, lambda: self.account_close(t), once=True),
        ])

    def backfill(self, start: date = FIRST_DAY, max_calls: int = 9000) -> bool:
        """과거 자료를 처음부터 받는다. 하루 한도에 닿으면 멈추고, 다시 부르면 남은 날부터 이어 간다."""
        t = self.today
        yesterday = t - timedelta(days=1)
        # 앞 단계가 안 되면 뒤 단계의 결과가 틀리므로 여기서는 바로 멈춘다
        if not (self.run("calendar", t, self.calendar, once=True)
                and self.run("past_calendar", t, lambda: self.past_calendar(start, yesterday), once=True)
                and self.run("index_history", t, lambda: self.index_history(start, yesterday), once=True)):
            return False
        last = cal.prev_open(self.conn, t)
        for d in self.missing_official(start, last):
            if self.data_go.http.calls >= max_calls:
                log.info("오늘 쓸 호출 수를 다 썼습니다. 내일 다시 부르면 %s부터 이어 갑니다", d)
                return False
            if not self.run("prices_official", d, lambda d=d: self.official_prices(d)) and d != last:
                return False
        for a in _windows(start, t):
            if not self.done("backfill_events", a[0]) and not self.run("backfill_events", a[0], lambda a=a: {
                    "schedules": self.schedules(*a), "disclosures": self.disclosures(a[0], min(a[1], t))}):
                return False
        return all([self.run("corp_actions", t, lambda: self.corp_actions(start)),
                    self.run("breadth", t, lambda: self.breadth(last))])


def breadth_of(conn, day: date, days: list[date]) -> dict:
    """days는 day를 포함하는 거래일 목록이다. 앞의 20거래일만 읽는다."""
    out = universe.select(conn, day)
    symbols = out.loc[out["eligible"], "symbol"].tolist()
    if not symbols:
        return {"universe": 0, "above20": 0, "surge": 0, "plunge": 0}
    since = days[max(0, days.index(day) - 20)]
    df = adjust(load_prices(conn, day, since=since, symbols=symbols), day)
    g = df.groupby("symbol")["close"]
    last = df.groupby("symbol").tail(1).set_index("symbol")
    ma = g.apply(lambda c: c.tail(20).mean() if len(c) >= 20 else float("nan"))
    move = (last["close"] / last["base"] - 1).round(9)  # 딱 10%가 소수점 오차로 빠지지 않게
    return {"universe": len(symbols), "above20": int((last["close"] > ma).sum()),
            "surge": int((move >= 0.1).sum()), "plunge": int((move <= -0.1).sum())}


def _windows(start: date, end: date, days: int = 80):
    # 마지막 구간은 매일 도는 작업이 채우므로 끝난 구간만 '완료'로 남아도 빠지는 날이 없다
    while start <= end:
        yield start, min(start + timedelta(days=days - 1), end)
        start += timedelta(days=days)


def check_prices(rows: list[dict], need_market: bool = True) -> list[str]:
    """행끼리 겹치면 오류로 멈추고, 한 행의 값이 이상하면 목록으로 돌려준다."""
    if not rows:
        raise QualityError("받은 행이 없습니다")
    if len({(r["trade_date"], r["symbol"]) for r in rows}) != len(rows):
        raise QualityError("같은 종목이 두 번 들어 있습니다")
    if need_market and {r["market"] for r in rows} != {"KOSPI", "KOSDAQ"}:
        raise QualityError("코스피와 코스닥이 모두 있어야 합니다")
    bad = []
    for r in rows:
        o, h, lo, c = r["open"], r["high"], r["low"], r["close"]
        if c is None or c <= 0 or r["diff"] is None or r["volume"] is None or r["value"] is None:
            raise QualityError(f"{r['symbol']}: 종가, 전일 대비, 거래량 가운데 빈 값이 있습니다")
        if c - r["diff"] <= 0:
            bad.append(f"{r['symbol']} 기준가")
        elif r["volume"] > 0 and o and h and lo and not (lo <= min(o, c) and max(o, c) <= h):
            bad.append(f"{r['symbol']} 고가·저가")
    return bad


def compare_closes(conn, day: date) -> dict:
    rows = conn.execute("""
        SELECT o.symbol, o.close AS official, k.close AS kis FROM price_latest o
        JOIN price_latest k ON k.source = 'KIS' AND k.trade_date = o.trade_date AND k.symbol = o.symbol
        WHERE o.source = 'DATA_GO_KR' AND o.trade_date = %s ORDER BY 1""", (day,)).fetchall()
    return {"both": len(rows),
            "diff": [f"{r['symbol']} {r['official']}≠{r['kis']}" for r in rows if r["official"] != r["kis"]]}
