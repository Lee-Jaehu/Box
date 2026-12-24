"""거래 규칙과 매매 판단. 백테스트, 관찰, 실전이 같은 decide()를 쓴다."""

import math
import tomllib
from dataclasses import dataclass, field
from datetime import date

from ..config import ROOT

COST = 0.0043                  # 왕복 비용. 정답과 기대 수익에 쓰는 고정값
HORIZON = 5                    # 예측하는 거래일 수
MAX_HOLD = 20                  # 20일째 개장 뒤에 판다
STOP_ATR = 2.0                 # 손절 기준가 = 산 가격 − 2 × ATR
FEE = 0.000140527              # 편도 수수료
SLIPPAGE = 0.0010              # 편도. 호가 단위 절반이 더 크면 그것을 쓴다
VALUE_SHARE = 0.001            # 20일 평균 거래대금의 0.1%까지만 산다
RULES_FILE = ROOT / "config" / "market_rules.toml"


@dataclass(frozen=True)
class Stage:
    """단계별 한도(원). 투자 가능 금액 1억 원 기준이다."""
    total: int
    per_symbol: int

    @property
    def slots(self) -> int:
        return self.total // self.per_symbol


STAGES = {"SMALL": Stage(5_000_000, 1_000_000), "AUTO": Stage(20_000_000, 2_000_000)}


# ───────────── 시기별 규칙 ─────────────
class MarketRules:
    def __init__(self, path=RULES_FILE):
        with open(path, "rb") as f:
            raw = tomllib.load(f)
        self._tax = sorted((r["from"], r["rate"]) for r in raw["tax"])
        self._tick = sorted(((r["from"], r) for r in raw["tick"]), key=lambda x: x[0])

    @staticmethod
    def _at(table, day: date):
        found = [v for d, v in table if d <= day]
        if not found:
            raise ValueError(f"{day}의 거래 규칙이 market_rules.toml에 없습니다")
        return found[-1]

    def tax(self, day: date) -> float:
        return self._at(self._tax, day)

    def tick(self, price: float, day: date, market: str) -> int:
        return next(unit for limit, unit in self._at(self._tick, day)[market] if price < limit)

    def floor(self, price: float, day: date, market: str) -> int:
        """호가 단위로 내림. 소수점 오차로 한 단위가 깎이지 않게 아주 조금 더해 준다."""
        unit = self.tick(price, day, market)
        return int(math.floor(price / unit + 1e-9) * unit)

    def limits(self, base: float, day: date, market: str) -> tuple[float, float]:
        """하한가와 상한가. 기준가의 30%를 기준가의 호가 단위로 내린 폭이다."""
        width = self.floor(base * 0.3, day, market)
        unit = self.tick(base, day, market)
        width = width // unit * unit
        return base - width, base + width

    def slip(self, price: float, day: date, market: str, times: float = 1.0) -> float:
        return times * max(SLIPPAGE, self.tick(price, day, market) / 2 / price)


# ───────────── 판단 ─────────────
@dataclass(frozen=True)
class Forecast:
    symbol: str
    exp_net: float             # 비용을 뺀 5거래일 기대 수익
    close: float               # D−1일 종가
    blocked: bool = False      # 거래 제한이나 확인 안 된 권리 변동


@dataclass(frozen=True)
class Holding:
    symbol: str
    close: float
    stop: float
    day_tomorrow: int          # 내일이 며칠째인지. 산 날이 1일째다
    pending: bool = False      # 권리 변동을 아직 확인하지 못함


@dataclass(frozen=True)
class Decision:
    sells: dict[str, list[str]] = field(default_factory=dict)     # 종목 → 이유
    defers: list[str] = field(default_factory=list)
    buys: list[Forecast] = field(default_factory=list)            # 기대가 큰 순서


def decide(forecasts: list[Forecast], holdings: list[Holding], stage: Stage, state: str = "OK") -> Decision:
    """D−1일 저녁의 판정. 팔 종목의 자리는 다음 날부터 쓴다."""
    exp = {f.symbol: f.exp_net for f in forecasts}
    sells, defers = {}, []
    for h in holdings:
        reasons = []
        if h.close < h.stop:
            reasons.append("손절")
        if h.day_tomorrow >= MAX_HOLD:
            reasons.append("최대 보유")
        # 이미 산 종목이므로 매수 비용은 다시 빼지 않는다. 예측이 없는 종목은 이 조건으로 팔지 않는다
        if h.symbol in exp and exp[h.symbol] + COST <= 0:
            reasons.append("신호 꺼짐")
        if h.pending:
            defers.append(h.symbol)   # 권리락을 손실로 착각해 팔지 않는다
        elif reasons:
            sells[h.symbol] = reasons
    if state != "OK":
        return Decision(sells, defers, [])
    held = {h.symbol for h in holdings}
    found = [f for f in forecasts if f.exp_net > 0 and not f.blocked and f.symbol not in held]
    found.sort(key=lambda f: (-f.exp_net, f.symbol))
    return Decision(sells, defers, found[:max(0, stage.slots - len(holdings))])


def entry_cap(f: Forecast, day: date, market: str, rules: MarketRules) -> int:
    """매수 상한 = 전일 종가 × (1 + 기대 ÷ 2), 호가 단위로 내림"""
    return rules.floor(f.close * (1 + f.exp_net / 2), day, market)


def stop_price(fill: float, atr: float) -> float:
    return fill - STOP_ATR * atr
