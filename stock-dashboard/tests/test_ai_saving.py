"""AI를 덜 부르고, 부른 것은 다시 쓰고, 한도를 넘지 않는지. 진짜 SDK를 가짜 서버에 붙인다. 실제 AI는 부르지 않는다."""

import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from stockdash.brain import events, gate, llm, usage
from stockdash.config import KST, ROOT, ConfigError, Settings

anthropic = pytest.importorskip("anthropic")
import httpx2


class Reply(BaseModel):
    text: str


@pytest.fixture
def ai(settings):
    return replace(settings, llm_key="sk-test-key", llm_model="원래-모델", llm_price_in=4.0, llm_price_out=20.0)


@pytest.fixture
def two(ai):
    return replace(ai, llm_low_model="싼-모델", llm_low_price_in=0.4, llm_low_price_out=2.0)


class Server:
    """answers를 순서대로 준다. 숫자는 그 상태 번호로 거절하는 것이다"""

    def __init__(self, *answers, counted=1000, tokens=(1000, 200), headers=None, hold=None):
        self.answers, self.counted, self.tokens, self.headers, self.hold, self.asked, self.lock = [*answers], counted, tokens, headers or {}, hold, [], threading.Lock()

    def __call__(self, req):
        if req.url.path.endswith("count_tokens"):
            return httpx2.Response(200, json={"input_tokens": self.counted})
        body = json.loads(req.content)
        with self.lock:
            self.asked.append(body)
            a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if self.hold:
            self.hold.wait(0.3)
        if isinstance(a, int):
            return httpx2.Response(a, headers=self.headers, json={"type": "error", "error": {"type": "x", "message": "x"}})
        return httpx2.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": body["model"], "stop_reason": "end_turn", "stop_sequence": None,
                                          "content": [{"type": "text", "text": a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)}],
                                          "usage": {"input_tokens": self.tokens[0], "output_tokens": self.tokens[1]}})

    def api(self):
        return anthropic.Anthropic(api_key="sk-test-key", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self)))


def ask(conn, s, server, text="자료", *, kind="요약", version="v1", system="지시", reply=Reply, max_tokens=1000, simple=False):
    return llm.ask(conn, s, server.api(), kind=kind, version=version, system=system, text=text, reply=reply, max_tokens=max_tokens, simple=simple, about="시험", why="까닭")


GOOD = {"text": "답"}
runs = lambda conn: conn.execute("SELECT * FROM agent_run ORDER BY id").fetchall()
gates = lambda conn: [(r["choice"], r["run_id"]) for r in conn.execute("SELECT choice, run_id FROM agent_gate ORDER BY id")]


# ───────────── 같은 질문은 한 번만 ─────────────
def test_the_same_question_is_bought_once(conn, ai):
    s = Server(GOOD)
    first = ask(conn, ai, s)
    assert ask(conn, ai, s) == first and ask(conn, replace(ai, llm_model="다른-모델"), s) == first and len(s.asked) == 1
    assert gates(conn) == [("호출", first[0]), ("재사용", first[0]), ("재사용", first[0])]
    for n, other in enumerate(({"text": "다른 자료"}, {"version": "v2"}, {"system": "다른 지시"}, {"kind": "검증"}), 2):          # 하나라도 다르면 새 질문이다
        ask(conn, ai, s, **other)
        assert len(s.asked) == n


def test_a_forgotten_answer_is_bought_again(conn, ai, capsys):
    s = Server(GOOD)
    who, _ = ask(conn, ai, s)
    assert usage.forget(conn, str(who)) and "새로 부릅니다" in capsys.readouterr().out
    assert ask(conn, ai, s)[0] != who and len(s.asked) == 2
    for no in (str(who), "999", "가", None):
        with pytest.raises(ValueError):
            usage.forget(conn, no)


