"""지어낸 시장. 예시 화면과 시험에 쓴다. 어떤 관계를 심었는지 알고 있어서, 검증이 그것을 되찾는지 볼 수 있다."""

from datetime import date

import numpy as np
import pandas as pd

from ..model.panel import Panel
from . import catalog as cat
from .data import Data, build

# 심은 관계: 업종 → {시장 요소: 하루 민감도}. 나머지 짝은 모두 관계가 없다
PLANTED = {"자동차": {"USDKRW": 0.35}, "항공": {"WTI": -0.12, "USDKRW": -0.40}, "반도체": {"SOX": 0.30}, "정유": {"WTI": 0.15},
           "은행": {"KTB3Y": 0.06}, "증권": {"DEPOSIT": 0.25}, "식품": {}, "기계": {}, "화학": {}, "게임": {}, "제약·바이오": {}, "건설": {}}
RIGHTS_DAY, RIGHTS_AFTER, CANCEL_AFTER = -0.045, -0.030, 0.012   # 유상증자 당일과 그 뒤 20일, 자사주 소각 뒤 20일


def macro(rng, T: int, lead: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """lead: 미국 주식의 하루 변화를 정해 줄 때. 나머지는 그것과 이어진 만큼 따라온다."""
    w, r, k = rng.normal(0, 0.010, T), rng.normal(0, 0.055, T), rng.normal(0, 0.030, T)
    w = w if lead is None else lead
    e = lambda s: rng.normal(0, s, T)
    return {"SPX": w, "NASDAQ": 1.2 * w + e(0.004), "SOX": 1.5 * w + e(0.011), "VIX": -4.5 * w + e(0.045), "USDKRW": -0.15 * w + e(0.0045),
            "USDJPY": e(0.0055), "US2Y": 0.8 * r + e(0.020), "US10Y": r, "US10Y_REAL": 0.9 * r + e(0.018), "KTB3Y": k,
            "KTB10Y": 0.9 * k + e(0.015), "WTI": e(0.022), "COPPER": 0.4 * w + e(0.011), "GOLD": e(0.009), "DEPOSIT": e(0.012)}


def make(last: date, T: int = 1500, n: int = 240, seed: int = 3, planted: bool = True, fade: int = 0,
         symbols: np.ndarray | None = None, closes: np.ndarray | None = None) -> Data:
    """fade일 전부터는 '외국인 순매수'의 힘을 없앤다. 매일 점검이 알아채는지 보려는 것이다."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end=pd.Timestamp(last), periods=T)
    x = macro(rng, T)
    names = list(PLANTED)
    group = np.array([names[i % len(names)] for i in range(n)], dtype=object)
    m = 0.0002 + (0.35 * x["SPX"] if planted else 0) + rng.normal(0, 0.009, T)
    kq = m * 1.05 + rng.normal(0, 0.005, T)
    kosdaq = (np.arange(n) % 2).astype(float)
    vol = rng.uniform(0.013, 0.028, n)
    ret = np.where(kosdaq > 0, kq[:, None], m[:, None]) * rng.uniform(0.7, 1.3, n) + rng.standard_t(5, (T, n)) * vol * 0.77
    ret += np.column_stack([rng.normal(0, 0.005, T) for _ in names])[:, [names.index(g) for g in group]]     # 업종끼리 함께 움직이는 몫
    flow = np.zeros((T, n))                                   # 외국인이 산 양. 며칠씩 이어진다
    e = rng.normal(0, 1, (T, n))
    for t in range(1, T):
        flow[t] = 0.7 * flow[t - 1] + e[t]
    credit = 2 + np.cumsum(rng.normal(0, 0.05, (T, n)), axis=0)
    events = []
    for kind, count, (a, b) in (("RIGHTS", 260, (RIGHTS_DAY, RIGHTS_AFTER)), ("CANCEL", 180, (0.010, CANCEL_AFTER)), ("CONTRACT", 700, (0.004, 0.0)),
                                ("DIVIDEND", 500, (0.0, 0.0)), ("BUYBACK", 260, (0.006, 0.0))):
        t, i = rng.integers(80, T - 1, count), rng.integers(0, n, count)
        events += zip(t, i, [kind] * count, strict=True)
        if planted:
            for u, c in zip(t, i, strict=True):
                ret[u, c] += a
                ret[u + 2:u + 22, c] += b / 20
    if planted:
        for g, own in PLANTED.items():
            for d, s in own.items():
                ret[:, group == g] += x[d][:, None] * s * rng.uniform(0.5, 1.5, (group == g).sum())
        for t in range(6, T):
            five = ret[t - 5:t].sum(axis=0) / vol                   # 많이 내린 종목이 되돌아오는 힘
            f = flow[t - 6:t - 1].sum(axis=0)                       # 하루 늦게 알려지는 수급
            power = 0.055 if t < T - fade else 0.0
            ret[t] += vol * (-0.055 * _z(five) + power * _z(f))
    ret = np.clip(ret, -0.29, 0.29)
    smooth = np.log1p(ret).cumsum(axis=0)
    base = np.log(rng.uniform(5000, 80000, n)) if closes is None else np.log(closes) - smooth[-1]
    close = np.maximum(np.round(np.exp(smooth + base)), 100)
    prev = np.vstack([close[:1], close[:-1]])
    opens = np.round(prev * np.exp(rng.normal(0, 0.003, (T, n))))
    amount = 2e10 * np.exp(rng.normal(0, 0.6, n) + rng.normal(0, 0.4, (T, n)))
    one, zero = np.ones((T, n)), np.zeros((T, n))
    f = {"open": opens, "high": np.maximum(opens, close) * 1.004, "low": np.minimum(opens, close) * 0.996, "close": close, "base": prev,
         "factor": one, "cum": one, "value": amount, "volume": amount / close, "shares": one * 1e8, "present": one,
         "kosdaq": np.broadcast_to(kosdaq, (T, n)).copy(), "common": one, "restricted": zero, "pending": zero}
    d = pd.DataFrame({"day": rng.integers(1, T + 1, T), "col": rng.integers(0, n, T)}).sort_values("day", ignore_index=True)
    d["dilution"], d["report"] = (rng.random(T) < 0.02).astype(float), (rng.random(T) < 0.1).astype(float)
    p = Panel(days, (days[-1] + pd.offsets.BDay(1)).date(), np.array([f"{i:05}0" for i in range(n)]) if symbols is None else symbols, f,
              {"KOSPI": 2500 * np.exp(np.cumsum(m)), "KOSDAQ": 800 * np.exp(np.cumsum(kq))}, d)
    extra = {"frgn_5": _late(pd.DataFrame(flow).rolling(5).sum().to_numpy()), "credit_20": _late(credit - np.roll(credit, 20, axis=0)),
             "short_60": _late(rng.normal(0, 1, (T, n)))}
    return build(p, group, x, extra, pd.DataFrame(events, columns=["day", "col", "kind"]))


def _late(v: np.ndarray) -> np.ndarray:
    return np.vstack([np.full((1, v.shape[1]), np.nan), v[:-1]])


def _z(v: np.ndarray) -> np.ndarray:
    return (v - v.mean()) / v.std()


def truth() -> set[str]:
    return {cat.hypo_id("SENS", d, g, 0) for g, own in PLANTED.items() for d in own}
