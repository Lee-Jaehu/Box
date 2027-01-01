"""4단계: 매일 예측 → 잠금 → 다시 계산 → 채점 → 성적표. 가짜 시장을 실제 PostgreSQL에 넣고 처음부터 끝까지 돌린다."""

import hashlib
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import psycopg
import pytest
from psycopg.types.json import Jsonb
from synth import HOURS, index_rows, market, master, price_rows, store, vanish

from stockdash import cal, db, forecast_view, mail, model_view, scorecard, views
from stockdash.config import KST
from stockdash.model import features, judge, learn, observe, panel, trials
from stockdash.model.dataset import labels
from stockdash.model.rules import COST

COLUMNS = features.SETS["가+나"]


@pytest.fixture(scope="module")
def world():
    """가짜 시장과 그 시장의 앞부분만으로 배운 모델"""
    p = market(40, start="2025-01-02", end="2027-03-31", last="2027-02-26", edge=0.9, seed=3)
    r = features.build(p)
    lab = labels(p, r)
    fit = np.flatnonzero((r.t < 400) & np.isfinite(lab.ret) & np.isfinite(r.vol))
    model = learn.fit_logistic(COLUMNS, r.X[fit], lab.y[fit], np.ones(len(fit)))
    raw = model.predict(r.X[fit])
    y, z, w = lab.y[fit], lab.ret[fit] / (r.vol[fit] * 5 ** 0.5), np.ones(len(fit))
    return p, {"model": model, "calib": learn.calibrate(raw, y, z, w, raw, y, z, w), "inputs": learn.input_ref(COLUMNS, r.X[fit], r.t[fit])}


def install(conn, models, folder, version="v1.0"):
    data = learn.to_bytes(models)
    path = folder / f"{version}.json"
    path.write_bytes(data)
    recipe = trials.recipe("logit", "가+나")
    conn.execute("INSERT INTO strategy_version (version, recipe, recipe_hash) VALUES (%s, %s, %s)",
                 (version, Jsonb(recipe), trials.payload_hash(recipe)))
    conn.execute("INSERT INTO stage_history (version, stage, reason, evidence, decided_by) VALUES (%s, 'OBSERVE', '시험', '{}', 'SYSTEM')", (version,))
    conn.execute("INSERT INTO model_artifact (model_id, version, fit_from, fit_to, valid_from, valid_to, data_hash, code_commit, seed, "
                 "file_path, file_sha256, calibration, tech_checks) VALUES (%s, %s, '2025-01-02', '2026-10-01', '2026-11-02', "
                 "'2027-06-30', 'h', 'c', 7, %s, %s, '{}', '[]')", (f"{version}-2027H1", version, str(path), hashlib.sha256(data).hexdigest()))


def at(day, hh, mm=0):
    return datetime.combine(day, time(hh, mm))


@pytest.fixture
def ready(conn, world, tmp_path):
    """D−2일까지는 공식 시세, D−1일은 증권사 시세만 있는 저녁"""
    p, models = world
    t = 505                                                          # D−1
    store(conn, p, range(t))
    db.save_prices(conn, price_rows(p, [t], "KIS"))
    db.save_index(conn, index_rows(p, [t]))
    install(conn, models, tmp_path)
    return p, t, p.days[t].date(), p.days[t + 1].date()


