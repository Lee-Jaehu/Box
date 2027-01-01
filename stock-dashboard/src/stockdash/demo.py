"""키가 없어도 화면을 볼 수 있게 가짜 자료로 DB를 채운다. 빈 DB에만 넣고, 시각은 2027-02-25 11:27로 고정한다."""

import math
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

from psycopg.types.json import Jsonb

from . import account, brief, cal, db, feeds, filings, pins, us
from .config import KST, Settings, load_hours
from .jobs import Collector, breadth_of
from .watch import save_quotes

NOW = datetime(2027, 2, 25, 11, 27, 4, tzinfo=KST)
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
            ("disclosures", TODAY, NOW.replace(hour=7, minute=31), NOW.replace(hour=7, minute=32), Jsonb({})),
            ("fin", days[-1], NOW - timedelta(hours=13), NOW - timedelta(hours=13), Jsonb({"asked": 0, "saved": 0})),
            ("compare", days[-2], NOW - timedelta(hours=22), NOW - timedelta(hours=22), Jsonb({"both": len(master), "diff": []}))])
        _account(conn, rng, days)
        _us(conn, random.Random(11))
        _model(conn)
        _forecasts(conn, settings, [d for d in days if d.year == 2027] + [TODAY])
        _factors(conn, days, [m["symbol"] for m in master])
        _morning(conn, days)
        _moves(conn, settings, days[-1])
        _screen(conn, days)
        _surge(conn, days)
        _spot(conn, days)
        _paper(conn, days, master)
        _approvals(conn, days)
        _lab(conn)
        _ai(conn, [d for d in days if (d.year, d.month) == (TODAY.year, TODAY.month)])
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
        run.store(conn, past, items, info)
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

    for key, channel, why, other in (
            ("SENS:SOX:반도체:0", "수익성", "세계 반도체 주문 기대가 미국 주가에 먼저 반영된 뒤 국내 반도체 기업의 이익 기대도 변화",
             "미국 주식 전체 상승에 따른 동반 상승 가능성"),
            ("SENS:SPX:코스피:0", "위험", "세계 투자자의 위험 선호 확대 시 한국 주식 동반 매수", "같은 뉴스에 두 시장이 차례로 반응했을 가능성")):
        conn.execute("UPDATE factor_hypo SET channel = %s, why = %s, other = %s, plausible = '높음' WHERE id = %s AND why IS NULL", (channel, why, other, key))
    run.add(conn, "SENS", "USDKRW", "자동차", 0, "KRW_WEAK", 1, "원화 약세가 이어질 때 환율이 이익 전망에 더 크게 반영될 가능성", "AI", "수익성",
            "원화 약세기와 세계 경기 둔화기의 중복")


ODD = "기술도입ㆍ이전계약체결(자율공시)"        # 쉬운 말을 정해 두지 않은 이름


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
    filed(4, ODD, last, 906, t("20:31", last))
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

    # 처음 보는 공시 이름의 풀이도 예시다. 진짜 답과 같은 검사를 지나야 한다
    name, plain = filings.name_key(ODD), "외부에서 기술을 들여오거나 넘기는 계약 체결"
    assert writer.unknown(conn, brief._latest(conn, TODAY)) == [name] and writer.usable(plain, name)
    who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, day, started_at, reserved_usd, cost_usd, ended_at, status, tokens_in, tokens_out, detail) "
                       "VALUES ('요약', '간단', '예시', %s, %s, 0.01, 0.0006, %s, '끝', 1120, 410, '{\"model\": \"간단 모델 (예시)\"}') RETURNING id", (TODAY, t("08:21"), t("08:22"))).fetchone()["id"]
    conn.execute("INSERT INTO agent_gate (at, day, kind, about, choice, why, run_id) VALUES (%s,%s,'요약','filing:예시','호출','풀이 없는 공시 이름 1개',%s)", (t("08:21"), TODAY, who))
    conn.execute("INSERT INTO filing_word (title, plain, agent_run_id, at) VALUES (%s,%s,%s,%s)", (name, plain, who, t("08:22")))


# 오늘 장중에 나눈 것처럼 보일 종목: 업종 코드, 시장 민감도, 업종 민감도, 하루 고유 변동
MOVED = {4: ("0021", 0.9, 0.7, 0.014), 2: ("0021", 0.7, 0.9, 0.013), 3: ("1012", 1.1, 0.8, 0.016), 6: ("1012", 1.2, 0.6, 0.015), 5: ("0021", 0.8, 1.0, 0.011)}
JUMP = {6: ("11:22", 0.047, 0.0612), 5: ("10:38", -0.036, -0.0287)}      # 갑자기 움직인 시각과 폭, 지금까지 움직인 폭


# 오늘 거래가 몰린 것으로 지어낸 종목 → (개장 뒤 몇 분, 몇 배, 그 뒤 마감까지 오르는 폭)
TODAY_BURST = {17: (38, 26, 0.02), 29: (61, 22, 0.16), 46: (22, 30, 0.22), 58: (95, 24, 0.0), 73: (118, 20, 0.06), 90: (70, 28, 0.19)}


