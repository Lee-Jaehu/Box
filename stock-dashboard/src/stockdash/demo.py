"""키가 없어도 화면을 볼 수 있게 가짜 자료로 DB를 채운다. 빈 DB에만 넣고, 시각은 2027-02-25 09:12로 고정한다."""

import math
import random
from datetime import date, datetime, time, timedelta

from psycopg.types.json import Jsonb

from . import account, brief, cal, db, feeds, pins, us
from .config import KST, Settings, load_hours
from .jobs import Collector, breadth_of
from .watch import save_quotes

NOW = datetime(2027, 2, 25, 9, 12, tzinfo=KST)
TODAY = NOW.date()
START = date(2025, 10, 1)
CLOSED = {date(2025, 10, 3), date(2025, 10, 6), date(2025, 10, 7), date(2025, 10, 8), date(2025, 10, 9),
          date(2025, 12, 25), date(2025, 12, 31), date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17),
          date(2026, 2, 18), date(2026, 3, 2), date(2026, 5, 1), date(2026, 5, 5), date(2026, 5, 25), date(2026, 6, 3),
          date(2026, 8, 17), date(2026, 9, 24), date(2026, 9, 25), date(2026, 10, 5), date(2026, 10, 9),
          date(2026, 12, 25), date(2026, 12, 31), date(2027, 1, 1),
          date(2027, 2, 8), date(2027, 2, 9), date(2027, 3, 1)}
# 이름, 어제 종가, 오늘 등락, 수량, 평단
HELD = [("D", 8570, -50, 118, 8430), ("C", 23350, -250, 41, 23950), ("B", 53200, 200, 19, 51900)]
# 미국 주식. 이름, 구분, 수량, 산 가격(달러), 지금 가격, 산 때의 환율. 환율과 가격은 모두 지어낸 값이다
US_HELD = [("A", "MINI", 1.284173, 241.85, 0.018, 1391.0), ("B", "MINI", 0.602911, 402.36, 0.015, 1452.0),
           ("C", "MINI", 3.018264, 60.05, 0.022, 1437.0), ("D", "STOCK", 2, 139.20, 0.012, 1405.0)]
CASH = 2_077_940
SEED = 5_000_000
# 해외 값의 크기와 지난밤 변화. 금리는 %p. 구리는 아직 나오지 않은 것으로 둔다
LEVEL = {"SPX": 6900, "NASDAQ": 23000, "SOX": 7100, "VIX": 17.5, "USDKRW": 1412, "USDJPY": 152, "US2Y": 3.6, "US10Y": 4.1, "US30Y": 4.7, "US10Y_REAL": 1.9,
         "WTI": 64, "COPPER": 9400, "GOLD": 3950}
NIGHT = {"SPX": -0.0084, "NASDAQ": -0.0132, "SOX": -0.0347, "VIX": 0.112, "WTI": 0.0216, "GOLD": 0.0058, "US2Y": 0.03, "US10Y": 0.06, "US30Y": 0.05, "US10Y_REAL": 0.04}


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
        every = [START + timedelta(i) for i in range((date(2027, 3, 31) - START).days + 1)]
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
                           "listed_on": date(2010, 1, 4), "sector": None})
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
        conn.cursor().executemany("INSERT INTO job_run (job, run_date, status, started_at, finished_at, detail) VALUES (%s, %s, 'OK', %s, %s, %s)", [
            ("disclosures", TODAY, NOW - timedelta(minutes=100), NOW - timedelta(minutes=99), Jsonb({})),
            ("compare", days[-2], NOW - timedelta(hours=19), NOW - timedelta(hours=19), Jsonb({"both": len(master), "diff": []}))])
        _account(conn, rng, days)
        _us(conn, random.Random(11))
        _model(conn)
        _forecasts(conn, settings, [d for d in days if d.year == 2027] + [TODAY])
        _factors(conn, days, [m["symbol"] for m in master])
        _morning(conn, days)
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
    first = len(days) - 34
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


