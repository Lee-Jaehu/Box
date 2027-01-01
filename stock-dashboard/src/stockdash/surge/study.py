"""급등한 종목을 거꾸로 좇는 연구. 급등하기 전에 무엇이 달랐는지, 급등하지 않은 비슷한 종목과 견줘 찾는다.

급등한 종목만 모아 보면 언제나 공통점이 보인다. 그래서 (1) 같은 날의 닮은 종목과 견주고, (2) 급락하기 전에도 같은 모습이었는지 보고,
(3) 거꾸로 그 모습이 보였을 때 실제로 얼마나 급등했는지 세고, (4) 가려 둔 기간에서 한 번 더 확인한다.
"""

from dataclasses import dataclass
from datetime import date

import numpy as np
from psycopg.types.json import Jsonb

from ..brain import stats
from ..brain.data import by_day_rank
from ..model.features import _lag, _roll
from ..model.rules import COST
from ..screen import exam
from ..screen.exam import Cube
from . import exits, watch
from .cases import DOWN, LONG, TARGETS, UP, Outcomes, grid, is_flag, level, name_of, outcomes, usable

BACK = (60, 40, 20, 10, 5, 3, 1)        # D−60부터 D−1까지. D−1이 고르는 날이다
PEERS = 3                               # 사례 하나에 붙이는 대조 종목
MATCH = ("mcap", "vol_20", "adv20")     # 대조 종목을 고를 때 맞추는 것: 시가총액, 변동성, 거래대금. 120일 변동성은 similar()에서 더한다
SAME = (*MATCH, "atr_pct", "band")      # 맞춘 것과 거의 같은 값이라 차이를 시험하지 않는다
Q = 0.05
# 이보다 작은 차이는 특징으로 보지 않는다. 변동성을 완전히 맞추지 못해 아무 관계가 없는 큰 가짜 시장(900종목, 1,500거래일)에서도 순위가 2.4%p까지 다르게 남는다.
# 같은 크기의 시장에 심어 둔 관계는 4%p쯤이었다
LEAST_GAP, LEAST_FLAG = 0.03, 0.02
TOP = 0.9                               # 그날 상위 10%면 신호가 켜진 것으로 본다
NEXT = 120                              # 다시 하려면 새 거래일이 이만큼 쌓여야 한다
LEVEL = 0.05


@dataclass(frozen=True)
class Cases:
    t: np.ndarray              # 고르는 날(D−1)
    col: np.ndarray
    peer: np.ndarray           # (사례 × 3) 대조 종목


def similar(c: Cube) -> list[np.ndarray]:
    """닮은 종목을 고를 때 견주는 (거래일 × 종목) 표들. 20일 변동성만 맞추면 원래 많이 움직이는 종목이 급등 쪽에 조금 더 남는다."""
    close = c.parts["close"].astype(float)
    long = _roll(close / _lag(close) - 1, 120, "std", 60)
    t = c.parts["t"]
    return [*(grid(c, level(c, k)) for k in MATCH), grid(c, by_day_rank(long[t, c.parts["col"]], t))]


def moved(c: Cube, move: float) -> np.ndarray:
    """최근 20거래일 안에 이미 그만큼 움직였는지. 그날까지의 종가로만 본다."""
    close = c.parts["close"].astype(float)
    past = np.stack([_lag(close, d) for d in range(1, 6)])
    r = close / (np.fmin.reduce(past) if move > 0 else np.fmax.reduce(past)) - 1
    done = r >= move if move > 0 else r <= move
    return _roll(done.astype(float), exam.GAP, "max", 1) > 0


