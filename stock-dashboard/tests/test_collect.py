"""분석엔진 A단계: 매일 쌓기, 되받을 수 있는 첫날, 과거 받기, 실험 개수."""

from datetime import date, datetime, timedelta

import psycopg
import pytest
from fake import is_open, master_line

from stockdash import cal, collect, db, feeds, jobs
from stockdash.config import KST, load_hours
from stockdash.http import ApiError
from stockdash.model import trials

DAY = date(2026, 12, 28)               # 월요일. 25일은 휴장
NIGHT = datetime(2026, 12, 28, 21, 10)
STOCKS = ["000010", "000020", "000030"]


def calendar(conn, settings, start, end):
    days = {start + timedelta(i): is_open(start + timedelta(i)) for i in range((end - start).days + 1)}
    cal.save_days(conn, days, load_hours(settings.hours_file), "시험")


@pytest.fixture
def ready(conn, settings, fake):
    """종목 셋, 우선주 하나, ETF 둘이 있는 날 밤"""
    calendar(conn, settings, date(2026, 11, 2), date(2027, 1, 15))
    row = {"is_spac": False, "is_preferred": False, "is_halted": False, "is_delisting": False, "is_managed": False,
           "warn_code": "00", "overheat_code": "0", "listed_on": date(2010, 1, 1), "market": "KOSPI", "isin": "x", "sector": "0013"}
    db.save_master(conn, DAY, [{**row, "symbol": s, "name": f"가상 {s}", "group_code": "ST"} for s in STOCKS]
                   + [{**row, "symbol": "000015", "name": "가상우", "group_code": "ST", "is_preferred": True}]
                   + [{**row, "symbol": s, "name": "가상 ETF", "group_code": "EF"} for s in ("100010", "100020")])
    fake.feeds.today = DAY
    fake.feeds.estimates = {"000010": "3022313", "000020": "661930"}
    fake.feeds.etfs = {"100010": 5_000_000, "100020": 120_000}
    fake.feeds.news = [(datetime(2026, 12, 28, 9, 0, 0) + timedelta(minutes=5 * i), f"가상 제목 {i}", ["000010"])
                       for i in range(100)]
    return fake


def n(conn, table, where="true"):
    return conn.execute(f"SELECT count(*) AS n FROM {table} WHERE {where}").fetchone()["n"]


def jobs_of(conn):
    return {r["job"]: r for r in conn.execute("SELECT DISTINCT ON (job) * FROM job_run ORDER BY job, started_at DESC")}


def tomorrow(fake, day):
    fake.feeds.today = day
    return datetime(day.year, day.month, day.day, 21, 10)


# ───────────── 매일 쌓기 ─────────────
def test_a_night_of_collecting(conn, collector, ready):
    assert collect.collect(collector(NIGHT))
    got = conn.execute("SELECT * FROM flow_investor WHERE symbol = '000010' ORDER BY trade_date DESC LIMIT 1").fetchone()
    k = DAY.toordinal() % 97 + 1
    assert (got["trade_date"], got["frgn_qty"], got["orgn_qty"], got["prsn_qty"], got["fund_qty"], got["volume"]) \
        == (DAY, 10 * k, -4 * k, -6 * k, k, 100_000)
    # 신용은 결제일로 묻고 매매일로 저장한다. 28일까지 결제된 것은 23일 매매분이다
    credit = conn.execute("SELECT * FROM flow_credit ORDER BY trade_date DESC LIMIT 1").fetchone()
    assert (credit["trade_date"], credit["settle_date"], float(credit["left_rate"])) == (date(2026, 12, 23), DAY, 1.25)
    assert {r["symbol"] for r in conn.execute("SELECT DISTINCT symbol FROM flow_loan")} == set(STOCKS)  # 우선주는 뺀다
    detail = {k: v["detail"] for k, v in jobs_of(conn).items()}
    assert detail["flow_investor"]["latest"] == "2026-12-28" and detail["flow_loan"]["latest"] == "2026-12-24"
    assert (detail["estimate"]["saved"], detail["estimate"]["empty"]) == (2, 1)
    assert conn.execute("SELECT body #>> '{output2,0,data1}' AS v FROM estimate_raw WHERE symbol = '000010'"
                        ).fetchone()["v"] == "3022313.0"
    assert [r["shares"] for r in conn.execute("SELECT shares FROM etf_daily ORDER BY symbol")] == [5_000_000, 120_000]
    # 하루가 두 번 돌아도 행이 늘지 않고, 이미 끝난 조회는 다시 부르지 않는다
    before, calls = n(conn, "flow_short"), len(ready.log)
    assert collect.collect(collector(NIGHT + timedelta(minutes=40)))
    assert n(conn, "flow_short") == before and not any("daily-short-sale" in str(r.url) for r in ready.log[calls:])
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("DELETE FROM estimate_raw")