def test_a_whole_cycle(conn, world, ready, collector, monkeypatch):
    p, t, last, d = ready
    evening = collector(at(last, 21))
    assert observe.predict(evening)
    run = conn.execute("SELECT * FROM prediction_run").fetchone()
    assert (run["trade_date"], run["last_day"], run["no_buy"]) == (d, last, None) and run["row_count"] == 40
    rows = conn.execute("SELECT * FROM prediction ORDER BY rank").fetchall()
    exp = [float(r["exp_net"]) for r in rows]
    assert exp == sorted(exp, reverse=True) and len(rows) == 40            # 후보만이 아니라 전부 저장한다
    buys = [r for r in rows if r["is_candidate"]]
    assert 0 < len(buys) == run["candidates"] <= 10
    good = [r for r in rows if r["exp_net"] > 0]
    assert buys == good[:10] and all(r["excluded_by"] == "자리 없음" for r in good[10:])
    assert all(r["excluded_by"] is None for r in rows if r["exp_net"] <= 0)
    # 학습 때처럼 전체 기간으로 만든 입력과 같은 예측이 나온다
    whole = panel.load(conn, last)
    full = features.build(whole, first=t)
    raw = world[1]["model"].predict(full.X)
    mine = {r["symbol"]: float(r["prob"]) for r in rows}
    assert np.allclose([mine[s] for s in whole.symbols[full.col]], world[1]["calib"].prob(raw), atol=1e-6)
    # 이유를 모두 더하면 확률과 평소 확률의 차이가 된다
    for r in conn.execute("SELECT p.prob, p.base_prob, x.top, x.rest FROM prediction p JOIN prediction_reason x USING (trade_date, version, symbol)"):
        assert sum(g for _, g in r["top"]) + float(r["rest"]) == pytest.approx(float(r["prob"] - r["base_prob"]), abs=1e-9)
    assert conn.execute("SELECT count(*) AS n FROM price_range_forecast WHERE q10 < 0 AND q90 > 0").fetchone()["n"] == 200
    assert observe.predict(evening) and conn.execute("SELECT count(*) AS n FROM prediction").fetchone()["n"] == 40   # 다시 불러도 그대로

    # 07:50 잠금과 메일
    sent = []
    monkeypatch.setattr(mail, "send", lambda s, subject, body: sent.append(subject + body) or True)
    assert not observe.lock(collector(at(d, 7, 49)))
    assert observe.lock(collector(at(d, 7, 50))) and observe.lock(collector(at(d, 8, 5)))
    dig = conn.execute("SELECT * FROM prediction_digest").fetchone()
    assert len(sent) == 1 and dig["digest"] in sent[0] and dig["emailed_at"] and dig["row_count"] == 40
    assert not any(r["symbol"] in sent[0] for r in rows)                   # 종목은 밖으로 내보내지 않는다
    for q in ("UPDATE prediction SET prob = 0.5", "DELETE FROM prediction_run", "UPDATE prediction_digest SET digest = 'x'",
              "UPDATE prediction_digest SET emailed_at = NULL", "DELETE FROM prediction_digest",
              ("INSERT INTO prediction SELECT trade_date, version, 'ZZZZZZ', model_id, prob, base_prob, exp_net, rank, entry_cap, is_candidate, "
              "excluded_by, input_hash, saved_at FROM prediction LIMIT 1")):
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(q)

    # 공식 시세가 들어오기 전에는 기다리고, 들어오면 같은 신호가 다시 나온다
    noon = collector(at(d, 13, 50))
    assert not observe.score(noon)
    db.save_prices(conn, price_rows(p, [t]))
    assert observe.score(noon)
    check = conn.execute("SELECT * FROM prediction_check").fetchone()
    assert check["same"] and check["digest_ok"] and check["detail"]["max_prob_diff"] < 0.002
    assert conn.execute("SELECT count(*) AS n FROM score_day").fetchone()["n"] == 0

    # D+4일의 공식 시세가 들어온 다음 날 채점한다
    later = range(t + 1, t + 6)
    db.save_prices(conn, price_rows(p, list(later)[:4]))
    db.save_index(conn, index_rows(p, later))
    after = collector(at(p.days[t + 6].date(), 13, 50))
    assert not observe.score(after) and conn.execute("SELECT count(*) AS n FROM score").fetchone()["n"] == 0
    db.save_prices(conn, price_rows(p, [t + 5]))
    assert observe.score(after)
    f, s = p.f, conn.execute("SELECT * FROM score ORDER BY symbol").fetchall()
    adj_open, adj_close = (f["open"] / f["cum"])[t + 1], (f["close"] / f["cum"])[t + 5]
    want = adj_close / adj_open - 1
    assert np.allclose([float(x["realized_ret"]) for x in s], want) and [x["hit"] for x in s] == (want > COST).tolist()
    k = p.index["KOSPI"]
    assert float(s[0]["kospi_ret"]) == pytest.approx(round(k[t + 5], 2) / round(k[t + 1] * 0.999, 2) - 1)
    day = conn.execute("SELECT * FROM score_day").fetchone()
    prob = np.array([mine[x["symbol"]] for x in s])
    ic = judge.daily_ic(np.zeros(40), prob, want).iloc[0]
    assert float(day["ic"]) == pytest.approx(ic) and day["scored"] == 40 and day["missing"] == 0
    path = (f["close"] / f["cum"])[t + 1:t + 6] / (f["close"] / f["cum"])[t] - 1
    q = {(r["symbol"], r["horizon"]): r for r in conn.execute("SELECT * FROM price_range_forecast")}
    cover = [np.mean([q[s_, h + 1]["q10"] <= path[h, i] <= q[s_, h + 1]["q90"] for i, s_ in enumerate(p.symbols.tolist())]) for h in range(5)]
    assert [float(c) for c in day["cover"]] == pytest.approx(cover)

    # 화면 자료
    now = at(d, 9, 30).replace(tzinfo=KST)
    s2 = forecast_view.signals(conn, now)
    assert s2["current"] and s2["count"] == len(buys) and s2["rows"][0]["candidate"] and s2["rows"][0]["net"] is not None
    size = s2["rows"][0]["size"]
    assert size["qty"] == min(x["qty"] for x in size["rows"]) == int(2_000_000 / (s2["rows"][0]["cap"] * 1.000140527))
    assert not forecast_view.is_current(conn, run, at(p.days[t + 2].date(), 9).replace(tzinfo=KST))
    sym = buys[0]["symbol"]
    c = views.chart(conn, sym, 60, now)
    got = forecast_view.stock(conn, now, sym, c["closes"])
    assert got["status"] == "OK" and len(got["path"]) == 5 and got["path"][0]["d"] == d and len(got["past"]) == 1
    assert s2["cost"] == COST and got["cover"]["real"] == pytest.approx(cover[4]) and got["cover"]["rows"] == 40
    assert got["cover"]["state"] == "few" and got["cover"]["days"] == 1      # 하루만 채점하고 맞는다고 하지 않는다
    card = scorecard.card(conn, now)
    assert card["signals"]["n"] == len(buys) and card["live"]["days"] == 1 and not card["progress"]["ready"]
    assert model_view.model(conn)["live"]["days"] == 1