def find(c: Cube, o: Outcomes, k: str, near: list[np.ndarray], lo: int, hi: int) -> Cases:
    """급등한 구간마다 같은 날·같은 시장에서 가장 닮은, 급등하지 않은 세 종목을 붙인다.

    종목마다 5거래일씩 끊은 구간만 본다. '조건을 처음 채운 날'을 사례로 잡으면 안 된다. 어제는 아니었는데 오늘 채운 것은 오늘 값이
    내려 기준이 낮아진 때문일 때가 많아, 아무 관계가 없어도 급등 전날에는 주가가 내린다는 결과가 나온다.
    이미 급등한 종목은 사례와 대조 종목 양쪽에서 똑같이 뺀다. 오르기 전의 모습을 보려는 것이기 때문이다.
    """
    rt, rcol, y, h = c.parts["t"], c.parts["col"], o.y[k], TARGETS[k].h
    calm = ~moved(c, TARGETS[k].move)[rt, rcol]
    hit = calm & (y == 1) & ((rt + rcol) % h == 0) & (rt >= max(lo, c.first)) & (rt < hi)
    t, col = rt[hit], rcol[hit]
    other = np.zeros((c.T, len(c.info["symbols"])), dtype=bool)
    other[rt[calm & (y == 0)], rcol[calm & (y == 0)]] = True
    side = grid(c, c.parts["f:market"])
    peer = np.full((len(t), PEERS), -1)
    for d in np.unique(t):
        rows, pool = np.flatnonzero(t == d), np.flatnonzero(other[d])
        if len(pool) < PEERS:
            continue
        gap = (side[d, col[rows]][:, None] != side[d, pool]).astype(float) * 9
        for v in near:
            gap += np.nan_to_num(v[d, col[rows]][:, None] - v[d, pool]) ** 2
        peer[rows] = pool[np.argsort(gap, axis=1, kind="stable")[:, :PEERS]]
    ok = peer[:, 0] >= 0
    return Cases(t[ok], col[ok], peer[ok])


def gaps(s: Cases, v: np.ndarray, back: int) -> np.ndarray:
    """D−back일에 사례와 대조 종목의 평균이 얼마나 달랐나"""
    at = s.t + 1 - back
    ok = at >= 0
    at = np.maximum(at, 0)
    own, others = v[at, s.col], v[at[:, None], s.peer]
    n = np.isfinite(others).sum(axis=1)
    return np.where(ok & (n > 0), own - np.nansum(others, axis=1) / np.maximum(n, 1), np.nan)


def test(d: np.ndarray, t: np.ndarray) -> dict:
    ok = np.isfinite(d)
    got = exam.judge(d[ok], t[ok], 5) if ok.sum() >= exam.LEAST else None
    return {"n": int(ok.sum()), "b": float(d[ok].mean()) if got else None, "se": got and got[0], "p": got[1] if got else 1.0}


def signal(c: Cube, o: Outcomes, on: np.ndarray, lo: int, hi: int) -> dict:
    """신호가 켜진 행에서 실제로 일어난 일. 견주는 값은 신호가 켜진 날들의 대상 종목 평균이다."""
    t = c.parts["t"]
    use = np.isfinite(o.y[UP]) & (t >= lo) & (t + 5 < hi)
    rows = np.flatnonzero(on & use)
    out = {"n": len(rows)}
    if len(rows) < exam.LEAST:
        return out
    n = np.bincount(t[use], minlength=c.T)
    for k in (UP, DOWN):
        with np.errstate(invalid="ignore", divide="ignore"):
            usual = np.bincount(t[use], o.y[k][use], minlength=c.T) / n
        got = exam.judge(o.y[k][rows] - usual[t[rows]], t[rows], 5)
        out[k] = {"rate": float(o.y[k][rows].mean()), "usual": float(usual[t[rows]].mean()), "p": got and got[1]}
    r = o.ret[5][rows].astype(float)
    y = r - c.parts["u:path"][5, t[rows]]
    got = exam.judge(y, t[rows], 5) or (None, None)
    return out | {"net": r.mean() - COST, "b": y.mean(), "se": got[0], "p": got[1]}


