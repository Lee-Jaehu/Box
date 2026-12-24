"""키가 없어도 화면을 볼 수 있게 가짜 자료로 DB를 채운다. 빈 DB에만 넣고, 시각은 2027-01-14 09:12로 고정한다."""

import math
import random
from datetime import date, datetime, time, timedelta

from . import account, cal, db
from .config import KST, Settings, load_hours
from .jobs import Collector, breadth_of
from .watch import save_quotes

NOW = datetime(2027, 1, 14, 9, 12, tzinfo=KST)
TODAY = NOW.date()
START = date(2025, 10, 1)
CLOSED = {date(2025, 10, 3), date(2025, 10, 6), date(2025, 10, 7), date(2025, 10, 8), date(2025, 10, 9),
          date(2025, 12, 25), date(2025, 12, 31), date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17),
          date(2026, 2, 18), date(2026, 3, 2), date(2026, 5, 1), date(2026, 5, 5), date(2026, 5, 25), date(2026, 6, 3),
          date(2026, 8, 17), date(2026, 9, 24), date(2026, 9, 25), date(2026, 10, 5), date(2026, 10, 9),
          date(2026, 12, 25), date(2026, 12, 31), date(2027, 1, 1)}
# 이름, 어제 종가, 오늘 등락, 수량, 평단
HELD = [("D", 8570, -50, 118, 8430), ("C", 23350, -250, 41, 23950), ("B", 53200, 200, 19, 51900)]
CASH = 2_077_940
SEED = 5_000_000


def code(i: int) -> str:
    return f"0D{i:03}0"  # 실제 종목과 겹치지 않게 글자를 넣는다


def _tick(p: float) -> int:
    step = next(s for lim, s in [(2000, 1), (5000, 5), (20000, 10), (50000, 50), (200000, 100), (500000, 500),
                                 (math.inf, 1000)] if p < lim)
    return max(step, round(p / step) * step)


def _walk(rng, days, last, vol, drift=0.0004, jump=0.0) -> list[dict]:
    """끝 값이 last인 일봉"""
    logs = [0.0]
    for _ in days[1:]:
        logs.append(logs[-1] + rng.gauss(drift, vol))
    logs[-1] = logs[-1] if not jump else logs[-2] + jump
    closes = [_tick(last * math.exp(v - logs[-1])) for v in logs]
    out, prev = [], closes[0]
    for d, c in zip(days, closes, strict=True):
        o = _tick(prev * (1 + rng.gauss(0, vol / 4)))
        hi, lo = (_tick(f(o, c) * (1 + s * abs(rng.gauss(0, vol / 3)))) for f, s in ((max, 1), (min, -1)))
        volume = int(rng.lognormvariate(0, 0.35) * 6e9 / c * (3 if rng.random() < 0.03 else 1))
        out.append({"trade_date": d, "open": o, "high": max(hi, o, c), "low": min(lo, o, c), "close": c,
                    "diff": c - prev, "volume": volume, "value": volume * c})
        prev = c
    return out


def _split(bars: list[dict], at: int, ratio: int) -> None:
    """at번째 날에 액면분할. 그 앞의 원가격은 ratio배로 되돌린다."""
    for b in bars[:at]:
        for k in ("open", "high", "low", "close", "diff"):
            b[k] *= ratio
        b["volume"] //= ratio


