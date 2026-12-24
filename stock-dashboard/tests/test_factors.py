"""영향 요소 검증. 관계를 심은 가짜 시장에서 심은 것을 되찾고, 심지 않은 것은 확인하지 않는지 본다."""

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import psycopg
import pytest
import synth
from scipy import stats as sps

from stockdash import db
from stockdash.brain import catalog as cat
from stockdash.brain import data, exam, example, run, stats

LAST = date(2027, 2, 24)


def as_hypos(**kw):
    return [{**h, "id": cat.hypo_id(h["kind"], h["driver"], h["target"], h["horizon"]), "cond": None, "status": "가설"} | kw
            for h in cat.seeds()]


@pytest.fixture(scope="module")
def market():
    return example.make(LAST, T=1300, n=120)


@pytest.fixture(scope="module")
def result(market):
    items, info = exam.exam(market, as_hypos())
    return {i.id: i for i in items}, info


# ───────────── 통계 ─────────────
def test_regression_and_false_discovery_match_known_answers():
    rng = np.random.default_rng(0)
    x, c, n = rng.normal(size=400), rng.normal(size=400), np.arange(400)
    y = 0.3 * x + 0.5 * c + rng.normal(size=400)
    e = stats.reg(y, x, [c], stats.block_of(n))
    want = np.linalg.lstsq(np.column_stack([np.ones(400), x, c]), y, rcond=None)[0][1]
    assert e.b == pytest.approx(want) and e.n == 400 and 0.03 < e.se < 0.08
    p = rng.uniform(size=50) ** 3
    assert stats.bh(p) == pytest.approx(sps.false_discovery_control(p))
    assert stats.mean(np.array([1.0, np.nan, 2.0]), np.arange(3)).n == 0          # 몇 개로는 재지 않는다


def test_block_errors_are_honest_when_days_overlap():
    """h=5 수익률은 나흘이 겹친다. 하루씩 독립이라고 치면 5%여야 할 헛발견이 몇 배가 된다."""
    rng = np.random.default_rng(1)
    hits = {"block": 0, "day": 0}
    for _ in range(400):
        y = np.convolve(rng.normal(size=1004), np.ones(5), "valid")
        t = np.arange(len(y))
        hits["block"] += stats.mean(y, stats.block_of(t, 5)).p < 0.05
        hits["day"] += stats.mean(y, t).p < 0.05
    assert hits["block"] < 40 and hits["day"] > 100


def test_fading_stays_low_while_the_effect_lives_and_rises_when_it_dies():
    rng = np.random.default_rng(2)
    n, alive, dead, slow = 1000, 0, 0, []
    for _ in range(200):
        base = stats.mean(0.4 + rng.normal(size=n), stats.block_of(np.arange(n)))
        lim = stats.limit(base, n)
        alive += (stats.fading(base, np.ones(250), 0.4 + rng.normal(size=250)) >= lim).any()
        path = stats.fading(base, np.ones(250), rng.normal(size=250)) >= lim
        dead += path.any()
        slow.append(int(np.argmax(path)) if path.any() else 250)
    assert alive <= 16 and dead >= 195 and 40 < np.median(slow) < 160             # 8% 이하로 헛울리고, 거의 모두 1년 안에 잡는다
    assert [stats.state_of(v) for v in (0, 0.59, 0.6, 1)] == ["유지", "유지", "지켜보기", "약해짐"]


def test_shrink_pulls_noisy_stocks_to_the_group():
    b, se = np.array([0.1, 0.2, 0.3, 0.2, 5.0]), np.array([0.05, 0.05, 0.05, 0.05, 4.0])
    got, err = stats.shrink(b, se, 0.02)
    assert got[4] == pytest.approx(0.2, abs=0.01) and err[4] < 0.1            # 거의 아무것도 모르는 종목은 업종 평균
    assert 0.03 < abs(got[0] - 0.2) < 0.07 and got[1] == pytest.approx(0.2, abs=0.001)


