"""3단계: 규칙, 특징, 정답, 구간, 학습, 백테스트, 판정. DB가 필요 없다."""

from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest
from synth import market, vanish

from stockdash.model import backtest, features, judge, learn, panel, trials
from stockdash.model.dataset import day_weights, fold, half, halves, labels
from stockdash.model.features import NAMES
from stockdash.model.rules import (
    COST,
    FEE,
    STAGES,
    Forecast,
    Holding,
    MarketRules,
    Stage,
    decide,
    entry_cap,
)

RULES = MarketRules()


@pytest.fixture(scope="module")
def p():
    return market(40, seed=3)


@pytest.fixture(scope="module")
def d(p):
    return trials.Data(p)


# ───────────── 거래 규칙 ─────────────
def test_tax_and_tick_follow_the_date():
    assert [RULES.tax(date(y, 7, 1)) for y in (2022, 2023, 2024, 2025, 2026)] == [0.0023, 0.0020, 0.0018, 0.0015, 0.0020]
    old, new = date(2023, 1, 24), date(2023, 1, 25)
    assert [RULES.tick(v, old, "KOSPI") for v in (1500, 15000, 150000)] == [5, 50, 500]
    assert [RULES.tick(v, new, "KOSPI") for v in (1500, 15000, 150000, 2000, 500000)] == [1, 10, 100, 5, 1000]
    assert RULES.tick(150000, old, "KOSDAQ") == 100
    with pytest.raises(ValueError, match="거래 규칙"):
        RULES.tax(date(2015, 1, 1))


def test_limits_and_floor():
    day = date(2026, 5, 4)
    assert RULES.limits(10_000, day, "KOSPI") == (7000, 13000)
    assert RULES.limits(9_990, day, "KOSPI") == (9990 - 2990, 9990 + 2990)      # 2,997원을 10원 단위로 내림
    assert RULES.floor(0.1 * 3 * 100_000, day, "KOSPI") == 30_000               # 소수점 오차로 깎이지 않는다
    assert entry_cap(Forecast("A", 0.01, 10_000), day, "KOSPI", RULES) == 10_050
    assert RULES.slip(2_050, day, "KOSPI") == pytest.approx(2.5 / 2050)         # 호가 절반이 0.1%보다 크다
    assert RULES.slip(49_000, day, "KOSPI") == 0.001


def test_decide():
    s = Stage(4, 2)
    f = [Forecast("A", 0.01, 100), Forecast("B", 0.02, 100), Forecast("C", 0.0, 100), Forecast("D", 0.03, 100, True),
         Forecast("H", 0.05, 100), Forecast("W", -COST, 100), Forecast("K", -COST + 1e-6, 100)]
    got = decide(f, [Holding("H", 100, 90, 5)], s)
    assert [x.symbol for x in got.buys] == ["B"] and not got.sells             # 두 자리 중 하나가 남았다
    assert decide(f, [Holding("H", 89, 90, 20)], s).sells == {"H": ["손절", "최대 보유"]}
    assert len(decide(f, [Holding("H", 89, 90, 20)], s).buys) == 1             # 팔 종목의 자리는 내일부터
    assert decide(f, [Holding("W", 100, 90, 5)], s).sells == {"W": ["신호 꺼짐"]}
    assert not decide(f, [Holding("K", 100, 90, 19)], s).sells
    assert not decide(f, [Holding("X", 100, 90, 5)], s).sells                  # 예측이 없다고 팔지 않는다
    late = decide(f, [Holding("H", 50, 90, 20, pending=True)], s)
    assert late.defers == ["H"] and not late.sells
    stopped = decide(f, [Holding("H", 89, 90, 3)], s, "SOFT_STOP")
    assert stopped.sells and not stopped.buys
    assert STAGES["SMALL"].slots == 5 and STAGES["AUTO"].slots == 10


