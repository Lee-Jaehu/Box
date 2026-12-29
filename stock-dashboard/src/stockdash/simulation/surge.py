"""급등을 미리 찾는 힘. 시점마다 급등 확률이 높은 다섯 종목을 고르고, 등급마다 얼마나 맞혔는지를 평소 발생률과 견준다.

많이 움직이는 종목은 급등도 급락도 잦다. 그래서 무작위뿐 아니라 '변동성이 큰 순서'보다도 나아야 한다.
"""

import numpy as np

from ..model.rules import COST
from ..surge.model import average_precision
from .dataset import LEVELS
from .evaluation import LEAST, _est, best, num, per_day, strict
from .walk import VOL, Pred, Walk

PICKS = 5
AFTER = 5                      # 급등한 뒤에도 이어지는지 보는 거래일
TRAIL = 2.0


def paths(k: Walk, rows: np.ndarray, h: int) -> dict[str, np.ndarray]:
    """고른 행마다 산 뒤 h거래일의 고가, 저가, 종가(산 가격 대비). 열이 거래일이다."""
    p, t, col = k.w.c.parts, k.w.t[rows], k.w.col[rows]
    ahead = np.minimum(t[:, None] + np.arange(1, h + AFTER + 1), k.w.c.T - 1)
    buy = p["open"][np.minimum(t + 1, k.w.c.T - 1), col].astype(float)[:, None]
    return {x: p[x][ahead, col[:, None]] / buy - 1 for x in ("high", "low", "close")}


def details(k: Walk, rows: np.ndarray, level: str, hit: np.ndarray) -> dict:
    """맞힌 종목이 어떻게 움직였는지. 급등까지 걸린 날, 그 전에 내린 폭, 그 뒤, 팔 신호가 최고가보다 먼저였는지"""
    _, h, move = LEVELS[level]
    if not hit.any():
        return {}
    v, r = paths(k, rows[hit], h), np.arange(hit.sum())
    up = v["high"][:, :h] >= move - 1e-6
    day = np.argmax(up, axis=1)
    before = np.where(np.arange(h) <= day[:, None], v["low"][:, :h], np.inf).min(axis=1)
    known = k.w.t[rows[hit]] + day + 1 + AFTER < k.w.c.T
    later = (1 + v["close"][r, day + AFTER]) / (1 + v["close"][r, day]) - 1
    # 팔 신호: 산 뒤 최고 종가에서 하루 변동폭의 두 배만큼 내려와 마감한 날
    wide = k.w.c.parts["f:atr_pct"][rows[hit]][:, None] * TRAIL
    close, top = v["close"][:, :h] + 1, np.maximum.accumulate(np.maximum(v["close"][:, :h] + 1, 1), axis=1)
    sign = close < top * (1 - wide)
    first, peak = np.where(sign.any(axis=1), np.argmax(sign, axis=1), h), np.argmax(v["high"][:, :h], axis=1)
    return {"days": num(np.median(day + 1)), "dip": num(np.median(np.minimum(before, 0))), "after": num(np.median(later[known]) if known.any() else None),
            "kept": num((later[known] > 0).mean() if known.any() else None), "early": num((first < peak).mean())}


def study(k: Walk, preds: dict[str, Pred], sample: np.ndarray, before: int) -> list[dict]:
    out = []
    for level, p in preds.items():
        name, h, move = LEVELS[level]
        y, t = k.w.level[level][k.at], k.t
        # 결과를 보는 가격은 다음 거래일 시가다. 살 수 없던 종목은 처음부터 빠져 있다
        with np.errstate(invalid="ignore"):
            end = k.w.c.parts["close"][np.minimum(k.w.t[k.at] + h, k.w.c.T - 1), k.w.col[k.at]] / k.w.c.parts["open"][np.minimum(k.w.t[k.at] + 1, k.w.c.T - 1), k.w.col[k.at]] - 1
        rows = []
        for m in [*k.plan.models, VOL]:
            ok = sample & np.isfinite(y) & np.isfinite(p.score[m])
            days = np.unique(t[ok])
            if len(days) < LEAST:
                continue
            pick = best(t, np.where(ok, p.score[m], np.nan), k=PICKS)
            top, base = per_day(t[pick], y[pick], days), per_day(t[ok], y[ok], days)
            e = _est(top - base, days, h)
            rows.append({"level": level, "name": name, "h": h, "move": move, "model": m, "points": len(days), "picks": int(pick.sum()), "hits": int(y[pick].sum()),
                         "rate": num(top.mean()), "base": num(base.mean()), "lift": num(top.mean() / base.mean() if base.mean() > 0 else None), "p": num(e.p),
                         "ap": num(average_precision(p.score[m][ok], y[ok])), "net": num(end[pick].mean() - COST), "net_all": num(end[ok].mean() - COST),
                         **(details(k, k.at[np.flatnonzero(pick)], level, y[pick] > 0) if move > 0 else {}), "_top": top, "_days": days})
        vol = next((r for r in rows if r["model"] == VOL), None)
        for r in rows:                                  # 변동성 순서로 고른 것과의 차이
            if vol is not None and r is not vol and len(r["_days"]) == len(vol["_days"]):
                d = _est(r["_top"] - vol["_top"], r["_days"], h)
                r["over_vol"], r["over_p"] = num(d.b), num(d.p)
        out += rows
    judged = [r for r in out if r["model"] not in ("M0", VOL)]
    # 급락은 많이 맞힐수록 그 모델로 피할 수 있다는 뜻이라 방향이 같다
    q = strict([max(r["p"] if r["p"] is not None else 1.0, r.get("over_p") if r.get("over_p") is not None else 1.0) for r in judged], before)
    for r, x in zip(judged, q, strict=True):
        r["q"] = num(x)
        r["verdict"] = "후보" if x < 0.05 and r["rate"] > r["base"] and (r.get("over_vol") or 0) > 0 else "근거 부족"
    return [{a: b for a, b in r.items() if not a.startswith("_")} for r in out]