# ───────────── 목록 ─────────────
def test_catalog_is_consistent():
    sector, fixed = cat.load_groups()
    groups = {*sector.values(), *fixed.values()}
    ids = [h["id"] for h in as_hypos()]
    assert len(ids) == len(set(ids))
    for h in cat.seeds():
        assert cat.usable(h["kind"], h["driver"], h["target"], h["horizon"], None, sorted(groups)) is None, h
        assert len(h["why"]) >= 5 and (h["channel"] is None or h["channel"] in cat.CHANNELS)
        assert cat.label(cat.hypo_id(h["kind"], h["driver"], h["target"], h["horizon"]))
    assert "373220" not in fixed                                 # 사용자가 뺀 종목은 손으로 정한 묶음에 넣지 않는다
    assert cat.usable("SENS", "CPI", "은행", 0, None, ["은행"]) and cat.usable("SENS", "WTI", "은행", 3, None, ["은행"])
    assert cat.usable("PAIR", "ret_5*ret_5", cat.STOCKS, 5, None, []) and cat.usable("PAIR", "ret_5*frgn_5", cat.STOCKS, 5, "UP", []) is None
    assert set(exam.cat.CONTROLS) <= set(cat.DRIVER) and {d.bucket for d in cat.DRIVERS} >= {"금리", "환율", "원자재"}


# ───────────── 시험 ─────────────
def test_exam_finds_what_was_planted(result):
    items, info = result
    for key in example.truth():
        assert items[key].passed and items[key].grade in ("A", "B"), key
    rights = items["EVENT:RIGHTS:전체 종목:20"]
    assert rights.passed and rights.whole.b < -0.01
    frgn, ret5 = items["PRED:frgn_5:전체 종목:5"], items["PRED:ret_5:전체 종목:5"]
    assert frgn.passed and frgn.whole.b > 0.05 and ret5.passed and ret5.whole.b < 0
    assert not items["EVENT:DIVIDEND:전체 종목:5"].passed and not items["PRED:short_60:전체 종목:5"].passed
    assert info["passed"] == sum(i.passed for i in items.values()) and info["tested"] > 700


def test_lookalikes_are_marked_as_covered(result):
    items, _ = result
    assert items["SENS:SOX:반도체:0"].covered is None
    assert items["SENS:SPX:반도체:0"].covered == "SOX" == items["SENS:NASDAQ:반도체:0"].covered


def test_details_answer_the_questions(result, market):
    items, info = result
    d = items["SENS:USDKRW:항공:0"].detail
    assert {"lags", "before", "partial", "small", "big", "bend", "r2", "stocks", "fake", "years", "regimes"} <= set(d)
    assert d["fake"] <= 0.02 and abs(d["partial"]["b"] - items["SENS:USDKRW:항공:0"].whole.b) < 0.15
    assert abs(d["before"]["b"]) < 3 * d["before"]["se"]                       # 요소보다 주가가 먼저 움직이게 심지 않았다
    p = items["PRED:frgn_5:전체 종목:5"].detail
    assert len(p["bins"]) == 10 and p["bins"][9]["b"] > p["bins"][0]["b"] and p["net"]["b"] < p["net"]["gross"]
    drops = {n: i.detail["ablation"]["b"] for n in ("frgn_5", "short_60", "gap_1") if (i := items[f"PRED:{n}:전체 종목:5"]).detail}
    assert drops["frgn_5"] > 0.02 and info["ablation"]["ic"] > 0.05            # 빼면 나빠지는 정보만 값이 크다
    e = items["EVENT:RIGHTS:전체 종목:5"].detail
    assert [x["d"] for x in e["path"]] == list(range(-20, 21)) and e["day"]["b"] < -0.02 and abs(e["before"]["b"]) < 0.02


def test_unrelated_market_confirms_almost_nothing():
    d = example.make(LAST, T=1100, n=96, seed=11, planted=False)
    items, _ = exam.exam(d, [])
    by_chance = sum(i.fit.p < 0.05 for i in items if i.fit.n)
    assert by_chance > 15 and sum(i.passed for i in items) <= 5                 # 5% 기준만 쓰면 수십 개가 그럴듯해 보인다


