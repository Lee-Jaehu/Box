"""2단계 화면 자료: 잔고, 현재가, 수익률, 용어 판정, API."""

import dataclasses
import json
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import pandas as pd
import psycopg
import pytest
from fake import ACCOUNT, KEYS, is_open
from fastapi.testclient import TestClient
from test_words import bad as talky
from test_words import words

from stockdash import account, cal, cli, db, demo, doctor, health, views
from stockdash.api import create_app
from stockdash.config import KST, ROOT, load_hours
from stockdash.costs import load_costs
from stockdash.http import ApiError
from stockdash.jobs import Collector, breadth_of
from stockdash.kis import Kis
from stockdash.watch import Watcher, save_quotes

COSTS = load_costs(ROOT / "config" / "costs.toml")
D = date(2026, 12, 23)  # 수요일


def at(hhmm, day=D):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=KST)


@pytest.fixture
def mine(settings):
    return dataclasses.replace(settings, kis_account=ACCOUNT)


@pytest.fixture
def days(conn):
    """2026-09-01부터 두 달 뒤까지의 달력. 지난 거래일을 돌려준다."""
    every = [date(2026, 9, 1) + timedelta(i) for i in range(150)]
    cal.save_days(conn, {d: is_open(d) for d in every}, load_hours(ROOT / "config" / "market_hours.toml"), "시험")
    return [d for d in every if is_open(d) and d < D]


def fill(conn, days, closes, symbol="000010", name="가상", volume=100, diffs=None):
    diffs = diffs or {}
    rows, prev = [], closes[0]
    for i, (d, c) in enumerate(zip(days[-len(closes):], closes, strict=True)):
        v = volume[i] if isinstance(volume, list) else volume
        rows.append({"source": "DATA_GO_KR", "trade_date": d, "symbol": symbol, "name": name, "market": "KOSPI", "open": c,
                     "high": c, "low": c, "close": c, "diff": diffs.get(i, c - prev), "volume": v, "value": v * c,
                     "shares": 1, "ex_code": None})
        prev = c
    db.save_prices(conn, rows)


def index(conn, days, closes):
    db.save_index(conn, [{"source": "KIS", "trade_date": d, "index_code": "KOSPI", "open": c, "close": c}
                         for d, c in zip(days[-len(closes):], closes, strict=True)])


def quote(conn, price, base, day=D, symbol="000010", volume=10):
    conn.execute("INSERT INTO quote_now VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (symbol) DO UPDATE SET "
                 "price = EXCLUDED.price, base = EXCLUDED.base, trade_date = EXCLUDED.trade_date, volume = EXCLUDED.volume",
                 (symbol, day, at("10:00", day), price, base, base, max(price, base), min(price, base), volume, 0))


def snapshot(holdings=(), cash=1_000_000, buy=0, sell=0):
    rows = [{"symbol": s, "name": "가상", "qty": q, "avg": a, "cost": q * a, "price": p, "value": q * p,
             "pnl": q * (p - a), "bought_today": b} for s, q, a, p, b in holdings]
    stock = sum(r["value"] for r in rows)
    return {"holdings": rows, "total": stock + cash, "stock": stock, "cash": cash, "cost": sum(r["cost"] for r in rows),
            "buy_amt": buy, "sell_amt": sell, "cost_amt": 0}


# ───────────── 비용 ─────────────
def test_costs_by_hand():
    # 100주를 만 원에 사서 만 원에 판다: 살 때 140, 팔 때 140, 세금 2,000, 미끄러짐 1,000
    assert COSTS.net(100, 1_000_000, 10_000, "ST") == pytest.approx(-(140 + 140 + 2000 + 1000), abs=1)
    assert COSTS.net(100, 1_000_000, 10_000, "EF") == pytest.approx(-(140 + 140 + 1000), abs=1)
    p = COSTS.even_price(100, 1_000_000, "ST")
    assert COSTS.net(100, 1_000_000, p, "ST") == pytest.approx(0, abs=0.01) and p > 10_000


# ───────────── 잔고 ─────────────
def test_balance_reads_every_page_and_hides_the_account(fake, mine, http_kw):
    for i in range(5):
        fake.hold(f"{i:05}0", 10, 1000, 1100)
    fake.hold("999990", 0, 0, 500)  # 오늘 다 판 종목
    raw = Kis(mine, **http_kw).balance()
    assert raw["pages"] == 3 and len(raw["holdings"]) == 6
    assert ACCOUNT[:8] not in str(raw)
    a = account.parse(raw)
    assert len(a["holdings"]) == 5 and a["total"] == 5 * 11_000 + 1_000_000
    assert [c["diff"] for c in account.check(a)] == [0, 0, 0]


