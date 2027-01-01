"""가짜 시장. DB 없이 Panel을 바로 만들거나 수집한 것처럼 DB에 넣는다. edge만큼 '최근 5일 많이 내린 종목이 더 오르는' 신호를 심는다."""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from stockdash import cal, db
from stockdash.config import ROOT, load_hours
from stockdash.model.panel import Panel

HOURS = load_hours(ROOT / "config" / "market_hours.toml")


def market(n=300, start="2020-01-02", end="2027-01-29", last="2027-01-07", edge=0.0, seed=0, value=2e10, splits=True):
    rng = np.random.default_rng(seed)
    every = pd.bdate_range(start, end)
    days = every[every <= last]
    T = len(days)
    m = rng.normal(0.0003, 0.010, T)
    beta, vol = rng.uniform(0.6, 1.4, n), rng.uniform(0.012, 0.035, n)
    ret, five = np.zeros((T, n)), np.zeros(n)
    for t in range(T):
        rank = five.argsort().argsort() / (n - 1) - 0.5 if t > 5 else np.zeros(n)
        ret[t] = beta * m[t] + rng.standard_t(5, n) * vol * 0.77 - edge * rank * vol
        five = ret[max(0, t - 4):t + 1].sum(axis=0)
    ret = np.clip(ret, -0.29, 0.29)
    smooth = np.exp(np.log(rng.uniform(5000, 80000, n)) + np.log1p(ret).cumsum(axis=0) - 0.5 * (vol ** 2) * np.arange(T)[:, None])
    factor = np.ones((T, n))
    if splits:                                # 종목 열에 하나는 중간에 1:5로 나눈다
        for i in range(0, n, 10):
            factor[rng.integers(200, T - 50), i] = 0.2
    cum = factor.cumprod(axis=0)
    raw = np.maximum(np.round(smooth * cum / cum[-1]), 100)
    base = np.vstack([raw[:1], raw[:-1]]) * factor
    opens = np.round(base * np.exp(rng.normal(0, 0.004, (T, n))))
    high = np.maximum(opens, raw) * (1 + np.abs(rng.normal(0, 0.004, (T, n))))
    low = np.minimum(opens, raw) * (1 - np.abs(rng.normal(0, 0.004, (T, n))))
    amount = value * np.exp(rng.normal(0, 0.6, n) + rng.normal(0, 0.4, (T, n)))
    f = {"open": opens, "high": high, "low": low, "close": raw, "base": base, "factor": base / np.vstack([base[:1], raw[:-1]]),
         "value": amount, "volume": amount / raw, "shares": np.full((T, n), 1e8) / cum}
    f["factor"][0] = 1.0
    f["cum"] = f["factor"].cumprod(axis=0)
    f |= {"present": np.ones((T, n)), "kosdaq": np.broadcast_to((np.arange(n) % 2).astype(float), (T, n)).copy(),
          "common": np.ones((T, n)), "restricted": np.zeros((T, n)), "pending": np.zeros((T, n))}
    k = 60 * n // 100
    d = pd.DataFrame({"day": np.sort(rng.integers(1, T + 1, T * k // 60)), "col": rng.integers(0, n, T * k // 60)})
    d["dilution"], d["report"] = (rng.random(len(d)) < 0.02).astype(float), (rng.random(len(d)) < 0.1).astype(float)
    index = {"KOSPI": 2200 * np.exp(np.cumsum(m)), "KOSDAQ": 700 * np.exp(np.cumsum(m * 1.1 + rng.normal(0, 0.004, T)))}
    return Panel(days, every[T].date() if T < len(every) else (days[-1] + pd.offsets.BDay(1)).date(),
                 np.array([f"{i:05}0" for i in range(n)]), f, index, d)


def vanish(q, i, start, stop=None):
    """전 종목 시세에서 빠진 날들"""
    for k in ("open", "high", "low", "close", "base", "factor", "cum", "value", "volume"):
        q.f[k][start:stop, i] = np.nan
    q.f["present"][start:stop, i] = 0


def price_rows(p, days=None, source="DATA_GO_KR"):
    """가짜 시장의 시세. 증권사 값에는 이름, 시장, 상장주식수가 없다."""
    f, rows, kis = p.f, [], source == "KIS"
    for t in range(len(p.days)) if days is None else days:
        for i, s in enumerate(p.symbols):
            if not f["present"][t, i]:
                continue
            c = int(f["close"][t, i])
            o, h, lo = (0 if np.isnan(f[k][t, i]) else int(f[k][t, i]) for k in ("open", "high", "low"))
            rows.append({"source": source, "trade_date": p.days[t].date(), "symbol": str(s), "name": None if kis else f"가상 {i}",
                         "market": None if kis else "KOSDAQ" if f["kosdaq"][t, i] else "KOSPI", "open": o,
                         "high": max(h, o, c) if o else 0, "low": min(lo, o, c) if o else 0, "close": c,
                         "diff": c - round(f["base"][t, i]), "volume": int(f["volume"][t, i]), "value": int(f["value"][t, i]),
                         "shares": None if kis else int(f["shares"][t, i]), "ex_code": None})
    return rows


def index_rows(p, days=None):
    return [{"source": "KIS", "trade_date": p.days[t].date(), "index_code": k, "open": round(float(v[t]) * 0.999, 2),
             "close": round(float(v[t]), 2)} for k, v in p.index.items() for t in (range(len(p.days)) if days is None else days)]


def store(conn, p, days=None):
    """가짜 시장을 수집한 것처럼 DB에 넣는다. days를 주면 그 날들의 시세만 넣고 달력은 끝까지 넣는다."""
    first, last = p.days[0].date(), p.days[-1].date()
    opened = {d.date() for d in p.days} | {p.next_day}
    end = date(last.year + 1, 1, 31)
    cal.save_days(conn, {d: d in opened or (d > p.next_day and d.weekday() < 5)
                         for d in (first + timedelta(i) for i in range((end - first).days + 1))}, HOURS, "시험")
    db.save_prices(conn, price_rows(p, days))
    db.save_index(conn, index_rows(p, days))


def master(i, **kw):
    return {"symbol": f"{i:05}0", "isin": f"KR7{i:05}0003", "name": f"가상 {i}", "market": "KOSPI", "group_code": "ST",
            "is_spac": False, "is_preferred": False, "is_halted": False, "is_delisting": False, "is_managed": False,
            "warn_code": "00", "overheat_code": "0", "listed_on": date(2010, 1, 4), "sector": "0013"} | kw
