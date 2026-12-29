"""조건 검색이 밤마다 만드는 묶음에서 실험에 쓸 행만 골라 입력과 정답을 만든다.

입력은 그날 저녁까지 알 수 있던 값이고, 정답은 그 뒤의 가격이다. 둘을 만드는 함수를 나눠 두어 정답 쪽 값이 입력으로 들어갈 길이 없게 한다.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..brain import catalog as cat
from ..model.features import _lag, _roll
from ..model.rules import COST
from ..screen import exam, fields
from ..screen.exam import Cube
from ..surge import model as surge_model
from ..surge.cases import grid
from . import timeline, universe
from .config import Plan

RATES = ("US2Y", "US10Y", "US10Y_REAL", "KTB3Y", "KTB10Y")
MACRO_DAYS = 20
OTHER = "업종 미상"

# 급등 등급. 다음 거래일 시가에 산 값과 그 뒤의 장중 고가를 견준다. 급락은 저가로 본다. 결과를 보기 전에 정해 두고 바꾸지 않는다
LEVELS = {"L1": ("1거래일 5%", 1, 0.05), "L2": ("3거래일 7%", 3, 0.07), "L3": ("5거래일 10%", 5, 0.10), "L4": ("10거래일 15%", 10, 0.15),
          "L5": ("20거래일 20%", 20, 0.20), "D5": ("급락 5거래일 7%", 5, -0.07)}

# 정보를 더하고 빼는 열 가지. 앞의 일곱은 차례로 쌓인다
GROUPS = {"주가": "시세", "거래량": "거래", "수급": "수급", "재무": "재무", "공시": "공시"}
RELATED = ("rel_group_20", "group_5")
BAD_NEWS = ("RIGHTS", "CB", "OWNER")
STEPS = (("C01", "주가", ("주가",)), ("C02", "거래량 추가", ("주가", "거래량")), ("C03", "수급 추가", ("주가", "거래량", "수급")),
         ("C04", "재무 추가", ("주가", "거래량", "수급", "재무")), ("C05", "거시 추가", ("주가", "거래량", "수급", "재무", "거시")),
         ("C06", "공시 추가", ("주가", "거래량", "수급", "재무", "거시", "공시")), ("C07", "산업 관계 추가", ("주가", "거래량", "수급", "재무", "거시", "공시", "산업")),
         ("C08", "전체", None), ("C09", "전체 − 금리", "금리"), ("C10", "전체 − 공시", "공시"))


def kind_of(name: str) -> str:
    """입력 하나가 어느 갈래인지"""
    if name.startswith("x:"):
        return "금리" if name[2:] in RATES else "거시"
    if name in RELATED:
        return "산업"
    if name in fields.FIELD:
        return next((k for k, g in GROUPS.items() if fields.FIELD[name].group == g), "규모·시장")
    return "규모·시장"


def label(name: str) -> str:
    return f"{cat.DRIVER[name[2:]].name} {MACRO_DAYS}일 변화" if name.startswith("x:") else surge_model.label(name)


def columns(names: list[str], rule) -> list[int]:
    """변수 제거 실험 하나가 쓰는 칸. 거시에는 금리도 들어 있다."""
    if rule is None:
        return list(range(len(names)))
    if isinstance(rule, str):
        return [i for i, n in enumerate(names) if kind_of(n) != rule]
    return [i for i, n in enumerate(names) if (("거시" if kind_of(n) == "금리" else kind_of(n)) in rule)]


@dataclass
class World:
    """실험에 쓰는 날의 적격 종목 행. 날짜 순서로 놓여 있다."""
    c: Cube                            # 행만 골라낸 묶음. 가격은 모든 날이 그대로 있다
    names: list[str]
    X: np.ndarray
    tier: np.ndarray                   # 0 대형, 1 중형, 2 소형
    group: np.ndarray                  # 업종 이름
    vol: np.ndarray
    macro: dict[str, np.ndarray]
    ret: dict[int, np.ndarray] = field(default_factory=dict)     # 기간 → 다음 시가에 사서 마지막 날 종가에 판 수익률
    level: dict[str, np.ndarray] = field(default_factory=dict)
    news: dict[str, np.ndarray] = field(default_factory=dict)    # 예측한 뒤의 공시. 실패를 되짚을 때만 쓴다

    @property
    def t(self) -> np.ndarray:
        return self.c.parts["t"]

    @property
    def col(self) -> np.ndarray:
        return self.c.parts["col"]

    def rows(self, days: np.ndarray) -> np.ndarray:
        return np.flatnonzero(np.isin(self.t, days))

    def up(self, h: int) -> np.ndarray:
        """비용을 빼고도 벌었으면 1. 아직 모르거나 살 수 없던 것은 빈 값"""
        r = self.ret[h]
        return np.where(np.isfinite(r), r > COST, np.nan).astype(np.float32)


def market_rows(c: Cube, market: str) -> np.ndarray:
    return np.ones(len(c.parts["t"]), dtype=bool) if market == "ALL" else c.parts["f:market"] == (market == "KOSDAQ")


def plan_time(c: Cube, plan: Plan, after: int | None = None) -> timeline.Timeline:
    """after: 이날 뒤의 시점만. 새 자료로 확인할 때 쓴다."""
    t = c.parts["t"][market_rows(c, plan.market)]
    if not len(t):
        raise ValueError("대상 종목이 없습니다")
    longest = max([*plan.horizons, *(LEVELS[k][1] for k in LEVELS if plan.surge)])
    if after is None:
        return timeline.build(c.T, int(t[0]), plan.rounds, plan.step, plan.train_years, plan.retrain, longest)
    n = (c.T - 1 - longest - after - 1) // plan.step + 1
    if n < 1:
        raise ValueError("새로 쌓인 거래일이 없습니다")
    return timeline.build(c.T, int(t[0]), n, plan.step, plan.train_years, plan.retrain, longest)


def only(c: Cube, keep: np.ndarray) -> Cube:
    return Cube(c.info, {k: v[keep] if k in ("t", "col") or k.startswith("f:") else v for k, v in c.parts.items()})


def macro_levels(macro: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """시장 요소마다 최근 20거래일의 변화를 지난 1년의 흔들림으로 나눈 값"""
    out = {}
    for k, v in macro.items():
        if np.isfinite(v).sum() < 250:
            continue
        s = _roll(np.nan_to_num(v)[:, None], MACRO_DAYS, "sum")
        with np.errstate(invalid="ignore", divide="ignore"):
            z = s / _roll(s, 250, "std", 60)
        out[f"x:{k}"] = np.clip(np.where(np.isfinite(z), z, np.nan), -5, 5)[:, 0].astype(np.float32)
    return out


def inputs(c: Cube, macro: dict[str, np.ndarray]) -> tuple[list[str], np.ndarray]:
    names, X = surge_model.inputs(c)
    extra = macro_levels(macro)
    return [*names, *extra], np.column_stack([X, *(v[c.parts["t"]] for v in extra.values())]).astype(np.float32)


def build(c: Cube, macro: dict[str, np.ndarray], plan: Plan, time: timeline.Timeline) -> World:
    """학습하는 날과 예측하는 날의 행만 남긴다."""
    days = np.union1d(time.train_days(plan.thin, plan.horizons), time.points)
    small = only(c, market_rows(c, plan.market) & np.isin(c.parts["t"], days))
    p, (names, X) = small.parts, inputs(small, macro)
    groups = np.array([*c.info["options"]["group"], OTHER], dtype=object)
    g = p.get("f:group", np.full(len(p["t"]), np.nan))
    w = World(small, names, X, universe.tiers(p["t"], p["f:mcap"]), groups[np.where(np.isfinite(g), g, len(groups) - 1).astype(int)], p["f:vol_20"], macro)
    buy = exam._bought(p, p["t"], p["col"])
    for h in plan.horizons:
        w.ret[h] = exam._return(p, p["t"], p["col"], h, buy).astype(np.float32)
    if plan.surge:
        w.level = levels(small, buy)
    w.news = {e: grid(c, c.parts[f"f:ev_{e}"]) for e in BAD_NEWS if f"f:ev_{e}" in c.parts}
    return w


def levels(c: Cube, buy: np.ndarray) -> dict[str, np.ndarray]:
    """등급마다 산 뒤 h거래일 안에 고가(급락은 저가)가 문턱에 닿았으면 1"""
    t, col = c.parts["t"], c.parts["col"]
    top, low = np.full(len(t), -np.inf), np.full(len(t), np.inf)
    ends, out = {h: [k for k, (_, x, _) in LEVELS.items() if x == h] for _, h, _ in LEVELS.values()}, {}
    for d in range(1, max(ends) + 1):
        at = np.minimum(t + d, c.T - 1)
        top, low = np.maximum(top, c.parts["high"][at, col] / buy - 1), np.minimum(low, c.parts["low"][at, col] / buy - 1)
        for k in ends.get(d, ()):
            move = LEVELS[k][2]
            hit = top >= move - 1e-6 if move > 0 else low <= move + 1e-6
            out[k] = np.where(np.isfinite(buy) & (t + d < c.T), hit, np.nan).astype(np.float32)
    return out


# ───────────── 시장 상황 ─────────────
PHASES = ("급락장", "장기 하락장", "강한 상승장", "완만한 상승장", "완만한 하락장", "횡보장")
SPECIAL = ("금리 상승기", "금리 하락기", "환율 급등기", "변동성 확대기", "테마주 장세")


def phases(c: Cube, macro: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """그날 저녁에 알 수 있던 값으로만 나눈 시장 상황. 앞의 여섯은 하루에 하나씩이고 뒤의 다섯은 겹칠 수 있다."""
    k = pd.Series(c.parts["kospi"])
    r20, r60, r120 = (k.pct_change(n).to_numpy() for n in (20, 60, 120))
    rules = [r20 <= -0.08, r120 <= -0.10, r60 >= 0.10, r60 >= 0.03, r60 <= -0.03, np.abs(r60) < 0.03]
    out, left = {}, np.isfinite(r120)
    for name, on in zip(PHASES, rules, strict=True):
        out[name] = on & left
        left = left & ~on
    total = lambda x, n: pd.Series(np.nan_to_num(macro[x])).rolling(n).sum().to_numpy()
    if "US10Y" in macro:                  # 국내 금리는 지난 값을 되받지 못할 수 있다. 영향 요소 검증의 금리 상황도 이 값으로 나눈다
        rate = total("US10Y", 60)
        out |= {"금리 상승기": rate >= 0.25, "금리 하락기": rate <= -0.25}
    if "USDKRW" in macro:
        out["환율 급등기"] = total("USDKRW", 20) >= np.log(1.03)
    high = lambda s: (s > s.rolling(250, min_periods=120).quantile(0.8)).to_numpy()
    out["변동성 확대기"] = high(k.pct_change().rolling(20).std())
    close = c.parts["close"]
    with np.errstate(invalid="ignore", divide="ignore"):
        jump = np.where(np.isfinite(close) & np.isfinite(_lag(close)), close / _lag(close) - 1 >= 0.15, np.nan)
    known = np.isfinite(jump).sum(axis=1)
    out["테마주 장세"] = high(pd.Series(np.nansum(jump, axis=1) / np.maximum(known, 1)).rolling(20).mean())
    return out


PHASE_HOW = {"급락장": "코스피 20일 −8% 이하", "장기 하락장": "코스피 120일 −10% 이하", "강한 상승장": "코스피 60일 +10% 이상", "완만한 상승장": "코스피 60일 +3~10%",
             "완만한 하락장": "코스피 60일 −3% 이하", "횡보장": "코스피 60일 ±3% 이내", "금리 상승기": "미국 국채 10년 60일 +0.25%p 이상", "금리 하락기": "미국 국채 10년 60일 −0.25%p 이하",
             "환율 급등기": "원·달러 20일 +3% 이상", "변동성 확대기": "코스피 20일 변동성이 지난 1년의 상위 20%", "테마주 장세": "하루 15% 이상 오른 종목의 비율이 지난 1년의 상위 20%"}