# ───────────── 특징 ─────────────
def test_features_match_the_written_formulas(p):
    """표 계산과 따로, 정의대로 한 종목씩 계산해 견준다."""
    x = features.raw_features(p, features.eligible(p))
    f = p.f
    for t, i in ((400, 0), (900, 7), (1500, 20)):
        adj = f["cum"][t, i] / f["cum"][:t + 1, i]          # 그날 가격 기준의 수정주가
        c, o, h, lo = (f[k][:t + 1, i] * adj for k in ("close", "open", "high", "low"))
        v, r = f["value"][:t + 1, i], c[1:] / c[:-1] - 1
        tr = [max(h[-k] - lo[-k], abs(h[-k] - c[-k - 1]), abs(lo[-k] - c[-k - 1])) for k in range(1, 21)]
        m = p.index["KOSDAQ" if i % 2 else "KOSPI"][:t + 1]
        mr = m[1:] / m[:-1] - 1
        want = {"ret_1": c[-1] / c[-2] - 1, "ret_5": c[-1] / c[-6] - 1, "ret_60": c[-1] / c[-61] - 1,
                "mom_120_20": c[-21] / c[-121] - 1, "dist_ma20": c[-1] / c[-20:].mean() - 1,
                "pos_20": (c[-1] - lo[-20:].min()) / (h[-20:].max() - lo[-20:].min()),
                "dist_high120": c[-1] / h[-120:].max() - 1, "vol_20": r[-20:].std(ddof=1),
                "vol_ratio": r[-5:].std(ddof=1) / r[-60:].std(ddof=1), "atr_pct": np.mean(tr) / c[-1],
                "range_1": (h[-1] - lo[-1]) / c[-1], "gap_1": o[-1] / c[-2] - 1, "intraday_1": c[-1] / o[-1] - 1,
                "ln_adv20": np.log(v[-20:].mean()), "value_surge": v[-1] / v[-20:].mean(),
                "adv_ratio": v[-5:].mean() / v[-60:].mean(), "turn_20": np.mean((f["volume"] / f["shares"])[t - 19:t + 1, i]),
                "amihud_20": np.mean(np.abs(r[-20:]) / v[-20:]), "ln_mcap": np.log(f["close"][t, i] * f["shares"][t, i]),
                "rel_ret_20": c[-1] / c[-21] - m[-1] / m[-21], "beta_60": np.polyfit(mr[-60:], r[-60:], 1)[0]}
        for k, w in want.items():
            assert x[k][t, i] == pytest.approx(w, rel=1e-6, abs=1e-9), (k, t, i)
    k = p.index["KOSPI"]
    raw = np.array([k[s] / k[s - 5] - 1 for s in range(1000 - 249, 1001)])
    assert x["mkt_ret_5"][1000, 0] == pytest.approx((raw[-1] - raw.mean()) / raw.std(ddof=1))


def test_disclosures_count_from_the_day_they_can_be_used(p):
    one = pd.DataFrame({"day": [500], "col": [3], "dilution": [1.0], "report": [0.0]})
    x = features.raw_features(replace(p, disclosures=one), features.eligible(p))
    # D = 500에 쓸 수 있으므로 D−1 = 499의 특징부터 들어간다
    assert [x["disc_cnt_5"][t, 3] for t in (498, 499, 503, 504)] == [0, 1, 1, 0]
    assert [x["dilution_20"][t, 3] for t in (498, 499, 518, 519)] == [0, 1, 1, 0]
    assert x["report_5"].sum() == 0


def test_rank_features_are_centered(d):
    one = d.rows.X[d.rows.t == 800]
    j = NAMES.index("ret_20")
    assert one[:, j].min() == -0.5 and one[:, j].max() == 0.5 and abs(one[:, j].mean()) < 1e-6
    assert len(NAMES) == 31 and len(set(NAMES)) == 31 and set(features.LABELS) == set(NAMES)


# ───────────── 시험 1, 3: 미래 정보 ─────────────
def test_no_future_information(p):
    for t in (300, 811, 1400):
        assert trials.find_leaks(trials.calc_all, p, t) == []
        cut, full = features.build(p.upto(t)), features.build(p)
        m = full.t <= t
        assert np.array_equal(full.X[m], cut.X, equal_nan=True) and np.array_equal(full.col[m], cut.col)