def test_macro_keeps_zero_rates_and_drops_empty_cells(conn, collector, ready):
    assert collect.collect(collector(NIGHT))
    v = {r["series"]: r for r in conn.execute("SELECT DISTINCT ON (series) * FROM macro_latest ORDER BY series, obs_date DESC")}
    assert float(v["US10Y_REAL"]["value"]) == 0 and float(v["US2Y"]["value"]) == 3.51  # 재무부의 0은 진짜 0%다
    assert v["USDKRW"]["obs_date"] == date(2026, 12, 25) and float(v["RATE_0101"]["value"]) == 2.91
    assert v["FUND_CUST_DPMN_AMT"]["obs_date"] == date(2026, 12, 23) and "FUND_STTP_AMT" not in v  # 0은 안 나온 값이다


def test_estimates_grow_only_when_changed(conn, collector, ready):
    collect.collect(collector(NIGHT))
    ready.feeds.estimates["000010"] = "3100000"
    assert collect.collect(collector(tomorrow(ready, date(2026, 12, 29))))
    assert [(r["symbol"], r["revision"]) for r in conn.execute("SELECT * FROM estimate_raw ORDER BY 1, 3")] \
        == [("000010", 1), ("000010", 2), ("000020", 1)]
    assert n(conn, "job_run", "job = 'estimate' AND status = 'OK'") == 2      # 바뀌지 않은 날도 확인했다는 기록


def test_corrections_become_new_revisions_and_gaps_heal(conn, collector, ready):
    collect.collect(collector(NIGHT))
    # 이틀 멈췄다가 다시 켜면 빠진 날이 함께 들어온다
    ready.feeds.fix[("short", "000010", DAY)] = {"ssts_cntg_qty": "77"}
    assert collect.collect(collector(tomorrow(ready, date(2026, 12, 30))))
    rows = conn.execute("SELECT trade_date, short_qty, revision FROM flow_short WHERE symbol = '000010' AND trade_date >= %s "
                        "ORDER BY 1, 3", (DAY,)).fetchall()
    assert [(r["trade_date"].day, r["revision"]) for r in rows] == [(28, 1), (28, 2), (29, 1), (30, 1)]
    assert rows[1]["short_qty"] == 77


def test_before_the_close_only_finished_days_are_saved(conn, collector, ready):
    """장중이나 다음 날 아침에 돌려도 덜 찬 오늘 값을 저장하지 않는다. ETF 주수는 지난 날 것으로 적지 않는다."""
    ready.feeds.today = date(2026, 12, 29)
    assert not collect.collect(collector(datetime(2026, 12, 29, 10, 0)))
    assert conn.execute("SELECT max(trade_date) AS d FROM flow_investor").fetchone()["d"] == DAY
    j = jobs_of(conn)
    assert j["etf"]["status"] == "FAILED" and j["etf"]["detail"]["not_ready"] and n(conn, "etf_daily") == 0
    assert j["estimate"]["run_date"] == DAY and n(conn, "alert_log") == 0


def test_misread_columns_stop_the_job(conn, collector, ready, monkeypatch):
    monkeypatch.setattr(collect, "symbols_now", lambda c, common: [f"{i:05d}0" for i in range(1, 11)])
    for i in range(1, 11):
        ready.feeds.fix[("investor", f"{i:05d}0", DAY)] = {"frgn_ntby_qty": "900000"}
    c = collector(NIGHT)
    for _ in range(2):                 # 21:50에 다시 돌려도 성공으로 바뀌지 않는다
        assert not c.run("flow_investor", DAY, lambda: collect.flows(c, "investor", DAY), once=True)
        assert "거래량과 맞지 않습니다" in jobs_of(conn)["flow_investor"]["detail"]["error"]
    assert n(conn, "flow_investor", "frgn_qty > volume") == 0
    ready.feeds.fix = {}
    assert c.run("flow_investor", DAY, lambda: collect.flows(c, "investor", DAY), once=True)
    assert n(conn, "flow_investor", "trade_date = '2026-12-28'") == 10


