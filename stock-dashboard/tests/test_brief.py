"""아침 요약과 관심종목. 밤사이 값, 새 공시, 일정, 제한을 한 장으로 만들고 무엇을 빼는지 본다."""

import json
import smtplib
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import psycopg
import pytest
from fake import is_open
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.types.json import Jsonb

from stockdash import account, brief, cal, cli, db, filings, pins, us, views
from stockdash.api import create_app
from stockdash.config import KST, ROOT, load_hours
from stockdash.http import LimitReached

DAY = date(2026, 12, 29)               # 화요일. 뉴욕은 28일(월) 장이 끝났다
MINE, SMALL, PINNED, OTHER = "000010", "000020", "000030", "000040"
NAMES = {MINE: "가상전자", SMALL: "가상식품", PINNED: "가상조선", OTHER: "가상은행"}


def at(hhmm="06:40", day=DAY):
    return datetime.combine(day, time.fromisoformat(hhmm))


def filing(conn, symbol, title, day, n=1):
    no = f"{day:%Y%m%d}{n:06}"
    db.save_disclosures(conn, [{"rcept_no": no, "symbol": symbol, "corp_code": "00000001", "report_nm": title, "rcept_dt": day,
                                "usable_from": day + timedelta(days=1)}])
    return no


def body(conn, version=None, day=DAY):
    v = version or conn.execute("SELECT max(version) AS v FROM brief WHERE day = %s", (day,)).fetchone()["v"]
    rows = conn.execute("SELECT * FROM brief_line WHERE day = %s AND version = %s ORDER BY no", (day, v)).fetchall()
    return {p: [r for r in rows if r["part"] == p] for p in brief.PARTS}


def hold(conn, *rows, day=DAY):
    account.save_now(conn, {"holdings": [{"symbol": s, "name": NAMES[s], "qty": 1, "avg": 1, "cost": 1, "price": v, "value": v, "pnl": 0, "bought_today": 0}
                                         for s, v in rows], "total": 0, "stock": 0, "cash": 0, "cost": 0}, at("15:40", day - timedelta(days=1)).replace(tzinfo=KST))


@pytest.fixture
def ready(conn, settings, fake):
    """보유 둘(작은 것 먼저 적음), 관심 하나, 미국 하나가 있는 아침"""
    days = {d: is_open(d) for i in range(110) if (d := date(2026, 11, 2) + timedelta(i))}
    cal.save_days(conn, days, load_hours(settings.hours_file), "시험")
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO price_raw (source, trade_date, symbol, name, market, open, high, low, close, diff, volume, value, shares, revision, payload_hash) "
                        "VALUES ('DATA_GO_KR', '2026-12-28', %s, %s, 'KOSPI', 1, 1, 1, 1, 0, 1, %s, 1, 1, 'x')",
                        [(s, n, i) for i, (s, n) in enumerate([*NAMES.items(), *((f"1{i:04}0", f"다른{i}") for i in range(40))])])
    hold(conn, (SMALL, 100), (MINE, 900))
    pins.add(conn, PINNED, False)
    pins.add(conn, MINE, False)
    us.save(conn, {"rows": [{"symbol": "DEMOA", "name": "가상 DEMOA", "kind": "02", "qty": 1, "price": 100, "value": 100, "cost": 90, "rate": 1400, "cost_krw": 126000}]},
            at("06:20").replace(tzinfo=KST))
    us.save_bars(conn, "DEMOA", "NAS", [{"trade_date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1} for d, c in (
        (date(2026, 12, 24), 100), (date(2026, 12, 28), 103))], at("06:20").replace(tzinfo=KST))
    fake.feeds.today = DAY
    return fake