def test_planted_future_information_is_caught(p):
    def bad(q):
        c = q.f["close"] / q.f["cum"]
        nxt = np.vstack([c[1:], np.full((1, c.shape[1]), np.nan)])
        last_known = q.f["cum"][-1] / q.f["cum"]                 # 맨 마지막 날 기준의 수정주가
        return {"내일 수익": nxt / c - 1, "전체 평균": c - np.nanmean(c, axis=0), "수정주가 값": q.f["close"] * last_known,
                "정상": c}
    split_after = 1 + int(np.flatnonzero(np.abs(p.f["factor"][:, 0] - 1) > 0.5)[0]) - 5
    assert trials.find_leaks(bad, p, split_after) == ["내일 수익", "전체 평균", "수정주가 값"]


# ───────────── 정답과 구간 ─────────────
def test_labels(p, d):
    c, o = p.f["close"] / p.f["cum"], p.f["open"] / p.f["cum"]
    k = int(np.flatnonzero((d.rows.t == 700) & (d.rows.col == 5))[0])
    assert d.lab.ret[k] == pytest.approx(c[705, 5] / o[701, 5] - 1)       # D = 701, 5거래일째 = 705
    assert d.lab.y[k] == float(d.lab.ret[k] > COST)
    assert d.lab.path[k] == pytest.approx(c[701:706, 5] / c[700, 5] - 1)
    last = len(p.days) - 1
    assert np.isfinite(d.lab.ret[d.rows.t == last - 5]).all() and np.isnan(d.lab.ret[d.rows.t == last - 4]).all()


def test_label_of_a_stock_that_disappears():
    q = market(10, end="2021-12-31", last="2021-12-30", splits=False)
    for v in ("open", "high", "low", "close", "factor", "cum", "value", "volume", "base"):
        q.f[v][303:, 4] = np.nan                                         # 302일이 마지막 거래일
    q.f["present"][303:, 4] = 0
    r = features.build(q)
    lab = labels(q, r)
    k = int(np.flatnonzero((r.t == 300) & (r.col == 4))[0])
    assert lab.stopped[k] and lab.ret[k] == pytest.approx(q.f["close"][302, 4] / q.f["open"][301, 4] - 1)
    assert not lab.stopped[(r.t == 290)].any()
    k = int(np.flatnonzero((r.t == 302) & (r.col == 4))[0])
    assert np.isnan(lab.ret[k]) and np.isnan(lab.y[k])                   # D에 시가가 없으면 정답이 없다


def test_folds(d):
    names = [h[0] for h in halves("2023H1", "2026H2")]
    assert names == [f"{y}H{k}" for y in range(2023, 2027) for k in (1, 2)]
    for n in names:
        f = d.fold(n)
        assert f.stop[0] - f.fit[1] == 6 and f.calib[0] - f.stop[1] == 6 and f.use[0] - f.calib[1] == 21
        # 앞 구간의 마지막 정답(D+4)이 다음 구간의 첫 D−1보다 앞이다
        assert f.fit[1] + 4 < f.stop[0] - 1 and f.calib[1] + 4 < f.use[0] - 1
        assert d.p.days[f.use[0]] == d.p.days[d.p.days >= pd.Timestamp(half(int(n[:4]), n[-1] == "2")[1])][0]
        assert 58 <= f.stop[1] - f.stop[0] + 1 <= 70
    a, b = d.fold("2026H1"), d.fold("2026H2")
    assert b.use[0] == a.use[1] + 1 and (a.fit[1] - a.fit[0]) == pytest.approx(653, abs=8)
    with pytest.raises(ValueError, match="1년"):
        fold(d.p.days, *half(2021, False))


def test_every_day_weighs_the_same():
    t = np.array([1, 1, 1, 1, 2, 3, 3])
    w = day_weights(t)
    assert [w[t == k].sum() for k in (1, 2, 3)] == pytest.approx([7 / 3] * 3) and w.mean() == pytest.approx(1)


# ───────────── 학습 ─────────────
def test_shuffled_labels_stay_inside_the_day(d):
    s = trials.shuffled(d)
    t = d.rows.t
    for day in (500, 1000):
        a, b = d.lab.ret[t == day], s.ret[t == day]
        assert not np.array_equal(a, b) and np.array_equal(np.sort(a), np.sort(b))
    assert np.array_equal(np.isnan(s.ret), np.isnan(d.lab.ret))
    ic = judge.daily_ic(t, s.ret, d.lab.ret)
    assert abs(ic.mean()) < 4 * ic.std() / len(ic) ** 0.5