def test_balance_with_missing_or_wrong_numbers(fake, mine, http_kw):
    fake.hold("000010", 10, 1000, 1100)
    raw = Kis(mine, **http_kw).balance()
    raw["summary"]["scts_evlu_amt"] = "11001"
    assert {c["item"]: c["diff"] for c in account.check(account.parse(raw))} == {
        "주식 평가 합계": -1, "매입 합계": 0, "주식 + 현금": 1}
    raw["summary"]["tot_evlu_amt"] = ""
    with pytest.raises(ApiError, match="tot_evlu_amt"):
        account.parse(raw)


def test_quotes_ask_in_groups_and_skip_unknown(fake, mine, http_kw):
    fake.quotes = {f"{i:05}0": (1100, 1000) for i in range(35)}
    got = Kis(mine, **http_kw).quotes([*fake.quotes, "999990"])
    assert len(got) == 35 and got[0]["base"] == 1000
    assert sum("multprice" in r.url.path for r in fake.log) == 2


# ───────────── 수익률 ─────────────
def test_deposit_is_not_profit(conn, days):
    a, b, c = days[-3:]
    index(conn, days, [100.0, 101.0, 102.01])
    account.save_day(conn, a, snapshot(cash=1_000_000), at("15:41", a))
    account.save_day(conn, b, snapshot(cash=2_000_000), at("15:41", b))  # 100만 원 입금
    account.save_day(conn, c, snapshot([("000010", 100, 10_000, 10_200, 100)], cash=1_000_000, buy=1_000_000), at("15:41", c))
    p = views.performance(conn)
    assert p["unexplained"] == [{"d": b.isoformat(), "amount": 1_000_000}] and p["cum"] is None
    account.add_flow(conn, b, "DEPOSIT", 1_000_000, "")
    p = views.performance(conn)
    assert p["unexplained"] == [] and p["seed"] == 2_000_000
    assert p["cum"] == pytest.approx(0.01) and p["kospi"] == pytest.approx(0.0201)


def test_dividend_is_profit_and_withdrawal_is_not_loss(conn, days):
    a, b, c = days[-3:]
    account.save_day(conn, a, snapshot(cash=1_000_000), at("15:41", a))
    account.save_day(conn, b, snapshot(cash=1_010_000), at("15:41", b))
    account.save_day(conn, c, snapshot(cash=505_000), at("15:41", c))
    account.add_flow(conn, b, "DIVIDEND", 10_000, "")
    account.add_flow(conn, c, "WITHDRAW", 505_000, "")
    assert views.performance(conn)["cum"] == pytest.approx(0.01)


def test_weekly_splits_by_week():
    rows = [{"date": d, "ret": 0.01, "kospi": 0.0} for d in (D - timedelta(5), D - timedelta(2), D - timedelta(1), D)]
    w = account.weekly(rows)
    assert len(w) == 1 and w[0]["mine"] == pytest.approx(1.01 ** 3 - 1)  # 첫날은 견줄 어제가 없다


# ───────────── 장중 수집 ─────────────
@pytest.fixture
def watcher(conn, mine, http_kw, days, fake):
    fake.hold("000010", 10, 1000, 1100)
    fake.quotes = {"000010": (1100, 1000), "000020": (500, 510), "000030": (1, 1)}

    def make(hhmm, day=D):
        return Watcher(Collector(conn, mine, now=lambda: at(hhmm, day), http_kw=http_kw))
    return make


def test_watch_through_a_day(conn, watcher):
    def quoted():
        return [r["symbol"] for r in conn.execute("SELECT symbol FROM quote_now ORDER BY 1")]
    assert watcher("07:00").tick() == "첫 잔고"
    assert watcher("07:01").tick() == "쉼"
    assert watcher("08:55").tick() == "장중" and quoted() == []  # 개장 전에는 어제 값이 오므로 저장하지 않는다
    conn.execute("INSERT INTO quote_watch VALUES ('000020', %s), ('000030', %s)", (at("09:59"), at("09:50")))
    assert watcher("10:00").tick() == "장중" and quoted() == ["000010", "000020"]
    assert watcher("15:45").tick() == "마감" and watcher("15:46").tick() == "쉼"
    assert conn.execute("SELECT total FROM account_daily").fetchall() == [{"total": 1_011_000}]
    assert conn.execute("SELECT count(*) AS n FROM recon_result").fetchone()["n"] == 3
    assert watcher("10:00", date(2026, 12, 25)).tick() == "쉼"


def test_watch_slows_down_and_alerts_once(conn, watcher, fake, monkeypatch):
    w = watcher("10:00")

    def broken():
        raise ApiError("X", f"계좌 {ACCOUNT} 오류")
    monkeypatch.setattr(w.c.kis, "balance", broken)
    assert [w.step() for _ in range(8)] == [10, 20, 40, 80, 160, 300, 300, 300]
    alerts = conn.execute("SELECT * FROM alert_log").fetchall()
    assert len(alerts) == 1 and ACCOUNT[:8] not in str(alerts)
    monkeypatch.undo()
    assert w.step() == 10 and w.failures == 0


