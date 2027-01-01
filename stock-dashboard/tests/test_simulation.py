"""시뮬레이션 실험실. 앞날의 정보를 쓰지 않는지, 심은 관계는 찾고 없는 관계는 만들지 않는지, 계좌의 계산이 맞는지, 실험의 규칙을 우회할 수 없는지 본다."""

import json
import uuid
from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import pandas as pd
import psycopg
import pytest
from fastapi.testclient import TestClient
from synth import market as priced
from synth import store as put_prices
from synth import vanish
from test_collect import calendar
from test_screen import LAST, cube, made
from test_surge import one

from stockdash import db
from stockdash.api import create_app
from stockdash.brain import example
from stockdash.config import ROOT
from stockdash.model.panel import GONE
from stockdash.model.rules import COST, FEE, MarketRules
from stockdash.screen import fields
from stockdash.screen import nightly as screen_nightly
from stockdash.simulation import (
    config,
    dataset,
    evaluation,
    execution,
    leakage,
    montecarlo,
    portfolio,
    predictor,
    report,
    runner,
    store,
    timeline,
    universe,
)
from stockdash.simulation import ready as ready_check
from stockdash.simulation import view as lab_view
from stockdash.simulation.config import BadPlan
from stockdash.simulation.walk import Walk

SMALL = {"stocks": 60, "rounds": 50, "step": 5, "horizons": [5], "models": ["M0", "M1", "M2", "M5", "M9"], "train_years": 2, "retrain": 120, "returns": False, "surge": False,
         "ablation": False, "trading": False, "resamples": 0, "paths": 0}


@pytest.fixture(autouse=True)
def one_core(monkeypatch):
    """시험 여럿이 함께 도므로 학습 하나는 코어 하나만 쓴다."""
    monkeypatch.setattr(predictor, "THREADS", 1)


def plan(**kw):
    return config.clean(SMALL | kw)


@pytest.fixture(scope="module")
def market():
    return example.make(LAST, T=900, n=120)


@pytest.fixture(scope="module")
def full(market):
    return cube(market)


@pytest.fixture(scope="module")
def big():
    """심은 관계를 알아볼 만큼 큰 시장. 작은 학습 셋이면 충분하다"""
    d = example.make(LAST, T=1300, n=200)
    return cube(d), d.x


# ───────────── 언제, 어떤 종목 ─────────────
def test_training_ends_before_the_answer_is_known():
    t = timeline.build(1000, 120, 60, 5, 2, 60, 20)
    assert t.points[-1] == 1000 - 1 - 20 and set(np.diff(t.points)) == {5} and len(t.points) == 60
    assert [len(b.points) for b in t.blocks] == [12] * 5 and np.concatenate([b.points for b in t.blocks]).tolist() == t.points.tolist()
    for b in t.blocks:
        for h in (1, 5, 20):
            p = b.parts(h, t.first, 2)
            assert p["calib"][1] + h == b.points[0]                                 # 마지막 정답이 예측하는 날 저녁에 나온다
            assert p["stop"][1] + h == p["calib"][0] - 1 and p["fit"][1] + h == p["stop"][0] - 1
            assert p["fit"][0] == max(120, b.points[0] - 2 * timeline.YEAR)
    assert len(timeline.build(700, 120, 200, 5, 2, 60, 20).points) == 14              # 자료가 모자라면 할 수 있는 만큼만
    with pytest.raises(ValueError, match="예측할 시점이 없습니다"):
        timeline.build(600, 120, 200, 5, 2, 60, 20)


def test_sample_is_layered_and_drawn_again_each_time():
    rng = np.random.default_rng(1)
    t = np.repeat(np.arange(20), 400)
    size = np.tile(rng.permutation(400) + 1.0, 20)
    group = np.tile(np.where(np.arange(400) % 4 == 0, "반도체", "그 밖"), 20)
    tier = universe.tiers(t, size)
    assert [int((tier[:400] == k).sum()) for k in range(3)] == [100, 166, 134]        # 100위, 그리고 전체의 3분의 2까지
    assert size[:400][tier[:400] == 0].min() > size[:400][tier[:400] == 1].max()
    s = universe.sample(t, tier, group, 90, rng)
    for d in range(20):
        on = s & (t == d)
        assert [int((tier[on] == k).sum()) for k in range(3)] == [30, 30, 30]
        for k in range(3):                                                             # 업종의 비율도 규모마다 지킨다
            whole = (group[(t == d) & (tier == k)] == "반도체").mean() * 30
            assert abs((group[on & (tier == k)] == "반도체").sum() - whole) <= 1
    assert len({tuple(np.flatnonzero(s[t == d])) for d in range(20)}) == 20


def test_missing_stocks_are_kept_in_the_past(market):
    """나중에 상장폐지된 종목도 그때 있었으면 뽑힌다."""
    f = {k: v.copy() for k, v in market.p.f.items()}
    for k in ("open", "high", "low", "close", "base", "value", "volume"):
        f[k][880:, :10] = np.nan
    f["present"][880:, :10] = 0
    _, arrays, got = runner.compute(cube(replace(market, p=replace(market.p, f=f))), {}, plan(models=["M2"], stocks=120, rounds=30))
    assert got["gone"] == 10 and set(range(10)) <= set(arrays["col"][arrays["sample"]])


def test_later_prices_do_not_change_a_prediction(market):
    """어느 날 뒤의 가격, 거래, 수급, 시장 요소를 모두 뒤집어도 그날까지의 예측은 비트까지 같다."""
    D = 860
    f, rng = {k: v.copy() for k, v in market.p.f.items()}, np.random.default_rng(9)
    turn = np.exp(np.cumsum(rng.normal(0, 0.04, (900 - D, 120)), axis=0))
    for k in ("open", "high", "low", "close"):
        f[k][D:] *= turn
    f["base"][D + 1:] = f["close"][D:-1]
    f["value"][D:] *= 3
    f["volume"][D:] *= 5
    index = {k: np.r_[v[:D], v[D:] * turn[:, 0]] for k, v in market.p.index.items()}
    extra = {k: np.vstack([v[:D], -v[D:]]) for k, v in market.extra.items()}
    macro = {k: np.r_[v[:D], -v[D:]] for k, v in market.x.items()}
    a, b = cube(market), cube(replace(market, p=replace(market.p, f=f, index=index), extra=extra))
    q = plan(horizons=[5, 20], returns=True, surge=True, rounds=40)
    out = []
    for c, m in ((a, market.x), (b, macro)):
        w = dataset.build(c, m, q, dataset.plan_time(c, q))
        k = Walk(w, q, dataset.plan_time(c, q))
        k.time.blocks[:] = [x for x in k.time.blocks if x.points[-1] < D]              # 이날 앞에서 학습하고 예측한 묶음만
        out.append((k, {x: k.run(x) for x in ("up:5", "ret:20", "level:L3")}))
    (k, x), (_, y) = out
    use = k.t < k.time.blocks[-1].points[-1] + 1
    assert use.sum() > 1000
    for task in x:
        for m in x[task].score:
            assert np.isfinite(x[task].score[m][use]).all() and np.array_equal(x[task].score[m][use], y[task].score[m][use]), (task, m)
            assert np.array_equal(x[task].prob[m][use], y[task].prob[m][use]), (task, m)