def test_logistic_solves_the_penalized_problem(d):
    f = d.fold("2023H1")
    _, X, y, w = learn.part(f, "fit", d.rows, d.lab)
    m = learn.fit_logistic(features.PRICE_SET, X, y, w)

    def loss(coef, b):
        q = replace(m, coef=coef, intercept=b).predict(X)
        return -np.sum(w * (y * np.log(q) + (1 - y) * np.log(1 - q))) + (coef @ coef) / (2 * learn.LOGIT_C)

    best = loss(m.coef, m.intercept)
    rng = np.random.default_rng(0)
    for _ in range(20):
        assert loss(m.coef + rng.normal(0, 1e-3, len(m.coef)), m.intercept + rng.normal(0, 1e-3)) > best


def test_same_model_twice_and_from_the_file(d, monkeypatch):
    monkeypatch.setattr(learn, "MAX_TREES", 30)
    f = d.fold("2023H1")
    fit, stop = learn.part(f, "fit", d.rows, d.lab)[1:], learn.part(f, "stop", d.rows, d.lab)[1:]
    a, b = (learn.Average([learn.fit_logistic(NAMES, *fit), learn.fit_trees(NAMES, fit, stop, (7, 17))]) for _ in "ab")
    X = d.rows.X[-500:]
    assert learn.to_bytes({"model": a}) == learn.to_bytes({"model": b})
    c = learn.from_bytes(learn.to_bytes({"model": a}))["model"]
    assert np.array_equal(a.predict(X), b.predict(X)) and np.array_equal(a.predict(X), c.predict(X))


def test_calibration():
    rng = np.random.default_rng(0)
    n = 200_000
    z = rng.normal(0, 0.3, n)
    y = (rng.random(n) < learn.sigmoid(learn.logit(0.43) + 0.5 * z)).astype(float)
    r = 0.02 + 0.4 * z + rng.normal(0, 1, n)
    one = np.ones(n)
    raw = learn.sigmoid(z - 0.2)
    c = learn.calibrate(raw, y, r, one, raw, y, r, one)
    assert (c.base, c.m) == pytest.approx((0.43, -0.2), abs=0.005)
    assert (c.b, c.c0, c.c) == pytest.approx((0.5, 0.02, 0.4), abs=0.03)
    assert c.exp_net(np.array([learn.sigmoid(-0.2)]), np.array([0.02]))[0] == pytest.approx(
        0.02 * 5 ** 0.5 * c.c0 - COST, abs=1e-4)
    bad = learn.calibrate(raw, y, r, one, raw, 1 - y, -r, one)            # 거꾸로 맞으면 뒤집지 않고 0으로 둔다
    assert bad.b == 0 and bad.c == 0 and np.allclose(bad.prob(raw), bad.base)


def test_range_helpers():
    v, w = np.arange(10.0), np.ones(10)
    assert learn.weighted_quantile(v, w, 0.8) == 7
    q = np.array([[[-1.0, 0.0, 1.0]] * 5])
    assert learn.pinball(q, np.full((1, 5), 2.0))[0] == pytest.approx((0.1 * 3 + 0.5 * 2 + 0.9 * 1) / 3)
    s = learn.simple_range(np.array([0.02]))
    assert s[0, 4, 2] == pytest.approx(0.02 * 5 ** 0.5 * 1.28155, rel=1e-4) and s[0, 0, 1] == 0


# ───────────── 백테스트 ─────────────
def flat(days=60, n=3, price=10_000.0):
    """값이 움직이지 않는 시장. 시험마다 필요한 칸만 바꾼다."""
    q = market(n, start="2026-01-05", end="2026-06-30", last="2026-06-01", splits=False)
    q = q.upto(days - 1)
    for k in ("open", "high", "low", "close", "base"):
        q.f[k] = np.full((days, n), price)
    q.f["high"], q.f["low"] = np.full((days, n), price * 1.01), np.full((days, n), price * 0.99)    # ATR 200
    q.f["factor"], q.f["cum"] = np.ones((days, n)), np.ones((days, n))
    q.f["value"] = np.full((days, n), 1e11)
    return q