def test_a_changed_official_close_is_reported(conn, ready, collector):
    """증권사 종가와 공식 종가가 다르면 다시 계산한 신호가 달라지고, 저장한 예측은 그대로 둔다."""
    p, t, last, d = ready
    observe.predict(collector(at(last, 21)))
    top = conn.execute("SELECT symbol, entry_cap FROM prediction WHERE rank = 1").fetchone()
    rows = price_rows(p, [t])
    for r in rows:
        if r["symbol"] == top["symbol"]:
            r["close"], r["diff"], r["high"] = r["close"] * 2, r["diff"] + r["close"], r["close"] * 2
    db.save_prices(conn, rows)
    assert observe.score(collector(at(d, 13, 50)))
    check = conn.execute("SELECT * FROM prediction_check").fetchone()
    assert not check["same"] and top["symbol"] in check["detail"]["changed"] and check["digest_ok"] is None
    assert conn.execute("SELECT entry_cap FROM prediction WHERE rank = 1").fetchone()["entry_cap"] == top["entry_cap"]
    assert "다시 계산" in conn.execute("SELECT message FROM alert_log WHERE level = 'ACTION'").fetchone()["message"]
    pr = scorecard.progress(conn, "v1.0", at(d, 14).replace(tzinfo=KST))
    assert pr["wrong"] == [d] and [c["ok"] for c in pr["checks"]] == [False, False, True, False]


def test_later_news_does_not_change_the_recheck(conn, ready, collector):
    """저장한 뒤에 들어온 공시와 거래 제한은 다시 계산할 때 쓰지 않는다. 화면에서는 바로 빠진다."""
    p, t, last, d = ready
    observe.predict(collector(at(last, 21)))
    top = conn.execute("SELECT symbol FROM prediction WHERE rank = 1").fetchone()["symbol"]
    db.save_disclosures(conn, [{"rcept_no": "1", "symbol": top, "corp_code": "1", "report_nm": "주요사항보고서(유상증자결정)",
                                "rcept_dt": last, "usable_from": d}])
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, %s, true, '{단기과열}', '{}')",
                 (top, at(d, 7, 30).replace(tzinfo=KST)))
    db.save_prices(conn, price_rows(p, [t]))
    assert observe.score(collector(at(d, 13, 50))) and conn.execute("SELECT same FROM prediction_check").fetchone()["same"]
    row = forecast_view.signals(conn, at(d, 9, 5).replace(tzinfo=KST))["rows"][0]
    assert row["symbol"] == top and (row["status"], row["reason"]) == ("out", "단기과열") and row["news"] == ["주요사항보고서(유상증자결정)"]


