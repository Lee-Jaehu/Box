"""시험에 쓰는 자료를 한 곳에 모은다. t번째 거래일의 값은 그날까지 알 수 있던 것으로만 만든다."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import cached_property

import numpy as np
import pandas as pd

from ..model import features, panel
from ..model.features import MARKET, NAMES, _lag, _roll
from ..model.panel import Panel, _ffill
from . import catalog as cat

STALE_OBS = 10                 # 시장 요소의 마지막 값이 이보다 오래되면(달력 날짜) 없는 것으로 본다
MIN_GROUP = 5                  # 업종 평균을 낼 때 그날 필요한 종목 수
CLIP = 5                       # 하루 변화가 표준편차의 이 배수를 넘으면 잘라서 한두 날이 결과를 정하지 못하게 한다


@dataclass(frozen=True)
class Data:
    p: Panel
    rows: features.Rows
    group: np.ndarray              # 종목마다의 묶음. 모르면 빈 글자
    x: dict[str, np.ndarray]       # 시장 요소 → 하루 변화 (거래일)
    extra: dict[str, np.ndarray]   # 수급 정보 → (거래일 × 종목)
    events: pd.DataFrame           # day, col, kind

    @cached_property
    def close(self) -> np.ndarray:
        return self.p.f["close"] / self.p.f["cum"]

    @cached_property
    def ret(self) -> np.ndarray:
        """하루 수익률. 거래가 끊긴 뒤 다시 열리면 끊기기 전 종가와 견준다."""
        prev = np.vstack([np.full((1, self.close.shape[1]), np.nan), _ffill(self.close)[:-1]])
        return self.close / prev - 1

    @cached_property
    def index(self) -> dict[str, np.ndarray]:
        return {k: v / _lag(v) - 1 for k, v in self.p.index.items()}

    @cached_property
    def own_index(self) -> np.ndarray:
        """종목마다 소속 시장 지수의 수익률"""
        return np.where(self.p.f["kosdaq"] == 1, self.index["KOSDAQ"][:, None], self.index["KOSPI"][:, None])

    @cached_property
    def ok(self) -> np.ndarray:
        out = np.zeros(self.close.shape, dtype=bool)
        out[self.rows.t, self.rows.col] = True
        return out

    @cached_property
    def groups(self) -> list[str]:
        """시험할 만큼 종목이 있는 묶음"""
        n = {g: self.ok[:, self.group == g].sum(axis=1) for g in sorted(set(self.group) - {""})}
        return [g for g, v in n.items() if (v >= MIN_GROUP).sum() >= 120]

    @cached_property
    def y(self) -> dict[str, np.ndarray]:
        """대상마다의 하루 수익률. 묶음은 전날 기준에 든 종목의 단순 평균"""
        before = np.vstack([np.zeros((1, self.ok.shape[1]), dtype=bool), self.ok[:-1]])
        r = np.where(before, self.ret, np.nan)
        out = {cat.KOSPI: self.index["KOSPI"]}
        for g in self.groups:
            v = r[:, self.group == g]
            n = np.isfinite(v).sum(axis=1)
            out[g] = np.where(n >= MIN_GROUP, np.nansum(v, axis=1) / np.maximum(n, 1), np.nan)
        return out

    @cached_property
    def moves(self) -> dict[str, np.ndarray]:
        return {k: np.clip(v, -CLIP * s, CLIP * s) for k, v in self.x.items() if (s := float(np.nanstd(v))) > 0}

    @cached_property
    def regimes(self) -> dict[str, np.ndarray]:
        """그날 아침에 알 수 있던 시장 상황. 전날까지의 값으로만 나눈다."""
        k = self.p.index["KOSPI"]
        s = pd.Series(k)
        up = s.pct_change(60).shift(1)
        vol = s.pct_change().rolling(20).std().shift(1)
        mid = vol.rolling(250, min_periods=60).median()
        out = {"UP": up > 0.05, "SIDE": up.abs() <= 0.05, "DOWN": up < -0.05, "VOL_HI": vol > mid, "VOL_LO": vol <= mid}
        for d, hi, lo in (("US10Y", "RATE_UP", "RATE_DN"), ("USDKRW", "KRW_WEAK", "KRW_STRONG")):
            if d in self.x:
                m = pd.Series(np.nan_to_num(self.x[d])).rolling(60).sum().shift(1)
                out |= {hi: m > 0, lo: m < 0}
        return {n: v.to_numpy(dtype=bool) for n, v in out.items()}

    @cached_property
    def ahead(self) -> dict[int, np.ndarray]:
        """rows마다 다음 거래일 시가에 사서 h거래일째 종가에 판 수익률. 시세가 끊기면 마지막 종가로 친다."""
        held, T = _ffill(self.close), len(self.p.days)
        opens = np.vstack([self.p.f["open"] / self.p.f["cum"], np.full((1, held.shape[1]), np.nan)])[self.rows.t + 1, self.rows.col]
        out = {}
        for h in cat.PRED_H:
            end = self.rows.t + h
            out[h] = np.where(end < T, held[np.minimum(end, T - 1), self.rows.col] / opens - 1, np.nan)
        return out

    @cached_property
    def inputs(self) -> dict[str, np.ndarray]:
        """종목 정보 → rows마다의 그날 순위(−0.5~0.5)"""
        out = {n: self.rows.X[:, j] for j, n in enumerate(NAMES) if n not in MARKET}
        for n, v in self.extra.items():
            r = by_day_rank(v[self.rows.t, self.rows.col], self.rows.t)
            if np.isfinite(r).sum() > 0:
                out[n] = r.astype(np.float32)
        return out


def by_day_rank(v: np.ndarray, t: np.ndarray) -> np.ndarray:
    g = pd.Series(v).groupby(t)
    n = g.transform("count").to_numpy()
    return np.where(n > 1, (g.rank().to_numpy() - 1) / np.maximum(n - 1, 1) - 0.5, np.nan)


def build(p: Panel, group: np.ndarray, x: dict, extra: dict, events: pd.DataFrame, first: int = 0) -> Data:
    if "TURNOVER" not in x:
        total = np.nansum(p.f["value"], axis=1)
        x = x | {"TURNOVER": np.log(np.where(total > 0, total, np.nan) / _lag(np.where(total > 0, total, np.nan)))}
    return Data(p, features.build(p, first), group, x, extra, events)


def upto(d: Data, t: int) -> Data:
    """t번째 날 뒤를 지운 것. 미래 정보 검사에 쓴다."""
    e = d.events
    return replace(d, p=(p := d.p.upto(t)), rows=features.build(p), x={k: v[:t + 1] for k, v in d.x.items()},
                   extra={k: v[:t + 1] for k, v in d.extra.items()}, events=e[e["day"] <= t])


# ───────────── DB에서 읽기 ─────────────
def load(conn, last: date, since: date = date(2020, 1, 1)) -> Data:
    p = panel.load(conn, last, since=since)
    return build(p, groups_of(conn, p.symbols), drivers(conn, p.days), flows(conn, p), events(conn, p.days, p.symbols))


def groups_of(conn, symbols) -> np.ndarray:
    """가장 최근 종목 파일의 업종. 상장폐지된 종목은 마지막으로 실린 파일의 업종을 쓴다."""
    sector, fixed = cat.load_groups()
    seen = {r["symbol"]: r["sector"] for r in conn.execute(
        "SELECT DISTINCT ON (symbol) symbol, sector FROM security_master WHERE symbol = ANY(%s) AND sector IS NOT NULL "
        "ORDER BY symbol, as_of DESC", (list(map(str, symbols)),))}
    return np.array([fixed.get(s) or sector.get(seen.get(s, ""), "") for s in map(str, symbols)], dtype=object)


def drivers(conn, days: pd.DatetimeIndex) -> dict[str, np.ndarray]:
    """시장 요소의 하루 변화를 한국 거래일에 맞춘다. 이틀 치가 몰리면(휴장) 다음 거래일에 합쳐서 들어간다."""
    rows = conn.execute("SELECT series, obs_date, value::float8 AS v FROM macro_latest WHERE obs_date BETWEEN %s AND %s ORDER BY obs_date",
                        (days[0].date() - timedelta(days=30), days[-1].date())).fetchall()
    df = pd.DataFrame(rows, columns=["series", "obs_date", "v"])
    by = {k: pd.Series(g["v"].to_numpy(), pd.to_datetime(g["obs_date"])) for k, g in df.groupby("series")}
    out = {}
    for d in cat.DRIVERS:
        s = None
        for name in d.series:
            if name in by:
                s = by[name] if s is None else s.combine_first(by[name])
        if s is not None and len(s) > 1:
            out[d.id] = align(s, days, d)
    return out


def level(s: pd.Series, days: pd.DatetimeIndex, d: cat.Driver) -> np.ndarray:
    """거래일마다 '그때까지 나온 마지막 값'. 너무 오래된 값은 비운다."""
    if not len(s):
        return np.full(len(days), np.nan)
    at = s.index.searchsorted(days, side="left" if d.before else "right") - 1
    fresh = (at >= 0) & ((days - s.index[np.maximum(at, 0)]).days <= STALE_OBS)
    return np.where(fresh, s.to_numpy()[np.maximum(at, 0)], np.nan)


def align(s: pd.Series, days: pd.DatetimeIndex, d: cat.Driver) -> np.ndarray:
    """거래일마다의 값을 앞 거래일의 것과 견준다."""
    v = level(s, days, d)
    if not d.diff:
        v = np.log(np.where(v > 0, v, np.nan))          # 2020년 4월의 원유처럼 0 아래로 간 날은 뺀다
    return v - _lag(v)


def flows(conn, p: Panel) -> dict[str, np.ndarray]:
    """수급 표를 (거래일 × 종목)으로 읽어 정보로 바꾼다. 아직 받지 않은 표는 건너뛴다."""
    raw: dict[tuple[str, str], np.ndarray] = {}
    tables: dict[str, set[str]] = {}
    for table, top, bottom, *_ in cat.FLOWS.values():
        tables.setdefault(table, set()).update(c for c in (top, bottom) if c and c != "shares")
    for table, cols in tables.items():
        names = sorted(cols)
        got = {c: np.full((len(p.days), len(p.symbols)), np.nan) for c in names}
        for year in range(p.days[0].year, p.days[-1].year + 1):
            rows = conn.execute(
                f"SELECT DISTINCT ON (symbol, trade_date) trade_date, symbol, {', '.join(f'{c}::float8' for c in names)} FROM {table} "
                "WHERE trade_date BETWEEN %s AND %s ORDER BY symbol, trade_date, revision DESC",
                (max(p.days[0].date(), date(year, 1, 1)), min(p.days[-1].date(), date(year, 12, 31)))).fetchall()
            if not rows:
                continue
            df = pd.DataFrame(rows)
            t, i = p.days.get_indexer(pd.to_datetime(df["trade_date"])), np.searchsorted(p.symbols, df["symbol"].to_numpy(dtype=str))
            i = np.minimum(i, len(p.symbols) - 1)
            good = (t >= 0) & (p.symbols[i] == df["symbol"].to_numpy(dtype=str))
            for c in names:
                got[c][t[good], i[good]] = df[c].to_numpy(dtype=float)[good]
        raw |= {(table, c): v for c, v in got.items()}
    return flow_features(p, raw)


def flow_features(p: Panel, raw: dict[tuple[str, str], np.ndarray]) -> dict[str, np.ndarray]:
    out = {}
    shares = pd.DataFrame(p.f["shares"] * p.f["cum"]).ffill().to_numpy() / p.f["cum"]
    for name, (table, top, bottom, days, how, late) in cat.FLOWS.items():
        a = raw.get((table, top))
        if a is None or np.isfinite(a).sum() < 1000:
            continue
        if how == "sum":
            b = raw[(table, bottom)]
            v = features._div(_roll(np.where(np.isfinite(b), a, np.nan), days, "sum", days // 2 + 1),
                              _roll(np.where(np.isfinite(a), b, np.nan), days, "sum", days // 2 + 1))
        else:
            v = features._div(a, shares) if bottom == "shares" else a
            v = v - _lag(v, days) if how == "diff" else v
        out[name] = _lag(v, late)
    return out


def events(conn, days: pd.DatetimeIndex, symbols: np.ndarray) -> pd.DataFrame:
    """공시를 접수한 거래일에 놓는다. 휴장일에 낸 것은 다음 거래일이다. 정정과 철회는 뺀다."""
    parts = []
    where = {str(s): i for i, s in enumerate(symbols)}
    for kind, (_, pattern) in cat.EVENTS.items():
        rows = conn.execute("SELECT DISTINCT symbol, rcept_dt FROM disclosure WHERE report_nm ~ %s AND report_nm !~ '정정|철회|취소|해지' "
                            "AND rcept_dt BETWEEN %s AND %s", (pattern, days[0].date(), days[-1].date())).fetchall()
        got = [(int(days.searchsorted(pd.Timestamp(r["rcept_dt"]))), where[r["symbol"]]) for r in rows if r["symbol"] in where]
        parts += [(t, i, kind) for t, i in dict.fromkeys(got) if t < len(days)]
    return pd.DataFrame(parts, columns=["day", "col", "kind"])
