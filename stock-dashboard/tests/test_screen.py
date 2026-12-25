"""조건검색과 자동 검증. 심은 관계를 되찾고, 뜻 없는 조건은 문턱을 넘지 못하고, 규칙(세기, 가리기, 한 번만 열기)이 지켜지는지 본다."""

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import psycopg
import pytest
from fastapi.testclient import TestClient
from test_collect import calendar

from stockdash import db, fin
from stockdash.api import create_app
from stockdash.brain import example
from stockdash.http import ApiError
from stockdash.jobs import QualityError
from stockdash.screen import exam, fields, nightly, store

LAST = date(2027, 2, 24)
NIGHT = datetime(2027, 2, 24, 22, 40)
DROP = [{"f": "ret_5", "op": "<=", "v": -8}]             # 많이 내린 종목이 되돌아오는 관계를 심어 두었다


def made(d, upto=None, index_open=None):
    got = {"p": d.p, "names": [f"가상 {s}" for s in d.p.symbols], "group": d.group, "flows": d.extra, "events": d.events, "fin": {},
           "index_open": np.roll(d.p.index["KOSPI"], 1)}
    return got if upto is None else nightly.shorter(got, upto)


def cube(d):
    b = fields.build(**made(d))
    return exam.Cube(b["info"], b["parts"] | exam.market(b["parts"]))


@pytest.fixture(scope="module")
def market():
    return example.make(LAST, T=900, n=120)


@pytest.fixture(scope="module")
def full(market):
    return cube(market)


# ───────────── 조건 ─────────────
def test_same_condition_has_one_hash():
    a = [{"f": "ret_20", "op": ">=", "v": 10}, {"f": "market", "op": "in", "v": ["코스피", "코스닥"]}]
    b = [{"f": "market", "op": "in", "v": ["코스닥", "코스피"]}, {"f": "ret_20", "op": ">=", "v": 10.00001}]
    assert fields.key(fields.clean(a, {})) == fields.key(fields.clean(b, {}))
    moved = [a[1], {**a[0], "v": 10.1}]                  # 문턱을 고치면 다른 조건이다
    assert fields.key(fields.clean(a, {})) != fields.key(fields.clean(moved, {}))
    assert [fields.text(c) for c in fields.clean(a, {})] == ["시장 코스닥, 코스피", "20일 수익률 10% 이상"]
    for bad in ([], a * 5, [a[0], a[0]], [{"f": "없음", "op": ">=", "v": 1}], [{"f": "ret_20", "op": "in", "v": 1}], [{"f": "ret_20", "op": ">=", "v": "열"}],
                [{"f": "market", "op": "in", "v": ["나스닥"]}], [{"f": "golden", "op": "<=", "v": -1}], [{"f": "ret_20", "op": ">=", "v": float("nan")}]):
        with pytest.raises(fields.BadCondition):
            fields.clean(bad, {})


def test_every_field_is_filled_and_uses_nothing_from_later(market, monkeypatch):
    got = made(market)
    assert not nightly.leaks(got, 500) and not nightly.leaks(got, 893)
    b = fields.build(**got)
    have = {k[2:] for k in b["parts"] if k.startswith("f:")}
    assert {f.id for f in fields.FIELDS if f.group in ("시세", "거래", "규모·시장")} <= have
    # 내일 값을 섞으면 알아챈다
    real = fields._roll
    monkeypatch.setattr(fields, "_roll", lambda a, *k: real(np.vstack([a[1:], a[-1:]]), *k))
    assert {"rsi_14", "ma_gap", "dist_high52"} <= set(nightly.leaks(got, 500))


