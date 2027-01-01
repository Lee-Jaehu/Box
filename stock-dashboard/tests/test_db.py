"""실제 PostgreSQL에서 도는 시험."""

import os
import threading
from datetime import date, datetime, timedelta

import httpx
import psycopg
import pytest
from fake import KEYS, days_between, is_open, master_line, ymd

from stockdash import actions, cal, cli, db, doctor, feeds, universe
from stockdash.config import KST, load_hours
from stockdash.jobs import Collector, QualityError, check_prices, compare_closes
from stockdash.prices import StaleData, load_prices

D = date(2026, 12, 23)  # 수요일


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m)


@pytest.fixture
def market(fake):
    """두 달치 정상 종목 40개와 종목 파일"""
    for i in range(1, 41):
        fake.add(f"{i:05}0", f"가상{i}", "KOSPI" if i % 2 else "KOSDAQ", date(2026, 11, 2), date(2027, 1, 29))
    for m in ("KOSPI", "KOSDAQ"):
        fake.master[m] = b"".join(master_line(f"{i:05}0", f"가상{i}", m) for i in range(1, 1201)
                                  if (i % 2 == 1) == (m == "KOSPI"))
    return fake


def fill_calendar(c, start=date(2026, 11, 2)):
    c.calendar()
    c.past_calendar(start, c.today - timedelta(days=1))


# ───────────── 저장 ─────────────
def price(close, day=D, **kw):
    return {"source": "DATA_GO_KR", "trade_date": day, "symbol": "000010", "name": "가", "market": "KOSPI", "open": close,
            "high": close, "low": close, "close": close, "diff": 0, "volume": 1, "value": close, "shares": 1,
            "ex_code": None, **kw}


def test_revisions_keep_history_even_when_value_returns(conn):
    assert [db.save_prices(conn, [price(p)]) for p in (100, 100, 200, 100)] == [1, 0, 1, 1]
    got = conn.execute("SELECT close::int AS c, revision FROM price_raw ORDER BY revision").fetchall()
    assert [(r["c"], r["revision"]) for r in got] == [(100, 1), (200, 2), (100, 3)]
    assert conn.execute("SELECT close::int AS c FROM price_latest").fetchone()["c"] == 100
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE price_raw SET close = 1")


def test_known_at_rebuilds_what_was_known(conn):
    db.save_prices(conn, [price(100)])
    t = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    db.save_prices(conn, [price(200)])
    assert load_prices(conn, D, known_at=t)["close"].tolist() == [100]
    assert load_prices(conn, D)["close"].tolist() == [200]


# ───────────── 달력 ─────────────
def test_calendar_hours_and_neighbors(conn, collector, market):
    c = collector(at(D, "06:30"))
    fill_calendar(c)
    assert cal.next_open(conn, date(2026, 12, 24)) == date(2026, 12, 28)   # 성탄절과 주말
    assert cal.next_open(conn, date(2026, 12, 30)) == date(2027, 1, 4)     # 연말 휴장과 새해
    assert cal.prev_open(conn, date(2026, 12, 28)) == date(2026, 12, 24)
    normal, first = cal.get(conn, D), cal.get(conn, date(2027, 1, 4))
    assert (normal["open_at"].astimezone(KST).hour, first["open_at"].astimezone(KST).hour) == (9, 10)
    assert cal.get(conn, date(2026, 12, 25))["open_at"] is None
    with pytest.raises(cal.CalendarGap):
        cal.get(conn, date(2030, 1, 1))


def test_calendar_with_a_hole_refuses_to_guess(conn):
    hours = load_hours(db.ROOT / "config" / "market_hours.toml")
    cal.save_days(conn, {date(2026, 12, 21): True, date(2026, 12, 23): True}, hours, "시험")
    with pytest.raises(cal.CalendarGap, match="사이"):
        cal.next_open(conn, date(2026, 12, 21))


def test_first_day_of_year_without_hours_is_warned(conn):
    hours = {"regular": {"open": "09:00", "close": "15:30"}}
    cal.save_days(conn, {date(2027, 1, 1): False, date(2027, 1, 4): True}, hours, "시험")
    assert "첫 거래일" in cal.warnings(conn, date(2026, 12, 24))[0]
    cal.save_days(conn, {date(2027, 1, 4): True}, load_hours(db.ROOT / "config" / "market_hours.toml"), "시험")
    assert cal.warnings(conn, date(2026, 12, 24)) == []