def test_restrictions_holdings_and_exits(conn, ready, collector):
    p, t, last, _ = ready
    first = [r for r in conn.execute("SELECT DISTINCT symbol FROM price_raw ORDER BY 1 LIMIT 3")]
    a, b, c = (r["symbol"] for r in first)
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) SELECT symbol, %s, true, '{투자경고}', '{}' "
                 "FROM (SELECT DISTINCT symbol FROM price_raw WHERE symbol > %s) x", (at(last, 7, 30).replace(tzinfo=KST), c))
    f = p.f["close"][t]
    for s, opened, stop in ((a, t - 18, 1), (b, t - 3, f[1] * 1.01), (c, t, 1)):
        conn.execute("INSERT INTO position (version, symbol, opened_on, qty, cost_amount, stop_price) VALUES ('v1.0', %s, %s, 1, 1, %s)",
                     (s, p.days[opened].date(), float(stop)))
    observe.predict(collector(at(last, 21)))
    ex = {r["symbol"]: r for r in conn.execute("SELECT * FROM exit_decision")}
    assert ex[a]["holding_days"] == 20 and "최대 보유" in ex[a]["reasons"] and ex[a]["decision"] == "SELL"
    assert "손절" in ex[b]["reasons"] and ex[c]["holding_days"] == 2
    assert conn.execute("SELECT count(*) AS n FROM prediction WHERE is_candidate").fetchone()["n"] == 0
    why = {r["symbol"]: r["excluded_by"] for r in conn.execute("SELECT symbol, excluded_by FROM prediction WHERE exp_net > 0")}
    assert set(why.values()) <= {"투자경고", "보유 중"} and "투자경고" in why.values()


def test_expired_model_only_judges_exits(conn, ready, collector):
    """재학습이 실패하면 새로 사지 않고, 보유 종목은 이전 모델로 계속 판정한다."""
    p, t, last, d = ready
    conn.execute("ALTER TABLE model_artifact DISABLE TRIGGER no_change")      # 기간이 지난 것처럼 만든다
    conn.execute("UPDATE model_artifact SET valid_to = %s", (last,))
    conn.execute("INSERT INTO position (version, symbol, opened_on, qty, cost_amount, stop_price) VALUES ('v1.0', %s, %s, 1, 1, 1)",
                 (p.symbols[0], p.days[t - 18].date()))
    assert observe.predict(collector(at(last, 21)))
    run = conn.execute("SELECT * FROM prediction_run").fetchone()
    assert run["no_buy"] == "이번 반기 모델 없음" and run["candidates"] == 0 and run["row_count"] == 40
    assert conn.execute("SELECT decision FROM exit_decision").fetchone()["decision"] == "SELL"
    todo = []
    views._forecast_todo(conn, at(d, 9).replace(tzinfo=KST), lambda a, *_: todo.append(a))
    assert todo == ["모델 재학습 필요"]


def test_retired_version_stops(conn, ready, collector):
    conn.execute("INSERT INTO stage_history (version, stage, reason, evidence, decided_by) VALUES ('v1.0', 'RETIRED', '시험', '{}', 'USER')")
    assert observe.predict(collector(at(ready[2], 21)))
    assert conn.execute("SELECT count(*) AS n FROM prediction_run").fetchone()["n"] == 0