# ───────────── 한 장 만들기 ─────────────
def test_one_page_in_the_morning(conn, collector, ready):
    first = filing(conn, SMALL, "현금ㆍ현물배당결정", date(2026, 12, 28))
    second = filing(conn, MINE, "[기재정정]단일판매ㆍ공급계약체결", date(2026, 12, 28), 2)
    filing(conn, MINE, "임원ㆍ주요주주특정증권등소유상황보고서", date(2026, 12, 28), 3)
    filing(conn, OTHER, "유상증자결정", date(2026, 12, 28), 4)
    filing(conn, MINE, "유상증자결정", date(2026, 12, 24), 5)                      # 앞 거래일보다 먼저 나온 것
    assert brief.run(collector(at()))
    b = conn.execute("SELECT * FROM brief").fetchone()
    assert (b["day"], b["version"], b["since"], b["meta"]["minor"], b["meta"]["failed"], b["meta"]["dropped"]) == (DAY, 1, date(2026, 12, 28), 1, [], 0)
    assert [(w["symbol"], w["held"]) for w in b["meta"]["mine"]] == [(MINE, True), (SMALL, True), ("DEMOA", True), (PINNED, False)]   # 큰 보유부터, 겹치면 한 번
    got = body(conn)
    # 큰 보유 종목의 것부터. 내 목록에 없는 종목과 지분 보고는 없다
    assert [r["body"]["id"] for r in got["filing"]] == [second, first] and got["filing"][0]["url"].endswith(f"rcpNo={second}")
    assert got["filing"][0]["body"]["plain"] == "기존 공시 정정. 매출 대비 규모가 큰 공급 계약"
    assert got["schedule"] == got["care"] == got["relation"] == []

    m = {r["body"].get("id") or r["symbol"]: r for r in got["market"]}
    assert set(m) == {"USDKRW", "USDJPY", "SPX", "NASDAQ", "SOX", "VIX", "WTI", "COPPER", "GOLD", "US2Y", "US10Y", "US30Y", "US10Y_REAL", "DEMOA"}
    spx = m["SPX"]                                                                 # 가짜 값은 6900 + 날짜/100. 25일은 해외가 열린 날로 친다
    assert (spx["as_of"], spx["body"]["value"], spx["body"]["prev"], spx["body"]["prev_d"]) == (date(2026, 12, 28), 6900.28, 6900.25, "2026-12-25")
    assert spx["body"]["change"] == pytest.approx(6900.28 / 6900.25 - 1, abs=1e-8) and spx["text"] == "S&P500 6,900.28, 전 거래일과 동일"
    assert m["US10Y"]["text"] == "미국 10년물 금리 4.12%, 전 거래일과 동일" and m["US10Y"]["url"].endswith("month=202612")
    assert m["DEMOA"]["us"] and m["DEMOA"]["text"] == "가상 DEMOA 103.00달러, 전 거래일 대비 3.00% 상승" and m["DEMOA"]["url"] == "https://finance.yahoo.com/quote/DEMOA/history/"
    assert all(r["url"] and r["got_at"] and r["as_of"] and r["place"] for rows in got.values() for r in rows)


def test_second_version_only_when_something_changed(conn, collector, ready):
    assert brief.run(collector(at())) and brief.run(collector(at("08:20")))
    n = lambda: conn.execute("SELECT count(*) AS n FROM brief").fetchone()["n"]
    assert n() == 1
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, '2026-12-29 07:30+09', true, '{관리종목,거래정지}', '{}')", (SMALL,))
    assert brief.run(collector(at("08:20"))) and n() == 2
    care = body(conn)["care"][0]
    assert care["text"] == "가상식품: 거래 제한: 관리종목, 거래정지" and "tradinghaltissue" in care["url"]
    assert brief.run(collector(at("08:30")), again=True) and n() == 3
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE brief_line SET text = '고침'")


def test_next_day_shows_only_what_is_new(conn, collector, ready):
    old = filing(conn, MINE, "유상증자결정", date(2026, 12, 28))
    brief.run(collector(at()))
    late = filing(conn, MINE, "감자결정", DAY, 7)
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, '2026-12-29 07:30+09', true, '{투자경고}', '{}')", (MINE,))
    tomorrow = DAY + timedelta(days=1)
    ready.feeds.today = tomorrow
    brief.run(collector(at(day=tomorrow)))
    got = body(conn, day=tomorrow)
    assert [r["body"]["id"] for r in got["filing"]] == [late] and old != late
    assert [r["body"]["reasons"] for r in got["care"]] == [["투자경고"]] and "investattentwarnrisky" in got["care"][0]["url"]