def test_fill_retries_the_misread_symbols(conn, collector, market20):
    fake, _ = market20
    wrong = [f"0{i:04d}0" for i in range(1, 8)]
    fake.feeds.fix = {("short", s, DAY): {"ssts_cntg_qty": "900000"} for s in wrong}
    c = collector(NIGHT)
    for _ in range(2):
        assert not c.run("history_short", DAY, lambda: collect.fill_flow(c, "short", DAY))
        assert "거래량과 맞지 않습니다" in jobs_of(conn)["history_short"]["detail"]["error"]
    fake.feeds.fix = {}
    assert c.run("history_short", DAY, lambda: collect.fill_flow(c, "short", DAY))
    assert n(conn, "flow_short", "trade_date = '2026-12-28'") == 15      # 상장폐지된 다섯은 빠진다


def test_mass_blank_is_not_a_finished_day(conn, collector, ready):
    collect.collect(collector(NIGHT))
    ready.feeds.estimates = {}
    c = collector(tomorrow(ready, date(2026, 12, 29)))
    for _ in range(2):                 # 다시 돌려도 '확인함'으로 넘어가지 않는다
        assert not c.run("estimate", c.today, lambda: collect.estimates(c, c.today), once=True)
    assert "비었습니다" in jobs_of(conn)["estimate"]["detail"]["error"]


def test_failed_symbols_are_retried(conn, collector, ready, monkeypatch):
    real, bad = feeds.flow, {"000020"}

    def flaky(kis, kind, symbol, end, start=None):
        if symbol in bad:
            raise ApiError("OPSQ0001", "가짜 실패")
        return real(kis, kind, symbol, end, start)
    monkeypatch.setattr(feeds, "flow", flaky)
    c = collector(NIGHT)
    assert not c.run("flow_loan", DAY, lambda: collect.flows(c, "loan", DAY), once=True)
    bad.clear()
    assert c.run("flow_loan", DAY, lambda: collect.flows(c, "loan", DAY), once=True)
    assert jobs_of(conn)["flow_loan"]["detail"]["symbols"] == 1 and n(conn, "flow_loan", "symbol = '000020'") > 5


def test_one_blocked_source_does_not_stop_the_others(conn, collector, ready):
    ready.feeds.broken = {"treasury"}
    c = collector(NIGHT)
    assert not c.run("macro", DAY, lambda: collect.macro(c))
    assert "미국 국채금리" in jobs_of(conn)["macro"]["detail"]["error"]
    assert n(conn, "macro_raw", "series = 'USDKRW'") > 5


# ───────────── 뉴스 ─────────────
def test_news_continues_where_it_stopped(conn, collector, ready):
    at = datetime(2026, 12, 28, 17, 30)
    assert collect.collect_news(collector(at)) and n(conn, "news_title") == 100      # 40개씩 세 쪽
    ready.feeds.news += [(datetime(2026, 12, 28, 17, 40, 1), "나중 제목", ["000010", "000020"])]
    calls = len(ready.log)
    assert collect.collect_news(collector(at + timedelta(hours=1)))
    assert n(conn, "news_title") == 101 and len(ready.log) - calls == 1
    r = conn.execute("SELECT * FROM news_title ORDER BY at DESC LIMIT 1").fetchone()
    assert r["symbols"] == ["000010", "000020"] and r["at"].astimezone(KST).hour == 17


def test_news_gap_is_reported(conn, collector, ready):
    collect.collect_news(collector(datetime(2026, 12, 28, 17, 30)))
    ready.feeds.news_from = datetime(2026, 12, 30, 9, 0)      # 서버가 그 앞의 제목을 더는 주지 않는다
    ready.feeds.news += [(datetime(2026, 12, 30, 9, 30), "이틀 뒤 제목", [])]
    assert collect.collect_news(collector(datetime(2026, 12, 30, 10, 0)))
    assert jobs_of(conn)["news"]["detail"]["gap"] == ["2026-12-28", "2026-12-30"]
    assert "비었습니다" in conn.execute("SELECT message FROM alert_log").fetchone()["message"]


def test_many_titles_in_one_second_do_not_loop(conn, collector, ready):
    same = datetime(2026, 12, 28, 8, 0, 0)
    ready.feeds.news = [(same, f"동시에 {i}", []) for i in range(60)] + [(datetime(2026, 12, 28, 7, 0), "앞 제목", [])]
    assert collect.collect_news(collector(datetime(2026, 12, 28, 9, 0)))
    assert n(conn, "news_title", "title = '앞 제목'") == 1


