"""실패 사례 AI 분석. 비교가 없는 관계를 만들지 않는지, AI가 숫자와 판정을 바꿀 수 없는지, 이름이 나가지 않는지, 가설을 본 자료로 증명할 수 없는지 본다."""

import json
from dataclasses import replace
from datetime import date, datetime

import numpy as np
import psycopg
import pytest
from test_screen import LAST, cube, made
from test_simulation import SMALL, full, market, plan, ready, source, web  # noqa: F401 - 함께 쓰는 준비물

from stockdash.brain import example
from stockdash.screen import fields
from stockdash.screen import nightly as screen_nightly
from stockdash.simulation import cases, explain, report, runner, store
from stockdash.simulation import view as lab_view
from stockdash.simulation.config import BadPlan
from stockdash.simulation.universe import TIERS

NAMES = ["vol_20", "frgn_5", "per", "ev_CB", "golden", "is_kosdaq", "mkt_ret_20", "x:SOX"]


def planted(seed=0, points=120, per=30, base=0.08, more=None, start=600, step=5):
    """고른 예측의 사례표. more(열 이름 → 값)가 참인 행은 급락 확률이 세 배다."""
    rng = np.random.default_rng(seed)
    n = points * per
    t = np.repeat(start + np.arange(points) * step, per)
    X = rng.uniform(-0.5, 0.5, (n, len(NAMES))).astype(np.float32)
    X[:, 5] = rng.choice([-0.5, 0.5], n)
    group, tier = rng.choice(["반도체", "은행", "화학"], n), rng.integers(0, 3, n)
    day = np.repeat(np.arange(points) // 12 % 2 == 0, per)
    on = {"X": X, "group": group, "tier": tier, "day": day}
    big = rng.random(n) < np.where(more(on), 3 * base, base) if more else rng.random(n) < base
    text = lambda xs: np.char.encode(np.array(xs, dtype=str), "utf-8")
    return {"case:t": t.astype(np.int32), "case:ret": np.where(big, -0.1, 0.02).astype(np.float32), "case:prob": np.full(n, 0.6, dtype=np.float32), "case:X": X, "case:names": text(NAMES),
            "case:tier": tier.astype(np.int8), "case:group": text(group), "case:phase": np.column_stack([day, ~day]), "case:phases": text(["횡보장", "급락장"]), "case:why": np.zeros(n, dtype=np.int8),
            "case:late": rng.random(n) < 0.1, "case:shift": np.repeat(rng.random(points) < 0.3, per), "case:worst": np.full(n, -0.05, dtype=np.float32)}


def board(a, before=1):
    b = cases.Board(a, 5, before)
    b.start()
    b.judge()
    return b


VOLATILE = lambda on: on["X"][:, 0] > 0
BANK = lambda on: on["group"] == "은행"


# ───────────── 비교 ─────────────
def test_board_finds_what_was_planted_and_nothing_else():
    b = board(planted(1, more=VOLATILE))
    sure = [r for r in b.rows if r["grade"] == "뚜렷함"]
    assert [r["label"] for r in sure] == ["20일 변동성 높음"] and sure[0]["rate"] > 2 * sure[0]["rest"]
    assert [r["label"] for r in board(planted(2, more=BANK)).rows if r["grade"] == "뚜렷함" and r["b"] > 0] == ["은행 업종"]
    assert {r["conds"][0]["field"] for r in b.rows if r["conds"]} == {"vol_20", "frgn_5", "per", "ev_CB", "golden", "is_kosdaq", "업종", "규모", "시장 상황"}      # 그날 모두 같은 값은 견주지 않는다
    assert [r["after"] for r in b.rows if r["after"]] == ["late", "shift"]
    false = [any(r["grade"] == "뚜렷함" for r in board(planted(s)).rows) for s in range(100, 160)]
    assert np.mean(false) <= 0.12                                                          # 아무 관계가 없으면 스무 번에 한 번꼴


def test_a_rare_crash_in_a_small_corner_proves_nothing():
    """한 건도 없던 작은 업종이 '확실히 안전'해 보이면 안 된다."""
    a = planted(3, base=0.05)
    small = np.arange(len(a["case:t"])) % 60 == 0                                           # 60건, 평소라면 급락 세 건
    a["case:group"] = np.where(small, "통신".encode(), a["case:group"])
    a["case:ret"][small] = 0.02
    b = board(a)
    got = b.measure([b.cond("업종", "통신")])
    assert got["n"] == 60 and got["p"] is None and got["rate"] is None
    a["case:group"][:] = b"x"
    some = np.arange(len(a["case:t"])) % 30 == 0                                            # 120건에 한 건도 없다. 우연히 그럴 확률이 0.2%쯤이다
    a["case:group"] = np.where(some, "통신".encode(), "화학".encode())
    a["case:ret"][some] = 0.02
    got = (b := board(a)).measure([b.cond("업종", "통신")])
    assert got["rate"] == 0 and 0.001 < got["p"] < 0.05


def test_every_extra_comparison_raises_the_bar():
    b = board(planted(1, points=40, more=VOLATILE))
    first = next(r for r in b.rows if r["label"] == "20일 변동성 높음")
    q, n = first["q"], len(b.rows)
    b.add([b.cond("per", "높음"), b.cond("업종", "은행")])
    b.judge()
    assert first["q"] > q and len(b.rows) == n + 1
    assert b.add([b.cond("업종", "은행"), b.cond("per", "높음")])["no"] == n + 1 and len(b.rows) == n + 1         # 순서만 다른 것은 같은 비교다
    assert board(planted(1, points=40, more=VOLATILE), before=9).rows[first["no"] - 1]["q"] == pytest.approx(9 * q, rel=0.01)
    for field, side in (("mkt_ret_20", "높음"), ("x:SOX", "높음"), ("없는 것", "높음"), ("per", "최근"), ("ev_CB", "높음"), ("업종", "없는 업종"), ("시장 상황", "여름")):
        with pytest.raises(ValueError):
            b.cond(field, side)
    assert b.label([b.cond("ev_CB", "최근")]) == "전환사채 등 발행 공시 20거래일 안에 있음" and b.label([b.cond("is_kosdaq", "아님")]) == "코스피"
    only = b.measure([b.cond("per", "높음"), b.cond("시장 상황", "횡보장")])
    assert only["n"] == int((b.mask(b.cond("per", "높음"))[0] & b.a["phase"][:, 0]).sum())


def test_the_table_is_what_the_model_picked(market, full):  # noqa: F811
    parts, a, _ = runner.compute(full, market.x, plan(rounds=60))
    f = parts["failures"]
    assert len(a["case:t"]) == f["picks"] and f["h"] == 5
    ret, t = a["ret:5"], a["t"]
    assert set(np.round(a["case:ret"], 5)) <= set(np.round(ret[np.isfinite(ret)], 5)) and set(a["case:t"]) <= set(t)
    b = board(a)
    total = b.total()
    assert total["picked"] == f["picks"] and total["crashed"] == int((a["case:ret"] <= -0.07).sum())
    text = json.dumps(b.cases("급락", [], 10) + b.cases("이익", [], 10), ensure_ascii=False)
    assert text.count("industry") == 20 and not [x for x in (*full.info["names"], *full.info["symbols"], *full.info["days"]) if x in text]


# ───────────── AI ─────────────
def put(conn, arrays, seen=LAST, **kw):
    """끝난 연구 실험 하나"""
    run = store.register(conn, plan(**kw))
    store.save(conn, run, {"failures": {"model": "M9", "h": 5}}, arrays, {"points": 120, "main": "M9", "claim": None, "first": str(seen), "candidates": 0, "tested": 4}, str(seen), (str(seen), str(seen)))
    return run


@pytest.fixture
def ai(settings):
    pytest.importorskip("anthropic")
    return replace(settings, llm_key="sk-test-key", llm_model="시험용-모델", llm_price_in=3.0, llm_price_out=15.0)


def answer(x, **kw):
    """규칙을 모두 지킨 답"""
    pick = lambda q: next(([r["no"]] for r in x.board.rows if x.about(q, r)), [])
    top = max((r for r in x.board.rows if r["conds"]), key=lambda r: r["b"])
    return {"summary": "변동성이 높은 선정에서 급락 비율이 높음", "answers": [{"question": q, "text": "조건에 드는 선정과 나머지의 급락 비율 차이를 견줌", "nos": pick(q)} for q in explain.QUESTIONS],
            "needs": [{"name": "투자경고 지정 여부", "why": "지금 정보로 가르지 못한 급락이 남음"}], "ideas": [{"no": top["no"], "why": "많이 움직이는 종목은 내릴 때도 크게 움직임", "other": "종목의 성격이 그대로 나타난 결과일 수 있음"}]} | kw


def test_reads_compares_and_keeps_a_checked_answer(ready, ai):  # noqa: F811
    from test_why import Server
    run = put(ready, planted(1, more=VOLATILE))
    good = answer(explain.Case(ready, run))
    s = Server(("cases", {"kind": "급락", "conditions": [], "count": 3}), ("compare", {"conditions": [{"field": "vol_20", "side": "높음"}, {"field": "업종", "side": "은행"}]}),
               ("compare", {"conditions": [{"field": "종목 이름", "side": "높음"}]}), good)
    got = explain.read(ready, ai, run, s.api())
    assert got["ideas"] == 1 and got["tested"] == len(explain.Case(ready, run).board.rows) + 1
    back = [json.loads(m["content"][0]["content"]) if not m["content"][0].get("is_error") else m["content"][0]["content"] for m in s.asked[-1]["messages"][2::2]]
    assert len(back[0]) == 3 and back[1]["what"] == "20일 변동성 높음 · 은행 업종" and "견줄 수 없는 정보" in back[2]
    b = lab_view.detail(ready, run)["note"]["body"]
    assert [a["name"] for a in b["answers"]] == [*explain.QUESTIONS.values()] and b["asked"] == 1
    grade = {a["id"]: a["grade"] for a in b["answers"]}
    assert grade["info"] == "뚜렷함" and grade["new"] == "지금 정보로 일부 구분" and grade["foreign"] != "뚜렷함"
    assert {r["no"] for r in b["rows"]} == {n for a in b["answers"] for n in a["nos"]}
    (idea,) = lab_view.detail(ready, run)["ideas"]
    assert idea["status"] == "제안" and idea["label"] == "20일 변동성 높음" and idea["conds"][0]["cut"] == pytest.approx(0, abs=0.05)
    log = ready.execute("SELECT kind, status, cost_usd, detail FROM agent_run").fetchone()
    assert log["kind"] == "실험" and log["status"] == "끝" and 0 < log["cost_usd"] < explain.BUDGET and log["detail"]["tools"] == ["cases", "compare", "compare"]
    with pytest.raises(BadPlan, match="실험마다 한 번"):                                    # 다시 하면 우연히 맞는 비교를 고르게 된다
        explain.read(ready, ai, run, s.api())


def test_nothing_that_names_a_stock_or_a_day_leaves(ready, ai, market, full, tmp_path):  # noqa: F811
    from test_why import Server
    run = store.register(ready, plan(rounds=60))
    assert runner.execute(ready, run, tmp_path, source(market, full))
    x = explain.Case(ready, run)
    s = Server(("cases", {"kind": "급락", "conditions": [], "count": 10}), ("cases", {"kind": "이익", "conditions": [], "count": 10}), answer(x, ideas=[]))
    explain.read(ready, ai, run, s.api())
    text = json.dumps(s.asked, ensure_ascii=False)
    assert not [w for w in (*full.info["names"], *full.info["symbols"], *full.info["days"]) if w in text]
    assert "10000000" not in text and "투자금" not in text


def bad(x):
    """(바꾼 답, 걸려야 할 말)"""
    top = next(r for r in x.board.rows if r["label"] == "20일 변동성 높음")["no"]
    weak = next(r for r in x.board.rows if r["grade"] == "근거 없음" and r["conds"] and r["conds"][0]["field"] == "frgn_5")["no"]
    late = next(r for r in x.board.rows if r["after"] == "late")["no"]
    g = answer(x)
    swap = lambda q, **kw: {**g, "answers": [a | kw if a["question"] == q else a for a in g["answers"]]}
    idea = lambda **kw: {**g, "ideas": [g["ideas"][0] | kw]}
    return [(swap("info", text="급락 비율 87.654%"), "없는 숫자"), (swap("foreign", text="외국인 순매수 종목에서 급락이 뚜렷함"), "뚜렷한 근거가 없는데"), (swap("foreign", nos=[top]), "쓸 수 없는 번호"),
            (swap("info", nos=[]), "번호가 없습니다"), (swap("info", nos=[999]), "쓸 수 없는 번호"), ({**g, "answers": g["answers"][:5]}, "여섯 질문"), (swap("info", text="높은 변동성 때문에 급락"), "쓸 수 없는 말"),
            (swap("info", text="지금 매수하세요"), "쓸 수 없는 말"), ({**g, "summary": ""}, "summary"), (idea(no=late), "예측한 날 알 수"), (idea(no=weak), "근거가 있는 비교만"), (idea(why="조건에서 99% 급락"), "없는 숫자"),
            ({**g, "ideas": g["ideas"] * 2}, "두 번"), ({**g, "needs": g["needs"] * 4}, "3개까지")]


@pytest.mark.parametrize("n", range(14))
def test_an_answer_that_breaks_a_rule_is_never_saved(ready, ai, n):  # noqa: F811
    from test_why import Server

    from stockdash.brain.llm import Discarded
    run = put(ready, planted(1, more=VOLATILE))
    wrong, why = bad(explain.Case(ready, run))[n]
    s = Server(wrong)
    with pytest.raises(Discarded):
        explain.read(ready, ai, run, s.api())
    assert why in s.asked[1]["messages"][-1]["content"] and len(s.asked) == 2                # 한 번만 다시 시킨다
    assert not ready.execute("SELECT 1 FROM sim_note").fetchone() and not ready.execute("SELECT 1 FROM sim_idea").fetchone()
    assert explain.refuse(ready, run) is None                                                # 버린 답은 한 것으로 치지 않는다


def test_saying_there_is_no_evidence_is_allowed(ready, ai):  # noqa: F811
    x = explain.Case(ready, put(ready, planted(4)))
    good = answer(x, ideas=[], summary="뚜렷하지 않은 차이만 있어 우연으로 볼 수 있음")
    good["answers"][3]["text"] = "외국인 순매수에 따른 급락 비율의 차이는 확인되지 않음. 뚜렷한 근거는 없음"
    assert x.check(explain.Reply.model_validate(good)) == []
    hit = lambda text: bool(explain.CLAIM.search(text))
    assert not hit("업종으로는 뚜렷하게 갈리지 않음") and hit("변동성에서 뚜렷하게 갈림") and hit("뚜렷한 차이, 다른 근거는 없음") and hit("새 자료에서 확인됨")


def test_comparisons_run_out(ready, ai, monkeypatch):  # noqa: F811
    monkeypatch.setattr(explain, "MORE", 1)
    x = explain.Case(ready, put(ready, planted(1)))
    ask = lambda f: x.call("compare", {"conditions": [{"field": f, "side": "높음"}, {"field": "업종", "side": "은행"}]})
    ask("per")
    with pytest.raises(ValueError, match="1번까지"):
        ask("vol_20")
    with pytest.raises(ValueError, match="두 번"):
        x.call("cases", {"kind": "급락", "conditions": [{"field": "per", "side": "높음"}, {"field": "per", "side": "낮음"}], "count": 1})
    for name, given in (("sql", {}), ("compare", {"conditions": []}), ("cases", {"kind": "전부", "conditions": [], "count": 1}), ("cases", {"kind": "급락", "conditions": [], "count": 99})):
        with pytest.raises(ValueError):
            x.call(name, given)


def test_runs_by_itself_only_after_research(ready, collector, ai, market, full, tmp_path, monkeypatch):  # noqa: F811
    from test_why import Server

    from stockdash.brain import llm
    c, asked = collector(datetime(2027, 2, 24, 23, 0)), []
    monkeypatch.setattr(explain, "read", lambda conn, s, run, why: asked.append((run, why)) or {})
    store.register(ready, plan())
    assert runner.drain(c, source(market, full)) == 1 and asked == []                        # 모델을 정하지 않았으면 부르지 않는다
    store.ask(ready, "EXPLAIN", {"run": 1})
    with pytest.raises(BadPlan, match="이미 요청"):
        store.ask(ready, "EXPLAIN", {"run": 1})
    store.handle(ready)
    assert len(lab_view.detail(ready, 1)["asks"]) == 1                                        # 실험 프로그램만 처리한다
    runner.drain(c)
    assert lab_view.detail(ready, 1)["asks"][0]["result"] == "AI 설정 없음 (LLM_MODEL)" and asked == []
    c.settings = replace(ai, state_dir=c.settings.state_dir)
    store.register(ready, plan(stocks=61))
    runner.drain(c, source(market, full))
    assert asked == [] and ready.execute("SELECT kind, choice, about FROM agent_gate").fetchall() == [{"kind": "실험", "choice": "규칙", "about": "sim:2"}]   # 차이가 없으면 부르지 않는다
    store.ask(ready, "EXPLAIN", {"run": 2})
    runner.drain(c)
    assert asked == [(2, "화면이나 명령으로 요청")]                                              # 사람이 요청하면 부른다
    monkeypatch.undo()
    monkeypatch.setattr(llm, "client", lambda s: Server("답이 아님").api())
    store.ask(ready, "EXPLAIN", {"run": 1})
    runner.drain(c)
    assert "버림" in lab_view.detail(ready, 1)["asks"][0]["result"]
    ready.execute("UPDATE agent_budget SET usd_per_day = 0.4")
    assert explain.after(c, 1).startswith("AI 비용 한도 도달. 오늘 쓸 수 있는 비용")


# ───────────── 가설과 재시험 ─────────────
def propose(conn, run, *picks):
    """AI의 답을 저장한 것처럼 가설을 넣는다."""
    x = explain.Case(conn, run)
    who = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd) VALUES ('실험','분석','시험',0.01) RETURNING id").fetchone()["id"]
    nos = [x.board.add([x.board.cond(*p)])["no"] for p in picks]
    x.board.judge()
    explain.keep(conn, run, who, x, explain.Reply.model_validate(answer(x, ideas=[{"no": n, "why": "까닭", "other": "우연"} for n in nos])))
    return [r["id"] for r in conn.execute("SELECT id FROM sim_idea WHERE run_id = %s ORDER BY id", (run,))]


