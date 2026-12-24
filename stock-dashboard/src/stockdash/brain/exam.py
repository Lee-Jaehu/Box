"""시험. 가설 하나를 '앞 기간에서 재고, 쓰지 않은 마지막 250거래일에서 다시 확인'한다.

세 종류를 같은 자로 잰다.
  SENS  시장 요소가 움직인 날 업종이 시장과 다르게 움직였나 (h=0), 그 뒤 h거래일은 어땠나 (h>0)
  PRED  종목 정보의 순위와 그 뒤 h거래일 수익률의 순위가 닮았나 (IC)
  EVENT 공시 앞뒤로 시장보다 얼마나 더 움직였나. h=0은 당일과 다음 날, h>0은 그다음 날부터
"""

from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
import pandas as pd

from ..model.rules import COST
from . import catalog as cat
from .data import Data, by_day_rank
from .stats import NONE, Est, bh, block_of, clean, fading, limit, mean, reg, shrink

LATER = 250                    # 마지막 이만큼은 재는 데 쓰지 않고 확인에만 쓴다
MIN_FIT = 250                  # 앞 기간에 필요한 거래일 수
MIN_EVENTS = 60                # 공시는 날이 아니라 건수로 센다
Q = 0.10
MIN_NAMES = 30                 # 하루의 순위를 견줄 종목 수
STOCK_DAYS = 500               # 종목 하나의 민감도를 재는 기간


@dataclass
class Item:
    kind: str
    driver: str
    target: str
    h: int
    cond: str | None = None
    sign: int | None = None    # 적어 둔 방향
    fit: Est = NONE
    later: Est = NONE
    whole: Est = NONE
    fresh: tuple[float, int] = (np.nan, 0)      # 가설을 찾은 날 뒤에 쌓인 자료에서 잰 값과 그 수
    q: float = 1.0
    passed: bool = False
    grade: str | None = None
    covered: str | None = None # 더 강한 요소와 겹쳐 새로 더하는 것이 없다
    detail: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return cat.hypo_id(self.kind, self.driver, self.target, self.h, self.cond)

    @property
    def family(self) -> str:
        """함께 센 묶음. 조건이 붙은 것은 따로 센다. 많이 찔러 본 만큼 문턱이 높아진다."""
        return f"{self.kind}{self.h}{'c' if self.cond else ''}"

    @property
    def direction(self) -> int:
        return self.sign or int(np.sign(self.fit.b if np.isfinite(self.fit.b) else 0))