# ───────────── 하루 일정 ─────────────
def test_a_normal_day(conn, collector, market):
    market.published = date(2026, 12, 22)
    market.filings = [{"rcept_no": "20261224000001", "corp_cls": "Y", "corp_code": "00000001", "stock_code": "000010",
                       "report_nm": "단일판매ㆍ공급계약체결", "rcept_dt": "20261224"}]
    morning = collector(at(D, "06:30"))
    assert morning.morning() and morning.prep()
    fill_calendar(morning)
    # 23일 13:30에는 22일 공식 시세까지 있다
    collector(at(D, "13:30")).official()
    evening = collector(at(D, "20:30"))
    assert evening.evening()
    df = load_prices(conn, D)
    last = df[df["trade_date"] == "2026-12-23"]
    assert set(last["source"]) == {"KIS"} and len(last) == 1200  # 종목 파일에만 있는 새 종목도 받는다
    assert set(df[df["trade_date"] < "2026-12-23"]["source"]) == {"DATA_GO_KR"}

    # 24일: 23일 공식 시세가 들어오고 두 출처의 종가가 같다
    market.published = D
    n24 = collector(at(date(2026, 12, 24), "13:30"))
    assert n24.official()
    assert compare_closes(conn, D) == {"both": 40, "diff": []}
    assert n24.run("disclosures", n24.today, lambda: n24.disclosures(n24.today, n24.today))
    row = conn.execute("SELECT usable_from FROM disclosure").fetchone()
    assert row["usable_from"] == date(2026, 12, 28)  # 성탄절 전날 공시는 28일부터


def test_close_mismatch_fails_the_job_and_alerts(conn, collector, market):
    c = collector(at(D, "20:30"))
    fill_calendar(c)
    market.published = date(2026, 12, 22)
    c.official()
    market.kis_close_override[("000030", D)] = 9_990
    assert c.run("prices_evening", D, lambda: c.evening_prices(D))
    market.published = D
    n = collector(at(date(2026, 12, 24), "13:30"))
    assert not n.official()
    msg = conn.execute("SELECT message FROM alert_log WHERE message LIKE 'compare%'").fetchone()["message"]
    assert "000030" in msg
    # 공식 시세가 들어온 날은 공식 값만 쓴다
    df = load_prices(conn, D, symbols=["000030"])
    assert df.iloc[-1]["close"] == 10_000 and df.iloc[-1]["source"] == "DATA_GO_KR"


def test_evening_resumes_where_it_stopped(conn, collector, market):
    c = collector(at(D, "20:30"))
    fill_calendar(c)
    c.official()
    c.kis.token()
    market.fail_next = [None] * 5 + [httpx.ConnectError("끊김")] * 4
    assert not c.run("prices_evening", D, lambda: c.evening_prices(D))
    assert conn.execute("SELECT count(*) AS n FROM price_raw WHERE source='KIS'").fetchone()["n"] == 39
    before = len(market.log)
    assert c.run("prices_evening", D, lambda: c.evening_prices(D))
    assert len(market.log) == before + 1


def test_evening_too_early_and_holiday(conn, collector, market):
    c = collector(at(D, "15:40"))
    fill_calendar(c)
    assert not c.run("prices_evening", D, lambda: c.evening_prices(D))
    assert conn.execute("SELECT detail->>'not_ready' AS r FROM job_run WHERE job='prices_evening'").fetchone()["r"] == "true"
    assert conn.execute("SELECT count(*) AS n FROM alert_log").fetchone()["n"] == 0
    xmas = date(2026, 12, 25)
    assert collector(at(xmas, "20:30")).evening_prices(xmas) == {"skipped": "휴장"}


def test_stale_official_prices_are_refused(conn, collector, market):
    fill_calendar(collector(at(D, "13:30")))
    db.save_prices(conn, [price(100, day=date(2026, 12, 18))])
    load_prices(conn, date(2026, 12, 21))
    with pytest.raises(StaleData):
        load_prices(conn, date(2026, 12, 22))


def test_shrunk_and_broken_days_are_not_saved(conn, collector, market):
    c = collector(at(D, "13:30"))
    c.official_prices(date(2026, 12, 21))
    for s in list(market.bars)[:10]:
        del market.bars[s][date(2026, 12, 22)]
    with pytest.raises(QualityError, match="줄었습니다"):
        c.official_prices(date(2026, 12, 22))
    assert conn.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"] == date(2026, 12, 21)
    with pytest.raises(QualityError, match="두 번"):
        check_prices([price(1), price(1)])
    assert check_prices([price(100, high=90)], need_market=False) == ["000010 고가·저가"]