def rates(c: Cube, o: Outcomes, lo: int, hi: int) -> dict:
    """급등과 급락이 언제, 어느 업종에서 잦았나"""
    t = c.parts["t"]
    use = np.isfinite(o.y[UP]) & (t >= max(lo, c.first)) & (t + 5 < hi)
    whole = {k: float(np.nanmean(v[use & np.isfinite(v)])) if (use & np.isfinite(v)).any() else None for k, v in o.y.items()}
    n = np.bincount(t[use], minlength=c.T)
    usual = np.bincount(t[use], o.y[UP][use], minlength=c.T) / np.maximum(n, 1)
    years = np.array([d[:4] for d in c.info["days"]])[t]
    out = {"all": whole, "rows": int(use.sum()), "missed": float(o.missed[use].mean()),
           "years": [{"y": y, "up": float(o.y[UP][m].mean()), "down": float(o.y[DOWN][m].mean())} for y in np.unique(years[use]) if (m := use & (years == y)).any()],
           "regimes": {k: {"up": float(o.y[UP][m].mean()), "down": float(o.y[DOWN][m].mean())} for k in ("UP", "SIDE", "DOWN", "VOL_HI", "VOL_LO")
                       if (m := use & (c.parts[f"r:{k}"][t] > 0)).any()}, "groups": []}
    for i, g in enumerate(c.info["options"].get("group", [])):
        m = use & (c.parts["f:group"] == i)
        if m.sum() < 500:
            continue
        got = exam.judge(o.y[UP][m] - usual[t[m]], t[m], 5)
        out["groups"].append({"name": g, "n": int(o.y[UP][m].sum()), "up": float(o.y[UP][m].mean()), "down": float(o.y[DOWN][m].mean()), "usual": float(usual[t[m]].mean()), "p": got and got[1]})
    out["groups"].sort(key=lambda g: -g["up"] / max(g["usual"], 1e-9))
    return out


def after(c: Cube, s: Cases, hi: int) -> dict | None:
    """급등한 뒤의 길. 산 가격(D의 시가)을 0으로 둔다."""
    ok = s.t + LONG < hi
    t, col = s.t[ok], s.col[ok]
    if len(t) < exam.LEAST:
        return None
    buy = exam._bought(c.parts, t, col)
    path = np.array([np.zeros(len(t)), *(exam._return(c.parts, t, col, d, buy) for d in range(1, LONG + 1))])
    goal = TARGETS[UP].move
    first = (path[1:6] >= goal - 1e-6).argmax(axis=0) + 1
    return {"n": len(t), "mean": path.mean(axis=1).tolist(), "low": np.quantile(path, 0.25, axis=1).tolist(), "high": np.quantile(path, 0.75, axis=1).tolist(),
            "kept": (path[-1] >= goal).mean(), "lost": (path[-1] <= 0).mean(), "day": first.mean()}