def test_split_after_buying_moves_the_stop(conn, world):
    p = world[0]
    i, t = next((i, int(np.flatnonzero(p.f["factor"][:, i] < 0.5)[0])) for i in range(40) if (p.f["factor"][:, i] < 0.5).any())
    install_version = "INSERT INTO strategy_version (version, recipe, recipe_hash) VALUES ('v9', '{}', 'x')"
    conn.execute(install_version)
    raw = p.f["close"][t - 1, i]
    conn.execute("INSERT INTO position (version, symbol, opened_on, qty, cost_amount, stop_price) VALUES ('v9', %s, %s, 1, 1, %s)",
                 (p.symbols[i], p.days[t - 1].date(), float(raw * 0.9)))
    h, = observe.positions(conn, "v9", p.upto(t))
    assert h.stop == pytest.approx(raw * 0.9 * p.f["factor"][t, i]) and h.close > h.stop and h.day_tomorrow == 3


# ───────────── 저장하지 않는 경우 ─────────────
def test_when_nothing_is_saved(conn, ready, collector, world, monkeypatch):
    p, t, last, d = ready
    def rows():
        return conn.execute("SELECT count(*) AS n FROM prediction_run").fetchone()["n"]
    def error():
        return conn.execute("SELECT detail->>'error' AS e FROM job_run WHERE job = 'predict' ORDER BY started_at DESC LIMIT 1").fetchone()["e"]
    # 낮에는 오늘 종가가 아직 없다
    assert not observe.predict(collector(at(d, 14))) and "아직 다 들어오지 않았습니다" in error()
    # 07:50이 지나면 오늘 예측은 만들지 않는다. 그 전이면 아침에도 된다
    assert observe.target(conn, at(d, 7, 49)) == (d, last) and observe.target(conn, at(d, 7, 50))[0] == p.days[t + 2].date()
    # 계산하는 동안 07:50이 지난 경우
    clock = iter([at(d, 7, 49), at(d, 7, 49), at(d, 7, 49), at(d, 7, 51)])
    c = collector(at(d, 7, 49))
    c.now = lambda: next(clock, at(d, 7, 51)).replace(tzinfo=KST)
    assert not observe.predict(c) and "저장하지 않습니다" in error() and rows() == 0
    # 모델 파일이 바뀐 경우
    path = Path(conn.execute("SELECT file_path FROM model_artifact").fetchone()["file_path"])
    data = path.read_bytes()
    path.write_bytes(data + b" ")
    assert not observe.predict(collector(at(last, 21))) and "저장할 때와 다릅니다" in error()
    path.write_bytes(data)
    # 코드의 설정이 바뀐 경우
    with monkeypatch.context() as m:
        m.setattr(learn, "LOGIT_C", 0.5)
        assert not observe.predict(collector(at(last, 21))) and "새 실험으로 등록" in error()
    # 저장하다 실패하면 하나도 남지 않는다
    with monkeypatch.context() as m:
        m.setattr(learn, "reasons", lambda *a: [])
        assert not observe.predict(collector(at(last, 21)))
    assert rows() == 0 and conn.execute("SELECT count(*) AS n FROM prediction").fetchone()["n"] == 0
    assert observe.lock(collector(at(d, 7, 50)))                      # 예측 없이 아침이 되면 알린다
    msgs = [r["message"] for r in conn.execute("SELECT message FROM alert_log")]
    assert any("예측이 없습니다" in m for m in msgs)
    todo = []
    views._forecast_todo(conn, at(d, 9).replace(tzinfo=KST), lambda a, *_: todo.append(a))
    assert todo == [f"{d:%-m월 %-d일} 예측 없음"]


def test_partial_prices_wait(conn, ready, collector, monkeypatch):
    last = ready[2]
    real = observe.load

    def short(*a, **kw):
        q, r = real(*a, **kw)
        q.f["present"][-1, :2] = 0
        return q, r
    monkeypatch.setattr(observe, "load", short)
    assert not observe.predict(collector(at(last, 21)))
    j = conn.execute("SELECT detail FROM job_run WHERE job = 'predict'").fetchone()["detail"]
    assert j["not_ready"] and "95.0%" in j["error"]