def _us_walk(rng, days, last, vol) -> list[dict]:
    """끝 값이 last인 달러 일봉"""
    logs = [0.0]
    for _ in days[1:]:
        logs.append(logs[-1] + rng.gauss(0.0006, vol))
    out, prev = [], None
    for d, v in zip(days, logs, strict=True):
        c = round(last * math.exp(v - logs[-1]), 2)
        o = round((prev or c) * (1 + rng.gauss(0, vol / 4)), 2)
        hi, lo = (round(f(o, c) * (1 + s * abs(rng.gauss(0, vol / 3))), 2) for f, s in ((max, 1), (min, -1)))
        volume = int(rng.lognormvariate(0, 0.35) * 4e8 / c * (3 if rng.random() < 0.03 else 1))
        out.append({"trade_date": d, "open": o, "high": hi, "low": lo, "close": c, "volume": volume})
        prev = c
    return out


def _us(conn, rng) -> None:
    """미국 주식 40일. 종목을 하나씩 사 모은 것처럼 만든다. 저장은 진짜 코드가 한다."""
    at = NOW.replace(hour=8, minute=17)
    end = us.day_of(at)
    days = [d for i in range(520, -1, -1) if (d := end - timedelta(days=i)).weekday() < 5]
    bars = {name: _us_walk(rng, days, last, vol) for name, _, _, last, vol, _ in US_HELD}
    close = {name: {b["trade_date"]: b["close"] for b in rows} for name, rows in bars.items()}
    for name, rows in bars.items():
        us.save_bars(conn, f"DEMO{name}", "NAS", rows, at)
    ats = [t for i in range(56, -1, -1) if us.day_of(t := at - timedelta(days=i)) == t.astimezone(us.NEW_YORK).date()]
    for n, t in enumerate(ats):
        left = 1 - n / (len(ats) - 1)      # 처음 1, 마지막 0
        rate = 1418.0 + 26 * math.sin(5 * left) * left
        rows = []
        for i, (name, kind, qty, _, _, bought) in enumerate(US_HELD):
            if n < i * 9:
                continue
            p, buy = close[name][us.day_of(t)], close[name][us.day_of(ats[i * 9])]
            rows.append({"pdno": f"DEMO{name}", "prdt_name": f"가상 미국 {name}", "ccld_qty_smtl1": str(qty), "buy_crcy_cd": "USD",
                         "ovrs_now_pric1": str(p), "bass_exrt": f"{rate:.2f}", "frcr_evlu_amt2": f"{qty * p:.6f}",
                         "frcr_pchs_amt": f"{qty * buy:.6f}", "pchs_rmnd_wcrc_amt": f"{qty * buy * bought:.0f}", "kind": kind})
        us.save(conn, us.parse({k: [r for r in rows if r["kind"] == k] for k in us.KINDS}), t)


