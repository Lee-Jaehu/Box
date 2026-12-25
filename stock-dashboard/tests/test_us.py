"""미국 주식(미니스탁) 잔고와 일봉: 읽기, 단위 검산, 저장, 국내 수집과의 분리."""

import dataclasses
from datetime import date, datetime, timedelta

import pytest
from fake import ACCOUNT, is_open
from fastapi.testclient import TestClient

from stockdash import account, cal, doctor, us, views
from stockdash.api import create_app
from stockdash.config import KST, ROOT, ConfigError, Settings, load_hours
from stockdash.http import ApiError
from stockdash.jobs import Collector
from stockdash.kis import US_BALANCE, Kis
from stockdash.watch import ALERT_AFTER, Watcher

US_ACCOUNT = "87654321-01"
D = date(2026, 12, 23)  # 수요일


def at(hhmm, day=D):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=KST)


@pytest.fixture
def mine(settings, fake):
    fake.us_account = US_ACCOUNT
    return dataclasses.replace(settings, kis_account=ACCOUNT, kis_us_account=US_ACCOUNT)


def read(kis):
    return us.parse({k: kis.us_balance(code) for k, code in us.KINDS.items()})


# ───────────── 읽기 ─────────────
def test_ministock_and_normal_account_are_asked_separately(fake, mine, http_kw):
    fake.hold_us("AAAA", 0.123456, 200, 250)
    fake.hold_us("BBBB", 3, 50, 40, kind="01")
    fake.hold_us("CCCC", 0, 0, 10)          # 다 판 종목
    fake.hold_us("DDDD", 1.5, 10, 11)       # 두 번째 쪽
    raw = Kis(mine.for_us(), **http_kw).us_balance("02")
    assert [r["pdno"] for r in raw] == ["AAAA", "CCCC", "DDDD"]
    rows = read(Kis(mine.for_us(), **http_kw))["rows"]
    assert [(r["symbol"], r["kind"]) for r in rows] == [("AAAA", "MINI"), ("DDDD", "MINI"), ("BBBB", "STOCK")]
    assert rows[0]["qty"] == 0.123456 and rows[0]["cost_krw"] == round(0.123456 * 200 * 1300)
    asked = [r.url.params for r in fake.log if r.url.path == US_BALANCE]
    assert {q["INQR_DVSN_CD"] for q in asked} == {"01", "02"} and {q["WCRC_FRCR_DVSN_CD"] for q in asked} == {"02"}


@pytest.mark.parametrize("change", [
    {"frcr_evlu_amt2": "35000"},            # 평가금액이 원화로 옴
    {"ccld_qty_smtl1": "0"},                # 소수점 수량이 잘려 옴
    {"ccld_qty_smtl1": "1"},                # 소수점 수량이 반올림돼 옴
    {"buy_crcy_cd": "HKD"}, {"bass_exrt": "0"}, {"ovrs_now_pric1": ""}])
def test_unexpected_numbers_stop_instead_of_showing_wrong_money(fake, change):
    fake.hold_us("AAAA", 0.1, 200, 250)
    fake.us[0]["row"] |= change
    with pytest.raises(ApiError, match="US_FORMAT"):
        us.parse({"MINI": [fake.us[0]["row"]]})


def test_order_urls_are_still_refused(mine, http_kw):
    kis = Kis(mine.for_us(), **http_kw)
    for tail in ("order", "daytime-order", "order-resv", "inquire-present-balance/../order", "inquire-present-balance?x=1"):
        with pytest.raises(ApiError, match="FORBIDDEN"):
            kis.call(f"/uapi/overseas-stock/v1/trading/{tail}", "TTTT1002U", {})


