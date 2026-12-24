"""입력 정보 31개. t번째 날(D−1)의 값은 t번째 날까지의 자료로만 계산한다."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..universe import MIN_CLOSE, MIN_DAYS, MIN_VALUE, VALUE_DAYS
from .panel import Panel

PRICE_SET = ["ret_1", "ret_5", "ret_20", "ret_60", "mom_120_20", "dist_ma20", "dist_ma60", "pos_20", "dist_high120",
             "vol_20", "vol_ratio", "atr_pct", "range_1", "gap_1", "intraday_1", "ln_adv20", "value_surge", "adv_ratio",
             "turn_20", "amihud_20", "ln_mcap", "is_kosdaq"]
EXTRA_SET = ["mkt_ret_5", "mkt_ret_20", "mkt_vol_20", "breadth_20", "rel_ret_20", "beta_60", "disc_cnt_5", "dilution_20",
             "report_5"]
NAMES = PRICE_SET + EXTRA_SET
SETS = {"가": PRICE_SET, "가+나": NAMES}
FLAGS = {"is_kosdaq", "dilution_20", "report_5"}                       # 0과 1. 그대로 둔다
MARKET = {"mkt_ret_5", "mkt_ret_20", "mkt_vol_20", "breadth_20"}       # 그날 모든 종목이 같은 값
MARKET_DAYS = 250

LABELS = {
    "ret_1": "어제 하루 수익", "ret_5": "최근 5일 수익", "ret_20": "최근 20일 수익", "ret_60": "최근 60일 수익",
    "mom_120_20": "6개월 전부터 한 달 전까지 수익", "dist_ma20": "20일 평균과의 거리", "dist_ma60": "60일 평균과의 거리",
    "pos_20": "20일 가격 범위에서의 위치", "dist_high120": "120일 최고가와의 거리", "vol_20": "20일 변동성",
    "vol_ratio": "최근 변동성 변화", "atr_pct": "하루 가격 변동폭", "range_1": "어제 고가와 저가 차이",
    "gap_1": "어제 시가 갭", "intraday_1": "어제 장중 수익", "ln_adv20": "20일 평균 거래대금",
    "value_surge": "거래대금 증가", "adv_ratio": "거래대금 흐름", "turn_20": "20일 회전율", "amihud_20": "거래 대비 가격 충격",
    "ln_mcap": "시가총액", "is_kosdaq": "코스닥 여부", "mkt_ret_5": "코스피 5일 수익", "mkt_ret_20": "코스피 20일 수익",
    "mkt_vol_20": "코스피 변동성", "breadth_20": "20일 평균 위 종목 비율", "rel_ret_20": "시장 대비 20일 흐름",
    "beta_60": "시장과 함께 움직이는 정도", "disc_cnt_5": "최근 5일 공시 수", "dilution_20": "증자·전환사채 결정",
    "report_5": "정기보고서 제출",
}

HOW = {
    "ret_1": "종가 ÷ 1일 전 종가 − 1", "ret_5": "종가 ÷ 5일 전 종가 − 1", "ret_20": "종가 ÷ 20일 전 종가 − 1",
    "ret_60": "종가 ÷ 60일 전 종가 − 1", "mom_120_20": "20일 전 종가 ÷ 120일 전 종가 − 1",
    "dist_ma20": "종가 ÷ 20일 평균 − 1", "dist_ma60": "종가 ÷ 60일 평균 − 1", "pos_20": "(종가 − 20일 최저) ÷ (20일 최고 − 최저)",
    "dist_high120": "종가 ÷ 120일 최고 − 1", "vol_20": "하루 수익률의 20일 표준편차", "vol_ratio": "5일 변동성 ÷ 60일 변동성",
    "atr_pct": "20일 평균 실질 변동폭 ÷ 종가", "range_1": "(고가 − 저가) ÷ 종가", "gap_1": "시가 ÷ 전일 종가 − 1",
    "intraday_1": "종가 ÷ 시가 − 1", "ln_adv20": "20일 평균 거래대금의 로그", "value_surge": "거래대금 ÷ 20일 평균",
    "adv_ratio": "거래대금 5일 평균 ÷ 60일 평균", "turn_20": "거래량 ÷ 상장주식수의 20일 평균",
    "amihud_20": "수익률 크기 ÷ 거래대금의 20일 평균", "ln_mcap": "종가 × 상장주식수의 로그", "is_kosdaq": "코스닥이면 1",
    "mkt_ret_5": "코스피 5일 수익률", "mkt_ret_20": "코스피 20일 수익률", "mkt_vol_20": "코스피 하루 수익률의 20일 표준편차",
    "breadth_20": "20일 평균 위에 있는 종목의 비율", "rel_ret_20": "20일 수익률 − 소속 시장 지수의 20일 수익률",
    "beta_60": "소속 시장 지수에 대한 60일 회귀 기울기", "disc_cnt_5": "최근 5거래일의 공시 수",
    "dilution_20": "20거래일 안에 유상증자나 전환사채 결정이 있으면 1", "report_5": "5거래일 안에 정기보고서가 있으면 1",
}
KIND_TEXT = {"logit": "로지스틱 회귀", "gbm": "LightGBM", "avg": "둘의 평균"}


@dataclass(frozen=True)
class Rows:
    """대상 종목의 (날짜, 종목) 행. 날짜 순서로 놓는다."""
    t: np.ndarray          # D−1의 번호
    col: np.ndarray        # 종목 번호
    X: np.ndarray          # NAMES 순서, float32
    vol: np.ndarray        # 20일 변동성 (순위로 바꾸기 전)


def _roll(a: np.ndarray, n: int, how: str, least: int | None = None) -> np.ndarray:
    return getattr(pd.DataFrame(a).rolling(n, min_periods=least or n), how)().to_numpy()


def _lag(a: np.ndarray, n: int = 1) -> np.ndarray:
    out = np.full_like(a, np.nan)
    out[n:] = a[:-n] if len(a) > n else a[:0]
    return out


def _div(a, b):
    """0이나 0에 가까운 수로 나누면 빈 값"""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.abs(b) > 1e-12, a / b, np.nan)


def eligible(p: Panel) -> np.ndarray:
    """universe.select()와 같은 판정을 모든 날에 한 번에 한다."""
    f = p.f
    return ((f["common"] > 0) & (f["present"] > 0) & (_roll(f["present"], MIN_DAYS + 20, "sum", 1) >= MIN_DAYS - 0.5)
            & (_roll(np.nan_to_num(f["value"]), VALUE_DAYS, "sum", 1) / VALUE_DAYS >= MIN_VALUE)
            & (np.nan_to_num(f["close"]) >= MIN_CLOSE) & (_roll(f["pending"], MIN_DAYS, "sum", 1) < 0.5)
            & (f["restricted"] < 0.5))


def atr(p: Panel) -> np.ndarray:
    """20일 평균 실질 변동폭 (수정가격)"""
    c, h, lo = (p.f[k] / p.f["cum"] for k in ("close", "high", "low"))
    h, lo, prev = np.where(np.isnan(h), c, h), np.where(np.isnan(lo), c, lo), _lag(c)
    return _roll(np.maximum(h - lo, np.maximum(np.abs(h - prev), np.abs(lo - prev))), 20, "mean")


def raw_features(p: Panel, ok: np.ndarray) -> dict[str, np.ndarray]:
    f = p.f
    c, o, h, lo = (f[k] / f["cum"] for k in ("close", "open", "high", "low"))
    hi_f, lo_f = np.where(np.isnan(h), c, h), np.where(np.isnan(lo), c, lo)
    prev = _lag(c)
    ret = c / prev - 1
    value = f["value"]
    ma20, ma60 = _roll(c, 20, "mean"), _roll(c, 60, "mean")
    top, bottom = _roll(hi_f, 20, "max"), _roll(lo_f, 20, "min")
    adv20 = _roll(value, 20, "mean")
    # 증권사 값에는 상장주식수가 없다. 조정계수를 곱해 어제 값을 이어 쓴다
    shares = pd.DataFrame(f["shares"] * f["cum"]).ffill().to_numpy() / f["cum"]
    x = {
        "ret_1": ret, "ret_5": c / _lag(c, 5) - 1, "ret_20": c / _lag(c, 20) - 1, "ret_60": c / _lag(c, 60) - 1,
        "mom_120_20": _lag(c, 20) / _lag(c, 120) - 1, "dist_ma20": c / ma20 - 1, "dist_ma60": c / ma60 - 1,
        "pos_20": _div(c - bottom, top - bottom), "dist_high120": c / _roll(hi_f, 120, "max") - 1,
        "vol_20": _roll(ret, 20, "std"), "atr_pct": atr(p) / c, "range_1": (h - lo) / c, "gap_1": o / prev - 1,
        "intraday_1": c / o - 1, "ln_adv20": np.log(np.where(adv20 > 0, adv20, np.nan)), "value_surge": _div(value, adv20),
        "adv_ratio": _div(_roll(value, 5, "mean"), _roll(value, 60, "mean")),
        "turn_20": _roll(_div(f["volume"], shares), 20, "mean"),
        "amihud_20": _roll(_div(np.abs(ret), value), 20, "mean", 10),
        "ln_mcap": np.log(np.where(shares > 0, f["close"] * shares, np.nan)), "is_kosdaq": f["kosdaq"],
    }
    v60 = _roll(ret, 60, "std")
    x["vol_ratio"] = _div(_roll(ret, 5, "std"), np.where(v60 > 1e-9, v60, np.nan))
    x["vol_20"] = np.where(x["vol_20"] > 1e-9, x["vol_20"], np.nan)   # 거래정지로 20일 내내 멈춘 종목
    n = p.f["close"].shape[1]
    kospi = p.index["KOSPI"][:, None]
    k_ret = kospi / _lag(kospi) - 1
    with np.errstate(invalid="ignore"):
        above = np.where(ok & ~np.isnan(ma20), c > ma20, np.nan)
    known = (~np.isnan(above)).sum(axis=1, keepdims=True)
    market = {"mkt_ret_5": kospi / _lag(kospi, 5) - 1, "mkt_ret_20": kospi / _lag(kospi, 20) - 1,
              "mkt_vol_20": _roll(k_ret, 20, "std"),
              "breadth_20": _div(np.nansum(above, axis=1, keepdims=True), known)}
    for k, v in market.items():
        z = _div(v - _roll(v, MARKET_DAYS, "mean", 20), _roll(v, MARKET_DAYS, "std", 20))
        x[k] = np.broadcast_to(z, (len(z), n))
    own20, beta = [], []
    for code in ("KOSPI", "KOSDAQ"):
        m = p.index[code][:, None]
        mr = m / _lag(m) - 1
        own20.append(np.broadcast_to(m / _lag(m, 20) - 1, ret.shape))
        cov = _roll(ret * mr, 60, "mean") - _roll(ret, 60, "mean") * _roll(mr, 60, "mean")
        beta.append(_div(cov, _roll(mr * mr, 60, "mean") - _roll(mr, 60, "mean") ** 2))
    kq = f["kosdaq"] == 1
    x["rel_ret_20"] = x["ret_20"] - np.where(kq, own20[1], own20[0])
    x["beta_60"] = np.where(kq, beta[1], beta[0])
    d = p.disclosures
    for name, weight, window in (("disc_cnt_5", np.ones(len(d)), 5), ("dilution_20", d["dilution"], 20),
                                 ("report_5", d["report"], 5)):
        count = np.zeros((len(ret) + 1, n))
        np.add.at(count, (d["day"].to_numpy(), d["col"].to_numpy()), np.asarray(weight))
        # D(= t+1)에 쓸 수 있는 공시까지 센다
        summed = np.rint(_roll(count, window, "sum", 1))[1:]
        x[name] = summed if name == "disc_cnt_5" else (summed > 0).astype(float)
    return x


def build(p: Panel, first: int = 0) -> Rows:
    """대상 종목만 골라 종목별 값은 그날 안의 순위(−0.5~0.5)로 바꾼다."""
    ok = eligible(p)
    x = raw_features(p, ok)
    ok[:first] = False
    t, col = np.nonzero(ok)
    X = np.empty((len(t), len(NAMES)), dtype=np.float32)
    for j, name in enumerate(NAMES):
        v = x[name][t, col]
        if name not in FLAGS and name not in MARKET:
            g = pd.Series(v).groupby(t)
            n = g.transform("count").to_numpy()
            rank = g.rank().to_numpy()
            v = np.where(n > 1, (rank - 1) / np.maximum(n - 1, 1) - 0.5, np.where(np.isnan(rank), np.nan, 0.0))
        X[:, j] = v
    return Rows(t.astype(np.int32), col.astype(np.int32), X, x["vol_20"][t, col])