def test_failed_and_discarded_answers_are_not_reused(conn, ai):
    s = Server("틀이 아닌 글", 400, GOOD)
    with pytest.raises(llm.Discarded):
        ask(conn, ai, s)
    with pytest.raises(RuntimeError, match="거절"):
        ask(conn, ai, s)
    assert ask(conn, ai, s)[1].text == "답" and [r["status"] for r in runs(conn)] == ["버림", "실패", "끝"] and runs(conn)[0]["reply"] is None


def test_asking_together_buys_one_answer(conn, ai):
    path, s = conn.execute("SHOW search_path").fetchone()["search_path"], Server(GOOD, hold=threading.Event())

    def one(_):
        with psycopg.connect(os.environ["TEST_DATABASE_URL"], autocommit=True, row_factory=psycopg.rows.dict_row) as c:
            c.execute(f"SET search_path = {path}")
            return ask(c, ai, s)[0]
    with ThreadPoolExecutor(4) as pool:
        assert len({*pool.map(one, range(4))}) == 1 and len(s.asked) == 1
    assert sorted(c for c, _ in gates(conn)) == ["재사용"] * 3 + ["호출"]


def test_a_finished_run_never_changes(conn, ai):
    who, _ = ask(conn, ai, Server(GOOD))
    for change in ("cost_usd = 0", "reply = '{}'", "status = '실패'", "detail = '{}'"):
        with pytest.raises(psycopg.errors.RaiseException, match="고치지"):
            conn.execute(f"UPDATE agent_run SET {change} WHERE id = %s", (who,))
    for q in ("UPDATE agent_gate SET why = '고침'", "DELETE FROM agent_gate"):
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(q)


# ───────────── 모델 고르기와 다시 부르기 ─────────────
def test_simple_work_goes_to_the_cheap_model_first(conn, two):
    s = Server(GOOD)
    ask(conn, two, s, simple=True)
    ask(conn, two, s, "어려운 일")
    assert [b["model"] for b in s.asked] == ["싼-모델", "원래-모델"] and [r["tier"] for r in runs(conn)] == ["간단", "분석"]
    assert float(runs(conn)[0]["cost_usd"]) == pytest.approx((1000 * 0.4 + 200 * 2) / 1e6)

    s = Server("틀이 아닌 글", GOOD)                                               # 싼 모델의 답을 버렸을 때만 원래 모델이 한 번 더
    assert ask(conn, two, s, "버려질 것", simple=True)[1].text == "답" and [b["model"] for b in s.asked] == ["싼-모델", "원래-모델"]
    assert "분석 모델에 재요청" in conn.execute("SELECT why FROM agent_gate ORDER BY id DESC LIMIT 1").fetchone()["why"]


def test_an_outage_does_not_move_work_to_the_expensive_model(conn, two):
    s = Server(503)
    with pytest.raises(RuntimeError):
        ask(conn, two, s, simple=True)
    assert {b["model"] for b in s.asked} == {"싼-모델"}


@pytest.mark.parametrize(("codes", "tries"), [((529, 429, GOOD), 3), ((500, 500, 500, GOOD), 3), ((400, GOOD), 1), ((401, GOOD), 1)])
def test_only_busy_servers_are_asked_again(conn, ai, codes, tries):
    s = Server(*codes)
    if tries == 3 and len(codes) == 3:
        assert ask(conn, ai, s)[1].text == "답"
    else:
        with pytest.raises(RuntimeError):
            ask(conn, ai, s)
    assert len(s.asked) == tries and len(runs(conn)) == 1


def test_waits_as_long_as_the_server_says(conn, ai, monkeypatch):
    slept = []
    monkeypatch.setattr(llm, "WAITS", (2, 8))
    monkeypatch.setattr(llm.time, "sleep", slept.append)
    ask(conn, ai, Server(429, 429, GOOD, headers={"retry-after": "5"}))
    ask(conn, ai, Server(429, 503, GOOD, headers={"retry-after": "900"}), "다른 것")          # 아무리 길어도 30초
    ask(conn, ai, Server(503, 503, GOOD), "또 다른 것")
    assert slept == [5, 5, 30, 30, 2, 8]