def grow(conn, days):
    """새 거래일이 쌓인 조건 자료"""
    more = example.make(date(2027, 9, 1), T=900 + days, n=120)
    screen_nightly.put(conn, date(2027, 9, 1), fields.build(**made(more)))
    return more


def test_an_idea_is_proved_only_by_days_after_it_was_taken(ready, tmp_path, monkeypatch):  # noqa: F811
    run = put(ready, planted(1, more=VOLATILE))
    vol, per, cb = propose(ready, run, ("vol_20", "높음"), ("per", "높음"), ("ev_CB", "최근"))
    with pytest.raises(BadPlan, match="채택한 가설 없음"):
        store.ask(ready, "RETEST", {"run": run})
    store.ask(ready, "IDEA", {"run": run, "idea": vol, "to": "채택"})
    store.ask(ready, "IDEA", {"run": run, "idea": per, "to": "채택"})
    store.ask(ready, "IDEA", {"run": run, "idea": cb, "to": "기각"})
    assert store.handle(ready) == 3
    d = lab_view.detail(ready, run)
    assert [i["status"] for i in d["ideas"]] == ["채택", "채택", "기각"] and d["ideas"][0]["known_to"] == LAST and d["retest"]["fresh"] == 0 and d["retest"]["need"] == 125
    with pytest.raises(BadPlan, match="새 거래일 0일. 125일"):
        store.ask(ready, "RETEST", {"run": run})
    for body in ({"run": run, "idea": cb, "to": "채택"}, {"run": run, "idea": vol, "to": "확인"}, {"run": run + 1, "idea": vol, "to": "기각"}, {"run": run, "idea": 99, "to": "기각"}, {"run": run, "idea": True, "to": "기각"}, {"run": run}):
        with pytest.raises(BadPlan):
            store.ask(ready, "IDEA", body)
    more = grow(ready, 135)
    store.ask(ready, "RETEST", {"run": run})
    store.handle(ready)
    r = ready.execute("SELECT * FROM sim_run ORDER BY id DESC LIMIT 1").fetchone()
    assert r["kind"] == "RETEST" and r["base_id"] == run and r["plan"]["pick"] == "all" and r["plan"]["step"] == 5 and [i["id"] for i in r["claim"]["ideas"]] == [vol, per]
    for again in (lambda: store.register_retest(ready, run), lambda: store.decide(ready, vol, "기각")):
        with pytest.raises(BadPlan):
            again()
    seen = {}

    def fake(c, macro, p, prices=None, *, after=None, **kw):
        seen["after"] = c.day(after)
        return {"models": []}, planted(7, points=26, per=100, more=VOLATILE, start=after + 1), {"first": c.day(after + 1), "last": c.day(c.T - 6), "points": 26, "candidates": 0, "tested": 0, "claim": None, "main": "M9"}
    monkeypatch.setattr(runner, "compute", fake)
    later = cube(more)
    assert runner.execute(ready, r["id"], tmp_path, lambda _: (later, more.x, None)) and seen["after"] == str(LAST)
    d = lab_view.detail(ready, run)
    assert [i["status"] for i in d["ideas"]] == ["확인", "확인 실패", "기각"] and d["ideas"][0]["retest_id"] == r["id"] and d["ideas"][0]["result"]["p"] < 0.05
    assert [x["status"] for x in lab_view.detail(ready, r["id"])["summary"]["retest"]] == ["확인", "확인 실패"]
    assert d["confirm"] is None and lab_view.overview(ready)["runs"][0]["kind"] == "RETEST"
    with pytest.raises(BadPlan):
        store.ask(ready, "RETEST", {"run": run})


