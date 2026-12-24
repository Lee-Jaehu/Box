"""정답과 구간 나누기."""

import hashlib
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from .features import Rows
from .panel import Panel, _ffill
from .rules import COST, HORIZON, MAX_HOLD

FIT_MONTHS, STOP_MONTHS, CALIB_MONTHS = 30, 3, 3


@dataclass(frozen=True)
class Labels:
    ret: np.ndarray        # D 시가에 사서 5거래일째 종가에 판 수익률. 정답이 아직 없거나 D에 거래가 없으면 빈 값
    y: np.ndarray          # 비용 0.43%를 넘겼으면 1
    path: np.ndarray       # (행 × 5) 전일 종가 대비 1~5거래일째 종가. 가격 범위의 정답
    stopped: np.ndarray    # 5거래일째 전에 시세가 끊긴 행


def labels(p: Panel, r: Rows) -> Labels:
    close = p.f["close"] / p.f["cum"]
    held = _ffill(close)                       # 시세가 끊기면 마지막 종가
    T = len(p.days)
    pad = np.full((HORIZON, close.shape[1]), np.nan)
    opens = np.vstack([p.f["open"] / p.f["cum"], pad])[r.t + 1, r.col]
    held_, seen = np.vstack([held, pad]), np.vstack([~np.isnan(close), pad > 0])
    ahead = np.stack([held_[np.minimum(r.t + h, T), r.col] for h in range(1, HORIZON + 1)], axis=1)
    path = ahead / close[r.t, r.col][:, None] - 1
    ret = ahead[:, -1] / opens - 1
    done = r.t + HORIZON < T
    return Labels(ret, np.where(np.isnan(ret), np.nan, (ret > COST).astype(float)), path,
                  done & ~seen[np.minimum(r.t + HORIZON, T), r.col])


# ───────────── 구간 ─────────────
@dataclass(frozen=True)
class Fold:
    """모두 D의 번호 [시작, 끝]. 양 끝을 포함한다."""
    name: str
    fit: tuple[int, int]
    stop: tuple[int, int]
    calib: tuple[int, int]
    use: tuple[int, int]

    def pick(self, r: Rows, part: str) -> np.ndarray:
        a, b = getattr(self, part)
        return np.flatnonzero((r.t + 1 >= a) & (r.t + 1 <= b))


def half(year: int, second: bool) -> tuple[str, date, date]:
    return (f"{year}H{2 if second else 1}", date(year, 7 if second else 1, 1),
            date(year, 12, 31) if second else date(year, 6, 30))


def halves(start: str, end: str) -> list[tuple[str, date, date]]:
    out = [half(y, s) for y in range(int(start[:4]), int(end[:4]) + 1) for s in (False, True)]
    names = [h[0] for h in out]
    return out[names.index(start):names.index(end) + 1]


def fold(days: pd.DatetimeIndex, name: str, start: date, end: date) -> Fold:
    """쓰는 기간의 첫 거래일에서 거꾸로 자른다. 안쪽은 5거래일, 쓰는 기간 앞은 20거래일을 비운다."""
    def back(last: int, months: int) -> int:
        return int(days.searchsorted(days[last] - pd.DateOffset(months=months), side="right"))

    first = int(days.searchsorted(pd.Timestamp(start)))
    last = int(days.searchsorted(pd.Timestamp(end), side="right")) - 1
    calib_end = first - 1 - MAX_HOLD
    calib_start = back(calib_end, CALIB_MONTHS)
    stop_end = calib_start - 1 - HORIZON
    stop_start = back(stop_end, STOP_MONTHS)
    fit_end = stop_start - 1 - HORIZON
    if fit_end < 250:
        raise ValueError(f"{name}: 학습할 기간이 1년도 안 됩니다")
    return Fold(name, (back(fit_end, FIT_MONTHS), fit_end), (stop_start, stop_end), (calib_start, calib_end),
                (first, last))


def day_weights(t: np.ndarray) -> np.ndarray:
    """하루의 합이 같고 전체 평균이 1인 가중치"""
    if not len(t):
        return np.empty(0)
    _, where, n = np.unique(t, return_inverse=True, return_counts=True)
    return len(t) / len(n) / n[where]


def data_hash(p: Panel, r: Rows, lab: Labels) -> str:
    h = hashlib.sha256()
    for a in (p.days.to_numpy().astype("datetime64[D]").astype(np.int64), r.t, r.col, r.X, r.vol, lab.ret, lab.path):
        h.update(np.ascontiguousarray(a).tobytes())
    h.update("\n".join(p.symbols).encode())
    return h.hexdigest()