def test_no_model_means_quiet(conn, collector):
    cal.save_days(conn, {date(2027, 1, 1) + timedelta(i): True for i in range(20)}, HOURS, "시험")
    assert observe.predict(collector(at(date(2027, 1, 5), 21))) and observe.lock(collector(at(date(2027, 1, 5), 8)))
    assert conn.execute("SELECT count(*) AS n FROM alert_log").fetchone()["n"] == 0
    now = at(date(2027, 1, 5), 9).replace(tzinfo=KST)
    assert forecast_view.signals(conn, now)["version"] is None and forecast_view.brief(conn, now) is None
    assert scorecard.card(conn, now)["version"] is None and forecast_view.expected(conn, now, ["000000"]) == {}
    assert forecast_view.stock(conn, now, "000000", {})["status"] == "NONE"


def test_odd_inputs_stop_buying(conn, ready, collector, monkeypatch):
    real = observe.load

    def broken(*a, **kw):
        q, r = real(*a, **kw)
        r.X[:, :4] = np.nan
        return q, r
    last = ready[2]
    monkeypatch.setattr(observe, "load", broken)
    assert observe.predict(collector(at(last, 21)))
    run = conn.execute("SELECT * FROM prediction_run").fetchone()
    assert run["no_buy"] == "입력 이상" and run["candidates"] == 0 and set(COLUMNS[:4]) <= set(run["odd_inputs"])
    assert {r["excluded_by"] for r in conn.execute("SELECT excluded_by FROM prediction WHERE exp_net > 0")} <= {"입력 이상"}
    assert model_view.model(conn)["live"]["odd_date"] == run["trade_date"]
    assert {features.LABELS[k] for k in COLUMNS[:4]} <= {x["label"] for x in model_view.model(conn)["live"]["odd"]}