def test_input_allowance_learns_from_what_was_used(conn, ai):
    ask(conn, ai, Server(GOOD, counted=1000, tokens=(1500, 10)))
    assert float(runs(conn)[0]["reserved_usd"]) == pytest.approx((1100 * 4 + 1000 * 20) / 1e6, abs=1e-6)
    ask(conn, ai, Server(GOOD, counted=1000, tokens=(9000, 10)), "둘")
    assert float(runs(conn)[1]["reserved_usd"]) == pytest.approx((1500 * 4 + 1000 * 20) / 1e6, abs=1e-6)
    ask(conn, ai, Server(GOOD), "셋")                                             # 배운 여유가 커도 두 배까지만
    assert float(runs(conn)[2]["reserved_usd"]) == pytest.approx((2000 * 4 + 1000 * 20) / 1e6, abs=1e-6)


def test_a_cheap_model_needs_its_price():
    base = {"dsn": "", "llm_model": "x", "llm_key": "k", "llm_price_in": 1.0, "llm_price_out": 1.0}
    with pytest.raises(ConfigError):
        Settings(**base, llm_low_model="y")
    with pytest.raises(ConfigError):
        Settings(dsn="", llm_low_model="y", llm_low_price_in=1.0, llm_low_price_out=1.0)
    assert Settings(**base, llm_low_model="y", llm_low_price_in=1.0, llm_low_price_out=1.0)


# ───────────── 한도 ─────────────
def spend(conn, kind, usd, day):
    """끝난 실행 하나를 바로 적는다"""
    return conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, day, reserved_usd) VALUES (%s,'분석','x',%s,%s) RETURNING id", (kind, day, usd)).fetchone()["id"]


def test_monthly_limits_and_the_spare(conn):
    conn.execute("UPDATE agent_budget SET usd_per_day = 100, usd_per_month = 10")
    conn.execute("UPDATE agent_share SET usd_per_day = NULL")
    d = [date(2027, 3, n) for n in range(1, 29)]
    spend(conn, "이유", 3.5, d[0])                                                # 몫을 다 썼다
    spend(conn, "이유", 0.6, d[1])                                                # 예비 1달러에서 0.6
    with pytest.raises(psycopg.errors.RaiseException, match="이번 달 이 기능에"):
        spend(conn, "이유", 0.5, d[2])
    with pytest.raises(psycopg.errors.RaiseException, match="이번 달 이 기능에"):
        spend(conn, "검증", 1.5, d[2])                                            # 남은 예비는 0.4뿐이다
    spend(conn, "검증", 1.4, d[2])
    spend(conn, "질문", 3.0, d[3])                                                # 남의 몫은 그대로 남아 있다
    spend(conn, "실험", 1.0, d[3])
    with pytest.raises(psycopg.errors.RaiseException, match="이번 달 쓸 수 있는"):
        spend(conn, "요약", 0.51, d[4])
    spend(conn, "요약", 0.5, d[4])
    spend(conn, "이유", 0.5, date(2027, 4, 1))                                    # 다음 달에는 다시 쓴다


def test_one_feature_cannot_use_the_whole_day(conn, ai):
    spend(conn, "이유", 0.9, conn.execute("SELECT (now() AT TIME ZONE 'Asia/Seoul')::date AS d").fetchone()["d"])
    with pytest.raises(llm.OverBudget, match="오늘 이 기능에"):
        ask(conn, ai, Server(GOOD), kind="이유", max_tokens=10_000)
    ask(conn, ai, Server(GOOD), kind="요약")
    assert [c for c, _ in gates(conn)] == ["한도", "호출"]


