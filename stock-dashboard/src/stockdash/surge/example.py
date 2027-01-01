"""지어낸 하루의 1분 값. 예시 화면과 시험에 쓴다."""

from datetime import datetime, timedelta

import numpy as np

from .spot import Basis


def basis(rng, n: int) -> Basis:
    vol = rng.uniform(0.015, 0.045, n)
    return Basis([f"{i:05}0" for i in range(1, n + 1)], [f"가상 {i}" for i in range(1, n + 1)], 2e9 * np.exp(rng.gamma(2, 0.8, n)), vol,
                 1 + np.abs(rng.normal(0, 2.2, n)) * vol, (np.arange(n) % 2).astype(float))


def day(rng, b: Basis, open_at: datetime, close_at: datetime, base: np.ndarray | None = None, close: np.ndarray | None = None, value: np.ndarray | None = None,
        burst: dict[int, tuple[int, float, float]] | None = None, lift: float = 0.0) -> tuple[list[datetime], dict[str, np.ndarray]]:
    """개장 1분 뒤부터 마감 1분 뒤까지의 값. close와 value를 주면 그 종가와 하루 거래대금에서 끝난다.

    거래가 몰리는 종목은 그때 가격도 크게 흔들리지만 방향은 없다. lift를 주면 거래가 몰린 뒤 하루에 그만큼 오르게 심는다.
    burst: 종목 자리 → (몰리기 시작하는 분, 몇 배, 그 뒤 마감까지 오르는 폭)
    """
    n, T = len(b.symbols), int((close_at - open_at).total_seconds() // 60) + 1
    x = np.linspace(0, 1, T)
    busy = 1.9 * np.exp(-x / 0.08) + 0.55 + 0.7 * np.exp(-(1 - x) / 0.1)          # 장 초반과 마감에 몰린다
    many = np.exp(rng.normal(0, 0.45, n)) * np.exp(rng.normal(0, 0.8, (T, n)) - 0.32)
    start, size, up = np.full(n, T), np.ones(n), np.zeros(n)
    for i in np.flatnonzero(rng.random(n) < 0.06):                                  # 하루에 스무 종목 가운데 하나쯤
        start[i], size[i], up[i] = rng.integers(0, T), np.exp(rng.uniform(1.5, 3.3)), lift
    for i, (k, times, rise) in (burst or {}).items():
        start[i], size[i], up[i] = k, times, rise
    on = np.arange(T)[:, None] >= start
    heat = np.where(on, 1 + (size - 1) * np.exp(-np.maximum(np.arange(T)[:, None] - start, 0) / 45), 1.0)
    flow = busy[:, None] * many * heat
    size_of = b.vol * np.sqrt(busy / busy.sum())[:, None] * heat**0.35
    # 수익률을 고르게 흔들고 로그로 바꾼다. 로그를 고르게 흔들면 평균 가격이 저절로 올라, 없는 성과가 생긴다
    own = np.clip(rng.standard_t(4, (T, n)) / np.sqrt(2) * size_of, -0.2, 0.2)
    market = np.clip(rng.standard_t(4, (T, 1)) / np.sqrt(2) * 0.008 * np.sqrt(busy / busy.sum())[:, None], -0.05, 0.05)
    step = np.log1p(own) + np.log1p(market)
    step += np.where(on, up / np.maximum(T - start, 1), 0)
    path = np.cumsum(step, axis=0)
    base = np.round(np.exp(rng.uniform(8, 12, n))) if base is None else base
    if close is not None:
        path += (np.log(close / base) - path[-1]) * (np.arange(1, T + 1) / T)[:, None]
    price = np.round(base * np.exp(np.clip(path, np.log(0.7), np.log(1.3))))
    total = np.cumsum(flow, axis=0) / (busy.sum() if value is None else flow.sum(axis=0)) * (b.adv if value is None else value)
    q = {"price": price, "base": np.broadcast_to(base, price.shape), "high": np.maximum.accumulate(price), "low": np.minimum.accumulate(price), "value": total}
    return [open_at + timedelta(minutes=k + 1, seconds=8) for k in range(T)], q