# ───────────── 보유 종목 ─────────────
def held(conn, *rows, **kw):
    account.save_now(conn, snapshot(rows, **kw), at("10:00"))
    return views.holdings(conn, COSTS)


def test_change_of_today(conn, days):
    fill(conn, days, [1000] * 25)
    quote(conn, 1100, 1000)
    a = held(conn, ("000010", 10, 900, 1100, 0))
    assert a["today"] == 1000 and a["rows"][0]["diff"] == 100
    assert a["rows"][0]["bars"][-1]["live"] and len(a["rows"][0]["bars"]) == 21
    # 오늘 산 종목은 산 값부터 센다
    assert held(conn, ("000010", 10, 1050, 1100, 10))["today"] == 500


def test_base_price_on_ex_date_is_not_yesterdays_close(conn, days):
    fill(conn, days, [1000] * 25)
    quote(conn, 210, 200)  # 1:5 분할한 날. 어제 종가 1,000원과 견주면 -79%가 된다
    r = held(conn, ("000010", 50, 180, 210, 0))["rows"][0]
    assert r["change"] == pytest.approx(0.05) and "plunge" not in r["labels"]
    assert r["bars"][0]["c"] == 200


def test_labels_of_holdings(conn, days):
    fill(conn, days, [1000] * 25)
    quote(conn, 1000, 1000)
    assert held(conn, ("000010", 10, 900, 1000, 0))["rows"][0]["labels"] == ["win"]
    r = held(conn, ("000010", 10, 1000, 1000, 0))["rows"][0]
    assert r["labels"] == ["stuck"] and r["pnl"] == 0 and r["net"] < 0 and r["floor"] == "1천 층"  # 비용만큼 손실
    quote(conn, 1100, 1000)
    assert held(conn, ("000010", 10, 1050, 1100, 0))["rows"][0]["labels"] == ["win", "rescue", "surge"]
    assert held(conn, ("000010", 10, 1050, 1100, 10))["rows"][0]["labels"] == ["win", "surge"]  # 오늘 샀으면 구조대가 아니다
    quote(conn, 900, 1000)
    assert held(conn, ("000010", 10, 1050, 900, 0))["rows"][0]["labels"] == ["stuck", "plunge"]


@pytest.mark.parametrize("price,want", [(500, "500원 층"), (8430, "8천 층"), (23_950, "2만 3천 층"), (100_000, "10만 층")])
def test_floor(price, want):
    assert views.floor_text(price) == want


def test_holding_without_prices(conn, days):
    fill(conn, days, [1000] * 25)
    a = held(conn, ("069500", 10, 900, 1000, 0))  # ETF는 일봉을 모으지 않는다
    assert a["rows"][0]["bars"] == [] and a["rows"][0]["today"] is None and a["today"] is None


# ───────────── 종목 ─────────────
def test_chart_labels_use_closes_only(conn, days):
    fill(conn, days, [1000] * 60 + [1000 + 10 * i for i in range(1, 11)], volume=[100] * 69 + [200])
    c = views.chart(conn, "000010", 20, at("10:00"))
    assert len(c["bars"]) == 20 and "up" in c["labels"] and c["bars"][-1]["burst"] and c["bursts20"] == 1
    assert c["ret20"] == pytest.approx(0.1) and c["kospi20"] is None
    quote(conn, 500, 1100)
    live = views.chart(conn, "000010", 20, at("10:00"))
    assert len(live["bars"]) == 21 and live["bars"][-1] | {"ma20": None} == live["bars"][-1]
    assert [x for x in live["labels"] if x != "plunge"] == c["labels"] and live["ma20"] == c["ma20"]


def test_cross_is_marked_once(conn, days):
    fill(conn, days, [1100 - i for i in range(65)] + [1300] * 8)
    c = views.chart(conn, "000010", 60, at("10:00"))
    assert [x["term"] for x in c["crosses"]] == ["golden"]
    day = c["crosses"][0]["d"]
    i = next(i for i, b in enumerate(c["bars"]) if b["d"] == day)
    assert c["bars"][i - 1]["ma20"] < c["bars"][i - 1]["ma60"] and c["bars"][i]["ma20"] > c["bars"][i]["ma60"]


def test_live_bar_needs_the_previous_close(conn, days):
    fill(conn, days[:-1], [1000] * 25)  # 어제 시세가 아직 없다
    quote(conn, 210, 200)
    c = views.chart(conn, "000010", 20, at("10:00"))
    assert not any(b["live"] for b in c["bars"]) and c["bars"][-1]["c"] == 1000 and c["price"]["price"] == 210