def test_values_mean_what_the_screen_says(market, full):
    p, t = market.p, full.parts["t"]
    i = len(t) - 5
    d, c = t[i], full.parts["col"][i]
    close = p.f["close"][:, c]
    up = np.maximum(np.diff(close[d - 14:d + 1]), 0).sum()
    down = np.maximum(-np.diff(close[d - 14:d + 1]), 0).sum()
    assert full.parts["f:ret_20"][i] == pytest.approx(close[d] / close[d - 20] - 1, rel=1e-5)
    assert full.parts["f:rsi_14"][i] == pytest.approx(up / (up + down), rel=1e-5)
    assert full.parts["f:dist_high52"][i] == pytest.approx(close[d] / p.f["high"][d - 249:d + 1, c].max() - 1, rel=1e-4)
    a = [close[x - 19:x + 1].mean() / close[x - 59:x + 1].mean() - 1 for x in range(d - 30, d + 1)]
    crossed = [30 - k for k in range(1, 31) if a[k] > 0 and a[k - 1] <= 0]
    assert full.parts["f:golden"][i] == (crossed[-1] if crossed else full.parts["f:golden"][i]) and (crossed or full.parts["f:golden"][i] > 29)
    rights = market.events[(market.events["kind"] == "RIGHTS") & (market.events["col"] == c) & (market.events["day"] <= d)]["day"]
    assert full.parts["f:ev_RIGHTS"][i] == (d - rights.max() if len(rights) else fields.NEVER)
    hits = full.hits([{"f": "ret_1", "op": ">=", "v": round(float(full.parts["f:ret_1"][i]) * 100, 4)}])
    assert len(hits[0]) < len(t) / 2


# ───────────── 성적 ─────────────
def test_repeated_days_are_one_case():
    t, c = np.array([5, 6, 7, 30, 60, 6, 200]), np.array([1, 1, 1, 1, 1, 2, 2])
    a, b = exam.episodes(t, c, first=6)
    assert list(zip(a, b, strict=True)) == [(30, 1), (60, 1), (6, 2), (200, 2)]      # 5일부터 이어진 것은 언제 걸렸는지 모르므로 뺀다
    assert exam.apart(a, b, 60).tolist() == [True, False, True, True] and exam.apart(a, b, 20).all()


def test_one_case_by_hand(full):
    conds = fields.clean(DROP, {})
    t, c = exam.episodes(*full.hits(conds), full.first)
    r = exam.score(full, t, c, 5, 0, full.seal)
    keep = t + 5 < full.seal
    t, c = t[keep], c[keep]
    own = full.parts["close"][t + 5, c] / full.parts["open"][t + 1, c] - 1
    assert r["n"] == keep.sum() and r["net"] == pytest.approx(own.mean() - 0.0043, abs=1e-6)
    ok_t, ok_c = full.parts["t"], full.parts["col"]
    day = ok_t == t[0]
    same_day = (full.parts["close"][t[0] + 5, ok_c[day]] / full.parts["open"][t[0] + 1, ok_c[day]] - 1).mean()
    assert full.parts["u:path"][5, t[0]] == pytest.approx(same_day, abs=1e-6)
    assert r["low"] <= 0 and 0 <= r["win"] <= 1


def test_cannot_buy_at_the_upper_limit_and_delisted_loses(market):
    from copy import deepcopy
    d = deepcopy(market)
    f = d.p.f
    c = cube(d)
    t, i = exam.episodes(*c.hits(fields.clean(DROP, {})), c.first)
    k = np.flatnonzero((t < 500) & (t > 300))[:2]
    (a, x), (b, y) = (t[k[0]], i[k[0]]), (t[k[1]], i[k[1]])
    f["open"][a + 1, x] = np.floor(f["base"][a + 1, x] * 1.3)
    for name in ("open", "high", "low", "close", "volume", "value"):
        f[name][b + 3:, y] = np.nan                       # 사흘 뒤 상장폐지
    f["close"][b + 2, y] = f["low"][b + 2, y] = 1.0
    c = cube(d)
    one = exam._return(c.parts, np.array([a, b]), np.array([x, y]), 20, exam._bought(c.parts, np.array([a, b]), np.array([x, y])))
    assert np.isnan(one[0]) and one[1] < -0.99


