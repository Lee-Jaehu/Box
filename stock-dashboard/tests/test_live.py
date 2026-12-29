"""종목 분석(S9)과 주요 변동 종목(S1)이 읽는 값. 나누기와 이유 찾기 자체는 test_moves.py와 test_why.py에서 본다."""

import json
from contextlib import contextmanager

import moving
import pytest
from fastapi.testclient import TestClient
from moving import DAY, A, B, C, at, quote

from stockdash import cal, health
from stockdash.api import create_app
from stockdash.brain import live, split

SYMBOLS = {A, B, C}


@pytest.fixture
def world(conn, settings, fake):
    base = moving.fill(conn, settings)
    fake.feeds.codes["FX@KRW"] = round(base["won"] * 1.01, 4)
    fake.moves = {"0001": 0.01, "1001": 0.005, "0013": 0.012}
    return base


def step(collector, world, hhmm, day=DAY, **moves):
    now = at(hhmm, day)
    c = collector(now.replace(tzinfo=None))
    quote(c.conn, now, world, **moves)
    split.Minute(c).step(cal.get(c.conn, day), now)


def asked(conn, when, status="실행 중"):
    done = status != "실행 중"
    return conn.execute("INSERT INTO agent_run (day, kind, tier, prompt_version, reserved_usd, status, started_at, ended_at, cost_usd) VALUES (%s, '이유', '분석', 'x', 0.5, %s, %s, %s, %s) RETURNING id",
                        (when.date(), status, when, when if done else None, 0.1 if done else None)).fetchone()["id"]


