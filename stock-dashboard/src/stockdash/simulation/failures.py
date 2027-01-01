"""틀린 예측을 거꾸로 살핀다. 무엇 때문에 틀렸는지, 미리 알 수 있었는지, 다음에 무엇을 시험할지.

까닭은 그 뒤에 일어난 일로 나누므로 예측에 쓸 수 없다. 미리 알 수 있었는지는 예측한 날의 입력으로만 따로 본다.
"""

import numpy as np

from ..brain import stats
from ..brain.data import by_day_rank
from ..model.rules import COST
from .dataset import BAD_NEWS, PHASE_HOW, label
from .evaluation import _est, best, num, per_day, strict
from .universe import TIERS
from .walk import Pred, Walk

FALL, GAP, CRASH = -0.03, 0.03, -0.10
LEVEL = 0.05
SHOWN = 12
ENOUGH = 200                   # 고른 예측이 이보다 적으면 살피지 않는다
WHY = (("market", "시장 하락", f"보유 기간에 코스피 {FALL:.0%} 이하"), ("news", "예측 뒤에 나온 공시", "유상증자, 전환사채, 최대주주 변경"),
       ("group", "업종 하락", f"같은 업종 평균 {FALL:.0%} 이하"), ("gap", "높게 시작한 뒤 하락", f"다음 거래일 시가 +{GAP:.0%} 이상"),
       ("crash", "하루 급락", f"공시 없이 하루 {CRASH:.0%} 이하"), ("other", "그 밖", "조금씩 내린 손실"))


def picked(k: Walk, p: Pred, sample: np.ndarray, m: str, h: int) -> np.ndarray:
    """시점마다 점수가 높은 10%. k.at 안의 번호"""
    return np.flatnonzero(best(k.t, np.where(sample & np.isfinite(k.w.ret[h][k.at]), p.score[m], np.nan)))


def later_news(k: Walk, rows: np.ndarray, h: int) -> np.ndarray:
    """예측한 뒤 h거래일 안에 나쁜 공시가 나왔는지"""
    t, col, out = k.w.t[rows], k.w.col[rows], np.zeros(len(rows), dtype=bool)
    end = np.minimum(t + h, k.w.c.T - 1)
    for e in BAD_NEWS:
        if (since := k.w.news.get(e)) is not None:
            out |= np.nan_to_num(since[end, col], nan=999) < h
    return out


def causes(k: Walk, rows: np.ndarray, h: int) -> dict[str, np.ndarray]:
    """행마다 해당하는 까닭. 앞의 것이 먼저라 하나씩만 붙는다."""
    c, w = k.w.c, k.w
    p, t, col = c.parts, w.t[rows], w.col[rows]
    end, D = np.minimum(t + h, c.T - 1), np.minimum(t + 1, c.T - 1)
    r = w.ret[h]
    mean = np.full(len(rows), np.nan)
    key = {}
    for g in sorted(set(w.group[rows])):               # 같은 날 같은 업종의 다른 종목 평균
        on = np.flatnonzero((w.group == g) & np.isfinite(r))
        total = np.bincount(w.t[on], r[on], minlength=c.T)
        key[g] = (total, np.bincount(w.t[on], minlength=c.T))
    for i, (row, day) in enumerate(zip(rows, t, strict=True)):
        total, n = key[w.group[row]]
        if n[day] >= 4:
            mean[i] = (total[day] - np.nan_to_num(r[row])) / (n[day] - 1)
    path = p["close"][np.minimum(t[:, None] + np.arange(0, h + 1), c.T - 1), col[:, None]].astype(float)
    raw = {"market": p["kospi"][end] / p["kospi_open"][D] - 1 <= FALL, "news": later_news(k, rows, h), "group": mean <= FALL, "gap": p["open"][D, col] / path[:, 0] - 1 >= GAP,
           "crash": (path[:, 1:] / path[:, :-1] - 1).min(axis=1) <= CRASH}
    left, out = np.ones(len(rows), dtype=bool), {}
    for code, *_ in WHY[:-1]:
        out[code] = raw[code] & left
        left &= ~out[code]
    out["other"] = left
    return out


