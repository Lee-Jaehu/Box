"""주문이 그날 그 값에 될 수 있었는지. 매매 전략의 규칙도 여기에 고정한다.

일봉만 있어 하루 안의 순서를 모른다. 같은 날 목표가와 손절가에 모두 닿았으면 손절이 먼저였다고 본다.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..model.features import _roll
from ..model.panel import Panel, _ffill, gone
from ..model.rules import MarketRules
from ..screen.exam import Cube

WAIT = 5                       # 조건을 기다리는 거래일
LONGEST = 60                   # 끝나는 날이 없는 전략도 이만큼이면 판다
TARGET, STOP = 0.10, 0.05
SURGE_VOLUME, TRAIL = 2.0, 2.0 # 거래량 배수, 추적 손절의 ATR 배수


@dataclass(frozen=True)
class Strategy:
    code: str
    name: str
    how: str
    entry: str = "open"        # open 다음 날 시가, limit 전일 종가에 지정가, volume 거래량 확인, break 전고점 돌파
    hold: int = LONGEST        # 이 거래일째에 판다
    at_close: bool = False     # 끝나는 날의 종가에 파는지. 아니면 다음 날 시가
    bracket: bool = False      # 목표가와 손절가
    ma: bool = False           # 20일 평균 아래로 내려가면 판다
    trail: bool = False
    rebalance: int = 0         # 0이 아니면 이 수만큼 들고 시점마다 비중을 맞춘다


STRATEGIES = (
    Strategy("A", "5일 보유", "다음 거래일 시가 매수, 5거래일째 종가 매도", hold=5, at_close=True),
    Strategy("B", "10일 보유", "다음 거래일 시가 매수, 10거래일째 종가 매도", hold=10, at_close=True),
    Strategy("C", "지정가와 목표가", f"전일 종가에 지정가 매수, +{TARGET:.0%} 목표가 또는 −{STOP:.0%} 손절가 매도, 최대 20거래일", "limit", hold=20, bracket=True),
    Strategy("D", "거래량 확인", f"{WAIT}거래일 안에 거래량이 20일 평균의 {SURGE_VOLUME:g}배로 늘며 오르면 다음 날 매수, 20일 평균 아래로 마감하면 매도", "volume", ma=True),
    Strategy("E", "전고점 돌파", f"{WAIT}거래일 안에 20일 최고가를 넘어 마감하면 다음 날 매수, 최고 종가에서 ATR의 {TRAIL:g}배 내려오면 매도", "break", trail=True),
    Strategy("F", "상위 5종목 교체", "시점마다 상위 5종목을 같은 비중으로 보유, 빠진 종목 매도", rebalance=5),
)
CODE = {s.code: s for s in STRATEGIES}


@dataclass(frozen=True)
class Prices:
    """원가격과 그날의 규칙. 정수 주로 사고팔므로 수정하지 않은 가격을 쓴다."""
    days: list
    symbols: list[str]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray          # 시세가 끊긴 날은 빈 값
    held: np.ndarray           # 마지막 종가
    base: np.ndarray           # 그날의 기준가
    factor: np.ndarray         # 권리락이 있으면 1이 아니다
    volume: np.ndarray
    adv: np.ndarray            # 20일 평균 거래대금
    kosdaq: np.ndarray
    kospi: np.ndarray
    kospi_open: np.ndarray
    gone: np.ndarray           # 그날 저녁에 상장폐지로 알 수 있었는지
    dividends: dict[int, list[tuple[int, float, int]]] = field(default_factory=dict)   # 배당락일 → (종목, 한 주에 주는 돈, 받는 날)
    ma20: np.ndarray = None
    high20: np.ndarray = None
    vol20: np.ndarray = None
    atr: np.ndarray = None


def _finish(days, symbols, f: dict, kospi, kospi_open, dividends, away=None) -> Prices:
    """추세를 볼 때는 권리락을 고친 값으로 평균을 낸 뒤 그날의 원가격으로 되돌린다."""
    cum = _ffill(f["cum"])             # 시세가 끊긴 날에도 마지막 종가를 원가격으로 읽을 수 있게 잇는다
    close = f["close"] / cum
    prev = _ffill(close)
    before = np.vstack([np.full((1, close.shape[1]), np.nan), prev[:-1]])
    high, low = f["high"] / cum, f["low"] / cum
    with np.errstate(invalid="ignore"):
        true = np.fmax(high - low, np.fmax(np.abs(high - before), np.abs(low - before)))
    top = np.vstack([np.full((1, close.shape[1]), np.nan), _roll(high, 20, "max", 10)[:-1]])
    vol = np.vstack([np.full((1, close.shape[1]), np.nan), _roll(f["volume"] * cum, 20, "mean", 10)[:-1]])
    return Prices(days, symbols, f["open"], f["high"], f["low"], f["close"], prev * cum, f["base"], f["factor"], f["volume"],
                  _roll(np.nan_to_num(f["value"]), 20, "mean", 1), f["kosdaq"], kospi, kospi_open, gone(np.isfinite(f["close"])) if away is None else away, dividends or {},
                  _roll(close, 20, "mean", 10) * cum, top * cum, vol / cum, _roll(true, 20, "mean", 5) * cum)


def of_panel(p: Panel, kospi_open: np.ndarray, dividends=None) -> Prices:
    f = {k: p.f[k] for k in ("open", "high", "low", "close", "base", "factor", "cum", "volume", "value", "kosdaq")}
    f = f | {k: np.where(p.f["open"] > 0, p.f[k], np.nan) for k in ("open", "high", "low")}
    return _finish([d.date() for d in p.days], list(map(str, p.symbols)), f, p.index["KOSPI"], kospi_open, dividends, p.gone)


def of_cube(c: Cube) -> Prices:
    """조건 묶음만 있을 때. 수정가격을 원가격처럼 쓰므로 권리락과 배당은 없는 것으로 친다. 예시 자료에 쓴다."""
    p, one = c.parts, np.ones(c.parts["close"].shape)
    close = p["close"].astype(float)
    base = np.vstack([close[:1], close[:-1]])
    kosdaq = np.zeros(close.shape[1])
    kosdaq[p["col"]] = p["f:market"]
    value = np.full(close.shape, np.nan)
    value[p["t"], p["col"]] = p["f:adv20"]
    value = pd.DataFrame(value).ffill().bfill().fillna(1e9).to_numpy()
    f = {"open": p["open"].astype(float), "high": p["high"].astype(float), "low": p["low"].astype(float), "close": np.where(np.isfinite(p["open"]), close, np.nan), "base": base,
         "factor": one, "cum": one, "volume": value / close, "value": value, "kosdaq": np.broadcast_to(kosdaq, close.shape)}
    if "f:value_surge" in p:                           # 그날의 거래대금 배수를 되살려 거래량이 는 날을 알아본다
        times = np.ones(close.shape)
        times[p["t"], p["col"]] = np.nan_to_num(p["f:value_surge"], nan=1.0)
        f["volume"] = f["volume"] * times
    return _finish([pd.Timestamp(d).date() for d in c.info["days"]], c.info["symbols"], f, p["kospi"], p["kospi_open"], None)


class Market:
    """하루의 체결 규칙"""

    def __init__(self, p: Prices, rules: MarketRules, slip: float):
        self.p, self.rules, self.times = p, rules, slip
        self.names = np.where(np.nan_to_num(p.kosdaq) > 0, "KOSDAQ", "KOSPI")
        self._limits: dict[tuple[int, int], tuple[float, float]] = {}

    def limits(self, D: int, i: int) -> tuple[float, float]:
        if (D, i) not in self._limits:
            base = self.p.base[D, i]
            self._limits[D, i] = self.rules.limits(base, self.p.days[D], self.names[D, i]) if np.isfinite(base) and base > 0 else (0.0, np.inf)
        return self._limits[D, i]

    def slip(self, D: int, i: int, price: float) -> float:
        return self.rules.slip(price, self.p.days[D], self.names[D, i], self.times)

    def tax(self, D: int) -> float:
        return self.rules.tax(self.p.days[D])

    def no_buy(self, D: int, i: int) -> str | None:
        """시가에 살 수 없는 까닭"""
        price = self.p.open[D, i]
        if not np.isfinite(price):
            return "거래정지"
        if abs(self.p.factor[D, i] - 1) > 1e-6:
            return "권리락"
        return "상한가 시작" if price >= self.limits(D, i)[1] else None

    def can_sell(self, D: int, i: int, price: float) -> bool:
        return bool(np.isfinite(price)) and price > self.limits(D, i)[0]