def test_job_log_hides_keys_and_marks_crashes(conn, collector):
    c = collector(at(D, "13:30"))
    conn.execute("INSERT INTO job_run (job, run_date, status) VALUES ('x', %s, 'RUNNING')", (D,))

    def boom():
        raise RuntimeError(f"url?serviceKey={KEYS['data_go_kr_key']}")
    assert not c.run("x", D, boom)
    rows = conn.execute("SELECT status, detail::text AS d FROM job_run ORDER BY started_at").fetchall()
    assert [r["status"] for r in rows] == ["FAILED", "FAILED"] and "꺼졌" in rows[0]["d"]
    everything = str(rows) + str(conn.execute("SELECT * FROM alert_log").fetchall())
    assert "DATAGO" not in everything


def test_same_job_cannot_run_twice_at_once(conn, collector):
    other = db.connect(os.environ["TEST_DATABASE_URL"])
    entered, leave = threading.Event(), threading.Event()

    def hold():
        with db.lock(other, "x"):
            entered.set()
            leave.wait(10)
    t = threading.Thread(target=hold)
    t.start()
    entered.wait(10)
    with pytest.raises(RuntimeError, match="이미 돌고"):
        collector(at(D, "13:30")).run("x", D, dict)
    leave.set()
    t.join()
    other.close()


# ───────────── 권리 변동 10건 (7절 4번의 모양 시험. 실제 사례는 verify로 확인) ─────────────
# (종류, 직전 종가, 기준가, 일정 필드). 기준가는 손으로 계산해 호가 단위로 맞춘 값이다
EVENTS = [
    ("bonus-issue", 10_000, 5_000, {"fix_rate": "1.00"}),                              # 1주에 1주
    ("bonus-issue", 30_000, 20_000, {"fix_rate": "50.00"}),                            # % 단위로 온 경우
    ("bonus-issue", 48_000, 12_000, {"fix_rate": "3"}),
    ("rev-split", 250_000, 25_000, {"inter_bf_face_amt": "5000", "inter_af_face_amt": "500"}),
    ("rev-split", 2_650_000, 53_000, {"inter_bf_face_amt": "5,000", "inter_af_face_amt": "100"}),
    ("rev-split", 1_200, 6_000, {"inter_bf_face_amt": "100", "inter_af_face_amt": "500"}),  # 병합
    ("paidin-capin", 10_000, 9_670, {"fix_rate": "0.2", "fix_price": "8000"}),         # (10000+1600)/1.2
    ("paidin-capin", 9_000, 8_070, {"fix_rate": "30", "fix_price": "5000"}),           # (9000+1500)/1.3
    ("dividend", 21_000, 20_000, {"stk_divi_rate": "5.0"}),
    ("cap-dcrs", 1_500, 15_000, {"reduce_cap_rate": "90"}),                            # 10대 1 감자
]
EX = date(2026, 12, 29)


@pytest.fixture
def with_events(conn, collector, market):
    for i, (path, prev, base, fields) in enumerate(EVENTS + [("merger-split", 5_000, 7_000, {})], 1):
        s = f"{i:05}0"
        for d in market.bars[s]:
            market.bars[s][d] = (prev, 0) if d < EX else (base + 10, 10 if d == EX else 0)
            market.shares[(s, d)] = 10_000_000 if d < EX else 1_000_000
        dates = {"right_dt": ymd(EX), "list_dt": "2026/12/29", "record_date": "20261231"}
        market.schedules.setdefault(path, [[]])[0].append({"sht_cd": s, **dates, **fields})
    # 가격과 맞지 않는 일정: 확인되면 안 된다
    s = "000300"
    for d in market.bars[s]:
        market.bars[s][d] = (10_000, 0) if d < EX else (8_000, 0)
    market.schedules["bonus-issue"][0].append({"sht_cd": s, "right_dt": ymd(EX), "fix_rate": "1.0"})
    c = collector(at(date(2027, 1, 5), "13:30"))
    fill_calendar(c, date(2026, 11, 2))
    for d in cal.open_days(conn, date(2026, 12, 21), date(2027, 1, 4)):
        c.official_prices(d)
    c.schedules(date(2026, 12, 1), date(2027, 1, 31))
    c.result = c.corp_actions(date(2026, 12, 22))
    return c


