"""예측력과 매매 성과의 판정. 기준은 상세설계 2.5절에 있고 결과를 본 뒤 바꾸지 않는다."""

from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import norm

YEAR = 252
LAG = 10                       # Newey–West. 5일씩 겹친 자료는 4로 하면 t값이 20%쯤 크게 나온다
EULER = 0.5772156649015329
BLOCKS = 16
MIN_T, MIN_FOLDS, MIN_DSR, MAX_LOSS, MIN_TRIPS, NEAR = 2.0, 0.6, 0.95, 0.05, 100, 0.1
# 실험 설정에 함께 넣는다. 등록한 뒤 기준을 바꾸면 실험이 실행되지 않는다
RULES = {"ic_t": MIN_T, "folds": MIN_FOLDS, "dsr": MIN_DSR, "loss": MAX_LOSS, "trips": MIN_TRIPS, "near": NEAR,
         "blocks": BLOCKS, "lag": LAG}


# ───────────── 예측력 ─────────────
def daily_ic(t: np.ndarray, score: np.ndarray, ret: np.ndarray) -> pd.Series:
    """날마다의 순위 상관. 번호(D−1) → IC"""
    ok = np.isfinite(score) & np.isfinite(ret)
    df = pd.DataFrame({"t": t[ok], "a": score[ok], "b": ret[ok]})
    g = df.groupby("t")
    a, b = g["a"].rank(), g["b"].rank()
    a, b = a - a.groupby(df["t"]).transform("mean"), b - b.groupby(df["t"]).transform("mean")
    top = (a * b).groupby(df["t"]).sum()
    size = np.sqrt((a * a).groupby(df["t"]).sum() * (b * b).groupby(df["t"]).sum())
    return (top / size.where(size > 0)).fillna(0.0)    # 모두 같은 예측이면 맞힌 것이 없다


def newey_west_t(x: np.ndarray, lag: int = LAG) -> float:
    n, e = len(x), x - np.mean(x)
    var = e @ e / n + 2 * sum((1 - k / (lag + 1)) * (e[k:] @ e[:-k]) / n for k in range(1, min(lag, n - 1) + 1))
    return float(np.mean(x) / np.sqrt(var / n)) if var > 0 else 0.0


def brier(t, prob, base, y) -> tuple[float, float]:
    """(모델, 평소 확률). 하루의 무게를 같게 둔다."""
    df = pd.DataFrame({"t": t, "m": (prob - y) ** 2, "b": (base - y) ** 2}).groupby("t").mean()
    return float(df["m"].mean()), float(df["b"].mean())


