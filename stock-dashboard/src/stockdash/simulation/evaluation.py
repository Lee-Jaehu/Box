"""예측의 채점. 시점마다 값을 하나씩 내고, 시점을 시간 묶음으로 잘라 오차를 구한다.

같은 날의 300종목은 시장을 함께 타고 이웃한 시점의 결과는 서로 겹친다. 그래서 예측 건수가 아니라 겹치지 않는 시간 묶음의 수로 확실함을 잰다.
"""

import numpy as np

from ..brain import stats
from ..model import judge
from ..model.rules import COST
from .config import LEARNED
from .walk import Pred, Walk

TOP = 0.1                      # 점수가 높은 10%를 고른 것으로 본다
LEVEL = 0.05
LEAST = 20                     # 시점이 이보다 적은 칸은 숫자를 보이지 않는다


def num(x) -> float | None:
    return None if x is None or not np.isfinite(x) else round(float(x), 6)


def per_day(t: np.ndarray, value: np.ndarray, days: np.ndarray) -> np.ndarray:
    """날마다의 평균. 값이 하나도 없는 날은 빈 값"""
    ok = np.isfinite(value)
    where = np.searchsorted(days, t[ok])
    n = np.bincount(where, minlength=len(days))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.bincount(where, value[ok], minlength=len(days)) / n


def rank_ic(t: np.ndarray, score: np.ndarray, y: np.ndarray, days: np.ndarray) -> np.ndarray:
    s = judge.daily_ic(t, score, y)
    out = np.full(len(days), np.nan)
    out[np.searchsorted(days, s.index.to_numpy())] = s.to_numpy()
    return out


def best(t: np.ndarray, score: np.ndarray, share: float | None = TOP, k: int | None = None) -> np.ndarray:
    """날마다 점수가 높은 비율(또는 개수)만큼 고른 행"""
    ok = np.isfinite(score)
    # 점수가 같으면 무작위로. 종목 번호 순서로 두면 오래된 큰 회사가 먼저 뽑힌다
    order = np.lexsort((np.random.default_rng(len(t)).random(len(t)), -np.where(ok, score, -np.inf), t))
    _, start, n = np.unique(t[order], return_index=True, return_counts=True)
    place, size = np.arange(len(t)) - np.repeat(start, n), np.repeat(n, n)
    out = np.zeros(len(t), dtype=bool)
    out[order] = place < (k if k is not None else np.maximum(1, np.round(size * share)))
    return out & ok


def _est(x: np.ndarray, days: np.ndarray, h: int) -> stats.Est:
    return stats.mean(x, stats.block_of(days, h))


def cell(t: np.ndarray, score: np.ndarray, prob: np.ndarray, ret: np.ndarray, h: int) -> dict | None:
    """모델 하나, 기간 하나, 행 묶음 하나의 성적"""
    ok = np.isfinite(score) & np.isfinite(ret)
    t, score, prob, ret = t[ok], score[ok], prob[ok], ret[ok]
    days = np.unique(t)
    if len(days) < LEAST:
        return None
    y, picked = (ret > COST).astype(float), best(t, score)
    ic = rank_ic(t, score, ret, days)
    gain = per_day(t[picked], ret[picked], days) - per_day(t, ret, days)
    e, g = _est(ic, days, h), _est(gain, days, h)
    base = per_day(t, y, days)
    with np.errstate(invalid="ignore"):
        sure = prob >= 0.5
    miss, flat = judge.brier(t, prob, np.full(len(t), y.mean()), y)
    return {"n": len(t), "points": len(days), "blocks": len(np.unique(stats.block_of(days, h))), "ic": num(e.b), "t": num(e.t), "p": num(e.p),
            "base": num(np.mean(base)), "top": num(np.mean(per_day(t[picked], y[picked], days))), "right": num(np.mean(sure == (y > 0))),
            "net": num(np.mean(per_day(t[picked], ret[picked], days)) - COST), "gain": num(g.b), "gain_t": num(g.t), "brier": num(1 - miss / flat if flat > 0 else None)}


def strict(ps: list[float | None], before: int) -> np.ndarray:
    """함께 시험한 것을 모두 넣어 거짓 발견을 줄이고, 지금까지 돌린 실험의 수만큼 문턱을 높인 q값"""
    return stats.bh(np.array([min(1.0, (1.0 if p is None else p) * max(1, before)) for p in ps]))


def verdicts(cells: list[dict], before: int) -> None:
    q = strict([c["p"] for c in cells], before)
    for c, x in zip(cells, q, strict=True):
        c["q"] = num(x)
        c["verdict"] = "근거 부족" if x >= LEVEL or c["ic"] is None else "후보" if c["ic"] > 0 and (c["gain"] or 0) > 0 else "반대 방향" if c["ic"] < 0 else "근거 부족"


