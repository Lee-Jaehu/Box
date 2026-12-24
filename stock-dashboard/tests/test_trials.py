"""3단계: DB에서 읽은 자료, 실험의 등록·실행·판정, 최종 학습."""

import hashlib
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import psycopg
import pytest
from synth import market

from stockdash import cal, db, model_view, universe
from stockdash.config import ROOT, load_hours
from stockdash.model import features, learn, panel, report, train, trials
from stockdash.prices import load_prices, with_factors

HOURS = load_hours(ROOT / "config" / "market_hours.toml")


def store(conn, p):
    """가짜 시장을 수집한 것처럼 DB에 넣는다."""
    first, last = p.days[0].date(), p.days[-1].date()
    opened = {d.date() for d in p.days} | {p.next_day}
    end = date(last.year + 1, 1, 31)
    cal.save_days(conn, {d: d in opened or (d > p.next_day and d.weekday() < 5)
                         for d in (first + timedelta(i) for i in range((end - first).days + 1))}, HOURS, "시험")
    f, rows = p.f, []
    for t, d in enumerate(p.days):
        for i, s in enumerate(p.symbols):
            if not f["present"][t, i]:
                continue
            c = int(f["close"][t, i])
            o, h, lo = (0 if np.isnan(f[k][t, i]) else int(f[k][t, i]) for k in ("open", "high", "low"))
            rows.append({"source": "DATA_GO_KR", "trade_date": d.date(), "symbol": s, "name": f"가상 {i}",
                         "market": "KOSDAQ" if f["kosdaq"][t, i] else "KOSPI", "open": o, "high": max(h, o, c) if o else 0,
                         "low": min(lo, o, c) if o else 0, "close": c, "diff": c - round(f["base"][t, i]),
                         "volume": int(f["volume"][t, i]), "value": int(f["value"][t, i]),
                         "shares": int(f["shares"][t, i]), "ex_code": None})
    db.save_prices(conn, rows)
    db.save_index(conn, [{"source": "KIS", "trade_date": d.date(), "index_code": k, "open": None,
                          "close": round(float(v[t]), 2)} for k, v in p.index.items() for t, d in enumerate(p.days)])


def master(i, **kw):
    return {"symbol": f"{i:05}0", "isin": f"KR7{i:05}0003", "name": f"가상 {i}", "market": "KOSPI", "group_code": "ST",
            "is_spac": False, "is_preferred": False, "is_halted": False, "is_delisting": False, "is_managed": False,
            "warn_code": "00", "overheat_code": "0", "listed_on": date(2010, 1, 4)} | kw


def test_panel_from_db(conn):
    """시험 1과 4: 대상 종목은 universe와 같고, 뒤 자료를 지워도 과거 값은 비트까지 같다."""
    p = market(14, start="2025-01-02", end="2026-03-31", last="2026-01-30", value=2.4e9)
    for k in ("open", "high", "low"):
        p.f[k][240, 3] = np.nan                                    # 거래정지
    p.f["present"][:120, 5] = 0                                    # 새로 상장
    p.f["present"][250:, 6] = 0                                    # 상장폐지
    store(conn, p)
    d1, d2 = p.days[200].date(), p.days[230].date()
    db.save_master(conn, d1, [master(i, is_managed=i == 1, is_preferred=i == 2) for i in range(14)])
    db.save_master(conn, d2, [master(i) for i in range(1, 14)])
    conn.execute("INSERT INTO corp_action (symbol, kind, ex_date, factor, status, source, payload) "
                 "VALUES ('000040', 'UNKNOWN', %s, 0.5, 'DETECTED', '시험', '{}')", (p.days[150].date(),))
    nxt = p.days[211].date()
    for n, (title, sym) in enumerate([("주요사항보고서(유상증자결정)", "000070"), ("분기보고서 (2025.09)", "000080"),
                                      ("분기보고서", "999990")]):
        db.save_disclosures(conn, [{"rcept_no": str(n), "symbol": sym, "corp_code": "1", "report_nm": title,
                                    "rcept_dt": p.days[210].date(), "usable_from": nxt}])
    q = panel.load(conn, p.days[-1].date())
    assert q.next_day == p.next_day and list(q.symbols) == list(p.symbols) and len(q.warnings) == 1
    df = with_factors(load_prices(conn, p.days[-1].date()))
    df["cum"] = df.groupby("symbol")["factor"].cumprod()
    at = q.days.get_indexer(df["trade_date"]), np.searchsorted(q.symbols, df["symbol"].to_numpy(dtype=str))
    for k in ("base", "factor", "cum"):                            # 화면이 쓰는 수정주가와 같은 계산
        assert np.array_equal(q.f[k][at], df[k]) and np.isfinite(q.f[k]).sum() == len(df)
    ok = features.eligible(q)
    seen = set()
    for t in (130, 155, 202, 205, 208, 231, 249, 251, 279, 281, len(p.days) - 1):
        u = universe.select(conn, p.days[t].date())
        assert set(q.symbols[ok[t]]) == set(u.loc[u["eligible"], "symbol"]), t
        seen |= {r for x in u["reasons"] for r in x}
    assert seen >= {"종류", "마지막날없음", "거래일", "거래대금", "권리확인", "거래제한"}
    x = features.raw_features(q, ok)
    assert [x["dilution_20"][t, 7] for t in (209, 210, 229, 230)] == [0, 1, 1, 0]
    assert [x["report_5"][t, 8] for t in (209, 210, 214, 215)] == [0, 1, 1, 0]
    assert np.isnan(x["range_1"][240, 3]) and np.isfinite(x["atr_pct"][240, 3])
    for t in (180, 245):
        cut = panel.load(conn, p.days[t].date())
        a, b = trials.calc_all(q), trials.calc_all(cut)
        for k in a:
            here = np.isin(q.symbols, cut.symbols)
            assert np.array_equal(a[k][:t + 1][:, here], b[k], equal_nan=True), k