def test_only_what_was_known_that_day(market):
    """t일 뒤를 지워도 t일까지의 값은 그대로여야 한다."""
    t = 900
    cut = data.upto(market, t)
    for name, v in cut.regimes.items():
        assert np.array_equal(v, market.regimes[name][:t + 1]), name
    a = pd.DataFrame({"t": cut.rows.t, "c": cut.rows.col, "v": cut.inputs["frgn_5"], "r": cut.ahead[5]})
    b = pd.DataFrame({"t": market.rows.t, "c": market.rows.col, "v": market.inputs["frgn_5"], "r": market.ahead[5]})
    m = a.merge(b, on=["t", "c"])
    assert len(m) == len(a) == (b["t"] <= t).sum() and np.allclose(m["v_x"], m["v_y"], equal_nan=True)
    done = m["t"] + 5 <= t
    assert np.allclose(m["r_x"][done], m["r_y"][done], equal_nan=True) and m["r_x"][~done].isna().all()
    i = exam.Item("SENS", "WTI", "정유", 5)
    x, y = exam.Lab(cut).series(i), exam.Lab(market).series(i)
    assert np.allclose(x.y[:t - 4], y.y[:t - 4], equal_nan=True) and np.isnan(x.y[t - 4:]).all()
    split = len(market.p.days) - exam.LATER
    j = exam.Item("PRED", "frgn_5", cat.STOCKS, 20)
    s = exam.Lab(market).measure(j, split)
    assert j.fit.n == np.isfinite(s.y[:split - 20]).sum()                       # 뒤 기간의 수익률이 앞 기간에 섞이지 않는다


def test_too_little_data_is_refused():
    with pytest.raises(ValueError, match="거래일뿐"):
        exam.exam(example.make(LAST, T=400, n=40), [])


def test_natural_experiment(market):
    """어느 날 갑자기 한쪽만 오르면 잡고, 아무 일도 없던 날은 잡지 않는다."""
    on, r = market.p.days[800], market.inputs["short_60"]
    quiet = exam.natural(exam.Lab(market), on, "short_60")
    assert quiet["p"] > 0.05 and quiet["n"] >= 40
    f = {k: v.copy() for k, v in market.p.f.items()}
    many = market.rows.col[(market.rows.t == 799) & (r >= 0.3)]
    f["close"][801:, many] *= 1.12
    moved = data.build(data.replace(market.p, f=f), market.group, market.x, market.extra, market.events)
    hit = exam.natural(exam.Lab(moved), on, "short_60")
    assert hit["b"] > 0.08 and hit["p"] <= 0.05


# ───────────── 상태 규칙 ─────────────
def item(passed=True, sign=1, kind="PRED", h=5, fresh=(0.1, 70), covered=None):
    i = exam.Item(kind, "ret_5", cat.STOCKS, h, sign=sign, fresh=fresh)
    i.passed, i.covered = passed, covered
    return i


@pytest.mark.parametrize(("status", "origin", "i", "before", "faded", "want"), [
    ("후보", "SCAN", item(), None, False, "관찰"), ("후보", "SCAN", item(covered="SOX"), None, False, None),
    ("후보", "SCAN", item(False), None, False, None),
    ("관찰", "SCAN", item(), True, False, "확인"), ("관찰", "SCAN", item(fresh=(0.1, 59)), True, False, None),
    ("관찰", "SCAN", item(fresh=(-0.1, 90)), True, False, None), ("관찰", "SCAN", item(h=60, fresh=(0.1, 100)), True, False, None),
    ("관찰", "SCAN", item(False), True, False, None), ("관찰", "SCAN", item(False), False, False, "후보"),
    ("관찰", "SCAN", item(kind="EVENT", fresh=(0.1, 12)), True, False, "확인"),
    ("가설", "MODEL", item(fresh=(np.nan, 0)), None, False, "확인"), ("가설", "SEED", item(False), None, False, None),
    ("가설", "AI", item(fresh=(np.nan, 0)), None, False, None), ("가설", "USER", item(), None, False, "확인"),
    ("확인", "SEED", item(False), True, False, None), ("확인", "SEED", item(False), False, False, "보류"),
    ("확인", "SEED", item(), True, True, "보류"), ("확인", "SEED", item(), True, False, None),
    ("보류", "SEED", item(), False, False, None), ("보류", "SEED", item(), True, False, "확인"),
    ("보류", "SEED", item(), True, True, None)])
