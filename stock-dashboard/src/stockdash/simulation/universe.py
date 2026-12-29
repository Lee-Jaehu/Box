"""회차마다 그 시점의 적격 종목에서 새로 고른다. 그날 저녁에 알 수 있던 시가총액과 업종만 쓴다.

뒤에 급등했는지, 상장폐지됐는지는 고를 때 보지 않는다. 상장폐지된 종목도 그때 있었으면 뽑힌다.
"""

import numpy as np

TIERS = ("대형주", "중형주", "소형주")
LARGE, MIDDLE = 100, 300       # 시가총액 순위. 두 시장을 합쳐 센다


def tiers(t: np.ndarray, size: np.ndarray) -> np.ndarray:
    """행마다 0 대형, 1 중형, 2 소형. 종목이 적은 날은 셋으로 고르게 나눈다."""
    out = np.empty(len(t), dtype=np.int8)
    order = np.lexsort((-np.nan_to_num(size, nan=-1.0), t))
    _, start, n = np.unique(t[order], return_index=True, return_counts=True)
    rank = np.arange(len(t)) - np.repeat(start, n)
    of = np.repeat(n, n)
    out[order] = (rank >= np.minimum(LARGE, of // 3)).astype(np.int8) + (rank >= np.minimum(MIDDLE, of * 2 // 3))
    return out


def sample(t: np.ndarray, tier: np.ndarray, group: np.ndarray, count: int, rng: np.random.Generator) -> np.ndarray:
    """날마다 규모별로 count의 3분의 1씩, 그 안에서는 업종의 비율대로 뽑은 행 (참/거짓)"""
    n = len(t)
    u = rng.random(n)
    _, g = np.unique(group, return_inverse=True)
    # 같은 날, 규모, 업종 안에서 무작위로 줄을 세운 뒤 (순서 + 우연) ÷ 종목 수로 고르면 업종마다 같은 비율로 뽑힌다
    order = np.lexsort((u, g, tier, t))
    key = np.stack([t[order], tier[order], g[order]])
    new = np.r_[True, (key[:, 1:] != key[:, :-1]).any(axis=0)]
    cell = np.cumsum(new) - 1
    start, size = np.flatnonzero(new), np.bincount(cell)
    shift = rng.random(len(start))
    place = np.empty(n)
    place[order] = (np.arange(n) - start[cell] + shift[cell]) / size[cell]
    order = np.lexsort((place, tier, t))
    key = np.stack([t[order], tier[order]])
    new = np.r_[True, (key[:, 1:] != key[:, :-1]).any(axis=0)]
    start = np.flatnonzero(new)[np.cumsum(new) - 1]
    share = np.array([count // 3 + (k < count % 3) for k in range(3)])
    out = np.zeros(n, dtype=bool)
    out[order] = np.arange(n) - start < share[tier[order]]
    return out