def _model(conn) -> None:
    """S8용 가짜 실험 결과. 수익률과 IC는 지어낸 값이고, 판정만 진짜 코드로 한다."""
    import numpy as np

    from .model import features, judge, train, trials
    g = np.random.default_rng(9)
    for kind in ("LEAK", "SHUFFLE", "REPEAT", "RULE"):
        trials.save_check(conn, kind, True, {}, "예시")
    trials.save_check(conn, "RANGE", True, {"cover": 0.81, "by_day": [0.80, 0.81, 0.81, 0.82, 0.81], "loss": 0.0101, "loss_simple": 0.0106}, "예시")
    conn.execute("INSERT INTO history_check (trials, detail) VALUES (6, %s)", (Jsonb({"rows": [], "why": ["예시"]}),))
    trials.register(conn)
    base = [0.052, 0.047, 0.061, -0.012, 0.038, 0.055, 0.049, 0.038]
    halves = [f"{y}H{h}" for y in range(2023, 2027) for h in (1, 2)]
    share = {"rel_ret_20": 14, "vol_20": 12, "value_surge": 10, "dist_ma20": 9, "ret_5": 8, "ln_mcap": 7}
    common = g.standard_normal(984)
    for no, (sr, k) in enumerate([(0.35, 0.45), (0.72, 0.6), (0.58, 0.7), (1.05, 0.85), (0.81, 0.75), (1.93, 1.0)], 1):
        z = 0.6 * common + 0.8 * g.standard_normal(984)
        names = features.SETS[trials.TRIALS[no - 1][1]]
        left = [n for n in names if n not in share]
        weight = {**{n: v for n, v in share.items() if n in names}, **{n: 40 / len(left) for n in left}}
        ic = [round(v * k, 4) for v in base]
        pred = np.linspace(0.402, 0.468, 10)
        metrics = {
            "ic": float(np.mean(ic)), "ic_t": 4.6 * k, "brier": 0.2451 * (1 - 0.003 * k), "brier_base": 0.2451,
            "folds": [{"name": n, "ic": v, "days": 123} for n, v in zip(halves, ic, strict=True)],
            "months": [{"m": f"{n[:4]}-{m + (6 if n[-1] == '2' else 0):02}", "ic": round(v + g.normal(0, 0.02), 4)}
                       for n, v in zip(halves, ic, strict=True) for m in range(1, 7)],
            "deciles": [{"pred": float(q), "real": float(0.432 + (q - 0.432) * 0.8 + g.normal(0, 0.004)), "n": 98_400,
                         "se": 0.007} for q in pred],
            "influence": [{"name": n, "share": v / sum(weight.values())} for n, v in sorted(weight.items(), key=lambda x: -x[1])],
            "rows": 984_000, "first": "2023-01-02", "last": "2026-12-30",
            "returns": (0.006 * ((z - z.mean()) / z.std(ddof=1) + sr / judge.YEAR ** 0.5)).round(9).tolist(),
            "trips": 520 + 41 * no, "trip_mean": 0.0011 * sr, "win_rate": 0.45 + 0.01 * k, "hold_mean": 6.2,
            "missed": {}, "reasons": {}, "trip_mean_slip2": 0.0011 * sr - 0.0007, "trip_mean_zero": 0.0011 * sr,
            "small": {"sharpe": sr * 0.8, "trips": 300, "trip_mean": 0.001 * sr}}
        conn.execute("INSERT INTO trial_result (trial_no, status, metrics) VALUES (%s, 'DONE', %s)", (no, Jsonb(metrics)))
    trials.save_verdict(conn)
    version = train.version_of(conn)["version"]
    conn.execute(
        "INSERT INTO model_artifact (model_id, version, fit_from, fit_to, valid_from, valid_to, data_hash, code_commit, "
        "seed, file_path, file_sha256, calibration, tech_checks) VALUES (%s, %s, '2023-12-04', '2026-12-01', '2027-01-04', "
        "'2027-06-30', '예시', '예시', 7, '예시', '예시', '{}', %s)",
        (f"{version}-2027H1", version, Jsonb([{"id": i, "ok": True} for i in ("input", "repeat", "file")])))


class _Guess:
    """지어낸 점수를 내놓는 가짜 모델. 저장, 후보 고르기, 채점은 진짜 코드가 한다."""

    def __init__(self, columns: list[str], z):
        import numpy as np
        g = np.random.default_rng(len(z))
        share = g.standard_exponential((len(z), len(columns))) * g.choice([1.0, 1.0, -0.6], (len(z), len(columns)))
        self.phi = share / share.sum(axis=1, keepdims=True).clip(3) * z[:, None]
        self.z = self.phi.sum(axis=1)

    def predict(self, X):
        return 1 / (1 + 2.718281828459045 ** -self.z)

    def explain(self, X):
        return self.phi


class _Range:
    """지어낸 가격 범위. 가운데를 종목마다 조금씩 옮긴다."""

    def __init__(self, shift):
        self.shift = shift

    def predict(self, X, vol):
        from .model import learn
        q = learn.simple_range(vol)
        return q + 0.15 * self.shift[:, None, None] * q[:, :, 2:]