def models(k: Walk, preds: dict[int, Pred], sample: np.ndarray, before: int) -> list[dict]:
    """모델 × 기간의 성적표. sample은 채점할 행이다."""
    out = []
    for h, p in preds.items():
        ret = k.w.ret[h][k.at]
        for m in k.plan.models:
            got = cell(k.t[sample], p.score[m][sample], p.prob[m][sample], ret[sample], h)
            if got:
                out.append({"model": m, "h": h, **got})
    judged = [c for c in out if c["model"] != "M0"]
    verdicts(judged, before)
    for c in out:
        c.setdefault("q", None)
        c.setdefault("verdict", "비교 기준")
    return out


def returns(k: Walk, preds: dict[int, Pred], sample: np.ndarray) -> list[dict]:
    """수익률 모델: 늘 평균이라고 말하는 것보다 오차가 작은지, 순서를 맞히는지"""
    out = []
    for h, p in preds.items():
        r, t = k.w.ret[h][k.at][sample] - COST, k.t[sample]
        flat = p.prob["M0"][sample]
        for m, v in p.prob.items():
            v = v[sample]
            ok = np.isfinite(v) & np.isfinite(r) & np.isfinite(flat)
            if m == "M0" or len(np.unique(t[ok])) < LEAST:
                continue
            days = np.unique(t[ok])
            miss, base = (v[ok] - r[ok]) ** 2, (flat[ok] - r[ok]) ** 2
            e = _est(rank_ic(t[ok], v[ok], r[ok], days), days, h)
            out.append({"model": m, "h": h, "n": int(ok.sum()), "r2": num(1 - miss.sum() / base.sum()), "mae": num(np.abs(v[ok] - r[ok]).mean()),
                        "mae_flat": num(np.abs(flat[ok] - r[ok]).mean()), "ic": num(e.b), "t": num(e.t), "pred": num(v[ok].mean()), "real": num(r[ok].mean())})
    return out


def sliced(k: Walk, preds: dict[int, Pred], sample: np.ndarray, by: dict[str, np.ndarray]) -> list[dict]:
    """업종, 규모, 시장 상황처럼 행을 나눠 본 성적. 칸이 많아 우연히 튀는 값이 섞이므로 판정은 하지 않는다."""
    out = []
    for h, p in preds.items():
        ret = k.w.ret[h][k.at]
        for name, on in by.items():
            use = sample & on
            if use.sum() < 200:
                continue
            for m in k.plan.models:
                got = cell(k.t[use], p.score[m][use], p.prob[m][use], ret[use], h)
                if got:
                    out.append({"name": name, "model": m, "h": h, **{x: got[x] for x in ("n", "points", "ic", "t", "base", "top", "net", "gain")}})
    return out


def symbols(k: Walk, p: Pred, sample: np.ndarray, m: str, h: int) -> list[dict]:
    """종목마다의 성적. 고른 날은 상위 10%에 든 날이다."""
    col, ret, picked = k.w.col[k.at], k.w.ret[h][k.at], best(k.t, np.where(sample, p.score[m], np.nan))
    ok = sample & np.isfinite(ret) & np.isfinite(p.prob[m])
    y, prob, out = ret > COST, p.prob[m], []
    order = np.flatnonzero(ok)[np.argsort(col[ok], kind="stable")]
    for i in np.split(order, np.flatnonzero(np.diff(col[order])) + 1) if len(order) else []:
        got = i[picked[i]]
        c = int(col[i[0]])
        out.append({"symbol": k.w.c.info["symbols"][c], "name": k.w.c.info["names"][c], "group": str(k.w.group[k.at][i[-1]]), "n": len(i),
                    "prob": num(prob[i].mean()), "real": num(y[i].mean()), "picked": len(got), "won": num(y[got].mean() if len(got) else None),
                    "net": num(ret[got].mean() - COST if len(got) else None)})
    return sorted(out, key=lambda x: (-x["picked"], x["symbol"]))


def calibration(k: Walk, p: Pred, sample: np.ndarray, m: str, h: int) -> list[dict]:
    """말한 확률과 실제 비율. 열 묶음"""
    ret, prob = k.w.ret[h][k.at], p.prob[m]
    ok = sample & np.isfinite(ret) & np.isfinite(prob)
    return [{a: num(b) for a, b in r.items()} for r in judge.deciles(k.t[ok], prob[ok].astype(float), (ret[ok] > COST).astype(float))] if ok.sum() >= 1000 else []