def test_events_leave_out_insider_filings(conn, days):
    fill(conn, days, [1000] * 25)
    d = days[-3]
    db.save_disclosures(conn, [
        {"rcept_no": f"2026121800000{i}", "symbol": "000010", "corp_code": "1", "report_nm": t, "rcept_dt": d,
         "usable_from": days[-2]} for i, t in enumerate(["분기보고서", "임원ㆍ주요주주특정증권등소유상황보고서"])])
    e = views.chart(conn, "000010", 20, at("10:00"))["events"]
    assert [x["text"] for x in e] == ["분기보고서"] and e[0]["url"].endswith("20261218000000")


def test_search_escapes_and_aliases(conn, days):
    row = {"isin": "", "market": "KOSPI", "group_code": "ST", "is_spac": False, "is_preferred": False, "is_halted": False,
           "is_delisting": False, "is_managed": False, "warn_code": "00", "overheat_code": "0", "listed_on": D, "sector": None}
    db.save_master(conn, D, [{**row, "symbol": s, "name": n} for s, n in
                             (("005930", "삼성전자"), ("005935", "삼성전자우"), ("000010", "100%가상"))])
    assert next(r["symbol"] for r in views.search(conn, "삼전")) == "005930"
    assert [r["symbol"] for r in views.search(conn, "%")] == ["000010"]
    assert views.search(conn, "없는종목") == [] and views.search(conn, "") == []


# ───────────── 시장 ─────────────
@pytest.mark.parametrize("closes,above,mood", [
    ([1000 + i for i in range(70)], 70, "bull"), ([1000 + i for i in range(70)], 50, "flat"),
    ([1100 - i for i in range(70)], 30, "bear"), ([1000 + i for i in range(70)], None, None)])
def test_mood(conn, days, closes, above, mood):
    index(conn, days, [float(c) for c in closes])
    if above is not None:
        db.save_breadth(conn, days[-1], {"universe": 100, "above20": above, "surge": 1, "plunge": 2})
    assert views.market(conn)["mood"] == mood


def test_breadth_counts_exactly_ten_percent(conn, days, monkeypatch):
    for s, last in (("000010", 1100), ("000020", 900), ("000030", 1099)):
        fill(conn, days, [1000] * 24 + [last], symbol=s)
    monkeypatch.setattr("stockdash.universe.select", lambda conn, day: pd.DataFrame(
        {"symbol": ["000010", "000020", "000030"], "eligible": True}))
    assert breadth_of(conn, days[-1], days) == {"universe": 3, "above20": 2, "surge": 1, "plunge": 1}


# ───────────── 확인할 것 ─────────────
def titles(conn, hhmm="10:00"):
    return [t["title"] for t in views.state(conn, at(hhmm), False)["todo"]]


def test_todo_lists_real_problems_only(conn, days):
    fill(conn, days, [1000] * 25)
    account.save_now(conn, snapshot([("000010", 1, 900, 1000, 0)]), at("10:00"))
    assert titles(conn) == []
    assert titles(conn, "10:02") == ["국내 잔고 수신 중단"] and titles(conn, "20:00") == []
    conn.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES ('000010', %s, true, %s, '{}')",
                 (at("08:00"), ["거래정지"]))
    conn.execute("INSERT INTO job_run (job, run_date, status, detail) VALUES ('index', %s, 'FAILED', %s)",
                 (D, psycopg.types.json.Jsonb({"error": "응답 없음"})))
    assert titles(conn) == ["가상 거래 제한", "지수 수신 실패"]
    conn.execute("INSERT INTO job_run (job, run_date, status) VALUES ('index', %s, 'OK')", (D,))
    assert titles(conn) == ["가상 거래 제한"]


def test_todo_when_empty_and_when_late(conn, days):
    assert titles(conn) == ["국내 잔고 미수신", "저장된 시세 없음"]
    fill(conn, days[:-3], [1000] * 25)
    assert "시세 지연" in titles(conn)


# ───────────── 데이터 상태 ─────────────
QUOTE = {"symbol": "000010", "price": 1010, "base": 1000, "open": 1000, "high": 1010, "low": 1000, "volume": 1, "value": 1010}


def sources(conn, hhmm="10:00"):
    d = health.sources(conn, at(hhmm))
    return d, {r["name"]: r for g in d["groups"] for r in g["rows"]}


def test_sources_when_empty(conn):
    """달력조차 없어도 화면은 뜨고, 없는 자료를 정상이라고 하지 않는다"""
    d, rows = sources(conn)
    assert {r["state"] for r in rows.values()} == {"none"} and d["late"] == 0
    assert {r["name"] for r in rows.values() if not r["fix"]} == {"5거래일 예측", "예측 재계산"}   # 모델이 합격해야 생긴다
    assert rows.keys() >= {"잔고", "공식 시세", "거래일 달력", "5거래일 예측", "증권사 앱 평가액"} and "미국 주식 잔고" not in rows


