"""학습에 쓰는 자료를 (거래일 × 종목) 표로 한 번에 읽는다.

수정가격은 '원가격 ÷ 그날까지의 조정계수 누적곱'으로 둔다. 보통의 수정주가와 비율이 같으면서
그날까지의 자료로만 정해지므로, 미래의 권리 변동이 섞일 수 없다.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime

import numpy as np
import pandas as pd

from .. import cal, universe
from ..prices import load_prices

INDEXES = ("KOSPI", "KOSDAQ")
MASTER_DAYS = 7                # 종목 파일이 이보다 오래됐으면 쓰지 않는다
GONE = 20                      # 전 종목 시세에서 이만큼 이어서 빠지면 상장폐지로 본다. 거래정지인 종목은 시세가 0인 행으로 남아 있어 여기에 걸리지 않는다


@dataclass(frozen=True)
class Panel:
    days: pd.DatetimeIndex         # 거래일. 시세가 있는 마지막 날까지
    next_day: date                 # 그다음 거래일
    symbols: np.ndarray
    f: dict[str, np.ndarray]       # 이름 → (거래일 × 종목)
    index: dict[str, np.ndarray]   # 지수 종가
    disclosures: pd.DataFrame      # day: 쓸 수 있게 되는 거래일의 번호, col, kind
    warnings: tuple[str, ...] = ()
    leaving: np.ndarray | None = None   # 그날까지 받은 마지막 종목 파일에 정리매매로 적혀 있는지 (거래일 × 종목)

    def upto(self, t: int) -> "Panel":
        """t번째 날 뒤를 지운 것. 미래 정보 검사에 쓴다."""
        after = self.days[t + 1].date() if t + 1 < len(self.days) else self.next_day
        d = self.disclosures
        return replace(self, days=self.days[:t + 1], next_day=after, f={k: v[:t + 1] for k, v in self.f.items()},
                       index={k: v[:t + 1] for k, v in self.index.items()}, disclosures=d[d["day"] <= t + 1],
                       leaving=None if self.leaving is None else self.leaving[:t + 1])

    @property
    def gone(self) -> np.ndarray:
        """그날 저녁에 상장폐지로 알 수 있었는지"""
        return gone(self.f["present"] > 0, self.leaving)


def gone(listed: np.ndarray, leaving: np.ndarray | None = None) -> np.ndarray:
    """그날까지의 자료로만 정한다. 정리매매였던 종목은 시세에서 빠진 날, 나머지는 GONE거래일째 빠진 날부터다.

    마지막으로 시세가 있던 날을 전체 자료에서 찾으면, 뒤에 거래가 다시 열리는지에 따라 과거의 결과가 달라진다.
    """
    t = np.arange(len(listed))[:, None]
    last = np.maximum.accumulate(np.where(listed, t, -1), axis=0)
    away = np.where(last >= 0, t - last, 0)
    return (away >= GONE) | ((away > 0) & leaving if leaving is not None else False)


def load(conn, last: date, since: date = date(2020, 1, 1), known_at: datetime | None = None,
         final_prices: bool = False) -> Panel:
    """known_at까지 받은 자료만 쓴다. final_prices면 시세만은 나중에 확정된 값으로 읽는다(다음 날 다시 계산할 때)."""
    prices_at = None if final_prices else known_at
    p = {"since": since, "last": last, "k": prices_at}
    seen = conn.execute("SELECT min(trade_date) AS first, array_agg(DISTINCT symbol) AS symbols FROM price_raw "
                        "WHERE trade_date BETWEEN %(since)s AND %(last)s "
                        "AND (%(k)s::timestamptz IS NULL OR received_at <= %(k)s)", p).fetchone()
    if seen["first"] is None:
        raise ValueError("저장한 시세가 없습니다")
    first, symbols = seen["first"], np.array(sorted(seen["symbols"]), dtype=str)
    days = pd.DatetimeIndex(pd.to_datetime(cal.open_days(conn, first, last)))
    f = {k: np.full((len(days), len(symbols)), np.nan) for k in
         ("open", "high", "low", "close", "diff", "volume", "value", "shares", "kosdaq", "common")}
    f["present"] = np.zeros((len(days), len(symbols)))
    rule: dict[tuple, bool] = {}
    for year in range(first.year, last.year + 1):       # 한 번에 읽으면 메모리를 6GB 넘게 쓴다
        df = load_prices(conn, min(last, date(year, 12, 31)), since=max(first, date(year, 1, 1)), known_at=prices_at)
        row, col = days.get_indexer(df["trade_date"]), np.searchsorted(symbols, df["symbol"].to_numpy(dtype=str))
        if (row < 0).any():
            raise ValueError(f"달력에는 휴장인데 시세가 있는 날이 있습니다: {df['trade_date'][row < 0].min():%Y-%m-%d}")
        if df["diff"].isna().any():
            bad = df.loc[df["diff"].isna()].iloc[0]
            raise ValueError(f"전일 대비가 없는 행이 있습니다: {bad['symbol']} {bad['trade_date']:%Y-%m-%d}")
        for k in ("open", "high", "low", "close", "diff", "volume", "value", "shares"):
            f[k][row, col] = df[k]
        f["present"][row, col] = 1
        f["kosdaq"][row, col] = np.where(df["market"].isna(), np.nan, df["market"] == "KOSDAQ")
        named = df["name"].notna().to_numpy()
        pairs = pd.MultiIndex.from_arrays([df["symbol"][named], df["name"][named]])
        rule |= {x: universe.is_common_by_rule(*x) for x in pairs.unique() if x not in rule}
        f["common"][row[named], col[named]] = [rule[x] for x in pairs]
    empty = ~(f["present"] > 0).any(axis=1)
    if empty.any():
        raise ValueError(f"시세가 통째로 빠진 거래일이 {empty.sum()}일 있습니다 (처음은 {days[empty][0]:%Y-%m-%d}). "
                         "stockdash backfill을 먼저 끝내세요")
    for k in ("open", "high", "low"):       # 거래가 없던 날은 0으로 온다
        f[k][~(f[k] > 0)] = np.nan
    _factors(f, days, symbols)
    f["kosdaq"] = _ffill(f["kosdaq"])
    f["common"], f["restricted"], notes = _kinds(conn, f["common"], days, symbols, known_at)
    f["pending"] = _pending(conn, days, symbols, known_at)
    after = cal.next_open(conn, last)
    return Panel(days, after, symbols, f, _indexes(conn, days, known_at),
                 _disclosures(conn, days, after, symbols, known_at), notes, _leaving(conn, days, symbols, known_at))


def _factors(f, days, symbols) -> None:
    """prices.with_factors()와 같은 계산. 앞 거래일은 그 종목의 시세가 있는 바로 앞날이다."""
    prev = np.vstack([np.full((1, len(symbols)), np.nan), _ffill(f["close"])[:-1]])
    f["base"] = f["close"] - f.pop("diff")
    f["factor"] = np.where(np.isnan(prev), np.where(np.isnan(f["base"]), np.nan, 1.0), f["base"] / prev)
    if (f["factor"] <= 0).any():
        t, i = np.argwhere(f["factor"] <= 0)[0]
        raise ValueError(f"기준가가 0 이하입니다: {symbols[i]} {days[t]:%Y-%m-%d}")
    f["cum"] = np.where(np.isnan(f["factor"]), np.nan, np.nan_to_num(f["factor"], nan=1.0).cumprod(axis=0))


def _ffill(a: np.ndarray) -> np.ndarray:
    return pd.DataFrame(a).ffill().to_numpy()


def _kinds(conn, by_name, days, symbols, known_at):
    """보통주인지, 거래가 제한됐는지. 그날까지 받은 종목 파일이 있으면 그것으로, 없으면 이름 규칙으로 정한다."""
    common = np.nan_to_num(_ffill(by_name))
    restricted = np.zeros_like(common)
    snaps: dict[date, list] = {}
    for r in conn.execute(
            "SELECT as_of, symbol, group_code = 'ST' AND NOT is_spac AND NOT is_preferred AS common, "
            "is_halted OR is_delisting OR is_managed AS restricted FROM security_master "
            "WHERE (%(k)s::timestamptz IS NULL OR received_at <= %(k)s) ORDER BY as_of", {"k": known_at}):
        snaps.setdefault(r["as_of"], []).append(r)
    dates, covered = list(snaps), 0
    where = {s: i for i, s in enumerate(symbols)}
    tables = {}
    for t, d in enumerate(days):
        k = np.searchsorted(dates, d.date(), side="right") - 1 if dates else -1
        if k < 0 or (d.date() - dates[k]).days > MASTER_DAYS:
            continue
        covered += 1
        if k not in tables:
            got = [r for r in snaps[dates[k]] if r["symbol"] in where]
            tables[k] = (np.array([where[r["symbol"]] for r in got], dtype=int),
                         np.array([r["common"] for r in got]), np.array([r["restricted"] for r in got]))
        i, c, x = tables[k]
        common[t, i], restricted[t, i] = c, x
    notes = () if covered == len(days) else (
        f"{len(days)}거래일 중 {len(days) - covered}일은 종목 파일이 없어 거래정지·관리종목 조건을 뺐습니다",)
    return common, restricted, notes


def _leaving(conn, days, symbols, known_at) -> np.ndarray:
    """종목마다 마지막으로 실린 종목 파일의 정리매매 표시. 폐지되면 파일에서 빠지므로 그 뒤에도 앞의 표시를 잇는다. 파일은 받은 날부터 쓴다."""
    out = np.zeros((len(days), len(symbols)), dtype=bool)
    where = {s: i for i, s in enumerate(symbols)}
    for r in conn.execute(
            "SELECT symbol, known, flag FROM (SELECT symbol, as_of, greatest(as_of, received_at::date) AS known, is_delisting AS flag, "
            "lag(is_delisting, 1, false) OVER (PARTITION BY symbol ORDER BY as_of) AS before FROM security_master "
            "WHERE %(k)s::timestamptz IS NULL OR received_at <= %(k)s) x WHERE flag <> before ORDER BY as_of", {"k": known_at}):
        if r["symbol"] in where:
            out[days.searchsorted(pd.Timestamp(r["known"])):, where[r["symbol"]]] = r["flag"]
    return out


def _pending(conn, days, symbols, known_at) -> np.ndarray:
    out = np.zeros((len(days), len(symbols)))
    where = {s: i for i, s in enumerate(symbols)}
    for r in conn.execute(
            "SELECT symbol, ex_date FROM (SELECT DISTINCT ON (symbol, ex_date) symbol, ex_date, status FROM corp_action "
            "WHERE %(k)s::timestamptz IS NULL OR received_at <= %(k)s ORDER BY symbol, ex_date, id DESC) a "
            "WHERE status = 'DETECTED' AND ex_date IS NOT NULL", {"k": known_at}):
        t = days.searchsorted(pd.Timestamp(r["ex_date"]))
        if r["symbol"] in where and t < len(days):
            out[t, where[r["symbol"]]] = 1
    return out


def _indexes(conn, days, known_at) -> dict[str, np.ndarray]:
    rows = conn.execute(
        "SELECT DISTINCT ON (index_code, trade_date) index_code, trade_date, close::float8 AS close FROM index_raw "
        "WHERE %(k)s::timestamptz IS NULL OR received_at <= %(k)s ORDER BY index_code, trade_date, revision DESC",
        {"k": known_at}).fetchall()
    out = {}
    for code in INDEXES:
        s = pd.Series({pd.Timestamp(r["trade_date"]): r["close"] for r in rows if r["index_code"] == code}, dtype=float)
        out[code] = s.reindex(days).to_numpy()
        if np.isnan(out[code]).any():
            bad = days[np.isnan(out[code])][0]
            raise ValueError(f"{code} 지수가 없는 거래일이 있습니다: {bad:%Y-%m-%d}")
    return out


def _disclosures(conn, days, next_day, symbols, known_at) -> pd.DataFrame:
    """공시 종류를 나눠 '쓸 수 있는 첫 거래일'에 놓는다."""
    calendar = days.append(pd.DatetimeIndex([pd.Timestamp(next_day)]))
    d = pd.DataFrame(conn.execute(
        "SELECT symbol, report_nm, usable_from FROM disclosure WHERE symbol = ANY(%s) AND usable_from >= %s "
        "AND usable_from <= %s AND (%s::timestamptz IS NULL OR received_at <= %s)",
        (symbols.tolist(), days[0].date(), next_day, known_at, known_at)).fetchall(),
        columns=["symbol", "report_nm", "usable_from"])
    return pd.DataFrame({
        "day": calendar.searchsorted(pd.to_datetime(d["usable_from"])),
        "col": np.searchsorted(symbols, d["symbol"].to_numpy(dtype=str)) if len(d) else np.array([], dtype=int),
        "dilution": d["report_nm"].str.contains("유상증자결정|전환사채권발행결정").astype(float),
        "report": d["report_nm"].str.contains("사업보고서|반기보고서|분기보고서").astype(float)})