def _forecasts(conn, settings: Settings, days: list[date]) -> None:
    """올해 첫 거래일부터 매일 저장하고 채점한 것처럼 만든다. 점수에는 실제 결과를 조금 섞어 IC가 0.04쯤 되게 한다."""
    import numpy as np

    from .model import features, learn, observe, panel
    from .model.dataset import labels
    from .model.features import SETS, Rows
    m = observe.models_for(conn, TODAY)[0]
    columns = SETS[m["recipe"]["info"]]
    p = panel.load(conn, days[-2])
    every = features.build(p)
    real = labels(p, every).ret
    g, first = np.random.default_rng(4), len(p.days) - len(days)
    calib, inputs = learn.Calibration(0.43, 0.0, 1.0, 0.0, 0.42), learn.input_ref(columns, every.X, every.t)
    for t in range(first, len(p.days)):
        d = days[t - first]
        last, now = p.days[t].date(), datetime.combine(p.days[t].date(), time(21, 1), KST) + timedelta(seconds=int(g.integers(5, 40)))
        own = (every.t == t) & np.isfinite(every.vol)
        r = Rows(every.t[own], every.col[own], every.X[own], every.vol[own])
        ret = np.nan_to_num(real[own])
        z = 0.11 * (0.06 * ret / (r.vol * 5 ** 0.5) + g.standard_normal(len(r.t)))
        models = {"model": _Guess(columns, z), "calib": calib, "inputs": inputs, "range": _Range(g.uniform(-1, 1, len(r.t)))}
        x = observe.compute(conn, m, models, p.upto(t), r, d, now)
        observe.save(conn, m, x, learn.reasons(columns, models["model"].phi, x.raw, calib), d, last, now, now, 1.0)
        c = Collector(conn, settings, now=lambda d=d: datetime.combine(d, time(7, 50, 4), KST))
        observe._lock(c)
        conn.execute("UPDATE prediction_digest SET emailed_at = locked_at WHERE trade_date = %s", (d,))
        if d == TODAY:
            continue
        conn.execute("INSERT INTO prediction_check (trade_date, version, same, digest_ok, detail, at) VALUES (%s, %s, true, true, %s, %s)",
                     (d, m["version"], Jsonb({"max_prob_diff": 0, "gone": [], "new": [], "changed": {}}),
                      datetime.combine(d, time(13, 50), KST)))
    c = Collector(conn, settings, now=lambda: NOW)
    for run in conn.execute("SELECT * FROM prediction_run ORDER BY trade_date").fetchall()[:len(days) - 5]:
        observe._score(c, run)
    buys = conn.execute("SELECT p.symbol, f.base_close::int AS close, p.entry_cap::int AS cap FROM prediction p JOIN price_range_forecast f "
                        "USING (trade_date, version, symbol) WHERE trade_date = %s AND horizon = 1 AND is_candidate ORDER BY rank",
                        (TODAY,)).fetchall()
    rows = []
    for i, b in enumerate(buys):              # 둘째는 매수 상한을 넘긴 모습
        price = _tick(b["cap"] * 1.006) if i == 1 else _tick(b["close"] * (1 + float(g.uniform(-0.008, 0.008))))
        rows.append({"symbol": b["symbol"], "price": price, "base": b["close"], "open": b["close"], "high": max(price, b["close"]),
                     "low": min(price, b["close"]), "volume": 30_000, "value": 30_000 * price})
    save_quotes(conn, rows, TODAY, NOW - timedelta(seconds=4))
    # 아침에 새로 걸린 거래 제한. 저장한 예측은 그대로 두고 화면에서만 뺀다
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, %s, true, '{투자경고}', '{}')",
                 (buys[4]["symbol"], datetime.combine(TODAY, time(7, 31), KST)))