def test_news_that_ignores_the_time_is_an_error(conn, collector, ready, monkeypatch):
    page = [{"srno": str(i), "at": datetime(2026, 12, 28, 9, i, tzinfo=KST), "title": "t", "provider": "", "source": "",
             "symbols": []} for i in range(9, 0, -1)]
    monkeypatch.setattr(feeds, "news", lambda kis, at=None: page)
    assert not collect.collect_news(collector(datetime(2026, 12, 28, 10, 0)))
    assert "무시합니다" in jobs_of(conn)["news"]["detail"]["error"] and n(conn, "news_title") == 0


# ───────────── 되받을 수 있는 첫날 ─────────────
@pytest.mark.parametrize("start", [date(2019, 5, 1), date(2020, 1, 2), date(2020, 3, 17), date(2023, 7, 4), date(2026, 12, 1)])
def test_first_day_finds_the_first_month(start):
    asked = []

    def has(end):
        asked.append(end)
        first = max(start, end - timedelta(days=40))
        return first if first <= end else None
    got = collect.first_day(has, collect.START_BY, DAY)
    assert (got <= collect.START_BY) if start <= collect.START_BY else (got == start)
    assert len(asked) <= 9
    assert collect.first_day(lambda d: None, collect.START_BY, DAY) is None


@pytest.fixture
def market20(conn, settings, ready):
    """2020년 1월에 거래하던 20종목. 다섯은 그 뒤 상장폐지됐다."""
    calendar(conn, settings, date(2019, 12, 1), date(2026, 11, 1))
    gone = {f"9{i:04d}0"[-6:].replace("9", "1", 1): date(2021 + i, 6, 30) for i in range(5)}
    rows = []
    for i in range(15):
        rows += [(f"0{i + 1:04d}0", d, 20 - i) for d in (date(2020, 1, 2), date(2020, 1, 3), DAY)]
    for i, (s, last) in enumerate(gone.items()):
        rows += [(s, d, 14.5 - i) for d in (date(2020, 1, 2), date(2020, 1, 3), last)]
        ready.feeds.span[s] = (date(2010, 1, 4), last)
    db.save_prices(conn, [{"source": "DATA_GO_KR", "trade_date": d, "symbol": s, "name": f"가상 {s}", "market": "KOSPI",
                           "open": 1000, "high": 1000, "low": 1000, "close": 1000, "diff": 0, "volume": 1000,
                           "value": int(v * 1e9), "shares": 10**7, "ex_code": None} for s, d, v in rows])
    return ready, list(gone)


def test_history_decides_eight_only_when_everything_reaches_2020(conn, collector, market20):
    fake, gone = market20
    lines = []
    assert collect.history(collector(NIGHT), lines.append)
    row = conn.execute("SELECT * FROM history_check").fetchone()
    assert row["trials"] == 8 and collect.decided(conn) == 8
    groups = [r["group"] for r in row["detail"]["rows"] if r["kind"] == "credit"]
    assert (groups.count("큰 종목"), groups.count("상장폐지"), groups.count("비슷한 종목")) == (2, 5, 5)
    # 살아남은 종목만 이력이 있으면 빈칸이 상장폐지를 미리 알려 준다
    for s in gone[:2]:
        fake.feeds.first[("loan", s)] = None
    assert collect.history(collector(NIGHT), lines.append) and collect.decided(conn) == 6
    assert any("상장폐지 3/5" in x for x in lines)
    # 유가만 짧아도 6개다
    fake.feeds.first, fake.feeds.codes = {}, {k: v for k, v in fake.feeds.codes.items() if k != "WTIF"}
    assert collect.history(collector(NIGHT), lines.append) and collect.decided(conn) == 6
    assert "WTI 원유: 자료 없음부터" in lines[-2]