def trade(q, exp, use=(31, 50), **kw):
    """exp: (D−1, 종목) → 비용 뺀 기대"""
    keys = sorted(exp)
    t, col = (np.array([k[i] for k in keys], dtype=int) for i in (0, 1))
    return backtest.run(q, t, col, np.array([exp[k] for k in keys]), np.zeros(len(keys), bool), use, STAGES["AUTO"], RULES, **kw)


def test_one_round_trip_by_hand():
    q = flat()
    q.f["close"][31:, 0], q.f["open"][32:, 0], q.f["base"][32:, 0] = 11_000, 11_000, 11_000
    # D = 31에 사고, 34일 저녁 신호가 꺼져 35일 시가에 판다
    exp = {(t, 0): 0.01 for t in (30, 31, 32, 33)} | {(34, 0): -COST - 0.001}
    got = trade(q, exp)
    buy, sell = 10_000 * 1.001, 11_000 * (1 - 0.001)
    want = sell * (1 - FEE - 0.0020) / (buy * (1 + FEE)) - 1
    assert got.trips == pytest.approx([want]) and list(got.holds) == [5] and got.reasons == {"신호 꺼짐": 1}
    qty = int(2_000_000 / buy)
    assert got.returns.sum() * 20_000_000 == pytest.approx(want * qty * buy * (1 + FEE))
    assert trade(q, exp, slip_times=2.0).trips[0] < want - 0.0015


def test_missed_and_delayed_fills():
    q = flat(n=5)
    q.f["open"][31] = [10_060, 13_000, np.nan, 10_050, 10_000]
    q.f["factor"][31, 4] = 0.5
    got = trade(q, {(30, i): 0.01 for i in range(5)}, use=(31, 40))
    assert got.missed == {"매수 상한보다 비쌈": 1, "상한가": 1, "거래정지": 1, "권리락": 1}
    assert got.open_at_end == 1
    # 하한가로 시작한 날과 거래정지인 날에는 못 팔고 그다음 날 판다
    q = flat()
    q.f["open"][35, 0], q.f["open"][36, 0] = 7_000, np.nan
    got = trade(q, {(30, 0): 0.01, (34, 0): -0.01, (35, 0): 0.05, (36, 0): 0.05})
    assert list(got.holds) == [7] and got.reasons == {"신호 꺼짐": 1}


def test_money_from_todays_sale_waits_until_tomorrow():
    q = flat(n=2)
    stage = Stage(2_000_000, 1_000_000)
    exp = {(30, 0): 0.01, (34, 0): -0.01, (34, 1): 0.01, (35, 1): 0.01}
    t, col = np.array([k[0] for k in exp]), np.array([k[1] for k in exp])
    q.f["close"][31:, 0], q.f["open"][32:, 0], q.f["base"][32:, 0] = 21_000, 21_000, 21_000     # 한도를 넘게 올랐다
    got = backtest.run(q, t, col, np.array(list(exp.values())), np.zeros(4, bool), (31, 38), stage, RULES)
    # 35일에 0번을 팔지만 1번은 그날 못 사고 36일에 산다
    assert got.missed == {"1주도 못 삼": 1} and list(got.holds) == [5] and got.open_at_end == 1


def test_stop_and_max_hold():
    q = flat()
    q.f["close"][33, 0], q.f["close"][34:, 0] = 9_700, 9_500    # 손절 기준가는 10,010 − 2 × 200
    got = trade(q, {(30, 0): 0.01, (30, 1): 0.01}, use=(31, 55))
    assert got.reasons == {"손절": 1, "최대 보유": 1} and list(got.holds) == [5, 20]