def test_sources_tell_what_is_late(conn, days):
    fill(conn, days, [1000] * 25)
    account.save_now(conn, snapshot([("000010", 1, 900, 1000, 0)]), at("10:00"))
    d, rows = sources(conn)
    assert rows["잔고"]["state"] == rows["공식 시세"]["state"] == rows["거래일 달력"]["state"] == "ok" and d["late"] == 0
    assert rows["현재가"]["state"] == "none"                                 # 보유 종목이 있는데 가격이 없다
    account.save_now(conn, snapshot([("000010", 1, 900, 1000, 0), ("000020", 1, 900, 1000, 0)]), at("10:00"))
    save_quotes(conn, [QUOTE], D, at("10:00"))
    assert sources(conn)[1]["현재가"]["text"] == "1종목 가격 없음"      # 하나라도 빠지면 정상이 아니다
    save_quotes(conn, [QUOTE | {"symbol": "000020"}], D, at("10:00"))
    assert sources(conn)[1]["현재가"]["state"] == "ok"
    d, rows = sources(conn, "10:02")
    assert rows["잔고"]["state"] == rows["현재가"]["state"] == "late" and rows["잔고"]["fix"] == "stockdash watch" and d["late"] == 2
    assert sources(conn, "20:00")[1]["잔고"]["state"] == "ok"                # 장이 끝나면 마지막 값이 맞는 값이다
    later = {r["name"]: r["state"] for g in health.sources(conn, at("10:00", days[-1] + timedelta(9)))["groups"] for r in g["rows"]}
    assert later["공식 시세"] == later["당일 시세"] == "late"


def test_sources_compare_with_the_broker(conn, days):
    assert sources(conn)[1]["증권사 앱 평가액"]["state"] == "none"
    for mine, broker, state, text in ((1000, 1000, "ok", "일치"), (1000, 1003, "bad", "3원 차이")):
        conn.execute("INSERT INTO recon_result (item, mine, broker) VALUES ('증권사 앱 총평가금액', %s, %s)", (mine, broker))
        got = sources(conn)[1]["증권사 앱 평가액"]
        assert (got["state"], got["text"]) == (state, text)
    for status, detail, state in (("FAILED", {"not_ready": True, "error": "아직"}, "none"), ("OK", {"both": 5, "diff": []}, "ok"),
                                  ("FAILED", {"not_ready": False, "error": "종가가 다른 종목 1개"}, "bad")):
        conn.execute("INSERT INTO job_run (job, run_date, status, detail) VALUES ('compare', %s, %s, %s)",
                     (days[-1], status, psycopg.types.json.Jsonb(detail)))
        assert sources(conn)[1]["종가 비교"]["state"] == state, detail


def test_state_shows_account_and_prices_apart(conn, days):
    """잔고가 정상이어도 종가는 밀릴 수 있다"""
    fill(conn, days[:-3], [1000] * 25)
    account.save_now(conn, snapshot([("000010", 1, 900, 1000, 0)]), at("10:00"))
    s = views.state(conn, at("10:00"), False)
    assert not s["stale"] and s["prices"]["late"] and s["prices"]["day"] == days[-4]


def test_pins_show_the_newer_of_quote_and_close(conn, days):
    """장이 끝나 새 종가가 들어오면 전날 가격이 아니라 종가의 등락률을 보인다"""
    fill(conn, days, [1000] * 24 + [1100])
    assert views.changes(conn, ["000010", "999999"]) == {"000010": 0.1}
    save_quotes(conn, [QUOTE], days[-2], at("10:00"))
    assert views.changes(conn, ["000010"]) == {"000010": 0.1}
    save_quotes(conn, [QUOTE], D, at("10:00"))
    assert views.changes(conn, ["000010"]) == {"000010": 0.01}


def test_old_quote_is_marked_only_while_open(conn, days):
    fill(conn, days, [1000] * 25)
    save_quotes(conn, [QUOTE], D, at("10:00"))
    assert [views.chart(conn, "000010", 20, at(t))["quote_late"] for t in ("10:00", "10:01", "10:02", "20:00")] == [False, False, True, False]


# ───────────── API와 명령 ─────────────
@pytest.fixture
def client(conn, settings, tmp_path):
    @contextmanager
    def connect():
        yield conn
    return TestClient(create_app(settings, connect, tmp_path), base_url="http://localhost")


