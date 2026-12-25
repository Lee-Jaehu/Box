"""저녁마다 급등 관찰 후보를 적고, 적어 둔 후보로만 모의 거래를 계산한다. 주문은 하지 않는다.

첫 규칙 '거래 증가'는 급등 관찰 실험(22ff98c)의 조건을 그대로 가져왔다. 최근 20거래일에 시장보다 많이 오른 순서라 이미 오르기 시작한 종목이 위에 온다.
오르기 전을 찾는 '횡보 후 거래 증가'를 따로 두고, 어느 쪽이 맞는지는 같은 방식으로 쌓은 기록으로 견준다.
"""

from dataclasses import dataclass
from datetime import date, datetime, time

import numpy as np
from psycopg.types.json import Jsonb

from .. import cal
from ..config import KST
from ..jobs import NotReady
from ..model.rules import COST
from ..screen import exam, fields
from ..screen.exam import Cube
from . import exits
from .cases import DOWN, UP, Outcomes, level

MOST = 5                       # 규칙마다 하루에 적는 후보
HOLD = 5
NEAR = ("value_surge", "adv_ratio", "pos_20", "ret_20", "dist_high52", "band_low", "vol_20", "mcap", "frgn_5", "orgn_5")      # 닮은 사례를 찾을 때 견주는 정보
ALIKE = 100
MODEL = "model"
RISEN = 0.05                   # 기준일에 이미 이만큼 오른 종목. 규칙은 아예 빼고, 모델 후보에는 화면에서 표시한다


def _c(f, op, v):
    return {"f": f, "op": op, "v": v}


# 경계는 자료를 보고 고른 값이 아니라 처음에 정한 가설이다. 바꾸려면 이름을 새로 붙인다. 그래야 앞의 기록과 섞이지 않는다
_SAME = [_c("value_surge", ">=", 1.5), _c("ret_1", ">=", 0.01), _c("ret_1", "<=", 4.99), _c("atr_pct", "<=", 8), _c("ev_RIGHTS", ">", 19), _c("ev_CB", ">", 19)]


@dataclass(frozen=True)
class Rule:
    name: str
    how: str
    conds: list[dict]
    order: tuple[str, ...]     # 큰 것부터


RULES = {
    "volume": Rule("거래 증가", "거래대금 20일 평균의 1.5배 이상, 20일 가격 범위의 상위 20%, 20일 시장 대비 수익률 양수. 시장 대비 수익률이 높은 순",
                   [*_SAME, _c("rel_ret_20", ">=", 0.01), _c("pos_20", ">=", 80)], ("rel_ret_20", "value_surge")),
    "squeeze": Rule("횡보 후 거래 증가", "20일 수익률 −5~10%, 볼린저밴드 폭이 최근 120일의 하위 30%, 거래대금 20일 평균의 1.5배 이상. 거래대금 배수가 높은 순",
                    [*_SAME, _c("ret_20", ">=", -5), _c("ret_20", "<=", 10), _c("band_low", "<=", 30)], ("value_surge",)),
}


# ───────────── 고르기 ─────────────
def rows_of(c: Cube, rule: str) -> np.ndarray:
    """규칙에 맞는 행을 날짜 순서로. 하루에 다섯 종목까지"""
    r = RULES[rule]
    conds = [x for x in r.conds if f"f:{x['f']}" in c.parts or not x["f"].startswith("ev_")]      # 그 공시가 한 번도 없었으면 칸도 없다
    rows = np.flatnonzero(fields.mask(conds, lambda k: c.parts[f"f:{k}"], c.info["options"]))
    t = c.parts["t"][rows]
    rows = rows[np.lexsort((c.parts["col"][rows], *(-c.parts[f"f:{k}"][rows] for k in reversed(r.order)), t))]
    return rows[first_of_day(c.parts["t"][rows], MOST)]


def first_of_day(t: np.ndarray, n: int) -> np.ndarray:
    """날짜 순서로 놓인 행에서 하루의 앞 n개"""
    start = np.searchsorted(t, t, side="left")
    return np.arange(len(t)) - start < n