def tell(conn, verdict, *claims, hhmm="11:26", facts=(), unknown="", missing=()):
    """마지막으로 넘은 순간에 답을 적는다. facts는 (종류, 종목, 글, 알려진 시각)"""
    m = conn.execute("SELECT id FROM move ORDER BY id DESC LIMIT 1").fetchone()["id"]
    for n, (kind, symbol, text, known) in enumerate(facts, 1):
        conn.execute("INSERT INTO move_fact (move_id, no, kind, ref, symbol, text, url, place, known_at, before) SELECT %s, %s, %s, %s, %s, %s, 'https://dart.fss.or.kr/x', '전자공시', %s, %s <= at FROM move WHERE id = %s",
                     (m, n, kind, str(n), symbol, text, known, known, m))
    run = None if verdict in ("한도", "실패") else asked(conn, at(hhmm), "끝")
    e = conn.execute("INSERT INTO explanation (move_id, run_id, verdict, unknown, missing, at) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                     (m, run, verdict, unknown, list(missing), at(hhmm))).fetchone()["id"]
    for n, (text, role, nos) in enumerate(claims, 1):
        conn.execute("INSERT INTO claim (explanation_id, seq, text, role, nos, quote) VALUES (%s, %s, %s, %s, %s, '')", (e, n, text, role, nos))


def beat(conn, when):
    conn.execute("INSERT INTO app_meta VALUES ('why_alive', %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (when.isoformat(),))


def state(conn, now):
    return live.stock(conn, now, A)["moves"][0]["state"]


# ───────────── 한 종목 ─────────────
def test_stock_adds_up_and_carries_the_reason(conn, collector, world):
    step(collector, world, "11:24", a=0.012, b=0.01)
    step(collector, world, "11:25", a=0.09, b=0.01)
    tell(conn, "찾음", ("공급계약을 공시했어요", "이유", [1]), facts=[("공시", A, "단일판매ㆍ공급계약체결", at("11:21"))], unknown="이익률은 공시에 없어요")
    d = live.stock(conn, at("11:26"), A)
    v, m = d["last"], d["moves"][0]
    assert d["today"] and d["session"] and d["group"] == "반도체" and d["name"] == "가상전자" and not v["late"] and v["index"] == "코스피"
    assert v["total"] == pytest.approx(v["market"] + v["sector"] + sum(p["effect"] for p in v["parts"]) + v["rest"], abs=5e-6)
    assert [p["name"] for p in v["parts"]] == ["원·달러 환율"]
    assert [r[0] for r in d["line"]] == [144, 145] and d["line"][-1][1] - d["line"][-1][2] == pytest.approx(v["rest"], abs=5e-6)
    assert abs(m["z"]) > d["threshold"] and m["state"] == "찾음" and m["unknown"] == "이익률은 공시에 없어요"
    source = m["claims"][0]["sources"][0]
    assert source["own"] and source["before"] and source["known_at"] == at("11:21")
    assert live.stock(conn, at("11:28"), A)["last"]["late"] and not live.stock(conn, at("16:00"), A)["last"]["late"]


def test_minutes_that_cannot_be_divided_have_no_numbers(conn, collector, world, fake):
    step(collector, world, "11:24", a=0.012)
    fake.feeds.codes["FX@KRW"] = ""
    step(collector, world, "11:25", a=0.012)
    d = live.stock(conn, at("11:25"), A)
    assert d["last"]["why"] and d["last"]["rest"] is None and d["last"]["market"] is None and d["last"]["missing"] == []
    assert d["line"][-1][2] is None and d["line"][0][2] is not None
    row = next(r for r in live.movers(conn, at("11:25"))["rows"] if r["symbol"] == A)
    assert row["why"] == d["last"]["why"] and row["z"] is None and live.movers(conn, at("11:25"))["undivided"] >= 1


def test_every_state_of_the_search(conn, collector, world):
    conn.execute("UPDATE agent_share SET usd_per_day = NULL")
    step(collector, world, "11:25", a=0.09)
    assert state(conn, at("11:26")) == "꺼짐"
    beat(conn, at("11:25"))
    assert state(conn, at("11:26")) == "찾는 중" and state(conn, at("11:29")) == "꺼짐"          # 신호가 2분 넘게 끊기면 꺼진 것이다
    asked(conn, at("11:26"))
    assert state(conn, at("11:29")) == "찾는 중" and state(conn, at("11:40")) == "꺼짐"          # 묻는 동안에는 몇 분 기다린다
    assert live.cost(conn, DAY) == {"used": 0.5, "limit": 2.0, "month_used": 0.5, "month_limit": 10.0}
    for verdict in ("실패", "버림", "한도", "못 찾음"):
        tell(conn, verdict)
        assert state(conn, at("11:29")) == verdict                                              # 답이 여럿이면 마지막 것


def test_days_and_symbols(conn, collector, world):
    empty = live.stock(conn, at("11:25"), A)
    assert empty["day"] is None and empty["last"] is None and empty["moves"] == [] and "open" not in empty
    step(collector, world, "11:25", a=0.09)
    tomorrow = cal.next_open(conn, DAY)
    d = live.stock(conn, at("08:30", tomorrow), A)
    assert d["day"] == DAY and not d["today"] and d["moves"][0]["state"] == "꺼짐" and not d["last"]["late"]    # 개장 전에는 어제 것을 어제라고 적어 보인다
    assert live.movers(conn, at("08:30", tomorrow))["rows"] == []
    after = cal.next_open(conn, tomorrow)
    assert live.stock(conn, at("08:30", after), A)["day"] is None
    assert live.stock(conn, at("11:25"), "999999") is None


def test_news_list_skips_minor_filings_and_old_ones(conn, collector, world):
    step(collector, world, "11:25", a=0.09)
    before = cal.prev_open(conn, DAY)
    for no, name, when in (("1", "단일판매ㆍ공급계약체결", at("11:21")), ("2", "임원ㆍ주요주주특정증권등소유상황보고서", at("11:22")), ("3", "유상증자결정", at("10:00", before)), ("4", "무상증자결정", at("17:00", before))):
        conn.execute("INSERT INTO disclosure (rcept_no, symbol, corp_code, report_nm, rcept_dt, usable_from, received_at) VALUES (%s, %s, 'x', %s, %s, %s, %s)",
                     (no.zfill(14), A, name, when.date(), cal.next_open(conn, when.date()), when))
    got = live.stock(conn, at("11:26"), A)["news"]
    assert [n["text"] for n in got] == ["단일판매ㆍ공급계약체결", "무상증자결정"] and all(n["url"] and n["plain"] for n in got)


# ───────────── 여러 종목 ─────────────
def test_movers_put_today_first(conn, collector, world):
    step(collector, world, "11:00", a=0.09, b=0.02)
    tell(conn, "찾음", ("공급계약을 공시했어요", "이유", [1]), hhmm="11:02", facts=[("공시", A, "단일판매ㆍ공급계약체결", at("10:58"))])
    step(collector, world, "11:10", a=0.012, b=0.05)
    d = live.movers(conn, at("11:11"))
    assert d["rows"][0]["symbol"] == A and d["crossed"] == 1 and d["rows"][0]["move"]["text"] == "공급계약을 공시했어요"
    assert d["rows"][1]["move"] is None and not d["late"] and live.movers(conn, at("11:13"))["late"]
    conn.execute("DELETE FROM quote_now WHERE symbol = %s", (A,))
    c = collector(at("11:20").replace(tzinfo=None))
    quote(conn, at("11:20"), world, b=0.05)
    split.Minute(c).step(cal.get(conn, DAY), at("11:20"))
    assert A in [r["symbol"] for r in live.movers(conn, at("11:20"))["rows"]]                    # 더 지켜보지 않아도 오늘 크게 움직인 것은 남는다


# ───────────── API와 데이터 상태 ─────────────
def test_api_answers_and_never_tells_what_is_held(conn, collector, world, settings, tmp_path):
    @contextmanager
    def connect():
        yield conn
    step(collector, world, "11:25", a=0.09, b=0.01)
    conn.execute("INSERT INTO app_meta VALUES ('demo_now', %s)", (at("11:26").isoformat(),))
    client = TestClient(create_app(settings, connect, tmp_path), base_url="http://localhost")
    body = client.get(f"/api/brain/{A}").json()
    assert body["symbol"] == A and body["day"] == DAY.isoformat()
    assert conn.execute("SELECT count(*) AS n FROM quote_watch WHERE symbol = %s", (A,)).fetchone()["n"] == 1    # 보고 있는 종목은 1~2분 뒤부터 나눈다
    movers = client.get("/api/brain/movers").json()
    assert {r["symbol"] for r in movers["rows"]} <= SYMBOLS
    text = json.dumps([body, movers], ensure_ascii=False)
    assert not [w for w in ("held", "qty", "avg", "cost\": 1", "보유") if w in text]
    assert client.get("/api/brain/999999").status_code == 404 and client.get("/api/brain/x'--").status_code == 404
    assert client.post(f"/api/brain/{A}").status_code == 405


def test_sources_show_when_dividing_stops(conn, collector, world):
    def rows(hhmm, day=DAY):
        return {r["name"]: r for g in health.sources(conn, at(hhmm, day))["groups"] for r in g["rows"]}
    assert rows("11:00")["변동 요인 분해"]["state"] == "none" and rows("11:00")["AI 원인 분석"]["state"] == "none" and rows("11:00")["업종 지수"]["state"] == "ok"
    step(collector, world, "11:25", a=0.01)
    beat(conn, at("11:25"))
    assert rows("11:26")["변동 요인 분해"]["state"] == rows("11:26")["AI 원인 분석"]["state"] == "ok"
    late = rows("11:30")
    assert late["변동 요인 분해"]["state"] == late["AI 원인 분석"]["state"] == "late" and late["변동 요인 분해"]["fix"] == "stockdash watch"
    assert rows("16:00")["AI 원인 분석"]["state"] == "ok"                                           # 장이 끝나면 쉬는 것이 맞다
    assert rows("08:30", cal.next_open(conn, DAY))["업종 지수"]["state"] == "late"                  # 어제 저녁의 moves가 빠진 아침
