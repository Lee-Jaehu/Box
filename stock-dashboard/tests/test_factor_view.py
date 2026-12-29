"""영향 요소의 결과가 화면, 종목 분석, 예측, 명령줄에 같은 뜻으로 이어지는지 본다. 예시 자료를 한 번 채워 함께 쓴다."""

import json
import re
from argparse import Namespace
from datetime import datetime

import pytest
from conftest import fresh_db
from fake import KEYS
from fastapi.testclient import TestClient

from stockdash import demo
from stockdash.api import create_app
from stockdash.brain import catalog as cat
from stockdash.brain import report, run, view
from stockdash.config import Settings
from stockdash.db import connect

MARKS = {"확인", "흔들림", "약해짐", "새로 찾음", "근거 부족", "제안"}


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    settings = Settings(dsn="", state_dir=tmp_path_factory.mktemp("state"), **KEYS)
    with fresh_db() as c, pytest.MonkeyPatch.context() as m:
        m.setattr(demo, "_lab", lambda _: None)      # 시뮬레이션 예시는 test_screens.py가 본다
        demo.fill(c, settings)
        yield c


@pytest.fixture(scope="module")
def web(filled):
    path = filled.execute("SHOW search_path").fetchone()["search_path"]
    dsn = filled.info.dsn + f" password={filled.info.password}" if filled.info.password else filled.info.dsn

    def open_db():
        c = connect(dsn)
        c.execute(f"SET search_path = {path}")
        return c
    return TestClient(create_app(Settings(dsn="", **KEYS), open_db), base_url="http://localhost")


def test_overview_matches_what_was_stored(filled, web):
    d = web.get("/api/factors").json()
    n = filled.execute("SELECT count(*) AS n, count(*) FILTER (WHERE passed) AS ok FROM factor_exam WHERE run_id = (SELECT max(id) FROM factor_run)").fetchone()
    assert (d["run"]["tested"], d["run"]["passed"]) == (n["n"], n["ok"])
    assert d["counts"]["확인"] == filled.execute("SELECT count(*) AS n FROM factor_hypo WHERE status = '확인'").fetchone()["n"]
    assert d["counts"]["약해짐"] >= 1 and d["note"] and len(d["drivers"]) == len(cat.DRIVERS)
    assert d["targets"][0]["name"] == "코스피" and all(t["beta"] for t in d["targets"][1:])
    assert {c["mark"] for c in d["cells"]} <= MARKS and {m for c in d["changes"] for m in (c["was"], c["now"])} <= MARKS
    kept = {(c["d"], c["t"]) for c in d["cells"] if c["mark"] == "확인"}
    assert ("SOX", "반도체") in kept and ("GOLD", "게임") not in kept
    assert next(x for x in d["info"] if x["driver"] == "frgn_5")["h"]["5"]["mark"] == "약해짐"      # 일부러 힘을 없앤 정보
    assert [p["id"] for p in d["proposals"]] == ["SENS:USDKRW:자동차:0:KRW_WEAK"]


@pytest.mark.parametrize("key", ["SENS:SOX:반도체:0", "SENS:SPX:코스피:0", "SENS:GOLD:게임:0", "PRED:frgn_5:전체 종목:5", "PRED:ret_5:전체 종목:1", "EVENT:RIGHTS:전체 종목:20"])
def test_every_factor_answers_the_fifteen_questions(web, key):
    d = web.get("/api/factors/one", params={"id": key}).json()
    # 코스피 전체에는 업종 물음이 없다. 기준을 넘지 못한 조합은 '근거 부족' 하나만 답한다
    assert d["id"] == key and len(d["answers"]) == {"SENS:SPX:코스피:0": 14, "SENS:GOLD:게임:0": 1}.get(key, 15) and len(d["checks"]) == 4
    assert d["mark"] in MARKS
    for a in d["answers"]:
        assert not re.search(r"사세요|파세요|매수하|매도하|업종는|None|nan|[가-힣][어아해예에]요|니다", a["a"]), a     # 명사형 한 줄
    if key == "SENS:GOLD:게임:0":
        assert d["mark"] == "근거 부족" and d["answers"][0]["a"].startswith("근거 부족") and "0.10" in d["answers"][0]["a"]
    else:
        cause = next(a for a in d["answers"] if a["q"] == "인과관계")
        assert cause["a"].startswith("미확정") and cause["good"] is None                  # 시험을 모두 지나도 원인이라고 말하지 않는다


def test_unknown_factor_is_a_404(web):
    for key in ("SENS:SOX:반도체:3", "없는 것", "x" * 500):
        assert web.get("/api/factors/one", params={"id": key}).status_code in (404, 422)
    assert web.post("/api/factors").status_code == 405