def by_time(k: Walk, preds: dict[int, Pred], sample: np.ndarray, h: int) -> dict:
    """시점마다의 순위 일치도를 넉 달씩 묶은 흐름"""
    ret, days = k.w.ret[h][k.at], k.time.points
    part = np.array_split(np.arange(len(days)), max(1, min(12, len(days) // 8)))
    out = {"from": [k.w.c.day(int(days[i[0]])) for i in part], "to": [k.w.c.day(int(days[i[-1]])) for i in part], "models": {}}
    for m in k.plan.models:
        s = preds[h].score[m][sample]
        ic = rank_ic(k.t[sample], s, ret[sample], days)
        out["models"][m] = [num(np.nanmean(ic[i])) if np.isfinite(ic[i]).any() else None for i in part]
    return out


# ───────────── 종목 구성 바꿔 보기 ─────────────
def resampled(k: Walk, p: Pred, h: int, group: np.ndarray, tier: np.ndarray, count: int, times: int, seed: int) -> list[dict]:
    """같은 예측에서 종목만 다시 뽑아 채점한다. 폭이 넓으면 성적이 어떤 종목이 뽑혔는지에 달린 것이다."""
    from .universe import sample
    ret, rows = k.w.ret[h][k.at], {m: [] for m in k.plan.models}
    for s in range(times):
        pick = np.flatnonzero(sample(k.t, tier, group, count, np.random.default_rng([seed, s])))
        t, r = k.t[pick], ret[pick]
        days = np.unique(t)
        for m, kept in rows.items():
            score = p.score[m][pick]
            chosen = best(t, score)
            kept.append((np.nanmean(rank_ic(t, score, r, days)), np.nanmean(per_day(t[chosen], r[chosen], days)) - np.nanmean(per_day(t, r, days))))
    out = []
    for m, v in rows.items():
        a = np.array(v)
        low, mid, high = np.quantile(a[:, 0], [0.05, 0.5, 0.95])
        out.append({"model": m, "times": times, "count": count, "ic": num(mid), "ic_low": num(low), "ic_high": num(high), "gain": num(np.median(a[:, 1])),
                    "gain_low": num(np.quantile(a[:, 1], 0.05)), "gain_high": num(np.quantile(a[:, 1], 0.95)), "above": num((a[:, 0] > 0).mean())})
    return out


# ───────────── 변수 제거 ─────────────
def steps(k: Walk, preds: dict[str, Pred], sample: np.ndarray, h: int, before: int) -> list[dict]:
    """정보를 더하고 뺀 열 가지. 앞의 일곱은 바로 앞 단계와, 여덟째부터는 전체와 견준다."""
    from .dataset import STEPS, columns
    ret, t = k.w.ret[h][k.at][sample], k.t[sample]
    ics = {c: rank_ic(t, p.score["M5"][sample], ret, k.time.points) for c, p in preds.items()}
    out = []
    for i, (code, name, rule) in enumerate(STEPS):
        got = cell(t, preds[code].score["M5"][sample], preds[code].prob["M5"][sample], ret, h)
        if got is None:
            continue
        against = None if i == 0 else STEPS[i - 1][0] if i < 8 else "C08"
        same = against is not None and columns(k.w.names, rule) == columns(k.w.names, next(x[2] for x in STEPS if x[0] == against))
        d = _est(ics[code] - ics[against], k.time.points, h) if against and not same else None
        out.append({"code": code, "name": name, "inputs": len(columns(k.w.names, rule)), **{x: got[x] for x in ("points", "ic", "t", "base", "top", "gain")},
                    "against": against, "empty": same, "diff": num(d.b) if d else None, "p": num(d.p) if d else None})
    judged = [r for r in out if r["p"] is not None]
    for r, x in zip(judged, strict([r["p"] for r in judged], before), strict=True):
        r["q"] = num(x)
    return out


def inputs(k: Walk, sample: np.ndarray, h: int, gain: np.ndarray | None, before: int) -> list[dict]:
    """입력 하나만으로 줄을 세웠을 때의 힘과, LightGBM이 나누는 데 쓴 몫"""
    from .dataset import kind_of, label
    ret, t, out = k.w.ret[h][k.at][sample], k.t[sample], []
    total = gain.sum() if gain is not None and gain.sum() > 0 else None
    for j, name in enumerate(k.w.names):
        row = {"id": name, "name": label(name), "kind": kind_of(name), "share": num(gain[j] / total) if total else None}
        x = k.w.X[k.at[sample], j]
        if not (name.startswith("x:") or name in ("mkt_ret_20", "mkt_vol_20")) and np.isfinite(x).sum() >= 1000 and np.nanstd(x) > 0:
            days = np.unique(t[np.isfinite(x) & np.isfinite(ret)])
            e = _est(rank_ic(t, x, ret, days), days, h)
            row |= {"ic": num(e.b), "t": num(e.t), "p": num(e.p)}
        out.append(row)
    judged = [r for r in out if r.get("p") is not None]
    for r, x in zip(judged, strict([r["p"] for r in judged], before), strict=True):
        r["q"] = num(x)
    return sorted(out, key=lambda r: -(r["share"] or 0))


def main_model(plan_models: tuple[str, ...]) -> str:
    """자세히 볼 모델. 성적을 보고 고르지 않도록 순서를 정해 둔다."""
    return next(m for m in ("M9", "M5", *LEARNED) if m in plan_models)