def test_status_rules(status, origin, i, before, faded, want):
    got = run.next_status({"status": status, "origin": origin}, i, before, faded)
    assert (got and got[0]) == want


def month(conn, full, t):
    d = data.upto(full, t)
    run.register(conn)
    items, info = exam.exam(d, run.hypos(conn))
    return d, run.store(conn, d, items, info)


def test_a_year_of_the_agent(conn):
    """시험 → 새로 찾음 → 60거래일 뒤 확인 → 힘이 사라짐 → 보류. 결과는 고치지 못한다."""
    full = example.make(LAST, T=1300, n=120, seed=2, fade=70)
    d, first = month(conn, full, 1160)
    status = lambda: {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM factor_hypo")}
    s = status()
    assert s["SENS:USDKRW:자동차:0"] == "확인" == s["PRED:frgn_5:전체 종목:5"]          # 미리 적어 둔 것은 바로
    assert s["SENS:SOX:반도체:0"] == "관찰" and s["SENS:SPX:반도체:0"] == "후보"         # 새로 찾은 것은 지켜보고, 겹치는 것은 올리지 않는다
    assert first["stocks"] == 120 and not run.due(conn, d.p.days[-1].date()) and run.due(conn, d.p.days[-1].date() + timedelta(31))
    b = conn.execute("SELECT betas, market FROM factor_stock WHERE grp = '자동차' LIMIT 1").fetchone()
    assert 0.1 < b["betas"]["USDKRW"][0] < 0.7 and 0.6 < b["market"] < 1.5

    _, second = month(conn, full, 1225)
    s = status()
    assert s["SENS:SOX:반도체:0"] == "확인" and s["SENS:WTI:정유:0"] == "확인"
    with pytest.raises(psycopg.errors.RaiseException, match="추가만"):
        conn.execute("UPDATE factor_exam SET passed = true")
    with pytest.raises(psycopg.errors.RaiseException, match="통과한 시험"):
        conn.execute("UPDATE factor_hypo SET status = '확인' WHERE id = 'PRED:short_60:전체 종목:5'")

    row = conn.execute("SELECT * FROM factor_run ORDER BY id DESC LIMIT 1").fetchone()
    out = run.check(conn, full, row)                                             # 그 뒤 74거래일치를 넣은 매일 점검
    assert "PRED:frgn_5:전체 종목:5" in out["faded"] and "SENS:WTI:정유:0" not in out["faded"]
    assert "외국인 5일 순매수" in conn.execute("SELECT string_agg(message, ' ') AS m FROM alert_log").fetchone()["m"]
    assert run.check(conn, full, row)["checked"] == out["checked"]              # 다시 돌려도 한 번만 쌓인다
    assert conn.execute("SELECT count(*) AS n FROM factor_watch").fetchone()["n"] == out["checked"]

    _, third = month(conn, full, 1299)
    s = status()
    assert s["PRED:frgn_5:전체 종목:5"] == "보류" and s["SENS:WTI:정유:0"] == "확인"
    log = conn.execute("SELECT was, now FROM factor_log WHERE hypo_id = 'PRED:frgn_5:전체 종목:5' ORDER BY id").fetchall()
    assert [(r["was"], r["now"]) for r in log] == [("가설", "확인"), ("확인", "보류")]
    assert second["run"] < third["run"]


def test_people_decide_on_new_hypotheses(conn):
    run.register(conn)
    why = "연료비와 달러 비용이 함께 올라요"
    key = run.add(conn, "SENS", "WTI", "항공", 0, "KRW_WEAK", -1, why)
    assert key == "SENS:WTI:항공:0:KRW_WEAK" and cat.label(key) == "WTI 원유 → 항공, 같은 날, 원화가 약해지는 때"
    with pytest.raises(ValueError, match="이미"):
        run.add(conn, "SENS", "WTI", "항공", 0, "KRW_WEAK", -1, why)
    with pytest.raises(ValueError, match="모으지 않는"):
        run.add(conn, "SENS", "CPI", "항공", 0, None, None, why)
    with pytest.raises(ValueError, match="왜 그럴"):
        run.add(conn, "SENS", "WTI", "해운", 0, "UP", None, "몰라")
    pair = run.add(conn, "PAIR", "frgn_5*ret_5", cat.STOCKS, 5, None, None, why, origin="AI")
    assert pair == "PAIR:ret_5*frgn_5:전체 종목:5"                                # 순서만 다른 짝은 같은 가설이다
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE factor_hypo SET status = '가설' WHERE id = %s", (pair,))
    assert pair not in {i.id for i in exam.everything(example.make(LAST, T=300, n=24), run.hypos(conn))}   # 받아들이기 전에는 재지 않는다
    assert run.decide(conn, pair, True) == "가설" and run.decide(conn, pair, False, "뜻이 없어 보여요") == "기각"
    with pytest.raises(ValueError, match="까닭"):
        run.decide(conn, key, False)


# ───────────── DB에서 읽기 ─────────────
def test_drivers_line_up_with_korean_days(conn):
    days = pd.DatetimeIndex(["2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29", "2027-02-01"])
    spx = pd.Series([100.0, 110, 121, 100], pd.to_datetime(["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28"]))
    got = data.align(spx, days, cat.DRIVER["SPX"])
    assert got[1:4] == pytest.approx(np.log([1.1, 1.1, 100 / 121])) and np.isnan(got[0])   # 뉴욕 23일 값은 한국 24일에 안다
    assert np.isnan(got[4])                                                               # 한 달 묵은 값으로 0이라고 하지 않는다
    rate = data.align(pd.Series([3.0, 3.1], days[:2]), days, cat.DRIVER["KTB3Y"])
    assert rate[1:3] == pytest.approx([0.1, 0.0])                                         # 한국 금리는 그날 값, %p 차이
    conn.cursor().executemany("INSERT INTO macro_raw (series, obs_date, value, name, source, payload_hash, revision) VALUES (%s,%s,%s,'x','x','x',1)", [
        ("KTB3Y", days[0], 3.0), ("KTB3Y", days[1], 3.1), ("RATE_Y0101", days[1], 3.2), ("RATE_Y0101", days[2], 3.4)])
    x = data.drivers(conn, days)
    assert set(x) == {"KTB3Y"} and x["KTB3Y"][1:3] == pytest.approx([0.2, 0.2])            # 과거와 매일 받는 계열을 잇는다


def test_events_and_groups_from_db(conn):
    db.save_master(conn, date(2026, 12, 1), [synth.master(1, sector="0021"), synth.master(2) | {"symbol": "000660", "sector": "0013"}, synth.master(3, sector="9999")])
    assert list(data.groups_of(conn, np.array(["000010", "000660", "000030", "999990"]))) == [
        cat.load_groups()[0].get("0021", ""), "반도체", "", ""]
    days = pd.DatetimeIndex(["2026-12-23", "2026-12-24", "2026-12-28"])
    names = [("1", "000010", "주요사항보고서(유상증자결정)", "2026-12-24"), ("2", "000010", "[기재정정]주요사항보고서(유상증자결정)", "2026-12-28"),
             ("3", "000010", "단일판매ㆍ공급계약체결", "2026-12-26"), ("4", "000010", "주요사항보고서(자기주식취득신탁계약해지결정)", "2026-12-24"),
             ("5", "000660", "현금ㆍ현물배당결정", "2026-12-23"), ("6", "000660", "주식소각결정", "2026-12-28")]
    conn.cursor().executemany("INSERT INTO disclosure (rcept_no, symbol, report_nm, rcept_dt, corp_code, usable_from) "
                              "VALUES (%s,%s,%s,%s,'x','2026-12-29')", names)
    got = data.events(conn, days, np.array(["000010", "000660"]))
    assert set(got.itertuples(index=False, name=None)) == {(1, 0, "RIGHTS"), (2, 0, "CONTRACT"), (0, 1, "DIVIDEND"), (2, 1, "CANCEL")}


def test_flow_features_use_only_published_days(market):
    p = market.p
    T, n = p.f["close"].shape
    raw = {("flow_investor", c): np.zeros((T, n)) for c in ("frgn_qty", "orgn_qty", "fund_qty", "prsn_qty")}
    raw[("flow_investor", "volume")] = np.full((T, n), 100.0)
    raw[("flow_investor", "frgn_qty")][500] = 50
    raw[("flow_credit", "left_rate")] = np.ones((T, n))
    raw[("flow_credit", "left_rate")][500:] = 3
    out = data.flow_features(p, raw)
    assert not out["frgn_5"][500].any() and out["frgn_5"][501] == pytest.approx(0.1) and not out["frgn_5"][506].any()
    assert (out["credit"][502] == 1).all() and (out["credit"][503] == 3).all() and "short_5" not in out


def test_nightly_needs_prices_and_enough_history(collector, conn):
    synth.store(conn, synth.market(3, "2026-11-02", "2027-01-05", "2027-01-05", splits=False))
    assert run.nightly(collector(datetime(2027, 1, 5, 22, 20))) is False
    row = conn.execute("SELECT status, detail FROM job_run WHERE job = 'factor_exam'").fetchone()
    assert row["status"] == "FAILED" and row["detail"]["not_ready"]               # 자료가 모자란 것은 고장이 아니라 알리지 않는다
    assert conn.execute("SELECT count(*) AS n FROM alert_log").fetchone()["n"] == 0
    with pytest.raises(RuntimeError, match="시세가 아직"):
        run.nightly(collector(datetime(2027, 1, 6, 22, 20)))


def test_nightly_from_the_database(collector, conn):
    """저장한 시세와 환율만으로 시험과 매일 점검이 끝까지 돈다. 같은 날 다시 돌리면 아무것도 더하지 않는다."""
    p = synth.market(48, "2024-08-01", "2027-01-05", "2027-01-05", splits=False)
    synth.store(conn, p)
    db.save_master(conn, p.days[-1].date(), [synth.master(i, symbol=s, sector="0008" if i % 2 else "0013") for i, s in enumerate(p.symbols)])
    rng = np.random.default_rng(0)
    conn.cursor().executemany("INSERT INTO macro_raw (series, obs_date, value, name, source, payload_hash, revision) VALUES ('USDKRW',%s,%s,'x','x','x',1)",
                              list(zip(p.days, 1300 * np.exp(rng.normal(0, 0.005, len(p.days)).cumsum()), strict=True)))
    c = collector(datetime(2027, 1, 5, 22, 20))
    assert run.nightly(c) and run.nightly(c)
    r = conn.execute("SELECT * FROM factor_run").fetchall()
    assert len(r) == 1 and r[0]["as_of"] == date(2027, 1, 5) and "SPX" in r[0]["info"]["missing"] and "frgn_5" in r[0]["info"]["missing"]
    kinds = {x["kind"] for x in conn.execute("SELECT DISTINCT h.kind FROM factor_exam e JOIN factor_hypo h ON h.id = e.hypo_id")}
    assert kinds == {"SENS", "PRED", "PAIR"} and conn.execute("SELECT count(*) AS n FROM factor_stock").fetchone()["n"] == 48
    jobs = conn.execute("SELECT job, count(*) AS n FROM job_run WHERE status = 'OK' GROUP BY 1").fetchall()
    assert {x["job"]: x["n"] for x in jobs} == {"factor_exam": 1, "factor_watch": 1}