def test_a_real_retest_scores_only_new_days(ready, market, full, tmp_path):  # noqa: F811
    """흉내 없이 끝까지. 새 자료로 다시 학습해 고르고, 채택한 날 뒤의 선정만 센다."""
    run = store.register(ready, plan(models=["M2"], stocks=100, rounds=60))
    assert runner.execute(ready, run, tmp_path, source(market, full))
    (idea,) = propose(ready, run, ("vol_20", "높음"))
    store.decide(ready, idea, "채택")
    more = grow(ready, 135)
    later, again = cube(more), store.register_retest(ready, run)
    assert runner.execute(ready, again, tmp_path, lambda _: (later, more.x, None))
    days = store.array(ready, again, "days")[store.array(ready, again, "case:t")]
    assert min(days).decode() > str(LAST) and len(days) >= 200
    x = ready.execute("SELECT status, result FROM sim_idea").fetchone()
    assert x["status"] in ("확인", "확인 실패") and x["result"]["n"] >= cases.LEAST
    assert explain.refuse(ready, again) == "끝난 연구 실험이 아님"


def test_the_retest_is_one_sided_and_pays_for_every_idea():
    a = planted(1, more=VOLATILE)
    b = board(a)
    idea = lambda i, *c: {"id": i, "conds": [b.cond(*x) for x in c]}
    got = cases.retest(a, 5, [idea(1, ("vol_20", "높음")), idea(2, ("vol_20", "낮음")), idea(3, ("업종", "은행"))])
    assert [x["status"] for x in got] == ["확인", "확인 실패", "확인 실패"] and got[1]["result"]["p"] == 1
    one = cases.retest(a, 5, [idea(3, ("업종", "은행"))])[0]["result"]["p"]
    assert got[2]["result"]["p"] == pytest.approx(min(1, 3 * one), rel=1e-3)
    gone = {"id": 4, "conds": [{"field": "업종", "side": "조선"}]}
    assert cases.retest(a, 5, [gone])[0]["status"] == "판정 불가" and cases.retest({}, 5, [gone])[0]["status"] == "판정 불가"
    assert cases.retest(a, 5, [{"id": 5, "conds": [{"field": "사라진 정보", "side": "높음", "cut": 0}]}])[0]["status"] == "판정 불가"
    found = [cases.retest(planted(s, points=26, per=100), 5, [idea(1, ("vol_20", "높음")), idea(2, ("per", "높음"))]) for s in range(200, 260)]
    assert np.mean([any(x["status"] == "확인" for x in r) for r in found]) <= 0.12           # 없는 관계가 확인되는 일은 드물다