def test_values_not_out_yet_are_named_without_numbers(conn, collector, ready):
    """06:40에는 미국 금리가 아직 없을 수 있다. 어제 값을 오늘 값처럼 적지 않는다."""
    ready.feeds.broken = {"treasury"}
    us.save_bars(conn, "DEMOA", "NAS", [{"trade_date": date(2026, 12, 24), "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}], at("06:20").replace(tzinfo=KST))
    assert not brief.run(collector(at()))
    b, got = conn.execute("SELECT * FROM brief").fetchone(), body(conn)
    assert b["meta"]["failed"] == ["해외 시장 값"] and [m["name"] for m in b["meta"]["missing"]] == [
        "미국 2년물 금리", "미국 10년물 금리", "미국 30년물 금리", "미국 10년물 실질금리", "가상 DEMOA"]
    assert not {r["body"].get("id") for r in got["market"]} & {"US2Y", "US10Y", "US30Y", "US10Y_REAL"}
    ready.feeds.broken = set()                                                     # 08:20에는 나왔다
    assert brief.run(collector(at("08:20"))) and "US10Y" in {r["body"].get("id") for r in body(conn, 2)["market"]}


def test_failed_collection_still_gives_a_page(conn, collector, ready, monkeypatch):
    c = collector(at())

    def spent(*_):
        raise LimitReached("하루 호출 수를 다 썼습니다")
    monkeypatch.setattr(type(c), "disclosures", spent)
    filing(conn, MINE, "감자결정", date(2026, 12, 28))
    assert not brief.run(c) and conn.execute("SELECT meta FROM brief").fetchone()["meta"]["failed"] == ["공시"]
    assert len(body(conn)["filing"]) == 1


def test_after_a_long_holiday_adds_up_the_days_we_missed(conn, settings, collector, ready):
    days = {date(2026, 12, 23): False, date(2026, 12, 24): False, date(2026, 12, 28): False}
    cal.save_days(conn, days, load_hours(settings.hours_file), "시험")
    ready.feeds.codes |= {"SPX": 1}                                                # 1.21 → 1.28처럼 크게 움직이게 한다
    brief.run(collector(at()))
    m = {r["body"].get("id"): r for r in body(conn)["market"]}
    # 국내 장은 22일에 21일(뉴욕)까지의 값을 봤고, 환율은 22일 값까지 봤다
    assert conn.execute("SELECT since FROM brief").fetchone()["since"] == date(2026, 12, 22)
    assert m["SPX"]["body"]["since"] == {"d": "2026-12-21", "base": 1.21, "change": pytest.approx(1.28 / 1.21 - 1, abs=1e-8)}
    assert m["SPX"]["text"] == "S&P500 1.28, 전 거래일 대비 2.40% 상승. 국내 휴장 기간 누적 5.79% 상승"
    assert m["USDKRW"]["body"]["since"]["d"] == "2026-12-22"


def test_no_page_on_holidays_and_a_missing_calendar_is_a_failure(conn, collector, ready):
    assert brief.run(collector(at(day=date(2026, 12, 25)))) and conn.execute("SELECT count(*) AS n FROM job_run").fetchone()["n"] == 0
    assert not brief.run(collector(at(day=date(2027, 6, 1))))
    assert "CalendarGap" in conn.execute("SELECT detail FROM job_run WHERE job = 'brief'").fetchone()["detail"]["error"]


def test_database_refuses_a_line_without_a_source(conn, collector, ready):
    brief.run(collector(at()))
    cols = "day, version, no, part, basis, as_of, got_at, url, place, text, body"
    row = {"day": DAY, "version": 1, "no": 99, "part": "care", "basis": "fact", "as_of": DAY, "got_at": at(), "url": "https://a.kr/1", "place": "곳", "text": "글", "body": Jsonb({})}
    put = lambda **kw: conn.execute(f"INSERT INTO brief_line ({cols}) VALUES ({', '.join(f'%({c})s' for c in cols.split(', '))})", row | kw)
    for bad in ({"url": None}, {"as_of": None}, {"got_at": None}, {"url": "#/factors/x"}, {"url": "javascript:alert(1)"}, {"place": ""}):
        with pytest.raises(psycopg.errors.IntegrityError):
            put(**bad)
    put(basis="est", url="#/factors/x")                                            # 우리가 계산한 것만 우리 화면을 댈 수 있다


# ───────────── 일정 ─────────────
def test_schedule_uses_the_last_correction_and_marks_guesses(conn, collector, ready):
    raw = {"sht_cd": MINE, "record_date": "20261230", "divi_pay_dt": "2027/01/20", "per_sto_divi_amt": "300", "stk_divi_rate": "0"}
    ready.schedules = {"dividend": [[raw, raw | {"sht_cd": OTHER}, raw | {"sht_cd": PINNED, "per_sto_divi_amt": "0", "divi_pay_dt": ""}]]}
    c = collector(at("13:30", date(2026, 12, 28)))
    assert c.schedules(date(2026, 12, 1), date(2027, 1, 20))["CASH_DIV"] == 3
    ready.schedules["dividend"][0][0] = raw | {"per_sto_divi_amt": "350"}
    assert c.schedules(date(2026, 12, 1), date(2027, 1, 20))["CASH_DIV"] == 1      # 정정된 것만 새 줄
    assert conn.execute("SELECT count(*) AS n FROM corp_schedule").fetchone()["n"] == 0   # 현금배당은 권리락이 아니다
    paper = filing(conn, MINE, "현금ㆍ현물배당결정", date(2026, 12, 15))
    db.save_schedules(conn, [{"symbol": SMALL, "kind": "RIGHTS", "ex_date": d, "payload": {"record_date": "20270104", "n": i}}
                             for i, d in enumerate((date(2026, 12, 29), date(2026, 12, 30)))])
    guess = filing(conn, PINNED, "연결재무제표기준영업(잠정)실적(공정공시)", date(2026, 1, 2))
    filing(conn, SMALL, "영업(잠정)실적(공정공시)", date(2026, 1, 2), 2)
    filing(conn, SMALL, "영업(잠정)실적(공정공시)", date(2026, 12, 22), 3)              # 올해 이미 냈다
    brief.run(collector(at()))
    rows = body(conn)["schedule"]
    assert [(r["body"]["d"], r["text"], r["basis"]) for r in rows] == [
        ("2026-12-29", "12월 29일 가상전자 현금배당 배당락, 주당 350원", "fact"),
        ("2026-12-29", "12월 29일 가상조선 현금배당 배당락, 금액 미정", "fact"),
        ("2026-12-30", "12월 30일 가상식품 유상증자 권리락", "fact"),
        (None, "가상조선 잠정실적, 전년 발표일 1월 2일. 올해 일정 미정", "est")]
    assert rows[0]["url"].endswith(paper) and "seibro" in rows[1]["url"] and rows[3]["url"].endswith(guess)
    meta = conn.execute("SELECT meta FROM brief").fetchone()["meta"]
    assert meta["until"] == "2027-01-06" and meta["closed"] == ["2026-12-31", "2027-01-01"]


@pytest.mark.parametrize(("title", "want"), [
    ("주요사항보고서(자기주식취득결정)", "회사가 자기주식 매입 결정"), ("자기주식처분결정", "자기주식 처분"), ("단일판매ㆍ공급계약해지", "계약 종료"),
    ("주요사항보고서(유무상증자결정)", "일부는 주주에게 무상 배정"), ("최대주주변경을수반하는주식담보제공계약체결", "최대주주가 바뀔 수 있는"), ("주식등의대량보유상황보고서(일반)", "5% 이상"),
    ("연결재무제표기준영업(잠정)실적(공정공시)", "확정 전"), ("[첨부정정]주요사항보고서(감자결정)", "기존 공시 정정. 주식 수 또는")])
def test_filing_names_in_plain_words(title, want):
    assert want in filings.explain(title)


def test_undone_or_unknown_filings_are_not_explained():
    assert filings.explain("주요사항보고서(유상증자결정) 철회") is None and filings.explain("처음 보는 공시") is None
    assert filings.explain("[기재정정]유상증자결정(철회)") == "기존 공시 정정"


# ───────────── AI 문장 ─────────────
class Server:
    """진짜 SDK에 붙이는 가짜 AI. answer는 보낸 자료를 받아 답을 만든다."""

    def __init__(self, answer=None, status=200):
        self.answer, self.status, self.asked = answer, status, []

    def api(self):
        anthropic, httpx2 = pytest.importorskip("anthropic"), pytest.importorskip("httpx2")

        def handle(req):
            sent = json.loads(req.content)
            if req.url.path.endswith("count_tokens"):
                return httpx2.Response(200, json={"input_tokens": 3000})
            self.asked.append(sent)
            if self.status != 200:
                return httpx2.Response(self.status, json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}})
            text = json.dumps(self.answer(json.loads(sent["messages"][0]["content"])), ensure_ascii=False)
            return httpx2.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": sent["model"], "stop_reason": "end_turn", "stop_sequence": None,
                                              "content": [{"type": "text", "text": text}], "usage": {"input_tokens": 3000, "output_tokens": 500}})
        return anthropic.Anthropic(api_key="sk-test-key", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle)))