def test_wrong_kind_is_not_a_short_history(conn, collector, settings, market20, http_kw, capsys):
    """원유의 구분이 틀려 자료가 안 온 것을 '이력이 짧다'로 보고 실험을 6개로 정하면 안 된다"""
    fake, _ = market20
    fake.feeds.kinds |= {"WTIF": "S", "LMECOC": "S"}
    lines = []
    assert not collect.history(collector(NIGHT), lines.append) and collect.decided(conn) is None
    assert any("WTI에서 kind를 S로" in x for x in lines) and any("COPPER에서 kind를 S로" in x for x in lines)
    # 매일 받지 않고 물어보기만 하는 계열은 실험 수에 영향을 주지 않는다
    fake.feeds.kinds.pop("WTIF")
    assert collect.history(collector(NIGHT), lines.append) and collect.decided(conn) == 8
    from stockdash import doctor
    fake.feeds.kinds["SOX"] = "S"
    doctor.run(settings, conn, DAY, http_kw)
    assert "SOX에서 kind를 S로" in capsys.readouterr().out


def test_history_does_not_decide_when_a_call_fails(conn, collector, market20):
    fake, _ = market20
    fake.feeds.broken = {"daily-loan-trans"}
    assert not collect.history(collector(NIGHT), lambda s: None)
    assert collect.decided(conn) is None


def test_short_history_is_dated(conn, collector, market20):
    fake, _ = market20
    fake.feeds.first["credit"] = date(2023, 7, 4)
    collect.history(collector(NIGHT), lambda s: None)
    rows = conn.execute("SELECT detail FROM history_check").fetchone()["detail"]["rows"]
    big = next(r for r in rows if r["kind"] == "credit" and r["group"] == "큰 종목")
    # 신용은 결제일로 묻기 때문에 첫 달의 앞 며칠은 다음 달에 물었을 때 나온다
    assert date(2023, 7, 4) <= date.fromisoformat(big["first"]) <= date(2023, 7, 6)


def test_trials_follow_the_decision(conn, collector, market20):
    for kind in ("LEAK", "SHUFFLE", "REPEAT", "RULE"):
        trials.save_check(conn, kind, True, {"per_day": {}}, "h")
    with pytest.raises(RuntimeError, match="stockdash history"):
        trials.register(conn)
    collect.history(collector(NIGHT), lambda s: None)
    with pytest.raises(RuntimeError, match="8개로 정했습니다"):
        trials.register(conn)
    assert trials.registered(conn) == []
    conn.execute("INSERT INTO history_check (trials, detail) VALUES (6, '{}')")
    assert len(trials.register(conn)) == 6
    # 등록한 뒤에는 다시 점검해도 개수가 바뀌지 않는다
    assert collect.history(collector(NIGHT), lambda s: None) and collect.decided(conn) == 6


# ───────────── 과거 받기 ─────────────
def test_fill_reaches_the_first_day_and_continues(conn, collector, market20, monkeypatch):
    fake, gone = market20
    keep = {"000010", gone[0]}
    fake.companies = {f"{i:08}": f"0{i + 1:04d}0" for i in range(15)} | {"00000099": gone[0]}
    fake.report("00000099", gone[0], 2019, "11011", "20200330000001", 5000)
    monkeypatch.setattr(collect, "is_common_by_rule", lambda s, name: s in keep)
    c = collector(NIGHT)
    conn.execute("INSERT INTO history_check (trials, detail) VALUES (8, '{}')")
    real, calls = feeds.flow_back, []

    def stop_midway(kis, kind, symbol, end, first):
        for i, step in enumerate(real(kis, kind, symbol, end, first)):
            if kind == "credit" and symbol == "000010" and i == 3 and not calls:
                calls.append(1)
                raise KeyboardInterrupt
            yield step
    monkeypatch.setattr(feeds, "flow_back", stop_midway)
    with pytest.raises(KeyboardInterrupt):
        collect.fill(c)
    assert 0 < n(conn, "flow_credit") < 200
    assert collect.fill(c)
    for kind in feeds.FLOWS:
        r = conn.execute(f"SELECT min(trade_date) AS a, count(*) AS n, count(DISTINCT trade_date) AS d FROM flow_{kind} "
                         "WHERE symbol = '000010'").fetchone()
        have = [d for d in fake.feeds.days(kind, "000010") if d >= date(2020, 1, 2)]
        assert r["a"] <= date(2020, 1, 2) and r["n"] == r["d"] and 0 <= r["d"] - len(have) + 2 <= 5, kind
        last = conn.execute(f"SELECT max(trade_date) AS d FROM flow_{kind} WHERE symbol = %s", (gone[0],)).fetchone()["d"]
        assert date(2021, 6, 28) <= last <= date(2021, 6, 30)
    assert n(conn, "macro_latest", "series = 'USDKRW' AND obs_date < '2020-02-01'") > 15
    assert n(conn, "fin_report", f"symbol = '{gone[0]}' AND year = 2019") == 1          # 상장폐지된 회사의 재무 자료도 받는다
    calls = len(fake.log)
    assert collect.fill(c) and len(fake.log) == calls          # 다 받았으면 다시 부르지 않는다