@dataclass(frozen=True)
class Series:
    """가설 하나를 재는 데 필요한 줄. x가 없으면 y의 평균을 잰다."""
    y: np.ndarray
    t: np.ndarray
    x: np.ndarray | None = None
    controls: tuple = ()

    def est(self, h: int, use: np.ndarray | None = None) -> Est:
        use = np.ones(len(self.y), dtype=bool) if use is None else use
        g = block_of(self.t, h)[use]
        if self.x is None:
            return mean(self.y[use], g)
        return reg(self.y[use], self.x[use], [c[use] for c in self.controls], g)

    def parts(self, use: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """매일 점검에 넣을 (x, y, 날)"""
        if self.x is None:
            ok = use & np.isfinite(self.y)
            return np.ones(ok.sum()), self.y[ok], self.t[ok]
        y, x, ok = clean(self.y[use], self.x[use], [c[use] for c in self.controls])
        return x, y, self.t[use][ok]


def ahead_sum(v: np.ndarray, a: int, b: int) -> np.ndarray:
    """t+a부터 t+b까지의 합. 하나라도 없으면 빈 값"""
    c = np.concatenate([[0.0], np.nancumsum(v)])
    bad = np.concatenate([[0], np.cumsum(~np.isfinite(v))])
    n, lo, hi = len(v), np.arange(len(v)) + a, np.arange(len(v)) + b + 1
    ok = (lo >= 0) & (hi <= n)
    lo, hi = np.clip(lo, 0, n), np.clip(hi, 0, n)
    return np.where(ok & (bad[hi] - bad[lo] == 0), c[hi] - c[lo], np.nan)


class Lab:
    """자료 하나로 여러 가설을 잰다. 되풀이해 쓰는 계산은 한 번만 한다."""

    def __init__(self, d: Data):
        self.d, self.T = d, len(d.p.days)
        self.days = np.arange(self.T)
        self._ahead: dict[int, np.ndarray] = {}
        self._ic: dict[tuple, np.ndarray] = {}
        self._car = None

    # ── 가설마다의 줄 ──
    def series(self, i: Item) -> Series:
        s = {"SENS": self._sens, "PRED": self._pred, "PAIR": self._pair, "EVENT": self._event}[i.kind](i)
        if i.cond:
            on = self.d.regimes.get(i.cond, np.zeros(self.T, dtype=bool))[s.t]
            s = Series(np.where(on, s.y, np.nan), s.t, s.x, s.controls)
        return s

    def _sens(self, i: Item, a: int | None = None, b: int | None = None) -> Series:
        d = self.d
        x = d.moves.get(i.driver, np.full(self.T, np.nan))
        if i.h and (late := cat.DRIVER[i.driver].late):
            x = np.concatenate([np.full(late, np.nan), x[:-late]])
        a, b = (0, 0) if a is None and not i.h else (1, i.h) if a is None else (a, b)
        over = lambda v: ahead_sum(v, a, b)
        controls = () if i.target == cat.KOSPI else (over(d.index["KOSPI"]), over(d.index["KOSDAQ"]))
        return Series(over(d.y[i.target]), self.days, x, controls)

    def ahead_rank(self, h: int) -> np.ndarray:
        if h not in self._ahead:
            self._ahead[h] = by_day_rank(self.d.ahead[h], self.d.rows.t).astype(np.float32)
        return self._ahead[h]

    def daily_corr(self, r: np.ndarray, y: np.ndarray, use: np.ndarray | None = None, least: int = MIN_NAMES) -> np.ndarray:
        ok = np.isfinite(r) & np.isfinite(y)
        if use is not None:
            ok &= use
        t, a, b = self.d.rows.t[ok], r[ok].astype(float), y[ok].astype(float)
        total = lambda w: np.bincount(t, w, minlength=self.T)
        n = np.bincount(t, minlength=self.T)
        with np.errstate(invalid="ignore", divide="ignore"):
            ma, mb = total(a) / n, total(b) / n
            v = (total(a * b) / n - ma * mb) / np.sqrt((total(a * a) / n - ma ** 2) * (total(b * b) / n - mb ** 2))
        return np.where((n >= least) & np.isfinite(v), v, np.nan)

    def _pred(self, i: Item) -> Series:
        key = (i.driver, i.h)
        if key not in self._ic:
            r = self.d.inputs.get(i.driver)
            self._ic[key] = np.full(self.T, np.nan) if r is None else self.daily_corr(r, self.ahead_rank(i.h))
        return Series(self._ic[key], self.days)

    def _pair(self, i: Item) -> Series:
        """두 정보를 각각 넣고도 '둘의 곱'이 더 말해 주는 것이 있나. 날마다 회귀한 계수를 모은다."""
        key = (i.driver, i.h)
        if key not in self._ic:
            a, b = (self.d.inputs.get(n) for n in i.driver.split("*"))
            self._ic[key] = np.full(self.T, np.nan) if a is None or b is None else self.daily_coef([a, b, a * b], self.ahead_rank(i.h))[:, 2]
        return Series(self._ic[key], self.days)

    def daily_coef(self, X: list[np.ndarray], y: np.ndarray) -> np.ndarray:
        """날마다 y를 X로 회귀한 계수 (거래일 × 정보). 빈 값은 가운데 순위로 친다."""
        ok = np.isfinite(y)
        t = self.d.rows.t[ok]
        A = np.column_stack([np.ones(ok.sum()), *(np.nan_to_num(v[ok]) for v in X)]).astype(float)
        k, n = A.shape[1], np.bincount(t, minlength=self.T)
        M = np.empty((self.T, k, k))
        for p in range(k):
            for q in range(p, k):
                M[:, p, q] = M[:, q, p] = np.bincount(t, A[:, p] * A[:, q], minlength=self.T)
        v = np.column_stack([np.bincount(t, A[:, p] * y[ok], minlength=self.T) for p in range(k)])
        good = n >= max(MIN_NAMES, 3 * k)
        out = np.full((self.T, k - 1), np.nan)
        if good.any():
            ridge = 1e-6 * np.trace(M[good], axis1=1, axis2=2)[:, None, None] * np.eye(k)
            out[good] = np.linalg.solve(M[good] + ridge, v[good][:, :, None])[:, 1:, 0]
        return out

    @property
    def car(self) -> tuple[np.ndarray, np.ndarray]:
        """시장보다 더 움직인 몫을 날마다 쌓은 것과, 그 종목의 시세가 있는 날"""
        if self._car is None:
            extra = self.d.ret - self.d.own_index
            self._car = np.vstack([np.zeros((1, extra.shape[1])), np.nancumsum(extra, axis=0)]), np.isfinite(self.d.close)
        return self._car

    def event_rows(self, kind: str) -> pd.DataFrame:
        e = self.d.events
        e = e[(e["kind"] == kind) & (e["day"] > 0)]
        return e[self.d.ok[e["day"].to_numpy(dtype=int) - 1, e["col"].to_numpy(dtype=int)]]

    def over(self, t: np.ndarray, col: np.ndarray, a: int, b: int) -> np.ndarray:
        """t+a부터 t+b까지 시장보다 더 움직인 몫"""
        c, seen = self.car
        ok = (t + a >= 0) & (t + b < self.T)
        lo, hi = np.clip(t + a, 0, self.T), np.clip(t + b + 1, 0, self.T)
        ok &= seen[np.clip(t + b, 0, self.T - 1), col]
        return np.where(ok, c[hi, col] - c[lo, col], np.nan)

    def _event(self, i: Item) -> Series:
        e = self.event_rows(i.driver)
        t, col = e["day"].to_numpy(dtype=int), e["col"].to_numpy(dtype=int)
        return Series(self.over(t, col, *((0, 1) if i.h == 0 else (2, i.h + 1))), t)

    # ── 앞 기간과 뒤 기간 ──
    def measure(self, i: Item, split: int, found: int | None = None) -> Series:
        s = self.series(i)
        reach = i.h + (1 if i.kind == "EVENT" else 0)
        i.fit = s.est(i.h, s.t + reach < split)        # 뒤 기간의 수익률이 앞 기간 정답에 섞이지 않게 비운다
        i.later, i.whole = s.est(i.h, s.t >= split), s.est(i.h)
        if found is not None and len((x := s.parts(s.t > found))[0]) and (xx := float(x[0] @ x[0])) > 0:
            i.fresh = float(x[0] @ x[1]) / xx, len(x[0])
        return s


# ───────────── 시험 한 번 ─────────────
def everything(d: Data, hypos: list[dict]) -> list[Item]:
    """이번에 잴 것 전부: 코드가 훑는 모든 짝과, 등록된 가설 가운데 조건이나 짝이 있는 것"""
    items = {}
    signs = {h["id"]: h["sign"] for h in hypos}
    hypos = [h for h in hypos if h["status"] not in ("후보", "제안", "기각")]
    combos = [("SENS", x, t, h, None) for x in d.moves for t in [cat.KOSPI, *d.groups] for h in cat.SENS_H]
    combos += [("PRED", n, cat.STOCKS, h, None) for n in d.inputs for h in cat.PRED_H]
    combos += [("EVENT", k, cat.STOCKS, h, None) for k in cat.EVENTS for h in cat.EVENT_H]
    combos += [(h["kind"], h["driver"], h["target"], h["horizon"], h["cond"]) for h in hypos if h["kind"] == "PAIR" or h["cond"]]
    for kind, driver, target, h, cond in combos:
        if kind == "SENS" and (driver not in d.moves or target not in d.y):
            continue
        i = Item(kind, driver, target, h, cond)
        i.sign = signs.get(i.id)
        items[i.id] = i
    return list(items.values())


def enough(i: Item) -> bool:
    return i.fit.n >= (MIN_EVENTS if i.kind == "EVENT" else MIN_FIT if not i.cond else MIN_FIT // 2) and i.later.n >= (10 if i.kind == "EVENT" else 40)


def judge(items: list[Item]) -> None:
    """묶음마다 거짓 발견 비율을 조정하고, 방향과 뒤 기간까지 맞아야 통과다."""
    for f in {i.family for i in items}:
        own = [i for i in items if i.family == f and i.fit.n]
        for i, q in zip(own, bh([i.fit.p for i in own]), strict=True):
            i.q = float(q)
            i.passed = bool(q < Q and enough(i) and np.sign(i.fit.b) == i.direction and np.sign(i.later.b) == i.direction)


def exam(d: Data, hypos: list[dict], split: int | None = None) -> tuple[list[Item], dict]:
    """모든 가설을 재고, 통과한 것과 등록된 것에는 열다섯 가지 질문의 답을 붙인다."""
    split = len(d.p.days) - LATER if split is None else split
    if split < MIN_FIT:
        raise ValueError(f"시세가 {len(d.p.days)}거래일뿐입니다. 재는 기간 {MIN_FIT}일과 확인 기간 {LATER}일이 있어야 시험합니다")
    lab, items = Lab(d), everything(d, hypos)
    found = {h["id"]: int(d.p.days.searchsorted(pd.Timestamp(h["found_on"]), side="right")) - 1 for h in hypos if h.get("found_on")}
    for i in items:
        lab.measure(i, split, found.get(i.id))
    pairs = _pairs(lab, items, split)
    items += [p for p in pairs if p.id not in {i.id for i in items}]
    judge(items)
    _cover_sens(lab, items)
    adds = _cover_pred(lab, items)
    kept = {h["id"] for h in hypos if h["status"] not in ("후보", "제안", "기각")}
    drop = ablation(lab, split)
    for i in items:
        if i.passed or i.id in kept:
            i.detail = {"SENS": _sens_detail, "PRED": _pred_detail, "PAIR": _pair_detail, "EVENT": _event_detail}[i.kind](lab, i, split)
            if i.kind == "PRED" and i.h == 5:
                i.detail |= {"adds": adds.get(i.driver), "ablation": drop["drop"].get(i.driver)}
        i.grade = grade(i)
    info = {"natural": [{"id": k, "name": n, "on": str(on), "feature": f, **v} for k, n, on, f in cat.NATURAL
                        if (v := natural(lab, pd.Timestamp(on), f))],
            "days": [str(d.p.days[0].date()), str(d.p.days[split].date()), str(d.p.days[-1].date())], "fit_days": split,
            "tested": sum(1 for i in items if i.fit.n),
            "by_chance": round(sum(1 for i in items if i.fit.n) * 0.05), "passed": sum(i.passed for i in items),
            "ablation": {k: drop[k] for k in ("ic", "se", "from")}, "groups": len(d.groups),
            "moves": {k: {"sd": round(float(np.nanstd(v)), 6), "max": round(float(np.nanmax(np.abs(d.x[k]))), 6)} for k, v in d.moves.items()},
            "missing": sorted(set(cat.DRIVER) - set(d.moves)) + sorted(set(cat.FLOWS) - set(d.inputs))}
    return items, info


def grade(i: Item) -> str | None:
    """A: 통과했고 뒤 기간만 보아도 뚜렷하며 해마다 방향이 같고 다른 요소를 빼도 남는다. B: 통과. C: 방향은 맞지만 증거가 모자란다."""
    if i.passed:
        years = i.detail.get("years", [])
        same = np.mean([np.sign(y["b"]) == i.direction for y in years]) if years else 0
        rest = i.detail.get("partial") or i.detail.get("within")
        alone = rest is None or (np.sign(rest["b"]) == i.direction and abs(rest["b"]) > 2 * rest["se"])
        return "A" if i.later.p < 0.05 and same >= 0.8 and alone and not i.covered else "B"
    return "C" if i.fit.p < 0.05 and enough(i) and np.sign(i.fit.b) == i.direction else None


# ───────────── 겹치는 것 가리기 ─────────────
def _cover_sens(lab: Lab, items: list[Item]) -> None:
    """나스닥과 S&P500처럼 닮은 요소는 업종마다 강한 것부터 넣고, 더하는 것이 없으면 '겹침'으로 둔다."""
    by: dict[tuple, list[Item]] = {}
    for i in items:
        if i.kind == "SENS" and i.passed and not i.cond:
            by.setdefault((i.target, i.h), []).append(i)
    for own in by.values():
        picked: list[tuple[Item, Series]] = []
        for i in sorted(own, key=lambda i: -abs(i.whole.t)):
            s = lab.series(i)
            rest = reg(s.y, s.x, [*s.controls, *(np.nan_to_num(o.x) for _, o in picked)], block_of(s.t, i.h))
            if picked and (abs(rest.t) < 3 or np.sign(rest.b) != np.sign(i.whole.b)):
                i.covered = max((o for o, _ in picked), key=lambda o: _same(lab, o, i)).driver
            else:
                picked.append((i, s))


def _same(lab: Lab, a: Item, b: Item) -> float:
    x, y = lab.d.moves[a.driver], lab.d.moves[b.driver]
    ok = np.isfinite(x) & np.isfinite(y)
    return abs(float(np.corrcoef(x[ok], y[ok])[0, 1])) if ok.sum() > 50 else 0.0


def _cover_pred(lab: Lab, items: list[Item]) -> dict[str, dict]:
    """통과한 정보와 모델 입력을 한꺼번에 넣었을 때 저마다 더하는 몫 (5거래일)"""
    own = [i for i in items if i.kind == "PRED" and i.h == 5 and not i.cond and i.fit.n]
    names = [i.driver for i in own if i.passed or i.driver in cat.INPUTS]
    if len(names) < 2:
        return {}
    coef = lab.daily_coef([lab.d.inputs[n] for n in names], lab.ahead_rank(5))
    out = {}
    for j, n in enumerate(names):
        e = mean(coef[:, j], block_of(lab.days, 5))
        out[n] = _num(e)
    for i in own:
        if i.passed and (e := out.get(i.driver)) and not (np.sign(e["b"]) == i.direction and abs(e["b"]) > 2 * e["se"]):
            i.covered = "OTHERS"
    return out


def _pairs(lab: Lab, items: list[Item], split: int, top: int = 8) -> list[Item]:
    """혼자서도 힘이 있는 정보끼리만 짝지어 본다. 모든 짝을 찔러 보면 우연히 맞는 것만 는다."""
    own = sorted((i for i in items if i.kind == "PRED" and i.h == 5 and not i.cond and i.fit.n), key=lambda i: i.fit.p)[:top]
    out = []
    for a, b in combinations([i.driver for i in own], 2):
        i = Item("PAIR", f"{a}*{b}", cat.STOCKS, 5)
        lab.measure(i, split)
        out.append(i)
    return out


# ───────────── 열다섯 가지 질문의 답 ─────────────
def _num(e: Est, digits: int = 6) -> dict | None:
    return {"b": round(e.b, digits), "se": round(e.se, digits), "n": e.n} if e.n and np.isfinite(e.b) and np.isfinite(e.se) else None


def _over_time(lab: Lab, i: Item, s: Series) -> dict:
    """해마다, 시장 상황마다 따로 잰 값"""
    year = lab.d.p.days.year.to_numpy()[s.t]
    years = [{"y": int(y), **v} for y in np.unique(year) if (v := _num(s.est(i.h, year == y)))]
    states = [] if i.cond else [{"id": k, **v} for k, on in lab.d.regimes.items() if (v := _num(s.est(i.h, on[s.t])))]
    return {"years": years, "regimes": states}


def _sens_detail(lab: Lab, i: Item, split: int) -> dict:
    d, s = lab.d, lab.series(i)
    on = np.ones(lab.T, dtype=bool) if not i.cond else d.regimes[i.cond]
    g, x, sd = block_of(s.t, i.h), s.x, float(np.nanstd(s.x))
    out = _over_time(lab, i, s) | {"sd": round(sd, 6)}
    out["lags"] = [{"h": h, **v} for h in (0, 1, 2, 3, 5, 10, 20) if (v := _num(lab._sens(i, 0, h).est(h, on)))]
    out["before"] = _num(lab._sens(i, -5, -1).est(5, on))                       # 요소가 움직이기 전에 주가가 먼저 움직였나
    others = [n for n in cat.CONTROLS if n in d.moves and cat.DRIVER[n].bucket != cat.DRIVER[i.driver].bucket]
    if others and i.h == 0:
        out["partial"] = _num(reg(s.y[on], x[on], [*(c[on] for c in s.controls), *(np.nan_to_num(d.moves[n])[on] for n in others)], g[on]))
        out["others"] = others
    big = np.where(np.abs(x) > sd, x, np.where(np.isfinite(x), 0.0, np.nan))    # 작은 움직임과 큰 움직임의 힘이 다른가
    small = x - big
    out["small"], out["big"] = _num(reg(s.y, small, [*s.controls, big], g)), _num(reg(s.y, big, [*s.controls, small], g))
    out["bend"] = round(reg(s.y, big, [*s.controls, x], g).p, 4)
    yr, xr, _ = clean(s.y, x, s.controls)
    out["r2"] = round(float((xr @ yr) ** 2 / ((xr @ xr) * (yr @ yr))), 4) if len(yr) else None
    if i.target != cat.KOSPI and i.h == 0:                                      # 같은 업종 안에서 회사마다 얼마나 다른가
        b, _se, _ = _own_betas(d, np.flatnonzero(d.group == i.target), [i.driver])
        if len(v := b[0][np.isfinite(b[0])]) >= MIN_GROUP_SHOW:
            out["stocks"] = {"n": len(v), "lo": round(float(np.quantile(v, 0.1)), 4), "hi": round(float(np.quantile(v, 0.9)), 4)}
    out["fake"] = _fake_sens(s, i.h, on)
    return out


MIN_GROUP_SHOW = 5


def _fake_sens(s: Series, h: int, on: np.ndarray, count: int = 99) -> float:
    """요소의 날짜를 통째로 밀어 만든 가짜 99개 가운데 진짜만큼 뚜렷한 것의 비율"""
    n, real = len(s.x), abs(s.est(h, on).t)
    shifts = np.linspace(60, n - 60, count).astype(int)
    hits = sum(abs(Series(s.y, s.t, np.roll(s.x, k), s.controls).est(h, on).t) >= real for k in shifts)
    return round((hits + 1) / (count + 1), 3)


def _pred_detail(lab: Lab, i: Item, split: int) -> dict:
    d, r, s = lab.d, lab.d.inputs[i.driver], lab.series(i)
    out = _over_time(lab, i, s)
    y, t, ahead = lab.ahead_rank(i.h), d.rows.t, d.ahead[i.h]
    group = d.group[d.rows.col]
    out["groups"] = [{"g": g, **v} for g in d.groups if (v := _num(mean(lab.daily_corr(r, y, group == g, 8), block_of(lab.days, i.h))))]
    # 업종 안에서도 통하나: 업종 평균을 뺀 순위끼리 견준다
    key = pd.Series(t.astype(np.int64) * 1000 + pd.factorize(group)[0])
    inner = [np.asarray(v - pd.Series(v).groupby(key).transform("mean"), dtype=float) for v in (r, y)]
    out["within"] = _num(mean(lab.daily_corr(*inner), block_of(lab.days, i.h)))
    ok = np.isfinite(r) & np.isfinite(ahead)
    bins = np.clip(((r[ok] + 0.5) * 10).astype(int), 0, 9)
    n = np.bincount(t[ok], minlength=lab.T)
    with np.errstate(invalid="ignore", divide="ignore"):
        avg = np.bincount(t[ok], ahead[ok], minlength=lab.T) / n
        daily = np.array([np.where((c := np.bincount(t[ok][bins == k], minlength=lab.T)) >= 3,
                                   np.bincount(t[ok][bins == k], ahead[ok][bins == k], minlength=lab.T) / c - avg, np.nan) for k in range(10)])
    out["bins"] = [_num(mean(v, block_of(lab.days, i.h))) for v in daily]
    out["net"] = _after_cost(lab, i, r, daily)
    return out


def _after_cost(lab: Lab, i: Item, r: np.ndarray, daily: np.ndarray) -> dict | None:
    """좋은 쪽 10%를 h거래일마다 갈아탈 때 시장 평균보다 더 번 것에서 바꿔 산 만큼의 비용을 뺀다."""
    good = r >= 0.4 if i.direction > 0 else r <= -0.4
    held = np.zeros(lab.d.ok.shape, dtype=bool)
    held[lab.d.rows.t[good], lab.d.rows.col[good]] = True
    n = held.sum(axis=1)
    keep = np.concatenate([np.zeros(i.h), (held[i.h:] & held[:-i.h]).sum(axis=1)])
    with np.errstate(invalid="ignore", divide="ignore"):
        turn = np.where((n > 0) & (np.arange(lab.T) >= i.h), 1 - keep / n, np.nan)
    gross = daily[9 if i.direction > 0 else 0]
    e = _num(mean(gross - turn * COST, block_of(lab.days, i.h)))
    return e and e | {"turn": round(float(np.nanmean(turn)), 3), "gross": round(float(np.nanmean(gross)), 6)}


def _pair_detail(lab: Lab, i: Item, split: int) -> dict:
    out = _over_time(lab, i, lab.series(i))
    a, b = (lab.d.inputs[n] for n in i.driver.split("*"))
    grid = []                                        # 두 정보를 셋으로 나눈 아홉 칸의 평균 (그날 평균과의 차이)
    ahead, t = lab.d.ahead[i.h], lab.d.rows.t
    ok = np.isfinite(a) & np.isfinite(b) & np.isfinite(ahead)
    n = np.bincount(t[ok], minlength=lab.T)
    with np.errstate(invalid="ignore", divide="ignore"):
        over = ahead - (np.bincount(t[ok], ahead[ok], minlength=lab.T) / n)[t]
    third = lambda v: np.clip(((np.nan_to_num(v) + 0.5) * 3).astype(int), 0, 2)
    for p in range(3):
        for q in range(3):
            use = ok & (third(a) == p) & (third(b) == q)
            c = np.bincount(t[use], minlength=lab.T)
            with np.errstate(invalid="ignore", divide="ignore"):
                grid.append(_num(mean(np.where(c >= 3, np.bincount(t[use], over[use], minlength=lab.T) / c, np.nan), block_of(lab.days, i.h))))
    return out | {"grid": grid}


def _event_detail(lab: Lab, i: Item, split: int) -> dict:
    e, s = lab.event_rows(i.driver), lab.series(i)
    t, col = e["day"].to_numpy(dtype=int), e["col"].to_numpy(dtype=int)
    on = np.ones(lab.T, dtype=bool) if not i.cond else lab.d.regimes[i.cond]
    t, col = t[on[t]], col[on[t]]
    path = [{"d": k, **v} for k in range(-20, 21) if (v := _num(mean(lab.over(t, col, -20, k), block_of(t, 20))))]
    out = _over_time(lab, i, s) | {"path": path, "before": _num(mean(lab.over(t, col, -20, -1), block_of(t, 20))),
                                   "day": _num(mean(lab.over(t, col, 0, 1), block_of(t)))}
    group = lab.d.group[e["col"].to_numpy(dtype=int)]
    out["groups"] = [{"g": g, **v} for g in lab.d.groups if (group == g).sum() >= 20 and (v := _num(s.est(i.h, group == g)))]
    if len(t) >= MIN_EVENTS:                          # 같은 회사에서 아무 날이나 골라도 이만큼 움직이나
        rng, real, hits = np.random.default_rng(0), abs(s.est(i.h).b), 0
        a, b = (0, 1) if i.h == 0 else (2, i.h + 1)
        for _ in range(99):
            hits += abs(np.nanmean(lab.over(rng.integers(20, lab.T - 21, len(col)), col, a, b))) >= real
        out["fake"] = round((hits + 1) / 100, 3)
    return out


# ───────────── 요소를 하나씩 빼고 견주기 ─────────────
def ablation(lab: Lab, split: int, h: int = 5, every: int = 20, back: int = 750, least: int = 250) -> dict:
    """모든 정보로 순위를 매긴 것과 하나씩 뺀 것을 견준다. 앞으로 걸어가며 그날까지의 자료로만 다시 맞춘다.

    예측 모델(LightGBM)을 그대로 쓰면 하루가 걸린다. 여기서는 같은 정보를 쓰는 선형 모델로 재므로
    '이 정보가 새로 더하는 것이 있나'만 보고, 실제 모델의 성적으로 읽지 않는다.
    """
    d, names = lab.d, list(lab.d.inputs)
    y, t = lab.ahead_rank(h), d.rows.t
    start = np.searchsorted(t, np.arange(lab.T + 1))
    k = len(names)
    XX, Xy = np.zeros((lab.T, k, k)), np.zeros((lab.T, k))
    X = np.empty((len(t), k), dtype=np.float32)
    for j, n in enumerate(names):
        X[:, j] = np.nan_to_num(d.inputs[n])
    target = np.nan_to_num(y)
    for q in range(lab.T):
        a, b = start[q], start[q + 1]
        if b > a:
            XX[q], Xy[q] = X[a:b].T @ X[a:b], X[a:b].T @ target[a:b]
    ics = np.full((lab.T, k + 1), np.nan)
    for q in range(least + h, lab.T, every):
        lo, hi = max(0, q - h - back), q - h                     # 정답이 q일 전에 모두 나온 날만 쓴다
        A, v = XX[lo:hi].sum(axis=0), Xy[lo:hi].sum(axis=0)
        A = A + np.eye(k) * 0.01 * np.trace(A) / k
        if not np.isfinite(A).all() or np.trace(A) <= 0:
            continue
        W = np.zeros((k, k + 1), dtype=np.float32)
        W[:, k] = np.linalg.solve(A, v)
        inv = np.linalg.inv(A)
        for j in range(k):                                       # j를 뺀 답은 역행렬에서 바로 나온다
            W[:, j] = W[:, k] - inv[:, j] * W[j, k] / inv[j, j]
            W[j, j] = 0
        a, b = start[q], start[min(q + every, lab.T)]
        score = X[a:b] @ W
        for u in range(q, min(q + every, lab.T)):
            m, n = start[u] - a, start[u + 1] - a
            ok = np.isfinite(y[start[u]:start[u + 1]])
            if ok.sum() >= MIN_NAMES:
                Z = score[m:n][ok]
                Z, w = Z - Z.mean(axis=0), y[start[u]:start[u + 1]][ok]
                w = w - w.mean()
                with np.errstate(invalid="ignore", divide="ignore"):
                    ics[u] = (w @ Z) / np.sqrt((w @ w) * (Z * Z).sum(axis=0))
    g = block_of(lab.days, h)
    full = mean(ics[:, k], g)
    return {"ic": round(full.b, 5) if full.n else None, "se": round(full.se, 5) if full.n else None, "from": str(d.p.days[min(least + h, lab.T - 1)].date()),
            "drop": {n: _num(mean(ics[:, k] - ics[:, j], g)) for j, n in enumerate(names)}}


# ───────────── 종목마다의 민감도 ─────────────
def _own_betas(d: Data, cols: np.ndarray, drivers: list[str], days: int = STOCK_DAYS) -> tuple[np.ndarray, np.ndarray, dict]:
    """최근 500거래일의 하루 수익률을 소속 시장 지수와 요소들로 회귀한다. (요소 × 종목) 계수와 오차"""
    X = np.column_stack([np.nan_to_num(d.moves[n][-days:]) for n in drivers]) if drivers else np.empty((min(days, len(d.p.days)), 0))
    k = len(drivers)
    b, se = np.full((k, len(cols)), np.nan), np.full((k, len(cols)), np.nan)
    market, rest, count = np.full(len(cols), np.nan), np.full(len(cols), np.nan), np.zeros(len(cols), dtype=int)
    for c, i in enumerate(cols):
        r, m = d.ret[-days:, i], d.own_index[-days:, i]
        ok = np.isfinite(r) & np.isfinite(m)
        if ok.sum() < 120:
            continue
        A = np.column_stack([np.ones(ok.sum()), m[ok], X[ok]])
        inv = np.linalg.pinv(A.T @ A)
        w = inv @ (A.T @ r[ok])
        e = r[ok] - A @ w
        s2 = float(e @ e) / max(1, ok.sum() - A.shape[1])
        market[c], rest[c], count[c] = w[1], s2 ** 0.5, ok.sum()
        b[:, c], se[:, c] = w[2:], np.sqrt(np.maximum(np.diag(inv)[2:] * s2, 0))
    return b, se, {"market": market, "rest": rest, "n": count}


def stock_table(d: Data, confirmed: dict[str, list[tuple[str, float]]]) -> list[dict]:
    """종목마다 쓸 민감도. confirmed는 업종 → [(확인된 요소, 업종 계수의 오차)]. 계수는 업종 평균 쪽으로 당긴다."""
    out = []
    for g in sorted(set(d.group)):
        cols = np.flatnonzero(d.group == g)
        own = [(n, e) for n, e in confirmed.get(g, []) if n in d.moves]
        b, se, info = _own_betas(d, cols, [n for n, _ in own])
        for j, (_, e) in enumerate(own):
            b[j], se[j] = shrink(b[j], se[j], e)
        for c, i in enumerate(cols):
            if info["n"][c]:
                out.append({"symbol": str(d.p.symbols[i]), "grp": g or None, "market": round(float(info["market"][c]), 4),
                            "rest_sd": round(float(info["rest"][c]), 6), "n": int(info["n"][c]),
                            "betas": {n: [round(float(b[j, c]), 5), round(float(se[j, c]), 5)] for j, (n, _) in enumerate(own) if np.isfinite(b[j, c])}})
    return out


# ───────────── 자연실험 ─────────────
def natural(lab: Lab, on: pd.Timestamp, feature: str, h: int = 20) -> dict | None:
    """제도가 갑자기 바뀐 날, 그 영향을 많이 받을 종목과 적게 받을 종목의 차이를 다른 날들의 같은 차이와 견준다.

    크기, 변동성, 그동안의 흐름이 비슷한 종목끼리 견주도록 함께 넣어 뺀다. 다른 날에도 그만큼 벌어지면 제도 때문이라고 하지 않는다.
    """
    d = lab.d
    if feature not in d.inputs:
        return None
    r, c = d.inputs[feature], [d.inputs[n] for n in ("ln_mcap", "vol_20", "ret_60", "beta_60")]
    t0 = int(d.p.days.searchsorted(on)) - 1

    def gap(t: int) -> float:
        a = slice(*np.searchsorted(d.rows.t, [t, t + 1]))
        y = lab.over(d.rows.t[a], d.rows.col[a], 1, h)
        treat = np.where(np.isfinite(r[a]), (r[a] >= 0.3).astype(float), np.nan)
        ok = np.isfinite(y) & np.isfinite(treat)
        if ok.sum() < 100 or treat[ok].sum() < 20:
            return np.nan
        A = np.column_stack([np.ones(ok.sum()), treat[ok], *(np.nan_to_num(v[a][ok]) for v in c)])
        return float(np.linalg.lstsq(A, y[ok], rcond=None)[0][1])

    if t0 < 1 or t0 + h >= lab.T or not np.isfinite(real := gap(t0)):
        return None
    others = np.array([v for t in range(60, lab.T - h, 10) if abs(t - t0) > h and np.isfinite(v := gap(t))])
    if len(others) < 40:
        return None
    center = others.mean()
    return {"b": round(real - center, 6), "sd": round(float(others.std(ddof=1)), 6), "n": len(others),
            "p": round(float((np.sum(np.abs(others - center) >= abs(real - center)) + 1) / (len(others) + 1)), 4)}


# ───────────── 매일 점검 ─────────────
def watch(lab: Lab, i: Item, base: Est, split: int, fit_days: int) -> dict | None:
    """앞 기간(fit_days일)에서 잰 힘이 split 뒤로도 남아 있는지. 매일 보도록 만든 누적값을 쓴다. 1이 문턱이다."""
    s = lab.series(i)
    x, y, t = s.parts(s.t >= split)
    if len(y) < 20 or not base.n or not np.isfinite(base.b) or base.se <= 0:
        return None
    path = fading(base, x, y) / limit(base, fit_days)
    recent = s.est(i.h, s.t >= lab.T - 120)
    return {"score": round(float(path[-1]), 3), "recent": _num(recent), "path": [[str(lab.d.p.days[int(k)].date()), round(float(v), 3)] for k, v in
                                                                               zip(t[::5], path[::5], strict=True)]}