def test_settings(settings):
    with pytest.raises(ConfigError, match="KIS_US_ACCOUNT"):
        Settings(dsn="", kis_us_account="123")
    with pytest.raises(ConfigError, match="함께"):
        Settings(dsn="", kis_us_app_key="a")
    paper = dataclasses.replace(settings, kis_env="demo", kis_us_account=US_ACCOUNT)
    with pytest.raises(ConfigError, match="실전 앱키"):
        paper.for_us()
    own = dataclasses.replace(paper, kis_us_app_key="USKEY", kis_us_app_secret="USSECRET").for_us()
    assert (own.kis_env, own.kis_app_key, own.kis_account, own.token_name) == ("real", "USKEY", US_ACCOUNT, "us")
    assert {"USKEY", "USSECRET", US_ACCOUNT, "87654321"} <= set(own.secrets)
    assert "USKEY" not in repr(own) and US_ACCOUNT not in repr(own)


def test_same_key_shares_one_token(fake, mine, http_kw):
    Kis(mine, **http_kw).token()
    Kis(mine.for_us(), **http_kw).token()
    assert fake.tokens == 1


# ───────────── 저장과 화면 ─────────────
def test_day_follows_new_york():
    assert us.day_of(at("08:00")) == date(2026, 12, 22)                          # 뉴욕은 아직 화요일
    assert us.day_of(at("23:00")) == D
    assert us.day_of(at("20:00", date(2026, 12, 27))) == date(2026, 12, 25)      # 일요일 → 금요일


def body(*rows):
    return {"rows": [{"symbol": s, "name": s, "kind": "MINI", "qty": q, "price": p, "rate": 1400.0, "value": q * p,
                      "cost": q * a, "cost_krw": w} for s, q, a, p, w in rows]}


def test_view_separates_price_from_exchange_rate(conn):
    assert us.view(conn) is None
    us.save(conn, body(("AAAA", 0.5, 100, 110, 65_000)), at("08:00"))
    us.save(conn, body(("AAAA", 0.5, 100, 120, 65_000), ("BBBB", 1, 10, 9, 14_000)), at("16:00"))
    us.save(conn, body(("AAAA", 0.5, 100, 120, 65_000), ("BBBB", 1, 10, 9, 14_000)), at("23:40"))
    v = us.view(conn)
    assert [d["d"] for d in v["days"]] == ["2026-12-22", "2026-12-23"] and v["at"].startswith("2026-12-23T23:40")
    assert v["value_krw"] == 84_000 + 12_600 and v["pnl_krw"] == 96_600 - 79_000
    a = v["rows"][0]
    assert a["pct"] == pytest.approx(0.2) and a["pct_krw"] == pytest.approx(84_000 / 65_000 - 1, abs=1e-6)
    assert v["pct"] == pytest.approx(69 / 60 - 1, abs=1e-6) and v["rate"] == 1400


def test_unknown_won_cost_is_left_blank(conn):
    us.save(conn, body(("AAAA", 0.5, 100, 110, None), ("BBBB", 1, 10, 9, 14_000)), at("23:00"))
    v = us.view(conn)
    assert v["pnl_krw"] is None and v["pct_krw"] is None and v["pct"] is not None and v["days"][0]["cost"] is None


def test_everything_sold(conn):
    us.save(conn, {"rows": []}, at("23:00"))
    v = us.view(conn)
    assert v["value_krw"] == 0 and v["rows"] == [] and v["rate"] is None and v["pct"] is None and v["pnl_krw"] is None


# ───────────── 수집 ─────────────
@pytest.fixture
def watcher(conn, mine, http_kw, fake):
    every = [date(2026, 12, 1) + timedelta(i) for i in range(60)]
    cal.save_days(conn, {d: is_open(d) for d in every}, load_hours(ROOT / "config" / "market_hours.toml"), "시험")
    fake.hold("000010", 10, 1000, 1100)
    fake.hold_us("AAAA", 0.5, 200, 250)
    clock = {}

    def make(hhmm, day=D):
        clock["now"] = at(hhmm, day)
        return w
    w = Watcher(Collector(conn, mine, now=lambda: clock["now"], http_kw=http_kw))
    return make


def asked(fake):
    return sum(r.url.path == US_BALANCE for r in fake.log)