@pytest.fixture
def ai(settings):
    return replace(settings, llm_key="sk-test-key", llm_model="시험용-모델", llm_price_in=3.0, llm_price_out=15.0)


def test_ai_never_learns_what_i_hold(conn, collector, ready, ai, monkeypatch):
    from stockdash.brain import llm
    filing(conn, MINE, "유상증자결정", date(2026, 12, 28))
    filing(conn, "100390", "현금ㆍ현물배당결정", date(2026, 12, 28), 2)
    ready.feeds.codes |= {"SPX": 1, "SOX": 5}
    ref = lambda sent, word: next(x["ref"] for x in sent["lines"] if word in x["text"])
    note = lambda sent, name: next(x for x in sent["stocks"] if x["name"] == name)

    def answer(sent):
        spx, sox, won = ref(sent, "S&P500"), ref(sent, "반도체"), ref(sent, "원·달러")
        good = {"text": "S&P500 2.40%, 미국 반도체 지수 0.57% 상승", "refs": [spx, sox]}
        mine, other = note(sent, "가상전자"), note(sent, "다른39")
        return {"market": [good, good | {"refs": []}, good | {"text": "S&P500 2.4% 상승"}, good | {"text": "S&P500 2.40% 하락"},
                           {"text": "금리 영향으로 S&P500 상승", "refs": [spx]}, {"text": "S&P500 추가 상승 전망", "refs": [spx]}, {"text": "원·달러 환율 보합", "refs": [won, "M99"]}],
                "stocks": [{"name": "가상전자", "text": "신주 발행으로 자금 조달 결정", "refs": [mine["filings"][0]["ref"]]},
                           {"name": "가상전자", "text": "배당 결정", "refs": [other["filings"][0]["ref"]]},     # 남의 공시를 댔다
                           {"name": "다른39", "text": "주주 배당 결정", "refs": [other["filings"][0]["ref"]]}]}
    s, c = Server(answer), collector(at())
    c.settings = ai
    monkeypatch.setattr(llm, "client", lambda _: s.api())
    assert brief.run(c)
    text = s.asked[0]["messages"][0]["content"]
    sent = json.loads(text)
    assert set(sent) == {"day", "lines", "stocks"} and len(sent["stocks"]) == 30 and {"가상전자", "가상식품", "가상조선"} < {x["name"] for x in sent["stocks"]}
    assert [set(x) for x in sent["stocks"]] == [{"name", "filings"}] * 30          # 보유인지, 얼마인지 적지 않는다
    assert "DEMOA" not in text and "보유" not in text and "관심" not in text and "000010" not in text
    got = brief.view(conn, at().replace(tzinfo=KST))["brief"]["note"]
    assert [m["text"] for m in got["market"]] == ["S&P500 2.40%, 미국 반도체 지수 0.57% 상승"]
    assert [(x["symbol"], x["text"]) for x in got["stocks"]] == [(MINE, "신주 발행으로 자금 조달 결정")]
    lines = {r["no"]: r["text"] for rows in body(conn).values() for r in rows}
    assert lines[got["market"][0]["nos"][0]].startswith("S&P500") and "유상증자" in lines[got["stocks"][0]["nos"][0]]
    brief.run(c)
    assert len(s.asked) == 1                                                       # 같은 판에는 다시 묻지 않는다