# ───────────── 정답과 판정 ─────────────
def test_answers_by_hand():
    c = one([100, 100, 104, 108, 100, 90, 95, 96], opens=[100, 100, 101, 104, 108, 100, 90, 95], high=[100, 102, 105, 111.1, 108, 100, 96, 97], low=[100, 99, 101, 104, 99, 88, 90, 95])
    buy = np.array([100, 101, 104, 108, 100, 90, 95, np.nan])
    got = dataset.levels(c, buy)
    assert got["L1"][:7].tolist() == [0, 0, 1, 0, 0, 1, 0]                              # 0일 저녁: 다음 날 100에 사서 고가 102. 2일: 104에 사서 111.1
    assert got["L3"][0] == 1 and got["L3"][1] == 1 and np.isnan(got["L3"][3])           # 100에 산 뒤 111.1, 101에 산 뒤 111.1. 3일은 닷새 뒤를 아직 모른다
    assert got["D5"][0] == 1 and got["D5"][1] == 1 and got["D5"][2] == 1                # 88까지 내렸다
    w = SimpleNamespace(ret={5: np.array([COST, COST + 1e-6, np.nan])})
    assert dataset.World.up(w, 5).tolist()[:2] == [0, 1] and np.isnan(dataset.World.up(w, 5)[2])


def test_more_experiments_raise_the_bar():
    cells = lambda: [{"p": p, "ic": ic, "gain": g} for p, ic, g in ((0.001, 0.05, 0.01), (0.012, 0.04, 0.01), (0.001, -0.05, -0.01), (0.5, 0.0, 0.0), (0.002, 0.03, -0.01))]
    one_, ten = cells(), cells()
    evaluation.verdicts(one_, 1)
    evaluation.verdicts(ten, 10)
    assert [c["verdict"] for c in one_] == ["후보", "후보", "반대 방향", "근거 부족", "근거 부족"]     # 순위는 맞아도 수익이 없으면 후보가 아니다
    assert [c["q"] for c in one_] == pytest.approx([1 / 400, 0.015, 1 / 400, 0.5, 1 / 300], abs=1e-5)
    assert [c["verdict"] for c in ten] == ["후보", "근거 부족", "반대 방향", "근거 부족", "근거 부족"]
    assert evaluation.main_model(("M0", "M1", "M2", "M5", "M9")) == "M9" and evaluation.main_model(("M0", "M2", "M5")) == "M5"


def test_planted_relation_is_found(big):
    c, x = big
    parts, arrays, got = runner.compute(c, x, plan(stocks=120, rounds=120, resamples=20))
    assert got["claim"] and got["candidates"] >= 2 and got["points"] == 120
    by = {m["model"]: m for m in parts["models"]}
    assert by["M0"]["verdict"] == "비교 기준" and by["M2"]["verdict"] == "후보" and by["M2"]["ic"] > 0.05
    assert all(x["ok"] for x in parts["checks"]) and len(parts["checks"]) == 3
    assert next(r for r in parts["resample"]["rows"] if r["model"] == "M2")["above"] == 1
    assert got["predictions"] == arrays["sample"].sum() * 5 == 120 * 120 * 5


def test_nothing_is_found_where_nothing_was_planted():
    """관계가 없는 시장 여덟 개. 시장 89개로 재 보면 거짓 후보가 하나(1.1%) 나왔으므로 여덟 개에서 둘이 나오면 판정이 후해진 것이다."""
    found = []
    for seed in range(8):
        d = example.make(LAST, T=900, n=120, seed=seed, planted=False)
        found.append(runner.compute(cube(d), d.x, plan(models=["M2"], rounds=40))[2]["candidates"])
    assert sum(found) <= 1


def test_studies_of_surges_and_steps():
    d = example.make(LAST, T=900, n=120, planted=False)
    parts, _, _ = runner.compute(cube(d), d.x, plan(models=["M2", "M5"], ablation=True, surge=True))
    assert not [r for r in parts["surge"] if r.get("verdict") == "후보"]
    assert [r["code"] for r in parts["steps"]] == [s[0] for s in dataset.STEPS] and sum(r["p"] < 0.05 for r in parts["steps"] if r["p"] is not None) <= 3
    assert {r["level"] for r in parts["surge"]} == set(dataset.LEVELS) and {r["model"] for r in parts["surge"]} == {"M0", "M1", "M2", "M5", "VOL"}
    for r in parts["surge"]:
        assert r["picks"] <= 5 * r["points"] and 0 <= r["rate"] <= 1 and ("days" in r) == (r["move"] > 0 and r["hits"] > 0)


def test_each_step_uses_only_its_information():
    names = ["ret_20", "adv20", "frgn_5", "pbr", "x:USDKRW", "x:KTB3Y", "ev_RIGHTS", "rel_group_20", "mcap"]
    kinds = [dataset.kind_of(n) for n in names]
    assert kinds == ["주가", "거래량", "수급", "재무", "거시", "금리", "공시", "산업", "규모·시장"]
    used = {code: [names[i] for i in dataset.columns(names, rule)] for code, _, rule in dataset.STEPS}
    assert used["C01"] == ["ret_20"] and used["C05"] == names[:6] and used["C07"] == names[:8] and used["C08"] == names
    assert set(names) - set(used["C09"]) == {"x:KTB3Y"} and set(names) - set(used["C10"]) == {"ev_RIGHTS"}


def test_phases_use_only_the_past(market, full):
    a = dataset.phases(full, market.x)
    p = dict(full.parts)
    p["kospi"], p["close"] = p["kospi"].copy(), p["close"].copy()
    p["kospi"][700:] *= 0.5
    p["close"][700:] *= 2
    b = dataset.phases(type(full)(full.info, p), {k: np.r_[v[:700], -v[700:]] for k, v in market.x.items()})
    assert set(a) == set(dataset.PHASE_HOW) and all(np.array_equal(a[k][:700], b[k][:700]) for k in a)
    assert np.sum([a[k] for k in dataset.PHASES], axis=0).max() == 1 and not np.array_equal(a["급락장"], b["급락장"])


# ───────────── 미래 정보 점검 ─────────────
def test_a_leak_stops_the_experiment(market, full, monkeypatch):
    real = dataset.inputs

    def peek(c, macro):
        names, X = real(c, macro)
        t, col = c.parts["t"], c.parts["col"]
        later = c.parts["close"][np.minimum(t + 5, c.T - 1), col] / c.parts["close"][t, col] - 1
        return [*names, "ev_CONTRACT"], np.column_stack([X, later.astype(np.float32)])
    monkeypatch.setattr(dataset, "inputs", peek)
    with pytest.raises(runner.Leaky, match="입력 하나가 결과를 거의 맞히는지"):
        runner.compute(full, market.x, plan(models=["M2"]))


def test_late_answers_are_caught(market, full, monkeypatch):
    q = plan(models=["M2"])
    time = dataset.plan_time(full, q)
    k = Walk(dataset.build(full, market.x, q, time), q, time)
    assert leakage.times(k)["ok"]
    real = timeline.Block.parts
    monkeypatch.setattr(timeline.Block, "parts", lambda self, h, first, years: {n: (a, b + 10) for n, (a, b) in real(self, h, first, years).items()})
    assert not leakage.times(k)["ok"]


# ───────────── 가상 계좌 ─────────────
def shop(close, opens=None, high=None, low=None, *, factor=None, adv=1e12, dividends=None, kospi=None):
    """종목이 몇 개뿐인 시장. 열이 종목이고 기준가는 어제 종가다."""
    close = np.asarray(close, dtype=float)
    f = lambda v: close if v is None else np.asarray(v, dtype=float)
    T, n = close.shape
    k = np.ones((T, n)) if factor is None else np.asarray(factor, dtype=float)
    kospi = np.full(T, 100.0) if kospi is None else np.asarray(kospi, dtype=float)
    on = lambda v: np.where(np.isfinite(close), v, np.nan)
    before = np.vstack([close[:1], execution._ffill(close)[:-1]])
    got = {"open": on(f(opens)), "high": on(f(high)), "low": on(f(low)), "close": close, "base": before * k, "factor": k, "cum": np.cumprod(k, axis=0),
           "volume": on(1e6), "value": np.full((T, n), adv), "kosdaq": np.zeros((T, n))}
    return execution._finish([d.date() for d in pd.bdate_range("2026-01-05", periods=T)], [f"{i:06}" for i in range(n)], got, kospi, kospi, dividends)