def test_planted_effect_is_found_and_noise_is_not(full):
    good = exam.opened(full, fields.clean(DROP, {}))
    b = exam.best(good["rows"])
    assert b["h"] == 5 and b["b"] > 0 and b["p"] < 0.001
    assert b["regimes"]["UP"]["n"] + b["regimes"]["SIDE"]["n"] + b["regimes"]["DOWN"]["n"] == b["n"]
    assert good["path"]["mine"][0] == 0 and len(good["path"]["mine"]) == 61 == len(good["path"]["all"])
    noise = exam.best(exam.opened(full, fields.clean([{"f": "up_days", "op": ">=", "v": 3}, {"f": "market", "op": "in", "v": ["코스피"]}], {}))["rows"])
    assert noise["p"] > exam.level(1)


def test_meaningless_conditions_pass_as_often_as_promised():
    """뜻 없는 시장에서 60개씩 시험한다. p < 0.05는 5% 안팎이고, 시험한 수로 나눈 문턱은 거의 넘지 못한다."""
    pv, over = [], 0
    for seed in range(4):
        c = cube(example.make(LAST, T=700, n=80, seed=seed + 20, planted=False))
        rng = np.random.default_rng(seed)
        names = [f.id for f in fields.FIELDS if f.kind == "num" and f"f:{f.id}" in c.parts]
        for _ in range(60):
            k, q, op = str(rng.choice(names)), rng.uniform(0.03, 0.2), str(rng.choice([">=", "<="]))
            v = float(np.nanquantile(c.parts[f"f:{k}"], 1 - q if op == ">=" else q) * fields.FIELD[k].scale)
            rows = exam.opened(c, fields.clean([{"f": k, "op": op, "v": v}], {}))["rows"]
            pv += [r["p"] for r in rows if r.get("p") is not None and r["h"] in exam.JUDGED]
            over += (exam.best(rows) or {"p": 1})["p"] < exam.level(60)
    assert len(pv) > 400 and 0.01 < np.mean(np.array(pv) < 0.05) < 0.09 and over <= 2


def test_few_cases_show_only_the_count(full):
    rare = exam.opened(full, fields.clean([{"f": "ret_5", "op": "<=", "v": -24}], {}))
    assert 0 < rare["rows"][1]["n"] < exam.LEAST and set(rare["rows"][1]) == {"h", "n", "shut"} and rare["path"] is None


def test_sealed_days_change_nothing_in_the_open_part(market, full):
    """가린 250거래일의 시세를 바꿔도 열린 성적은 같아야 한다. 다르면 저장하기 전에 새고 있는 것이다."""
    from copy import deepcopy
    d = deepcopy(market)
    rng = np.random.default_rng(0)
    for k in ("open", "high", "low", "close"):
        d.p.f[k][full.seal:] *= np.exp(rng.normal(0, 0.05, d.p.f[k][full.seal:].shape))
    conds = fields.clean(DROP, {})
    assert exam.opened(cube(d), conds) == exam.opened(full, conds)
    assert exam.sealed(cube(d), conds) != exam.sealed(full, conds)


def test_matching_counts_days_in_a_row(full):
    conds = fields.clean([{"f": "dist_ma20", "op": ">=", "v": 0}], {})
    rows = exam.matching(full, conds)
    t, c = full.hits(conds)
    assert {r["symbol"] for r in rows} == {full.info["symbols"][i] for i in c[t == full.T - 1]}
    one = max(rows, key=lambda r: r["days"])
    col = full.info["symbols"].index(one["symbol"])
    assert {full.T - 1 - k for k in range(one["days"])} <= set(t[c == col]) and full.T - 1 - one["days"] not in t[c == col]
    assert [r["fresh"] for r in rows] == sorted((r["fresh"] for r in rows), reverse=True)


# ───────────── 저장과 규칙 ─────────────
@pytest.fixture
def ready(conn, market):
    nightly.put(conn, LAST, fields.build(**made(market)))
    conn.execute("INSERT INTO trial_log (recipe, recipe_hash, hypothesis) VALUES ('{}', 'x', '시험')")
    return conn


