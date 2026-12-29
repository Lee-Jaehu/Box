"""가상 계좌의 하루 손익을 다시 뽑아 앞으로 1년의 범위를 본다.

예측력이 있다는 증거가 아니다. 이미 나온 성적이 앞으로도 비슷하다고 칠 때, 운과 비용에 따라 얼마나 다르게 끝날 수 있는지를 볼 뿐이다.
하루씩 따로 뽑으면 폭락이 며칠씩 이어지는 성질이 사라지므로 연속 20거래일을 한 묶음으로 뽑는다.
"""

import numpy as np

from ..model.judge import YEAR
from .evaluation import num
from .portfolio import WEIGHT, Result, run

BLOCK = 20
FAILS = 5                      # 체결 실패를 다르게 넣어 보는 횟수
DEEP = -0.20
SCENES = (("base", "기본", "연속 20거래일을 묶음으로 다시 뽑음"), ("cost", "체결 오차 확대", "경로마다 1~3배의 체결 오차"), ("delay", "주문 하루 지연", "매수를 한 거래일 늦게"),
          ("miss", "일부 체결 실패", "매수 주문의 20%가 체결되지 않음"), ("wild", "변동성 확대", "하루 손익의 흔들림 1.5배"), ("streak", "연속 손실", "손실이 난 묶음을 두 배로 뽑음"),
          ("small", "비중 절반", f"한 종목 {WEIGHT / 2:.0%}"), ("large", "투자금 10배", "거래대금 한도와 정수 주의 영향"))


def draw(rng: np.random.Generator, series: list[np.ndarray], paths: int, bad: float = 1.0) -> np.ndarray:
    """경로 × 거래일. 줄이 여럿이면 경로마다 하나를 고른다. bad는 손실 묶음을 뽑는 무게"""
    n, count = len(series[0]), YEAR // BLOCK + 1
    which = rng.integers(0, len(series), paths)
    if bad == 1.0:
        start = rng.integers(0, n, (paths, count))
    else:
        ring = np.r_[series[0], series[0][:BLOCK]]
        total = np.convolve(ring, np.ones(BLOCK), "valid")[:n]
        weight = np.where(total < 0, bad, 1.0)
        start = rng.choice(n, (paths, count), p=weight / weight.sum())
    at = (start[:, :, None] + np.arange(BLOCK)).reshape(paths, -1)[:, :YEAR] % n
    return np.stack(series)[which[:, None], at], at


def measure(x: np.ndarray) -> dict:
    line = np.cumprod(1 + np.maximum(x, -0.99), axis=1)
    peak = np.maximum(np.maximum.accumulate(line, axis=1), 1)
    end, deep = line[:, -1] - 1, (line / peak - 1).min(axis=1)
    lost = np.zeros(len(x), dtype=int)
    longest = lost.copy()
    for d in range(x.shape[1]):
        lost = np.where(x[:, d] < 0, lost + 1, 0)
        longest = np.maximum(longest, lost)
    q = lambda v, *at: [num(a) for a in np.quantile(v, at)]
    low, mid, high = q(end, 0.05, 0.5, 0.95)
    return {"low": low, "mid": mid, "high": high, "lose": num((end < 0).mean()), "mdd": num(np.median(deep)), "mdd_bad": num(np.quantile(deep, 0.05)),
            "deep": num((deep <= DEEP).mean()), "streak": num(np.quantile(longest, 0.95)), "hist": np.histogram(np.clip(end, -0.6, 1.2), np.linspace(-0.6, 1.2, 37))[0].tolist()}


def simulate(market, strategy, ranked: dict, span: tuple[int, int], plan, first: Result, tell=lambda _: None) -> dict:
    """전략 하나를 여덟 가지로 흔들어 본다. 체결이 달라지는 것은 계좌를 처음부터 다시 돌린다."""
    rng = np.random.default_rng([plan.seed, 2])
    again = lambda **kw: run(market, strategy, ranked, span, kw.pop("capital", plan.capital), plan.step, **kw).returns
    series = {"base": [first.returns], "delay": [again(delay=1)], "miss": [again(miss=0.2, seed=s) for s in range(FAILS)], "small": [again(weight=WEIGHT / 2)],
              "large": [again(capital=plan.capital * 10)]}
    out = []
    for code, name, how in SCENES:
        x, at = draw(rng, series.get(code, series["base"]), plan.paths, 2.0 if code == "streak" else 1.0)
        if code == "cost":                              # 실제로 낸 체결 오차를 되짚어 배수만큼 더 뺀다. 한쪽에 0.1%로 친다
            x = x - first.turnover[at] * 0.001 * market.times * (rng.uniform(1, 3, (len(x), 1)) - 1)
        elif code == "wild":
            mean = first.returns.mean()
            x = mean + (x - mean) * 1.5
        out.append({"code": code, "name": name, "how": how, **measure(x)})
        tell(code)
    return {"strategy": strategy.code, "paths": plan.paths, "days": YEAR, "scenes": out, "edges": [round(float(v), 3) for v in np.linspace(-0.6, 1.2, 37)]}