def test_watch_reads_us_every_ten_minutes_and_rests_during_korean_hours(conn, watcher, fake):
    watcher("10:00").step()                      # 처음에는 장중에도 한 번 받는다
    assert asked(fake) == 2 and us.view(conn)["value_krw"] == 0.5 * 250 * 1400
    watcher("10:30").step()
    assert asked(fake) == 2
    watcher("23:00").step()
    watcher("23:05").step()
    assert asked(fake) == 4
    watcher("23:10").step()
    assert asked(fake) == 6


def test_us_failure_does_not_touch_the_domestic_balance(conn, watcher, fake):
    fake.us[0]["row"]["frcr_evlu_amt2"] = "175000"
    for i in range(ALERT_AFTER + 2):
        w = watcher(f"{10 + i // 6}:{i % 6}0")
        assert w.step() == 10 and w.failures == 0
    alerts = [r["message"] for r in conn.execute("SELECT message FROM alert_log")]
    assert len(alerts) == 1 and "미국 주식" in alerts[0] and US_ACCOUNT[:8] not in alerts[0]
    assert us.view(conn) is None and account.load_now(conn)["at"] == at("11:10")


def test_no_us_account_means_no_us_call(conn, watcher, fake, mine):
    w = watcher("23:00")
    w.c.settings = dataclasses.replace(mine, kis_us_account=None)
    w.step()
    assert asked(fake) == 0


def test_stopped_us_balance_shows_up_in_todo(conn, watcher, settings):
    watcher("23:00").step()
    now = account.load_now(conn)
    titles = [t["title"] for t in views.todo(conn, at("23:30"), now, False, views.price_days(conn, D))]
    assert "미국 주식 잔고 수신 중단" not in titles
    titles = [t["title"] for t in views.todo(conn, at("23:30", D + timedelta(1)), now, False, views.price_days(conn, D + timedelta(1)))]
    assert "미국 주식 잔고 수신 중단" in titles


def test_api_and_domestic_total_stay_apart(conn, watcher, settings):
    from contextlib import contextmanager

    @contextmanager
    def connect():
        yield conn
    watcher("23:00").step()
    client = TestClient(create_app(settings, connect), base_url="http://localhost")
    s, p = client.get("/api/summary").json(), client.get("/api/positions").json()
    assert s["us"]["value_krw"] == p["us"]["value_krw"] == 175_000
    assert s["account"]["total"] == 1_011_000 and US_ACCOUNT[:8] not in str(p)



# ───────────── 일봉 ─────────────
def weekdays(end, count):
    return [d for i in range(count * 2) if (d := end - timedelta(i)).weekday() < 5][:count][::-1]


def candles(end, count, last=100.0):
    """하루에 0.1씩 올라 end에 last가 되는 일봉"""
    out = {}
    for i, d in enumerate(reversed(weekdays(end, count))):
        c = round(last - 0.1 * i, 2)
        out[d] = (c - 0.5, c + 1, c - 1, c, 1000)
    return out


def bars_asked(fake):
    return [r.url.params for r in fake.log if r.url.path.endswith("/dailyprice")]


def test_bars_find_the_exchange_and_join_pages(fake, mine, http_kw):
    fake.us_bars["NYS", "BRK/B"] = candles(D, 400)
    kis = Kis(mine.for_us(), **http_kw)
    market, rows = kis.us_bars("BRK/B")
    days = [r["trade_date"] for r in rows]
    assert market == "NYS" and days == weekdays(D, 400)[-len(days):] and len(days) >= 310
    assert [q["EXCD"] for q in bars_asked(fake)][:2] == ["NAS", "NYS"]
    fake.log.clear()
    kis.us_bars("BRK/B", "NYS")
    assert {q["EXCD"] for q in bars_asked(fake)} == {"NYS"}
    with pytest.raises(ApiError, match="EMPTY"):
        kis.us_bars("ZZZZ")


def test_young_stock_stops_at_its_first_day(fake, mine, http_kw):
    fake.us_bars["NAS", "NEWW"] = candles(D, 7)
    assert len(Kis(mine.for_us(), **http_kw).us_bars("NEWW")[1]) == 7
    assert len(bars_asked(fake)) == 2