def trade(p, code, signals, capital=10_000_000, **kw):
    m = execution.Market(p, MarketRules(), 1)
    return m, portfolio.run(m, execution.CODE[code], signals, (1, len(p.days) - 1), capital, 5, **kw)


def test_five_day_hold_by_hand():
    close = np.array([[10000.0]] * 3 + [[10500.0]] * 3 + [[11000.0]] * 4)
    p = shop(close, opens=np.vstack([close[:1], close[:-1]]))
    m, r = trade(p, "A", {0: [0]})
    slip_in, slip_out = m.slip(1, 0, 10000), m.slip(5, 0, 10500)
    fill = 10000 * (1 + slip_in)
    n = int(1_000_000 / fill)                                                          # 투자금의 10%, 정수 주
    spent, got = n * fill * (1 + FEE), n * 10500 * (1 - slip_out) * (1 - FEE - m.tax(5))
    assert slip_in > 0 and n == 99 and m.tax(5) > 0
    assert r.trades == [(1, 5, 0, pytest.approx(got / spent - 1), "기간")]              # 1일 시가에 사서 5거래일째 종가에 판다
    assert r.equity[-1] == pytest.approx(10_000_000 - spent + got) and r.left == 0
    assert r.equity[1] == pytest.approx(10_000_000 - spent + n * 10000)
    assert r.exposure[0] == pytest.approx(n * 10000 / r.equity[1]) and r.exposure[-1] == 0


def test_stop_comes_first_when_both_are_touched():
    flat = np.full((8, 1), 10000.0)
    high, low = flat.copy(), flat.copy() - 10
    high[3], low[3] = 11500, 9300                                                       # 같은 날 +10%와 −5%에 모두 닿았다
    _, r = trade(shop(flat, high=high, low=low), "C", {0: [0]})
    assert [(t[1], t[4]) for t in r.trades] == [(3, "손절")] and r.trades[0][3] < -0.05
    low[3] = 9990
    _, r = trade(shop(flat, high=high, low=low), "C", {0: [0]})
    assert [(t[1], t[4]) for t in r.trades] == [(3, "목표가")] and 0.09 < r.trades[0][3] < 0.10
    opens = flat.copy()
    opens[3], low[3] = 9000, 8900                                                       # 손절가보다 아래에서 시작하면 그 값에 판다
    _, r = trade(shop(flat, opens=opens, high=high, low=low), "C", {0: [0]})
    assert r.trades[0][3] < -0.10


@pytest.mark.parametrize("code", ["D", "E"])
def test_repeat_pick_still_checks_previous_window(code):
    """연속 선정일에도 전날까지 등록된 신호의 조건을 확인한다."""
    flat = np.full((24, 1), 10000.0)
    flat[21:] = 10200
    p = shop(flat, opens=np.full_like(flat, 10000.0))
    p.volume[21, 0] = 3e6
    _, once = trade(p, code, {20: [0]})
    _, again = trade(p, code, {20: [0], 21: [0]})
    assert once.left == again.left == 1
    np.testing.assert_array_equal(once.equity, again.equity)
    assert again.turnover[21] > 0 and np.count_nonzero(again.turnover) == 1


def test_limit_needs_evidence_of_fill():
    flat = np.full((3, 1), 10000.0)
    p = shop(flat, opens=flat + 100, high=flat + 100)
    p.low[1, 0] = np.nan
    _, r = trade(p, "C", {0: [0]})
    assert not r.left and not r.trades and r.missed == {"저가 미수신": 1}
    p.open[1, 0] = 9900                       # 시가 자체가 지정가보다 낮으면 매수 가능
    _, r = trade(p, "C", {0: [0]})
    assert r.left == 1
    p.held[0, 0] = np.nan
    _, r = trade(p, "C", {0: [0]})
    assert not r.left and r.missed == {"전일 종가 미수신": 1}


def test_limit_order_needs_the_price_to_come_down():
    flat = np.full((8, 1), 10000.0)
    up = flat + 100
    _, r = trade(shop(flat, opens=up, high=up, low=flat), "C", {0: [0]})                # 저가가 지정가와 같으면 체결됐다고 볼 수 없다
    assert not r.trades and r.missed == {"지정가에 닿지 않음": 1}


def test_orders_that_could_not_be_filled():
    T = 9
    close = np.column_stack([np.full(T, 10000.0), np.full(T, 13000.0), np.full(T, 2_000_000.0), np.full(T, 10000.0)])
    close[0, 1] = 10000.0
    close[1, 3] = np.nan                                                                 # 사려는 날 거래정지
    _, r = trade(shop(close), "A", {0: [1, 2, 3, 0]})
    assert r.missed == {"상한가 시작": 1, "한 주가 비중보다 비쌈": 1, "거래정지": 1} and [t[2] for t in r.trades] == [0]
    _, r = trade(shop(close[:, :1], adv=2e5), "A", {0: [0]})                             # 하루 거래대금의 정해진 몫보다 많이 살 수 없다
    assert r.missed == {"거래대금 부족": 1}


def test_no_credit_no_double_buying_ten_names():
    T, n = 30, 16
    p = shop(np.full((T, n), 10000.0))
    _, r = trade(p, "B", {d: [(i + 3 * d) % n for i in range(n)] for d in range(20)})
    held = np.zeros(T, dtype=int)
    for a, b, *_ in r.trades:
        held[a:b + 1] += 1
    assert held.max() == 10 and r.exposure.max() <= 1 and r.equity.min() > 0
    for i in range(n):                                                                   # 들고 있는 동안에는 같은 종목을 더 사지 않는다
        mine = sorted((a, b) for a, b, c, *_ in r.trades if c == i)
        assert all(b < a for (_, b), (a, _) in pairwise(mine))


def test_suspended_and_delisted():
    close = np.full((12, 1), 10000.0)
    close[5:7] = np.nan                                                                   # 팔 날 거래정지면 다시 열린 날 판다
    _, r = trade(shop(close), "A", {0: [0]})
    assert [(t[1], t[4]) for t in r.trades] == [(7, "기간")]
    close[2:] = np.nan
    close[1] = 3000.0
    p = shop(close, opens=np.full((12, 1), 3000.0))
    _, r = trade(replace(p, base=np.full((12, 1), 3000.0)), "A", {0: [0]})
    assert not r.trades and r.left == r.unsettled == 1 and r.doubt > 0                      # 끊긴 지 10거래일. 아직 들고 있는 것으로 둔다
    long = np.vstack([close, np.full((20, 1), np.nan)])
    p = shop(long, opens=np.full((32, 1), 3000.0))
    _, r = trade(replace(p, base=np.full((32, 1), 3000.0)), "A", {0: [0]})
    assert [(t[1], t[4]) for t in r.trades] == [(1 + GONE, "상장폐지")] and r.left == r.unsettled == 0
    got = portfolio.summary(r, np.zeros(31), np.arange(31))
    assert got["ret"] > -0.01 and got["ret_zero"] == pytest.approx(got["ret"] - 0.1, abs=0.002)          # 0원으로 보면 종목당 비중만큼 더 잃는다