def test_ten_events_are_confirmed(conn, with_events):
    rows = {r["symbol"]: r for r in conn.execute("SELECT * FROM corp_action_now")}
    for i, (_, prev, base, _) in enumerate(EVENTS, 1):
        r = rows[f"{i:05}0"]
        assert (r["status"], r["ex_date"]) == ("CONFIRMED", EX), (i, r)
        assert float(r["factor"]) == pytest.approx(base / prev)
    assert rows["000110"]["status"] == rows["000300"]["status"] == "DETECTED"  # 합병, 비율이 다른 무상증자
    assert len(with_events.result["waiting"]) == 2


def test_long_halt_is_compared_with_the_last_close(conn, collector, market):
    """200일 넘게 행이 없다가 10대 1 감자 뒤 재개한 종목"""
    s = "000010"
    market.bars[s] = {date(2026, 5, 4): (1_500, 0), date(2026, 12, 21): (15_300, 300), date(2026, 12, 22): (15_300, 0)}
    c = collector(at(D, "13:30"))
    fill_calendar(c, date(2026, 5, 4))
    for d in (date(2026, 5, 4), date(2026, 12, 21), date(2026, 12, 22)):
        db.save_prices(conn, c.data_go.prices(d))
    assert c.corp_actions(date(2026, 12, 1))["waiting"] == ["000010 2026-12-21"]
    assert float(conn.execute("SELECT factor FROM corp_action_now").fetchone()["factor"]) == 10


def test_detection_is_repeatable_and_user_can_decide(conn, with_events):
    n = conn.execute("SELECT count(*) AS n FROM corp_action").fetchone()["n"]
    again = with_events.corp_actions(date(2026, 12, 22))
    assert (again["detected"], again["confirmed"]) == (0, 0)
    assert conn.execute("SELECT count(*) AS n FROM corp_action").fetchone()["n"] == n
    with pytest.raises(ValueError, match="근거"):
        actions.decide(conn, "000110", EX, "CONFIRMED", " ")
    actions.decide(conn, "000110", EX, "CONFIRMED", "공시 20261228000123")
    assert len(with_events.corp_actions(date(2026, 12, 22))["waiting"]) == 1


def test_stock_dividend_ex_date(conn, with_events):
    # 기준일 12월 31일(휴장) → 마지막 거래일 30일 → 배당락일 29일
    r = conn.execute("SELECT ex_date FROM corp_schedule WHERE kind = 'STOCK_DIV'").fetchone()
    assert r["ex_date"] == EX


# ───────────── 대상 종목 ─────────────
def test_universe_reasons(conn, collector, fake):
    last = date(2026, 12, 23)
    def add(symbol, name, start=date(2026, 1, 2), price_=10_000):
        fake.add(symbol, name, "KOSPI", start, last, price_)
    fake.volume = 300_000  # 10,000원이면 30억 원
    add("000010", "정상")
    add("000015", "정상우")
    add("000020", "가상스팩1호")
    add("000030", "가상리츠")
    add("900040", "외국사")
    add("000050", "새내기", start=date(2026, 9, 1))
    add("000060", "작은거래", price_=5_000)     # 15억 원
    add("000070", "동전주", price_=900)
    add("000080", "정지중")
    add("000090", "조정확인")
    add("000100", "상장폐지")
    fake.bars["000100"].pop(last)
    fake.add("000110", "코스닥", "KOSDAQ", date(2026, 1, 2), last)
    c = collector(at(date(2026, 12, 24), "13:30"))
    fill_calendar(c, date(2026, 1, 2))
    for d in cal.open_days(conn, date(2026, 4, 1), last):
        db.save_prices(conn, c.data_go.prices(d))
    conn.execute("INSERT INTO corp_action (symbol, kind, ex_date, factor, status, source, payload) "
                 "VALUES ('000090', 'UNKNOWN', '2026-12-01', 0.5, 'DETECTED', 'PRICE', '{}')")
    rules = universe.select(conn, last)
    assert rules.attrs["master_as_of"] is None
    got = dict(zip(rules["symbol"], rules["reasons"], strict=True))
    assert got == {"000010": [], "000110": [], "000080": [], "000015": ["종류"], "000020": ["종류"], "000030": ["종류"],
                   "900040": ["종류"], "000050": ["거래일"], "000060": ["거래대금"], "000070": ["거래대금", "가격"],
                   "000090": ["권리확인"], "000100": ["마지막날없음"]}
    assert {r for found in got.values() for r in found} <= set(universe.REASON_TEXT)

    # 종목 파일이 있으면 거래 제한도 본다. 다음 날 아침 파일은 보지 않는다
    rows = [{"symbol": s, "isin": "K", "name": s, "market": "KOSPI", "group_code": "ST", "is_spac": False,
             "is_preferred": False, "is_halted": s == "000080", "is_delisting": False, "is_managed": False,
             "warn_code": "00", "overheat_code": "0", "listed_on": None, "sector": None} for s in ("000010", "000080")]
    db.save_master(conn, date(2026, 12, 24), rows)
    assert universe.select(conn, last).attrs["master_as_of"] is None
    db.save_master(conn, last, rows)
    got = universe.select(conn, last).set_index("symbol")["reasons"]
    assert got["000080"] == ["거래제한"] and got["000010"] == []