def test_pages_on_a_different_split_basis_are_not_joined(fake, mine, http_kw, monkeypatch):
    """기준일마다 수정 기준이 달라 앞 쪽이 두 배로 오면, 이어 붙이지 않고 아는 데까지만 쓴다."""
    fake.us_bars["NAS", "AAAA"] = candles(D, 250)
    real = fake.dailyprice

    def twice(q, req):
        body = real(q, req)
        if q["BYMD"]:
            for r in body["output2"]:
                r["clos"] = str(float(r["clos"]) * 2)
        return body
    monkeypatch.setattr(fake, "dailyprice", twice)
    assert len(Kis(mine.for_us(), **http_kw).us_bars("AAAA")[1]) == 100


def test_when_bars_are_asked_again():
    wed = us.settled(at("08:00", date(2026, 12, 24)))
    assert wed == datetime(2026, 12, 23, 16, 15, tzinfo=us.NEW_YORK)
    assert us.settled(at("20:00", date(2026, 12, 27))).date() == date(2026, 12, 25)      # 일요일 → 금요일
    assert us.due(None, at("20:00"))
    assert us.due(at("23:40"), at("23:50"))                                               # 정규장이 열려 있다
    assert us.due(at("23:40"), at("06:20", date(2026, 12, 24)))                           # 받은 뒤 장이 끝났다
    assert not us.due(at("06:20", date(2026, 12, 24)), at("08:50", date(2026, 12, 24)))   # 종가를 이미 받았다


def test_unopened_and_untraded_days(conn):
    rows = [{"trade_date": D - timedelta(1), "open": 0, "high": 0, "low": 0, "close": 10, "volume": 0},
            {"trade_date": D, "open": 12, "high": 11, "low": 10, "close": 10.5, "volume": 5}]
    us.save_bars(conn, "AAAA", "NAS", rows, at("23:00"))              # 뉴욕 09:00. 오늘 줄은 아직 거래가 아니다
    assert views.us_chart(conn, "AAAA", 60, at("23:00"))["price"]["price"] == 10
    us.save_bars(conn, "AAAA", "NAS", rows, at("23:40"))
    c = views.us_chart(conn, "AAAA", 60, at("23:40"))
    assert c["bars"][0]["o"] is None and not c["bars"][0]["live"]
    assert c["bars"][1]["live"] and (c["bars"][1]["o"], c["bars"][1]["h"]) == (12, 12)    # 시가가 고가 밖이면 고가를 늘린다
    assert c["quote_at"].startswith("2026-12-23T23:40") and c["as_of"] == "2026-12-22"