def test_a_zero_share_turns_the_feature_off(conn, ai):
    usage.limit(conn, "변동 원인", None, 0)                                       # 예비가 늘어도 끈 기능은 쓰지 못한다
    server = Server(GOOD)
    with pytest.raises(llm.OverBudget, match="꺼 두었습니다"):
        ask(conn, ai, server, kind="이유")
    assert not server.asked
    ask(conn, ai, Server(GOOD), kind="요약")
    assert [c for c, _ in gates(conn)] == ["한도", "호출"]


def test_limits_change_by_command(conn, capsys):
    assert usage.limit(conn, None, 1.5, 20) and usage.limit(conn, "변동 원인", None, 5) and usage.limit(conn, "요약", 0.2, None)
    assert conn.execute("SELECT usd_per_day::float8 AS d, usd_per_month::float8 AS m FROM agent_budget").fetchone() == {"d": 1.5, "m": 20.0}
    got = {r["kind"]: (r["m"], r["d"]) for r in conn.execute("SELECT kind, usd_per_month::float8 AS m, usd_per_day::float8 AS d FROM agent_share")}
    assert got["이유"][0] == 5 and got["요약"] == (0.5, 0.2) and "예비" in capsys.readouterr().out
    for bad in ((None, None, None), ("없는 기능", 1, None), (None, -1, None), (None, float("nan"), None)):
        with pytest.raises(ValueError):
            usage.limit(conn, *bad)


# ───────────── 부르기 전의 판단 ─────────────
T = datetime(2027, 1, 5, 11, 0, tzinfo=KST)


def news(text, minutes=-5, kind="뉴스", **body):
    return {"kind": kind, "text": text, "known_at": T + timedelta(minutes=minutes), "before": minutes <= 0, "body": body}


def test_leads_need_news_that_came_before_the_move():
    none = lambda f: None
    assert gate.leads([news("가상전자, 공급 계약 체결")], 0.05, none)[0] and not gate.leads([news("가상전자, 공급 계약 체결", 3)], 0.05, none)[0]
    for echo in ("[특징주] 가상전자 강세", "가상전자, 장중 52주 신고가", "코스피 마감 시황", "가상전자 주가 급등"):
        assert not gate.leads([news(echo)], 0.05, none)[0], echo
    assert not gate.leads([news("가상전자 공급 계약")], 0.05, lambda f: 4.5)[0]                # 이미 9할이 움직인 뒤에 나왔다
    assert gate.leads([news("가상전자 공급 계약")], 0.05, lambda f: -4.5)[0]                   # 반대로 움직이던 때에 나온 것은 남긴다
    peer = lambda r: news("같은 업종", 0, "종목", rest=r)
    assert "동반 변동" in gate.leads([peer(0.03), peer(0.04)], 0.05, none)[1]
    assert not gate.leads([peer(0.03), peer(-0.04), peer(0.01)], 0.05, none)[0]


def test_one_in_ten_is_sampled_by_name_alone():
    got = [gate.sampled(f"move:{i}") for i in range(4000)]
    assert 0.08 < sum(got) / 4000 < 0.12 and got == [gate.sampled(f"move:{i}") for i in range(4000)]


def test_only_near_copies_are_merged():
    a = news("가상전자, 4120억 원 규모 공급계약 체결", -9)
    got = events.merge([a, news("[속보] 가상전자 4120억원 규모 공급계약 체결", -7), news("가상전자, 4120억원 규모 공급계약 체결 정정", -6), news("가상전자, 5300억 원 규모 공급계약 체결", -5),
                        news("가상전자, 4120억 원 규모 공급계약 체결", 6), news("가상전자 신제품 발표회 개최", -4)], T)
    assert [(f["known_at"], f["body"].get("same_reports")) for f in got] == [(T + timedelta(minutes=m), n) for m, n in ((-9, 2), (-6, None), (-5, None), (6, None), (-4, None))]
    assert a["body"] == {}                                                        # 받은 자료는 고치지 않는다
    filing = news("유상증자결정", kind="공시")
    assert len(events.merge([filing, dict(filing)], T)) == 2