@pytest.mark.parametrize("code", "ABCDEF")
def test_days_after_the_end_change_nothing(code):
    """끝낸 날 뒤의 시세를 모두 바꿔도 그날까지의 계좌는 같다. 거래가 다시 열렸는지도 알 수 없다."""
    q = priced(30, start="2025-01-02", end="2026-03-31", last="2026-02-27")
    rng = np.random.default_rng(3)
    for i in range(0, 30, 3):                                                                   # 셋에 하나는 중간에 빠졌다가 일부만 돌아온다
        a = int(rng.integers(60, 175))
        vanish(q, i, a, a + int(rng.integers(2, 90)))
    end, signals = 180, {t: rng.permutation(30).tolist() for t in range(40, 180, 5)}
    flat = np.full(len(q.days), 100.0)
    full, cut = execution.of_panel(q, flat), execution.of_panel(q.upto(end), flat[:end + 1])
    back = replace(q, f={k: v.copy() for k, v in q.f.items()})
    for i in range(30):
        vanish(back, i, end + 1, None)
    got = [portfolio.run(execution.Market(p, MarketRules(), 1), execution.CODE[code], signals, (41, end), 10_000_000, 5) for p in (full, cut, execution.of_panel(back, flat))]
    assert got[0].trades and np.isfinite(got[0].equity).all()
    for r in got[1:]:
        assert np.array_equal(r.equity, got[0].equity) and r.trades == got[0].trades and (r.left, r.unsettled, r.doubt) == (got[0].left, got[0].unsettled, got[0].doubt)


def test_merged_shares_do_not_make_money():
    """10주를 1주로 합치면 1주는 0.1주가 된다. 남는 주식이 없고 그만큼의 돈을 받는다."""
    close = np.full((10, 1), 10000.0)
    close[3:] = 100_000.0
    factor = np.ones((10, 1))
    factor[3] = 10
    _, r = trade(shop(close, factor=factor), "B", {0: [0]}, capital=110_000)
    fee = 110_000 - r.equity[1]
    assert 0 < fee < 50 and r.equity[-1] == pytest.approx(r.equity[1]) and r.left == 0
    assert [(t[1], t[4]) for t in r.trades] == [(3, "단주 정산")] and -0.01 < r.trades[0][3] < 0


@pytest.mark.parametrize("k", [0.1, 0.2, 0.5, 2 / 3, 0.93, 1.0, 1.5, 3.0, 7.0, 10.0, 50.0])
def test_rights_keep_the_value(k):
    """분할, 병합, 무상증자 앞뒤로 계좌의 값이 같다. 수량은 정수다."""
    close = np.full((12, 1), 10000.0)
    close[4:] = 10000.0 * k
    factor = np.ones((12, 1))
    factor[4] = k
    for capital in (110_000, 1_000_000, 10_000_000):
        _, r = trade(shop(close, factor=factor), "B", {0: [0]}, capital=capital)
        assert r.equity[4] == pytest.approx(r.equity[3], rel=1e-9)
        _, plain = trade(shop(np.full((12, 1), 10000.0)), "B", {0: [0]}, capital=capital)
        assert r.trades[0][3] == pytest.approx(plain.trades[0][3], abs=0.006)


def test_sold_today_is_not_bought_at_the_morning_price():
    """장중에 손절한 종목을 이미 지나간 시가로 다시 살 수 없다."""
    flat = np.full((10, 1), 10000.0)
    opens, low = flat.copy(), flat - 10
    low[4], opens[1:] = 9300, 9990
    _, r = trade(shop(flat, opens=opens, low=low), "C", {0: [0], 3: [0], 4: [0]})
    assert [(t[0], t[1], t[4]) for t in r.trades] == [(1, 4, "손절")] and r.left == 1
    _, again = trade(shop(flat, opens=opens, low=low), "C", {0: [0], 3: [0]})               # 손절한 날 아침의 신호는 이미 들고 있어 쓰지 않았다
    assert len(again.trades) == 1 and again.left == 0
    # 자리도 마찬가지다. 열 종목을 들고 있던 아침에는 새 종목을 살 수 없었다
    flat = np.full((10, 11), 10000.0)
    opens, low = np.full((10, 11), 9990.0), flat - 10
    low[4, 0] = 9300
    _, r = trade(shop(flat, opens=opens, low=low), "C", {0: list(range(10)), 3: [10]})
    assert r.missed == {"자리 없음": 1} and len(r.trades) == 1 and r.left == 9


def test_sold_at_the_open_is_bought_from_the_next_day():
    flat = np.full((30, 1), 10000.0)
    _, r = trade(shop(flat, opens=flat - 10, low=flat - 20), "C", {0: [0], 20: [0], 22: [0]})
    assert [(t[0], t[1], t[4]) for t in r.trades] == [(1, 21, "기간")] and r.missed == {"당일 매도 종목": 1} and r.left == 1


def test_stop_on_the_day_it_was_bought():
    flat = np.full((8, 1), 10000.0)
    opens, high, low = flat - 10, flat.copy(), flat - 20
    high[1], low[1] = 11500, 9300                                                               # 산 날 손절가까지 내려왔다. 목표가는 사기 전이었을 수 있다
    _, r = trade(shop(flat, opens=opens, high=high, low=low), "C", {0: [0]})
    assert [(t[0], t[1], t[4]) for t in r.trades] == [(1, 1, "손절")] and -0.06 < r.trades[0][3] < -0.05
    low[1] = 9900
    _, r = trade(shop(flat, opens=opens, high=high, low=low), "C", {0: [0]})
    assert not r.trades and r.left == 1


def test_dividends_and_rights():
    close = np.full((10, 1), 10000.0)
    m, plain = trade(shop(close), "A", {0: [0]})
    _, paid = trade(shop(close, dividends={3: [(0, 500.0, 4)]}), "A", {0: [0]})
    n = int(1_000_000 / (10000 * (1 + m.slip(1, 0, 10000))))
    assert paid.equity[-1] - plain.equity[-1] == pytest.approx(n * 500 * (1 - portfolio.DIVIDEND_TAX))
    assert paid.trades[0][3] > plain.trades[0][3]
    _, late = trade(shop(close, dividends={7: [(0, 500.0, 8)]}), "A", {0: [0]})           # 판 뒤의 배당은 받지 않는다
    assert late.equity[-1] == plain.equity[-1]
    half = close.copy()
    half[3:] = 5000.0                                                                      # 1주가 2주로 나뉘었다
    factor = np.ones((10, 1))
    factor[3] = 0.5
    _, split = trade(shop(half, factor=factor), "A", {0: [0]})
    assert split.equity[4] == pytest.approx(plain.equity[4]) and abs(split.trades[0][3] - plain.trades[0][3]) < 0.005


def test_random_picks_only_lose_costs():
    """오르내림이 없는 시장에서는 무작위로 산 계좌가 비용만큼 잃는다."""
    p = shop(np.full((60, 20), 10000.0))
    rows, line, best = portfolio.compare(p, MarketRules(), np.repeat(np.arange(0, 50, 5), 20), np.tile(np.arange(20), 10), np.random.default_rng(0).random(200),
                                         config.clean({"horizons": [5], "models": ["M2"], "ablation": False}), 1)
    a = next(r for r in rows if r["code"] == "A")
    each = 1 - (1 - FEE - MarketRules().tax(p.days[5])) / (1 + FEE)
    assert a["trades"] > 50 and -each - 0.004 < a["each"] < -each and a["ret"] < 0 and line["kospi_ret"] == 0
    assert a["slip"]["3"] < a["slip"]["2"] < a["slip"]["1"] and a["ret"] == a["slip"]["1"]
    assert [r["code"] for r in rows] == list("ABCDEF") and set(best) == set("ABCDEF")


