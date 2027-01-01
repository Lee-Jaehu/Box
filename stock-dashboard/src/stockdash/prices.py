"""가격 읽기와 수정주가. 원본은 고치지 않고 볼 때마다 '언제 본 것인지(as_of)'를 정해 계산한다."""

from collections.abc import Callable
from datetime import date, datetime

import pandas as pd
from psycopg.rows import tuple_row

PRICE = ["open", "high", "low", "close"]


class StaleData(Exception):
    pass


def load_prices(conn, as_of: date, since: date | None = None, known_at: datetime | None = None,
                symbols: list[str] | None = None) -> pd.DataFrame:
    """as_of까지의 원가격. 공식 시세를 쓰고, 공식 시세가 아직 없는 마지막 하루만 증권사 값으로 채운다.

    known_at을 주면 그 시각까지 받은 개정만 쓴다. 그날 실제로 알던 값을 다시 만들 때 쓴다.
    """
    p = {"as_of": as_of, "since": since or date(1900, 1, 1), "known": known_at, "symbols": symbols}
    base = """
        SELECT DISTINCT ON (symbol, trade_date) symbol, trade_date, name, market, open::float8, high::float8,
          low::float8, close::float8, diff::float8, volume::float8, value::float8, shares::float8, source, ex_code
        FROM price_raw WHERE source = %(source)s AND trade_date BETWEEN %(since)s AND %(as_of)s
          AND (%(known)s::timestamptz IS NULL OR received_at <= %(known)s)
          AND (%(symbols)s::text[] IS NULL OR symbol = ANY(%(symbols)s))
        ORDER BY symbol, trade_date, revision DESC"""
    cur = conn.cursor(row_factory=tuple_row)  # 행이 많아 dict로 받으면 메모리를 몇 배 쓴다
    rows = cur.execute(base, {**p, "source": "DATA_GO_KR"}).fetchall()
    last = conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE source = 'DATA_GO_KR' AND trade_date <= "
                        "%(as_of)s AND (%(known)s::timestamptz IS NULL OR received_at <= %(known)s)", p).fetchone()["d"]
    if last is None or last < as_of:
        gap = conn.execute("SELECT count(*) AS n FROM trading_calendar WHERE is_open AND trade_date > %s "
                           "AND trade_date <= %s", (last or p["since"], as_of)).fetchone()["n"]
        if gap > 1:
            raise StaleData(f"공식 시세가 {last}에서 멈췄습니다. {as_of}까지 {gap}거래일이 비었습니다")
        rows += cur.execute(base, {**p, "source": "KIS", "since": as_of}).fetchall() if gap else []
    df = pd.DataFrame(rows, columns=["symbol", "trade_date", "name", "market", *PRICE, "diff", "volume", "value",
                                     "shares", "source", "ex_code"])
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df.sort_values(["symbol", "trade_date"], ignore_index=True)


def with_factors(df: pd.DataFrame) -> pd.DataFrame:
    """조정계수(t) = (종가(t) − 전일대비(t)) ÷ 바로 앞 거래일의 종가. 첫 거래일은 1이다."""
    df = df.sort_values(["symbol", "trade_date"], ignore_index=True)
    if df["diff"].isna().any():
        bad = df.loc[df["diff"].isna()].iloc[0]
        raise ValueError(f"전일 대비가 없는 행이 있습니다: {bad['symbol']} {bad['trade_date']:%Y-%m-%d}")
    df["prev_close"] = df.groupby("symbol")["close"].shift()
    df["base"] = df["close"] - df["diff"]
    df["factor"] = (df["base"] / df["prev_close"]).where(df["prev_close"].notna(), 1.0)
    if (df["factor"] <= 0).any():
        bad = df.loc[df["factor"] <= 0].iloc[0]
        raise ValueError(f"기준가가 0 이하입니다: {bad['symbol']} {bad['trade_date']:%Y-%m-%d}")
    return df


def adjust(df: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """as_of에 본 수정주가. as_of 뒤의 행은 먼저 버리므로 미래의 권리 변동이 섞일 수 없다."""
    df = with_factors(df[df["trade_date"] <= pd.Timestamp(as_of)])
    # s의 배수 = s보다 뒤 날짜들의 조정계수를 모두 곱한 값
    after = df.groupby("symbol")["factor"].shift(-1).fillna(1.0)
    mult = after[::-1].groupby(df["symbol"][::-1]).cumprod()[::-1]
    out = df.copy()
    # 거래가 없던 날의 시가·고가·저가는 0으로 온다. 가격이 아니므로 비운다
    out[["open", "high", "low"]] = out[["open", "high", "low"]].where(out[["open", "high", "low"]] > 0)
    out[PRICE] = out[PRICE].mul(mult, axis=0)
    out["volume"] = out["volume"] / mult
    return out


def find_lookahead(calc: Callable[[pd.DataFrame, date], pd.DataFrame], df: pd.DataFrame, as_of: date) -> list[str]:
    """as_of 뒤의 자료를 지우고 다시 계산해 달라진 열을 돌려준다. 비어 있어야 미래 정보가 없다."""
    def upto(frame):
        out = calc(frame, as_of)
        out = out[out["trade_date"] <= pd.Timestamp(as_of)]
        return out.sort_values(["symbol", "trade_date"], ignore_index=True)

    full, cut = upto(df), upto(df[df["trade_date"] <= pd.Timestamp(as_of)])
    if len(full) != len(cut) or list(full.columns) != list(cut.columns):
        return ["(행 또는 열의 개수)"]
    return [c for c in full.columns if not full[c].equals(cut[c])]