def _moves(conn, settings: Settings, last: date) -> None:
    """S9와 S1 '주요 변동 종목'용. 1분마다의 가격은 지어내지만, 나누고 문턱을 넘었는지 보고 답을 검사하는 일은 진짜 코드가 한다."""
    from .brain import gate, split, why
    day, rng = cal.get(conn, TODAY), random.Random(3)
    t = lambda hhmm, s=0: datetime.combine(TODAY, time.fromisoformat(hhmm), KST) + timedelta(seconds=s)
    minutes = [day["open_at"] + timedelta(minutes=i) for i in range(1, int((NOW - day["open_at"]).total_seconds() // 60) + 1)]

    def walk(end, vol):                            # 0에서 시작해 end에서 끝나는 흔들리는 길
        v = [0.0]
        for _ in minutes:
            v.append(v[-1] + rng.gauss(0, vol))
        return [x + (end - v[-1]) * i / len(minutes) for i, x in enumerate(v)][1:]

    def filed(i, title, n, at):
        conn.execute("INSERT INTO disclosure (rcept_no, symbol, corp_code, report_nm, rcept_dt, usable_from, received_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                     (f"{TODAY:%Y%m%d}{n:06}", code(i), f"{i:08}", title, TODAY, cal.next_open(conn, TODAY), at))

    filed(6, "주요사항보고서(자기주식취득결정)", 906, t("11:21", 40))
    for n, (hhmm, title, who) in enumerate([("10:05", "가상업종 오전 거래 흐름", [6, 3]), ("11:25", "가상종목 F, 자사주 1200억 원 매입", [6]), ("11:26", "가상종목 F 자사주 매입 결정", [6])]):
        conn.execute("INSERT INTO news_title (srno, at, title, provider, source, symbols, received_at) VALUES (%s,%s,%s,'가상통신','예시',%s,%s)",
                     (f"예시장중{n}", t(hhmm, 30), title, [code(i) for i in who], t(hhmm, 50)))

    index, sector = {"KOSPI": walk(0.0062, 0.0003), "KOSDAQ": walk(0.0048, 0.0004)}, {"0021": walk(0.0091, 0.0004), "1012": walk(0.0117, 0.0005)}
    share = [round(0.22 + 0.78 * (i / 78) ** 0.7, 6) for i in range(79)]
    conn.execute("INSERT INTO move_shape (as_of, share, rows, days) VALUES (%s, %s, 1800, 60)", (last, share))
    for n, d in enumerate(cal.open_days(conn, last - timedelta(days=40), last)):                   # 어젯밤 moves가 받아 둔 업종 지수 종가
        for c in sector:
            conn.execute("INSERT INTO sector_daily (code, trade_date, close) VALUES (%s, %s, %s)", (c, d, 1000 + n))
    night, quotes, crossed = split.night_moves(conn, TODAY, NOW), [], {}
    for i, (sector_code, market, own, sd) in MOVED.items():
        s, index_code = code(i), "KOSPI" if i % 2 else "KOSDAQ"
        base = float(conn.execute("SELECT close FROM price_raw WHERE symbol = %s AND trade_date = %s", (s, last)).fetchone()["close"])
        known = conn.execute("SELECT grp, betas FROM factor_stock WHERE symbol = %s ORDER BY run_id DESC LIMIT 1", (s,)).fetchone()
        betas = {k: round(b, 5) for k, (b, _) in known["betas"].items() if k not in split.LIVE}
        f = {"symbol": s, "day": TODAY, "as_of": last, "index_code": index_code, "grp": known["grp"], "market": market, "betas": betas, "sector_code": sector_code, "sector": own,
             "sector_market": 1.05, "sector_betas": dict.fromkeys(betas, 0.0), "sd": sd, "n": 250}
        conn.execute(f"INSERT INTO move_fit ({', '.join(f)}) VALUES ({', '.join(f'%({k})s' for k in f)})", {k: Jsonb(v) if isinstance(v, dict) else v for k, v in f.items()})
        if i in JUMP:
            hhmm, size, end = JUMP[i]
        else:
            q = conn.execute("SELECT (price / base - 1)::float8 AS r FROM quote_now WHERE symbol = %s", (s,)).fetchone()
            hhmm, size, end = "09:00", 0.0, q["r"]
        path = walk(end - size, 0.0005)
        for k, at in enumerate(minutes):
            done = min(1, max(0, (at - t(hhmm)).total_seconds() / 180))                # 3분에 걸쳐 움직인다
            price = _tick(base * (1 + path[k] + size * done))
            usual = split.share_at(share, at, day)
            row = split.divide(f, price / base - 1, {index_code: index[index_code][k]}, {sector_code: sector[sector_code][k]}, night, usual)
            if (no := split.save(conn, s, at, price, row, f, usual, day)):
                crossed[i] = no
        if i in JUMP:
            quotes.append({"symbol": s, "price": price, "base": base, "open": base, "high": max(price, base), "low": min(price, base), "volume": 310_000, "value": 310_000 * price})
    save_quotes(conn, quotes, TODAY, NOW - timedelta(seconds=4))

    # AI의 답도 예시다. 진짜 답과 같은 검사를 지나야 저장된다
    for i, wait, dollars, verdict, unknown in ((5, 130, 0.17, "못 찾음", "변동 시작 시점의 신규 소식 미확인"), (6, 125, 0.21, "찾음", "매입 주식의 소각 여부는 공시에 없음")):
        m = conn.execute("SELECT * FROM move WHERE id = %s", (crossed[i],)).fetchone()
        at = min(m["at"] + timedelta(seconds=wait), NOW - timedelta(seconds=20))
        case = why.Case(Collector(conn, settings, now=lambda at=at: at), m)
        case.start()
        no = {(f["kind"], f["text"]): f["no"] for f in case.facts.values()}
        if i == 6:
            deal, *press = no["공시", "주요사항보고서(자기주식취득결정)"], no["뉴스", "가상종목 F, 자사주 1200억 원 매입"], no["뉴스", "가상종목 F 자사주 매입 결정"]
            case.seen[deal] += " 취득예정금액(원) 120,000,000,000 취득예상기간 2027년 02월 26일 2027년 08월 25일"           # 원문을 읽었을 때 보이는 글
            claims = [("자기주식 1,200억 원 매입 결정 공시, 기한 8월 25일", "이유", [deal]), ("같은 내용의 기사 보도", "뒤에 나온 보도", press)]
        else:
            claims = [("오전 7시 31분 유상증자 결정 공시, 변동 약 세 시간 전", "배경", [no["공시", "주요사항보고서(유상증자결정)"]])]
        out = why.Answer(verdict=verdict, claims=[why.Claim(text=a, role=b, nos=c, quote="") for a, b, c in claims], unknown=unknown)
        assert not (wrong := case.check(out)), wrong
        who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, day, started_at, reserved_usd, cost_usd, ended_at, status, tokens_in, tokens_out, detail) "
                           "VALUES ('이유', '분석', '예시', %s, %s, 0.5, %s, %s, '끝', %s, 3900, '{\"model\": \"분석 모델 (예시)\"}') RETURNING id", (TODAY, m["at"], dollars, at, round(dollars * 4e5))).fetchone()["id"]
        conn.execute("INSERT INTO agent_gate (at, day, kind, about, choice, why, run_id) VALUES (%s,%s,'이유',%s,'호출',%s,%s)", (m["at"], TODAY, f"move:{m['id']}", gate.leads([*case.facts.values()], m["rest"], case.moved_before)[1], who))
        why.save(conn, m["id"], who, verdict, out, case, [], at)
    for key, ago in (("heard_filings", 22), ("heard_news", 134), ("why_alive", 9)):
        conn.execute("INSERT INTO app_meta VALUES (%s, %s)", (key, (NOW - timedelta(seconds=ago)).isoformat()))


def _screen(conn, days: list[date]) -> None:
    """S13용. 예시 시세 앞에 지어낸 4년을 붙인 뒤, 묶음·시험·저장·채점은 모두 진짜 코드가 한다.

    '외국인 5일 순매수'만 뒤따르는 수익률과 이어 두었다. 지어낸 4년에는 많이 내린 종목이 되돌아오는 힘이 있지만 예시 시세에는 없다.
    그래서 앞의 것은 가린 기간에서도 맞고, 뒤의 것은 열린 기간에서만 맞는다.
    """
    import numpy as np
    import pandas as pd

    from . import fin
    from .brain import data, example
    from .model.panel import Panel
    from .screen import fields, nightly, store
    got = nightly.inputs(conn, days[-1])
    p, rng = got["p"], np.random.default_rng(5)
    old = example.make(days[0] - timedelta(days=1), T=960, n=len(p.symbols), seed=8, symbols=p.symbols, closes=p.f["close"][0])
    q, T, n = old.p, 960 + len(p.days), len(p.symbols)
    fixed = {k: np.broadcast_to(p.f[k][0], (960, n)) for k in ("cum", "shares", "kosdaq", "common")}
    fixed |= {k: q.f[k] * np.nanmean(p.f[k], axis=0) / q.f[k].mean(axis=0) for k in ("volume", "value")}
    f = {k: np.vstack([fixed[k] if k in fixed else q.f.get(k, np.full((960, n), np.nan)), v]) for k, v in p.f.items()}
    joined = Panel(q.days.append(p.days), p.next_day, p.symbols, f, {k: np.concatenate([q.index[k] * v[0] / q.index[k][-1], v]) for k, v in p.index.items()},
                   pd.concat([q.disclosures, p.disclosures.assign(day=p.disclosures["day"] + 960)], ignore_index=True))

    close = f["close"] / f["cum"]
    ahead = np.zeros((T, n))
    ahead[:-6] = close[6:] / close[1:-5] - 1                         # 그날 저녁에는 알 수 없는 값이다. 지어낸 관계를 심는 데만 쓴다
    ahead = (ahead - ahead.mean(axis=1, keepdims=True)) / 0.05
    noise = lambda size, keep=0.8: size * pd.DataFrame(rng.normal(0, 1, (T, n))).ewm(alpha=1 - keep).mean().to_numpy() * np.sqrt((1 + keep) / (1 - keep))
    flows = {"frgn_5": noise(0.05) + 0.008 * ahead, "orgn_5": noise(0.05), "prsn_5": noise(0.06), "short_5": np.abs(noise(0.04)), "credit": 0.3 + np.abs(noise(1.2, 0.99))}

    ends = pd.date_range(q.days[0] - pd.Timedelta(days=200), days[-1], freq="QE")
    size, margin, grow = 1.1 * close[-1] * 1e7, rng.uniform(-0.04, 0.16, n), rng.normal(0.06, 0.15, (len(ends) + 1, n))
    reports = [{"id": k * n + i, "symbol": str(s), "corp_code": f"{i:08}", "year": e.year, "code": list(fin.MONTHS)[e.quarter - 1], "fs": "CFS", "rcept_no": f"{k}-{i}",
                "on": (e + pd.Timedelta(days=45 if e.quarter < 4 else 80)).date(), "sales": size[i] * e.quarter / 4, "sales_was": size[i] * e.quarter / 4 / (1 + max(grow[k, i], -0.6)),
                "op": size[i] * e.quarter / 4 * (margin[i] + grow[k, i] / 5), "op_was": size[i] * e.quarter / 4 * (margin[i] + grow[k - 1, i] / 5),
                "net": size[i] * e.quarter / 4 * margin[i] * 0.8, "net_was": size[i] * e.quarter / 4 * margin[i] * 0.8, "assets": 3 * size[i], "debt": size[i] * (0.6 + i % 9 / 5),
                "equity": size[i] * (2.4 - i % 9 / 5)} for k, e in enumerate(ends) for i, s in enumerate(p.symbols)]
    reports = [r for r in reports if r["on"] <= days[-1]]
    group = np.array([list(example.PLANTED)[i % 12] for i in range(n)], dtype=object)
    events = pd.concat([old.events, data.events(conn, p.days, p.symbols).assign(day=lambda e: e["day"] + 960)], ignore_index=True)
    full = {"p": joined, "names": got["names"], "group": group, "flows": flows, "events": events, "fin": fin.as_of(reports, joined.days, p.symbols),
            "index_open": np.concatenate([np.full(960, np.nan), got["index_open"]])}

    nightly.put(conn, days[-61], fields.build(**nightly.shorter(full, T - 61)))
    c = lambda f, op, v: {"f": f, "op": op, "v": v}
    shelf = store.Shelf()
    for name, conds in (
            (None, [c("golden", "<=", 5)]), (None, [c("rsi_14", "<=", 30)]), (None, [c("rsi_14", "<=", 25)]), ("5일 급락", [c("ret_5", "<=", -10)]),
            (None, [c("high52", "<=", 0)]), (None, [c("high52", "<=", 0), c("value_surge", ">=", 2)]), (None, [c("per", "<=", 8), c("roe", ">=", 10)]),
            ("외국인 집중 매수", [c("frgn_5", ">=", 10)]), (None, [c("ev_CONTRACT", "<=", 1)]), ("흑자 전환 뒤 상승", [c("op_state", "in", ["흑자 전환"]), c("ret_20", ">=", 15)]),
            (None, [c("up_days", ">=", 5)]), (None, [c("ret_5", "<=", -12), c("market", "in", ["코스닥"])])):
        conds = fields.clean(conds, {})
        store.test(conn, shelf, conds)
        if name:
            store.save(conn, shelf, name, conds)
    nightly.put(conn, days[-1], fields.build(**full))
    _macro_past(conn, old, p)


def _macro_past(conn, old, p) -> None:
    """경제 시나리오용. 시장 요소의 지난 5년. 앞의 4년은 지어낸 시세에 심은 관계 그대로다. 뒤의 1년은 예시 시세가 먼저 있으므로
    요소를 보유 종목과 지수에 거꾸로 이어 붙인다. 최근 15거래일은 S10용으로 이미 넣은 값이다."""
    import numpy as np

    from .brain import catalog as cat
    from .brain import example
    rng, T = np.random.default_rng(12), len(p.days)
    seen = lambda at, early: (at - timedelta(days=3 if at.weekday() == 0 else 1)) if early else at
    z = lambda v: (np.nan_to_num(v) - np.nanmean(v)) / np.nanstd(v)
    back = lambda v: np.concatenate([[np.nan], v[1:] / v[:-1] - 1])
    kospi, own = back(p.index["KOSPI"]), {n: back(p.f["close"][:, i] / p.f["cum"][:, i]) for i, n in enumerate("ADCB")}
    days, nights = [d.date() for d in p.days], []
    for r in conn.execute("SELECT bars FROM us_bars"):
        close = {date.fromisoformat(b[0]): b[4] for b in r["bars"]}
        nights.append(z(back(np.array([close.get(seen(d, True), np.nan) for d in days]))))
    x = example.macro(rng, T, 0.010 * (0.35 * z(kospi) + 0.35 * sum(nights) + 0.62 * rng.normal(size=T)))
    x["USDKRW"] += 0.0045 * (-0.35 * z(own["D"]) + 0.15 * z(own["C"]))
    x["WTI"] += 0.022 * (0.40 * z(own["B"]) - 0.30 * z(own["D"]))
    x["SOX"] += 0.011 * 0.6 * z(own["C"])
    at = [d.date() for d in old.p.days] + days[:-15]
    rows = []
    for d in cat.DRIVERS:
        if not d.series:
            continue
        first = conn.execute("SELECT value::float8 AS v FROM macro_raw WHERE series = %s ORDER BY obs_date LIMIT 1", (d.series[0],)).fetchone()["v"]
        step = np.concatenate([old.x[d.id], x[d.id][:-14]])                 # 마지막 하나는 이미 넣은 첫 값으로 이어지는 변화
        down = np.cumsum(step[::-1])[::-1][1:]
        level = first - down if d.diff else first * np.exp(-down)
        rows += [(d.series[0], seen(a, d.before), round(float(v), 6), d.name, datetime.combine(a, time(6, 40), KST) if d.before else datetime.combine(a, time(21, 10), KST))
                 for a, v in zip(at, level, strict=True)]
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash, received_at) VALUES (%s,%s,%s,%s,'예시',1,'예시',%s)", rows)


def _surge(conn, days: list[date]) -> None:
    """S14용. 후보, 연구, 실험, 모의 거래를 모두 진짜 코드로 만든다. 빨리 끝나게 검증 구간을 두 반기로, 모델을 하나로 줄인다."""
    import tempfile

    from .model import learn
    from .surge import model, study, watch
    from .surge.cases import load, outcomes
    c = load(conn)
    o = outcomes(c)
    d = model.Data(c, o)
    model.register(conn, d, ("2026H1", "2026H2"), learn.SEEDS[:1])
    model.run(conn, d, None)
    study.save(conn, c)
    evening = lambda day: datetime.combine(day, time(22, 50), KST)
    for rule in watch.RULES:
        rows = watch.rows_of(c, rule)
        for t in range(c.T - 60, c.T - 1):
            watch.record(conn, c, rule, t, date.fromisoformat(c.day(t + 1)), rows[c.parts["t"][rows] == t], evening(date.fromisoformat(c.day(t))))
    with tempfile.TemporaryDirectory() as folder:
        watch.scan(conn, c, evening(days[-1]), watch.Alike(c, o), model.predict(conn, d, Path(folder)))


def _spot(conn, days: list[date]) -> None:
    """S14 '장중 감지'용. 1분마다의 값은 지어내지만 그날의 종가와 거래대금에 맞추고, 감지와 채점과 판정은 진짜 코드가 한다."""
    import numpy as np

    from .surge import example, spot, spotter
    q, g = spotter.cube(conn), np.random.default_rng(5)
    price = {(r["symbol"], r["trade_date"]): r for r in conn.execute(
        "SELECT DISTINCT ON (symbol, trade_date) symbol, trade_date, (close - diff)::float8 AS base, close::float8 AS close, value::float8 AS value FROM price_raw "
        "WHERE trade_date >= %s ORDER BY symbol, trade_date, source, revision DESC", (days[-66],))}
    back = days[-65:-45]                                        # 앞의 20거래일은 지난 분봉으로 되돌린 것으로 둔다
    for d in [*days[-65:], TODAY]:
        t = q.T if d == TODAY else q.info["days"].index(str(d))
        b, day = spot.basis(q, t - 1), cal.get(conn, d)
        if d == TODAY:
            base = np.array([price[s, days[-1]]["close"] for s in b.symbols])
            where = {n: i for i, n in enumerate(b.names)}
            minutes, v = example.day(g, b, day["open_at"], day["close_at"], base, burst={where[f"가상종목 {n}"]: x for n, x in TODAY_BURST.items() if f"가상종목 {n}" in where})
            keep = sum(m <= NOW for m in minutes)
            minutes, v = minutes[:keep], {k: x[:keep] for k, x in v.items()}
        else:
            own = [price[s, d] for s in b.symbols]
            minutes, v = example.day(g, b, day["open_at"], day["close_at"], *(np.array([r[k] for r in own]) for k in ("base", "close", "value")))
        at = datetime.combine(days[-45], time(23, 30), KST) if d in back else day["open_at"] - timedelta(minutes=20)
        spotter.store(conn, b, day, date.fromisoformat(q.day(t - 1)), d not in back, at, minutes, v, at if d in back else day["close_at"] + timedelta(minutes=2))


class _Quotes(dict):
    """하루 동안 시가에서 종가로 움직이는 예시 호가. (매도 1호가, 매수 1호가)"""

    def __init__(self, clock, rows: dict):
        super().__init__()
        self.clock, self.rows = clock, rows

    def __missing__(self, symbol: str) -> tuple[int, int]:
        day = self.clock.now().date()
        r = self.rows.get((symbol, day)) or self.rows[symbol, max(d for s, d in self.rows if s == symbol and d < day)]
        t = min(1.0, max(0.0, (self.clock.now() - datetime.combine(day, time(9), KST)) / timedelta(hours=6.5)))
        bid = _tick(r["open"] + (r["close"] - r["open"]) * t)
        return _tick(bid * 1.0008) if _tick(bid * 1.0008) > bid else bid + max(1, _tick(bid * 1.006) - bid), bid


def _paper(conn, days: list[date], master: list[dict]) -> None:
    """모의투자용. 가짜 증권사에 진짜 주문 프로그램과 감시 프로그램을 물려 28거래일을 돌린다. 값은 모두 지어낸 것이다."""
    import tempfile

    from .trade import drill, plan
    from .trade.broker import PaperBroker, PaperReader
    from .trade.guard import Guard
    from .trade.sim import Clock, Sim
    from .trade.trader import Trader
    first = days[-28]
    db.save_master(conn, first, master)
    told = ("끊긴 뒤 전체 정지, 다시 이어진 뒤 해제", "답 없는 주문은 내역에서 찾아 연결, 닿지 않은 주문은 확인 뒤 정리", "24주 가운데 18주 체결, 6주 취소. 보유 18주 일치",
            "거절된 주문은 다시 보내지 않고 토큰만 갱신", "거절된 주문은 다시 보내지 않고 다음 차례에 처리", "두 번 꺼졌다 켜짐. 다시 보낸 주문 없음",
            "꺼진 뒤 30초 안에 1건, 그 뒤로는 다시 켤 때까지 0건", "직전에 누르면 보내지 않음, 확인 뒤나 직후에 누르면 바로 취소하고 체결된 5주는 보유로 기록", "첫 주문 전에 전체 정지, 되팔아 수량을 맞춘 뒤 해제", "취소 직전에 체결된 8주와 83주 모두 보유로 기록",
            "보낸 주문을 내역에서 찾아 연결, 다시 보낸 주문 없음", "끝까지 읽지 못한 11번은 대조 기록 없음, 이어진 뒤 일치", "매도는 체결, 매수 2종목은 보내지 않음, 마감 뒤 종료", "어긋난 동안 매수 정지, 매도는 계속. 맞으면 저절로 해제",
            "나타날 때까지 새 주문 0건, 나타난 뒤 같은 주문으로 연결", "3초 늦으면 다시 보고 계속, 2분 늦으면 전체 정지. 다시 맞을 때까지 해제 거절, 새 주문 0건",
            "보낸 주문은 끝까지 확인, 버전이 같아질 때까지 새 주문 0건", "바뀐 개장 시각 10분 뒤부터 주문, 거래정지 종목은 주문 0건")
    for name, text in zip(drill.DRILLS, told, strict=True):
        conn.execute("INSERT INTO paper_drill (name, code, ok, detail, at) VALUES (%s, %s, true, %s, %s)", (name, drill.code(), text, datetime.combine(first, time(8, 2), KST)))
    rows = {(r["symbol"], r["trade_date"]): r for r in conn.execute(
        "SELECT DISTINCT ON (symbol, trade_date) symbol, trade_date, name, open::float8 AS open, close::float8 AS close FROM price_raw WHERE trade_date >= %s ORDER BY symbol, trade_date, source, revision DESC", (days[-30],))}
    clock = Clock(datetime.combine(first, time(8, 5), KST))
    sim = Sim(clock, price=_Quotes(clock, rows), names={s: r["name"] for (s, _), r in rows.items()})
    with tempfile.TemporaryDirectory() as folder:
        keys = Settings(dsn="", state_dir=Path(folder), **drill.KEYS)
        both = [Trader(conn, PaperBroker(keys, now=clock.now, **sim.http_kw()), now=clock.now, sleep=clock.sleep, planner=lambda *a: plan.make(*a, check=lambda *_: None)),
                Guard(conn, PaperReader(keys, now=clock.now, **sim.http_kw()), now=clock.now, sleep=clock.sleep)]
        for p in both:
            p.start()
        conn.execute("INSERT INTO paper_ask (kind, body, at) VALUES ('START', '{\"strategy\": \"surge:volume\"}', %s)", (clock.now(),))
        for n, d in enumerate([*days[-28:], TODAY]):
            clock.at = datetime.combine(d, time(8, 5), KST)
            picks = [r["symbol"] for r in conn.execute("SELECT symbol FROM surge_watch w JOIN surge_scan s USING (rule, as_of) WHERE rule = 'volume' AND target = %s ORDER BY rank", (d,))]
            sim.depth = {s: 7 for s in picks[n % 3:n % 3 + 1]} if n % 4 == 1 or d == TODAY else {}         # 가끔 일부만 체결된다
            sim.faults = [("order-cash", "답 없음")] if n == 9 else []                                      # 한 번은 답을 못 받아 주문 내역에서 찾는다
            drill.play(lambda: both, clock, NOW if d == TODAY else datetime.combine(d, time(15, 42), KST), 60 if d == TODAY else 3600)


def _approvals(conn, days: list[date]) -> None:
    """실계좌 주문 승인용. 팔 종목 하나와 지난 여섯 거래일의 승인 연습. 확인 결과는 그날 시가로 지어냈다."""
    version = conn.execute("SELECT version FROM prediction_run WHERE trade_date = %s", (TODAY,)).fetchone()["version"]
    symbol, opened = code(3), days[-12]                  # 가상종목 C. 실계좌 예시의 보유 수량과 같다
    conn.execute("INSERT INTO position (version, symbol, opened_on, qty, cost_amount, stop_price) VALUES (%s, %s, %s, 41, 981950, 23600)", (version, symbol, opened))
    conn.execute("INSERT INTO exit_decision (decided_for, version, symbol, decision, reasons, close, stop_price, holding_days, created_at) VALUES (%s, %s, %s, 'SELL', '{손절}', 23350, 23600, 13, %s)",
                 (TODAY, version, symbol, datetime.combine(days[-1], time(21, 2), KST)))
    for n, d in enumerate(days[-6:]):
        rows = conn.execute("SELECT p.symbol, p.rank, p.entry_cap::int AS cap, r.open::int AS open, r.name FROM prediction p JOIN price_raw r ON r.symbol = p.symbol AND r.trade_date = p.trade_date "
                            "WHERE p.trade_date = %s AND p.version = %s AND p.is_candidate ORDER BY p.rank LIMIT %s", (d, version, 2 + n % 2)).fetchall()
        start, given = datetime.combine(d, time(9), KST), datetime.combine(days[days.index(d) - 1], time(21, 18 + n), KST)
        for i, r in enumerate(rows):
            most, ask, gone = 1_000_000 // r["cap"], _tick(r["open"] * 1.001), (n, i) == (2, 1)
            a = conn.execute("INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, granted_at, expires_at, revoked_at, seen) VALUES (%s, %s, %s, 'BUY', %s, %s, 'RESERVED', '내 휴대폰', %s, %s, %s, %s) RETURNING id",
                             (d, version, r["symbol"], most, r["cap"], given, start + timedelta(minutes=20), given + timedelta(minutes=6) if gone else None, Jsonb({"name": r["name"], "rank": r["rank"]}))).fetchone()["id"]
            if not gone:
                why = "승인 후 새 공시 · 주요사항보고서(유상증자결정)" if (n, i) == (4, 0) else f"매도 1호가 {ask:,}원 · 매수 상한 초과" if ask > r["cap"] else None
                conn.execute("INSERT INTO approval_check (approval_id, at, reason, price, qty, binding, limits) VALUES (%s, %s, %s, %s, %s, %s, '{}')",
                             (a, start + timedelta(minutes=10, seconds=4 + i), why, *((None, None, None) if why else (ask, most, "approved"))))


def _lab(conn) -> None:
    """시뮬레이션용. 묶음은 예시지만 등록, 학습, 채점, 매매, 재표본추출은 모두 진짜 코드가 한다. 빨리 끝나게 작게 줄인다."""
    import tempfile

    from .brain import example
    from .simulation import config, execution, runner, store
    from .surge.cases import load
    small = {"stocks": 40, "models": ["M0", "M1", "M2", "M5", "M9"], "train_years": 2, "retrain": 240, "thin": 10, "resamples": 30, "paths": 1000}
    c = load(conn)
    macro = example.make(date.fromisoformat(c.day(c.T - 1)), T=c.T, n=12).x      # 시장 요소도 지어낸 값이라 주가와 관계가 없다
    source = lambda _: (c, macro, lambda: execution.of_cube(c))
    with tempfile.TemporaryDirectory() as folder:
        for name, more in (("모델 비교", {"rounds": 60, "step": 10, "horizons": [1, 5, 20], "surge": False, "ablation": False, "trading": False}),
                           ("전체", {"rounds": 80, "step": 6, "horizons": [1, 5, 20]})):
            run = store.register(conn, config.clean(config.preset(name).body() | small | more))
            runner.execute(conn, run, Path(folder), source)
    _lab_note(conn, run)
    waiting = store.register(conn, config.clean(config.preset("변수 제거").body() | small | {"rounds": 100}))
    conn.execute("UPDATE sim_run SET status = 'RUNNING', started_at = now(), step = '변수 제거 C04', done = 17, total = 42 WHERE id = %s", (waiting,))


def _lab_note(conn, run: int) -> None:
    """AI 분석의 예시. 비교와 판정은 진짜 코드의 것이고, 글만 AI 대신 여기서 지었다."""
    from .simulation import explain, store
    x = explain.Case(conn, run)
    x.call("compare", {"conditions": [{"field": "atr_pct", "side": "높음"}, {"field": "시장 상황", "side": "금리 하락기"}]})
    row = x.board.rows
    best = lambda q: sorted((r for r in row if x.about(q, r) and r["p"] is not None), key=lambda r: (-(r["b"] > 0), r["p"]))[:2]
    text = {"info": "하루 변동폭과 변동성이 높은 종목에서 급락 비율이 더 높음. 많이 움직이는 종목의 성격일 가능성", "industry": "급락 비율이 평균보다 높은 업종이 있으나 여러 업종을 함께 비교한 우연을 배제하지 못함",
            "filing": "예측 뒤의 공시와 급락이 겹친 사례가 적어 판단 근거 부족", "foreign": "외국인이 많이 산 종목에서 급락이 더 잦다는 근거 없음. 오히려 적게 산 쪽에서 비율이 높음",
            "market": "시장 상황에 따른 급락 비율의 차이는 우연과 구분되지 않음", "new": "지금의 정보로는 급락을 충분히 가르지 못함. 변동성이 비슷한 종목끼리 가를 정보 필요"}
    ideas = [r for r in sorted(row, key=lambda r: r["p"] if r["p"] is not None else 1) if r["p"] is not None and r["b"] > 0 and not r["after"] and r["grade"] != "근거 없음"][:3]
    why = (("하루에도 크게 오르내리는 종목은 며칠 사이의 낙폭도 커지기 쉬움", "급락뿐 아니라 급등도 잦은 종목의 성격일 수 있음"), ("최근의 불안정한 거래가 예측 기간에도 이어질 가능성", "앞의 가설과 사실상 같은 종목을 가리킬 수 있음"),
           ("매수 주체가 줄어든 종목은 매물을 받아 줄 자금이 부족할 가능성", "주가가 먼저 내려 외국인이 뒤따라 판 결과일 수 있음"))
    out = explain.Reply(summary="급락은 많이 움직이는 종목에 몰렸고, 업종·수급·시장 상황으로는 뚜렷하게 갈리지 않음",
                        answers=[explain.Reason(question=q, text=t, nos=[r["no"] for r in best(q)]) for q, t in text.items()],
                        needs=[explain.Need(name="투자경고·투자위험 지정 이력", why="지정 뒤의 급락을 미리 구분할 수 있는 정보"), explain.Need(name="장중 체결 강도", why="종가 기준 정보만으로는 매도 집중을 확인할 수 없음")],
                        ideas=[explain.Guess(no=r["no"], why=a, other=b) for r, (a, b) in zip(ideas, why, strict=False)])
    if bad := x.check(out):                            # 예시의 글도 진짜와 같은 검사를 지난다
        raise RuntimeError(bad[0])
    who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, day, started_at, reserved_usd, cost_usd, ended_at, status, tokens_in, tokens_out, detail) "
                       "VALUES ('실험', '분석', '예시', %s, %s, 0.5, 0.19, %s, '끝', 71000, 4600, %s) RETURNING id",
                       (TODAY, NOW - timedelta(hours=2), NOW - timedelta(hours=2), Jsonb({"sim": run, "model": "분석 모델 (예시)"}))).fetchone()["id"]
    conn.execute("INSERT INTO agent_gate (at, day, kind, about, choice, why, run_id) VALUES (%s,%s,'실험',%s,'호출','화면이나 명령으로 요청',%s)", (NOW - timedelta(hours=2), TODAY, f"sim:{run}", who))
    explain.keep(conn, run, who, x, out)
    if first := conn.execute("SELECT id FROM sim_idea WHERE run_id = %s ORDER BY id LIMIT 1", (run,)).fetchone():
        store.decide(conn, first["id"], "채택")


