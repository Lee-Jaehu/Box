"""변동 원인 가운데 숫자 부분: 움직임 나누기, 알람 규칙, 저녁에 준비하는 자료. AI는 tests/test_why.py에서 본다."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import pairwise

import moving
import numpy as np
import psycopg
import pytest
from fake import ACCOUNT, is_open
from moving import DAY, A, B, C, at, quote

from stockdash import cal, collect, feeds, pins
from stockdash.brain import split
from stockdash.http import ApiError
from stockdash.jobs import Collector
from stockdash.watch import Watcher


@pytest.fixture
def world(conn, settings, fake):
    base = moving.fill(conn, settings)
    fake.feeds.codes["FX@KRW"] = round(base["won"] * 1.01, 4)
    fake.moves = {"0001": 0.01, "1001": 0.005, "0013": 0.03}
    return base


def minute(c, hhmm):
    m = split.Minute(c)
    return m, m.step(cal.get(c.conn, DAY), at(hhmm))


def last(conn, s):
    return conn.execute("SELECT * FROM move_minute WHERE symbol = %s ORDER BY at DESC LIMIT 1", (s,)).fetchone()


# ───────────── 나누기 ─────────────
def test_planted_sensitivities_come_back(conn, world):
    for s, t in moving.TRUE.items():
        f = split.fit(conn, s, DAY)
        assert f["as_of"] < DAY and f["index_code"] == "KOSPI" and f["sd"] == pytest.approx(t["sd"], rel=0.3)
        assert f["market"] == pytest.approx(t["market"], abs=0.25)
        if s != C:
            assert f["sector"] == pytest.approx(t["sector"], abs=0.3) and f["sector_market"] == pytest.approx(1.1, abs=0.1)
    assert split.fit(conn, A, DAY)["betas"] == {"USDKRW": -0.5} and split.fit(conn, B, DAY)["betas"] == {}
    assert split.fit(conn, C, DAY)["sector_code"] is None                       # 업종을 모르면 시장으로만 나눈다


def test_parts_add_up_and_the_planted_shock_stays_unexplained(conn, collector, world):
    """시장 1%, 업종은 시장을 뺀 1.9%, 환율 1%, 여기에 이유 모를 4%를 얹는다."""
    planted = 1.3 * 0.01 + 0.7 * (0.03 - 1.1 * 0.01) - 0.5 * np.log(1.01) + 0.04
    now = at("11:24")
    quote(conn, now, world, a=planted, b=0.9 * 0.01 + 1.1 * 0.019)
    minute(collector(now.replace(tzinfo=None)), "11:24")
    a, b = last(conn, A), last(conn, B)
    for r in (a, b):
        assert r["why"] is None and abs(r["total"] - r["market"] - r["sector"] - r["factor_sum"] - r["rest"]) < 1e-9
    assert a["rest"] == pytest.approx(0.04, abs=0.008) and abs(b["rest"]) < 0.008
    assert a["factors"]["USDKRW"]["move"] == pytest.approx(np.log(1.01), abs=1e-4) and a["factor_sum"] < 0
    f, share = split.fit(conn, A, DAY), 0.2 + 0.8 * 144 / 390
    assert a["z"] == pytest.approx(a["rest"] / (f["sd"] * share ** 0.5), rel=0.01)


def test_missing_sources_stop_only_what_needs_them(conn, collector, world, fake):
    pins.add(conn, C, False)
    now = at("11:24")
    quote(conn, now, world, a=0.05, b=0.05, c=0.05)
    fake.feeds.codes["FX@KRW"] = ""
    minute(collector(now.replace(tzinfo=None)), "11:24")
    assert last(conn, A)["why"] == "원·달러 환율을 받지 못했어요" and last(conn, A)["rest"] is None and last(conn, A)["total"] == pytest.approx(0.05, abs=1e-4)
    assert last(conn, B)["rest"] is not None and last(conn, C)["rest"] is not None and last(conn, C)["sector"] == 0
    del fake.moves["0013"]
    fake.moves["0014"] = 0.01
    quote(conn, now := at("11:25"), world, a=0.05, b=0.05, c=0.05)
    minute(collector(now.replace(tzinfo=None)), "11:25")
    assert last(conn, B)["why"] == "업종 지수를 받지 못했어요" and last(conn, C)["rest"] is not None
    assert not conn.execute("SELECT 1 FROM move WHERE symbol = %s", (A,)).fetchone()          # 나누지 못했으면 이유도 찾지 않는다


def test_days_that_cannot_be_divided_say_why(conn, collector, world):
    now = at("11:24")
    quote(conn, now, {"last": {**world["last"], A: world["last"][A] / 2}}, a=0.0, b=0.01)    # 기준가가 어제 종가와 다르다
    conn.execute("UPDATE quote_now SET volume = 0 WHERE symbol = %s", (B,))
    minute(collector(now.replace(tzinfo=None)), "11:24")
    assert "기준가가 바뀐 날" in last(conn, A)["why"] and last(conn, B)["why"] == "오늘 거래가 없어요"
    quote(conn, at("11:20"), world, a=0.05)                                                   # 멈춘 가격은 나누지 않는다
    minute(collector(datetime(2026, 12, 29, 11, 26)), "11:26")
    assert last(conn, A)["at"] == now


def test_short_history_and_late_close_are_not_divided(conn, world):
    assert split.fit(conn, "999999", DAY) == "어제 거래가 없던 종목이에요"
    assert split.fit(conn, A, cal.next_open(conn, DAY)) == "어제 종가를 아직 받지 못했어요"


def test_fit_uses_nothing_from_today(conn, settings, world):
    """설계 3.12절의 미래 정보 시험: 오늘 값을 크게 바꿔도 오늘 쓰는 계수는 같다."""
    before = dict(split.fit(conn, A, DAY))
    conn.execute("ALTER TABLE move_fit DISABLE TRIGGER USER")
    conn.execute("DELETE FROM move_fit")
    conn.execute("INSERT INTO sector_daily (code, trade_date, close) VALUES ('0013', %s, 99999)", (DAY,))
    conn.execute("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash) VALUES ('USDKRW', %s, 9999, 'x', 'kis', 1, 'x')", (DAY,))
    from stockdash import db
    db.save_index(conn, [{"source": "KIS", "trade_date": DAY, "index_code": "KOSPI", "open": 1, "close": 99999}])
    db.save_prices(conn, [{"source": "KIS", "trade_date": DAY, "symbol": A, "name": "x", "market": "KOSPI", "open": 1, "high": 1, "low": 1, "close": 99999, "diff": 1, "volume": 1,
                           "value": 1, "shares": 1, "ex_code": "00"}])
    assert dict(split.fit(conn, A, DAY)) == before


# ───────────── 언제 이유를 찾나 ─────────────
def rule(rest, hhmm, past=(), z=None, sd=0.02, usual=0.5):
    day = {"open_at": at("09:00"), "close_at": at("15:30")}
    return split.crossed({"rest": rest, "z": z if z is not None else rest / (sd * usual ** 0.5)}, sd, usual, at(hhmm), day, [{"at": at(t), "rest": r} for t, r in past])


def test_when_to_look_for_a_reason():
    assert rule(0.06, "11:00") and rule(-0.06, "11:00")
    assert not rule(0.045, "11:00")                                            # 문턱 3.5배에 못 미침
    assert not rule(0.06, "09:09") and rule(0.06, "09:10")                     # 개장 10분
    assert not rule(0.015, "09:20", usual=0.02) and rule(0.021, "09:20", usual=0.02)   # 하루 고유 변동보다 작으면 부르지 않는다
    assert not rule(0.10, "11:30", [("11:00", 0.06)]) and rule(0.12, "11:30", [("11:00", 0.06)])    # 한 시간 안에는 문턱만큼 더
    assert not rule(0.07, "12:30", [("11:00", 0.06)]) and rule(0.09, "12:30", [("11:00", 0.06)])    # 넘은 채로 머무는 것은 같은 움직임이다
    assert rule(-0.06, "11:20", [("11:00", 0.06)])                             # 반대로 크게 뒤집히면 새 일이다
    assert not rule(0.30, "14:00", [("13:00", 0.2), ("12:00", 0.1), ("11:00", 0.06)])   # 하루 세 번
    assert not split.crossed({"rest": 0.5, "z": None}, 0.02, 0.5, at("11:00"), {"open_at": at("09:00"), "close_at": at("15:30")}, [])   # 평소의 크기를 모르면 부르지 않는다


def test_alarm_is_written_once_and_threshold_can_move(conn, collector, world):
    for i, hhmm in enumerate(("11:20", "11:21", "11:22")):
        now = at(hhmm)
        quote(conn, now, world, a=0.08 + i / 1000, b=0.03)
        _, found = minute(collector(now.replace(tzinfo=None)), hhmm)
        assert len(found) == (i == 0)
    m = conn.execute("SELECT * FROM move").fetchone()
    assert m["symbol"] == A and m["threshold"] == 3.5 and abs(m["z"]) > 3.5
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE move SET z = 9")
    conn.execute("INSERT INTO app_meta VALUES ('move_threshold', '9.5')")
    assert split.threshold(conn) == 9.5


def test_quiet_market_rarely_rings():
    """아무 일이 없는 날 30종목을 1분마다 볼 때 울리는 횟수. 설계에 적은 하루 한 번 안팎이어야 한다."""
    rng, day = np.random.default_rng(1), {"open_at": at("09:00"), "close_at": at("15:30")}
    share, rings, days = np.linspace(0.2, 1, 391), 0, 60
    size = np.sqrt(np.diff(share, prepend=0))
    for _ in range(days):
        z = np.cumsum(rng.standard_t(4, (30, 391)) / 2 ** 0.5 * size, axis=1)
        for path in z:
            past = []
            for k in np.flatnonzero(np.abs(path) / share ** 0.5 >= split.THRESHOLD):
                now = day["open_at"] + timedelta(minutes=int(k))
                row = {"rest": path[k] * 0.02, "z": path[k] / share[k] ** 0.5}
                if split.crossed(row, 0.02, share[k], now, day, past):
                    past.insert(0, {"at": now, "rest": row["rest"]})
            rings += len(past)
    assert rings / days < 1.5


# ───────────── 장중에 받는 값 ─────────────
def test_sector_reply_with_wrong_fields_stops(collector, fake):
    c = collector(at("11:00").replace(tzinfo=None))
    got = feeds.sectors(c.kis, "KOSPI")
    assert got["0001"] == pytest.approx(0.01) and got["0013"] == pytest.approx(0.02)
    fake.moves["0013"] = 0.5                                                   # 하루에 50% 움직이는 업종은 없다
    with pytest.raises(ApiError, match="제한폭"):
        feeds.sectors(c.kis, "KOSPI")


def test_new_filings_stop_at_the_known_one_and_keep_the_time(conn, collector, fake, settings):
    moving.fill(conn, settings, days=130)
    row = lambda n, title, cls="Y": {"rcept_no": f"20261229{n:06}", "stock_code": A, "corp_code": "00000001", "report_nm": title, "rcept_dt": "20261229", "corp_cls": cls}
    fake.filings = [row(i, f"공시{i}") for i in range(1, 251)]
    assert collect.new_filings(collector(datetime(2026, 12, 29, 9, 1))) == 250
    fake.filings += [row(251, "단일판매ㆍ공급계약체결"), row(900, "코스닥 공시", "K")]
    fake.log.clear()
    assert collect.new_filings(collector(datetime(2026, 12, 29, 11, 21))) == 2
    assert len([r for r in fake.log if "list.json" in r.url.path]) == 2          # 시장마다 한 쪽만 본다
    r = conn.execute("SELECT * FROM disclosure WHERE rcept_no = '20261229000251'").fetchone()
    assert r["received_at"] == at("11:21") and r["usable_from"] > DAY
    assert conn.execute("SELECT value FROM app_meta WHERE key = 'heard_filings'").fetchone()["value"].startswith("2026-12-29T11:21")


def test_disclosure_text_is_plain(collector, fake):
    fake.documents["1"] = "<DOCUMENT><STYLE>p{}</STYLE><TITLE>단일판매</TITLE><TABLE><TR><TD>계약금액(원)</TD><TD>412,034,000,000</TD></TR></TABLE><P>상대방 &amp; 기간</P></DOCUMENT>"
    d = collector(at("11:00").replace(tzinfo=None)).dart
    assert d.document("1") == "단일판매\n계약금액(원) 412,034,000,000\n상대방 & 기간"
    with pytest.raises(ApiError, match="014"):
        d.document("2")


def test_watch_divides_every_minute_and_survives_failures(conn, collector, world, fake, settings):
    fake.held.clear()
    fake.hold(A, 1, 1000, round(world["last"][A] * 1.06))
    for s, r in ((A, 1.06), (B, 1.01)):
        fake.quotes[s] = (round(world["last"][s] * r), round(world["last"][s]))
    fake.filings = [{"rcept_no": "20261229000001", "stock_code": A, "corp_code": "1", "report_nm": "공시", "rcept_dt": "20261229", "corp_cls": "Y"}]
    fake.feeds.news = [(datetime(2026, 12, 29, 11, 10), "가상전자 소식", [A])]
    now = [at("11:24")]
    w = Watcher(Collector(conn, replace(settings, kis_account=ACCOUNT), lambda: now[0], collector(datetime(2026, 12, 29))._http_kw))
    assert w.step() == 10
    assert last(conn, A)["at"] == now[0] and last(conn, A)["rest"] is not None and last(conn, B) is not None
    assert conn.execute("SELECT count(*) AS n FROM disclosure").fetchone()["n"] == 1 and conn.execute("SELECT count(*) AS n FROM news_title").fetchone()["n"] == 1
    now[0] += timedelta(seconds=10)
    w.step()
    assert last(conn, A)["at"] == at("11:24")                                  # 1분이 지나야 다시 나눈다
    fake.moves = {"0001": 0.01, "1001": 0.01}                                  # 업종 지수가 비어서 오는 날
    now[0] += timedelta(minutes=1)
    assert w.step() == 10
    assert last(conn, A)["why"] == "지수를 받지 못했어요"
    assert conn.execute("SELECT at FROM account_now").fetchone()["at"] == now[0] and conn.execute("SELECT at FROM quote_now WHERE symbol = %s", (A,)).fetchone()["at"] == now[0]


# ───────────── 저녁 ─────────────
def test_evening_builds_the_shape_of_a_day(conn, collector, settings, fake):
    moving.fill(conn, settings, days=130)
    conn.execute("ALTER TABLE move_shape DISABLE TRIGGER USER")
    conn.execute("DELETE FROM move_shape")
    c = collector(datetime(2026, 12, 28, 22, 5))
    rng, days = np.random.default_rng(3), cal.open_days(conn, date(2026, 9, 28), date(2026, 12, 28))[-60:]
    price = {(r["symbol"], r["trade_date"]): r for r in conn.execute("SELECT symbol, trade_date, close::float8 AS close, (close - diff)::float8 AS base FROM price_raw")}
    for s in (A, B, C):
        for d in days:
            p = price[s, d]
            wide = np.concatenate([rng.normal(0, 0.009, 1), rng.normal(0, 0.0008, 380)]).cumsum()
            wide += np.linspace(0, 1, 381) * (np.log(p["close"] / p["base"]) - wide[-1])      # 하루의 끝은 그날 종가와 같다
            fake.minutes[s, d] = {f"{9 + i // 60:02}{i % 60:02}00": round(p["base"] * np.exp(x)) for i, x in enumerate(wide)}
    conn.execute("UPDATE account_now SET body = jsonb_set(body, '{holdings}', '[]')")
    assert split.sector_closes(c)["sectors"] == 1
    out = split.paths(c)
    assert out["saved"] == 180 and not out["odd"]
    assert split.paths(c)["saved"] == 0                                        # 받은 날은 다시 받지 않는다
    with pytest.raises(Exception, match="300개"):
        split.shape(conn, date(2026, 12, 28))
    with conn.cursor() as cur:                                                 # 종목이 더 있는 것처럼 늘린다
        cur.execute("INSERT INTO day_path SELECT symbol || 'x', trade_date, (SELECT array_agg(x * 1.5 ORDER BY o) FROM unnest(path) WITH ORDINALITY u(x, o)) FROM day_path")
    split.shape(conn, date(2026, 12, 28))
    share = conn.execute("SELECT share FROM move_shape").fetchone()["share"]
    assert share[-1] == 1 and all(b >= a for a, b in pairwise(share)) and 0.05 < share[0] < 0.9


def test_wrong_day_of_minute_bars_is_not_kept(conn, collector, settings, fake):
    moving.fill(conn, settings, days=130)
    d = date(2026, 12, 28)
    for s in (A, B, C):
        fake.minutes[s, d] = {f"{9 + i // 60:02}{i % 60:02}00": 10 for i in range(380)}       # 종가와 다른 값
    with pytest.raises(Exception, match="쓸 수 없습니다"):
        split.paths(collector(datetime(2026, 12, 28, 22, 5)))
    assert conn.execute("SELECT count(*) AS n FROM day_path").fetchone()["n"] == 0 and is_open(d)