def history(c: Cube, rule: str) -> tuple[np.ndarray, np.ndarray]:
    """과거에 이 규칙이 골랐을 것. 같은 종목은 20거래일이 지나야 다시 센다."""
    rows = rows_of(c, rule)
    t, col = c.parts["t"][rows], c.parts["col"][rows]
    order = np.lexsort((t, col))
    t, col = t[order], col[order]
    keep = exam.apart(t, col, exam.GAP)
    return t[keep], col[keep]


# ───────────── 닮은 사례 ─────────────
class Alike:
    """오늘의 후보와 닮았던 과거의 날. 무엇이 일어났는지 세어 보일 뿐, 예측 확률이 아니다."""

    def __init__(self, c: Cube, o: Outcomes):
        self.c, self.o = c, o
        self.names = [k for k in NEAR if f"f:{k}" in c.parts]
        self.x = np.column_stack([np.nan_to_num(level(c, k), nan=0.5) for k in self.names])
        t = c.parts["t"]
        ok = np.isfinite(o.y[UP]) & (t >= c.first)
        n = np.maximum(np.bincount(t[ok], minlength=c.T), 1)
        self.usual = {k: np.bincount(t[ok], o.y[k][ok], minlength=c.T) / n for k in (UP, DOWN)}
        self.ok = np.flatnonzero(ok)

    def of(self, row: int) -> dict | None:
        far = ((self.x[self.ok] - self.x[row]) ** 2).sum(axis=1)
        near = self.ok[np.argpartition(far, min(ALIKE * 20, len(far) - 1))[:ALIKE * 20]] if len(far) else self.ok
        near = near[np.argsort(((self.x[near] - self.x[row]) ** 2).sum(axis=1), kind="stable")]
        picked, last = [], {}
        for i in near:                                     # 같은 종목의 이웃한 날은 한 사례다
            t, s = int(self.c.parts["t"][i]), int(self.c.parts["col"][i])
            if all(abs(t - x) > exam.GAP for x in last.get(s, [])):
                last.setdefault(s, []).append(t)
                picked.append(i)
                if len(picked) == ALIKE:
                    break
        if len(picked) < exam.LEAST:
            return None
        p = np.array(picked)
        t, r = self.c.parts["t"][p], self.o.ret[5][p].astype(float)
        return exam.tidy({"n": len(p), "up": self.o.y[UP][p].mean(), "up_usual": self.usual[UP][t].mean(), "down": self.o.y[DOWN][p].mean(),
                          "down_usual": self.usual[DOWN][t].mean(), "net": r.mean() - COST, "all": self.c.parts["u:path"][5, t].mean() - COST})


# ───────────── 적기 ─────────────
def scan(conn, c: Cube, now: datetime, alike: Alike | None, picks: dict[str, tuple[np.ndarray, list[dict]]]) -> dict[str, int]:
    """오늘의 후보를 적고 규칙마다 몇 종목인지 돌려준다. 이미 적은 날은 고치지 않고, 장이 열린 뒤에는 적지 않는다."""
    day = date.fromisoformat(c.day(-1))
    target = cal.next_open(conn, day)
    if now >= datetime.combine(target, time(9), KST):
        raise NotReady(f"{target} 장이 이미 열렸습니다. 지난 후보는 나중에 적을 수 없습니다")
    today, before = (int((c.parts["t"] == c.T - k).sum()) for k in (1, 2))
    if today < 0.9 * before:
        raise ValueError(f"대상 종목이 하루 사이 {before}개에서 {today}개로 줄었습니다. 시세가 덜 들어왔는지 확인하세요")
    out = {}
    for rule in [*RULES, *picks]:
        if conn.execute("SELECT 1 FROM surge_scan WHERE rule = %s AND as_of = %s", (rule, day)).fetchone():
            continue
        if rule in picks:
            rows, extra = picks[rule]
        else:
            rows = rows_of(c, rule)
            rows, extra = rows[c.parts["t"][rows] == c.T - 1], None
        out[rule] = record(conn, c, rule, c.T - 1, target, rows, now, alike, extra)
    return out