def test_api_changes_only_what_is_listed_and_is_local(client, conn, days):
    fill(conn, days, [1000] * 25)
    for path in ("/api/state", "/api/summary", "/api/positions", "/api/market", "/api/symbols", "/api/model", "/api/sources"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store", path
        assert client.post(path).status_code == 405
    assert client.get("/api/symbols/000010/chart").status_code == 200
    assert conn.execute("SELECT symbol FROM quote_watch").fetchall() == [{"symbol": "000010"}]
    for bad in ("999999", "abc", "0000100"):
        assert client.get(f"/api/symbols/{bad}/chart").status_code == 404
    assert client.get("/api/symbols/000010/chart?days=9999").status_code == 422
    assert client.get("/api/state", headers={"host": "evil.example"}).status_code == 400
    assert "npm run build" in client.get("/").text
    # 바꿀 수 있는 길은 관심종목과 조건 검색, 모의투자와 시뮬레이션의 요청, 실계좌 주문의 승인(test_approve), 로그인과 알림(test_login)뿐이다. 요청은 다른 프로그램이 읽는 한 줄이고 증권사로 바로 가지 않는다. 시나리오는 계산만 하고 아무것도 적지 않는다
    assert {(m, r.path) for r in client.app.routes for m in getattr(r, "methods", None) or () if m not in ("GET", "HEAD")} == {
        ("POST", "/api/pins"), ("DELETE", "/api/pins"), ("POST", "/api/screen/match"), ("POST", "/api/screen/test"), ("POST", "/api/screen/saved"), ("POST", "/api/screen/saved/{id_}"), ("POST", "/api/paper/asks"), ("POST", "/api/approvals"), ("DELETE", "/api/approvals/{number}"),
        ("POST", "/api/sim/check"), ("POST", "/api/sim/asks"), ("POST", "/api/scenario"),
        ("POST", "/api/login"), ("DELETE", "/api/login"), ("POST", "/api/login/ask"), ("POST", "/api/login/enroll/ask"), ("POST", "/api/login/enroll"), ("POST", "/api/devices/code"), ("DELETE", "/api/devices/{number}"),
        ("POST", "/api/push"), ("DELETE", "/api/push"), ("POST", "/api/push/look"), ("POST", "/api/push/test")}
    for method, path in (("POST", "login/ask"), ("DELETE", "login"), ("POST", "devices/code"), ("DELETE", "devices/1"), ("DELETE", "approvals/1")):
        assert client.request(method, f"/api/{path}").status_code == 403
    for path in ("match", "test", "saved", "saved/1"):
        assert client.post(f"/api/screen/{path}", json={"conds": [], "name": "x"}).status_code == 403            # 다른 사이트가 보낸 요청은 받지 않는다


def test_api_explains_a_missing_db(settings):
    def broken():
        raise psycopg.OperationalError("connection to 10.0.0.1 failed")
    r = TestClient(create_app(settings, broken), base_url="http://localhost").get("/api/state")
    assert r.status_code == 503 and "10.0.0.1" not in r.text


def test_demo_fills_only_an_empty_db(conn, settings, client, capsys):
    demo.fill(conn, settings)
    s, a = client.get("/api/state").json(), client.get("/api/summary").json()
    assert s["demo"] and [(t["title"], t["to"]) for t in s["todo"]] == [("AI 제안 가설 검토 대기", "tests")] and s["session"] and s["diff"] == 0
    assert a["account"]["total"] == 5_045_000 and a["account"]["today"] == -12_350
    assert a["performance"]["unexplained"] == [] and a["market"]["mood"]
    assert a["signals"]["current"] and 0 < len(a["signals"]["rows"]) <= 3
    sig, card = client.get("/api/signals").json(), client.get("/api/scorecard").json()
    assert {r["status"] for r in sig["rows"]} == {"ok", "over", "out"} and sig["rows"][0]["size"]["qty"] > 0
    old = client.get(f"/api/signals?date={sig['dates'][10]}").json()
    assert not old["current"] and all(r["net"] is not None and r["price"] is None for r in old["rows"])
    assert card["progress"]["missing"] == card["progress"]["wrong"] == [] and card["live"]["days"] == 32
    assert client.get("/api/scorecard?version=없음").json()["version"] == card["version"]
    m = client.get("/api/model").json()
    assert m["status"] == "PASSED" and all(c["ok"] for c in m["shown"]["checks"]) and len(m["shown"]["checks"]) == 7
    assert m["shown"]["sharpe"] > m["need"] and [t["passed"] for t in m["trials"]].count(True) == 1
    assert m["models"][0]["id"] == "v1.0-2027H1" and m["retrain_failed"] is None
    # 화면에 나가는 글은 모두 같은 문체다. 명령은 데이터 상태 화면에서만 준다 (docs/03 5절)
    one = [client.get("/api/factors/one", params={"id": h}).json() for h in ("SENS:SOX:반도체:0", "SENS:GOLD:게임:0", "PRED:frgn_5:전체 종목:5", "EVENT:RIGHTS:전체 종목:20")]
    held, paths = [h["symbol"] for h in a["account"]["rows"]], ("sources", "brief", "pins", "positions", "market", "factors", "brain/movers", "us/chart?symbol=DEMOA", "screen", "surge", "surge/study", "surge/spot", "sim", "sim/runs/1", "sim/runs/2", "scenario", "ai")
    per = [f"{p.format(x)}" for x in (*held, sig["rows"][0]["symbol"], "0D0060", "0D0050", "0D0070") for p in ("symbols/{}/chart", "symbols/{}/factors", "brain/{}")]
    pages = {p: client.get(f"/api/{p}") for p in (*paths, *per)}
    assert {r.status_code for r in pages.values()} == {200}
    got = {p: r.json() for p, r in pages.items()} | {"state": s, "summary": a, "signals": sig, "old": old, "scorecard": card, "model": m, "one": one}
    for p, d in got.items():
        for text in words(d):
            assert not talky(text), (p, text)
            assert p == "sources" or p.startswith("sim") or "stockdash " not in text, (p, text)
    lab, now = got["surge/study"], got["surge"]
    assert now["stage"] == "pass" and all(r["alike"]["n"] == 100 for r in now["rows"]) and len(now["sums"]) == 3 and now["trades"]
    risen = [r for r in now["rows"] if r["risen"]]       # 이미 오른 종목은 모델 후보에만 있고, 있으면 화면에서 가른다
    assert risen and all(r["ret_1"] >= 0.05 and r["rules"] == ["model"] for r in risen)
    spot = got["surge/spot"]                             # 감지와 채점과 판정은 진짜 코드가 한 것이다
    assert spot["today"] and spot["open"] and not spot["stopped"] and {r["early"] for r in spot["rows"]} == {True} and spot["days"] == 45 and spot["past"]["n"] == 20
    assert all(len(r["path"]) == len(spot["times"]) for r in spot["rows"]) and [r["state"] for r in spot["rules"]] == ["wait", "wait", "few"]
    assert len(lab["trials"]) == 4 and all(t["metrics"] for t in lab["trials"]) and lab["study"]["body"]["sure"] > 0
    what = got["scenario"]                               # 처음 화면의 예시 조합을 모두 고를 수 있고, 답의 글도 같은 문체다
    assert {"USDKRW", "WTI", "US10Y", "SPX", "KTB3Y", "COPPER"} <= {d["id"] for d in what["drivers"] if d["sizes"]} and what["held"] == 7 and what["risk"]["groups"] > 1
    said = client.post("/api/scenario", json={"days": 20, "moves": [{"id": "WTI", "size": 0.6}]}, headers={"x-stockdash": "1"}).json()
    assert len(said["left"]) == 4 and [w["kind"] for w in said["warn"]] == ["size", "few"] and not any(map(talky, words(said)))
    sim = got["sim/runs/2"]                              # 학습, 채점, 매매, 재표본추출은 진짜 코드가 한 것이다
    assert [r["status"] for r in got["sim"]["runs"]] == ["RUNNING", "DONE", "DONE"] and {"models", "surge", "steps", "trades", "montecarlo", "failures"} <= set(sim["parts"])
    with pytest.raises(RuntimeError, match="빈|새 DB"):
        demo.fill(conn, settings)
    with pytest.raises(RuntimeError, match="예시 자료"):
        demo.check(conn)


def test_check_app_to_the_won(conn, days, capsys):
    account.save_now(conn, snapshot(cash=1_000_000), at("16:00"))
    assert cli.check_app(conn, 1_000_000) and not cli.check_app(conn, 999_999)
    assert "+1원" in capsys.readouterr().out
    assert conn.execute("SELECT count(*) AS n FROM recon_result").fetchone()["n"] == 2


def test_init_db_twice_and_upgrade(conn):
    assert db.init_schema(conn) == []
    conn.execute("DROP TABLE account_now, account_daily, quote_now, quote_watch, breadth_daily, app_meta")
    assert db.init_schema(conn) == ["002_screens.sql"]
    conn.execute("DROP TABLE model_check, trial_data, trial_verdict")
    assert db.init_schema(conn) == ["003_model.sql"]
    conn.execute("DROP TABLE prediction_check, score_day, prediction_reason, prediction_run")
    conn.execute("DROP FUNCTION forbid_after_lock, digest_guard CASCADE")
    conn.execute("DROP TRIGGER no_delete ON prediction_digest; DROP TRIGGER no_truncate ON prediction_digest")
    assert db.init_schema(conn) == ["004_observe.sql"]
    conn.execute("DROP TABLE us_daily")
    assert db.init_schema(conn) == ["005_us.sql"]
    conn.execute("DROP TABLE us_bars")
    assert db.init_schema(conn) == ["006_us_bars.sql"]


def test_model_page_before_any_trial(client, conn):
    m = client.get("/api/model").json()
    assert m["status"] == "NONE" and m["shown"] is None and m["models"] == []
    assert [c["ok"] for c in m["checks"]] == [None] * 4


def test_doctor_checks_balance_without_amounts(conn, mine, fake, http_kw, capsys):
    fake.hold("000010", 10, 1000, 1100)
    fake.cash = 87_654_321
    fake.quotes = {"005930": (1100, 1000), "000660": (1100, 1000)}
    doctor.run(mine, conn, D, http_kw)
    text = capsys.readouterr().out + "".join(p.read_text(encoding="utf-8", errors="ignore")
                                             for p in mine.state_dir.rglob("*") if p.is_file())
    assert "✓ 한투 잔고" in text and "✓ 한투 현재가" in text
    for secret in (ACCOUNT, ACCOUNT[:8], "87654321", "87665321", *KEYS.values()):
        assert secret not in text


def test_screen_code_uses_known_terms_and_words():
    src = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "web" / "src").glob("*.ts*")}
    known = {t["id"] for t in views.TERMS["terms"]}
    used = set(re.findall(r'<Term id="(\w+)"', "".join(src.values()))) | set(re.findall(r"word\('(\w+)'\)", "".join(src.values())))
    assert used and used <= known
    for n in views.TERMS["never"]:
        for w in re.sub(r"\(.*?\)", "", n["words"]).split(","):
            assert not [f for f, t in src.items() if w.strip() in t], w