def deciles(t, prob, y, count: int = 10) -> list[dict]:
    """확률 순으로 나눈 묶음의 예측과 실제. 오차는 5일씩 묶어 구한다."""
    order = np.argsort(prob, kind="stable")
    out = []
    for i in np.array_split(order, count):
        if not len(i):
            continue
        rate = y[i].mean()
        block = pd.Series(y[i] - rate).groupby(t[i] // 5).sum()
        out.append({"pred": float(prob[i].mean()), "real": float(rate), "n": len(i),
                    "se": float(np.sqrt((block ** 2).sum()) / len(i))})
    return out


# ───────────── 매매 성과 ─────────────
def sharpe(x: np.ndarray) -> float:
    """하루 기준. 연으로 바꾸려면 √252를 곱한다."""
    sd = np.std(x, ddof=1)
    return float(np.mean(x) / sd) if sd > 1e-12 else 0.0


def best_by_luck(sd: float, trials: int) -> float:
    """실력이 0인 실험을 trials번 했을 때 가장 좋은 샤프의 기댓값"""
    if trials < 2:
        return 0.0
    return sd * ((1 - EULER) * norm.ppf(1 - 1 / trials) + EULER * norm.ppf(1 - 1 / (trials * np.e)))


def sharpe_error(sr: float, n: int, skew: float, kurt: float) -> float:
    """샤프의 표준오차. 치우침과 꼬리를 반영한다. kurt는 정규분포가 3이다."""
    return float(np.sqrt(max(1 - skew * sr + (kurt - 1) / 4 * sr * sr, 1e-9) / (n - 1)))


def _spread(sr: float, x: np.ndarray) -> float:
    s = pd.Series(x)
    return sharpe_error(sr, len(x), float(np.nan_to_num(s.skew())), float(np.nan_to_num(s.kurt())) + 3)


def trial_sd(sharpes: list[float], days: int) -> float:
    """실험끼리의 샤프 차이. 비슷한 실험만 있으면 차이가 너무 작게 나오므로 우연의 크기보다 작게 보지 않는다."""
    own = np.var(sharpes, ddof=1) if len(sharpes) > 1 else 0.0
    return float(np.sqrt(max(own, 1 / (days - 1))))


def deflated_sharpe(x: np.ndarray, sharpes: list[float], trials: int) -> float:
    sr = sharpe(x)
    if sr == 0:
        return 0.0
    return float(norm.cdf((sr - best_by_luck(trial_sd(sharpes, len(x)), trials)) / _spread(sr, x)))


def needed_sharpe(x: np.ndarray, sharpes: list[float], trials: int) -> float:
    """DSR이 0.95가 되는 하루 샤프"""
    luck, need = best_by_luck(trial_sd(sharpes, len(x)), trials), 0.0
    for _ in range(100):
        need = luck + norm.ppf(MIN_DSR) * _spread(need, x)
    return float(need)


def overfit(returns: np.ndarray, blocks: int = BLOCKS) -> tuple[float, float]:
    """(PBO, 손실 확률). (날 × 실험) 수익을 16개로 나눠, 절반에서 1등인 실험이 나머지 절반에서 중간 아래로 가는 비율과
    손해를 보는 비율. 합격 조건은 손실 확률이다. PBO는 비슷하게 좋은 실험만 있어도 순위가 우연으로 갈려 크게 나오므로 참고만 한다."""
    parts = np.array_split(returns, blocks)
    n = np.array([len(p) for p in parts], dtype=float)
    s1, s2 = np.array([p.sum(axis=0) for p in parts]), np.array([(p ** 2).sum(axis=0) for p in parts])
    pick = np.zeros((len(combos := list(combinations(range(blocks), blocks // 2))), blocks))
    pick[np.arange(len(combos))[:, None], np.array(combos)] = 1

    def score(m):
        k = (m @ n)[:, None]
        mean, sq = m @ s1 / k, m @ s2 / k
        sd = np.sqrt(np.maximum(sq - mean ** 2, 0))
        return np.where(sd > 1e-12, mean / np.where(sd > 1e-12, sd, 1), 0.0)

    inside, outside = score(pick), score(1 - pick)
    best = inside.argmax(axis=1)
    got = outside[np.arange(len(best)), best][:, None]
    rank = (outside < got).sum(axis=1) + ((outside == got).sum(axis=1) + 1) / 2
    return float(np.mean(rank / (returns.shape[1] + 1) <= 0.5)), float(np.mean(got <= 0))


# ───────────── 판정 ─────────────
def judge(results: dict[int, dict], registered: int) -> dict:
    """results: 실험 번호 → trial_result.metrics. 모든 실험의 일별 수익이 같은 날짜여야 한다."""
    numbers = sorted(results)
    daily = {n: np.array(results[n]["returns"]) for n in numbers}
    sharpes = {n: sharpe(daily[n]) for n in numbers}
    all_sr = list(sharpes.values())
    pbo, loss = overfit(np.stack([daily[n] for n in numbers], axis=1))
    out = {}
    for n in numbers:
        m = results[n]
        dsr = deflated_sharpe(daily[n], all_sr, registered)
        folds = [f["ic"] for f in m["folds"]]
        up = float(np.mean([v > 0 for v in folds]))
        checks = [
            {"id": "ic", "value": m["ic"], "t": m["ic_t"], "need": MIN_T, "ok": m["ic"] > 0 and m["ic_t"] >= MIN_T},
            {"id": "brier", "value": 1 - m["brier"] / m["brier_base"], "need": 0.0, "ok": m["brier"] < m["brier_base"]},
            {"id": "folds", "value": up, "need": MIN_FOLDS, "ok": up >= MIN_FOLDS - 1e-9},
            {"id": "dsr", "value": dsr, "need": MIN_DSR, "ok": dsr >= MIN_DSR},
            {"id": "loss", "value": loss, "need": MAX_LOSS, "ok": loss <= MAX_LOSS},
            {"id": "trips", "value": m["trips"], "need": MIN_TRIPS, "ok": m["trips"] >= MIN_TRIPS},
            {"id": "slip2", "value": m["trip_mean_slip2"], "need": 0.0, "ok": (m["trip_mean_slip2"] or 0) > 0}]
        out[n] = {"sharpe": sharpes[n] * YEAR ** 0.5, "checks": checks, "passed": all(c["ok"] for c in checks)}
    good = [n for n in numbers if out[n]["passed"]]
    winner = None
    if good:
        top = max(out[n]["sharpe"] for n in good)
        winner = min(n for n in good if out[n]["sharpe"] >= top - NEAR)     # 차이가 작으면 단순한 것
    shown = winner or max(numbers, key=lambda n: (out[n]["sharpe"], -n))     # 떨어졌을 때 화면에 보여줄 실험
    curve = [{"n": k, "need": needed_sharpe(daily[shown], all_sr, k) * YEAR ** 0.5}
             for k in sorted({1, 2, 3, 4, 6, 9, 12, 20, 35, 60, 100, registered})]
    return {"registered": registered, "winner": winner, "shown": shown, "pbo": pbo, "loss": loss, "trials": out, "curve": curve,
            "need": needed_sharpe(daily[shown], all_sr, registered) * YEAR ** 0.5}