def test_a_long_forecast_waits_for_enough_separate_periods():
    assert [store.need(h) for h in (1, 5, 10, 20, 60)] == [121, 125, 130, 260, 780]


def test_the_database_refuses_shortcuts(ready):  # noqa: F811
    run = put(ready, planted(1, more=VOLATILE))
    (vol,) = propose(ready, run, ("vol_20", "높음"))
    for q in ("UPDATE sim_idea SET conds = '[]'", "UPDATE sim_idea SET label = '바꿈'", "UPDATE sim_idea SET found = '{}'", "DELETE FROM sim_idea", "TRUNCATE sim_idea",
              f"UPDATE sim_idea SET status = '확인', known_to = '2027-01-01', retest_id = {run}, result = '{{}}'"):
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(q)
    with pytest.raises(psycopg.errors.CheckViolation):
        ready.execute("UPDATE sim_idea SET status = '채택'")
    store.decide(ready, vol, "채택")
    for q in (f"UPDATE sim_idea SET status = '확인', retest_id = {run}, result = '{{}}'", "UPDATE sim_idea SET status = '제안'"):      # 재시험 실험이 아니면 확인할 수 없다
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(q)
    assert store.decide(ready, vol, "기각").startswith("가설 기각")


def test_commands_and_screen(ready, collector, capsys, web):  # noqa: F811
    from types import SimpleNamespace
    c = collector(datetime(2027, 2, 24, 23, 0))
    run = put(ready, planted(1, more=VOLATILE))
    say = lambda step, n: (report.main(c, SimpleNamespace(step=step, what=str(n), set=None)), capsys.readouterr().out)
    d = web.get(f"/api/sim/runs/{run}").json()
    assert d["note"] is None and d["no_ai"] is None and d["ideas"] == [] and d["retest"] is None
    assert web.post("/api/sim/asks", json={"kind": "EXPLAIN", "body": {"run": run}}).status_code == 200
    assert web.post("/api/sim/asks", json={"kind": "EXPLAIN", "body": {"run": 99}}).json()["detail"] == "끝난 연구 실험이 아님"
    assert web.post("/api/sim/asks", json={"kind": "START", "body": SMALL}).status_code == 200
    with pytest.raises(ValueError, match="LLM_MODEL"):
        say("explain", run)
    ids = propose(ready, run, ("vol_20", "높음"), ("per", "높음"))
    with pytest.raises(ValueError, match="없는 가설"):
        say("adopt", 99)
    assert say("adopt", ids[0]) == (True, "✓ 가설 채택: 20일 변동성 높음\n") and say("reject", ids[1])[0]
    explain_ = report.show_note(ready, run)
    out = capsys.readouterr().out
    assert explain_ and "놓친 정보 [뚜렷함]" in out and f"가설 {ids[0]}번 [채택] 20일 변동성 높음: 급락 비율" in out and "재시험: 새 거래일 0/125일" in out
    d = web.get(f"/api/sim/runs/{run}").json()
    assert d["no_ai"].startswith("분석은 실험마다 한 번") and [i["status"] for i in d["ideas"]] == ["채택", "기각"]
    who = ready.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd) VALUES ('실험','분석','첫 판',0.01) RETURNING id").fetchone()["id"]
    ready.execute("INSERT INTO sim_note (run_id, agent_run_id, body) VALUES (%s, %s, '{\"findings\": []}')", (run, who))
    assert "answers" in store.note(ready, run)["body"] and len(TIERS) == 3                    # 첫 판의 글은 보이지 않는다
