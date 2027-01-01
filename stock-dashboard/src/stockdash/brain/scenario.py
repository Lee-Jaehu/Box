"""경제 시나리오. 환율·유가·금리가 함께 그만큼 움직인 기간에 내 보유 종목이 과거에 얼마나 움직였는지 범위로 답한다. 규칙은 docs/06의 4.4절.

고른 요소를 한 회귀에 함께 넣는다. 하나씩 재서 더하면 함께 움직이는 요소를 두 번 센다. 고르지 않은 요소는 '그대로'가 아니라
과거에 함께 움직인 평균만큼 움직인 것으로 셈한다. 그 일이 일어날 가능성은 말하지 않으므로 예측이 아니다.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats as dist

from .. import account, us
from ..config import KST
from ..model.features import _lag
from . import catalog as cat
from . import data
from .stats import block_days

DAYS = (1, 5, 20)              # 움직이는 데 걸린 거래일
WINDOW = 750                   # 관계는 최근 3년에서 잰다. 오래된 관계가 섞이지 않게 한다. 비슷한 과거는 전체 기간에서 찾는다
MIN_DAYS, MIN_BLOCKS = 240, 12 # 이보다 적으면 계산하지 않는다
MOST = 4                       # 함께 넣는 요소의 수
NEAR = (0.5, 2.0)              # 같은 방향으로 고른 크기의 절반~2배를 움직였으면 '비슷한 과거'로 센다
FEW = 5                        # 비슷한 과거가 이보다 적으면 알린다
TAIL = 0.10                    # 80% 범위
SHOWN = 5
BUCKETS = ("환율", "원자재", "금리", "미국 주식")
DRIVERS = [d for d in cat.DRIVERS if d.bucket in BUCKETS]


class BadScenario(ValueError):
    """계산할 수 없는 물음. 글은 화면에 그대로 보인다."""


class NoData(Exception):
    pass


# ───────────── 1. 회귀와 범위 ─────────────
def spans(v: np.ndarray, h: int) -> np.ndarray:
    """하루 변화 → 그날까지 h거래일의 변화. 하루라도 비면 빈 값"""
    return v if h == 1 else pd.DataFrame(v).rolling(h).sum().to_numpy().reshape(v.shape)


def returns(price: np.ndarray, h: int) -> np.ndarray:
    return price / _lag(price, h) - 1


@dataclass(frozen=True)
class Fit:
    b: np.ndarray              # 요소마다의 계수. 상수(그동안의 평균 상승)는 결과에 넣지 않는다
    t: np.ndarray              # 쓴 거래일의 번호
    e: np.ndarray              # 설명되지 않는 움직임
    pull: np.ndarray           # (요소 × 묶음) 묶음 하나가 계수를 끌어당긴 몫. 계수 오차가 여기서 나온다
    blocks: int
    slack: float               # 요소를 많이 넣을수록 남는 움직임이 작아 보이는 것을 되돌린다


def fit(y: np.ndarray, X: np.ndarray, h: int, size: int) -> Fit | None:
    """size: 묶음의 수. 종목끼리 같은 번호를 써야 계수 오차를 함께 더할 수 있다."""
    t = np.flatnonzero(np.isfinite(y) & np.isfinite(X).all(axis=1))
    block = t // block_days(h)
    k, free = len(np.unique(block)), len(t) / h - X.shape[1] - 1
    if len(t) < MIN_DAYS or k < MIN_BLOCKS or free < 5:
        return None
    A = np.column_stack([np.ones(len(t)), X[t]])
    scale = np.maximum(np.abs(A).max(axis=0), 1e-12)
    inv = np.linalg.pinv((A / scale).T @ (A / scale), hermitian=True) / np.outer(scale, scale)
    b = inv @ (A.T @ y[t])
    e = y[t] - A @ b
    push = np.zeros((A.shape[1], size))
    np.add.at(push.T, block, A * e[:, None])
    return Fit(b[1:], t, e, (inv @ push)[1:] * np.sqrt(k / (k - 1)), k, float(np.sqrt(len(t) / h / free)))


def band(x: np.ndarray, pull: np.ndarray, blocks: int, rest: np.ndarray, slack: float) -> tuple[np.ndarray, np.ndarray]:
    """x만큼 움직였을 때 계수 오차와, 가운데에서 아래·위로 벌어지는 80% 범위. 계수 오차와 설명되지 않는 움직임을 함께 넣는다."""
    se = np.sqrt(((np.atleast_2d(x) @ pull) ** 2).sum(axis=1))
    s = max(float(rest.std()) * slack, 1e-12)
    widen = np.sqrt(1 + (se * dist.t.ppf(1 - TAIL, blocks - 1) / dist.norm.ppf(1 - TAIL) / s) ** 2) * slack
    lo, hi = np.quantile(rest, [TAIL, 1 - TAIL])
    return se, np.column_stack([lo * widen, hi * widen])


# ───────────── 2. 지난 기간으로 확인 ─────────────
def checked(y: np.ndarray, X: np.ndarray, h: int, step: int = 20) -> dict | None:
    """그때까지의 자료로만 범위를 만들고 뒤의 20거래일이 들었는지 센다. 물은 크기가 아니라 실제로 움직인 크기를 넣는다."""
    size, hit, off, plain = len(y) // block_days(h) + 1, [], [], []
    for a in range(MIN_DAYS + h, len(y), step):
        past = np.where((np.arange(len(y)) <= a - h) & (np.arange(len(y)) > a - h - WINDOW), y, np.nan)      # 기간이 겹치는 날은 뺀다
        now = np.arange(a, min(a + step, len(y)))
        now = now[np.isfinite(y[now]) & np.isfinite(X[now]).all(axis=1)]
        if not len(now) or (f := fit(past, X, h, size)) is None:
            continue
        mid, (_, edge) = X[now] @ f.b, band(X[now], f.pull, f.blocks, f.e, f.slack)
        hit.append((y[now] >= mid + edge[:, 0]) & (y[now] <= mid + edge[:, 1]))
        off.append((y[now] - mid) ** 2)
        plain.append(y[now] ** 2)
    n = sum(map(len, hit))
    if n < max(120, 6 * h):
        return None
    was = float(np.concatenate(plain).sum())
    return {"cover": float(np.concatenate(hit).mean()), "n": n, "explained": 1 - float(np.concatenate(off).sum()) / was if was > 0 else 0.0}


# ───────────── 3. 비슷한 과거 ─────────────
def similar(X: np.ndarray, x: np.ndarray, h: int) -> list[int]:
    """고른 요소가 모두 같은 방향으로 절반~2배 움직인 때. 가까운 것부터 고르고 기간이 겹치는 것은 하나로 센다."""
    with np.errstate(invalid="ignore"):
        size = X / x
        like = np.flatnonzero(((size >= NEAR[0]) & (size <= NEAR[1])).all(axis=1))
    far = (((X[like] - x) / np.nanstd(X, axis=0)) ** 2).sum(axis=1)
    out: list[int] = []
    for t in like[np.argsort(far, kind="stable")]:
        if all(abs(t - u) >= h for u in out):
            out.append(int(t))
    return out


# ───────────── 4. 자료 ─────────────
@dataclass(frozen=True)
class World:
    days: pd.DatetimeIndex
    x: dict[str, np.ndarray]       # 요소 → 하루 변화
    price: np.ndarray              # (거래일 × 대상) 원화 가격. 앞의 둘은 코스피와 코스닥
    rows: list[dict]               # 대상마다 symbol, name, us, value, group. 지수는 value가 None
    left: list[dict]               # 시세가 없어 뺀 보유 종목
    cash: int
    at: dict[str, str | None]      # 국내와 미국 잔고를 받은 시각

    @property
    def held(self) -> np.ndarray:
        return np.array([r["value"] is not None for r in self.rows], dtype=bool)

    @property
    def value(self) -> np.ndarray:
        return np.array([r["value"] or 0 for r in self.rows], dtype=float)

    def moves(self, ids: list[str], h: int) -> np.ndarray:
        return spans(np.column_stack([self.x[i] for i in ids]), h)

    def basket(self, h: int) -> tuple[np.ndarray, np.ndarray]:
        """지금 금액 비중을 그대로 과거에 두었을 때의 수익률과, 그때 시세가 있던 종목의 금액 비중. 절반이 안 되면 빈 값"""
        at = self.held
        if not at.any():
            return np.full(len(self.days), np.nan), np.zeros(len(self.days))
        y, w = returns(self.price[:, at], h), self.value[at]
        there = np.isfinite(y) @ w
        share = there / max(w.sum(), 1e-9)
        return np.where(share >= 0.5, np.nansum(y * w, axis=1) / np.maximum(there, 1e-9), np.nan), share


def load(conn, shelf) -> World:
    if shelf.head(conn) is None:
        raise NoData
    c = shelf.cube(conn, [], ("f:group",))
    days = pd.DatetimeIndex(pd.to_datetime(c.info["days"]))
    where = {s: i for i, s in enumerate(c.info["symbols"])}
    now, abroad = account.load_now(conn), us.held(conn)
    mine = now["body"]["holdings"] if now else []
    group = _groups(c)
    kosdaq = pd.Series({pd.Timestamp(r["trade_date"]): r["close"] for r in conn.execute(
        "SELECT DISTINCT ON (trade_date) trade_date, close::float8 AS close FROM index_raw WHERE index_code = 'KOSDAQ' ORDER BY trade_date, revision DESC")}, dtype=float)
    price = [np.asarray(c.parts["kospi"], dtype=float), kosdaq.reindex(days).to_numpy()]
    rows = [{"symbol": None, "name": n, "us": False, "value": None, "group": None} for n in ("코스피", "코스닥")]
    left = []
    for h in mine:
        row = {"symbol": h["symbol"], "name": h["name"], "us": False, "value": h["value"], "group": group.get(h["symbol"])}
        if h["symbol"] in where:
            price.append(np.asarray(c.parts["close"][:, where[h["symbol"]]], dtype=float))
            rows.append(row)
        else:
            left.append(row | {"why": "시세 자료 없음"})
    won = data.level(series(conn, "USDKRW"), days, cat.DRIVER["USDKRW"]) if abroad else None
    bars = {r["symbol"]: r["bars"] for r in conn.execute("SELECT symbol, bars FROM us_bars WHERE symbol = ANY(%s)", (list(abroad),))}
    for s, h in abroad.items():
        row = {"symbol": s, "name": h["name"], "us": True, "value": round(h["value"] * h["rate"]), "group": "미국 주식"}
        if s not in bars or won is None or not np.isfinite(won).any():
            left.append(row | {"why": "일봉 자료 없음" if s not in bars else "환율 자료 없음"})
            continue
        # 한국 거래일 저녁에 아는 값은 그 전날 밤 뉴욕 종가다. S&P500과 같은 날짜로 맞춘다
        close = pd.Series([b[4] for b in bars[s]], pd.to_datetime([b[0] for b in bars[s]]), dtype=float)
        price.append(data.level(close, days, cat.DRIVER["SPX"]) * won)
        rows.append(row)
    last = conn.execute("SELECT max(at) AS at FROM us_daily").fetchone()["at"]
    return World(days, {k: v for k, v in data.drivers(conn, days).items() if k in {d.id for d in DRIVERS}}, np.column_stack(price), rows, left,
                 now["body"]["cash"] if now else 0, {"kr": now and now["at"].astimezone(KST).isoformat(), "us": last and last.astimezone(KST).isoformat()})


def _groups(c) -> dict[str, str]:
    """조건 검색 묶음에 적힌 종목마다의 업종"""
    names, col = c.info["options"]["group"], c.parts["col"]
    known = np.isfinite(c.parts["f:group"])
    out = np.full(len(c.info["symbols"]), -1)
    out[col[known]] = c.parts["f:group"][known]
    return {s: names[g] for s, g in zip(c.info["symbols"], out, strict=True) if g >= 0}


def series(conn, name: str) -> pd.Series:
    got = conn.execute("SELECT obs_date, value::float8 AS v FROM macro_latest WHERE series = %s ORDER BY obs_date", (name,)).fetchall()
    return pd.Series([r["v"] for r in got], pd.to_datetime([r["obs_date"] for r in got]), dtype=float)


# ───────────── 5. 답 ─────────────
def shown(d: cat.Driver, v: float) -> float:
    """계산에 쓰는 크기 → 화면의 크기. 금리는 %p, 나머지는 비율"""
    return float(v) if d.diff else float(np.expm1(v))


def ready(w: World) -> dict[str, dict]:
    """고를 수 있는 요소와, 기간마다의 평소 크기·과거 최대"""
    out = {}
    for d in DRIVERS:
        v = w.x.get(d.id)
        if v is None or np.isfinite(v[-WINDOW:]).sum() < MIN_DAYS:
            continue
        sizes = {}
        for h in DAYS:
            s = spans(v, h)
            sizes[str(h)] = {"sd": float(np.nanstd(s[-WINDOW:])), "up": shown(d, np.nanmax(s)), "down": shown(d, np.nanmin(s))}
        out[d.id] = sizes
    return out


def parse(w: World, h: int, moves: list[dict]) -> tuple[list[cat.Driver], np.ndarray]:
    if h not in DAYS:
        raise BadScenario("기간은 1, 5, 20거래일만 가능")
    if not 1 <= len(moves) <= MOST or len({m["id"] for m in moves}) < len(moves):
        raise BadScenario(f"서로 다른 요인 1~{MOST}개 필요")
    able, picked, sizes = ready(w), [], []
    for m in moves:
        d, v = cat.DRIVER.get(m["id"]), m["size"]
        if d is None or d not in DRIVERS or d.id not in able:
            raise BadScenario(f"{d.name if d else '선택한 요인'}: 수집한 자료 없음")
        if not np.isfinite(v) or v == 0 or not (abs(v) <= 5 if d.diff else -0.5 <= v <= 1):
            raise BadScenario(f"{d.name}: 입력 범위 {'±5%p' if d.diff else '−50%~+100%'} (0 제외)")
        picked.append(d)
        sizes.append(v if d.diff else np.log1p(v))
    return picked, np.array(sizes, dtype=float)


def answer(w: World, h: int, moves: list[dict]) -> dict:
    picked, x = parse(w, h, moves)
    ids, T = [d.id for d in picked], len(w.days)
    X = w.moves(ids, h)
    recent = np.where((np.arange(T) >= T - WINDOW)[:, None], X, np.nan)
    y, size = returns(w.price, h), T // block_days(h) + 1
    fits = [fit(y[:, i], recent, h, size) for i in range(len(w.rows))]
    rows, left = [], [dict(r) for r in w.left]
    for r, f in zip(w.rows, fits, strict=True):
        if f is None:
            if r["value"] is not None:
                left.append(r | {"why": f"시세 {max(MIN_DAYS, MIN_BLOCKS * block_days(h))}거래일 이상 필요"})
            continue
        mid = float(x @ f.b)
        se, edge = band(x, f.pull, f.blocks, f.e, f.slack)
        rows.append(r | {"b": mid, "se": float(se[0]), "low": max(-1.0, mid + edge[0, 0]), "high": mid + edge[0, 1], "n": len(f.t), "parts": (x * f.b).tolist()})
    like = similar(X, x, h)
    own, share = w.basket(h)
    warn = []
    for d, v, col in zip(picked, x, X.T, strict=True):
        most = np.nanmax(col * np.sign(v))
        if abs(v) > most:
            warn.append({"kind": "size", "id": d.id, "name": d.name, "most": shown(d, most * np.sign(v)) if most > 0 else None})
    if len(like) < FEW:
        warn.append({"kind": "few", "n": len(like)})
    return {
        "days": h, "as_of": w.days[-1].date(), "from": w.days[int(np.flatnonzero(np.isfinite(X).all(axis=1))[0])].date(), "moves": [{"id": d.id, "name": d.name, "diff": d.diff, "size": shown(d, v)} for d, v in zip(picked, x, strict=True)],
        "total": _total(w, fits, x), "rows": rows, "left": left, "warn": warn, "others": _others(w, recent, x, ids, h, size), "check": checked(own, X, h) if w.held.any() else None,
        "similar": {"n": len(like), "rows": [{"from": w.days[max(t - h, 0)].date(), "to": w.days[t].date(), "moves": [shown(d, v) for d, v in zip(picked, X[t], strict=True)],
                                             "kospi": _num(y[t, 0]), "own": _num(own[t]), "share": float(share[t])} for t in like[:SHOWN]],
                    **_told([own[t] for t in like if np.isfinite(own[t])])}}


def _num(v: float) -> float | None:
    return float(v) if np.isfinite(v) else None


def _told(got: list[float]) -> dict:
    return {"known": len(got), "mid": float(np.median(got)) if got else None, "fell": int(sum(v < 0 for v in got))}


def _total(w: World, fits: list[Fit | None], x: np.ndarray) -> dict | None:
    """보유 종목 합계. 가운데 값은 종목의 합과 같고, 범위는 종목들이 함께 움직인 정도까지 넣는다."""
    own = [(r["value"], f) for r, f in zip(w.rows, fits, strict=True) if r["value"] and f is not None]
    if not own:
        return None
    value = float(sum(v for v, _ in own))
    parts = sum(v * x * f.b for v, f in own)
    both = own[0][1].t
    for _, f in own[1:]:
        both = np.intersect1d(both, f.t, assume_unique=True)
    rest = sum(v * f.e[np.searchsorted(f.t, both)] for v, f in own)
    pull, blocks = sum(v * f.pull for v, f in own), min(f.blocks for _, f in own)
    mid = float(parts.sum())
    if len(both) < MIN_DAYS // 2:                  # 함께 거래된 날이 적으면 어긋나는 몫을 믿을 수 없다. 모두 같은 쪽으로 간다고 본다
        edge = np.sum([v * band(x, f.pull, f.blocks, f.e, f.slack)[1] for v, f in own], axis=0)
        se = np.sqrt(((x @ pull) ** 2).sum(keepdims=True))
    else:
        se, edge = band(x, pull, blocks, rest - rest.mean(), max(f.slack for _, f in own))
    return {"value": value, "won": mid, "se": float(se[0]), "low": max(-value, mid + edge[0, 0]), "high": mid + edge[0, 1], "parts": parts.tolist(), "cash": w.cash,
            "all": float(sum(r["value"] or 0 for r in [*w.rows, *w.left]))}


def _others(w: World, X: np.ndarray, x: np.ndarray, ids: list[str], h: int, size: int) -> list[dict]:
    """고르지 않은 요소가 그때 평균 얼마나 함께 움직였는지. 결과에 이미 들어 있다."""
    out = []
    for d in DRIVERS:
        if d.id in ids or d.id not in w.x or (f := fit(spans(w.x[d.id], h), X, h, size)) is None:
            continue
        mid, se = float(x @ f.b), float(np.sqrt(((x @ f.pull) ** 2).sum()))
        if abs(mid) > 1.96 * se:
            out.append({"id": d.id, "name": d.name, "diff": d.diff, "size": shown(d, mid), "times": abs(mid) / max(float(f.e.std()), 1e-12)})
    return sorted(out, key=lambda r: -r["times"])


# ───────────── 6. 첫 화면과 쏠림 ─────────────
def page(conn, shelf) -> dict:
    try:
        w = load(conn, shelf)
    except NoData:
        return {"as_of": None}
    able, sure = ready(w), confirmed(conn, w)
    return {"as_of": w.days[-1].date(), "from": w.days[0].date(), "window": WINDOW, "at": w.at,
            "drivers": [{"id": d.id, "name": d.name, "bucket": d.bucket, "diff": d.diff, "sizes": able.get(d.id), "sure": sure.get(d.id, [])} for d in DRIVERS],
            "held": int(w.held.sum()) + len(w.left), "risk": risk(w)}


def confirmed(conn, w: World) -> dict[str, list[str]]:
    """영향 요인 검증에서 확인된 관계 가운데 내 보유 업종과 코스피에 걸리는 것"""
    mine = [cat.KOSPI, *{r["group"] for r in w.rows if r["group"]}]
    out: dict[str, list[str]] = {}
    for r in conn.execute("SELECT driver, target FROM factor_hypo WHERE kind = 'SENS' AND horizon = 0 AND cond IS NULL AND status = '확인' AND target = ANY(%s) ORDER BY target", (mine,)):
        out.setdefault(r["driver"], []).append(r["target"])
    return out


def risk(w: World, h: int = 5) -> dict | None:
    """보유 종목이 어디에 쏠려 있고 무엇에 가장 크게 기대는지. 요소마다 평소 크기로 하나씩 움직여 본 것이라 서로 더하지 않는다."""
    if not w.held.any():
        return None
    known = [r for r in w.rows if r["value"]]
    everything = known + [r for r in w.left if r["value"]]
    total = sum(r["value"] for r in everything)
    if not total:
        return None
    groups: dict[str, float] = {}
    for r in everything:
        groups[r["group"] or "업종 미분류"] = groups.get(r["group"] or "업종 미분류", 0) + r["value"]
    top, group = max(everything, key=lambda r: r["value"]), max(groups, key=groups.get)
    y, _ = w.basket(h)
    T, lean = len(w.days), []
    size = T // block_days(h) + 1
    for d in DRIVERS:
        if d.id not in w.x:
            continue
        x = w.moves([d.id], h)
        x = np.where((np.arange(T) >= T - WINDOW)[:, None], x, np.nan)
        if (f := fit(y, x, h, size)) is None:
            continue
        sd = float(np.nanstd(x))
        lean.append({"id": d.id, "name": d.name, "diff": d.diff, "size": shown(d, sd), "b": float(f.b[0] * sd), "se": float(np.sqrt((f.pull[0] ** 2).sum()) * sd)})
    r = pd.DataFrame(returns(w.price[-250:, w.held], 1)).corr(min_periods=120).to_numpy()
    pairs = r[np.triu_indices(len(r), 1)]
    pairs = pairs[np.isfinite(pairs)]
    return {"top": {"name": top["name"], "share": top["value"] / total}, "group": {"name": group, "share": groups[group] / total}, "groups": len(groups), "corr": float(pairs.mean()) if len(pairs) else None,
            "lean": sorted(lean, key=lambda v: -abs(v["b"]))}


# ───────────── 7. 명령 ─────────────
def told(conn, shelf, words: list[str], h: int, out=print) -> bool:
    """`stockdash scenario USDKRW=3 WTI=10 US10Y=0.3 --days 5`. 비율은 %, 금리는 %p로 적는다."""
    try:
        w = load(conn, shelf)
        if not words:
            able = ready(w)
            for d in DRIVERS:
                out(f"  {d.id:<11}{d.name}" + ("" if d.id in able else "  (수집한 자료 없음)"))
            return True
        moves = []
        for word in words:
            name, _, v = word.partition("=")
            d = cat.DRIVER.get(name.upper())
            moves.append({"id": name.upper(), "size": float(v) / (1 if d and d.diff else 100)})
        a = answer(w, h, moves)
    except NoData:
        out("시세 묶음이 없습니다. `stockdash screen`을 먼저 실행하세요")
        return False
    except BadScenario as e:
        out(str(e))
        return False
    except ValueError:
        out("크기는 숫자로 적습니다. 예: USDKRW=3 WTI=10 US10Y=0.3")
        return False
    say = lambda v, d=None: f"{v:+.2f}%p" if d else f"{v:+.1%}"
    out(f"{a['as_of']} 자료, {h}거래일 동안 " + ", ".join(f"{m['name']} {say(m['size'], m['diff'])}" for m in a["moves"]))
    if t := a["total"]:
        out(f"  보유 종목 합계  {say(t['won'] / t['value'])}  (80% 범위 {say(t['low'] / t['value'])} ~ {say(t['high'] / t['value'])})")
    for r in sorted(a["rows"], key=lambda r: (r["value"] is None, r["b"])):
        out(f"  {r['name']}  {say(r['b'])}  ({say(r['low'])} ~ {say(r['high'])})")
    for r in a["left"]:
        out(f"  {r['name']}  계산 제외: {r['why']}")
    for v in a["warn"]:
        out(f"  ! {v['name']}: 과거 최대 변동을 넘었습니다" if v["kind"] == "size" else f"  ! 비슷한 과거 {v['n']}번뿐입니다" if v["n"] else "  ! 비슷한 과거가 없습니다. 관계를 연장한 값입니다")
    if a["check"]:
        out(f"  과거에 범위 안에 든 비율 {a['check']['cover']:.0%} (목표 80%)")
    out("  일어날 가능성이 아니라 과거에 함께 움직인 정도입니다")
    return True