# ───────────── 몬테카를로 ─────────────
def test_paths_are_drawn_in_blocks():
    rng = np.random.default_rng(0)
    x, at = montecarlo.draw(rng, [np.arange(300) / 1e6], 50)
    assert x.shape == (50, montecarlo.YEAR)
    step = np.diff(at, axis=1) % 300
    inside = np.arange(1, montecarlo.YEAR) % montecarlo.BLOCK != 0
    assert (step[:, inside] == 1).all() and (step[:, ~inside] != 1).any()                  # 20거래일은 이어서 뽑는다
    down = np.r_[np.full(150, -0.01), np.full(150, 0.01)]
    plain, worse = (montecarlo.draw(np.random.default_rng(1), [down], 2000, w)[0].mean() for w in (1.0, 2.0))
    assert abs(plain) < 0.0005 and worse < -0.002


def test_risk_numbers_by_hand():
    x = np.zeros((2, 4))
    x[0] = [0.1, -0.5, -0.1, 0.2]
    m = montecarlo.measure(x)
    assert m["lose"] == 0.5 and m["deep"] == 0.5 and m["low"] < 0 and m["high"] == pytest.approx(0, abs=0.03)
    assert m["mdd"] == pytest.approx((-0.55 + 0) / 2) and sum(m["hist"]) == 2


# ───────────── 설정 ─────────────
def test_plans_are_checked():
    p = config.clean({"models": ["M5"], "horizons": [20, 5], "name": "  내   실험 "})
    assert p.models == ("M0", "M1", "M5") and p.horizons == (5, 20) and p.name == "내 실험"      # 비교 기준은 늘 넣고, 하나뿐이면 평균을 내지 않는다
    assert config.clean({"name": "가"}).key == config.clean({"name": "나"}).key != config.clean({"seed": 8}).key
    for bad, why in (({"rounds": 5}, "시점 반복 횟수"), ({"stocks": True}, "종목 수"), ({"x": 1}, "알 수 없는 설정"), ({"models": ["M0"]}, "학습하는 모델"), ({"models": ["M7"]}, "학습하는 모델"),
                     ({"horizons": []}, "예측 기간"), ({"horizons": [2]}, "예측 기간"), ({"horizons": [[5]]}, "확인 필요"), ({"horizons": [20]}, "5거래일 예측"), ({"models": ["M2"]}, "LightGBM"),
                     ({"name": "가" * 41}, "이름"), ({"market": "NASDAQ"}, "시장"), ({"seed": -1}, "씨앗"), ({"surge": 1}, "켜고 끄는")):
        with pytest.raises(BadPlan, match=why):
            config.clean(bad)
    assert report.parse(["stocks=1,000", "horizons=1,5", "surge=off", "name=x"]) == {"stocks": 1000, "horizons": [1, 5], "surge": False, "name": "x"}
    for bad in ("stocks", "surge=네"):
        with pytest.raises(BadPlan):
            report.parse([bad])
    assert set(config.PRESETS) == {config.preset(k).name for k in config.PRESETS}
    assert config.clean(config.preset("전체").body()).expected(200) == 200 * 300 * len(config.preset("전체").models) * 6


@pytest.mark.parametrize(("have", "count", "want"), [((33, 33, 34), 100, 100), ((100, 200, 100), 100, 100), ((100, 200, 200), 500, 500), ((100, 200, 900), 1000, 1000), ((10, 20, 15), 100, 45),
                                                     ((0, 0, 400), 100, 100), ((1, 500, 1), 100, 100), ((50, 0, 51), 100, 100)])
def test_short_tiers_are_filled_from_the_others(have, count, want):
    """검토에서 드러난 것: 규모 하나가 모자라면 요청한 수를 채우지 못했다. 400종목에서 100, 500에서 500, 1,200에서 1,000을 뽑는다."""
    tier = np.repeat([0, 1, 2], have)
    t = np.repeat(np.arange(4), len(tier))
    s = universe.sample(t, np.tile(tier, 4), np.full(len(t), "x"), count, np.random.default_rng(0))
    assert [int(s[t == d].sum()) for d in range(4)] == [want] * 4
    got = universe.shares(np.array([have]), count)[0]
    spare = [g for g, h in zip(got, have, strict=True) if g < h]
    assert got.sum() == want and (not spare or max(spare) - min(spare) <= 1)                     # 남은 규모끼리는 고르게