def test_parts_of_a_day_add_up_to_the_real_move(filled):
    """시장 + 요소 + 업종 + 나머지 = 실제 수익률. 어느 종목에서도 남거나 모자라지 않는다."""
    symbols = [r["symbol"] for r in filled.execute("SELECT symbol FROM factor_stock WHERE run_id = (SELECT max(id) FROM factor_run) ORDER BY 1 LIMIT 40")]
    seen = 0
    for s in symbols:
        if (d := view.stock(filled, s)["day"]) is None:
            continue
        seen += 1
        assert d["market"]["effect"] + sum(p["effect"] for p in d["parts"]) + (d["group"] or 0) + d["rest"] == pytest.approx(d["ret"], abs=1e-5)
        p = filled.execute("SELECT close::float8 AS c, diff::float8 AS x FROM price_raw WHERE symbol = %s AND trade_date = %s", (s, d["d"])).fetchone()
        assert d["ret"] == pytest.approx(p["c"] / (p["c"] - p["x"]) - 1, abs=1e-5)
        assert all(x["effect"] and x["mark"] in ("확인", "흔들림", "약해짐") for x in view.stock(filled, s)["drivers"])
    assert seen >= 30


def test_values_not_published_yet_are_not_called_no_change(filled):
    """예탁금은 이틀 늦게 나온다. 0으로 채우지 않고 아직 모른다고 한다."""
    day = filled.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"]
    got = view.moves(filled, day)
    assert got["DEPOSIT"] is None and got["SOX"] is not None
    s = filled.execute("SELECT symbol FROM factor_stock WHERE run_id = (SELECT max(id) FROM factor_run) AND grp = '증권' LIMIT 1").fetchone()["symbol"]
    assert "고객예탁금" in view.stock(filled, s)["day"]["missing"]


def test_stock_card_without_an_exam_or_outside_it(filled, conn, web):
    assert view.stock(conn, "000010")["status"] == "NONE" and view.overview(conn)["run"] is None and view.leaning(conn) is None
    assert view.stock(filled, "999999")["status"] == "OUT"
    assert web.get("/api/symbols/999999/factors").json()["status"] == "OUT" and web.get("/api/symbols/abc/factors").status_code == 404


def test_forecast_and_model_carry_the_state(filled, web):
    sig = web.get("/api/signals").json()
    lean = sig["leaning"]
    assert lean["confirmed"] + lean["weak"] + lean["unproven"] + lean["market"] == pytest.approx(1, abs=0.01)
    reasons = [r for row in sig["rows"] for r in web.get(f"/api/symbols/{row['symbol']}/chart").json()["forecast"]["reasons"]]
    state = view.inputs(filled)
    assert reasons and all(r["mark"] in MARKS | {"시장 값"} for r in reasons)
    assert {(r["id"], r["mark"]) for r in reasons if r["id"]} <= {(x["id"], x["mark"]) for x in state.values()}
    shown = web.get("/api/model").json()["shown"]
    assert shown["leaning"] == lean and all(x["mark"] for x in shown["influence"])


def test_forecast_inputs_do_not_change_by_themselves(filled):
    """확인된 정보가 늘어도 등록한 실험의 입력은 그대로다. 새 정보는 다음 실험의 후보일 뿐이다."""
    used = {x["driver"] for x in view.overview(filled)["info"] if x["used"]}
    assert used == set(cat.INPUTS) and "frgn_5" not in used


def test_todo_only_when_a_person_has_to_act(filled, monkeypatch):
    said = []
    view.todo(filled, lambda title, body, to: said.append((title, to)))
    assert said == [("AI 제안 가설 검토 대기", "tests")]
    monkeypatch.setattr(view, "leaning", lambda conn: {"weak": 0.31, "weak_names": ["5일 수익률"]})
    view.todo(filled, lambda title, body, to: said.append(body))
    assert "31%" in said[-1] and "5일 수익률" in said[-1]


def test_screen_sizes_use_real_percent_moves():
    """화면의 '+5%'는 로그가 아니라 진짜 5%다."""
    oil, rate = cat.DRIVER["WTI"], cat.DRIVER["US10Y"]
    assert view.size_of(oil) == pytest.approx(0.04879, abs=1e-5) and view.size_of(rate) == rate.step


def test_command_line_decisions(conn, collector, capsys):
    c = collector(datetime(2027, 1, 5, 9, 0))
    ask = lambda step, *what, **kw: report.main(c, Namespace(step=step, what=list(what), **({"again": False, "all": False, "when": None, "sign": None, "why": ""} | kw)))
    run.register(conn)
    assert ask("list") and "아직" in capsys.readouterr().out
    assert ask("add", "SENS", "WTI", "항공", "0", when="KRW_WEAK", sign="-", why="연료비와 달러 비용이 함께 올라요")
    assert "SENS:WTI:항공:0:KRW_WEAK" in capsys.readouterr().out
    key = run.add(conn, "PAIR", "ret_5*frgn_5", cat.STOCKS, 5, None, 1, "되돌림이 외국인이 살 때 더 커요", origin="AI")
    assert ask("list") and "[제안]" in capsys.readouterr().out
    assert ask("approve", key) and ask("reject", "SENS:WTI:항공:0:KRW_WEAK", why="다른 가설과 겹쳐요")
    got = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM factor_hypo WHERE origin IN ('AI', 'USER')")}
    assert got == {key: "가설", "SENS:WTI:항공:0:KRW_WEAK": "기각"}
    for bad in (("add", "SENS", "WTI"), ("show", "SENS:WTI:항공:0"), ("approve",)):
        with pytest.raises(ValueError):
            ask(*bad)


def test_command_line_shows_the_same_words(filled, collector, capsys):
    report.show_one(filled, "SENS:SOX:반도체:0")
    out = capsys.readouterr().out
    assert "상태 확인" in out and "인과관계" in out and json.dumps(out)
