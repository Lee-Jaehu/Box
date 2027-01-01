"""같은 진입 기록에 파는 방법만 바꿔 견준다. 파는 방법은 결과를 보기 전에 정한 일곱 가지뿐이다.

파는 판정은 종가로 하고 다음 거래일 시가에 판다. 하루 안에서 목표와 손절 가운데 어느 쪽에 먼저 닿았는지는 일봉으로 알 수 없어서다.
"""

import numpy as np

from ..model.features import _roll
from ..model.rules import COST, STOP_ATR
from ..screen import exam
from ..screen.exam import Cube
from .cases import LONG

ENTRY_GAP = 0.03               # 시가가 전일 종가에서 이만큼 넘게 벗어나면 들어가지 않는다
EXITS = {"H5": "5거래일 보유", "H1": "1거래일 보유", "H20": "20거래일 보유", "GOAL": "10% 목표, 5% 손절", "TRAIL": "최고 종가 대비 7% 하락",
         "MA5": "5일 평균 이탈", "ATR": "매입가 − 2×ATR 이탈"}
BASE = "H5"
LEVEL = 0.05 / (len(EXITS) - 1)


def enter(c: Cube, t: np.ndarray, col: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(산 가격, 상태). 상태: 0 들어감, 1 아직 다음 거래일 전, 2 거래가 없거나 최대 상승폭으로 시작, 3 시가가 3% 넘게 벗어남"""
    buy = exam._bought(c.parts, t, col)
    gap = np.abs(buy / c.parts["close"][t, col] - 1)
    state = np.where(t + 1 >= c.T, 1, np.where(np.isnan(buy), 2, np.where(gap > ENTRY_GAP + 1e-6, 3, 0)))
    return np.where(state == 0, buy, np.nan), state


def sell(c: Cube, t: np.ndarray, col: np.ndarray, buy: np.ndarray, atr: np.ndarray) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """파는 방법 → (비용 전 수익률, 보유 거래일). atr은 고른 날의 하루 변동폭 비율. 20거래일이 지나지 않은 것은 빈 값"""
    n, done = len(t), t + LONG < c.T
    at = np.minimum(t[:, None] + np.arange(1, LONG + 1), c.T - 1)
    close = c.parts["close"][at, col[:, None]].astype(float)
    opens = c.parts["open"][at, col[:, None]].astype(float)
    opens = np.where(np.isnan(opens), close, opens)                  # 거래가 멈춘 날은 마지막 종가로 친다
    mean5 = _roll(c.parts["close"].astype(float), 5, "mean")[at, col[:, None]]
    r = close / buy[:, None] - 1
    quit_ = {"GOAL": (r >= 0.10) | (r <= -0.05), "TRAIL": close <= np.maximum.accumulate(np.maximum(close, buy[:, None]), axis=1) * 0.93,
             "MA5": close < mean5, "ATR": close < (buy - STOP_ATR * atr * c.parts["close"][t, col])[:, None]}
    out = {}
    for k in EXITS:
        if k[0] == "H":
            h = int(k[1:])
            got, held = np.where(t + h < c.T, r[:, h - 1], np.nan), np.full(n, h)
        else:
            q = quit_[k][:, :-1]                                     # 마지막 날에는 그날 종가로 판다
            d = np.where(q.any(axis=1), q.argmax(axis=1), LONG - 1)
            last = d == LONG - 1
            price = np.where(last, close[:, -1], opens[np.arange(n), np.minimum(d + 1, LONG - 1)])
            got, held = np.where(done, price / buy - 1, np.nan), d + 1
        out[k] = got, held
    return out


def compare(c: Cube, t: np.ndarray, col: np.ndarray, atr: np.ndarray) -> dict:
    """모든 방법을 20거래일이 지난 같은 진입에서 잰다. 방법마다 진입이 다르면 견줄 수 없다."""
    buy, state = enter(c, t, col)
    keep = (state == 0) & (t + LONG < c.T)
    t, col, buy, atr = t[keep], col[keep], buy[keep], atr[keep]
    out = {"n": len(t), "skipped": int((state >= 2).sum()), "rows": []}
    if len(t) < exam.LEAST:
        return out
    got = sell(c, t, col, buy, atr)
    base = got[BASE][0]
    for k, (r, held) in got.items():
        y = r - c.parts["u:path"][held, t]
        judged = exam.judge(y, t, LONG) or (None, None)
        diff = exam.judge(r - base, t, LONG) if k != BASE else None
        out["rows"].append({"id": k, "name": EXITS[k], "net": r.mean() - COST, "b": y.mean(), "se": judged[0], "p": judged[1], "win": (r > COST).mean(),
                            "hold": held.mean(), "bad": np.quantile(r, 0.05) - COST, "diff": (r - base).mean(), "diff_se": diff and diff[0], "diff_p": diff and diff[1]})
    return out


def range_of(c: Cube, t: np.ndarray, col: np.ndarray, buy: np.ndarray, h: int = 5) -> tuple[np.ndarray, np.ndarray]:
    """보유하는 동안 가장 좋았던 순간과 가장 나빴던 순간(장중 기준). 아직 끝나지 않았으면 지금까지의 것"""
    at = t[:, None] + np.arange(1, h + 1)
    ok = at < c.T
    at = np.minimum(at, c.T - 1)
    hi, lo = (np.where(ok, c.parts[k][at, col[:, None]], np.nan) for k in ("high", "low"))
    with np.errstate(all="ignore"):
        return np.maximum(np.fmax.reduce(hi, axis=1) / buy - 1, 0), np.minimum(np.fmin.reduce(lo, axis=1) / buy - 1, 0)