# ───────────── 증거 ─────────────
def test_verify_wants_ten_days_without_a_gap(conn, collector, settings, market20, capsys):
    fake, _ = market20
    collect.history(collector(NIGHT), lambda s: None)
    fake.feeds.news = []
    days = cal.open_days(conn, date(2026, 12, 14), DAY)
    assert len(days) == 10
    for d in days:
        fake.feeds.news.append((datetime(d.year, d.month, d.day, 20, 0), f"{d} 제목", []))
        now = tomorrow(fake, d)
        assert collect.collect(collector(now)) and collect.collect_news(collector(now + timedelta(minutes=5)))
        if d == days[-2]:
            assert not collect.verify(conn, d, out=lambda s: None)     # 아직 아홉 날이다
    assert {k: v["missing"] for k, v in collect.missing(conn, DAY).items() if v["missing"]} == {}
    assert collect.verify(conn, DAY)
    assert "A단계를 끝내도 됩니다" in capsys.readouterr().out
    # 달력에 거래일이 하나 더 있었는데 그날 ETF를 못 받았다면 드러난다
    conn.execute("UPDATE trading_calendar SET is_open = true, open_at = %s, close_at = %s WHERE trade_date = '2026-12-25'",
                 (datetime(2026, 12, 25, 9, tzinfo=KST), datetime(2026, 12, 25, 15, 30, tzinfo=KST)))
    gaps = collect.missing(conn, DAY)
    assert gaps["ETF 유통 주수"]["missing"] == gaps["추정 실적"]["missing"] == [date(2026, 12, 25)]
    assert not collect.verify(conn, DAY, out=lambda s: None)


def test_verify_on_an_empty_database(conn, capsys):
    assert not collect.verify(conn, DAY)
    assert "✓" not in capsys.readouterr().out


def test_stopped_feed_is_missing_not_late(conn):
    opened = [date(2026, 12, 1) + timedelta(i) for i in range(20)]
    late = collect._gaps(opened, {d: 100 for d in opened[:-2]}, 10)
    assert late["missing"] == [] and late["last"] == opened[-3]
    assert len(collect._gaps(opened, {d: 100 for d in opened[:-6]}, 10)["missing"]) == 6
    half = {d: 100 for d in opened} | {opened[-4]: 60}
    assert collect._gaps(opened, half, 10)["missing"] == [opened[-4]]


def test_series_file_matches_the_design():
    s = {x.id: x for x in feeds.load_series()}
    assert {x.id for x in s.values() if x.trial} == {"USDKRW", "WTI", "SOX", "US10Y_REAL"}
    assert all(x.source in ("kis", "treasury") for x in s.values()) and len(s) == len(feeds.load_series())
    probes = {x.id for x in feeds.load_series(probe=True)} - set(s)
    assert probes == {"KTB3Y", "KTB10Y"} and {"COPPER", "GOLD"} <= set(s)
    assert jobs.FIRST_DAY < collect.START_BY


def test_doctor_suggests_symbols(conn, settings, ready, http_kw, capsys):
    from stockdash import doctor
    ready.master = {"KOSPI": master_line("000010", "가상", "KOSPI"), "KOSDAQ": master_line("000020", "가상", "KOSDAQ")}
    ready.add("005930", "가상", "KOSPI", date(2026, 12, 1), DAY)
    ready.feeds.etfs["069500"] = 1_000_000
    ready.feeds.estimates["005930"] = "100"
    ready.feeds.codes.pop("WTIF")
    doctor.run(settings, conn, DAY, http_kw)
    out = capsys.readouterr().out
    assert "✗ 한투 WTI 원유" in out and "WTIX(WTI 원유 WTI CRUDE)" in out
    for name in ("투자자별 매매", "공매도", "신용융자", "대차거래", "추정 실적", "ETF 유통 주수", "뉴스 제목", "예탁금",
                 "국내 금리", "미국 반도체 지수"):
        assert f"✓ 한투 {name}" in out, name
    assert "✓ 미국 재무부 금리" in out
