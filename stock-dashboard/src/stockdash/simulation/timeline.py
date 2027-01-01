"""언제로 돌아가 예측하는지, 그때까지의 어떤 자료로 학습하는지. 번호 t는 그날 장이 끝난 저녁이다.

t 저녁에 예측하고 다음 거래일 시가에 산다. h거래일 뒤의 결과는 t + h 종가에 나온다. 그래서 학습에 쓰는 행 s는 s + h ≤ t여야 한다.
"""

from dataclasses import dataclass

import numpy as np

YEAR = 245                     # 한 해의 거래일
STOP, CALIB = 60, 60           # 학습을 멈출 때를 정하는 구간과 확률을 맞추는 구간


@dataclass(frozen=True)
class Block:
    """모델을 한 번 학습해 쓰는 기준일 묶음"""
    no: int
    points: np.ndarray             # 예측 기준일의 번호

    def parts(self, h: int, first: int, years: int) -> dict[str, tuple[int, int]]:
        """구간마다의 [시작, 끝]. 뒤에서부터 자르고, 앞 구간의 정답이 뒤 구간과 겹치지 않게 h일씩 비운다."""
        calib_end = int(self.points[0]) - h
        stop_end = calib_end - CALIB - h
        fit_end = stop_end - STOP - h
        return {"fit": (max(first, int(self.points[0]) - years * YEAR), fit_end), "stop": (stop_end - STOP + 1, stop_end), "calib": (calib_end - CALIB + 1, calib_end)}


@dataclass(frozen=True)
class Timeline:
    points: np.ndarray
    blocks: list[Block]
    first: int                     # 대상 종목이 처음 나온 날
    wanted: int

    def train_days(self, thin: int, horizons: tuple[int, ...]) -> np.ndarray:
        """학습에 쓰는 날. 마지막 묶음의 가장 짧은 예측 기간까지"""
        return np.arange(int(self.blocks[-1].points[0]) - min(horizons), self.first - 1, -thin)[::-1]


def build(T: int, first: int, rounds: int, step: int, years: int, retrain: int, longest: int) -> Timeline:
    """마지막 날에서 거꾸로 센다. 가장 긴 예측 기간의 정답이 나온 날부터만 쓴다."""
    last, earliest = T - 1 - longest, first + years * YEAR
    if last < earliest:
        raise ValueError(f"예측할 시점이 없습니다. 학습 {years}년과 결과 {longest}거래일을 빼면 남는 날이 없습니다")
    points = np.arange(last, earliest - 1, -step)[:rounds][::-1]
    group = (points - points[0]) // retrain
    return Timeline(points, [Block(n, points[group == g]) for n, g in enumerate(np.unique(group))], first, rounds)
