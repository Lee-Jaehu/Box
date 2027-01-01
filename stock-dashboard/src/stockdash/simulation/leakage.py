"""실행하기 전에 나중 정보가 섞였는지 본다. 하나라도 걸리면 실험을 멈춘다."""

import numpy as np

from ..brain import stats
from ..model import judge
from ..model.dataset import day_weights
from . import predictor
from .walk import STEP_H, Walk


def check(k: Walk) -> list[dict]:
    return [times(k), apart(k), shuffled(k)]


def times(k: Walk) -> dict:
    """학습에 쓴 마지막 정답이 나온 날과 예측하는 날"""
    late, near = [], 10**9
    for b in k.time.blocks:
        for h in k.plan.horizons:
            y = k.w.up(h)
            for part in ("fit", "stop", "calib"):
                i = k.part(b, part, y, h)
                if len(i):
                    gap = int(b.points[0]) - int(k.w.t[i].max() + h)
                    near = min(near, gap)
                    if gap < 0:
                        late.append((b.no, h, part))
    return {"name": "정답이 나온 뒤에 학습", "ok": not late, "detail": f"묶음 {len(k.time.blocks)}개 모두 예측일까지 나온 정답만 사용" if not late else f"예측일 뒤의 정답이 섞인 곳 {len(late)}개"}


def apart(k: Walk) -> dict:
    """입력이 정답과 지나치게 닮았는지. 앞날의 가격이 입력에 들어가면 순위가 크게 맞는다."""
    r = k.w.ret[min(k.plan.horizons, key=lambda h: abs(h - STEP_H))][k.at]
    worst, name = 0.0, ""
    for j, n in enumerate(k.w.names):
        x = k.w.X[k.at, j]
        ok = np.isfinite(x) & np.isfinite(r)
        if ok.sum() < 1000 or np.nanstd(x) == 0:
            continue
        s = judge.daily_ic(k.t[ok], x[ok], r[ok]).mean()
        if abs(s) > worst:
            worst, name = abs(float(s)), n
    return {"name": "입력 하나가 결과를 거의 맞히는지", "ok": worst < 0.3, "detail": f"가장 닮은 입력의 순위 일치도 {worst:.2f} (0.30 미만이어야 함)" + ("" if worst < 0.3 else f": {name}")}


def shuffled(k: Walk) -> dict:
    """같은 날 안에서 정답을 섞어 학습하면 맞히지 못해야 한다. 맞힌다면 입력에 정답이 들어 있는 것이다."""
    h = min(k.plan.horizons, key=lambda x: abs(x - STEP_H))
    y, t, b = k.w.up(h).copy(), k.w.t, k.time.blocks[len(k.time.blocks) // 2]
    ok = np.flatnonzero(np.isfinite(y))
    y[ok] = y[ok[np.lexsort((np.random.default_rng(k.plan.seed).random(len(ok)), t[ok]))]]
    fit, stop = k.part(b, "fit", y, h), k.part(b, "stop", y, h)
    f = predictor.fit("M5", True, *((k.w.X[i], y[i], day_weights(t[i])) for i in (fit, stop)), k.plan.thin, k.plan.seed)
    r = k.w.ret[h][k.at]
    use = np.isfinite(r) & (k.t > t[stop].max() + h)
    ic = judge.daily_ic(k.t[use], f(k.w.X[k.at[use]]), r[use])
    e = stats.mean(ic.to_numpy(), stats.block_of(ic.index.to_numpy(), h))
    good = not (abs(e.t) >= 3 and abs(e.b) >= 0.02)
    return {"name": "정답을 섞으면 맞히지 못하는지", "ok": good, "detail": f"섞은 정답으로 학습한 모델의 순위 일치도 {e.b:+.3f} (t {e.t:+.1f})"}