def _factors(conn, days: list[date], symbols: list[str]) -> None:
    """S10용. 관계를 일부러 심은 가짜 시장을 만들고, 찾는 일은 진짜 시험 코드가 한다. AI의 글은 예시로 적어 둔 것이다."""
    import numpy as np
    import pandas as pd

    from .brain import catalog as cat
    from .brain import data, exam, example, run
    close = {r["symbol"]: float(r["close"]) for r in conn.execute("SELECT symbol, close FROM price_raw WHERE trade_date = %s", (days[-1],))}
    d = example.make(days[-1], T=1000, n=len(symbols), fade=110, symbols=np.array(symbols), closes=np.array([close[s] for s in symbols]))
    for first in (date(2026, 11, 2), date(2027, 2, 1)):        # 달마다 첫 거래일에 한 시험 가운데 둘만 만든다
        past = data.upto(d, int(d.p.days.searchsorted(pd.Timestamp(first))))
        run.register(conn)
        items, info = exam.exam(past, run.hypos(conn))
        got = run.store(conn, past, items, info)
    run.check(conn, d, conn.execute("SELECT * FROM factor_run ORDER BY id DESC LIMIT 1").fetchone())

    # 마지막 날의 움직임을 나눠 보려면 그날의 시장 값이 있어야 한다. 늦게 발표되는 값은 마지막 이틀을 비워 둔다
    use, rows = days[-15:], []
    for k, v in d.x.items():
        x = cat.DRIVER[k]
        if not x.series:
            continue
        level = np.cumsum(v[-len(use):])
        base = LEVEL.get(x.series[0], 3 if x.diff else 100)
        level = base + level if x.diff else base * np.exp(level)
        for at, y in list(zip(use, level, strict=True))[:-2 if x.late else None]:
            seen = (at - timedelta(days=3 if at.weekday() == 0 else 1)) if x.before else at
            rows.append((x.series[0], seen, round(float(y), 6), x.name, datetime.combine(at, time(6, 40), KST) if x.before else datetime.combine(at, time(21, 10), KST)))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash, received_at) VALUES (%s,%s,%s,%s,'예시',1,'예시',%s)", rows)

    who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd, cost_usd, ended_at, status, detail) "
                       "VALUES ('검증', '분석', '예시', 0.01, 0, now(), '끝', %s) RETURNING id", (Jsonb({"run": got["run"]}),)).fetchone()["id"]
    conn.execute("INSERT INTO factor_note (run_id, body, agent_run_id) VALUES (%s, %s, %s)", (
        got["run"], ("외국인 순매수와 5거래일 뒤 수익의 관계가 약해져서 이제 확인된 요소로 세지 않아요. 미국 반도체 지수와 반도체 업종의 관계는 새로 쌓인 자료에서도 이어졌어요. "
                     "함께 움직였다는 결과이고, 원인은 확인하지 못했어요."), who))
    for key, channel, why, other in (
            ("SENS:SOX:반도체:0", "수익성", "미국 반도체 주가에는 전 세계 반도체 주문에 대한 기대가 먼저 담겨서, 다음 날 국내 반도체 회사의 이익 기대도 함께 바뀌어요.",
             "미국 주식 전체가 오른 날이라 함께 올랐을 수 있어요."),
            ("SENS:SPX:코스피:0", "위험", "세계 투자자가 위험을 더 지려는 날에는 한국 주식도 함께 사요.", "같은 뉴스에 두 시장이 차례로 반응했을 뿐일 수 있어요.")):
        conn.execute("UPDATE factor_hypo SET channel = %s, why = %s, other = %s, plausible = '높음' WHERE id = %s AND why IS NULL", (channel, why, other, key))
    run.add(conn, "SENS", "USDKRW", "자동차", 0, "KRW_WEAK", 1, "원화가 약해지는 흐름이 이어질 때 환율이 이익 전망에 더 크게 반영될 수 있어요.", "AI", "수익성",
            "원화가 약한 때는 세계 경기가 나쁜 때와 겹쳐요.")


