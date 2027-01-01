"""급등과 급락의 뜻을 한 곳에 정한다. 연구, 모델, 관찰이 모두 이 정의를 쓴다.

t번째 거래일 저녁에 고르고 다음 거래일(D) 시가에 산 것으로 친다. 시가에 이미 올라 버린 몫은 살 수 없었으므로 세지 않는다.
오름과 내림은 종가로만 잰다. 장중에 잠깐 닿은 가격으로는 그 값에 사고팔 수 있었는지 알 수 없다.
"""

from dataclasses import dataclass
from functools import cached_property

import numpy as np

from ..brain import data
from ..screen import exam, fields
from ..screen.exam import Cube

LONG = 20                      # 결과를 보는 거래일
RECENT = 20                    # 사건은 이만큼 안에 있었는지로 본다
UP, DOWN = "U5", "D5"


@dataclass(frozen=True)
class Target:
    name: str
    h: int
    move: float


TARGETS = {"U1": Target("1거래일 5% 이상 상승", 1, 0.05), "U5": Target("5거래일 내 10% 이상 상승", 5, 0.10),
           "U20": Target("20거래일 내 20% 이상 상승", 20, 0.20), "D5": Target("5거래일 내 7% 이상 하락", 5, -0.07)}


@dataclass(frozen=True)
class Outcomes:
    """대상 종목의 (날, 종목) 행마다 그 뒤에 일어난 일. 살 수 없었거나 아직 끝나지 않은 것은 빈 값"""
    c: Cube
    buy: np.ndarray                    # D의 시가
    best: dict[int, np.ndarray]        # 기간 → 산 가격 대비 가장 높은 종가
    worst: dict[int, np.ndarray]
    ret: dict[int, np.ndarray]         # 기간 → 마지막 날 종가

    @cached_property
    def y(self) -> dict[str, np.ndarray]:
        out = {}
        for k, g in TARGETS.items():
            v = self.best[g.h] if g.move > 0 else self.worst[g.h]
            hit = v >= g.move - 1e-6 if g.move > 0 else v <= g.move + 1e-6
            out[k] = np.where(np.isfinite(v), hit, np.nan).astype(np.float32)
        return out

    @cached_property
    def missed(self) -> np.ndarray:
        """전일 종가로 재면 급등이지만 시가에 이미 올라 살 수 없던 행"""
        p, g = self.c.parts, TARGETS[UP]
        before = p["close"][p["t"], p["col"]]
        from_close = (1 + self.best[g.h]) * self.buy / before - 1
        return np.isfinite(from_close) & (from_close >= g.move) & (self.y[UP] == 0)


def outcomes(c: Cube) -> Outcomes:
    t, col = c.parts["t"], c.parts["col"]
    buy = exam._bought(c.parts, t, col)
    top, low = np.full(len(t), -np.inf), np.full(len(t), np.inf)
    best, worst, ret = {}, {}, {}
    ends = {g.h for g in TARGETS.values()}
    for d in range(1, LONG + 1):
        r = exam._return(c.parts, t, col, d, buy)
        top, low = np.where(np.isnan(r), np.nan, np.maximum(top, r)), np.where(np.isnan(r), np.nan, np.minimum(low, r))
        if d in ends:
            best[d], worst[d], ret[d] = (v.astype(np.float32) for v in (top, low, r))
    return Outcomes(c, buy, best, worst, ret)


def usable(c: Cube) -> list[str]:
    """연구와 모델이 함께 쓰는 정보. 고르는 정보는 흑자 전환만 0과 1로 바꿔 쓴다."""
    return [f.id for f in fields.FIELDS if f"f:{f.id}" in c.parts and (f.kind != "pick" or f.id == "op_state")]


def name_of(k: str) -> str:
    f = fields.FIELD[k]
    return "흑자 전환" if k == "op_state" else f"최근 {f.name}" if f.kind == "since" else f.name


def is_flag(k: str) -> bool:
    return fields.FIELD[k].kind != "num"


def level(c: Cube, k: str) -> np.ndarray:
    """행마다의 값. 숫자는 그날 대상 종목 안의 순위(0~1)로 바꾸고, 사건은 최근 20거래일에 있었으면 1이다."""
    v = c.parts[f"f:{k}"]
    f = fields.FIELD[k]
    if f.kind == "since":
        return (v <= RECENT).astype(np.float32)
    if f.kind == "pick":
        return np.where(np.isfinite(v), v == 1, np.nan).astype(np.float32)
    return (data.by_day_rank(v, c.parts["t"]) + 0.5).astype(np.float32)


def grid(c: Cube, v: np.ndarray) -> np.ndarray:
    """행마다의 값을 (거래일 × 종목) 표로"""
    out = np.full((c.T, len(c.info["symbols"])), np.nan, dtype=np.float32)
    out[c.parts["t"], c.parts["col"]] = v
    return out


def load(conn, as_of: str | None = None) -> Cube | None:
    """가장 새 조건 자료 묶음 전부. 날짜를 주면 그날의 것. 밤 작업에서만 쓴다."""
    head = conn.execute("SELECT as_of, info FROM screen_set WHERE %s::date IS NULL OR as_of = %s ORDER BY as_of DESC LIMIT 1", (as_of, as_of)).fetchone()
    if head is None:
        return None
    parts = {}
    for r in conn.cursor(binary=True).execute("SELECT part, body FROM screen_part WHERE as_of = %s", (head["as_of"],)):
        kind, shape = head["info"]["parts"][r["part"]]
        parts[r["part"]] = np.frombuffer(r["body"], dtype=kind).reshape(shape)
    return Cube(head["info"], parts)
