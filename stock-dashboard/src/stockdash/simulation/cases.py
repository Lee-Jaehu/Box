"""급락으로 끝난 예측의 사례표와 비교. AI가 읽는 모든 숫자는 여기서 나온다.

높게 평가해 고른 종목 가운데 크게 내린 것을 모으고, 조건 하나(또는 둘)에 드는 쪽과 아닌 쪽의 급락 비율을 시점마다 견준다.
비교에는 번호가 붙고, 할 때마다 함께 시험한 수가 늘어 문턱이 높아진다. AI가 많이 뒤질수록 '뚜렷함'은 나오기 어려워진다.
"""

import numpy as np
from scipy.stats import norm

from ..brain import stats
from ..screen import fields
from . import dataset, failures
from .evaluation import _est, num, per_day, strict
from .universe import TIERS
from .walk import Pred, Walk

BIG = -0.07                    # 예측 기간 뒤의 수익률이 이보다 낮으면 급락으로 본다
LEAST = 30                     # 어느 쪽이든 이보다 적으면 견주지 않는다
EXPECT = 5                     # 평소 비율이라면 급락이 이만큼은 있어야 하는 크기. 드문 일은 적은 표본에서 하나도 없기 쉽다
RECENT = 20                    # 공시와 신호는 최근 20거래일 안에 있었는지로 나눈다
LEVEL = 0.05
PLACES = ("업종", "규모")
PHASE = "시장 상황"
FLAGS = {"is_kosdaq": ("코스닥", "코스피", 0.0), "op_state": ("흑자 전환", "흑자 전환 아님", 0.5)}      # 해당, 아님, 기준값
SIDES = {"num": ("높음", "낮음"), "since": ("최근", "없음"), "flag": ("해당", "아님")}
AFTER = {"late": "예측 뒤에 나온 공시(유상증자, 전환사채, 최대주주 변경)", "shift": "예측 뒤 시장 상황이 바뀜"}     # 그날에는 알 수 없어 가설로 쓸 수 없다
GRADES = ("근거 없음", "약한 징후", "뚜렷함")