# ───────────── 현황 ─────────────
def test_usage_counts_only_this_month(conn, ai):
    now = datetime(2027, 3, 10, 12, 0, tzinfo=KST)
    for day, usd, status in ((date(2027, 2, 28), 0.5, "끝"), (date(2027, 3, 2), 0.3, "끝"), (date(2027, 3, 2), 0.1, "버림"), (date(2027, 3, 10), 0.4, "실행 중")):
        conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, day, reserved_usd, cost_usd, status, ended_at, tokens_in, tokens_out, detail) VALUES ('검증','분석','x',%s,0.4,%s,%s,%s,100,10,%s)",
                     (day, usd if status != "실행 중" else None, status, now if status != "실행 중" else None, Jsonb({"model": "가"})))
    who = conn.execute("SELECT max(id) AS i FROM agent_run").fetchone()["i"]
    for day, choice in ((date(2027, 2, 27), "규칙"), (date(2027, 3, 1), "규칙"), (date(2027, 3, 2), "변화 없음"), (date(2027, 3, 3), "재사용"), (date(2027, 3, 3), "한도")):
        conn.execute("INSERT INTO agent_gate (day, kind, about, choice, why, run_id) VALUES (%s,'검증','x',%s,'x',%s)", (day, choice, who if choice == "재사용" else None))
    d = usage.page(conn, now)
    k = next(x for x in d["kinds"] if x["kind"] == "검증")
    assert (k["usd"], k["calls"], k["dropped"], k["rule"], k["reused"], k["blocked"], k["tokens_in"]) == (0.8, 3, 1, 2, 1, 1, 300) and d["today"] == 0.4 and d["cap"]["spare"] == 1.0
    assert len(d["days"]) == 10 and d["days"][1]["usd"] == 0.4 and d["models"][0]["each"] == 0.8
    q = {x["name"]: x for x in d["quality"]}
    assert (q["버린 답"]["bad"], q["버린 답"]["n"], q["버린 답"]["ok"]) == (1, 2, False) and q["같은 질문 재구매"]["ok"] is None
    assert all(x["each"] is None for x in d["ideas"]) and [x["mean"] for x in d["moves"]["rows"]] == [None] * 3
    assert not next(x for x in d["kinds"] if x["kind"] == "질문")["built"]


def test_buying_the_same_answer_twice_shows_up(conn, ai):
    ask(conn, ai, Server(GOOD))
    old = runs(conn)[0]
    conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd, input_hash) VALUES ('요약','분석','v1',0.01,%s)", (old["input_hash"],))
    q = usage.page(conn, datetime.now(KST))["quality"][0]
    assert (q["bad"], q["n"], q["ok"]) == (1, 2, False)


# ───────────── AI가 없어도 도는 것 ─────────────
CALLS = {"brain/llm.py", "brain/agent.py", "brain/writer.py", "brain/why.py", "simulation/explain.py"}


def test_only_four_places_can_call_ai():
    """AI를 부르는 모듈이 늘면 이 목록과 docs/12의 표를 함께 고친다. 계산, 예측, 주문, 화면 자료를 만드는 코드는 AI를 모른다."""
    src = ROOT / "src" / "stockdash"
    found = {str(p.relative_to(src)) for p in src.rglob("*.py") if re.search(r"import anthropic|from \.+(?:brain)? import .*\bllm\b|from \.llm", p.read_text(encoding="utf-8"))}
    assert found == CALLS
    for p in (*(src / "model").glob("*.py"), src / "api.py", *(src / "trade").glob("*.py"), *(src / "screen").glob("*.py"), src / "brain" / "exam.py", src / "brain" / "usage.py", *(p for p in (src / "simulation").glob("*.py") if p.name not in ("explain.py", "runner.py", "store.py", "report.py", "view.py"))):
        assert p.exists() and not re.search(r"import .*\b(?:agent|writer|why|explain)\b", p.read_text(encoding="utf-8")), p.name