def test_order_and_numbers_do_not_show_my_sectors(conn, collector, ready):
    """바뀐 영향 관계는 내 업종의 것부터 저장한다. 그 순서와 빈 번호를 그대로 보내면 무엇을 갖고 있는지 알 수 있다."""
    from stockdash.brain import writer
    brief.run(collector(at()))
    for n, name in ((40, "나 관계"), (41, "가 관계")):                                # 저장한 순서는 나, 가
        conn.execute("INSERT INTO brief_line (day, version, no, part, basis, as_of, got_at, url, place, text, body) VALUES (%s,1,%s,'relation','est',%s,%s,'#/factors/x','영향 요소 시험',%s,%s)",
                     (DAY, n, DAY, at(), name, Jsonb({"id": name, "near": ["가상전자"] if n == 40 else []})))
    sent, known = writer.payload(conn, brief._latest(conn, DAY))
    assert [x["text"] for x in sent["lines"]][-2:] == ["가 관계", "나 관계"] and "가상전자" not in json.dumps(sent["lines"], ensure_ascii=False)
    refs = [x["ref"] for x in sent["lines"]]
    assert [int(r[1:]) for r in refs] == [*range(1, len(refs) + 1)] and {known[r]["no"] for r in refs[-2:]} == {40, 41}


def test_the_page_stays_when_ai_fails(conn, collector, ready, ai, monkeypatch):
    from stockdash.brain import llm
    s, c = Server(status=529), collector(at())
    c.settings = ai
    monkeypatch.setattr(llm, "client", lambda _: s.api())
    assert brief.run(c) and brief.run(c) and brief.run(c) and len(s.asked) == 2    # 두 번까지만
    b = brief.view(conn, at().replace(tzinfo=KST))["brief"]
    assert b["note"] is None and b["parts"][0]["lines"]