# ───────────── 입력 분포와 이유 ─────────────
def test_input_ref(world):
    p, models = world
    ref = models["inputs"]
    r = features.build(p)
    odd = [len(ref.odd(r.X[r.t == t])) for t in range(300, 400, 5)]
    assert max(odd) <= observe.MAX_ODD                                    # 평소에는 걸리지 않는다
    x = r.X[r.t == 390].copy()
    x[: len(x) // 2, COLUMNS.index("turn_20")] = np.nan
    x[:, COLUMNS.index("breadth_20")] = np.nan
    x[:, COLUMNS.index("mkt_vol_20")] = 99
    got = ref.odd(x)
    assert got["turn_20"] > 0.25 and {"breadth_20", "mkt_vol_20"} <= set(got)
    # 공시가 없는 종목이 몰린 값은 공시 수에 따라 날마다 움직인다. 그것만으로는 걸리지 않고, 공시가 통째로 빠지면 걸린다
    assert not any({"disc_cnt_5", "report_5"} & set(ref.odd(r.X[r.t == t])) for t in range(300, 400))
    some = np.isin(r.t, [t for t in range(200, 400) if np.ptp(r.X[r.t == t, COLUMNS.index("disc_cnt_5")]) > 0])
    x = r.X[r.t == 390].copy()
    x[:, COLUMNS.index("disc_cnt_5")] = 0
    assert "disc_cnt_5" in learn.input_ref(COLUMNS, r.X[some], r.t[some]).odd(x)
    again = learn.from_bytes(learn.to_bytes({"inputs": ref}))["inputs"]
    assert again == ref


def test_reasons_add_up():
    rng = np.random.default_rng(0)
    c = learn.Calibration(0.43, 0.1, 0.8, 0.0, 1.0)
    phi = rng.normal(0, 0.05, (50, 8))
    phi[0] = 0
    raw = learn.sigmoid(phi.sum(axis=1) + 0.1)                           # 첫 행은 평소와 똑같다
    got = learn.reasons(list("abcdefgh"), phi, raw, c)
    assert got[0] == ([], pytest.approx(0.0, abs=1e-12))
    for (top, rest), pr in zip(got, c.prob(raw), strict=True):
        assert sum(g for _, g in top) + rest == pytest.approx(pr - 0.43) and len(top) <= 5
        assert [abs(g) for _, g in top] == sorted((abs(g) for _, g in top), reverse=True)
    trees_like = learn.reasons(["x"], np.array([[0.2]]), learn.sigmoid(np.array([0.3])), c)[0]
    assert trees_like[0][0][1] > 0


def test_explain_matches_the_model(world):
    p, models = world
    r = features.build(p, first=450)
    m = models["model"]
    phi = m.explain(r.X)
    assert np.allclose(learn.sigmoid(phi.sum(axis=1) + m.intercept), m.predict(r.X))
    X = np.random.default_rng(0).normal(size=(600, len(features.NAMES))).astype(np.float32)
    y = (X[:, 0] > 0).astype(float)
    w = np.ones(600)
    import lightgbm as lgb
    b = lgb.train({"objective": "binary", "verbosity": -1}, lgb.Dataset(X[:, :3], y, weight=w), 5)
    t = learn.Trees(features.NAMES[:3], [b])
    phi = t.explain(X)
    assert phi.shape == (600, 3) and np.abs(phi[:, 0]).mean() > 10 * np.abs(phi[:, 1]).mean()


# ───────────── 성적표 ─────────────
def fill_days(conn, days, version="v1.0", ic=0.03, skip=(), same=True, late=()):
    for k, d in enumerate(days):
        if d in skip:
            continue
        saved = datetime.combine(d, time(7, 55) if d in late else time(7, 0), KST)
        conn.execute("INSERT INTO prediction_run VALUES (%s, %s, %s, %s, %s, 2, 1, '{}', NULL, 'MODEL', '{\"psi\":{}}', 'h', %s)",
                     (d, version, f"{version}-2027H1", d - timedelta(1), saved, saved))
        for s, cand in (("A00000", True), ("B00000", False)):
            conn.execute("INSERT INTO prediction VALUES (%s, %s, %s, %s, %s, 0.43, 0.01, 1, %s, %s, NULL, 'h', %s)",
                         (d, version, s, f"{version}-2027H1", 0.47 if cand else 0.40, 1000 if cand else None, cand, saved))
            conn.execute("INSERT INTO score VALUES (%s, %s, %s, %s, %s, 0.002)", (d, version, s, 0.01 if cand else -0.01, cand))
        conn.execute("INSERT INTO score_day (trade_date, version, scored, missing, ic, brier, brier_base, cover) "
                     "VALUES (%s, %s, 2, 0, %s, 0.24, 0.245, '{0.8,0.8,0.8,0.8,0.8}')", (d, version, ic + 0.01 * (-1) ** k))
        conn.execute("INSERT INTO prediction_check (trade_date, version, same, digest_ok, detail) VALUES (%s, %s, %s, true, '{}')", (d, version, same))


@pytest.fixture
def days(conn, world, tmp_path):
    install(conn, world[1], tmp_path)
    start = date(2027, 1, 4)
    cal.save_days(conn, {start + timedelta(i): (start + timedelta(i)).weekday() < 5 for i in range(150)}, HOURS, "시험")
    return cal.open_days(conn, start, start + timedelta(149))


def test_forty_days_without_a_gap(conn, days):
    now = datetime.combine(days[39], time(14), KST)
    fill_days(conn, days[:40])
    pr = scorecard.progress(conn, "v1.0", now)
    assert pr["ready"] and [c["value"] for c in pr["checks"]] == [40, 40, 40, 40]
    s = scorecard.signals(conn, "v1.0")
    assert s["n"] == s["hits"] == 40 and s["net"] == pytest.approx(0.01 - COST) and s["kospi"] == pytest.approx(0.002)
    assert sum(w["n"] for w in s["weekly"]) == 40 and s["base"] == pytest.approx(0.43)
    m = scorecard.monitor(conn, "v1.0")
    assert m["ic"] == pytest.approx(0.03) and m["gain"] == pytest.approx(1 - 0.24 / 0.245) and m["flags"] == []
    assert m["slope"] == pytest.approx(1 / 0.07) and len(m["deciles"]) == 10 and m["ic_err"] > 0


def test_a_missing_or_late_day_starts_the_window_again(conn, days):
    fill_days(conn, days[:50], skip=[days[20]], late=[days[5]])
    def at_day(n):
        return scorecard.progress(conn, "v1.0", datetime.combine(days[n], time(14), KST))
    pr = at_day(49)
    assert [c["value"] for c in pr["checks"]][:3] == [48, 48, 39] and pr["missing"] == [days[20]] and not pr["ready"]
    fill_days(conn, days[50:61])
    assert at_day(59)["missing"] == [days[20]] and at_day(60)["ready"]
    # 아침 07:50 전에는 오늘 예측이 아직 없어도 빠진 날이 아니다
    early = scorecard.progress(conn, "v1.0", datetime.combine(days[61], time(7, 40), KST))
    assert early["ready"] and scorecard.progress(conn, "v1.0", datetime.combine(days[61], time(7, 50), KST))["missing"] == [days[61]]


def test_flags_after_sixty_days(conn, days, collector):
    fill_days(conn, days[:60], ic=-0.02)
    assert scorecard.monitor(conn, "v1.0")["flags"] == ["ic"]
    c = collector(at(days[60], 13, 50))
    conn.execute("INSERT INTO price_raw (source, trade_date, symbol, open, high, low, close, volume, value, payload_hash) "
                 "VALUES ('DATA_GO_KR', %s, '000000', 1, 1, 1, 1, 1, 1, 'h')", (days[59],))
    assert observe.score(c) and observe.score(c)
    assert conn.execute("SELECT count(*) AS n FROM alert_log WHERE message LIKE '%%순위가 실제와%%'").fetchone()["n"] == 1    # 한 번만 알린다


def test_error_counts_overlapping_days_once():
    rng = np.random.default_rng(0)
    day = np.repeat(np.arange(100), 50)
    shared = np.repeat(rng.normal(0, 1, 20), 5)[day]                     # 5일 동안 같은 충격
    e = scorecard.error(day, shared)
    assert 0.25 < e < 0.65                                               # 20개 표본의 오차. 5,000개로 세면 0.03이 된다
    assert scorecard.error(np.arange(12), np.ones(12)) is None


# ───────────── 메일 ─────────────
def test_mail(settings, monkeypatch):
    from dataclasses import replace
    assert mail.send(settings, "a", "b") is False
    log = []

    class Smtp:
        def __init__(self, host, port, timeout):
            log.append((host, port))
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def starttls(self):
            log.append("tls")
        def login(self, u, pw):
            log.append("login")
        def send_message(self, m):
            log.append((m["To"], m["Subject"]))
    monkeypatch.setattr(mail.smtplib, "SMTP", Smtp)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", Smtp)
    s = replace(settings, mail_host="smtp.example.com", mail_user="me@example.com", mail_password="비밀")
    assert mail.send(s, "제목", "본문") and log == [("smtp.example.com", 465), "login", ("me@example.com", "제목")]
    log.clear()
    assert mail.send(replace(s, mail_port=587, mail_to="you@example.com"), "제목", "본문")
    assert log == [("smtp.example.com", 587), "tls", "login", ("you@example.com", "제목")]
    assert {"비밀", "me@example.com"} <= set(s.secrets)


# ───────────── 상장폐지를 언제 알 수 있었나 ─────────────
def test_delisting_is_known_from_the_day_the_file_arrived(conn):
    p = market(4, start="2026-09-01", end="2026-12-31", last="2026-11-30", seed=5, splits=False)
    for i in (1, 2, 3):
        vanish(p, i, 30)
    for t in ("price_raw", "index_raw"):
        conn.execute(f"ALTER TABLE {t} ALTER COLUMN received_at SET DEFAULT '2026-08-01'")
    store(conn, p)
    day = [d.date() for d in p.days]
    # 1은 정리매매로 적힌 파일을 그날 받았고, 3은 늦게 받았고, 2는 표시 없이 빠졌다
    for of, got, rows in ((0, 0, [master(i) for i in range(4)]), (25, 25, [master(0), master(1, is_delisting=True), master(2)]), (26, 34, [master(3, is_delisting=True)])):
        conn.execute(f"ALTER TABLE security_master ALTER COLUMN received_at SET DEFAULT '{day[got]} 07:30+09'")
        db.save_master(conn, day[of], rows)
    whole = panel.load(conn, day[-1])

    def first(q):
        g = q.gone[:, [int(np.flatnonzero(q.symbols == master(i)["symbol"])[0]) for i in range(4)]]
        return [int(x.argmax()) if x.any() else None for x in g.T]
    assert first(whole) == [None, 30, 30 + panel.GONE - 1, 34]
    assert first(panel.load(conn, day[33], known_at=at(day[33], 21).replace(tzinfo=KST))) == [None, 30, None, None]
