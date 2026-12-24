from datetime import date

import pandas as pd
import pytest

from stockdash.prices import adjust, find_lookahead, with_factors

DAYS = pd.bdate_range("2026-12-01", periods=6)


def frame(closes, diffs, symbol="A", volume=1000):
    return pd.DataFrame({"symbol": symbol, "trade_date": DAYS[:len(closes)], "open": closes, "high": closes,
                         "low": closes, "close": closes, "diff": diffs, "volume": float(volume)}).astype(
        {c: float for c in ("open", "high", "low", "close", "diff")})


# 50대 1 분할: 2,650,000원 → 기준가 53,000원, 첫날 종가 51,900원
SPLIT = frame([2_600_000, 2_650_000, 51_900, 52_600], [0, 50_000, -1_100, 700])


def test_split_by_hand():
    a = adjust(SPLIT, DAYS[3].date())
    assert a["factor"].tolist() == pytest.approx([1, 1, 0.02, 1])
    assert a["close"].tolist() == pytest.approx([52_000, 53_000, 51_900, 52_600])
    assert a["volume"].tolist() == pytest.approx([50_000, 50_000, 1000, 1000])
    # 분할 전날에 본 가격은 분할을 모른다
    assert adjust(SPLIT, DAYS[1].date())["close"].tolist() == [2_600_000, 2_650_000]


def test_two_events_multiply():
    # 100% 무상증자(10,000→5,000) 뒤 2대 1 병합(5,000→10,000): 처음 가격은 다시 10,000원이 된다
    a = adjust(frame([10_000, 5_000, 10_000], [0, 0, 0]), DAYS[2].date())
    assert a["factor"].tolist() == [1, 0.5, 2]
    assert a["close"].tolist() == [10_000, 10_000, 10_000]


def test_halt_uses_last_traded_close():
    # 정지된 날의 행이 아예 없어도 마지막 거래일 종가와 비교한다
    df = SPLIT.drop(index=1).assign(close=[2_650_000.0, 51_900.0, 52_600.0])
    assert with_factors(df)["factor"].tolist() == pytest.approx([1, 0.02, 1])


def test_symbols_do_not_mix():
    df = pd.concat([SPLIT, frame([100, 110], [0, 10], symbol="B")])
    a = adjust(df, DAYS[3].date()).set_index("symbol")
    assert a.loc["B", "close"].tolist() == [100, 110]


def test_zero_ohlc_is_empty_and_missing_diff_is_an_error():
    df = SPLIT.copy()
    df.loc[0, ["open", "high", "low"]] = 0
    assert adjust(df, DAYS[3].date()).loc[0, ["open", "high", "low"]].isna().all()
    df.loc[2, "diff"] = None
    with pytest.raises(ValueError, match="전일 대비"):
        with_factors(df)


# ───────────── 미래 정보 시험 (7절 1번과 3번) ─────────────
@pytest.mark.parametrize("n", range(4))
def test_adjust_has_no_lookahead(n):
    assert find_lookahead(adjust, SPLIT, DAYS[n].date()) == []


def test_planted_leaks_are_caught():
    def tomorrow(df, as_of: date):
        return df.assign(ret=df.groupby("symbol")["close"].shift(-1) / df["close"] - 1)

    def adjusted_from_today(df, as_of):  # 흔한 실수: 마지막 날에서 본 수정주가를 과거에 쓴다
        return adjust(df, df["trade_date"].max().date())

    day = DAYS[1].date()
    assert find_lookahead(tomorrow, SPLIT, day) == ["ret"]
    assert "close" in find_lookahead(adjusted_from_today, SPLIT, day)