def test_restrictions_are_saved_only_when_changed(conn, collector, market):
    c = collector(at(D, "07:30"))
    assert c.master()["restricted"] == 0
    market.master["KOSPI"] = market.master["KOSPI"].replace(
        master_line("000010", "가상1", "KOSPI"), master_line("000010", "가상1", "KOSPI", halted="Y", warn="02"))
    assert c.master()["restricted"] == 1 and c.master()["restricted"] == 0
    r = conn.execute("SELECT blocked, reasons FROM restriction").fetchone()
    assert r == {"blocked": True, "reasons": ["거래정지", "투자경고"]}


# ───────────── 처음부터 받기, 점검 명령 ─────────────
def test_backfill_stops_at_limit_and_continues(conn, collector, market, settings, capsys):
    start = date(2026, 12, 1)
    now = at(D, "14:00")
    assert not collector(now).backfill(start, max_calls=5)
    assert conn.execute("SELECT count(DISTINCT trade_date) AS n FROM price_raw").fetchone()["n"] == 5
    assert collector(now).backfill(start)
    want = [d for d in days_between(start, date(2026, 12, 22)) if is_open(d)]
    got = conn.execute("SELECT DISTINCT trade_date FROM price_raw ORDER BY 1").fetchall()
    assert [r["trade_date"] for r in got] == want
    calls = len(market.log)
    assert collector(now).backfill(start)   # 다시 불러도 시세는 다시 받지 않는다
    assert not [r for r in market.log[calls:] if r.url.host == "apis.data.go.kr"]
    assert not cli.verify(conn, 10)
    cli.status(conn, D)
    assert "아직 끝나지 않았습니다" in capsys.readouterr().out


def test_doctor_saves_samples_without_keys(conn, settings, market, http_kw, capsys):
    market.quotes = {"005930": (1100, 1000), "000660": (1100, 1000)}
    market.moves["1013"] = 0.01
    market.minutes["005930", date(2026, 12, 18)] = {f"15{m:02}00": 1100 for m in range(31)}
    assert doctor.run(settings, conn, D, http_kw)
    out = capsys.readouterr().out
    assert "✗" not in out
    files = list((settings.state_dir / "samples").rglob("*.json"))
    kis_series = sum(s.source == "kis" for s in feeds.load_series())
    assert len(files) == 17 + len(feeds.FLOWS) + 5 + kis_series + 6 + 1   # 수급, 나머지 한투 자료 다섯, 해외 계열, 장중 값 여섯, 재무부
    text = out + "".join(f.read_text() for f in files)
    for secret in [*KEYS.values(), "TOKENSECRET"]:
        assert secret not in text


def test_doctor_reports_each_missing_key(conn, settings, market, http_kw, capsys):
    from dataclasses import replace
    assert not doctor.run(replace(settings, kis_app_key=None, dart_key=None), conn, D, http_kw)
    out = capsys.readouterr().out
    assert "✓ 공공데이터 주식시세" in out and "✗ OpenDART 공시" in out and "✗ 한국투자증권" in out


def test_missing_key_fails_only_its_own_jobs(conn, settings, market, http_kw):
    from dataclasses import replace
    c = Collector(conn, replace(settings, dart_key=None), now=lambda: at(D, "07:30").replace(tzinfo=KST), http_kw=http_kw)
    assert not c.prep()
    rows = conn.execute("SELECT job, status FROM job_run ORDER BY job").fetchall()
    assert {r["job"]: r["status"] for r in rows} == {"master": "OK", "disclosures": "FAILED"}