def test_private_amounts_can_be_hidden():
    """실계좌 금액과 수량은 amt()로 감싸야 '금액 숨기기'가 새지 않는다"""
    money = re.compile(r"(?:won|signed|eok|usd|shares)\((?:Math\.abs\()?(?:a|x|h|r|us|own|p|t|d|s|e)\.(?:total|stock|cash|net|today|won|low|high|pnl|pnl_krw|value_krw|value|cost|seed|qty|diff)\b")
    price = {"p.diff", "r.low", "r.high", "d.value", "p.low", "p.high"}     # 시세의 등락과 52주 범위. d.value는 Us.tsx에서만 돈이다
    seen = 0
    for name in ("Home.tsx", "Holdings.tsx", "Us.tsx", "Stock.tsx", "Scenario.tsx", "charts.tsx", "main.tsx"):
        for line in (ROOT / "web" / "src" / name).read_text(encoding="utf-8").splitlines():
            for m in money.finditer(line):
                what = m[0].split("(")[-1]
                if what in price and not (name == "Us.tsx" and what == "d.value"):
                    continue
                seen += 1
                before = line[max(0, m.start() - 45):m.start()]
                assert "amt(" in before or m[0].startswith("shares"), f"{name}: {line[max(0, m.start() - 40):m.end() + 20]}"
    assert seen > 25