def study(k: Walk, p: Pred, sample: np.ndarray, m: str, h: int, phases: dict[str, np.ndarray], before: int) -> dict:
    ret = k.w.ret[h][k.at]
    pick = picked(k, p, sample, m, h)
    if len(pick) < ENOUGH:
        return {}
    lost, t = ret[pick] <= COST, k.t[pick]
    why = causes(k, k.at[pick], h)
    base = float(lost.mean())
    out = {"model": m, "h": h, "picks": len(pick), "lost": int(lost.sum()), "rate": num(base),
           "causes": [{"code": code, "name": name, "how": how, "n": int((why[code] & lost).sum()), "share": num((why[code] & lost).sum() / max(lost.sum(), 1)),
                       "loss": num(ret[pick][why[code] & lost].mean() - COST if (why[code] & lost).any() else None),
                       "won_share": num((why[code] & ~lost).sum() / max((~lost).sum(), 1))} for code, name, how in WHY]}
    days = np.unique(t)

    def split(on: np.ndarray, off: np.ndarray | None = None) -> stats.Est:
        """그 조건인 쪽과 아닌 쪽의 손실 비율 차이. 시점마다 견준다."""
        a, b = np.where(on, lost, np.nan), np.where(~on if off is None else off, lost, np.nan)
        return _est(per_day(t, a, days) - per_day(t, b, days), days, h)

    # ① 미리 알 수 있던 정보로 갈라지는지
    found = []
    for j, name in enumerate(k.w.names):
        x = k.w.X[k.at[pick], j]
        if name.startswith("x:") or name in ("mkt_ret_20", "mkt_vol_20") or np.isfinite(x).sum() < len(x) * 0.5 or np.nanstd(x) == 0:
            continue
        mid = np.nanmedian(x)
        if min((x > mid).sum(), (x <= mid).sum()) < 100:
            continue                                   # 공시처럼 대부분 같은 값이면 반으로 나눌 수 없다
        e = split(x > mid, x <= mid)
        found.append({"id": name, "name": label(name), "b": num(e.b), "p": num(e.p), "high": num(lost[x > mid].mean()), "low": num(lost[x <= mid].mean())})
    # ② 업종과 규모, 시장 상황
    group, tier = k.w.group[k.at[pick]], k.w.tier[k.at[pick]]
    where = []
    for kind, name, on in [*(("업종", g, group == g) for g in sorted(set(group))), *(("규모", s, tier == i) for i, s in enumerate(TIERS)),
                           *(("시장 상황", s, v[t]) for s, v in phases.items())]:
        if on.sum() < 30 or (~on).sum() < 30:
            continue
        # 시장 상황은 하루에 하나뿐이라 시점 안에서는 견줄 수 없다. 시점끼리 견준다
        e = _phase(per_day(t, lost.astype(float), days), v_of(on, t, days), days, h) if kind == "시장 상황" else split(on)
        where.append({"kind": kind, "name": name, "n": int(on.sum()), "rate": num(lost[on].mean()), "b": num(e.b), "p": num(e.p), "how": PHASE_HOW.get(name)})
    everything = found + where
    q = strict([x["p"] for x in everything], before)
    for x, y in zip(everything, q, strict=True):
        x["q"] = num(y)
    sure = lambda x: x["q"] is not None and x["q"] < LEVEL
    out["signs"] = sorted(found, key=lambda x: x["p"] if x["p"] is not None else 1)[:SHOWN]
    out["where"] = sorted(where, key=lambda x: x["p"] if x["p"] is not None else 1)[:SHOWN]
    out["tested"], out["passed"] = len(everything), sum(map(sure, everything))
    # ③ 되풀이해 틀린 종목과 놓친 상승
    col = k.w.col[k.at[pick]]
    n, bad = np.bincount(col, minlength=k.w.c.parts["close"].shape[1]), np.bincount(col, lost, minlength=k.w.c.parts["close"].shape[1])
    top = [i for i in np.argsort(-bad, kind="stable")[:SHOWN] if n[i] >= 5]
    out["repeat"] = [{"symbol": k.w.c.info["symbols"][i], "name": k.w.c.info["names"][i], "n": int(n[i]), "lost": int(bad[i])} for i in top]
    ok = np.flatnonzero(sample & np.isfinite(ret))
    jumped, chosen = ok[ret[ok] >= 0.10], np.zeros(len(ret), dtype=bool)
    chosen[pick] = True
    order = np.empty(len(ret))
    order[ok] = _place(k.t[ok], p.score[m][ok])
    out["missed"] = {"n": len(jumped), "caught": num(chosen[jumped].mean() if len(jumped) else None), "bottom": num((order[jumped] < 0.5).mean() if len(jumped) else None)}
    out["ideas"] = ideas(out)
    return out


def v_of(on: np.ndarray, t: np.ndarray, days: np.ndarray) -> np.ndarray:
    return per_day(t, on.astype(float), days) > 0.5


def _phase(rate: np.ndarray, on: np.ndarray, days: np.ndarray, h: int) -> stats.Est:
    return stats.reg(rate, on.astype(float), (), stats.block_of(days, h)) if 5 <= on.sum() <= len(on) - 5 else stats.NONE


def _place(t: np.ndarray, score: np.ndarray) -> np.ndarray:
    """그날 안의 순위를 0~1로"""
    return by_day_rank(score, t) + 0.5


def ideas(f: dict) -> list[str]:
    """다음에 시험할 것. 통과한 조건이 없으면 지금의 정보로는 못 가른다고 적는다."""
    out = []
    share = {c["code"]: (c["share"] or 0, c["won_share"] or 0) for c in f["causes"]}
    if share["market"][0] >= 0.3:
        out.append(f"손실의 {share['market'][0]:.0%}가 시장 하락과 함께 발생. 종목 선별보다 시장 상황에 따른 투자 비중 규칙이 먼저")
    if share["news"][0] > 2 * max(share["news"][1], 0.005):
        out.append("예측 뒤의 공시가 이익 종목보다 손실 종목에 두 배 넘게 많음. 공시가 나온 날의 매도 규칙을 시험할 근거")
    if share["gap"][0] > 1.5 * max(share["gap"][1], 0.005):
        out.append("높게 시작한 종목에서 손실이 더 많음. 시가 상한을 두는 매수 규칙을 시험할 근거")
    for x in [x for x in f["signs"] if x["q"] is not None and x["q"] < LEVEL][:4]:
        out.append(f"{x['name']}이(가) {'높은' if x['b'] > 0 else '낮은'} 쪽에서 손실이 더 많음 ({x['high']:.0%} 대 {x['low']:.0%}). 새 자료로 다시 확인할 가설")
    if not any(x["q"] is not None and x["q"] < LEVEL for x in f["signs"]):
        out.append("예측한 날의 정보로는 손실을 가르지 못함. 지금 없는 자료가 필요하거나 우연에 가까움")
    return out
