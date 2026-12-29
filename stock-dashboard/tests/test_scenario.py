"""경제 시나리오. 심은 관계를 되찾고, 함께 움직이는 요소를 두 번 세지 않고, 80% 범위에 실제가 80%쯤 들고, 뒤에 생긴 자료를 쓰지 않는지 본다."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from test_screen import made

from stockdash.api import create_app
from stockdash.brain import catalog as cat
from stockdash.brain import example
from stockdash.brain import scenario as sc
from stockdash.config import KST
from stockdash.screen import fields, nightly
from stockdash.screen.store import Shelf

LAST = date(2027, 2, 24)
IDS = ["USDKRW", "WTI", "US10Y"]
ASK = [{"id": "USDKRW", "size": 0.02}, {"id": "WTI", "size": 0.05}]


def world(seed=1, T=900, held=6, planted=True):
    d = example.make(LAST, T=T, n=24, seed=seed, planted=planted)
    rng = np.random.default_rng(seed)
    cols = rng.choice(24, held, replace=False)
    row = lambda s, name, value, group: {"symbol": s, "name": name, "us": False, "value": value, "group": group}
    rows = [row(None, "코스피", None, None), row(None, "코스닥", None, None)] + [row(str(c), str(c), float(rng.integers(1, 10) * 100_000), d.group[c]) for c in cols]
    price = np.column_stack([d.p.index["KOSPI"], d.p.index["KOSDAQ"], d.close[:, cols]])
    return sc.World(d.p.days, {k: v for k, v in d.x.items() if k in {z.id for z in sc.DRIVERS}}, price, rows, [], 50_000, {})


def until(w, a):
    return replace(w, days=w.days[:a], x={k: v[:a] for k, v in w.x.items()}, price=w.price[:a])


def simple(price, x, **kw):
    """종목 하나를 정해 준 시세로 가진 세계"""
    T = len(price)
    row = {"symbol": "000010", "name": "가상", "us": False, "value": 100.0, "group": None}
    flat = np.full(T, 100.0) * np.exp(np.random.default_rng(0).normal(0, 1e-3, T).cumsum())
    return sc.World(pd.bdate_range(end=pd.Timestamp(LAST), periods=T), x, np.column_stack([flat, flat, price]), [row | {"symbol": None, "name": "코스피", "value": None}, row | {"symbol": None, "name": "코스닥", "value": None}, row], [], 0, {}, **kw)


# ───────────── 회귀 ─────────────
@pytest.mark.parametrize("h", [1, 5])
def test_finds_the_planted_answer_and_does_not_count_twice(h):
    rng = np.random.default_rng(4)
    T = 900
    spx = rng.normal(0, 0.010, T)
    x = {"SPX": spx, "NASDAQ": 1.2 * spx + rng.normal(0, 0.004, T), "WTI": rng.normal(0, 0.02, T)}
    w = simple(100 * np.exp(np.cumsum(0.001 + 0.8 * spx + 0.2 * x["WTI"] + rng.normal(0, 0.006, T))), x)
    move = [{"id": "SPX", "size": -0.03}, {"id": "NASDAQ", "size": -0.036}]
    a = sc.answer(w, h, move)
    got = a["rows"][-1]
    assert got["b"] == pytest.approx(0.8 * np.log(0.97), abs=0.005)                       # 날마다 0.1%씩 오른 몫은 넣지 않는다
    alone = [sc.answer(w, h, [m])["rows"][-1]["b"] for m in move]
    assert sum(alone) < 1.7 * got["b"]                                                    # 하나씩 재서 더하면 거의 두 배가 된다
    assert got["low"] < got["b"] < got["high"] and sum(got["parts"]) == pytest.approx(got["b"])
    both = sc.answer(w, h, [{"id": "SPX", "size": 0.02}, {"id": "WTI", "size": 0.05}])["rows"][-1]
    assert both["b"] == pytest.approx(0.8 * np.log(1.02) + 0.2 * np.log(1.05), abs=0.005)


def test_factors_left_out_move_as_they_used_to():
    rng = np.random.default_rng(6)
    spx, T = rng.normal(0, 0.010, 900), 900
    x = {"SPX": spx, "NASDAQ": 1.2 * spx + rng.normal(0, 0.004, T), "GOLD": rng.normal(0, 0.01, T)}
    a = sc.answer(simple(100 * np.exp(np.cumsum(rng.normal(0, 0.01, T))), x), 1, [{"id": "SPX", "size": -0.02}])
    assert a["others"][0]["id"] == "NASDAQ" and a["others"][0]["size"] == pytest.approx(-0.024, abs=0.002)


def test_total_is_the_sum_of_the_stocks():
    for h in sc.DAYS:
        w = world()
        a = sc.answer(w, h, ASK)
        mine = [r for r in a["rows"] if r["value"]]
        t = a["total"]
        assert t["won"] == pytest.approx(sum(r["value"] * r["b"] for r in mine)) and t["won"] == pytest.approx(sum(t["parts"]))
        assert t["value"] == sum(r["value"] for r in mine) and t["cash"] == 50_000
        assert t["high"] - t["low"] < sum(r["value"] * (r["high"] - r["low"]) for r in mine)              # 종목이 함께 최악이 되지는 않는다
        assert t["low"] < t["won"] < t["high"] and [r["name"] for r in a["rows"][:2]] == ["코스피", "코스닥"]


def test_range_holds_about_eight_in_ten():
    """그날까지의 자료로 만든 범위에 뒤의 실제가 드는 비율. 물은 크기 대신 실제로 움직인 크기를 넣는다."""
    hit = {1: [], 5: []}
    for seed in range(8):
        w = world(seed, T=1000)
        for h, inside in hit.items():
            X, y = w.moves(IDS, h), sc.returns(w.price, h)
            for a in range(800, 1000 - h, 20):
                old, x = until(w, a), X[a + h - 1]
                recent = np.where((np.arange(a) >= a - sc.WINDOW)[:, None], X[:a], np.nan)
                fits = [sc.fit(sc.returns(old.price, h)[:, i], recent, h, a // sc.block_days(h) + 1) for i in range(len(w.rows))]
                t, real = sc._total(old, fits, x), float(np.nansum(w.value * y[a + h - 1]))
                inside.append(t["low"] <= real <= t["high"])
    for h, inside in hit.items():
        assert 0.68 <= np.mean(inside) <= 0.92, (h, np.mean(inside), len(inside))         # 80회에서 0.8이면 표준오차가 약 0.045다


def test_past_check_reports_coverage_and_no_skill_where_there_is_none():
    got = []
    for seed in range(4):
        w = world(seed, planted=False)
        got.append(sc.answer(w, 5, [{"id": "GOLD", "size": 0.03}, {"id": "USDJPY", "size": 0.02}])["check"])
    assert 0.72 <= np.mean([c["cover"] for c in got]) <= 0.88
    assert max(c["explained"] for c in got) < 0.05                                        # 관계가 없으면 설명하는 척하지 않는다
    rng = np.random.default_rng(1)
    wti = rng.normal(0, 0.02, 900)
    strong = sc.answer(simple(100 * np.exp(np.cumsum(0.5 * wti + rng.normal(0, 0.004, 900))), {"WTI": wti}), 5, [{"id": "WTI", "size": 0.05}])["check"]
    assert strong["explained"] > 0.7 and 0.7 <= strong["cover"] <= 0.9


def test_past_check_never_looks_ahead(monkeypatch):
    w = world(T=700)
    X, y = w.moves(["WTI"], 5), w.basket(5)[0]
    seen, real = [], sc.fit
    monkeypatch.setattr(sc, "fit", lambda y, X, h, size: seen.append(int(np.flatnonzero(np.isfinite(y))[-1])) or real(y, X, h, size))
    sc.checked(y, X, 5)
    assert seen == [a - 5 for a in range(sc.MIN_DAYS + 5, 700, 20)]                       # 채점할 첫 기간은 a-4일부터 a일까지다. 겹치는 날이 없다


# ───────────── 경고와 비슷한 과거 ─────────────
def test_similar_days_point_the_same_way_and_do_not_overlap():
    w = world()
    X = w.moves(["USDKRW", "WTI"], 5)
    x = np.log1p([0.012, 0.05])
    at = sc.similar(X, x, 5)
    assert len(at) >= 5 and min(np.diff(sorted(at))) >= 5
    assert ((X[at] / x >= 0.5) & (X[at] / x <= 2)).all()
    far = (((X[at] - x) / np.nanstd(X, axis=0)) ** 2).sum(axis=1)
    assert (np.diff(far) >= 0).all()                                                      # 가까운 것부터
    a = sc.answer(w, 5, [{"id": "USDKRW", "size": 0.012}, {"id": "WTI", "size": 0.05}])
    own = w.basket(5)[0][at]
    assert a["similar"]["n"] == len(at) and a["similar"]["fell"] == (own < 0).sum() and a["similar"]["mid"] == pytest.approx(np.median(own))
    assert len(a["similar"]["rows"]) == 5 and not a["warn"]


def test_warns_about_a_size_or_a_mix_never_seen():
    w = world()
    a = sc.answer(w, 5, [{"id": "WTI", "size": 0.9}])
    most = np.expm1(np.nanmax(sc.spans(w.x["WTI"], 5)))
    assert a["warn"] == [{"kind": "size", "id": "WTI", "name": "WTI 원유", "most": pytest.approx(most)}, {"kind": "few", "n": 0}]
    assert a["similar"] == {"n": 0, "rows": [], "known": 0, "mid": None, "fell": 0}
    rare = sc.answer(w, 5, [{"id": "SPX", "size": 0.04}, {"id": "NASDAQ", "size": -0.04}])        # 크기는 흔하지만 함께 일어난 적이 없다
    assert rare["warn"] == [{"kind": "few", "n": 0}]


# ───────────── 물음과 자료 ─────────────
def test_refuses_what_it_cannot_answer():
    w = world()
    w.x.pop("COPPER")
    w.x["GOLD"][:-100] = np.nan
    ok = {"id": "WTI", "size": 0.05}
    for h, moves in ((5, []), (3, [ok]), (5, [ok, ok]), (5, [{"id": i, "size": 0.01} for i in ("SPX", "NASDAQ", "SOX", "WTI", "USDKRW")]), (5, [{"id": "COPPER", "size": 0.1}]),
                     (5, [{"id": "GOLD", "size": 0.1}]), (5, [{"id": "LITHIUM", "size": 0.1}]), (5, [{"id": "DEPOSIT", "size": 0.1}]), (5, [{"id": "WTI", "size": 0}]),
                     (5, [{"id": "WTI", "size": -0.6}]), (5, [{"id": "WTI", "size": float("nan")}]), (5, [{"id": "US10Y", "size": 6}])):
        with pytest.raises(sc.BadScenario):
            sc.answer(w, h, moves)
    assert {"COPPER", "GOLD"}.isdisjoint(sc.ready(w)) and sc.ready(w)["WTI"]["5"]["down"] < 0 < sc.ready(w)["WTI"]["5"]["up"]


def test_a_young_stock_is_left_out_and_said_so():
    w = world(T=800)
    w.price[:-310, -1] = np.nan                                                           # 미국 주식의 일봉은 310일쯤이다
    five, twenty = (sc.answer(w, h, ASK) for h in (5, 20))
    young = w.rows[-1]["symbol"]
    assert young in {r["symbol"] for r in five["rows"]} and not five["left"]
    assert [(r["symbol"], r["why"]) for r in twenty["left"]] == [(young, "시세 480거래일 이상 필요")]
    assert twenty["total"]["value"] == five["total"]["value"] - w.rows[-1]["value"] and twenty["total"]["all"] == five["total"]["all"]
    assert min(r["share"] for r in sc.answer(w, 5, [{"id": "WTI", "size": 0.05}])["similar"]["rows"]) < 1


def test_nothing_held_still_shows_the_indexes():
    w = world(held=0)
    a = sc.answer(w, 5, ASK)
    assert a["total"] is a["check"] is None and [r["name"] for r in a["rows"]] == ["코스피", "코스닥"] and a["similar"]["known"] == 0
    assert sc.risk(w) is None


def test_risk_names_the_largest_and_the_strongest():
    rng = np.random.default_rng(2)
    x = {"WTI": rng.normal(0, 0.02, 700), "GOLD": rng.normal(0, 0.01, 700)}
    r = sc.risk(simple(100 * np.exp(np.cumsum(-0.5 * x["WTI"] + rng.normal(0, 0.005, 700))), x))
    assert r["top"] == {"name": "가상", "share": 1} and r["group"]["name"] == "업종 미분류" and r["corr"] is None
    assert [v["id"] for v in r["lean"]] == ["WTI", "GOLD"] and r["lean"][0]["b"] < 0 and abs(r["lean"][0]["b"]) > 5 * r["lean"][0]["se"]


# ───────────── DB, API, 명령 ─────────────
@pytest.fixture(scope="module")
def market():
    return example.make(LAST, T=700, n=48)


@pytest.fixture
def stocked(conn, market):
    """시세 묶음, 시장 요소, 국내 둘과 묶음에 없는 하나, 미국 하나"""
    d = market
    nightly.put(conn, LAST, fields.build(**made(d)))
    days = [t.date() for t in d.p.days]
    rows = []
    for k in ("USDKRW", "WTI", "US10Y", "SPX"):
        diff, early = cat.DRIVER[k].diff, cat.DRIVER[k].before
        level = 3 + np.cumsum(d.x[k]) if diff else 1000 * np.exp(np.cumsum(d.x[k]))
        rows += [(k, t - timedelta(days=(3 if t.weekday() == 0 else 1) if early else 0), float(v)) for t, v in zip(days, level, strict=True)]
    bars = [[str(t - timedelta(days=3 if t.weekday() == 0 else 1)), 1, 1, 1, float(v), 1] for t, v in zip(days, 50 * np.exp(np.cumsum(d.x["SPX"])), strict=True)][-310:]
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash) VALUES (%s,%s,%s,'x','x',1,'x')", rows)
        cur.executemany("INSERT INTO index_raw (source, trade_date, index_code, close, payload_hash) VALUES ('x',%s,'KOSDAQ',%s,'x')", [(t, float(v)) for t, v in zip(days, d.p.index["KOSDAQ"], strict=True)])
    at = datetime(2027, 2, 24, 15, 40, tzinfo=KST)
    held = [{"symbol": s, "name": n, "value": v} for s, n, v in ((d.p.symbols[1], "가상 항공", 600_000), (d.p.symbols[3], "가상 정유", 300_000), ("999990", "새 종목", 100_000))]
    conn.execute("INSERT INTO account_now (at, body) VALUES (%s, %s)", (at, Jsonb({"cash": 70_000, "holdings": held})))
    us = {"symbol": "DEMOA", "name": "가상 미국", "rate": 1400, "qty": 1, "value": 200, "cost": 100, "cost_krw": 140_000}
    conn.execute("INSERT INTO us_daily VALUES (%s,%s,280000,140000,%s)", (LAST - timedelta(1), at, Jsonb({"rows": [us]})))
    conn.execute("INSERT INTO us_bars VALUES ('DEMOA','NAS',%s,%s)", (at, Jsonb(bars)))
    return conn


@pytest.fixture
def web(conn, settings, tmp_path):
    from contextlib import nullcontext
    with TestClient(create_app(settings, connect=lambda: nullcontext(conn), dist=tmp_path), base_url="http://127.0.0.1", headers={"x-stockdash": "1"}) as c:
        yield c


def test_world_from_the_db(stocked, market):
    w = sc.load(stocked, Shelf())
    assert [(r["symbol"], r["group"], r["value"]) for r in w.rows[2:]] == [(market.p.symbols[1], "항공", 600_000), (market.p.symbols[3], "정유", 300_000), ("DEMOA", "미국 주식", 280_000)]
    assert [(r["name"], r["why"]) for r in w.left] == [("새 종목", "시세 자료 없음")] and w.cash == 70_000
    y = sc.returns(w.price, 1)
    assert y[-300:, 4] == pytest.approx(np.expm1(market.x["SPX"][-300:] + market.x["USDKRW"][-300:]), abs=1e-6)      # 전날 밤 종가를 그날 아침 것으로 보고 환율을 곱한다
    assert w.x["SPX"][-300:] == pytest.approx(market.x["SPX"][-300:], abs=1e-9)
    a = sc.answer(w, 1, [{"id": "SPX", "size": 0.02}, {"id": "USDKRW", "size": 0.01}])
    assert a["rows"][-1]["b"] == pytest.approx(0.03, abs=0.001) and a["as_of"] == LAST


def test_api(web, conn, stocked):
    p = web.get("/api/scenario").json()
    by = {d["id"]: d for d in p["drivers"]}
    assert p["as_of"] == str(LAST) and p["held"] == 4 and by["WTI"]["sizes"]["5"]["sd"] > 0 and by["COPPER"]["sizes"] is None and "DEPOSIT" not in by
    assert p["risk"]["top"]["name"] == "가상 항공" and p["risk"]["group"]["share"] == pytest.approx(600 / 1280)
    r = web.post("/api/scenario", json={"days": 5, "moves": ASK})
    assert r.status_code == 200 and {"total", "rows", "left", "warn", "others", "check", "similar"} <= set(r.json())
    assert web.post("/api/scenario", json={"days": 5, "moves": ASK}, headers={"x-stockdash": "0"}).status_code == 403
    bad = web.post("/api/scenario", json={"days": 5, "moves": [{"id": "COPPER", "size": 0.1}]})
    assert bad.status_code == 422 and bad.json()["detail"] == "구리: 수집한 자료 없음"
    conn.execute("SET session_replication_role = replica")                                  # 시험을 거치지 않고 '확인'을 넣으려고 상태 규칙을 잠깐 끈다
    conn.cursor().executemany("INSERT INTO factor_hypo (id, kind, driver, target, horizon, origin, status) VALUES (%s,'SENS',%s,%s,0,'SEED',%s)",
                              [("a", "WTI", "항공", "확인"), ("b", "WTI", "게임", "확인"), ("c", "USDKRW", "항공", "후보")])
    conn.execute("RESET session_replication_role")
    by = {d["id"]: d["sure"] for d in web.get("/api/scenario").json()["drivers"]}
    assert by["WTI"] == ["항공"] and by["USDKRW"] == []                                     # 내 업종에 걸리고 확인된 것만


def test_api_without_prices(web):
    assert web.get("/api/scenario").json() == {"as_of": None}
    assert web.post("/api/scenario", json={"days": 5, "moves": ASK}).status_code == 409


def test_command(stocked):
    def run(*words, h=5):
        got = []
        return sc.told(stocked, Shelf(), list(words), h, got.append), "\n".join(got)
    ok, text = run("usdkrw=3", "WTI=10", "US10Y=0.3")
    assert ok and "원·달러 환율 +3.0%" in text and "미국 10년 금리 +0.30%p" in text and "보유 종목 합계" in text and "새 종목  계산 제외" in text
    ok, text = run()
    assert ok and "COPPER" in text and "수집한 자료 없음" in text
    assert run("COPPER=3") == (False, "구리: 수집한 자료 없음") and not run("WTI")[0] and not run("WTI=많이")[0]