def test_verify_stops_when_anything_is_short(market, full):
    with pytest.raises(BadPlan, match="100종목, 100회 이상"):
        config.clean(SMALL | {"mode": "verify"})
    with pytest.raises(BadPlan, match="실험 구분"):
        config.clean(SMALL | {"mode": "official"})
    assert config.preset("기준 실험").mode == "verify" and {config.preset(k).mode for k in config.PRESETS if k not in ("기준 실험", "대규모 검증")} == {"explore"}
    v = replace(plan(rounds=40), mode="verify")
    got = runner.compute(full, market.x, v)[2]
    assert got["mode"] == "verify" and got["points"] == 40 and got["stocks"] == {"wanted": 60, "low": 60, "high": 60}
    assert got["scored"] + got["dropped"] == got["predictions"] == 40 * 60 * 5 and got["apart"] == {"5": len({p // 20 for p in dataset.plan_time(full, v).points.tolist()})}
    for bad, why in ((replace(v, rounds=900), r"요청 900회, 자료로 가능한 시점 \d+회"), (replace(v, stocks=900), "적격 종목이 900종목보다 적은 시점 40회"), (replace(v, pick="all", stocks=900), "적격 종목이 100종목보다 적은")):
        if bad.pick == "all" and len(full.info["symbols"]) >= 100:
            continue
        with pytest.raises(universe.Short, match=why):
            runner.compute(full, market.x, bad)
    got = runner.compute(full, market.x, replace(v, mode="explore", rounds=900, stocks=900, models=("M0", "M1", "M2")))[2]
    assert got["points"] < got["wanted"] == 900 and got["stocks"]["high"] < 900                    # 탐색 실험은 할 수 있는 만큼 하고 모자란 것을 적는다


def test_unknown_answers_are_counted(market, full):
    """거래정지로 사지 못한 예측은 채점에서 빠지고, 빠진 수가 결과에 남는다."""
    parts = {k: v.copy() for k, v in full.parts.items()}
    q = plan(rounds=30, models=["M2"])
    at = dataset.plan_time(full, q).points[10]
    for k in ("open", "high", "low"):
        parts[k][at + 1, :] = np.nan
    got = runner.compute(type(full)(full.info, parts), market.x, q)[2]
    assert got["dropped"] >= 60 * 3 and got["scored"] + got["dropped"] == got["predictions"]


# ───────────── 등록과 실행 ─────────────
@pytest.fixture
def ready(conn, settings, market):
    calendar(conn, settings, date(2023, 1, 1), date(2027, 12, 31))
    screen_nightly.put(conn, LAST, fields.build(**made(market)))
    conn.execute("INSERT INTO trial_log (recipe, recipe_hash, hypothesis) VALUES ('{}', 'x', '시험')")
    return conn


@pytest.fixture
def web(conn, settings, tmp_path):
    app = create_app(settings, connect=lambda: nullcontext(conn), dist=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-stockdash": "1"}) as c:
        yield c


@pytest.fixture
def quick(monkeypatch):
    """실행을 흉내 내 규칙만 빨리 본다"""
    def fake(c, macro, plan, prices=None, *, before=1, after=None, folder=None, tell=lambda *_: None):
        fake.seen.append((before, after, plan))
        tell("학습", 1, 2)
        cells = [{"model": "M2", "h": 5, "ic": 0.05, "p": 0.04, "gain": 0.01, "points": 30}]
        return {"models": cells}, {}, {"first": c.day(500), "last": c.day(700), "points": 30, "mode": plan.mode, "candidates": 1, "tested": 3, "claim": {"model": "M2", "h": 5, "q": 0.01}, "main": "M9"}
    fake.seen = []
    monkeypatch.setattr(runner, "compute", fake)
    return fake


def source(market, full):
    return lambda _: (full, market.x, lambda: execution.of_cube(full))


def test_nothing_runs_before_the_official_trials(conn, settings, market, quick):
    calendar(conn, settings, date(2023, 1, 1), date(2027, 12, 31))
    with pytest.raises(BadPlan, match="예측 모델 실험 등록 후"):
        store.register(conn, plan())
    conn.execute("INSERT INTO trial_log (recipe, recipe_hash, hypothesis) VALUES ('{}', 'x', '시험')")
    with pytest.raises(BadPlan, match="조건 자료 없음"):
        store.register(conn, plan())
    with pytest.raises(BadPlan, match="급등 모델 실험 등록 후"):
        store.register(conn, plan(surge=True))
    assert not conn.execute("SELECT 1 FROM sim_run").fetchone()


def test_big_check_fits_seven_years_of_data():
    """2020년부터의 자료(1,700거래일)로 정말 채울 수 있는 크기여야 한다. 상장 130거래일이 지나야 대상이 된다"""
    p = config.clean(config.preset("대규모 검증").body())
    t = timeline.build(1700, 130, p.rounds, p.step, p.train_years, p.retrain, max(p.horizons))
    assert len(t.points) == p.rounds >= config.VERIFY and p.stocks >= config.VERIFY and p.mode == "verify" and p.trading
    assert t.points[0] - 130 >= p.train_years * timeline.YEAR


def test_ready_names_what_is_missing(ready, collector, market, monkeypatch, capsys):
    """막힌 줄마다 다음 명령을 말하고, 다 채워진 뒤에만 실행 가능하다고 한다."""
    ask = lambda *a: (report.main(collector(datetime(2027, 2, 25, 9)), SimpleNamespace(step="ready", what="기준 실험", set=["step=2", "train_years=2", *a])), capsys.readouterr().out)
    ok, text = ask()
    assert not ok and "✗ 공식 시세 없음" in text and "stockdash backfill" in text
    q = priced(n=4, start="2026-06-01", end="2027-03-31", last=str(LAST), splits=False)
    monkeypatch.setattr(ready_check, "FIRST_DAY", q.days[0].date())
    hole = len(q.days) - 40
    put_prices(ready, q, [d for d in range(len(q.days)) if d != hole])
    ok, text = ask()
    assert not ok and f"빠진 날 1일: {q.days[hole].date()}" in text and "사라진 종목이 하나도 없음" in text
    vanish(q, 3, 0)                            # 빠진 날을 채운다. 넷째 종목은 처음부터 끝까지 지운다
    put_prices(ready, q, [hole])
    assert "빠진 날" not in ask()[1]
    ready.execute("INSERT INTO price_raw (source, trade_date, symbol, name, market, open, high, low, close, diff, volume, value, shares, revision, payload_hash) "
                  "SELECT source, trade_date, '999990', '사라진 종목', market, open, high, low, close, diff, volume, value, shares, revision, payload_hash FROM price_raw WHERE symbol = '000000' AND trade_date = %s", (q.days[5].date(),))
    ok, text = ask()
    assert ok and "지금은 거래되지 않는 종목 1개 포함" in text and 'stockdash sim run "기준 실험" --set step=2 --set train_years=2' in text and "✗" not in text
    ok, text = ask("rounds=1000")
    assert not ok and "검증 실험 불가" in text
    ready.execute("DELETE FROM screen_set")
    ok, text = ask()
    assert not ok and "✗ 조건 자료 없음" in text and "stockdash screen" in text


def test_a_registered_run_cannot_be_changed(ready, market, full, tmp_path, quick, monkeypatch):
    a = store.register(ready, plan())
    with pytest.raises(BadPlan, match="같은 설정"):
        store.register(ready, plan(name="이름만 다름"))
    for q in ("UPDATE sim_run SET plan = '{}'", "UPDATE sim_run SET before = 1, plan_hash = 'y'", "DELETE FROM sim_run", "TRUNCATE sim_run CASCADE"):
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(q)
    b = store.register(ready, plan(stocks=70))
    assert runner.waiting(ready) == a and runner.execute(ready, a, tmp_path, source(market, full))
    assert quick.seen[0][:2] == (1, None)
    for q in ("UPDATE sim_run SET summary = '{}' WHERE status = 'DONE'", "UPDATE sim_result SET body = '{}'", "DELETE FROM sim_result", "TRUNCATE sim_result"):
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(q)
    monkeypatch.setattr(timeline, "STOP", 80)                                               # 등록한 뒤 코드의 설정을 바꾸면 그 실험은 실행하지 않는다
    assert not runner.execute(ready, b, tmp_path, source(market, full))
    assert "코드의 설정이 달라짐" in ready.execute("SELECT error FROM sim_run WHERE id = %s", (b,)).fetchone()["error"]
    monkeypatch.undo()
    assert ready.execute("SELECT before FROM sim_run WHERE id = %s", (store.register(ready, plan(stocks=80)),)).fetchone()["before"] == 2      # 실패한 것은 세지 않는다


def test_asks_are_handled_in_order(ready, collector, market, full, quick):
    c = collector(datetime(2027, 2, 24, 23, 0))
    for body in ({"rounds": 1}, {"horizons": [20], "trading": True}):
        with pytest.raises(BadPlan):
            store.ask(ready, "START", body)
    for body in ({}, {"run": "1"}, {"run": True}, {"run": 1, "x": 2}):
        with pytest.raises(BadPlan, match="실험 번호"):
            store.ask(ready, "CANCEL", body)
    with pytest.raises(BadPlan, match="알 수 없는"):
        store.ask(ready, "DROP", {})
    store.ask(ready, "START", SMALL)
    store.ask(ready, "START", SMALL | {"name": "또"})
    store.ask(ready, "START", SMALL | {"stocks": 70})
    store.ask(ready, "CANCEL", {"run": 2})
    store.ask(ready, "CONFIRM", {"run": 1})
    assert runner.drain(c, source(market, full)) == 1
    done = ready.execute("SELECT ok, result, run_id FROM sim_ask ORDER BY id").fetchall()
    assert [x["ok"] for x in done] == [True, False, True, True, False] and "같은 설정" in done[1]["result"] and "끝난 연구 실험이 아님" in done[4]["result"]
    assert [r["status"] for r in ready.execute("SELECT status FROM sim_run ORDER BY id")] == ["DONE", "CANCELED"]
    for i in range(20):
        store.ask(ready, "CANCEL", {"run": i + 50})
    with pytest.raises(BadPlan, match="처리하지 않은 요청"):
        store.ask(ready, "CANCEL", {"run": 99})


def test_stopped_run_continues_where_it_was(ready, market, full, tmp_path, monkeypatch):
    """꺼졌다 켜지면 끝낸 학습은 다시 하지 않고, 결과는 처음부터 한 번에 한 것과 같다. 취소하면 저장한 학습을 지운다."""
    q = plan(models=["M2", "M5"], rounds=40, retrain=60)
    whole = runner.compute(full, market.x, q, before=1)
    run, real, count = store.register(ready, q), Walk._block, []

    def stop_at(n):
        def block(self, *a):
            if len(count) == n:
                raise KeyboardInterrupt
            count.append(1)
            return real(self, *a)
        return block
    monkeypatch.setattr(Walk, "_block", stop_at(2))
    with pytest.raises(KeyboardInterrupt):
        runner.execute(ready, run, tmp_path, source(market, full))
    folder = tmp_path / "sim" / str(run)
    assert ready.execute("SELECT status FROM sim_run").fetchone()["status"] == "RUNNING" and len([*folder.rglob("*.npz")]) == 2
    count.clear()
    monkeypatch.setattr(Walk, "_block", stop_at(99))
    assert runner.waiting(ready) == run and runner.execute(ready, run, tmp_path, source(market, full))
    assert len(count) == whole[2]["trained"] - 2 and not folder.exists()
    got = {r["part"]: r["body"] for r in ready.execute("SELECT part, body FROM sim_result")}
    assert got["models"] == json.loads(json.dumps(whole[0]["models"]))
    assert np.array_equal(store.array(ready, run, "prob:5"), whole[1]["prob:5"], equal_nan=True)
    with pytest.raises(psycopg.errors.UniqueViolation):                                      # 한 번에 하나만 돌린다
        for n in (71, 72):
            ready.execute("UPDATE sim_run SET status = 'RUNNING' WHERE id = %s", (store.register(ready, plan(stocks=n)),))
    going = ready.execute("SELECT id FROM sim_run WHERE status = 'RUNNING'").fetchone()["id"]
    assert store.cancel(ready, going).endswith("중단")
    monkeypatch.setattr(runner, "TELL", 0)
    assert not runner.execute(ready, going, tmp_path, source(market, full))
    assert ready.execute("SELECT status FROM sim_run WHERE id = %s", (going,)).fetchone()["status"] == "CANCELED" and not (tmp_path / "sim" / str(going)).exists()
    with pytest.raises(BadPlan):
        store.cancel(ready, going)


def test_a_finished_run_can_be_repeated(ready, market, full, tmp_path, monkeypatch, capsys, collector):
    """같은 자료와 설정이면 결과의 지문까지 같다. 자료나 코드의 설정이 달라지면 무엇이 다른지 말한다."""
    load = source(market, full)
    run = store.register(ready, plan(models=["M2", "M5", "M9"], rounds=30, trading=True, paths=100))
    assert runner.execute(ready, run, tmp_path, load)
    s = ready.execute("SELECT summary FROM sim_run").fetchone()["summary"]["stamp"]
    assert set(s) == {"code", "inputs", "as_of", "made_at", "seed", "costs", "tools", "result"} and set(s["inputs"]) == {"cube", "macro", "prices"}
    assert s["as_of"] == full.info["days"][-1] and s["seed"] == 7 and s["costs"]["fee"] == FEE and s["costs"]["round_trip"] == COST and {"python", "numpy", "lightgbm"} <= set(s["tools"])
    assert len(s["code"]["source"]) == len(s["result"]) == 64 and s["code"]["changed"] in (True, False, None)
    assert runner.repeat(ready, run, load) == (True, "결과가 모두 같음")
    one = {k: v.copy() for k, v in full.parts.items()}
    one["close"][-1, 0] += 1                                                                    # 값 하나만 고쳐도 안다
    ok, why = runner.repeat(ready, run, lambda _: (type(full)(full.info, one), market.x, lambda: execution.of_cube(full)))
    assert not ok and why == "입력 자료가 그때와 다름: 조건 자료"
    assert "조건 자료" in runner.repeat(ready, run, lambda _: (type(full)(full.info, one), market.x, None))[1]
    with monkeypatch.context() as m:
        m.setattr(runner.cases, "load", lambda conn, as_of=None: None)
        assert runner.repeat(ready, run) == (False, f"{s['as_of']}의 조건 자료가 남아 있지 않음")
    with monkeypatch.context() as m:
        m.setattr(predictor, "fit", lambda *a, real=predictor.fit: (lambda x: real(*a)(x) * 1.0001))
        ok, why = runner.repeat(ready, run, load)
        assert not ok and why.startswith("결과가 다름")
    with monkeypatch.context() as m:
        m.setattr(timeline, "STOP", 80)
        assert "코드에 정해 둔 설정이 그때와 다름" in runner.repeat(ready, run, load)[1]
    with pytest.raises(ValueError, match="끝난 9번 실험이 없습니다"):
        runner.repeat(ready, 9, load)
    c = collector(datetime(2027, 2, 24, 23, 0))
    with db.lock(ready, "sim"), pytest.raises(ValueError, match="실험 프로그램이 켜져"):
        report.main(c, SimpleNamespace(step="repeat", what="1", set=None))
    monkeypatch.setattr(runner, "_load", lambda conn, as_of=None: load(conn))
    assert report.main(c, SimpleNamespace(step="repeat", what="1", set=None)) and "✓ 1번: 결과가 모두 같음" in capsys.readouterr().out


def test_the_input_of_the_last_verified_run_is_kept(ready, market, full, tmp_path, quick):
    """검증 실험이 읽은 묶음은 새 묶음이 쌓여도 지우지 않는다. 다시 돌려 볼 수 있어야 한다."""
    assert runner.execute(ready, store.register(ready, replace(plan(), mode="verify")), tmp_path, source(market, full))
    for d in (1, 2, 3):
        screen_nightly.put(ready, date(2027, 3, d), fields.build(**made(market)))
    assert [str(r["as_of"]) for r in ready.execute("SELECT as_of FROM screen_set ORDER BY as_of")] == [full.info["days"][-1], "2027-03-02", "2027-03-03"]


def test_a_leak_leaves_no_result(ready, market, full, tmp_path, monkeypatch):
    monkeypatch.setattr(leakage, "check", lambda k: [{"name": "점검", "ok": False, "detail": ""}])
    run = store.register(ready, plan())
    assert not runner.execute(ready, run, tmp_path, source(market, full))
    r = ready.execute("SELECT status, error, summary FROM sim_run").fetchone()
    assert r == {"status": "FAILED", "error": "미래 정보 점검 실패: 점검", "summary": None} and not ready.execute("SELECT 1 FROM sim_result").fetchone()


# ───────────── 새 자료로 확인 ─────────────
def test_confirm_uses_only_days_nobody_has_seen(ready, market, full, tmp_path, quick):
    load = source(market, full)
    assert runner.execute(ready, store.register(ready, plan(horizons=[1, 5])), tmp_path, load)
    with pytest.raises(BadPlan, match="탐색 실험은 참고용"):
        store.register_confirm(ready, 1)
    assert lab_view.overview(ready)["runs"][0]["fresh"] is None
    assert runner.execute(ready, store.register(ready, replace(plan(horizons=[1, 5]), mode="verify")), tmp_path, load)
    with pytest.raises(BadPlan, match="새 거래일 0일. 125일"):
        store.register_confirm(ready, 2)
    more = example.make(date(2027, 9, 1), T=1035, n=120)                                       # 여섯 달 남짓 지났다
    screen_nightly.put(ready, date(2027, 9, 1), fields.build(**made(more)))
    assert store.fresh_days(ready, LAST) == 135
    run = store.register_confirm(ready, 2)
    r = ready.execute("SELECT * FROM sim_run WHERE id = %s", (run,)).fetchone()
    assert r["kind"] == "CONFIRM" and r["claim"]["model"] == "M2" and r["plan"]["models"] == ["M0", "M1", "M2"] and r["plan"]["horizons"] == [5] and r["before"] == 1
    with pytest.raises(BadPlan, match="한 번만"):
        store.register_confirm(ready, 2)
    later = cube(more)
    assert runner.execute(ready, run, tmp_path, lambda _: (later, more.x, None))
    assert quick.seen[-1][0] == 1 and later.day(quick.seen[-1][1]) == str(LAST)                  # 앞의 실험이 본 마지막 날 뒤부터
    got = ready.execute("SELECT summary FROM sim_run WHERE id = %s", (run,)).fetchone()["summary"]["confirm"]
    assert got["ok"] and got["p"] == 0.02
    with pytest.raises(BadPlan, match="한 번만"):
        store.register_confirm(ready, 2)
    with pytest.raises(BadPlan, match="끝난 연구 실험"):
        store.register_confirm(ready, run)
    time = dataset.plan_time(later, plan(), after=quick.seen[-1][1])
    assert time.points[0] > quick.seen[-1][1] and time.points[-1] == later.T - 1 - 5


def test_confirm_verdict_is_one_sided():
    claim, cell_ = {"model": "M2", "h": 5}, {"model": "M2", "h": 5, "ic": 0.03, "p": 0.08, "gain": 0.004, "points": 30}
    assert runner.verdict(claim, [cell_])["ok"]
    for change in ({"ic": -0.03}, {"gain": -0.001}, {"p": 0.12}, {"p": None}):
        assert not runner.verdict(claim, [cell_ | change])["ok"], change
    assert not runner.verdict(claim, [])["ok"]


# ───────────── 화면, 명령, 권한 ─────────────
def test_from_the_screen_to_the_result(ready, web, collector, capsys, market, monkeypatch):
    """화면에서 요청하고, 실험 프로그램이 DB의 자료로 돌리고, 결과를 다시 화면과 명령으로 본다."""
    c = collector(datetime(2027, 2, 24, 23, 0))
    monkeypatch.setattr(runner.brain_data, "drivers", lambda conn, days: market.x)
    d = web.get("/api/sim").json()
    assert d["runs"] == [] and d["refuse"] is None and "급등" in d["refuse_surge"] and not d["on"] and d["data"]["to"] == str(LAST)
    got = web.post("/api/sim/check", json=SMALL | {"rounds": 300}).json()
    assert got["points"] < 300 and got["wanted"] == 300 and got["results"] == got["points"] * 60 * 5 and "자료로 가능한 시점" in got["notes"][0]
    assert web.post("/api/sim/check", json={"rounds": 1}).status_code == 400
    assert web.post("/api/sim/asks", json={"kind": "START", "body": SMALL}, headers={"x-stockdash": ""}).status_code == 403
    body = SMALL | {"rounds": 40, "models": ["M2", "M5", "M9"], "resamples": 10}
    assert web.post("/api/sim/asks", json={"kind": "START", "body": body}).json() == {"id": 1}
    assert [a["kind"] for a in web.get("/api/sim").json()["asks"]] == ["START"]
    args = SimpleNamespace(step="list", what=None, set=None)
    assert report.main(c, args) and "실험이 없습니다" in capsys.readouterr().out
    assert runner.drain(c) == 1
    d = web.get("/api/sim/runs/1").json()
    assert d["status"] == "DONE" and d["summary"]["points"] == 40 and {"models", "phases", "groups", "symbols", "failures", "inputs", "calibration", "resample"} <= set(d["parts"])
    who = d["parts"]["symbols"]["rows"][0]
    h = web.get(f"/api/sim/runs/1/symbols/{who['symbol']}").json()
    assert h["name"] == who["name"] and len(h["days"]) == len(h["rows"]["5"]) >= who["n"] and h["model"] == "M9"
    for path in ("runs/9", "runs/1/symbols/999999", "runs/9/symbols/000010", "runs/1/symbols/x"):
        assert web.get(f"/api/sim/{path}").status_code == 404
    assert report.main(c, SimpleNamespace(step="show", what="1", set=None))
    out = capsys.readouterr().out
    assert "모델 비교: 순위 일치도" in out and "1번 모델 비교: 시점 40회" in out
    # 명령으로 하는 것도 같은 요청 줄을 지난다
    assert report.main(c, SimpleNamespace(step="run", what="기준 실험", set=["mode=explore", "rounds=20", "stocks=60", "models=M2", "train_years=2"]))
    assert "실행합니다" in capsys.readouterr().out
    assert ready.execute("SELECT count(*) AS n FROM sim_ask WHERE ok").fetchone()["n"] == 2
    assert not report.main(c, SimpleNamespace(step="confirm", what="1", set=None))
    assert "✗" in capsys.readouterr().out
    with pytest.raises(ValueError, match="실험 번호"):
        report.main(c, SimpleNamespace(step="show", what="x", set=None))
    assert not lab_view.alive(ready)
    with db.lock(ready, "sim"):                                                                 # 켜져 있으면 명령은 맡기기만 한다
        assert lab_view.alive(ready) and web.get("/api/sim").json()["on"]
        assert report.main(c, SimpleNamespace(step="run", what="기준 실험", set=["mode=explore", "rounds=20", "stocks=50", "models=M2", "train_years=2"]))
    assert "실험 프로그램에 요청했습니다" in capsys.readouterr().out and len(ready.execute("SELECT 1 FROM sim_run").fetchall()) == 2


def test_only_the_last_runs_keep_every_prediction(ready, market, full, tmp_path, quick, monkeypatch):
    for n in range(store.KEEP + 1):
        run = store.register(ready, plan(stocks=60 + n))
        store.save(ready, run, {}, {"symbols": np.array([b"000010"])}, {"claim": None}, str(LAST), (str(LAST), str(LAST)))
    assert [store.array(ready, r, "symbols") is not None for r in range(1, store.KEEP + 2)] == [False] + [True] * store.KEEP


def test_web_account_can_only_ask(ready):
    role, schema = f"web_{uuid.uuid4().hex[:8]}", ready.execute("SELECT current_schema() AS s").fetchone()["s"]
    ready.execute(f"CREATE ROLE {role}")
    try:
        sql = (ROOT / "deploy" / "web_role.sql").read_text(encoding="utf-8")
        ready.execute(sql.replace("stockdash_web", role).replace("SCHEMA public", f"SCHEMA {schema}"))
        ready.execute(f"SET ROLE {role}")
        assert store.ask(ready, "START", SMALL) == 1 and lab_view.overview(ready)["asks"] and lab_view.check(ready, SMALL)["points"]
        for q in ("UPDATE sim_ask SET ok = true", "INSERT INTO sim_ask (kind, body, ok) VALUES ('START', '{}', true)", "DELETE FROM sim_ask",
                  "INSERT INTO sim_result VALUES (1, 'x', '{}')", "UPDATE sim_run SET cancel = true"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ready.execute(q)
    finally:
        ready.execute("RESET ROLE")
        ready.execute(f"DROP OWNED BY {role}")
        ready.execute(f"DROP ROLE {role}")


# ───────────── 원가격 ─────────────
def test_prices_come_from_the_stored_raw_prices(conn):
    """매매는 수정하지 않은 가격으로 하고, 묶음을 만든 날 뒤의 시세와 배당은 읽지 않는다."""
    p = priced(6, start="2025-01-02", end="2026-06-30", last="2026-06-30", value=2.4e9)
    put_prices(conn, p)
    day = lambda i: p.days[i].date()
    for i, (sym, amount) in enumerate(((str(p.symbols[2]), 300), (str(p.symbols[2]), None), (str(p.symbols[3]), 200))):
        conn.execute("INSERT INTO cash_dividend (symbol, record_date, ex_date, pay_date, amount, payload, payload_hash) VALUES (%s,%s,%s,%s,%s,'{}',%s)",
                     (sym, day(40 + i), day(39 if i < 2 else 110), day(60 if i < 2 else 115), amount, str(i)))
    T = 100
    c = SimpleNamespace(info={"days": [str(day(i)) for i in range(T)], "symbols": [*map(str, p.symbols)]})
    got = runner.prices_of(conn, c)
    assert got.days[-1] == day(T - 1) and got.close.shape == (T, 6)
    assert np.array_equal(got.close, p.f["close"][:T]) and np.array_equal(got.open, p.f["open"][:T])
    assert got.dividends == {39: [(2, 300.0, 60)]}                                               # 금액을 모르는 것과 묶음 뒤의 것은 쓰지 않는다
    assert runner._day_match(got, c).tolist() == list(range(T)) and runner._match(got, c).tolist() == list(range(6))