def _morning(conn, days: list[date]) -> None:
    """S1 '아침 요약'용. 06:41에 첫 판을 만들고, 07:31에 들어온 것과 늦게 나온 미국 금리를 더해 08:21에 둘째 판을 만든다."""
    from .brain import writer
    last, before = days[-1], days[-2]
    t = lambda hhmm, d=TODAY: datetime.combine(d, time.fromisoformat(hhmm), KST)
    names = {s.id: s for s in feeds.load_series()}

    def night(ids, at):
        for i in ids:
            r = conn.execute("SELECT value::float8 AS v FROM macro_latest WHERE series = %s ORDER BY obs_date DESC LIMIT 1", (i,)).fetchone()
            rows = [(last, (r["v"] if r else LEVEL[i]) + NIGHT[i] if names[i].unit == "%" else r["v"] * (1 + NIGHT[i]))]
            for d, v in rows if r else [(before, LEVEL[i]), *rows]:
                conn.execute("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash, received_at) VALUES (%s,%s,%s,%s,'예시',1,'예시',%s)",
                             (i, d, round(v, 2), names[i].name, at))

    def filed(i, title, d, n, at):
        conn.execute("INSERT INTO disclosure (rcept_no, symbol, corp_code, report_nm, rcept_dt, usable_from, received_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                     (f"{d:%Y%m%d}{n:06}", code(i), f"{i:08}", title, d, cal.next_open(conn, d), at))

    for i in (6, 5):
        pins.add(conn, code(i), False)
    rates = [i for i in NIGHT if names[i].unit == "%"]
    night([i for i in NIGHT if i not in rates], t("06:40"))
    filed(4, "단일판매ㆍ공급계약체결", last, 901, t("20:31", last))
    filed(2, "[기재정정]주요사항보고서(자기주식취득결정)", last, 902, t("20:31", last))
    filed(3, "임원ㆍ주요주주특정증권등소유상황보고서", last, 903, t("20:31", last))
    filed(2, "영업(잠정)실적(공정공시)", date(2026, 2, 27), 904, t("20:31", date(2026, 2, 27)))
    conn.execute("INSERT INTO cash_dividend (symbol, record_date, ex_date, pay_date, amount, payload, payload_hash, received_at) VALUES (%s,%s,%s,%s,620,'{}','예시',%s)",
                 (code(4), date(2027, 3, 2), date(2027, 2, 26), date(2027, 4, 20), t("13:31", last)))
    conn.execute("INSERT INTO corp_schedule (symbol, kind, ex_date, payload, payload_hash, received_at) VALUES (%s,'BONUS',%s,'{\"record_date\": \"20270304\"}','예시',%s)",
                 (code(6), date(2027, 3, 3), t("13:31", last)))
    for n, (hhmm, d, title, who) in enumerate([("16:12", last, "가상종목 B, 공급 계약 규모는", [4]), ("18:40", last, "가상업종 이번 주 일정 모음", [2, 4]), ("06:02", TODAY, "가상종목 D 자사주 매입 기간 바꿔", [2])]):
        conn.execute("INSERT INTO news_title (srno, at, title, provider, source, symbols, received_at) VALUES (%s,%s,%s,'가상통신','예시',%s,%s)",
                     (f"예시{n}", t(hhmm, d), title, [code(i) for i in who], t(hhmm, d) + timedelta(minutes=40)))
    brief.make(conn, t("06:41"), [])

    night(rates, t("08:20"))
    filed(5, "주요사항보고서(유상증자결정)", TODAY, 905, t("07:31"))
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, %s, true, '{단기과열}', '{}')", (code(6), t("07:31")))
    brief.make(conn, t("08:21"), [])

    # AI의 문장도 예시다. 숫자는 저장한 줄에서 옮기고, 진짜 답과 같은 검사를 지나야 한다
    b = brief._latest(conn, TODAY)
    lines = brief._lines(conn, b)
    at = lambda i: next(x for x in lines if x["body"].get("id") == i)
    pct = lambda i: f"{abs(at(i)['body']['change']) * (1 if at(i)['body']['diff'] else 100):.2f}"
    deal = next(x for x in lines if x["part"] == "filing" and x["symbol"] == code(4))
    body = {"market": [{"text": f"미국 반도체 지수가 {pct('SOX')}% 내려 가장 크게 움직였고, 나스닥 종합은 {pct('NASDAQ')}%, S&P500은 {pct('SPX')}% 내렸어요", "nos": [at(i)["no"] for i in ("SOX", "NASDAQ", "SPX")]},
                       {"text": f"미국 10년물 금리는 {pct('US10Y')}%p, WTI 원유는 {pct('WTI')}% 올랐어요", "nos": [at(i)["no"] for i in ("US10Y", "WTI")]}],
            "stocks": [{"symbol": code(4), "text": "매출에 견줘 큰 공급 계약을 맺었다고 알렸어요. 금액과 기간은 원문에 있어요", "nos": [deal["no"]]}]}
    known = {str(x["no"]): {"text": x["text"], "change": x["body"].get("change")} for x in lines}
    assert all(writer.usable(x["text"], [str(n) for n in x["nos"]], known) for x in body["market"] + body["stocks"])
    who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd, cost_usd, ended_at, status, detail) "
                       "VALUES ('요약', '분석', '예시', 0.01, 0, now(), '끝', '{}') RETURNING id").fetchone()["id"]
    conn.execute("INSERT INTO brief_note (day, version, agent_run_id, body, at) VALUES (%s,%s,%s,%s,%s)", (TODAY, b["version"], who, Jsonb(body), t("08:22")))


def check(conn) -> None:
    """예시 DB에 진짜 자료가 섞이지 않게 수집 명령을 막는다."""
    if conn.execute("SELECT to_regclass('app_meta') AS t").fetchone()["t"] and db.demo_now(conn):
        raise RuntimeError("예시 자료 DB입니다. 진짜 자료는 다른 DB에 받으세요 (DATABASE_URL)")


