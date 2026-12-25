"""급등 관찰, 급등 사례 연구, 급등·급락 모델. 뜻이 정한 대로인지, 뒤의 정보를 쓰지 않는지, 관계없는 시장에서 특징을 지어내지 않는지, 기록을 고칠 수 없는지 본다."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from test_collect import calendar
from test_screen import LAST, cube, made

from stockdash import mail
from stockdash.api import create_app
from stockdash.brain import example
from stockdash.config import KST
from stockdash.jobs import NotReady
from stockdash.model import learn
from stockdash.model.rules import COST
from stockdash.screen import exam, fields
from stockdash.screen import nightly as screen_nightly
from stockdash.surge import cases, exits, model, nightly, report, study, view, watch
from stockdash.surge.cases import DOWN, UP

NIGHT = datetime(2027, 2, 24, 22, 50, tzinfo=KST)
SHORT = ("2026H1", "2026H2")


@pytest.fixture(scope="module")
def market():
    return example.make(LAST, T=900, n=120)


@pytest.fixture(scope="module")
def full(market):
    return cube(market)


@pytest.fixture(scope="module")
def after(full):
    return cases.outcomes(full)


@pytest.fixture(scope="module")
def found():
    """심은 관계를 알아볼 만큼 큰 시장"""
    c = cube(example.make(LAST, T=1300, n=200))
    return study.run(c, 0, c.seal, c.T)


def one(close, opens=None, high=None, low=None):
    """종목 하나짜리 시장. 비교할 시장 평균은 0이다."""
    f = lambda v: np.asarray(close if v is None else v, dtype=np.float32)[:, None]
    T = len(close)
    base = np.vstack([f(None)[:1], f(None)[:-1]])
    shut = np.nan_to_num(f(opens)) >= np.floor(base * 1.3)
    parts = {"close": f(None), "open": f(opens), "shut": shut.astype(np.int8), "high": f(high), "low": f(low), "u:path": np.zeros((61, T), np.float32),
             "t": np.arange(T, dtype=np.int32), "col": np.zeros(T, np.int32)}
    return exam.Cube({"days": [str(date(2027, 1, 4) + timedelta(i)) for i in range(T)], "symbols": ["000010"], "names": ["가"], "options": {}}, parts)


# ───────────── 급등의 뜻 ─────────────
def test_surge_is_measured_from_the_price_we_could_have_paid():
    # 시가에 이미 8% 올랐고 그 뒤 3%만 더 올랐다. 전일 종가로 재면 급등이지만 산 사람에게는 아니다
    c = one([100, 111, 111, 111, 111, 111, 111, 111], opens=[100, 108, 111, 111, 111, 111, 111, 111])
    o = cases.outcomes(c)
    assert o.y[UP][0] == 0 and o.missed[0] and o.ret[5][0] == pytest.approx(111 / 108 - 1, abs=1e-6)
    # 장중에만 닿은 것은 세지 않고, 5거래일째 종가까지 센다
    c = one([100, 101, 102, 103, 104, 110, 90, 90], high=[100, 101, 115, 103, 104, 110, 90, 90])
    o = cases.outcomes(c)
    assert o.y[UP][0] == 0                                          # 산 가격은 101이다
    c = one([100, 100, 102, 103, 104, 110, 90, 90])
    o = cases.outcomes(c)
    assert o.y[UP][0] == 1 and o.y[DOWN][0] == 0 and o.y[DOWN][1] == 1 and np.isnan(o.y[UP][3])      # 아직 5거래일이 지나지 않았다


def test_nothing_is_known_before_it_happens(market, full):
    """뒷날을 잘라 낸 자료로 다시 만들어도 그날까지의 값이 같아야 한다"""
    cut = full.T - 40
    b = fields.build(**made(market, cut - 1))
    old = exam.Cube(b["info"], b["parts"] | exam.market(b["parts"]))
    keep = full.parts["t"] < cut
    (names, a), (same, z) = model.inputs(old), model.inputs(full)
    assert names == same and np.array_equal(old.parts["t"], full.parts["t"][keep])
    np.testing.assert_allclose(a, z[keep], atol=2e-3)
    for rule in watch.RULES:
        x, y = watch.rows_of(old, rule), watch.rows_of(full, rule)
        assert np.array_equal(x, y[full.parts["t"][y] < cut])
    late = old.parts["t"] >= cut - 5
    o = cases.outcomes(old)
    assert np.isnan(o.y[UP][late]).all() and np.isfinite(o.y[UP][~late]).mean() > 0.95


# ───────────── 고르기 ─────────────
def test_rules_pick_what_they_say(full):
    p = full.parts
    for rule in watch.RULES:
        rows = watch.rows_of(full, rule)
        v = lambda k, rows=rows: p[f"f:{k}"][rows]
        assert len(rows) > 50 and np.bincount(p["t"][rows]).max() <= watch.MOST
        assert (v("value_surge") >= 1.5).all() and (v("ret_1") > 0).all() and (v("ret_1") < 0.05).all() and (v("atr_pct") <= 0.08).all()
        for k in ("ev_RIGHTS", "ev_CB"):
            assert f"f:{k}" not in p or (v(k) > 19).all()
    v = lambda k: p[f"f:{k}"][watch.rows_of(full, "volume")]
    assert (v("rel_ret_20") > 0).all() and (v("pos_20") >= 0.8).all()
    rows = watch.rows_of(full, "squeeze")
    assert (p["f:band_low"][rows] <= 0.3).all() and (np.abs(p["f:ret_20"][rows] - 0.025) <= 0.0751).all()
    day = p["t"][rows]
    for d in np.unique(day)[:30]:
        assert (np.diff(p["f:value_surge"][rows[day == d]]) <= 0).all()


def test_alike_counts_only_finished_days_and_spaces_them(full, after):
    a = watch.Alike(full, after)
    row = len(full.parts["t"]) - 3
    got = a.of(row)
    assert got["n"] == watch.ALIKE and 0 <= got["up"] <= 1 and 0.01 < got["up_usual"] < 0.2
    assert full.parts["t"][a.ok].max() < full.T - 5


# ───────────── 파는 방법 ─────────────
def test_exits_by_hand():
    path = [100, 100, 104, 111, 112, 103, 102, 101, 101, 101, 101, 101, 101, 101, 101, 101, 101, 101, 101, 101, 101, 101]
    opens = [100, 100, 101, 105, 113, 109, 102, *path[7:]]
    c = one(path, opens=opens)
    t, col = np.array([0]), np.array([0])
    buy, state = exits.enter(c, t, col)
    assert buy[0] == 100 and state[0] == 0
    got = {k: (round(float(r[0]), 4), int(h[0])) for k, (r, h) in exits.sell(c, t, col, buy, np.array([0.02])).items()}
    assert got["H1"] == (0.0, 1) and got["H5"] == (0.03, 5)
    assert got["GOAL"] == (0.13, 3)                                 # 3일째 종가가 +11%, 다음 날 시가 113에 판다
    assert got["TRAIL"] == (0.02, 5)                                # 최고 종가 112에서 7% 넘게 내린 103, 다음 날 시가 102
    assert got["H20"] == (0.01, 20) and got["ATR"] == (0.01, 20)    # 끝까지 걸리지 않으면 20거래일째 종가


def test_entry_is_skipped_when_the_open_ran_away():
    states = [int(exits.enter(one([100, x, x], opens=[100, x, x]), np.array([0]), np.array([0]))[1][0]) for x in (103, 104, 96, 130)]
    assert states == [0, 3, 3, 2]                                   # 130은 최대 상승폭으로 시작해 살 수 없다
    assert exits.enter(one([100, 101]), np.array([1]), np.array([0]))[1][0] == 1
    stopped = one([100, 100, 100], opens=[100, np.nan, 100])
    assert exits.enter(stopped, np.array([0]), np.array([0]))[1][0] == 2


def test_every_exit_is_compared_on_the_same_entries(full):
    t, col = watch.history(full, "volume")
    atr = cases.grid(full, full.parts["f:atr_pct"])[t, col]
    got = exits.compare(full, t, col, atr)
    assert [r["id"] for r in got["rows"]] == list(exits.EXITS) and got["n"] < len(t)
    base = got["rows"][0]
    assert base["diff"] == 0 and base["diff_p"] is None
    for r in got["rows"][1:]:
        assert r["diff"] == pytest.approx(r["net"] - base["net"], abs=1e-9) and 1 <= r["hold"] <= 20


# ───────────── 모의 거래 ─────────────
def test_paper_trades_do_not_pile_up():
    c = one([100, 100, 102, 104, 106, 108, 107, 100, 100, 100, 100, 103], opens=[100, 100, 102, 104, 106, 108, 107, 100, 100, 100, 100, 103])
    pick = lambda t: {"rule": "volume", "as_of": c.day(t), "symbol": "000010", "name": "가"}
    rows = {r["as_of"]: r for r in watch.trades(c, [pick(t) for t in (0, 2, 4, 5, 10, 11)])}
    assert list(rows) == [c.day(10), c.day(5), c.day(0)]            # 5거래일 안에 다시 걸린 것은 새로 사지 않는다
    first = rows[c.day(0)]
    assert first["state"] == "모의 매도" and first["net"] == pytest.approx(0.08 - COST, abs=1e-6) and first["high"] == pytest.approx(0.08, abs=1e-6)
    assert rows[c.day(10)]["state"] == "모의 보유" and watch.trades(c, [pick(11)])[0]["state"] == "매수 대기"
    s = watch.summary(c, list(rows.values()))
    assert s == {"n": 2, "open": 1, "skipped": 0}                   # 30건이 안 되면 건수만


# ───────────── 연구 ─────────────
def test_study_finds_what_was_planted(found):
    r = {x["id"]: x for x in found["traits"]}
    assert found["cases"]["open"]["up"] > 200 and r["frgn_5"]["found"] and r["frgn_5"]["back"][-1]["b"] > study.LEAST_GAP
    assert r["frgn_5"]["lead"] <= 10 and r["frgn_5"]["back"][0]["q"] > study.Q       # 두 달 전에는 차이가 없다
    lit = r["frgn_5"]["signal"]["open"]
    assert lit[UP]["rate"] > lit[UP]["usual"]
    assert not {"vol_20", "atr_pct", "mcap"} & set(r) and found["tests"] == len(r) * len(study.BACK)
    assert found["days"]["open"][1] < found["days"]["seal"][0]
    assert found["after"]["open"]["mean"][0] == 0 and len(found["after"]["open"]["mean"]) == 21


@pytest.mark.parametrize("seed", [40, 41, 42])
def test_study_does_not_invent_traits(seed):
    """아무 관계도 심지 않은 시장. 급등은 있지만 미리 알 수 있는 특징은 없다."""
    c = cube(example.make(LAST, T=900, n=120, seed=seed, planted=False))
    b = study.run(c, 0, c.seal, c.T)
    assert b["cases"]["open"]["up"] > 100 and b["found"] <= 1 and b["sure"] == 0


def test_peers_are_alike_and_did_not_surge(full, after):
    near = study.similar(full)
    s = study.find(full, after, UP, near, 0, full.seal)
    y, side, vol = (cases.grid(full, v) for v in (after.y[UP], full.parts["f:market"], cases.level(full, "vol_20")))
    assert (y[s.t, s.col] == 1).all() and (y[s.t[:, None], s.peer] == 0).all() and (side[s.t, s.col][:, None] == side[s.t[:, None], s.peer]).all()
    gap = lambda peer: np.nanmean(np.abs(vol[s.t, s.col][:, None] - vol[s.t[:, None], peer]))
    assert gap(s.peer) < gap(np.random.default_rng(0).integers(0, 120, s.peer.shape)) / 2      # 아무렇게나 고른 것보다 변동성이 훨씬 가깝다
    calm = ~study.moved(full, 0.10)
    assert calm[s.t, s.col].all() and calm[s.t[:, None], s.peer].all()
    assert ((s.t + s.col) % 5 == 0).all()


# ───────────── 모델 ─────────────
def test_top_ten_and_pr_auc_by_hand():
    t, score = np.repeat([0, 1], 4), np.array([4, 3, 2, 1, 1, 2, 3, 4.0])
    y = np.array([1, 0, 0, 0, 0, 0, 1, 1.0])
    usual, top = model.top_rates(t, score, y, 2)
    assert usual.tolist() == [0.25, 0.5] and top.tolist() == [0.5, 1.0]
    assert model.average_precision(np.array([4, 3, 2, 1]), np.array([1, 0, 1, 0])) == pytest.approx((1 + 2 / 3) / 2)
    assert sorted(model.best_rows(t, score, 1).tolist()) == [0, 7]


def test_a_model_without_skill_fails(full, after):
    """변동성 순서를 그대로 내는 모델은 급등을 꽤 맞히지만 합격해서는 안 된다"""
    d = model.Data(full, after)
    i = np.flatnonzero((d.rows.t >= full.T - 250) & (d.rows.t < full.T - 5))
    base = float(np.nanmean(after.y[UP][i]))
    rank = np.nan_to_num(d.rows.vol[i])
    part = {"name": "2026H2", "i": i, "t": d.rows.t[i], "prob": base * (0.5 + rank / rank.mean() / 2), "base": np.full(len(i), base), "calib": {}}
    m = model.measure(d, UP, [part])
    ok = {k["id"]: k["ok"] for k in m["checks"]}
    assert m["lift10"] > 1.2 and not ok["vol"] and not m["passed"] and m["t_vol"] == 0


# ───────────── 저장과 규칙 ─────────────
@pytest.fixture
def ready(conn, settings, market):
    calendar(conn, settings, date(2023, 1, 1), date(2027, 12, 31))
    screen_nightly.put(conn, LAST, fields.build(**made(market)))
    return conn


@pytest.fixture
def web(conn, settings, tmp_path):
    app = create_app(settings, connect=lambda: nullcontext(conn), dist=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-stockdash": "1"}) as c:
        yield c


def enroll(conn, full, after, monkeypatch):
    conn.execute("INSERT INTO trial_log (recipe, recipe_hash, hypothesis) VALUES ('{}', 'x', '시험')")
    monkeypatch.setattr(model, "shuffled_gain", lambda *a: 0.3)
    return model.register(conn, model.Data(full, after), SHORT, learn.SEEDS[:1])


def test_candidates_are_written_once_before_the_open(ready, full, collector, web):
    assert web.get("/api/surge").json()["as_of"] is None and web.get("/api/surge/latest").json() == {"as_of": None, "n": 0, "spot": None}
    c = collector(NIGHT.replace(tzinfo=None))
    late = replace_now(c, datetime(2027, 2, 25, 9, 0, tzinfo=KST))
    with pytest.raises(NotReady, match="이미 열렸습니다"):
        nightly.make(late, LAST)
    got = nightly.make(c, LAST)
    assert set(got) == set(watch.RULES) and nightly.make(c, LAST) == {}                         # 두 번째에는 적지 않는다
    d = web.get("/api/surge").json()
    assert d["as_of"] == str(LAST) and d["target"] == "2027-02-25" and d["stage"] == "none" and not d["ready"]
    assert len(d["rows"]) == d["n"] and all(r["alike"] is None and "up" not in r and r["days"] == 1 for r in d["rows"])      # 등록 전에는 과거 성적을 보이지 않는다
    assert {x["rule"]: x["found"] for x in d["scans"]} == got and web.get("/api/surge/latest").json()["n"] == d["n"]
    for sql in ("UPDATE surge_watch SET rank = 9", "DELETE FROM surge_scan", "TRUNCATE surge_watch CASCADE", "DELETE FROM surge_watch"):
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(sql)
    with pytest.raises(psycopg.errors.CheckViolation):
        ready.execute("INSERT INTO surge_scan (rule, as_of, target, scanned, found, at) VALUES ('x', '2027-02-24', '2027-02-25', 1, 0, '2027-02-25 09:00+09')")


def replace_now(c, now):
    from copy import copy
    out = copy(c)
    out.now = lambda: now
    return out


def test_yesterdays_data_is_not_used_for_today(ready, collector):
    with pytest.raises(NotReady, match="아직 없습니다"):
        nightly.cube(ready, date(2027, 2, 25))


def test_mail_carries_only_the_count(ready, collector, monkeypatch):
    c = collector(NIGHT.replace(tzinfo=None))
    c.settings = replace(c.settings, mail_host="smtp.example.com", mail_user="me@example.com", mail_password="pw")
    sent = []
    monkeypatch.setattr(mail, "send", lambda s, subject, body: sent.append(subject + body) or True)
    monkeypatch.setattr(nightly, "last_finished", lambda c: LAST)
    assert nightly.run(c) and nightly.run(c) and len(sent) == 1
    n = view.count(ready, LAST)
    assert f"{n}종목" in sent[0]
    for r in ready.execute("SELECT symbol, name FROM surge_watch"):
        assert r["symbol"] not in sent[0] and r["name"] not in sent[0]


def test_order_is_register_then_run_then_study(ready, full, after, found, monkeypatch, collector):
    d = model.Data(full, after)
    with pytest.raises(RuntimeError, match="5거래일 예측 모델의 실험을 먼저"):
        model.register(ready, d)
    with pytest.raises(RuntimeError, match="실험을 먼저 등록하세요"):
        study.save(ready, full)
    with pytest.raises(psycopg.errors.RaiseException, match="먼저 등록해야"):
        ready.execute("INSERT INTO surge_study (as_of, seal_from, body) VALUES ('2027-02-24', '2026-02-24', '{}')")
    with pytest.raises(RuntimeError, match="등록한 실험이 없습니다"):
        model.run(ready, d, None)
    rows = enroll(ready, full, after, monkeypatch)
    assert [(r["target"], r["kind"]) for r in rows] == model.TRIALS and view._stage(ready) == "wait"
    assert model.register(ready, d) == rows                                                     # 다시 등록해도 처음 것이 남는다
    with pytest.raises(RuntimeError, match="자료가 필요합니다"):
        model.run(ready, d, date(2027, 6, 30))
    monkeypatch.setattr(model, "MIN_T", 1.0)                                                    # 기준은 등록할 때 함께 적혔다
    monkeypatch.setitem(model.RULES, "t", 1.0)
    with pytest.raises(RuntimeError, match="설정이나 입력이 바뀌었습니다"):
        model.run(ready, d, None)
    monkeypatch.undo()
    monkeypatch.setattr(study, "run", lambda *a: found)
    study.save(ready, full)
    row = ready.execute("SELECT as_of, seal_from FROM surge_study").fetchone()
    assert row == {"as_of": LAST, "seal_from": date.fromisoformat(full.day(full.seal))}
    with pytest.raises(RuntimeError, match="새 거래일이 0일뿐"):
        study.save(ready, full)
    with pytest.raises(psycopg.errors.RaiseException, match="다시 열 수 없습니다"):
        ready.execute("INSERT INTO surge_study (as_of, seal_from, body) VALUES ('2027-08-24', '2027-02-24', '{}')")
    # 이제 후보 옆에 닮은 사례를 보인다
    nightly.make(collector(NIGHT.replace(tzinfo=None)), LAST)
    got = [r["detail"]["alike"] for r in ready.execute("SELECT detail FROM surge_watch")]
    assert got and all(a["n"] == watch.ALIKE for a in got)


def test_trials_to_probabilities(ready, full, after, monkeypatch, tmp_path, web, collector, capsys):
    """등록, 실행, 이번 반기 모델, 오늘의 확률까지. 실험은 한 번만 돌릴 수 있고 바뀐 모델 파일은 쓰지 않는다."""
    enroll(ready, full, after, monkeypatch)
    d = model.Data(full, after)
    out = model.run(ready, d, None)
    assert len(out) == 4 and all({"brier", "t", "vol", "folds", "miss"} <= {k["id"] for k in m["checks"]} for m in out)
    assert all(m["passed"] == all(k["ok"] for k in m["checks"]) for m in out) and "top5" in out[0] and "calm5" in out[0]
    with pytest.raises(RuntimeError, match="이미 실행했습니다"):
        model.run(ready, d, None)
    # 합격 여부와 관계없이 그다음 길을 보려고 합격한 결과를 하나 더 둔다
    best = {k["trial_no"]: k for k in ready.execute("SELECT * FROM surge_trial")}
    fake = {"brier": 0.0}
    monkeypatch.setattr(model, "winners", lambda c: {r["target"]: r | {"metrics": fake} for r in best.values() if r["kind"] == "logit"})
    picks = model.predict(ready, d, tmp_path / "models")
    rows, extra = picks[watch.MODEL]
    assert len(rows) == model.SHOWN and (full.parts["t"][rows] == full.T - 1).all()
    assert [e["up"] for e in extra] == sorted((e["up"] for e in extra), reverse=True)
    for e in extra:                                                                             # 근거를 더하면 평소와의 차이가 된다
        assert e["usual"] + sum(g for _, g in e["why"]) + e["rest"] == pytest.approx(e["up"], abs=1e-6) and 0 < e["down"] < 1
    assert model.predict(ready, d, tmp_path / "models")[watch.MODEL][1] == extra
    path = ready.execute("SELECT file_path FROM surge_model LIMIT 1").fetchone()["file_path"]
    with open(path, "ab") as f:
        f.write(b" ")
    with pytest.raises(RuntimeError, match="저장할 때와 다릅니다"):
        model.predict(ready, d, tmp_path / "models")
    lab = web.get("/api/surge/study").json()
    assert lab["study"] is None and len(lab["trials"]) == 4 and lab["stage"] in ("pass", "fail") and all(t["metrics"]["deciles"] for t in lab["trials"])
    watch.scan(ready, full, NIGHT, None, picks)
    d = web.get("/api/surge").json()
    assert d["rows"][0]["up"] == pytest.approx(extra[0]["up"]) and sum(watch.MODEL in r["rules"] for r in d["rows"]) == model.SHOWN
    report.main(collector(NIGHT.replace(tzinfo=None)), "show")
    text = capsys.readouterr().out
    assert "급등 모델 1." in text and "주문 신호가 아닙니다" in text


def test_a_failed_model_shows_no_probability(ready, full, after, monkeypatch, collector, web):
    rows = enroll(ready, full, after, monkeypatch)
    for r in rows:
        ready.execute("INSERT INTO surge_result (trial_no, as_of, passed, metrics) VALUES (%s, %s, %s, %s)", (r["trial_no"], LAST, r["target"] == DOWN, '{"brier": 0.1}'))
    monkeypatch.setattr(model, "predict", lambda *a: pytest.fail("불합격인데 확률을 만들었다"))
    nightly.make(collector(NIGHT.replace(tzinfo=None)), LAST)
    d = web.get("/api/surge").json()
    assert d["stage"] == "fail" and all("up" not in r for r in d["rows"])


def test_missing_nights_keep_the_stage_open(ready, full, collector):
    said = []
    assert not report.verify(ready, LAST, out=said.append) and "0거래일" in said[0]
    for rule in watch.RULES:
        for t in range(full.T - 21, full.T - 1):
            if (rule, t) != ("squeeze", full.T - 5):
                day = date.fromisoformat(full.day(t))
                watch.record(ready, full, rule, t, date.fromisoformat(full.day(t + 1)), np.array([], int), datetime(day.year, day.month, day.day, 22, 50, tzinfo=KST))
    said.clear()
    report.verify(ready, LAST, out=said.append)
    assert "20거래일 가운데 후보를 적지 못한 날 1일" in said[0] and said[0].startswith("✗")
