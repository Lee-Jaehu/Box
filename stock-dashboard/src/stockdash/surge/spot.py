"""장중 감지의 조건과 채점. DB와 증권사를 모르는 계산만 둔다.

'평소보다 많은 거래'인지는 지난 기록이 아니라 같은 시각의 다른 종목들과 견줘 안다. 하루 거래대금 평균의 몇 %가
지금까지, 그리고 최근 10분에 거래됐는지를 전 종목에서 구해 가운데 값으로 나눈다. 장 초반에 거래가 몰리는 것도, 그날 시장 전체가 붐비는 것도
함께 빠진다. 최근 10분을 따로 보는 것은 오후에 갑자기 몰린 거래가 개장부터 쌓인 양에 묻히지 않게 하려는 것이다.
오르기 전의 징후와 이미 오르고 있는 것은 다른 조건으로 나누고, 한 번 5%를 넘은 종목은 그날 징후로 세지 않는다.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from ..brain import stats
from ..model.rules import COST
from ..screen import exam
from ..screen.exam import Cube

SETTLE = timedelta(minutes=10)         # 개장 직후에는 밤사이 주문이 한꺼번에 체결돼 판단하지 않는다
BEFORE_CLOSE = timedelta(minutes=60)   # 뒤에 채점할 시간이 이만큼은 남아야 한다
SPAN = timedelta(minutes=10)           # '최근'의 길이
SLACK = timedelta(seconds=15)          # 조회가 몇 초 늦거나 빨라도 10분 전의 것으로 본다
AGAIN = timedelta(minutes=3)           # 이어진 두 번의 조회에서 모두 맞아야 적는다. 그 사이가 이보다 멀면 이어진 것이 아니다
STEP = timedelta(minutes=5)            # 시세를 남기는 간격
CLOSED = timedelta(minutes=1)          # 마감 동시호가의 체결까지 끝난 뒤의 값만 종가로 본다
DELAY = timedelta(minutes=1)           # 감지하고 이만큼은 지난 시세에 산 것으로 친다
WAIT = timedelta(minutes=10)           # 그런 시세가 이 안에 없으면 채점하지 않는다
RISEN = 0.05                           # 이미 상승으로 보는 당일 등락률
MOVE = 0.05                            # 산 뒤 이만큼 오르거나 내린 것을 센다
SEEN = 0.8                             # 대상 종목의 이만큼을 받지 못했으면 그 시각은 판단하지 않는다
FEWEST = 30                            # 견줄 종목 수
LIMIT = 1.297                          # 상한가. 호가 단위로 내린 폭까지 넉넉히 본다
COLS = ("price", "base", "high", "low", "value")

LOOK = 20                              # 장중에 본 날이 이만큼 쌓일 때마다 한 번 판정한다
FEWEST_DAYS = 10
RECENT = 60


@dataclass(frozen=True)
class Basis:
    """개장 전에 정해지는 것"""
    symbols: list[str]
    names: list[str]
    adv: np.ndarray                    # 20일 평균 거래대금
    vol: np.ndarray                    # 하루 수익률의 20일 표준편차
    top: np.ndarray                    # 최근 20거래일의 가장 높은 가격 ÷ 전일 종가. 권리락 날에는 기준가에 곱한다
    kosdaq: np.ndarray

    def pack(self) -> bytes:
        return np.stack([self.adv, self.vol, self.top, self.kosdaq]).astype(np.float32).tobytes()

    @classmethod
    def unpack(cls, symbols: list[str], names: list[str], body: bytes) -> "Basis":
        return cls(symbols, names, *np.frombuffer(body, dtype=np.float32).reshape(4, len(symbols)).astype(float))


NEEDS = ("high", "f:adv20", "f:vol_20", "f:market")


def basis(c: Cube, t: int) -> Basis:
    """t번째 거래일의 종가까지로 만든 다음 거래일의 기준값"""
    rows = np.flatnonzero(c.parts["t"] == t)
    col = c.parts["col"][rows]
    with np.errstate(invalid="ignore"):
        top = np.nanmax(c.parts["high"][max(0, t - 19):t + 1, col], axis=0) / c.parts["close"][t, col]
    return Basis([c.info["symbols"][i] for i in col], [c.info["names"][i] for i in col],
                 *(np.asarray(v, dtype=float) for v in (c.parts["f:adv20"][rows], c.parts["f:vol_20"][rows], top, c.parts["f:market"][rows])))


# ───────────── 조건 ─────────────
def measure(b: Basis, q: dict[str, np.ndarray], ago: np.ndarray) -> dict[str, np.ndarray] | None:
    """같은 시각의 다른 종목들과 견준 값. ago는 10분 전까지의 거래대금이다. 견줄 종목이 모자라면 None"""
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = np.isfinite(q["price"]) & (q["base"] > 0) & (q["value"] > 0) & (b.adv > 0) & (b.vol > 0)
        late = np.where(np.isfinite(ago), q["value"] - ago, np.nan) / b.adv
        ok &= np.isfinite(late)
        if ok.sum() < max(FEWEST, SEEN * len(ok)):
            return None
        usual = float(np.median(late[ok]))
        if usual <= 0:
            return None
        ret = q["price"] / q["base"] - 1
        heat = q["value"] / b.adv
        times = heat / np.median(heat[ok])
        market = np.full(len(ok), np.median(ret[ok]))
        for k in (0, 1):
            own = ok & (b.kosdaq == k)
            if own.sum() >= 10:
                market[b.kosdaq == k] = np.median(ret[own])
        z = (ret - market) / np.maximum(b.vol, 0.005)
        push = z / max(1.4826 * float(np.median(np.abs(z[ok]))), 0.02)
        line = q["base"] * b.top
    return {"ok": ok, "ret": ret, "times": times, "burst": late / usual, "push": push, "market": market, "price": q["price"], "line": line, "low": q["low"],
            "fresh": q["high"] < q["base"] * (1 + RISEN)}


@dataclass(frozen=True)
class Rule:
    name: str
    how: str
    early: bool                        # 오르기 전의 징후인지, 이미 오르고 있는 것인지
    met: Callable[[dict], np.ndarray]


# 경계는 자료를 보고 고른 값이 아니라 처음에 정한 가설이다. 바꾸려면 이름을 새로 붙인다
RULES = {
    "quiet": Rule("거래 급증·가격 정체", "최근 10분 거래 배수 8배 이상, 당일 거래 배수 2배 이상, 가격 배수 −1~1, 당일 고가 5% 미만", True,
                  lambda m: (m["burst"] >= 8) & (m["times"] >= 2) & (np.abs(m["push"]) < 1) & m["fresh"]),
    "break": Rule("20일 고점 돌파", "장중에 20거래일 최고가를 넘어섬, 최근 10분 거래 배수 3배 이상, 당일 거래 배수 2배 이상, 당일 고가 5% 미만", True,
                  lambda m: (m["price"] > m["line"]) & (m["low"] <= m["line"]) & (m["burst"] >= 3) & (m["times"] >= 2) & m["fresh"]),
    "risen": Rule("급등 진행", "당일 5% 이상 상승, 당일 거래 배수 3배 이상, 가격 배수 3 이상", False,
                  lambda m: (m["ret"] >= RISEN) & (m["times"] >= 3) & (m["push"] >= 3)),
}


@dataclass(frozen=True)
class Hit:
    rule: str
    i: int                             # 대상 종목에서의 자리
    at: datetime
    price: float
    base: float
    detail: dict


@dataclass
class Day:
    """하루 동안의 감지. 조회할 때마다 look을 부른다. 그 시각까지의 값만 쓴다."""
    b: Basis
    open_at: datetime
    close_at: datetime
    had: set[tuple[str, int]] = field(default_factory=set)      # 오늘 이미 적은 것
    last: tuple[datetime, dict[str, np.ndarray]] | None = None
    values: list[tuple[datetime, np.ndarray]] = field(default_factory=list)      # 최근 10분 남짓의 거래대금

    def look(self, at: datetime, q: dict[str, np.ndarray]) -> list[Hit]:
        ago = next((v for t, v in reversed(self.values) if t <= at - SPAN + SLACK), None)
        self.values = [x for x in self.values if x[0] >= at - SPAN - AGAIN] + [(at, np.array(q["value"], dtype=float))]
        m = measure(self.b, q, ago) if ago is not None and self.open_at + SETTLE <= at <= self.close_at - BEFORE_CLOSE else None
        before, self.last = self.last, m and (at, {k: r.met(m) & m["ok"] for k, r in RULES.items()})
        if m is None or before is None or at - before[0] > AGAIN:
            return []
        out = []
        for k in RULES:
            for i in map(int, np.flatnonzero(self.last[1][k] & before[1][k])):
                if (k, i) not in self.had:
                    self.had.add((k, i))
                    out.append(Hit(k, i, at, float(q["price"][i]), float(q["base"][i]), exam.tidy({x: float(m[x][i]) for x in ("ret", "times", "burst", "push", "market")})))
        return out


# ───────────── 채점 ─────────────
def slots(open_at: datetime, close_at: datetime) -> int:
    """하루에 남기는 시세의 수. 마지막은 종가다."""
    return int((close_at - open_at) / STEP) + 1


STATES = ("채점", "시세 없음", "매수 불가")


def score(hits: list[Hit], at: list[datetime], price: np.ndarray) -> list[dict]:
    """감지한 뒤 첫 시세에 사서 그날 종가에 판다. at과 price의 마지막 줄이 종가다. 견주는 것은 같은 때 산 전 종목이다."""
    all_: dict[int, tuple] = {}
    out = []
    for h in hits:
        k = next((k for k, t in enumerate(at[:-1]) if t >= h.at + DELAY), None)
        if k is None or at[k] > h.at + WAIT or not np.isfinite(price[[k, -1], h.i]).all():
            out.append({"state": STATES[1]})
            continue
        entry = float(price[k, h.i])
        if entry >= h.base * LIMIT:
            out.append({"state": STATES[2]})
            continue
        if k not in all_:
            with np.errstate(invalid="ignore"):
                path = price[k:] / price[k] - 1
                path = path[:, np.isfinite(path[-1])]
            all_[k] = path[-1].mean(), (np.nanmax(path, axis=0) >= MOVE).mean(), (np.nanmin(path, axis=0) <= -MOVE).mean()
        usual, up, down = map(float, all_[k])
        path = price[k:, h.i] / entry - 1
        reach = np.flatnonzero(path >= MOVE - 1e-9)
        out.append({"state": STATES[0], "entry_at": at[k], "entry": entry, "r": float(path[-1]), "usual": usual, "high": float(np.nanmax(path)), "low": float(np.nanmin(path)),
                    "lead": int((at[k + reach[0]] - h.at).total_seconds() // 60) if len(reach) else None, "up_usual": up, "down_usual": down})
    return out


def edge(rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """비용까지 빼고 같은 때 산 전 종목 평균보다 더 번 몫과 그날. 같은 날의 감지는 서로 독립이 아니라서 날짜로 묶는다."""
    return np.array([r["r"] - r["usual"] - COST for r in rows]), np.array([r["day"].toordinal() for r in rows])


def summary(rows: list[dict]) -> dict:
    """채점한 감지의 합계. 30건이 안 되면 건수만"""
    done = [r for r in rows if r["state"] == STATES[0]]
    out = {"n": len(done), "days": len({r["day"] for r in done}), "skipped": len(rows) - len(done)}
    if len(done) < exam.LEAST:
        return out
    y, g = edge(done)
    e = stats.mean(y, g)
    v = {k: np.array([r[k] for r in done], dtype=float) for k in ("r", "high", "low", "up_usual", "down_usual")}
    lead = [r["lead"] for r in done if r["lead"] is not None]
    return exam.tidy(out | {"net": v["r"].mean() - COST, "edge": y.mean(), "se": e.se if e.n else None, "win": (v["r"] > COST).mean(), "high": v["high"].mean(), "low": v["low"].mean(),
                            "up": len(lead) / len(done), "up_usual": v["up_usual"].mean(), "down": (v["low"] <= -MOVE).mean(), "down_usual": v["down_usual"].mean(),
                            "lead": float(np.median(lead)) if lead else None})


def level(look: int) -> float:
    """판정을 거듭해도 틀릴 확률의 합이 조건의 수로 나눈 5%를 넘지 않는다 (1/2 + 1/6 + 1/12 + … = 1)"""
    return exam.LEVEL / len(RULES) / (look * (look + 1))


def judge(rows: list[dict], look: int, days: Iterable) -> dict:
    """장중에 본 날(days)이 LOOK만큼 쌓일 때마다의 판정. 비용을 빼고도 같은 때 산 전 종목 평균보다 나아야 통과다."""
    days = sorted(days)
    done = [r for r in rows if r["state"] == STATES[0]]
    out = {"look": look, "until": days[-1], "days": len(days), "n": len(done), "edge": None, "se": None, "p": None, "level": level(look), "recent": None, "passed": False}
    if len(done) < exam.LEAST:
        return out
    y, g = edge(done)
    n = np.unique(g, return_counts=True)[1]
    late = g >= days[-RECENT:][0].toordinal()
    out |= {"edge": float(y.mean()), "recent": float(y[late].mean()) if late.any() else None}
    if n.sum() ** 2 / (n**2).sum() < FEWEST_DAYS:         # 감지가 몇몇 날에 몰리면 건수보다 실제 정보가 적다
        return out
    e = stats.mean(y, g)
    return out | {"se": e.se, "p": e.p, "passed": bool(e.b > 0 and e.p < level(look))}


def state(looks: list[dict]) -> str:
    """none 판정 전, few 건수가 모자라 판정하지 못함, wait 기준 미달(계속 기록), pass 통과, stop 통과했지만 최근 60거래일의 평균이 0 이하"""
    if not looks:
        return "none"
    if not any(x["passed"] for x in looks):
        return "few" if looks[-1]["p"] is None else "wait"
    last = looks[-1]["recent"]
    return "pass" if last is not None and last > 0 else "stop"


# ───────────── 지난 날 되돌리기 ─────────────
def replay(b: Basis, open_at: datetime, close_at: datetime, minutes: list[datetime], q: dict[str, np.ndarray]) -> tuple[list[Hit], list[int], list[tuple[datetime, np.ndarray]]]:
    """1분마다의 값 [분, 종목]으로 장중과 똑같이 본다. (감지, 시세를 남긴 칸, 칸마다의 시각과 [가격·거래대금, 종목])"""
    d, hits, where, bars = Day(b, open_at, close_at), [], [], []
    for k, at in enumerate(minutes):
        now = {c: q[c][k] for c in COLS}
        hits += d.look(at, now)
        slot = slot_at(open_at, close_at, at)
        if slot is not None and (not where or slot > where[-1]):
            where.append(slot)
            bars.append((at, np.stack([now["price"], now["value"]]).astype(np.float32)))
    return hits, where, bars


def slot_at(open_at: datetime, close_at: datetime, at: datetime) -> int | None:
    """그 시각의 시세가 들어갈 칸. 마감 동시호가 뒤의 종가만 마지막 칸에 넣고, 마감부터 그때까지의 값은 넣지 않는다."""
    if at < open_at or close_at <= at < close_at + CLOSED:
        return None
    return int((min(at, close_at) - open_at) / STEP)