def test_order_sent_to_ai_does_not_follow_my_list(conn, collector, ready):
    import random

    from stockdash.brain import writer
    brief.run(collector(at()))
    b = brief._latest(conn, DAY)
    names = lambda seed: [x["name"] for x in writer.payload(conn, b, random.Random(seed))[0]["stocks"]]
    assert names(1) != names(2) and sorted(names(1)) == sorted(names(2))


# ───────────── 알림과 확인 ─────────────
def test_mail_says_only_that_it_is_ready(conn, collector, ready, monkeypatch):
    sent = []

    class Box:
        def __init__(self, *_, **__): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def login(self, *_): pass
        def send_message(self, m): sent.append(m)
    monkeypatch.setattr(smtplib, "SMTP_SSL", Box)
    c = collector(at())
    c.settings = replace(c.settings, mail_host="smtp.example.com", mail_user="me@example.com", mail_password="pw")
    filing(conn, MINE, "유상증자결정", date(2026, 12, 28))
    brief.run(c)
    brief.run(c, again=True)                                                       # 새 판이 나와도 알림은 하루 한 번
    assert len(sent) == 1 and sent[0]["Subject"] == "아침 요약 작성 완료"
    assert sent[0].get_content().strip() == "아침 요약이 작성됐습니다. 내용은 대시보드에서 확인하세요."