def check(conn) -> None:
    """예시 DB에 진짜 자료가 섞이지 않게 수집 명령을 막는다."""
    if conn.execute("SELECT to_regclass('app_meta') AS t").fetchone()["t"] and db.demo_now(conn):
        raise RuntimeError("예시 자료 DB입니다. 진짜 자료는 다른 DB에 받으세요 (DATABASE_URL)")


def _ai(conn, days: list[date]) -> None:
    """AI 사용 현황용. 이번 달에 부른 것과 부르지 않은 것의 기록을 지어낸다. 오늘 것은 앞에서 화면마다 만들었다."""
    at = lambda i, hhmm: datetime.combine(days[i], time.fromisoformat(hhmm), KST)
    said = {"호출": "변동 전에 알려진 소식 2건", "규칙": "변동 전에 알려진 공시·기사와 업종 동반 변동 없음", "표본": "표본 확인 · 변동 전에 알려진 공시·기사와 업종 동반 변동 없음"}

    def run(when, kind, choice, why, usd, tokens, out, status="끝", tier="분석") -> int:
        who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, day, started_at, ended_at, reserved_usd, cost_usd, status, tokens_in, tokens_out, detail) "
                           "VALUES (%s,%s,'예시',%s,%s,%s,0.5,%s,%s,%s,%s,%s) RETURNING id",
                           (kind, tier, when.date(), when, when + timedelta(minutes=2), usd, status, tokens, out, Jsonb({"model": f"{tier} 모델 (예시)"}))).fetchone()["id"]
        conn.execute("INSERT INTO agent_gate (at, day, kind, about, choice, why, run_id) VALUES (%s,%s,%s,'예시',%s,%s,%s)", (when, when.date(), kind, choice, why, who))
        return who

    def skip(when, kind, choice, why, who=None):
        conn.execute("INSERT INTO agent_gate (at, day, kind, about, choice, why, run_id) VALUES (%s,%s,%s,'예시',%s,%s,%s)", (when, when.date(), kind, choice, why, who))

    run(at(0, "22:31"), "검증", "호출", "설명 없는 관계 5건, 달라진 상태 2건", 0.083, 6200, 2900)
    who = run(at(1, "08:21"), "요약", "호출", "풀이 없는 공시 이름 3개", 0.0009, 1210, 560, tier="간단")
    skip(at(1, "08:36"), "요약", "재사용", "풀이 없는 공시 이름 3개", who)
    for i, (hhmm, usd) in enumerate((("10:12", 0.021), ("13:40", 0.018), ("09:47", 0.024), ("11:05", 0.017), ("14:22", 0.02), ("10:51", 0.023), ("09:33", 0.019))):
        day = min(2 * i + 1, len(days) - 1)
        run(at(day, hhmm), "이유", "호출", said["호출"], usd, round(usd * 2.4e6), 3600, tier="간단")
        for k in range(1 + i % 3):
            skip(at(day, f"1{k + 1}:2{i}"), "이유", "규칙", said["규칙"])
    run(at(4, "10:31"), "이유", "호출", said["호출"], 0.022, 52000, 3900, "버림", "간단")
    run(at(4, "10:33"), "이유", "호출", "간단 모델의 답을 버려 분석 모델에 재요청", 0.21, 84000, 4100)
    run(at(8, "13:02"), "이유", "표본", said["표본"], 0.16, 66000, 2100)
    skip(at(3, "19:20"), "실험", "규칙", "비교 41가지에서 차이 미확인")
