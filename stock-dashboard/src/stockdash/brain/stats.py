"""검증에 쓰는 통계. 이웃한 날은 서로 닮아 있어서 날짜를 묶음(기본 20거래일)으로 잘라 묶음끼리만 독립이라고 본다."""

from dataclasses import dataclass

import numpy as np
from scipy import stats

BLOCK = 20                     # 묶음의 거래일 수. h거래일 수익률은 h−1일이 겹치므로 2h보다 짧게 자르지 않는다
ALARMS_A_YEAR = 0.05           # 힘이 그대로인데 '약해짐'이 뜨는 일을 요소 하나에 1년 5% 안팎으로 맞춘다
WATCH = 0.6                    # 문턱의 이만큼이면 '지켜보기'


@dataclass(frozen=True)
class Est:
    b: float
    se: float
    n: int
    p: float
    sxx: float = 0.0           # 설명하는 값의 제곱합. 매일 점검에서 하루치 정보의 크기를 잴 때 쓴다

    @property
    def t(self) -> float:
        return self.b / self.se if self.se > 0 else 0.0


NONE = Est(np.nan, np.nan, 0, 1.0)


def block_days(h: int = 0) -> int:
    return max(BLOCK, 2 * h)


def block_of(t: np.ndarray, h: int = 0) -> np.ndarray:
    return np.asarray(t) // block_days(h)


def _est(b: float, u: np.ndarray, g: np.ndarray, sxx: float, n: int) -> Est:
    """u: 관측마다의 '설명하는 값 × 오차'. 묶음 안에서 더한 뒤 묶음끼리 퍼진 정도로 오차를 낸다."""
    _, where = np.unique(g, return_inverse=True)
    s = np.bincount(where, u)
    k = len(s)
    if k < 5 or sxx <= 0:
        return NONE
    se = float(np.sqrt(k / (k - 1) * (s @ s)) / sxx)
    return Est(float(b), se, n, float(2 * stats.t.sf(abs(b) / se, k - 1)) if se > 0 else 1.0, float(sxx))


def mean(y: np.ndarray, g: np.ndarray) -> Est:
    """평균과 그 오차"""
    ok = np.isfinite(y)
    y, g = y[ok], np.asarray(g)[ok]
    return _est(y.mean(), y - y.mean(), g, len(y), len(y)) if len(y) >= 5 else NONE


def clean(y, x, controls) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """상수와 함께 볼 값(시장 수익률 등)의 몫을 y와 x에서 뺀다. (남은 y, 남은 x, 쓴 날)"""
    C = np.column_stack([np.ones(len(y)), *controls])
    ok = np.isfinite(y) & np.isfinite(x) & np.isfinite(C).all(axis=1)
    if ok.sum() < C.shape[1] + 20:
        return np.empty(0), np.empty(0), ok
    q, _ = np.linalg.qr(C[ok])
    return y[ok] - q @ (q.T @ y[ok]), x[ok] - q @ (q.T @ x[ok]), ok


def reg(y, x, controls, g) -> Est:
    """함께 볼 값을 뺀 뒤 x가 1 움직일 때 y가 움직인 크기"""
    yr, xr, ok = clean(y, x, controls)
    sxx = float(xr @ xr)
    if sxx <= 1e-12:
        return NONE
    b = xr @ yr / sxx
    return _est(b, xr * (yr - b * xr), np.asarray(g)[ok], sxx, len(yr))


def bh(p: np.ndarray) -> np.ndarray:
    """거짓 발견 비율(Benjamini-Hochberg). 함께 시험한 것을 모두 넣어야 한다."""
    p = np.asarray(p, dtype=float)
    if not len(p):
        return p
    order = np.argsort(p)
    q = p[order] * len(p) / np.arange(1, len(p) + 1)
    out = np.empty_like(q)
    out[order] = np.minimum(np.minimum.accumulate(q[::-1])[::-1], 1)
    return out


def fading(base: Est, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """날마다의 '힘이 사라졌다'는 증거. 0에서 시작하고, 힘이 그대로면 다시 0으로 돌아온다(Page의 누적합).

    '평소 힘 그대로'와 '힘이 0'의 로그 가능도 차이를 날마다 더한다. 하루하루 검정을 되풀이하면 우연히 걸리지만,
    이 값은 매일 보도록 만들어진 것이라 문턱 하나로 헛울림을 정할 수 있다. base는 앞 기간에서만 잰 것이어야 한다.
    """
    step = (base.b ** 2 * x * x - 2 * base.b * x * y) / (2 * base.sxx * base.se ** 2)
    out, s = np.empty(len(step)), 0.0
    for i, v in enumerate(np.nan_to_num(step)):
        s = max(0.0, s + v)
        out[i] = s
    return out


def limit(base: Est, days: int) -> float:
    """그 요소에 맞는 문턱. 힘이 센 요소는 하루에 말해 주는 것이 많아 문턱도 높아야 헛울림이 같아진다.

    모의 계산(1,200번씩)에서 헛울림은 1년에 2~6%였다. 힘이 사라진 것을 알아채는 데 걸린 거래일의 가운데 값은
    앞 기간의 t가 20이면 33일, 10이면 100일, 6이면 200일, 4면 320일이다. 약한 요소일수록 늦다.
    """
    year = base.t ** 2 / 2 * 250 / max(days, 1)                 # 1년 동안 쌓이는 증거의 기대값
    return max(3.0, float(np.log(max(year / ALARMS_A_YEAR, 1e-9))))


def state_of(score: float) -> str:
    """score는 문턱을 1로 둔 값"""
    return "약해짐" if score >= 1 else "지켜보기" if score >= WATCH else "유지"


def shrink(b: np.ndarray, se: np.ndarray, center_se: float) -> tuple[np.ndarray, np.ndarray]:
    """종목 하나의 계수는 오차가 크다. 업종 안에서 실제로 퍼진 만큼만 믿고 나머지는 업종 평균으로 당긴다."""
    ok = np.isfinite(b) & (se > 0)
    if ok.sum() < 3:
        return b, se
    weight = 1 / se[ok] ** 2
    m = float((b[ok] * weight).sum() / weight.sum())
    # 퍼짐은 오차로 가중해 잰다(DerSimonian-Laird). 그냥 분산을 쓰면 오차가 큰 종목 하나가 퍼짐을 부풀린다
    extra = float((weight * (b[ok] - m) ** 2).sum()) - (ok.sum() - 1)
    spread = max(0.0, extra / float(weight.sum() - (weight ** 2).sum() / weight.sum()))
    w = spread / (spread + se ** 2)
    return w * b + (1 - w) * m, np.sqrt(w * se ** 2 + (1 - w) ** 2 * center_se ** 2)