def test_first_trading_day(conn):
    us.save_bars(conn, "AAAA", "NAS", [{"trade_date": D, "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}], at("23:40"))
    c = views.us_chart(conn, "AAAA", 60, at("23:40"))
    assert c["as_of"] is None and c["ma20"] is None and c["price"]["diff"] == 0 and len(c["bars"]) == 1


def test_chart_has_averages_and_my_position(conn):
    us.save(conn, {"rows": [*body(("AAAA", 0.5, 90, 100, 60_000))["rows"],
                            {**body(("AAAA", 1.5, 80, 100, 160_000))["rows"][0], "kind": "STOCK"}]}, at("08:00"))
    day = date(2026, 12, 22)
    rows = [{"trade_date": d, **dict(zip(("open", "high", "low", "close", "volume"), b, strict=True))}
            for d, b in sorted(candles(day, 310).items())]
    us.save_bars(conn, "AAAA", "NAS", rows, at("08:00"))
    c = views.us_chart(conn, "AAAA", 60, at("08:00"))
    assert len(c["bars"]) == 60 and all(b["ma60"] for b in c["bars"]) and c["labels"] == ["up"]
    assert c["ma20"] == pytest.approx(99.05, abs=0.011) and c["price"]["price"] == 100 and c["quote_at"] is None
    assert c["ret20"] == pytest.approx(100 / 98 - 1, abs=1e-6) and c["range52"]["days"] == 250
    own = c["own"]
    assert own["qty"] == 2 and own["avg"] == 82.5 and own["pnl_krw"] == 280_000 - 220_000
    assert not c["late"] and views.us_chart(conn, "AAAA", 60, at("20:00"))["late"] is False
    assert views.us_chart(conn, "AAAA", 60, at("20:00", date(2026, 12, 24)))["late"]
    assert views.us_chart(conn, "ZZZZ", 60, at("08:00")) is None


def test_watch_gets_bars_only_when_they_change(conn, watcher, fake):
    fake.us_bars["NAS", "AAAA"] = candles(date(2026, 12, 22), 150)
    watcher("10:00").step()
    assert not bars_asked(fake)                          # 국내 장중에는 잔고만 한 번
    watcher("20:00").step()
    first = len(bars_asked(fake))
    assert first and views.us_chart(conn, "AAAA", 60, at("20:00"))["as_of"] == "2026-12-22"
    watcher("20:10").step()
    assert len(bars_asked(fake)) == first                # 장이 열리기 전에는 달라질 것이 없다
    fake.us_bars["NAS", "AAAA"][D] = (100, 103, 99, 102, 500)
    watcher("23:40").step()
    c = views.us_chart(conn, "AAAA", 60, at("23:40"))
    assert c["price"]["price"] == 102 and c["bars"][-1]["live"]
    watcher("06:20", date(2026, 12, 24)).step()
    assert not views.us_chart(conn, "AAAA", 60, at("06:20", date(2026, 12, 24)))["bars"][-1]["live"]


def test_one_missing_symbol_does_not_stop_the_others(conn, watcher, fake):
    fake.hold_us("BBBB", 1, 10, 11)
    fake.us_bars["AMS", "BBBB"] = candles(date(2026, 12, 22), 30)
    w = watcher("20:00")
    w.step()
    assert w.us_failures == 0 and us.view(conn) and not conn.execute("SELECT 1 FROM alert_log").fetchone()
    assert [r["symbol"] for r in conn.execute("SELECT symbol FROM us_bars")] == ["BBBB"]
    assert views.us_chart(conn, "AAAA", 60, at("20:00"))["bars"] == []


def test_chart_api_and_search(conn, watcher, fake, settings):
    from contextlib import contextmanager

    @contextmanager
    def connect():
        yield conn
    fake.hold_us("BRK/B", 0.2, 400, 410)
    fake.us_bars["NYS", "BRK/B"] = candles(date(2026, 12, 22), 80)
    watcher("20:00").step()
    client = TestClient(create_app(settings, connect), base_url="http://localhost")
    r = client.get("/api/us/chart", params={"symbol": "BRK/B", "days": 60})
    assert r.status_code == 200 and r.json()["forecast"]["status"] == "NONE" and len(r.json()["bars"]) == 60
    assert client.get("/api/us/chart", params={"symbol": "ZZZZ"}).status_code == 404
    assert client.get("/api/us/chart", params={"symbol": "a b;"}).status_code == 422
    found = client.get("/api/symbols").json()
    assert [(f["symbol"], f["us"]) for f in found] == [("000010", False), ("AAAA", True), ("BRK/B", True)]
    assert [f["symbol"] for f in client.get("/api/symbols", params={"q": "brk"}).json()] == ["BRK/B"]


def test_doctor_keeps_symbols_and_amounts_out(conn, mine, fake, http_kw, capsys):
    fake.hold_us("AAAA", 0.5, 200, 77.77)
    fake.us_bars["NAS", "AAPL"] = candles(D, 20)
    doctor.run(mine, conn, D, http_kw)
    out = capsys.readouterr().out
    saved = next(mine.state_dir.rglob("한투_미국_주식.json")).read_text(encoding="utf-8")
    assert "✓ 한투 미국 주식" in out and "✓ 한투 미국 일봉" in out and '"MINI": 1' in saved and '"fractional": 1' in saved
    for word in ("AAAA", "77.77", US_ACCOUNT[:8]):
        assert word not in out + saved
