"""조건의 과거 성적. 조건에 걸린 날의 다음 거래일 시가에 사서 h거래일째 종가에 팔았다고 본다.

뜻 없는 조건도 많이 시험하면 우연히 좋아 보인다. 그래서 같은 종목이 이어서 걸린 것은 한 건으로 세고,
성적은 같은 날 대상 종목 평균과의 차이로 재고, 마지막 250거래일은 여기서 따로 나눠 둔다.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from scipy.stats import t as student

from ..brain import stats
from ..model.rules import COST
from . import fields

HOLD = (1, 5, 20, 60)          # 보유 거래일
JUDGED = (1, 5, 20)            # 60거래일은 가린 기간에 서로 겹치지 않는 구간이 셋뿐이라 판정하지 않는다
SEALED = 250                   # 가려 두는 거래일
GAP = 20                       # 이만큼 걸리지 않다가 다시 걸려야 새로 한 건으로 센다
LEAST = 30                     # 이보다 적으면 성적을 보이지 않는다
LEVEL = 0.05
LONGEST = max(HOLD)


@dataclass(frozen=True)
class Cube:
    """저장한 묶음에서 이번 계산에 쓰는 배열만 모은 것"""
    info: dict
    parts: dict[str, np.ndarray]

    @cached_property
    def T(self) -> int:
        return len(self.info["days"])

    @cached_property
    def seal(self) -> int:
        """가린 기간의 첫날"""
        return max(0, self.T - SEALED)

    @cached_property
    def first(self) -> int:
        """이날부터 걸린 것만 센다. 그 앞은 전부터 걸려 있던 것인지 알 수 없다."""
        return int(self.parts["t"][0]) + GAP if len(self.parts["t"]) else 0

    def hits(self, conds: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        """조건을 만족하는 (날, 종목)"""
        rows = np.flatnonzero(fields.mask(conds, lambda k: self.parts[f"f:{k}"], self.info["options"]))
        return self.parts["t"][rows], self.parts["col"][rows]

    def day(self, t: int) -> str:
        return self.info["days"][t]


def market(parts: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """날마다의 대상 종목 평균. u:path[d, t]는 t에 걸린 셈 치고 d거래일째 종가까지의 수익률, u:win[h, t]는 비용을 빼고도 번 비율이다."""
    t, col, T = parts["t"], parts["col"], len(parts["close"])
    path, win = np.full((LONGEST + 1, T), np.nan), np.full((len(HOLD), T), np.nan)
    buy = _bought(parts, t, col)
    for d in range(1, LONGEST + 1):
        r = _return(parts, t, col, d, buy)
        ok = np.isfinite(r)
        n = np.bincount(t[ok], minlength=T)
        with np.errstate(invalid="ignore", divide="ignore"):
            path[d] = np.bincount(t[ok], r[ok], minlength=T) / n
            if d in HOLD:
                win[HOLD.index(d)] = np.bincount(t[ok], r[ok] > COST, minlength=T) / n
    path[0] = np.where(np.isfinite(path[1]), 0, np.nan)
    return {"u:path": path, "u:win": win}


def _bought(parts, t, col) -> np.ndarray:
    """다음 거래일의 시가. 거래가 없거나 상한가로 시작해 살 수 없던 날은 빈 값"""
    at = np.minimum(t + 1, len(parts["open"]) - 1)
    out = parts["open"][at, col].astype(np.float64)
    out[(parts["shut"][at, col] > 0) | (t + 1 >= len(parts["open"]))] = np.nan
    return out


def _return(parts, t, col, h: int, buy) -> np.ndarray:
    """상장폐지돼 시세가 끊긴 종목은 마지막 종가에 판 것으로 친다."""
    end = t + h
    out = parts["close"][np.minimum(end, len(parts["close"]) - 1), col] / buy - 1
    out[end >= len(parts["close"])] = np.nan
    return out


# ───────────── 건수 세기 ─────────────
def episodes(t: np.ndarray, col: np.ndarray, first: int) -> tuple[np.ndarray, np.ndarray]:
    """이어서 걸린 것을 한 건으로 묶은 첫날들"""
    order = np.lexsort((t, col))
    t, col = t[order], col[order]
    new = np.ones(len(t), dtype=bool)
    new[1:] = (col[1:] != col[:-1]) | (t[1:] - t[:-1] > GAP)
    new &= t >= first
    return t[new], col[new]


def apart(t: np.ndarray, col: np.ndarray, h: int) -> np.ndarray:
    """같은 종목의 보유 기간이 겹치지 않게 앞의 것만 남긴다. 종목과 날짜 순서로 놓인 것을 받는다."""
    keep, last = np.zeros(len(t), dtype=bool), (-1, -10**6)
    for i, (c, d) in enumerate(zip(col, t, strict=True)):
        if c != last[0] or d - last[1] >= h:
            keep[i], last = True, (c, d)
    return keep


# ───────────── 성적 ─────────────
def judge(y: np.ndarray, t: np.ndarray, h: int) -> tuple[float, float] | None:
    """평균의 오차와 p값. 건이 몇몇 시기에 몰리면 묶음의 수보다 실제 정보가 적으므로, 고르게 퍼진 묶음 몇 개와 같은지로 센다."""
    g = stats.block_of(t, h)
    e = stats.mean(y, g)
    n = np.unique(g, return_counts=True)[1]
    k = n.sum() ** 2 / (n**2).sum()
    if e.n == 0 or k < 5 or e.se <= 0:
        return None
    return e.se, float(2 * student.sf(abs(e.b) / e.se, k - 1))


def score(c: Cube, t: np.ndarray, col: np.ndarray, h: int, lo: int, hi: int) -> dict:
    """lo부터 hi 앞날까지 사고판 것이 모두 끝난 건만 센다."""
    mine = (t >= lo) & (t + h < hi)
    t, col = t[mine], col[mine]
    keep = apart(t, col, h)
    t, col = t[keep], col[keep]
    buy = _bought(c.parts, t, col)
    r = _return(c.parts, t, col, h, buy)
    ok = np.isfinite(r)
    out = {"h": h, "n": int(ok.sum()), "shut": int((~ok).sum())}
    if out["n"] < LEAST:
        return out
    t, col, r, buy = t[ok], col[ok], r[ok], buy[ok]
    y = r - c.parts["u:path"][h, t]
    kospi = c.parts["kospi"][t + h] / c.parts["kospi_open"][t + 1] - 1
    low = np.min([c.parts["low"][t + d, col] for d in range(1, h + 1)], axis=0) / buy - 1
    se, pv = judge(y, t, h) or (None, None)
    out |= {"net": r.mean() - COST, "kospi": (r - kospi).mean(), "win": (r > COST).mean(), "base_win": np.nanmean(c.parts["u:win"][HOLD.index(h), t]),
            "low": np.minimum(low, 0).mean(), "b": y.mean(), "se": se, "p": pv, "regimes": {}}
    for k in ("UP", "SIDE", "DOWN", "VOL_HI", "VOL_LO"):
        own = c.parts[f"r:{k}"][t] > 0
        part = {"n": int(own.sum())}
        if part["n"] >= LEAST:
            s = judge(y[own], t[own], h)
            part |= {"b": y[own].mean(), "se": s and s[0]}
        out["regimes"][k] = part
    return out


def period(c: Cube, t: np.ndarray, col: np.ndarray, lo: int, hi: int) -> dict:
    """한 기간의 성적 전체. t와 col은 episodes()가 준 것이다."""
    rows = [score(c, t, col, h, lo, hi) for h in HOLD]
    out = {"first": c.day(max(lo, c.first)) if hi > max(lo, c.first) else None, "last": c.day(hi - 1) if hi > lo else None, "rows": rows, "path": None}
    mine = (t >= lo) & (t + LONGEST < hi)
    a, b = t[mine], col[mine]
    keep = apart(a, b, LONGEST)
    a, b = a[keep], b[keep]
    buy = _bought(c.parts, a, b)
    ok = np.isfinite(buy)
    if ok.sum() >= LEAST:
        a, b, buy = a[ok], b[ok], buy[ok]
        out["path"] = {"n": len(a), "mine": [0.0, *(float((c.parts["close"][a + d, b] / buy - 1).mean()) for d in range(1, LONGEST + 1))],
                       "all": [float(np.nanmean(c.parts["u:path"][d, a])) for d in range(LONGEST + 1)]}
    return out


def tidy(v):
    """JSON에 넣을 모양. 숫자가 아닌 값은 비우고 자릿수를 줄인다."""
    if isinstance(v, dict):
        return {k: tidy(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [tidy(x) for x in v]
    if isinstance(v, float | np.floating):
        return float(f"{v:.6g}") if np.isfinite(v) else None
    return int(v) if isinstance(v, np.integer) else v


def opened(c: Cube, conds: list[dict]) -> dict:
    """가린 기간을 뺀 성적. 가린 기간에 팔게 되는 건도 뺀다."""
    return tidy(period(c, *episodes(*c.hits(conds), c.first), 0, c.seal))


def sealed(c: Cube, conds: list[dict]) -> dict:
    """가려 둔 기간의 성적. 저장할 때 한 번만 부른다."""
    return tidy(period(c, *episodes(*c.hits(conds), c.first), c.seal, c.T))


def best(rows: list[dict]) -> dict | None:
    """판정할 기간. 가장 뚜렷한 것을 고르므로 문턱도 기간의 수만큼 나눈다."""
    return min((r for r in rows if r["h"] in JUDGED and r.get("p") is not None), key=lambda r: r["p"], default=None)


def level(tests: int) -> float:
    return LEVEL / (len(JUDGED) * tests)


def since_saved(c: Cube, conds: list[dict], saved: int, days: Iterable[tuple[int, list[int]]]) -> dict:
    """저장한 날(saved)부터 날마다 적어 둔 종목으로만 낸 성적. 저장하기 전부터 걸려 있던 종목은 새로 걸린 것이 아니다."""
    before_t, before_col = c.hits(conds)
    old = (before_t < saved) & (before_t >= saved - GAP)
    pairs = [(t, i) for t, own in days for i in own if t >= saved]
    t = np.concatenate([before_t[old], np.array([p[0] for p in pairs], dtype=int)])
    col = np.concatenate([before_col[old], np.array([p[1] for p in pairs], dtype=int)])
    return tidy(period(c, *episodes(t, col, saved), saved, c.T))


# ───────────── 지금 맞는 종목 ─────────────
def matching(c: Cube, conds: list[dict]) -> list[dict]:
    """마지막 날 걸린 종목과 이어진 날수, 조건마다의 값"""
    t, col = c.hits(conds)
    seen = np.zeros((c.T, len(c.info["symbols"])), dtype=bool)
    seen[t, col] = True
    now = np.flatnonzero(seen[-1])
    days, on = np.zeros(len(now), dtype=int), np.ones(len(now), dtype=bool)
    for back in range(c.T):
        on &= seen[-1 - back, now]
        if not on.any():
            break
        days += on
    fresh = ~seen[-1 - GAP:-1, now].any(axis=0)
    start = int(np.searchsorted(c.parts["t"], c.T - 1))
    row = {int(i): start + n for n, i in enumerate(c.parts["col"][start:])}
    out = []
    for n, i in enumerate(now):
        r, values = row[int(i)], []
        for k in dict.fromkeys(x["f"] for x in conds):
            f, v = fields.FIELD[k], float(c.parts[f"f:{k}"][row[int(i)]])
            names = c.info["options"].get(k, f.options)
            values.append(names[int(v)] if f.kind == "pick" else None if f.kind == "since" and v >= fields.NEVER else tidy(v * f.scale))
        out.append({"symbol": c.info["symbols"][i], "name": c.info["names"][i], "days": int(days[n]), "fresh": bool(fresh[n]), "values": values,
                    "size": float(c.parts["f:mcap"][r])})
    return sorted(out, key=lambda x: (not x["fresh"], -(x["size"] if np.isfinite(x["size"]) else 0)))