def test_verify_finds_wrong_numbers_and_forgives_later_corrections(conn, collector, ready, capsys):
    filing(conn, MINE, "유상증자결정", date(2026, 12, 28))
    brief.run(collector(at()))
    now = at("09:00").replace(tzinfo=KST)
    assert brief.verify(conn, now, 1) and "제때 1/1거래일, 원본과 다른 줄 0개, 링크 없는 줄 0개" in capsys.readouterr().out
    assert not brief.verify(conn, now, 2)                                          # 앞 거래일에는 만들지 않았다
    conn.execute("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash, received_at) VALUES ('SPX', '2026-12-28', 7000, 'S&P500', 'KIS', 2, 'y', now() + interval '1 second')")
    capsys.readouterr()
    assert brief.verify(conn, now, 1) and "뒤에 원본이 고쳐진 줄 1개" in capsys.readouterr().out
    r = conn.execute("SELECT * FROM brief_line WHERE body->>'id' = 'VIX'").fetchone()
    r["body"]["value"] += 1
    conn.execute("INSERT INTO brief_line (day, version, no, part, basis, as_of, got_at, url, place, text, body) VALUES (%s,1,98,'market','fact',%s,%s,%s,'곳','글',%s)",
                 (DAY, r["as_of"], r["got_at"], r["url"], Jsonb(r["body"])))
    assert not brief.verify(conn, now, 1) and "원본과 다른 줄 1개" in capsys.readouterr().out


def test_late_page_is_marked(conn, collector, ready):
    see = lambda t: brief.view(conn, at(t).replace(tzinfo=KST))
    assert not see("06:45")["late"] and see("06:50") == {"days": [], "late": True, "brief": None}
    brief.run(collector(at("07:10")))
    assert not see("07:20")["late"] and not brief.verify(conn, at("09:00").replace(tzinfo=KST), 1)      # 있지만 06:50을 넘겼다


def test_news_without_links_stays_out_of_the_page(conn, collector, ready):
    ready.feeds.news = [(datetime(2026, 12, 28, 9, 0), "가상전자 소식", [MINE]), (datetime(2026, 12, 28, 9, 1), "가상은행 소식", [OTHER]), (datetime(2026, 12, 29, 6, 50), "뒤에 나온 것", [MINE])]
    conn.execute("INSERT INTO news_title (srno, at, title, provider, source, symbols) VALUES ('old', '2026-12-27 10:00+09', '지난 것', '가', '가', %s)", ([MINE],))
    brief.run(collector(at()))
    assert "소식" not in json.dumps([r["text"] for rows in body(conn).values() for r in rows], ensure_ascii=False)
    assert [(n["title"], n["names"]) for n in brief.view(conn, at().replace(tzinfo=KST))["brief"]["news"]] == [("가상전자 소식", ["가상전자"])]


def test_command_prints_the_page(conn, collector, ready, capsys):
    brief.run(collector(at()))
    assert brief.show(conn, DAY) and not brief.show(conn, DAY + timedelta(days=1))
    out = capsys.readouterr().out
    assert "[해외 시장]" in out and "https://indexes.nasdaq.com/Index/Overview/SOX" in out and "[보유·관심종목 공시] 없음" in out
    assert "brief" in cli.EXPECTED and "brief" in views.WORK_NAMES


# ───────────── 관심종목 ─────────────
@contextmanager
def web(conn, settings, tmp_path):
    @contextmanager
    def connect():
        yield conn
    yield TestClient(create_app(settings, connect, tmp_path), base_url="http://localhost")