def test_correction_and_missing_days(conn):
    p = market(4, start="2026-01-05", end="2026-04-30", last="2026-03-31", splits=False)
    store(conn, p)
    before = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    row = conn.execute("SELECT * FROM price_raw WHERE symbol = '000000' ORDER BY trade_date DESC LIMIT 1").fetchone()
    fixed = {k: row[k] for k in db.PRICE_COLS} | {"value": row["value"] * 2}
    db.save_prices(conn, [fixed])
    last = p.days[-1].date()
    now, old = panel.load(conn, last), panel.load(conn, last, known_at=before)
    assert now.f["value"][-1, 0] == 2 * old.f["value"][-1, 0]
    cal.save_days(conn, {date(2026, 1, 4): True}, HOURS, "시험")
    assert len(panel.load(conn, last).days) == len(p.days)
    with pytest.raises(ValueError, match="빠진 거래일이 1일.*2026-01-10"):
        conn.execute("UPDATE trading_calendar SET is_open = true, open_at = trade_date + time '09:00', "
                     "close_at = trade_date + time '15:30' WHERE trade_date = '2026-01-10'")
        panel.load(conn, last)


# ───────────── 실험 ─────────────
@pytest.fixture(scope="module")
def data():
    return trials.Data(market(60, edge=0.5, seed=4))


@pytest.fixture
def small(monkeypatch):
    """시험용으로 나무를 줄인다. 순서와 기록은 진짜와 같다."""
    monkeypatch.setattr(learn, "MAX_TREES", 8)
    monkeypatch.setattr(learn, "SEEDS", (7,))
    monkeypatch.setattr(learn, "TREE", {**learn.TREE, "min_data_in_leaf": 500, "learning_rate": 0.2})


def checks(conn, rule=True, leak=True):
    for k in ("LEAK", "SHUFFLE", "REPEAT", "RULE"):
        trials.save_check(conn, k, {"LEAK": leak, "RULE": rule}.get(k, True), {"per_day": {"로지스틱 회귀": 9.0}}, "h")


def test_register_needs_the_checks(conn):
    with pytest.raises(RuntimeError, match="미래 정보 검사"):
        trials.register(conn)
    checks(conn, leak=False)
    with pytest.raises(RuntimeError, match="미래 정보 검사"):
        trials.register(conn)
    checks(conn, rule=False)
    with pytest.raises(RuntimeError, match="하루 평균 9.0개"):
        trials.register(conn)
    with pytest.raises(RuntimeError, match="등록한 실험이 없습니다"):
        trials.run_all(conn, Path("x"))
    assert trials.register(conn, "50% 규칙은 쓰지 않기로 함") == trials.register(conn, "두 번째") == [1, 2, 3, 4, 5, 6]
    rows = trials.registered(conn)
    assert [(r["recipe"]["model"], r["recipe"]["info"]) for r in rows] == trials.TRIALS
    assert "50% 규칙" in rows[0]["hypothesis"]
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("DELETE FROM trial_log WHERE trial_no = 1")


def test_run_waits_for_the_whole_period(conn, tmp_path):
    """2026년 하반기가 끝나고 5거래일이 더 지나야 실행된다."""
    p = market(3, start="2026-06-01", end="2027-01-29", last="2026-12-30", splits=False)
    store(conn, p)
    checks(conn)
    trials.register(conn)
    assert trials.needed_day(conn) == p.days[-1].date() + timedelta(8)     # 12/30 다음부터 주말을 빼고 셈
    with pytest.raises(RuntimeError, match="공식 시세가 필요합니다. 지금은 2026-12-30"):
        trials.run_all(conn, tmp_path)
    assert conn.execute("SELECT count(*) AS n FROM trial_data").fetchone()["n"] == 0