def test_split_while_holding_changes_nothing():
    a, b = flat(), flat()
    for k in ("open", "high", "low", "close", "base"):
        b.f[k][33:, 0] = 2_000
    b.f["factor"][33, 0], b.f["cum"][33:, 0] = 0.2, 0.2
    exp = {(30, 0): 0.01, (40, 0): -0.02}
    x, y = trade(a, exp), trade(b, exp)     # 2,000원의 호가 절반(0.125%)만큼 파는 값이 조금 낮다
    assert x.trips == pytest.approx(y.trips, abs=3e-4) and np.abs(x.returns[:2] - y.returns[:2]).max() < 1e-12


def test_delisting_both_ways():
    q = flat()
    vanish(q, 0, 35)
    keep, zero = (trade(q, {(30, 0): 0.01}, (31, 59), delisted_to_zero=z) for z in (False, True))
    assert keep.trips[0] == pytest.approx(1 / 1.001 / (1 + FEE) - 1) and zero.trips[0] == -1
    assert keep.reasons == {"상장폐지": 1} and list(keep.holds) == [35 + panel.GONE - 31] and keep.unsettled == 0 and type(keep.unsettled) is int
    early = trade(q, {(30, 0): 0.01}, (31, 40), delisted_to_zero=True)                    # 아직 상장폐지로 확인하지 못했다
    assert not len(early.trips) and early.open_at_end == early.unsettled == 1 and early.returns.sum() > -0.001
    q = replace(q, leaving=np.zeros((60, 3), dtype=bool))                                 # 정리매매로 적혀 있었으면 빠진 날 바로 안다
    q.leaving[33:, 0] = True
    got = trade(q, {(30, 0): 0.01}, (31, 40))
    assert list(got.holds) == [5] and got.reasons == {"상장폐지": 1}


def test_what_happens_after_the_end_changes_nothing():
    """검증을 끝낸 날 뒤에 거래가 다시 열리든 아니든 그날까지의 결과는 같다."""
    a, b = flat(), flat()
    vanish(a, 0, 33)
    vanish(b, 0, 33, 38)
    for zero in (False, True):
        x, y = (trade(q, {(30, 0): 0.01, (30, 1): 0.01}, (31, 35), delisted_to_zero=zero) for q in (a, b))
        assert np.array_equal(x.returns, y.returns) and x.reasons == y.reasons == {} and x.open_at_end == y.open_at_end == 2 and x.unsettled == y.unsettled == 1


def test_gone_is_known_only_afterwards():
    on = np.ones((60, 3), dtype=bool)
    on[10:15, 0], on[10:, 1], on[:20, 2] = False, False, False                           # 잠깐 빠짐, 계속 빠짐, 아직 상장 전
    g = panel.gone(on)
    assert not g[:, [0, 2]].any() and g[:, 1].argmax() == 9 + panel.GONE and g[9 + panel.GONE:, 1].all()
    for t in (12, 20, 40):
        assert np.array_equal(panel.gone(on[:t]), g[:t])


def test_backtest_asks_the_same_decide(d, monkeypatch):
    """시험 6: 백테스트의 판단은 날마다 decide()가 하고, 기록한 입력을 다시 넣으면 같은 답이 나온다."""
    calls = []

    def spy(*a):
        got = decide(*a)
        calls.append((a, got))
        return got
    monkeypatch.setattr(backtest, "decide", spy)
    rng = np.random.default_rng(0)
    r = d.rows
    got = backtest.run(d.p, r.t, r.col, rng.normal(-0.004, 0.004, len(r.t)), np.zeros(len(r.t), bool), (900, 1000),
                       STAGES["AUTO"], RULES)
    assert len(calls) == 101 and len(got.trips) > 100
    assert all(decide(*a) == g for a, g in calls)
    assert all(len(a[1]) + len(g.buys) <= 10 for a, g in calls)
    quiet = backtest.run(d.p, r.t, r.col, np.full(len(r.t), 0.01), np.ones(len(r.t), bool), (900, 950), STAGES["AUTO"], RULES)
    assert len(quiet.trips) == 0 and quiet.returns.sum() == 0             # b나 c가 0인 반기