def record(conn, c: Cube, rule: str, t: int, target: date, rows: np.ndarray, at: datetime, alike: Alike | None = None, extra: list[dict] | None = None) -> int:
    with conn.transaction():
        conn.execute("INSERT INTO surge_scan (rule, as_of, target, scanned, found, at) VALUES (%s, %s, %s, %s, %s, %s)",
                     (rule, c.day(t), target, int((c.parts["t"] == t).sum()), len(rows), at))
        for n, i in enumerate(map(int, rows)):
            s = int(c.parts["col"][i])
            conn.execute("INSERT INTO surge_watch (rule, as_of, symbol, rank, name, detail) VALUES (%s, %s, %s, %s, %s, %s)",
                         (rule, c.day(t), c.info["symbols"][s], n + 1, c.info["names"][s], Jsonb(_detail(c, i, alike) | (extra[n] if extra else {}))))
    return len(rows)


def _detail(c: Cube, i: int, alike: Alike | None) -> dict:
    v = {k: float(c.parts[f"f:{k}"][i]) for k in ("ret_1", "ret_5", "ret_20", "value_surge", "rel_ret_20", "pos_20", "band_low", "atr_pct")}
    return exam.tidy(v) | {"alike": alike.of(i) if alike else None}


# ───────────── 모의 거래 ─────────────
STATES = ("모의 보유", "매수 대기", "매수 불가", "시가 이탈")


def trades(c: Cube, picks: list[dict]) -> list[dict]:
    """적어 둔 후보의 모의 거래: 다음 거래일 시가에 사서 5거래일째 종가에 판다. 들고 있는 동안 다시 걸린 것은 새로 사지 않는다."""
    at, where = {d: t for t, d in enumerate(c.info["days"])}, {s: i for i, s in enumerate(c.info["symbols"])}
    own = sorted((p["rule"], where[p["symbol"]], at[str(p["as_of"])], n) for n, p in enumerate(picks) if p["symbol"] in where and str(p["as_of"]) in at)
    kept, last = [], (None, None, 0)
    for rule, col, t, n in own:
        if (rule, col) != last[:2] or t - last[2] >= HOLD:
            kept.append((t, col, n))
            last = (rule, col, t)
    if not kept:
        return []
    t, col, n = np.array(kept).T
    buy, state = exits.enter(c, t, col)
    high, low = exits.range_of(c, t, col, np.where(np.isfinite(buy), buy, 1), HOLD)
    end = np.minimum(t + HOLD, c.T - 1)
    r, done = c.parts["close"][end, col] / buy - 1, t + HOLD < c.T
    out = []
    for k, x in enumerate(n):
        p = {key: picks[x][key] for key in ("rule", "as_of", "symbol", "name")}
        if state[k]:
            out.append(p | {"state": STATES[state[k]]})
            continue
        out.append(p | exam.tidy({"state": "모의 매도" if done[k] else STATES[0], "entered": c.day(t[k] + 1), "entry": buy[k], "last": c.day(end[k]), "exit": c.parts["close"][end[k], col[k]],
                                  "net": r[k] - COST, "excess": r[k] - c.parts["u:path"][end[k] - t[k], t[k]], "high": high[k], "low": low[k]}))
    return sorted(out, key=lambda x: (x["as_of"], x["rule"], x["symbol"]), reverse=True)


def summary(c: Cube, rows: list[dict]) -> dict:
    """끝난 모의 거래의 합계. 30건이 안 되면 건수만"""
    done = [r for r in rows if r["state"] == "모의 매도"]
    out = {"n": len(done), "open": sum(r["state"] == STATES[0] for r in rows), "skipped": sum(r["state"] in STATES[2:] for r in rows)}
    if len(done) < exam.LEAST:
        return out
    at = {d: t for t, d in enumerate(c.info["days"])}
    y = np.array([r["excess"] for r in done])
    got = exam.judge(y, np.array([at[str(r["as_of"])] for r in done]), HOLD) or (None, None)
    mean = lambda k: float(np.mean([r[k] for r in done]))
    return exam.tidy(out | {"net": mean("net"), "b": y.mean(), "se": got[0], "p": got[1], "win": np.mean([r["net"] > 0 for r in done]), "high": mean("high"), "low": mean("low")})