def test_all_six_and_the_final_model(conn, data, small, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(trials, "pinned", lambda conn: data)
    checks(conn)
    trials.register(conn)
    with pytest.raises(RuntimeError, match="아직 판정하지 않았습니다"):
        train.run(conn, "2027H1", tmp_path / "models")

    # 3번에서 끊겨도 다시 실행하면 남은 것만 이어서 한다
    real, seen = trials.Runner.run, []

    def once(self, kind, info):
        seen.append((kind, info))
        if len(seen) == 3:
            raise MemoryError
        return real(self, kind, info)
    monkeypatch.setattr(trials.Runner, "run", once)
    with pytest.raises(MemoryError):
        trials.run_all(conn, tmp_path)
    assert trials.verdict(conn) is None and not report.show_trials(conn)
    text, half_done = capsys.readouterr().out, model_view.model(conn)
    assert "IC" not in text and "끝남" in text                       # 도중에는 성적을 보여주지 않는다
    assert half_done["status"] == "RUNNING" and half_done["done"] == 2 and half_done["shown"] is None
    assert all(t["ic"] is None and t["sharpe"] is None for t in half_done["trials"])
    trials.run_all(conn, tmp_path)
    assert seen == trials.TRIALS[:3] + trials.TRIALS[2:]

    rows, v = trials.registered(conn), trials.verdict(conn)
    m = rows[0]["metrics"]
    assert v["trials"] == [1, 2, 3, 4, 5, 6] and len(m["folds"]) == 8 and m["ic"] > 0.05 and m["ic_t"] > 5
    assert m["first"][:7] == "2023-01" and m["last"][:7] == "2026-12"
    assert len({len(r["metrics"]["returns"]) for r in rows}) == 1
    assert m["influence"][0]["name"] == "ret_5" and sum(x["share"] for x in m["influence"]) == pytest.approx(1)
    assert trials.last_checks(conn)["RANGE"]["detail"]["cover"] == pytest.approx(0.8, abs=0.1)
    trials.run_all(conn, tmp_path)                                  # 다시 불러도 아무것도 바뀌지 않는다
    assert conn.execute("SELECT count(*) AS n FROM trial_verdict").fetchone()["n"] == 1
    assert report.show_trials(conn) and "필요" in capsys.readouterr().out

    s8 = model_view.model(conn)
    assert s8["status"] == ("PASSED" if v["passed_trial"] else "FAILED") and len(s8["shown"]["influence"]) == 6
    assert sum(x["share"] for x in s8["shown"]["influence"]) + s8["shown"]["rest"]["share"] == pytest.approx(1)
    assert "returns" not in str(s8) and s8["need"] > 0.5

    # 합격한 실험이 없으면 학습하지 않는다
    if not v["passed_trial"]:
        with pytest.raises(RuntimeError, match="합격한 실험이 없어"):
            train.run(conn, "2027H1", tmp_path / "models")
    passed = {**v["verdict"], "winner": 1}
    conn.execute("INSERT INTO trial_verdict (trials, passed_trial, verdict) VALUES ('{0}', 1, %s)",
                 (psycopg.types.json.Jsonb(passed),))
    days = [d.date() for d in data.p.days]
    monkeypatch.setattr(trials, "Data", lambda p: data)
    monkeypatch.setattr(panel, "load", lambda conn, last: None)
    every = {days[0] + timedelta(i): False for i in range((date(2027, 7, 30) - days[0]).days)}
    cal.save_days(conn, {d: d in set(days) or (d > days[-1] and d.weekday() < 5) for d in every}, HOURS, "시험")
    conn.execute("INSERT INTO price_raw (source, trade_date, symbol, open, high, low, close, volume, value, payload_hash) "
                 "VALUES ('DATA_GO_KR', %s, '000000', 1, 1, 1, 1, 1, 1, 'h')", (days[-1],))
    got = train.run(conn, "2026H2", tmp_path / "models")
    assert got["passed"] and [c["id"] for c in got["checks"]] == ["input", "repeat", "file"]
    got = train.run(conn, "2027H1", tmp_path / "models")
    assert got["passed"] and got["checks"][-1]["detail"] > 0.5      # 이전 모델과 순위가 비슷하다
    row = conn.execute("SELECT * FROM model_artifact WHERE model_id = 'v1.0-2027H1'").fetchone()
    assert row["valid_from"] == date(2027, 1, 1) and row["fit_to"] < date(2026, 12, 5)
    stage = conn.execute("SELECT * FROM stage_history").fetchall()
    assert [s["stage"] for s in stage] == ["OBSERVE"]
    model = train.open_model(row)
    assert np.isfinite(model["model"].predict(data.rows.X[-10:])).all() and model["calib"].base > 0.3
    with pytest.raises(RuntimeError, match="이미 있습니다"):
        train.run(conn, "2027H1", tmp_path / "models")
    with pytest.raises(RuntimeError, match="아직 없습니다"):
        train.run(conn, "2027H2", tmp_path / "models")
    path = Path(row["file_path"])
    assert hashlib.sha256(path.read_bytes()).hexdigest() == row["file_sha256"]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(RuntimeError, match="저장할 때와 다릅니다"):
        train.open_model(row)
    monkeypatch.setattr(learn, "LOGIT_C", 0.02)
    with pytest.raises(RuntimeError, match="새 실험으로 등록"):
        train.run(conn, "2026H1", tmp_path / "models")


def test_failed_retraining_keeps_the_old_model(conn, monkeypatch, data, small, tmp_path):
    """점검에 떨어지면 파일도 기록도 바꾸지 않고, 화면에 알린다."""
    checks(conn)
    trials.register(conn)
    row = trials.registered(conn)[0]
    conn.execute("INSERT INTO trial_result (trial_no, status, metrics) VALUES (1, 'DONE', '{}')")
    conn.execute("INSERT INTO trial_verdict (trials, passed_trial, verdict) VALUES ('{1}', 1, '{}')")
    assert train.version_of(conn)["recipe_hash"] == row["recipe_hash"]
    end = data.p.days[-1].date()
    opened = {d.date() for d in data.p.days}
    first = data.p.days[0].date()
    cal.save_days(conn, {d: d in opened for d in (first + timedelta(i) for i in range((end - first).days + 1))}, HOURS, "시험")
    conn.execute("INSERT INTO price_raw (source, trade_date, symbol, open, high, low, close, volume, value, payload_hash) "
                 "VALUES ('DATA_GO_KR', %s, '000000', 1, 1, 1, 1, 1, 1, 'h')", (end,))
    broken = trials.Data(data.p)
    broken.rows.X[broken.rows.t > len(data.p.days) - 10, 3] = np.nan          # 최근 며칠 입력 하나가 빠졌다
    monkeypatch.setattr(trials, "Data", lambda p: broken)
    monkeypatch.setattr(panel, "load", lambda conn, last: None)
    got = train.run(conn, "2026H2", tmp_path)
    assert not got["passed"] and got["checks"][0]["detail"] == [features.NAMES[3]]
    assert list(tmp_path.iterdir()) == [] and model_view.model(conn)["models"] == []
    assert model_view.model(conn)["retrain_failed"] == {"id": "v1.0-2026H2", "failed": ["input"]}


def test_changed_code_cannot_reuse_a_number(conn, monkeypatch, tmp_path):
    checks(conn)
    trials.register(conn)
    monkeypatch.setattr(learn, "LOGIT_C", 0.02)
    with pytest.raises(RuntimeError, match="1번 실험을 등록한 뒤"):
        trials.run_all(conn, tmp_path)


def test_pinned_data_must_not_change(conn, monkeypatch):
    p = market(6, start="2025-06-02", end="2027-01-29", last="2027-01-08", splits=False)
    store(conn, p)
    first = trials.pinned(conn)
    assert trials.pinned(conn).hash == first.hash and len(first.p.days) == len(p.days) - 1    # 1월 7일까지면 충분하다
    row = conn.execute("SELECT * FROM price_raw WHERE symbol = '000000' ORDER BY trade_date DESC LIMIT 1 OFFSET 30").fetchone()
    db.save_prices(conn, [{k: row[k] for k in db.PRICE_COLS} | {"value": row["value"] + 1}])
    assert trials.pinned(conn).hash == first.hash                   # 나중에 온 정정은 섞이지 않는다
    monkeypatch.setattr(trials, "rules_hash", lambda: "다른 규칙")
    with pytest.raises(RuntimeError, match="처음 실행할 때와 자료가 다릅니다"):
        trials.pinned(conn)


def test_precheck_on_noise(conn, small, monkeypatch):
    d = trials.Data(market(40, seed=9))
    monkeypatch.setattr(trials, "same_from_db", lambda *a: [])
    got = trials.precheck(conn, d)
    assert got["LEAK"]["passed"] and got["SHUFFLE"]["passed"] and got["REPEAT"]["passed"]
    assert set(got["RULE"]["detail"]["per_day"]) == {"로지스틱 회귀", "LightGBM"}
    assert set(trials.last_checks(conn)) == {"LEAK", "SHUFFLE", "REPEAT", "RULE"}
    report.show_checks(got)


def test_next_half():
    assert [train.next_half(date(2027, m, 3)) for m in (1, 5, 6, 7, 12)] == ["2027H1", "2027H1", "2027H2", "2027H2", "2028H1"]