# ───────────── 판정 ─────────────
def test_deflated_sharpe_paper_example():
    """Bailey·López de Prado(2014)의 예: 연 샤프 2.5, 5년, 시도 100번 → DSR 0.90"""
    sr = 2.5 / 250 ** 0.5
    luck = judge.best_by_luck((0.5 / 250) ** 0.5, 100)
    assert luck == pytest.approx(0.1132, abs=1e-4)
    from scipy.stats import norm
    assert norm.cdf((sr - luck) / judge.sharpe_error(sr, 1250, -3, 10)) == pytest.approx(0.9004, abs=5e-4)


def test_ic_newey_west_and_brier():
    t = np.repeat([1, 2, 3], 4)
    s = np.array([1, 2, 3, 4, 1, 2, 3, 4, 5, 5, 5, 5.0])
    r = np.array([1, 2, 3, 4, 4, 3, 2, 1, 1, 2, 3, 4.0])
    assert judge.daily_ic(t, s, r).tolist() == pytest.approx([1, -1, 0])
    rng = np.random.default_rng(0)
    e = rng.normal(size=20_000)
    x = np.convolve(e, np.ones(5), "valid") + 0.05
    assert judge.newey_west_t(x) < 0.55 * x.mean() / x.std() * len(x) ** 0.5     # 겹친 자료는 t가 √5배 부풀어 있다
    y = np.array([1, 0, 0, 0, 0, 0.0])
    assert judge.brier(np.array([1, 1, 1, 1, 1, 2]), y, 0.5, y) == (0.0, 0.25)


def test_overfit_probability():
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 0.01, (984, 6))
    good = noise + np.array([0.002, 0, 0, 0, 0, 0])
    pbo, loss = judge.overfit(good)
    assert pbo < 0.01 and loss < 0.01
    many = np.mean([judge.overfit(rng.normal(0, 0.01, (320, 6)))[0] for _ in range(20)])
    assert 0.35 < many < 0.65
    assert judge.overfit(np.zeros((320, 6))) == (1.0, 1.0)               # 아무것도 사지 않은 실험은 통과하지 못한다


def fake_result(mean, seed, **kw):
    r = np.random.default_rng(seed).normal(mean, 0.006, 984)
    return {"ic": 0.03, "ic_t": 4.0, "brier": 0.244, "brier_base": 0.245, "folds": [{"ic": 0.02}] * 6 + [{"ic": -0.01}] * 2,
            "returns": r.tolist(), "trips": 400, "trip_mean_slip2": 0.002} | kw


def test_verdict():
    res = {i: fake_result(0.0, i) for i in range(1, 7)}
    res[3] = fake_result(0.0012, 3)
    v = judge.judge(res, 6)
    assert v["winner"] == v["shown"] == 3 and v["trials"][3]["passed"]
    assert v["trials"][3]["sharpe"] > v["need"] > 1
    for change in ({"ic_t": 1.9}, {"brier": 0.246}, {"trips": 99}, {"trip_mean_slip2": None}, {"trip_mean_slip2": -0.001},
                   {"folds": [{"ic": 0.1}] * 4 + [{"ic": -0.1}] * 4}):
        got = judge.judge({**res, 3: res[3] | change}, 6)
        assert got["winner"] is None and got["shown"] == 3 and sum(not c["ok"] for c in got["trials"][3]["checks"]) == 1
    # 샤프 차이가 0.1 이내면 번호가 앞선 것
    twin = {**res, 2: {**res[3], "returns": (np.array(res[3]["returns"]) - 1e-5).tolist()}}
    assert judge.judge(twin, 6)["winner"] == 2
    # 여섯이 비슷하게 좋으면 PBO는 크지만 합격한다. 여섯 모두 실력이 없으면 떨어진다
    common = np.random.default_rng(5).normal(0.0008, 0.005, 984)
    good = {i: fake_result(0, 0, returns=(common + np.random.default_rng(i).normal(0, 0.002, 984)).tolist()) for i in range(1, 7)}
    same = judge.judge(good, 6)
    assert same["pbo"] > 0.05 and same["loss"] <= 0.05 and same["winner"]
    none = judge.judge({i: fake_result(0.0, i) for i in range(1, 7)}, 6)
    assert none["loss"] > 0.05 and none["winner"] is None
    need = [c["need"] for c in v["curve"]]
    assert need == sorted(need) and judge.judge(res, 500)["need"] > v["need"]