@pytest.fixture
def web(conn, settings, tmp_path):
    from contextlib import nullcontext
    app = create_app(settings, connect=lambda: nullcontext(conn), dist=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-stockdash": "1"}) as c:
        yield c


def test_results_stay_closed_until_the_trials_are_registered(conn, market, web):
    assert web.get("/api/screen").json()["as_of"] is None
    assert web.post("/api/screen/match", json={"conds": DROP}).status_code == 409
    nightly.put(conn, LAST, fields.build(**made(market)))
    assert web.get("/api/screen").json()["locked"]
    assert web.post("/api/screen/match", json={"conds": DROP}).json()["total"] > 0             # 지금 맞는 종목은 볼 수 있다
    for path, body in (("test", {}), ("saved", {"name": "시험"})):
        r = web.post(f"/api/screen/{path}", json={"conds": DROP} | body)
        assert r.status_code == 409 and "등록 후" in r.json()["detail"]
    assert store.tested(conn) == 0


def test_every_look_is_counted_and_raises_the_bar(ready, web):
    first = web.post("/api/screen/test", json={"conds": DROP}).json()
    assert first["tests"] == 1 and first["level"] == pytest.approx(0.05 / 3) and first["passed"] and first["h"] == 5
    assert "seal" not in str(first.keys()) and first["open"]["last"] < web.get("/api/screen").json()["seal_from"]
    assert web.post("/api/screen/test", json={"conds": DROP}).json()["tests"] == 1             # 같은 조건은 다시 봐도 하나다
    for v in (-8.5, -9, -9.5):                                                                 # 문턱을 고친 것은 하나씩 센다
        last = web.post("/api/screen/test", json={"conds": [{**DROP[0], "v": v}]}).json()
    assert last["tests"] == 4 and last["level"] == pytest.approx(0.05 / 12)
    assert web.post("/api/screen/match", json={"conds": [{**DROP[0], "v": -7}]}).json()["tested"] is False
    assert store.tested(ready) == 4 and len(web.get("/api/screen").json()["past"]) == 4


def test_seal_opens_once_and_stays_as_it_was(ready, web, market):
    body = {"name": " 5일  급락 ", "conds": DROP}
    id_ = web.post("/api/screen/saved", json=body).json()["id"]
    s = web.get("/api/screen").json()["saved"][0]
    assert s["name"] == "5일 급락" and s["tests"] == 1 and s["seq"] == 1 and s["seal"]["first"] == s["seal_from"]
    assert s["state"] == "확인" and s["seal_b"] > 0 and s["seal_p"] < 0.05 and s["live"] is None
    # 같은 조건을 다시 저장해도 새로 열지 않는다. 이름만 바뀐다
    assert web.post("/api/screen/saved", json=body | {"name": "다른 이름"}).json()["id"] == id_
    again = web.get("/api/screen").json()["saved"]
    assert len(again) == 1 and again[0]["name"] == "다른 이름" and again[0]["seal"] == s["seal"]
    # 두 번째로 열 때는 문턱이 절반이다
    web.post("/api/screen/saved", json={"name": "둘", "conds": [{**DROP[0], "v": -9}]})
    two = web.get("/api/screen").json()["saved"][0]
    assert two["seq"] == 2 and two["seal_level"] == pytest.approx(0.025) and two["tests"] == 2
    # 숨겨도 시험하고 연 수는 줄지 않는다
    assert web.post(f"/api/screen/saved/{id_}", json={"hidden": True}).status_code == 200
    now = web.get("/api/screen").json()
    assert len(now["saved"]) == 1 and (now["tests"], now["opened"], now["hidden"]) == (2, 2, 1)
    for sql in ("UPDATE screen_saved SET seal_p = 0", "DELETE FROM screen_saved", "DELETE FROM screen_test", "UPDATE screen_test SET n = 0", "TRUNCATE screen_hit",
                "INSERT INTO screen_saved (hash, name, conds, as_of, seal_from, tests, seq, h, n, seal_n, body) SELECT hash, 'x', '[]', as_of, seal_from, 1, 1, 5, 1, 1, '{}' FROM screen_saved LIMIT 1"):
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(sql)


def test_after_saving_only_what_was_written_counts(conn, market, web):
    """저장한 뒤 120거래일을 하루씩이 아니라 두 번에 나눠 만든다. 빠진 날은 다음 밤에 채우고, 적은 날은 고치지 않는다."""
    conn.execute("INSERT INTO trial_log (recipe, recipe_hash, hypothesis) VALUES ('{}', 'x', '시험')")
    T = len(market.p.days)
    day = lambda t: market.p.days[t].date()
    nightly.put(conn, day(T - 121), fields.build(**made(market, T - 121)))
    id_ = web.post("/api/screen/saved", json={"name": "급락", "conds": DROP}).json()["id"]
    assert nightly.put(conn, day(T - 61), fields.build(**made(market, T - 61)))["hits"] == 61
    before = conn.execute("SELECT symbols FROM screen_hit ORDER BY trade_date").fetchall()
    assert nightly.put(conn, LAST, fields.build(**made(market)))["hits"] == 60
    assert conn.execute("SELECT symbols FROM screen_hit ORDER BY trade_date LIMIT 61").fetchall() == before
    assert conn.execute("SELECT count(*) AS n FROM screen_set").fetchone()["n"] == 2                       # 최근 둘만 둔다
    s = web.get("/api/screen").json()["saved"][0]
    row = next(r for r in s["live"]["rows"] if r["h"] == 5)
    assert s["live"]["days"] == 121 and s["live"]["first"] == str(day(T - 121)) and row["n"] > 100 and row["b"] > 0
    # 저장하기 전부터 걸려 있던 종목은 새 건이 아니다
    c = store.Shelf().cube(conn, fields.clean(DROP, {}))
    t, _ = exam.episodes(*c.hits(fields.clean(DROP, {})), c.first)
    want = (t >= T - 121) & (t + 5 < T)
    assert row["n"] + row["shut"] == want.sum()
    # 걸린 종목이 달라졌어도 적어 둔 것으로만 채점한다
    conn.execute("ALTER TABLE screen_hit DISABLE TRIGGER USER")
    conn.execute("UPDATE screen_hit SET symbols = '{}' WHERE saved_id = %s", (id_,))
    assert next(r for r in web.get("/api/screen").json()["saved"][0]["live"]["rows"] if r["h"] == 5)["n"] == 0


def test_confirmed_condition_weakens_when_later_days_disagree():
    s = {"verdict": "확인", "h": 5, "b": 0.01}
    rows = lambda n, b: {"rows": [{"h": 5, "n": n, "b": b}]}
    assert [store.state_of(s, x) for x in (None, rows(40, 0.001), rows(20, -0.02), rows(30, -0.001))] == ["확인", "확인", "확인", "약화"]


def test_bad_requests_are_refused(ready, web, settings, tmp_path):
    assert web.post("/api/screen/match", json={"conds": []}).status_code == 422
    r = web.post("/api/screen/match", json={"conds": [{"f": "per", "op": "<=", "v": 10}]})
    assert r.status_code == 422 and r.json()["detail"] == "PER: 수집한 자료 없음"
    assert web.post("/api/screen/saved", json={"name": "  ", "conds": DROP}).status_code == 422
    assert web.post("/api/screen/saved/999", json={"hidden": True}).status_code == 404
    for path in ("match", "test", "saved"):
        assert web.post(f"/api/screen/{path}", json={"conds": DROP, "name": "x"}, headers={"x-stockdash": ""}).status_code == 403
    assert store.tested(ready) == 0


def test_web_account_can_only_add(ready):
    """화면의 DB 계정으로 규칙을 우회할 수 없다"""
    import uuid
    from pathlib import Path
    role, schema = f"web_{uuid.uuid4().hex[:8]}", ready.execute("SELECT current_schema() AS s").fetchone()["s"]
    ready.execute(f"CREATE ROLE {role}")
    try:
        sql = (Path(__file__).parents[1] / "deploy" / "web_role.sql").read_text(encoding="utf-8")
        ready.execute(sql.replace("stockdash_web", role).replace("SCHEMA public", f"SCHEMA {schema}"))
        ready.execute(f"SET ROLE {role}")
        store.save(ready, store.Shelf(), "이름", fields.clean(DROP, {}))
        store.edit(ready, 1, "새 이름", True)
        for q in ("UPDATE screen_saved SET seal_p = 0", "INSERT INTO screen_hit VALUES (1, '2027-01-01', '{}')", "DELETE FROM screen_set", "DELETE FROM screen_test"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ready.execute(q)
    finally:
        ready.execute("RESET ROLE")
        ready.execute(f"DROP OWNED BY {role}")
        ready.execute(f"DROP ROLE {role}")


# ───────────── 재무 자료 ─────────────
D1, D2 = "00000011", "00000022"


def filing(conn, no, symbol, corp, name, day):
    db.save_disclosures(conn, [{"rcept_no": no, "symbol": symbol, "corp_code": corp, "report_nm": name, "rcept_dt": day, "usable_from": day + timedelta(days=1)}])


def test_new_reports_are_fetched_once(conn, collector, settings, fake):
    calendar(conn, settings, date(2027, 1, 1), date(2027, 4, 30))
    c = collector(datetime(2027, 3, 31, 22, 40))
    filing(conn, "20270330000001", "000010", D1, "사업보고서 (2026.12)", date(2027, 3, 30))
    filing(conn, "20270330000002", "000020", D2, "사업보고서 (2026.12)", date(2027, 3, 30))
    filing(conn, "20270330000003", "000015", D2, "분기보고서 (2026.12)", date(2027, 3, 30))        # 우선주는 묻지 않는다
    fake.report(D1, "000010", 2026, "11011", "20270330000001", 10_000, op=-5, was=(0.5, -100, 0.5))
    fake.report(D1, "000010", 2026, "11011", "20270330000001", 4_000, fs="OFS")
    assert fin.daily(c) == {"asked": 2, "saved": 1}                                               # 하나는 아직 올라오지 않았다
    row = conn.execute("SELECT * FROM fin_report").fetchone()
    assert (row["fs"], int(row["sales"]), int(row["sales_was"]), int(row["op"]), int(row["op_was"])) == ("CFS", 10_000, 5_000, -5, 500)
    fake.report(D2, "000020", 2026, "11011", "20270330000002", 8_000, fs="OFS")
    assert fin.daily(c) == {"asked": 1, "saved": 1} and fin.daily(c) == {"asked": 0, "saved": 0}


def test_half_year_uses_the_running_total(collector, fake):
    fake.report(D1, "000010", 2026, "11012", "20260814000001", 2_000, part=0.52)
    raw = collector(datetime(2026, 9, 1, 9, 0)).dart.accounts([D1], 2026, "11012")
    row = fin.parse(raw, {D1: "000010"})[0]
    assert int(row["sales"]) == 2_000 and int(row["quarter"]) == 1_040
    for r in raw:                                         # 누적 칸이 없으면 석 달 치를 누적으로 쓰지 않는다
        r.pop("thstrm_add_amount", None)
    assert fin.parse(raw, {D1: "000010"})[0]["sales"] is None


def test_unknown_shape_is_not_saved(conn, collector, settings, fake):
    c = collector(datetime(2027, 3, 31, 22, 40))
    fake.report(D1, "000010", 2026, "11011", "20270330000001", 10_000)
    for r in fake.reports:
        r.pop("fs_div")
    with pytest.raises(ApiError, match="fs_div"):
        fin._fetch(c, 2026, "11011", {D1: "000010"})
    fake.reports.clear()
    for i in range(20):
        fake.report(f"{i:08}", f"{i:05}0", 2026, "11011", "20270330000001", 10_000)
    for r in fake.reports:
        if r["account_nm"] == "부채총계":
            r["thstrm_amount"] = "1"
    with pytest.raises(QualityError, match="합과 다른"):
        fin._fetch(c, 2026, "11011", {f"{i:08}": f"{i:05}0" for i in range(20)})
    assert conn.execute("SELECT count(*) AS n FROM fin_report").fetchone()["n"] == 0


def test_report_counts_from_the_day_after_it_was_known(conn):
    days, symbols = pd.bdate_range("2026-03-02", "2027-03-31"), np.array(["000010"])
    base = {"symbol": "000010", "corp_code": D1, "fs": "CFS", "assets": 1000, "debt": 400, "equity": 600}

    def put(no, year, code, day, sales, was, got=None):
        row = base | {"year": year, "code": code, "rcept_no": no, "rcept_dt": day, "sales": sales, "sales_was": was, "op": sales / 10, "op_was": was / 10 if was > 90 else -1,
                      "net": sales / 20, "net_was": was / 20}
        fin.save(conn, [row])
        return row
    filing(conn, "1", "000010", D1, "사업보고서 (2025.12)", date(2026, 3, 20))
    filing(conn, "2", "000010", D1, "분기보고서 (2026.03)", date(2026, 5, 15))
    put("1", 2025, "11011", date(2026, 3, 20), 400, 200)
    put("2", 2026, "11013", date(2026, 5, 15), 150, 90)
    v = fin.as_of(fin.known(conn), days, symbols)
    at = lambda k, d: float(v[k][days.get_loc(pd.Timestamp(d)), 0])
    assert np.isnan(at("sales_g", "2026-03-20")) and at("sales_g", "2026-03-23") == pytest.approx(1.0)       # 금요일 공시는 월요일부터
    assert at("sales_g", "2026-05-15") == pytest.approx(1.0) and at("sales_g", "2026-05-18") == pytest.approx(150 / 90 - 1)
    assert at("net4", "2026-05-18") == pytest.approx((400 + 150 - 90) / 20)                                  # 최근 4분기 합
    assert at("op_state", "2026-05-18") == 1 and np.isnan(at("op_g", "2026-05-18"))                          # 전년이 적자면 증가율은 없고 흑자 전환이다
    assert at("debt", "2026-05-18") == pytest.approx(400 / 600)
    assert np.isnan(at("sales_g", "2027-01-04"))                                                             # 다음 보고서가 빠졌으면 옛 값을 계속 쓰지 않는다
    # 정정된 보고서는 고친 값만 갖고 있다. 처음 낸 날이 아니라 정정한 날부터 쓴다
    filing(conn, "3", "000010", D1, "[기재정정]분기보고서 (2026.03)", date(2026, 7, 1))
    v = fin.as_of(fin.known(conn), days, symbols)
    assert at("sales_g", "2026-06-30") == pytest.approx(1.0) and at("sales_g", "2026-07-02") == pytest.approx(150 / 90 - 1)
    assert not fin.leaks(conn, days, symbols, 100) and not fin.leaks(conn, days, symbols, 60)


def test_fiscal_years_that_do_not_end_in_december():
    assert fin.asks("사업보고서 (2026.12)") == [(2026, "11011")] and fin.asks("분기보고서 (2026.09)") == [(2026, "11014")]
    assert fin.asks("분기보고서 (2026.06)") == [(2026, "11013"), (2026, "11014"), (2025, "11013"), (2025, "11014")]
    assert fin.asks("주요사항보고서(유상증자결정)") == []


def test_financial_conditions_reach_the_screen(conn, market):
    got = made(market)
    n = len(market.p.symbols)
    rows = [{"id": i, "symbol": str(s), "corp_code": "x", "year": 2025, "code": "11011", "fs": "CFS", "rcept_no": str(i), "rcept_dt": date(2026, 3, 20), "on": date(2026, 3, 20),
             "sales": 100, "sales_was": 80, "op": 10 if i % 2 else -10, "op_was": 5, "net": 1e11 if i % 2 else -1, "net_was": 1, "assets": 1e13, "debt": 5e12, "equity": 5e12}
            for i, s in enumerate(market.p.symbols)]
    b = fields.build(**got | {"fin": fin.as_of(rows, market.p.days, market.p.symbols)})
    c = exam.Cube(b["info"], b["parts"])
    t, col = c.hits(fields.clean([{"f": "op_state", "op": "in", "v": ["적자 전환"]}], {}))
    assert set(col % 2) == {0} and market.p.days[t.min()].date() == date(2026, 3, 23) and len(set(col)) == n // 2
    t, col = c.hits(fields.clean([{"f": "per", "op": "<=", "v": 1e6}], {}))
    assert set(col % 2) == {1}                              # 적자 회사는 PER이 없다
