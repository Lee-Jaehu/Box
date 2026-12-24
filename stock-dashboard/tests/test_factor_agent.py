"""검증 에이전트의 AI 부분. 진짜 SDK를 가짜 서버에 붙여, 무엇을 보내고 무엇을 버리는지 본다. 실제로 부르지 않는다."""

import json
from dataclasses import replace
from datetime import date, datetime

import pytest

from stockdash.brain import agent, exam, example, llm, run
from stockdash.config import ConfigError, Settings

anthropic = pytest.importorskip("anthropic")
import httpx2

LAST = date(2027, 2, 24)
MARKET = example.make(LAST, T=700, n=96)


@pytest.fixture
def examined(conn):
    run.register(conn)
    items, info = exam.exam(MARKET, run.hypos(conn))
    run.store(conn, MARKET, items, info)
    return conn


@pytest.fixture
def ai(settings):
    return replace(settings, llm_key="sk-test-key", llm_model="시험용-모델", llm_price_in=3.0, llm_price_out=15.0)


class Server:
    def __init__(self, answer=None, stop="end_turn", status=200):
        self.answer, self.stop, self.status, self.asked = answer, stop, status, []

    def __call__(self, req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content)
        if req.url.path.endswith("count_tokens"):
            return httpx2.Response(200, json={"input_tokens": 5000})
        self.asked.append(body)
        if self.status != 200:
            return httpx2.Response(self.status, json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}})
        text = self.answer if isinstance(self.answer, str) else json.dumps(self.answer, ensure_ascii=False)
        return httpx2.Response(200, json={"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "stop_reason": self.stop,
                                          "stop_sequence": None, "content": [{"type": "text", "text": text}],
                                          "usage": {"input_tokens": 6000, "output_tokens": 2000}})

    def api(self):
        return anthropic.Anthropic(api_key="sk-test-key", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self)))


def note(key, **kw):
    return {"id": key, "why": "해외 반도체 주가가 먼저 움직이면 기대가 함께 바뀌어요", "channel": "기대", "other": "세계 주식이 함께 움직인 결과일 수 있어요",
            "plausible": "높음"} | kw


def idea(**kw):
    return {"kind": "SENS", "driver": "WTI", "target": "항공", "horizon": 0, "cond": "KRW_WEAK", "sign": -1, "channel": "수익성",
            "why": "연료비와 환율 부담이 한꺼번에 커져요", "other": "그때 시장이 함께 내렸을 수 있어요"} | kw


def test_reads_only_exam_results_and_keeps_checked_text(examined, ai):
    found = [r["id"] for r in examined.execute("SELECT id FROM factor_hypo WHERE status = '관찰' ORDER BY id")]
    sox = "SENS:SOX:반도체:0"
    assert sox in found
    other = [x for x in found if x != sox]
    s = Server({"notes": [note(sox), note(other[0], why=""), note(other[1], other="37.5% 확률로 우연이에요"), note("SENS:없는:것:0")],
                "proposals": [idea(), idea(cond=None), idea(driver="CPI"), idea(target="없는 업종"), idea(why="지금 사야 하는 까닭이에요"),
                              idea(kind="PAIR", driver="frgn_5*ret_5", target="전체 종목", horizon=5, cond=None, sign=None)],
                "summary": ["새로 찾은 관계를 지켜보고 있어요", "승률이 91.7%예요"]})
    out = agent.read(examined, ai, agent.pending(examined), s.api())
    assert out["notes"] == 2 and out["proposals"] == 1 and len(out["dropped"]) == 6            # 여섯째 제안은 다섯 개 밖이다

    body = s.asked[0]
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False and body["output_config"]["effort"] == "medium"
    sent = json.loads(body["messages"][0]["content"])
    assert {x["id"] for x in sent["found"]} <= set(found) and sent["exam"]["expected_by_luck_at_5_percent"] > 10
    assert set(sent) == {"exam", "found", "changed", "already", "choices"}                      # 시험 결과와 고를 수 있는 이름뿐이다

    row = lambda k: examined.execute("SELECT * FROM factor_hypo WHERE id = %s", (k,)).fetchone()
    assert row(sox)["why"] and row(sox)["status"] == "관찰" and row(other[0])["why"] is None and row(other[0])["other"]
    assert row(other[1])["other"] is None                                                       # 자료에 없는 숫자가 든 글은 버린다
    new = row("SENS:WTI:항공:0:KRW_WEAK")
    assert (new["status"], new["origin"], new["sign"], new["found_on"]) == ("제안", "AI", -1, LAST)
    assert examined.execute("SELECT body FROM factor_note").fetchone()["body"] == "새로 찾은 관계를 지켜보고 있어요"
    paid = examined.execute("SELECT * FROM agent_run").fetchone()
    assert paid["status"] == "끝" and float(paid["cost_usd"]) == pytest.approx(6000 * 3e-6 + 2000 * 15e-6)
    assert float(paid["reserved_usd"]) == pytest.approx(8000 * 3e-6 + agent.MAX_TOKENS * 15e-6)
    assert agent.pending(examined) is None and "가설 1개를 제안" in examined.execute("SELECT message FROM alert_log ORDER BY id DESC LIMIT 1").fetchone()["message"]


@pytest.mark.parametrize(("server", "status", "error", "cost"), [
    (Server({"notes": []}, stop="refusal"), "버림", llm.Discarded, 0.048), (Server('{"notes": ['), "버림", llm.Discarded, 0.048),
    (Server({"notes": "아님"}), "버림", llm.Discarded, 0.048), (Server(status=529), "실패", RuntimeError, 0)])
def test_unusable_answers_change_nothing(examined, ai, server, status, error, cost):
    before = examined.execute("SELECT count(*) AS n FROM factor_hypo WHERE why IS NOT NULL").fetchone()
    with pytest.raises(error):
        agent.read(examined, ai, agent.pending(examined), server.api())
    r = examined.execute("SELECT status, cost_usd FROM agent_run").fetchone()
    assert r["status"] == status and float(r["cost_usd"]) == pytest.approx(cost)
    assert examined.execute("SELECT count(*) AS n FROM factor_hypo WHERE why IS NOT NULL").fetchone() == before
    assert agent.pending(examined) is not None and len(server.asked) == 1                       # 그 자리에서 다시 부르지 않는다


def test_daily_budget_stops_before_calling(examined, ai):
    examined.execute("UPDATE agent_budget SET usd_per_day = 0.1")
    s = Server({})
    with pytest.raises(RuntimeError, match="오늘 쓸 수 있는 비용"):
        agent.read(examined, ai, agent.pending(examined), s.api())
    assert s.asked == [] and examined.execute("SELECT count(*) AS n FROM agent_run").fetchone()["n"] == 0


def test_off_by_default_and_gives_up_after_three_tries(examined, ai, collector, monkeypatch):
    c = collector(datetime(2027, 2, 24, 22, 30))
    monkeypatch.setattr(llm, "client", lambda s: pytest.fail("모델을 정하지 않았는데 불렀다"))
    assert agent.after_exam(c) and examined.execute("SELECT count(*) AS n FROM job_run").fetchone()["n"] == 0
    c.settings, s = ai, Server(status=529)
    monkeypatch.setattr(llm, "client", lambda _: s.api())
    assert [agent.after_exam(c) for _ in range(4)] == [False, False, False, True] and len(s.asked) == 3
    with pytest.raises(ConfigError, match="단가"):
        Settings(dsn="", llm_model="x", llm_key="k")
    assert "sk-test-key" in ai.secrets and "sk-test-key" not in repr(ai)