def table(k: Walk, p: Pred, sample: np.ndarray, m: str, h: int, phases: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """고른 예측 하나가 한 행. 이름 없이 그날의 입력과 그 뒤의 결과만 담는다."""
    pick = failures.picked(k, p, sample, m, h)
    if len(pick) < failures.ENOUGH:
        return {}
    rows, w, c = k.at[pick], k.w, k.w.c
    t, col = w.t[rows], w.col[rows]
    end = np.minimum(t + h, c.T - 1)
    path = c.parts["close"][np.minimum(t[:, None] + np.arange(0, h + 1), c.T - 1), col[:, None]].astype(float)
    why = failures.causes(k, rows, h)
    state = np.full(c.T, -1)
    for i, name in enumerate(dataset.PHASES):
        state[phases[name]] = i
    text = lambda xs: np.char.encode(np.array(xs, dtype=str), "utf-8")
    return {"case:t": t.astype(np.int32), "case:ret": w.ret[h][rows].astype(np.float32), "case:prob": p.prob[m][pick].astype(np.float32), "case:X": w.X[rows].astype(np.float32),
            "case:names": text(w.names), "case:tier": w.tier[rows].astype(np.int8), "case:group": text(w.group[rows]), "case:phase": np.column_stack([v[t] for v in phases.values()]),
            "case:phases": text([*phases]), "case:why": np.argmax([why[x[0]] for x in failures.WHY], axis=0).astype(np.int8), "case:late": failures.later_news(k, rows, h),
            "case:shift": (state[t] != state[end]) & (state[t] >= 0), "case:worst": (path[:, 1:] / path[:, :-1] - 1).min(axis=1).astype(np.float32)}


def kind_of(name: str) -> str:
    """값이 높고 낮은 정보인지, 얼마 전에 있던 일인지, 그렇다와 아니다뿐인지"""
    return "flag" if name in FLAGS else fields.FIELD[name].kind if name in fields.FIELD else "num"


KEYS = ("t", "ret", "prob", "X", "names", "tier", "group", "phase", "phases", "why", "late", "shift", "worst")


def event_of(name: str) -> str:
    return fields.FIELD[name].name + (" 공시" if name.startswith("ev_") else "")


class Board:
    """한 실험의 사례와, 지금까지 한 비교"""

    def __init__(self, a: dict[str, np.ndarray], h: int, before: int):
        self.a, self.h, self.before = {x: a[f"case:{x}"] for x in KEYS}, h, before
        self.names, self.phases, self.group = ([x.decode() for x in self.a[n]] for n in ("names", "phases", "group"))
        self.group = np.array(self.group, dtype=object)
        self.t, self.big = self.a["t"], self.a["ret"] <= BIG
        self.days, self.rows = np.unique(self.t), []

    # ───────────── 조건 ─────────────
    def usable(self, name: str) -> bool:
        """종목을 가르는 입력. 그날 모든 종목이 같은 값은 고른 종목끼리 견줄 수 없다."""
        return name in self.names and not name.startswith("x:") and name not in ("mkt_ret_20", "mkt_vol_20")

    def cond(self, field: str, side: str) -> dict:
        """글로 적은 조건에 기준값을 붙인다. 기준값은 여기서 정해지고 재시험에서도 그대로 쓴다."""
        if field in PLACES or field == PHASE:
            among = {"업종": set(self.group), "규모": set(TIERS), PHASE: set(self.phases)}[field]
            if side not in among:
                raise ValueError(f"{field}에 없는 이름입니다: {side}. 고를 수 있는 것: {', '.join(sorted(among))}")
            return {"field": field, "side": side}
        if not self.usable(field):
            raise ValueError(f"견줄 수 없는 정보입니다: {field}")
        if side not in (sides := SIDES[kind := kind_of(field)]):
            raise ValueError(f"{field}의 side는 {sides[0]}이나 {sides[1]}입니다")
        x = self.a["X"][:, self.names.index(field)]
        x = x[np.isfinite(x)]
        if not len(x) or x.min() == x.max():
            raise ValueError(f"값이 모두 같아 나눌 수 없습니다: {field}")
        cut = RECENT / 60 - 0.5 if kind == "since" else FLAGS[field][2] if kind == "flag" else float(np.median(x)) if np.median(x) < x.max() else float((x.min() + x.max()) / 2)
        return {"field": field, "side": side, "cut": round(cut, 6)}

    def mask(self, c: dict) -> tuple[np.ndarray, np.ndarray]:
        """(드는 행, 값을 아는 행)"""
        if c["field"] in PLACES or c["field"] == PHASE:
            known = np.ones(len(self.t), dtype=bool)
            if c["field"] == "업종":
                return self.group == c["side"], known
            if c["field"] == "규모":
                return self.a["tier"] == TIERS.index(c["side"]), known
            return self.a["phase"][:, self.phases.index(c["side"])], known
        x = self.a["X"][:, self.names.index(c["field"])]
        over = x > c["cut"]
        return (over if c["side"] in ("높음", "없음", "해당") else ~over) & np.isfinite(x), np.isfinite(x)

    @staticmethod
    def label(conds: list[dict]) -> str:
        def one(c: dict) -> str:
            k, side = c["field"], c["side"]
            if k in (*PLACES, PHASE):
                return f"{side} 업종" if k == "업종" else side
            if (kind := kind_of(k)) == "flag":
                return FLAGS[k][side == "아님"]
            return f"{event_of(k)} {RECENT}거래일 안에 {'있음' if side == '최근' else '없음'}" if kind == "since" else f"{dataset.label(k)} {side}"

        return " · ".join(map(one, conds))

    # ───────────── 비교 ─────────────
    def measure(self, conds: list[dict]) -> dict:
        """조건에 드는 쪽과 아닌 쪽의 급락 비율. 시장 상황은 다른 조건과 함께 쓰면 그런 날만 남기는 뜻이 된다."""
        only = [self.mask(c)[0] for c in conds if c["field"] == PHASE]
        rest = [self.mask(c) for c in conds if c["field"] != PHASE]
        if not rest:
            return self._by_day(np.logical_and.reduce(only))
        keep = np.logical_and.reduce([*only, *(k for _, k in rest)])
        on = np.logical_and.reduce([o for o, _ in rest])
        return self._split(on & keep, ~on & keep)

    def _row(self, on: np.ndarray, off: np.ndarray, e: stats.Est | None) -> dict:
        """견줄 수 없으면 비율도 적지 않는다."""
        if e is None or not np.isfinite(e.b):
            return {"n": int(on.sum()), "rate": None, "rest": None, "b": None, "p": None}
        a, b = self.big[on].mean(), self.big[off].mean()
        share = self.big[on | off].mean()
        # 급락은 드물어 한쪽에 하나도 없으면 시점마다의 오차가 거의 0이 된다. 개수로 낸 p값과 견줘 큰 쪽을 쓰고, 두 방법의 방향이 다르면 차이가 없는 것으로 본다
        z = (a - b) / np.sqrt(share * (1 - share) * (1 / on.sum() + 1 / off.sum()))
        p = max(e.p, 2 * norm.sf(abs(z))) if z * e.b > 0 else 1.0
        return {"n": int(on.sum()), "rate": num(a), "rest": num(b), "b": num(e.b), "p": num(p)}

    def _few(self, on: np.ndarray, off: np.ndarray) -> bool:
        n = min(on.sum(), off.sum())
        return n < LEAST or n * self.big[on | off].mean() < EXPECT

    def _split(self, on: np.ndarray, off: np.ndarray) -> dict:
        if self._few(on, off):
            return self._row(on, off, None)
        rate = lambda m: per_day(self.t, np.where(m, self.big, np.nan), self.days)
        e = _est(rate(on) - rate(off), self.days, self.h)
        return self._row(on, off, e)

    def _by_day(self, on: np.ndarray) -> dict:
        """그날의 모든 종목이 같은 조건이면 시점끼리 견준다."""
        if self._few(on, ~on):
            return self._row(on, ~on, None)
        e = failures._phase(per_day(self.t, self.big.astype(float), self.days), failures.v_of(on, self.t, self.days), self.days, self.h)
        return self._row(on, ~on, e)

    def add(self, conds: list[dict], got: dict | None = None, after: str | None = None) -> dict:
        """비교 하나에 번호를 붙인다. 같은 비교는 앞의 번호를 다시 준다."""
        key = sorted((c["field"], c["side"]) for c in conds)
        if (old := next((r for r in self.rows if r["after"] == after and sorted((c["field"], c["side"]) for c in r["conds"]) == key), None)):
            return old
        r = {"no": len(self.rows) + 1, "label": AFTER[after] if after else self.label(conds), "conds": conds, "after": after, **(got or self.measure(conds))}
        self.rows.append(r)
        return r

    def start(self) -> None:
        """AI를 부르기 전에 코드가 하는 비교. 급락이 잦은 쪽을 앞에 둔다."""
        for name in filter(self.usable, self.names):
            try:
                got = [(c := [self.cond(name, s)], self.measure(c)) for s in SIDES[kind_of(name)]]
            except ValueError:
                continue
            if got[0][1]["p"] is not None:
                self.add(*max(got, key=lambda x: x[1]["b"] or 0))
        for field, among in (("업종", sorted(set(self.group))), ("규모", TIERS), (PHASE, self.phases)):
            for x in among:
                c = [self.cond(field, x)]
                if (got := self.measure(c))["p"] is not None:
                    self.add(c, got)
        for code, got in (("late", self._split(self.a["late"], ~self.a["late"])), ("shift", self._by_day(self.a["shift"]))):
            if got["p"] is not None:
                self.add([], got, code)

    def judge(self) -> None:
        """지금까지 한 비교 전체로 q값과 등급을 다시 매긴다."""
        for r, q in zip(self.rows, strict([r["p"] for r in self.rows], self.before), strict=True):
            r["q"] = num(q)
            r["grade"] = GRADES[0 if r["p"] is None else 2 if q < LEVEL else 1 if r["p"] < LEVEL else 0]

    # ───────────── 사례 ─────────────
    def total(self) -> dict:
        ret, lost = self.a["ret"], self.big
        why = np.bincount(self.a["why"][lost], minlength=len(failures.WHY)) / max(1, lost.sum())
        return {"picked": len(ret), "crashed": int(lost.sum()), "crashed_percent": _pct(lost.mean()), "points": len(self.days),
                "happened_together_percent": {name: _pct(x) for (_, name, _), x in zip(failures.WHY, why, strict=True)}}

    def cases(self, kind: str, conds: list[dict], most: int) -> list[dict]:
        """시기를 고르게 뽑은 사례. 가장 크게 내린 것만 고르면 드문 일이 흔해 보인다."""
        from ..model.rules import COST
        ok = self.big if kind == "급락" else self.a["ret"] > COST
        for c in conds:
            ok = ok & self.mask(c)[0]
        at = np.flatnonzero(ok)
        return [self.case(i) for i in at[np.unique(np.linspace(0, len(at) - 1, min(most, len(at))).astype(int))]] if len(at) else []

    def case(self, i: int) -> dict:
        a, x = self.a, self.a["X"][i]
        event = [j for j, n in enumerate(self.names) if self.usable(n) and kind_of(n) == "since" and np.isfinite(x[j]) and x[j] <= RECENT / 60 - 0.5]
        level = [j for j, n in enumerate(self.names) if self.usable(n) and kind_of(n) == "num" and np.isfinite(x[j])]
        level = sorted(level, key=lambda j: -abs(x[j]))[:5]
        return {"industry": str(self.group[i]), "size": TIERS[a["tier"][i]], "market": [n for n, on in zip(self.phases, a["phase"][i], strict=True) if on],
                "win_probability_percent": _pct(a["prob"][i]), "result_percent": round(float(a["ret"][i]) * 100), "worst_day_percent": round(float(a["worst"][i]) * 100),
                "known_that_day": [f"{dataset.label(self.names[j])} {'상위' if x[j] > 0 else '하위'} {max(1, round((0.5 - abs(x[j])) * 100))}%" for j in level]
                + [f"{round((x[j] + 0.5) * 60)}거래일 전 {event_of(self.names[j])}" for j in event],
                "happened_together": failures.WHY[a["why"][i]][1], "filing_after": bool(a["late"][i]), "market_changed_after": bool(a["shift"][i])}


def _pct(x) -> float:
    return float(f"{float(x) * 100:.3g}")


def retest(a: dict[str, np.ndarray], h: int, ideas: list[dict]) -> list[dict]:
    """채택한 가설을 새 자료의 사례로 시험한다. 방향이 정해진 한쪽 시험이고, 함께 시험한 가설의 수를 곱한다."""
    out = []
    b = Board(a, h, 1) if a.get("case:t") is not None else None
    for x in ideas:
        got = {"n": 0, "rate": None, "rest": None, "b": None, "p": None}
        if b is not None and all(c["field"] in (*PLACES, PHASE) or c["field"] in b.names for c in x["conds"]) and all(c["field"] != PHASE or c["side"] in b.phases for c in x["conds"]):
            got = b.measure(x["conds"])
        if got["p"] is None:
            out.append({"id": x["id"], "status": "판정 불가", "result": {**got, "why": "조건에 드는 선정이나 시점이 모자람"}})
            continue
        p = min(1.0, (got["p"] / 2 if got["b"] > 0 else 1 - got["p"] / 2) * len(ideas))
        ok = p < LEVEL
        out.append({"id": x["id"], "status": "확인" if ok else "확인 실패", "result": {**got, "p": num(p), "why": "새 자료에서도 급락이 더 잦음" if ok else "새 자료에서는 확인되지 않음"}})
    return out