def test_pins_change_only_from_our_screen(conn, settings, ready, tmp_path):
    ok = {"X-Stockdash": "1"}
    with web(conn, settings, tmp_path) as c:
        assert [(p["symbol"], p["change"]) for p in c.get("/api/pins").json()] == [(MINE, 0), (PINNED, 0)]
        for head in ({}, {"X-Stockdash": "0"}):
            assert c.post("/api/pins", json={"symbol": SMALL}, headers=head).status_code == 403
            assert c.delete(f"/api/pins?symbol={MINE}", headers=head).status_code == 403
        assert c.options("/api/pins", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}).status_code == 405   # 다른 사이트에 허락하지 않는다
        assert [p["symbol"] for p in c.post("/api/pins", json={"symbol": PINNED}, headers=ok).json()] == [PINNED, MINE]    # 다시 넣으면 맨 앞으로
        assert c.post("/api/pins", json={"symbol": "DEMOA", "us": True}, headers=ok).json()[0] == {"symbol": "DEMOA", "name": "가상 DEMOA", "us": True, "change": None}
        assert [c.post("/api/pins", json=j, headers=ok).status_code for j in ({"symbol": "999999"}, {"symbol": "'; --"}, {"symbol": "TSLA", "us": True}, {})] == [404, 404, 404, 422]
        assert [p["symbol"] for p in c.delete("/api/pins?symbol=DEMOA&us=true", headers=ok).json()] == [PINNED, MINE]
        for i in range(28):
            assert c.post("/api/pins", json={"symbol": f"1{i:04}0"}, headers=ok).status_code == 200
        full = c.post("/api/pins", json={"symbol": SMALL}, headers=ok)
        assert full.status_code == 409 and "30개" in full.json()["detail"] and len(c.get("/api/pins").json()) == 30
        assert c.post("/api/pins", json={"symbol": MINE}, headers=ok).json()[0]["symbol"] == MINE                          # 이미 있는 것은 옮길 수 있다
    assert len(brief.mine(conn)) == 30


def test_web_account_can_write_only_pins_and_screens(conn, settings, ready, tmp_path):
    """deploy/web_role.sql 그대로 만든 계정으로 모든 화면이 열리고, 관심종목과 조건 검색의 기록, 모의투자와 시뮬레이션의 요청 말고는 쓰지 못한다."""
    schema = conn.execute("SELECT current_schema() AS s").fetchone()["s"]
    role = f"{schema}_web"
    script = (ROOT / "deploy" / "web_role.sql").read_text(encoding="utf-8")
    conn.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    try:
        conn.execute(script.replace("SCHEMA public", f"SCHEMA {schema}").replace("stockdash_web", role))
        conn.execute("CREATE TABLE later (x int)")                                 # 새 버전이 더한 표
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        conn.execute("SELECT * FROM later")
        with web(conn, settings, tmp_path) as c:
            paths = [r.path for r in c.app.routes if r.path.startswith("/api/") and "GET" in r.methods]
            asks = {"/api/factors/one": "?id=x", "/api/us/chart": "?symbol=DEMOA"}
            got = {p: c.get(p.replace("{symbol}", MINE).replace("{run}", "1") + asks.get(p, "")).status_code for p in paths}
            assert len(got) > 15 and {p for p, s in got.items() if s != 200} == {"/api/factors/one", "/api/sim/runs/{run}", "/api/sim/runs/{run}/symbols/{symbol}"}  # 시험한 적이 없는 가설과 실험이라 404
            assert c.post("/api/pins", json={"symbol": SMALL}, headers={"X-Stockdash": "1"}).status_code == 200
            assert c.delete(f"/api/pins?symbol={SMALL}", headers={"X-Stockdash": "1"}).status_code == 200
        adds = {"INSERT INTO screen_test", "INSERT INTO screen_saved", "INSERT INTO paper_ask", "INSERT INTO sim_ask"}      # 더할 수만 있고 지우거나 성적을 고칠 수 없다. 요청의 권한은 test_paper와 test_simulation이 따로 본다
        writes = [f"{verb} {t['tablename']}{rest}" for t in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s", (schema,)).fetchall()
                  if t["tablename"] not in ("pin", "quote_watch") for verb, rest in (("INSERT INTO", " DEFAULT VALUES"), ("DELETE FROM", "")) if f"{verb} {t['tablename']}" not in adds]
        writes += ["UPDATE screen_saved SET seal_p = 0", "UPDATE screen_saved SET conds = '[]'", "UPDATE screen_test SET p = 0"]
        assert len(writes) > 80
        for q in writes:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(q)
        conn.execute("UPDATE screen_saved SET name = 'x', hidden = true")
    finally:
        conn.execute("RESET ROLE")
        conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