def fill(conn, settings: Settings) -> None:
    if conn.execute("SELECT 1 FROM price_raw LIMIT 1").fetchone() or account.load_now(conn):
        raise RuntimeError("이미 자료가 있는 DB입니다. 예시 자료는 새 DB에만 넣을 수 있습니다")
    rng = random.Random(7)
    with conn.transaction():
        conn.execute("INSERT INTO app_meta VALUES ('demo_now', %s)", (NOW.isoformat(),))
        every = [START + timedelta(i) for i in range((date(2027, 1, 29) - START).days + 1)]
        cal.save_days(conn, {d: d.weekday() < 5 and d not in CLOSED for d in every},
                      load_hours(settings.hours_file), "예시")
        days = cal.open_days(conn, START, TODAY - timedelta(days=1))

        names = {"A": 40000, **{n: p for n, p, *_ in HELD}, "E": 15400, "F": 71200}
        stocks = [(f"가상종목 {n}", p) for n, p in names.items()]
        stocks += [(f"가상종목 {i}", _tick(math.exp(rng.uniform(8, 12)))) for i in range(7, 121)]
        prices, master = [], []
        for i, (name, last) in enumerate(stocks, 1):
            bars = _walk(rng, days, last, 0.012 if i <= 6 else rng.uniform(0.012, 0.04),
                         jump=0.12 if i % 17 == 0 else -0.13 if i % 40 == 0 else 0)
            if name == "가상종목 E":
                _split(bars, len(bars) - 30, 5)
            market = "KOSPI" if i % 2 else "KOSDAQ"
            prices += [{**b, "source": "DATA_GO_KR", "symbol": code(i), "name": name, "market": market,
                        "shares": 10_000_000, "ex_code": None} for b in bars]
            master.append({"symbol": code(i), "isin": f"KR7{code(i)}000", "name": name, "market": market,
                           "group_code": "ST", "is_spac": False, "is_preferred": False, "is_halted": False,
                           "is_delisting": False, "is_managed": False, "warn_code": "00", "overheat_code": "0",
                           "listed_on": date(2010, 1, 4)})
        db.save_prices(conn, prices)
        db.save_master(conn, days[-1], master)
        for market, last, drift in (("KOSPI", 3020, 0.0012), ("KOSDAQ", 910, 0.0002)):
            db.save_index(conn, [{"source": "KIS", "trade_date": b["trade_date"], "index_code": market,
                                  "open": b["open"], "close": b["close"]}
                                 for b in _walk(rng, days, last, 0.008, drift)])
        since = days[-60]
        Collector(conn, settings, now=lambda: NOW).corp_actions(since)
        conn.execute("UPDATE alert_log SET sent_at = now()")
        act = conn.execute("SELECT * FROM corp_action_now").fetchone()
        conn.execute("INSERT INTO corp_action (symbol, kind, ex_date, factor, status, source, payload) "
                     "SELECT symbol, 'SPLIT', ex_date, factor, 'CONFIRMED', 'USER', payload FROM corp_action "
                     "WHERE id = %s", (act["id"],))
        for n, (i, back, title) in enumerate([
                (1, 18, "단일판매ㆍ공급계약체결"), (1, 42, "분기보고서 (2026.09)"), (2, 9, "주요사항보고서(자기주식취득결정)"),
                (3, 42, "분기보고서 (2026.09)"), (4, 25, "현금ㆍ현물배당결정"), (5, 33, "주식분할결정")]):
            day = days[-back]
            db.save_disclosures(conn, [{"rcept_no": f"{day:%Y%m%d}{n:06}", "symbol": code(i), "corp_code": f"{i:08}",
                                        "report_nm": title, "rcept_dt": day, "usable_from": cal.next_open(conn, day)}])
        _account(conn, rng, days)
        for d in days[-60:]:
            db.save_breadth(conn, d, breadth_of(conn, d, days))


def _account(conn, rng, days) -> None:
    symbol = {name: code(i) for i, name in enumerate(["A", "D", "C", "B"], 1)}
    rows = []
    for n, base, diff, *_ in [*HELD, ("A", 40000, 50, 0, 0)]:
        price, volume = base + diff, rng.randint(20_000, 60_000)
        rows.append({"symbol": symbol[n], "price": price, "base": base, "open": base, "high": max(base, price) + 50,
                     "low": min(base, price) - 50, "volume": volume, "value": volume * price})
    save_quotes(conn, rows, TODAY, NOW - timedelta(seconds=4))

    held = [{"symbol": symbol[n], "name": f"가상종목 {n}", "qty": q, "avg": avg, "cost": q * avg, "price": base + diff,
             "value": q * (base + diff), "pnl": q * (base + diff - avg), "bought_today": 0}
            for n, base, diff, q, avg in HELD]

    def snapshot(holdings, cash, buy=0, sell=0):
        stock = sum(h["value"] for h in holdings)
        return {"holdings": holdings, "total": stock + cash, "stock": stock, "cash": cash,
                "cost": sum(h["cost"] for h in holdings), "buy_amt": buy, "sell_amt": sell, "cost_amt": 0}

    now = snapshot(held, CASH)
    account.save_now(conn, now, NOW - timedelta(seconds=4))
    # 지난 기록. 현금 변화는 모두 그날 사고판 금액으로 맞춘다
    first = days.index(date(2026, 11, 26))
    path, v = [], SEED
    for _ in days[first:]:
        path.append(v)
        v *= 1 + rng.gauss(0.0003, 0.0035)
    end = now["total"] + 12_350  # 어제 총평가금액
    past = days[first:]
    before = None
    for i, d in enumerate(past):
        total = round(SEED + (path[i] - SEED) + (end - path[-1]) * i / (len(past) - 1))
        cash = round(CASH + (SEED - CASH) * 0.6 * (1 - i / (len(past) - 1)) / 2)
        move = 0 if before is None else cash - before
        before = cash
        a = {**snapshot([], cash, max(0, -move), max(0, move)), "total": total, "stock": total - cash}
        account.save_day(conn, d, a, datetime.combine(d, time(15, 41), KST))


def check(conn) -> None:
    """예시 DB에 진짜 자료가 섞이지 않게 수집 명령을 막는다."""
    if conn.execute("SELECT to_regclass('app_meta') AS t").fetchone()["t"] and db.demo_now(conn):
        raise RuntimeError("예시 자료 DB입니다. 진짜 자료는 다른 DB에 받으세요 (DATABASE_URL)")