def run(c: Cube, lo: int, seal: int, hi: int) -> dict:
    """lo부터 seal 앞날까지에서 찾고, seal부터 hi 앞날까지에서 한 번 확인한다. 결과가 seal을 넘어가는 사례는 앞 기간에서 뺀다."""
    o = outcomes(c)
    near = similar(c)
    parts = {"open": (lo, seal - 5), "seal": (seal, hi)}
    found = {(k, p): find(c, o, k, near, *parts[p]) for k in (UP, DOWN) for p in parts}
    traits, tables = [], {}
    for k in usable(c):
        if k in SAME:
            continue
        v = level(c, k)
        g = grid(c, v)
        row = {"id": k, "name": name_of(k), "flag": is_flag(k), "back": [{"d": b, **test(gaps(found[UP, "open"], g, b), found[UP, "open"].t)} for b in BACK],
               "fall": test(gaps(found[DOWN, "open"], g, 1), found[DOWN, "open"].t), "seal": test(gaps(found[UP, "seal"], g, 1), found[UP, "seal"].t)}
        traits.append(row)
        tables[k] = v
    q = stats.bh(np.array([b["p"] for r in traits for b in r["back"]])).reshape(len(traits), -1)
    for r, own in zip(traits, q, strict=True):
        for b, x in zip(r["back"], own, strict=True):
            b["q"] = float(x)
        last = r["back"][-1]
        r["found"] = bool(last["q"] < Q and abs(last["b"]) >= (LEAST_FLAG if r["flag"] else LEAST_GAP))
        r["lead"] = 0
        for b in reversed(r["back"]):              # D−1에서 거꾸로, 같은 방향으로 이어진 데까지
            if not (r["found"] and b["q"] < Q and b["b"] * last["b"] > 0):
                break
            r["lead"] = b["d"]
        r["both"] = bool(r["fall"]["p"] < LEVEL and r["fall"]["b"] is not None and last["b"] is not None and r["fall"]["b"] * last["b"] > 0)
    count = sum(r["found"] for r in traits)
    for r in traits:
        s, last = r["seal"], r["back"][-1]
        r["sure"] = bool(r["found"] and s["b"] is not None and s["p"] < LEVEL / count and s["b"] * last["b"] > 0)
        if r["found"]:
            v, up = tables[r["id"]], last["b"] > 0
            on = (v == (1 if up else 0)) if r["flag"] else v >= TOP if up else v <= 1 - TOP
            r["signal"] = {p: signal(c, o, on, *parts[p]) for p in parts}
    traits.sort(key=lambda r: (not r["sure"], not r["found"], -abs((r["back"][-1]["b"] or 0) / (r["back"][-1]["se"] or 1e9))))
    sure = [r for r in traits if r["sure"] and not r["flag"]]
    lit = sum(((tables[r["id"]] >= TOP) if r["back"][-1]["b"] > 0 else (tables[r["id"]] <= 1 - TOP)).astype(int) for r in sure) if len(sure) > 1 else None
    atr = grid(c, c.parts["f:atr_pct"])

    def trades(rule: str, p: str) -> dict:
        a, b = parts[p]
        t, col = watch.history(c, rule)
        m = (t >= a) & (t + LONG < b + (5 if p == "open" else 0))
        return exits.compare(c, t[m], col[m], atr[t[m], col[m]])

    return exam.tidy({
        "days": {p: [c.day(max(a, c.first)), c.day(min(b, c.T) - 1)] for p, (a, b) in parts.items()},
        "cases": {p: {"up": len(found[UP, p].t), "down": len(found[DOWN, p].t)} for p in parts}, "tests": len(traits) * len(BACK), "found": count,
        "sure": sum(r["sure"] for r in traits), "traits": traits, "rates": {p: rates(c, o, *parts[p]) for p in parts},
        "stack": None if lit is None else {"of": len(sure), "rows": [{"k": k, **{p: signal(c, o, lit >= k, *parts[p]) for p in parts}} for k in range(1, min(len(sure), 4) + 1)]},
        "after": {p: after(c, found[UP, p], parts[p][1] + (5 if p == "open" else 0)) for p in parts}, "exits": {r: {p: trades(r, p) for p in parts} for r in watch.RULES}})


def plan(conn, c: Cube) -> tuple[int, int]:
    """(찾는 기간의 첫날, 가린 기간의 첫날). 이미 연 기간은 다시 가리지 않는다."""
    old = conn.execute("SELECT max(as_of) AS d FROM surge_study").fetchone()["d"]
    if old is None:
        return 0, c.seal
    days = [date.fromisoformat(d) for d in c.info["days"]]
    seal = int(np.searchsorted(np.array(days), old, side="right"))
    if c.T - seal < NEXT:
        raise RuntimeError(f"가려 둘 새 거래일이 {c.T - seal}일뿐입니다. {NEXT}일이 쌓인 뒤 다시 할 수 있습니다")
    return 0, seal


def save(conn, c: Cube) -> dict:
    if not conn.execute("SELECT EXISTS (SELECT 1 FROM surge_trial) AS x").fetchone()["x"]:
        raise RuntimeError("급등 모델의 실험을 먼저 등록하세요 (`stockdash surge register`). 연구 결과를 보고 실험을 고치는 일을 막기 위해서입니다")
    lo, seal = plan(conn, c)
    body = run(c, lo, seal, c.T)
    conn.execute("INSERT INTO surge_study (as_of, seal_from, body) VALUES (%s, %s, %s)", (c.day(-1), c.day(seal), Jsonb(body)))
    return body