def test_home_screen_app_files():
    """홈 화면에 두는 앱. 잔고를 폰에 남기지 않으려고 서비스 워커는 알림만 맡고 화면이나 자료를 저장하지 않는다"""
    public = ROOT / "web" / "public"
    app = json.loads((public / "app.webmanifest").read_text(encoding="utf-8"))
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    for icon in app["icons"]:
        assert (public / icon["src"].lstrip("/")).read_bytes()[1:4] == b"PNG"
    assert {"192x192", "512x512"} <= {i["sizes"] for i in app["icons"]} and any(i.get("purpose") == "maskable" for i in app["icons"])
    for name in re.findall(r'href="/([\w.-]+)"', page):
        assert (public / name).is_file(), name
    assert "apple-touch-icon" in page and app["display"] == "standalone"
    worker = re.sub(r"//.*", "", (public / "sw.js").read_text(encoding="utf-8"))
    assert "'push'" in worker and not re.search(r"\bfetch\b|caches|indexedDB", worker)


def test_new_build_reaches_an_installed_app(conn, settings, tmp_path):
    """index.html은 열 때마다 확인하고, 이름에 내용이 든 파일만 오래 둔다"""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<p>1</p>")
    (tmp_path / "assets" / "index-abc.js").write_text("1")

    @contextmanager
    def connect():
        yield conn
    c = TestClient(create_app(settings, connect, tmp_path), base_url="http://localhost")
    assert c.get("/").headers["cache-control"] == "no-cache"
    assert "immutable" in c.get("/assets/index-abc.js").headers["cache-control"]
    assert c.get("/assets/index-old.js").headers["cache-control"] == "no-cache"
    assert c.get("/api/terms").headers["cache-control"] == "no-store" or c.get("/api/state").headers["cache-control"] == "no-store"
