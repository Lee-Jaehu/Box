"""장중 감지. 조건이 정한 대로인지, 그 시각까지의 값만 쓰는지, 지난 시각의 감지를 끼워 넣을 수 없는지, 관계없는 시장에서 통과하지 않는지 본다."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from test_collect import calendar
from test_screen import LAST, cube

from stockdash import cal, mail, push
from stockdash.api import create_app
from stockdash.brain import example as market_example
from stockdash.config import KST
from stockdash.http import ApiError
from stockdash.model.rules import COST
from stockdash.surge import example, spot, spot_view, spotter

D = date(2027, 2, 25)
OPEN, CLOSE = datetime(2027, 2, 25, 9, 0, tzinfo=KST), datetime(2027, 2, 25, 15, 30, tzinfo=KST)
MIN = timedelta(minutes=1)
SPAN = {"trade_date": D, "open_at": OPEN, "close_at": CLOSE}


def flat(n=100, **kw):
    """모든 종목이 똑같이 움직이는 기준값. 20일 고점은 전일 종가보다 3% 위다."""
    col = {"adv": 1e9, "vol": 0.02, "top": 1.03} | kw
    return spot.Basis([f"{i:06}" for i in range(n)], [f"가상 {i}" for i in range(n)], *(np.full(n, col[k]) for k in ("adv", "vol", "top")), (np.arange(n) % 2).astype(float))


def calm(b, at):
    """그 시각까지 하루의 몫만큼 고르게 거래되고, 가격은 평균 0으로 조금씩 흩어진 시장"""
    n, part = len(b.symbols), (at - OPEN) / (CLOSE - OPEN)
    price = 10_000 * (1 + 0.01 * np.tile([-1.0, -1, 0, 0, 1, 1, 0, 0], n)[:n])
    return {"price": price, "base": np.full(n, 10_000.0), "high": np.maximum(price, 10_000), "low": np.minimum(price, 10_000), "value": b.adv * part}


def run(b, change, start=OPEN + MIN, minutes=120, every=MIN):
    """change(분, 값)으로 한 종목만 바꾼 하루"""
    d, hits = spot.Day(b, OPEN, CLOSE), []
    for k in range(minutes):
        at = start + k * every
        q = calm(b, at)
        change((at - OPEN) / MIN, q)
        hits += d.look(at, q)
    return hits


# ───────────── 조건 ─────────────
def burst(i, since, amount, price=10_000, high=None, low=None):
    def change(m, q):
        if m > since:
            q["value"][i] += amount
            q["price"][i], q["high"][i], q["low"][i] = price, high or max(price, 10_000), low or min(price, 10_000)
    return change


def test_each_rule_means_what_it_says():
    b = flat()
    # 10분 동안 전 종목은 하루의 10/390을 거래한다. 0.3일 치가 한꺼번에 몰리면 최근 10분은 약 12배다
    (h,) = run(b, burst(7, 60, 0.3e9))
    assert (h.rule, h.i, h.at) == ("quiet", 7, OPEN + 62 * MIN)                        # 61분에 처음 맞고 62분에 이어져 적는다
    assert h.detail["burst"] == pytest.approx(1 + 0.3 / (10 / 390), rel=0.01) and h.detail["times"] == pytest.approx(1 + 0.3 / (62 / 390), rel=0.01) and h.detail["ret"] == 0
    assert run(b, burst(7, 60, 0.15e9)) == []                                          # 6.9배뿐
    assert run(b, burst(7, 60, 0.3e9, high=10_500)) == []                              # 한 번 5%를 넘은 종목은 징후가 아니다
    # 20일 고점(10,300원) 위로 넘어선 종목. 하루 종일 그 위에 있었으면(저가가 고점보다 높으면) 돌파가 아니다
    (h,) = run(b, burst(7, 60, 0.2e9, 10_350))
    assert h.rule == "break" and h.price == 10_350 and h.detail["push"] > 1
    assert run(b, burst(7, 60, 0.2e9, 10_290)) == [] and run(b, burst(7, 60, 0.2e9, 10_350, low=10_310)) == []
    # 이미 오른 종목은 다른 조건으로 나눈다
    (h,) = run(b, burst(7, 60, 0.8e9, 10_700))
    assert h.rule == "risen" and not spot.RULES["risen"].early and spot.RULES["quiet"].early and spot.RULES["break"].early
    assert run(b, burst(7, 60, 0.1e9, 10_700)) == []                                   # 거래 없이 오른 것


def test_busy_market_is_not_a_signal():
    """시장 전체에 거래가 몰리거나 함께 움직이면 어느 종목도 감지하지 않는다."""
    def all_(m, q):
        if m > 60:
            q["value"] *= 8
            for k in ("price", "high", "low"):
                q[k] *= 1.045
    assert run(flat(), all_) == []


def test_when_it_looks():
    b = flat()
    always = burst(7, -1, 0.9e9)
    assert run(b, always, minutes=9) == []                                             # 개장 후 10분은 보지 않는다
    late = lambda m, q: burst(7, 335, 0.5e9)(m, q)
    assert run(b, late, start=OPEN + 320 * MIN, minutes=70) == []                      # 마감 전 60분도
    blink = lambda m, q: burst(7, 60, 0.3e9)(m, q) if m == 61 else None
    assert run(b, blink) == []                                                         # 한 번만 맞은 것은 적지 않는다
    assert run(b, burst(7, 60, 0.3e9), every=4 * MIN, minutes=30) == []                # 조회가 3분 넘게 벌어지면 이어진 것이 아니다
    again = lambda m, q: burst(7, 60 if m < 90 else 95, 0.3e9 if m < 90 else 0.9e9)(m, q)
    assert [h.rule for h in run(b, again, minutes=200)] == ["quiet"]                   # 조건마다 종목당 하루 한 번

    def lost(m, q):
        burst(7, 60, 0.3e9)(m, q)
        q["price"][30:60] = np.nan
    assert run(b, lost) == []                                                          # 30%가 빠진 시세로는 판단하지 않는다


def some(seed=3, n=200, **kw):
    g = np.random.default_rng(seed)
    b = example.basis(g, n)
    return b, *example.day(g, b, OPEN, CLOSE, **kw)


def test_only_the_auction_price_is_the_close():
    at = lambda *t: spot.slot_at(OPEN, CLOSE, D_at(*t))
    assert [at(8, 59), at(9, 0), at(9, 4), at(9, 5), at(15, 29), at(15, 30), at(15, 31), at(15, 59)] == [None, 0, 0, 1, 77, None, 78, 78]


def D_at(h, m):
    return datetime(2027, 2, 25, h, m, tzinfo=KST)


def test_only_what_was_known_then():
    b, minutes, q = some()
    full, *_ = spot.replay(b, OPEN, CLOSE, minutes, q)
    k = 200
    cut = {c: np.where(np.arange(len(minutes))[:, None] < k, v, v * 1.2) for c, v in q.items()}
    part, *_ = spot.replay(b, OPEN, CLOSE, minutes, cut)
    before = [h for h in full if h.at < minutes[k]]
    assert before and [h for h in part if h.at < minutes[k]] == before


# ───────────── 채점 ─────────────
def test_score_by_hand():
    at = [OPEN + k * 5 * MIN for k in range(79)]
    price = np.full((79, 3), 100.0)
    price[13:, 0], price[20:30, 0], price[30:, 0] = 110, 121, 99                       # 65분에 110원, 100분에 121원, 마감 99원
    price[-1, 1], price[-1, 2] = 102, 100
    hit = lambda i, m, base=100.0: spot.Hit("quiet", i, OPEN + m * MIN, 100.0, base, {})
    a, b, c, d = spot.score([hit(0, 62), hit(1, 62), hit(0, 62, 84.0), hit(0, 64.5)], at, price)
    assert a["state"] == "채점" and a["entry_at"] == at[13] and a["entry"] == 110       # 감지한 값이 아니라 1분 뒤부터의 첫 시세에 산다
    assert a["r"] == pytest.approx(99 / 110 - 1) and a["high"] == pytest.approx(0.1) and a["low"] == pytest.approx(-0.1)
    assert a["lead"] == 38                                                             # 62분에 감지하고 100분에 산 값보다 5% 위
    assert a["usual"] == pytest.approx((99 / 110 - 1 + 0.02) / 3) and a["up_usual"] == pytest.approx(1 / 3)
    assert b["r"] == pytest.approx(0.02) and b["lead"] is None
    assert c["state"] == "매수 불가" and "r" not in c                                   # 84원의 상한가는 109원이다
    assert d["entry_at"] == at[14]
    price[13, 1] = np.nan
    assert [x["state"] for x in spot.score([hit(1, 62)], at, price)] == ["시세 없음"]
    gone = [t for k, t in enumerate(at) if not 13 <= k < 16]                           # 10분 안에 시세가 없으면 채점하지 않는다
    assert spot.score([hit(0, 62)], gone, np.delete(price, [13, 14, 15], axis=0))[0]["state"] == "시세 없음"


def rows(per_day, days, extra, noise=0.01, seed=0):
    g = np.random.default_rng(seed)
    return [{"day": D + timedelta(d), "state": "채점", "r": extra + COST + g.normal(0, noise), "usual": 0.0} for d in range(days) for _ in range(per_day)]


def test_judgement():
    days = [D + timedelta(k) for k in range(20)]
    good = spot.judge(rows(3, 20, 0.01), 1, days)
    assert good["passed"] and good["n"] == 60 and good["edge"] == pytest.approx(0.01, abs=0.004)
    assert not spot.judge(rows(3, 20, 0.0), 1, days)["passed"] and not spot.judge(rows(3, 20, -0.01), 1, days)["passed"]
    few, lumped = spot.judge(rows(1, 20, 0.05), 1, days), spot.judge(rows(40, 1, 0.05), 1, days)
    assert few["edge"] is None and few["p"] is None and lumped["p"] is None and not lumped["passed"]  # 30건이 안 되거나 하루에 몰린 것
    assert sum(spot.level(k) for k in range(1, 5000)) * len(spot.RULES) < 0.05         # 거듭 판정해도 합이 5%를 넘지 않는다
    miss, weak = good | {"passed": False, "recent": 0.01}, good | {"passed": False, "recent": -0.001}
    assert [spot.state(x) for x in ([], [few], [miss], [good], [good, miss], [good, weak])] == ["none", "few", "wait", "pass", "pass", "stop"]


def test_finds_only_what_is_there():
    """거래 폭발에 방향이 없는 시장에서는 통과하지 않고, 폭발 뒤 오르게 심은 시장에서는 통과한다."""
    def judged(seed, lift, n_days=20, n=300):
        g, out = np.random.default_rng(seed), []
        for k in range(n_days):
            b = example.basis(g, n)
            hits, _, bars = spot.replay(b, OPEN, CLOSE, *example.day(g, b, OPEN, CLOSE, lift=lift))
            out += [s | {"rule": h.rule, "day": D + timedelta(k)} for h, s in zip(hits, spot.score(hits, [t for t, _ in bars], np.array([v[0] for _, v in bars])), strict=True)]
        return {r: spot.judge([x for x in out if x["rule"] == r], 1, [D + timedelta(k) for k in range(n_days)]) for r in ("quiet", "break")}
    plain, planted = [judged(s, 0) for s in range(3)], judged(9, 0.04)
    assert not any(v["passed"] for m in plain for v in m.values()) and all(m["quiet"]["n"] >= 30 for m in plain)
    assert planted["quiet"]["passed"] and planted["quiet"]["edge"] > 0.01


# ───────────── 장중에 도는 것 ─────────────
@pytest.fixture(scope="module")
def shelf():
    return cube(market_example.make(LAST, T=900, n=120))


@pytest.fixture
def world(conn, settings, collector, fake, shelf, monkeypatch):
    """대상 120종목의 하루. go(시각)이 그때의 시세를 가짜 증권사에 올리고 한 번 돌린다."""
    calendar(conn, settings, date(2027, 1, 4), date(2027, 4, 30))
    monkeypatch.setattr(spotter, "cube", lambda conn: shelf)
    b = spot.basis(shelf, shelf.T - 1)
    minutes, q = example.day(np.random.default_rng(1), b, OPEN, CLOSE, burst={5: (40, 25, 0.05), 11: (150, 25, 0.0)})

    class World:
        c = collector(datetime(2027, 2, 25, 8, 0))
        spotter = None

        def start(self):
            self.spotter = spotter.Spotter(self.c)
            return self

        def go(self, at, miss=()):
            k = min(max(int((at - minutes[0]) / MIN), 0), len(minutes) - 1)
            fake.quotes = {s: tuple(int(q[x][k, i]) for x in ("price", "base", "high", "low", "value")) for i, s in enumerate(b.symbols) if i not in miss}
            self.c.now = lambda: at
            return self.spotter.step()
    w = World()
    w.b, w.minutes, w.q = b, minutes, q
    return w.start()


def count(conn, table):
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_a_whole_day(conn, world, fake):
    w = world
    assert w.go(OPEN - timedelta(minutes=40)) == 60 and count(conn, "spot_day") == 0
    assert w.go(OPEN - timedelta(seconds=30)) == 30 and count(conn, "spot_day") == 1 and not fake.log    # 개장 전에는 어제 값이라 묻지 않는다
    for at in w.minutes[:-1]:
        assert w.go(at) == 52                                                          # 8초에 물었으니 다음 1분까지 52초
    assert w.go(CLOSE + timedelta(seconds=5)) == 55 and count(conn, "spot_done") == 0  # 동시호가가 끝나기 전의 값을 종가로 적지 않는다
    w.go(CLOSE + timedelta(seconds=70))
    want, _, _ = spot.replay(w.b, OPEN, CLOSE, w.minutes[:-1], w.q | {})
    seen = {(r["rule"], r["symbol"], r["at"]) for r in conn.execute("SELECT * FROM spot_hit")}
    assert seen == {(h.rule, w.b.symbols[h.i], h.at) for h in want} and {w.b.symbols[5], w.b.symbols[11]} <= {s for _, s, _ in seen}
    done = conn.execute("SELECT * FROM spot_done").fetchone()
    assert done["bars"] == done["want"] == 79 and done["hits"] == len(want) == count(conn, "spot_score")
    r = conn.execute("SELECT * FROM spot_score WHERE symbol = %s", (w.b.symbols[5],)).fetchone()
    assert r["r"] == pytest.approx(w.q["price"][-1, 5] / r["entry"] - 1) and count(conn, "spot_look") == 0
    n = len(fake.log)
    assert w.go(CLOSE + 5 * MIN) == 60 and len(fake.log) == n                          # 채점한 날에는 더 묻지 않는다
    assert w.start().go(CLOSE + 6 * MIN) == 60 and count(conn, "spot_done") == 1
    calls = [x for x in fake.log if "multprice" in str(x.url)]
    assert len(calls) == 4 * (len(w.minutes) - 1)                                      # 30종목씩 묶어 한 번에 네 번


def test_carries_on_after_a_restart(conn, world):
    w = world
    w.go(OPEN - MIN)
    for at in w.minutes[:60]:
        w.go(at)
    before = count(conn, "spot_hit")
    assert before
    w.start()
    for at in w.minutes[60:80]:
        w.go(at)
    assert count(conn, "spot_day") == 1 and count(conn, "spot_bar") == 17
    assert count(conn, "spot_hit") == len({(r["rule"], r["symbol"]) for r in conn.execute("SELECT * FROM spot_hit")}) >= before


def test_thin_quotes_are_not_kept(conn, world):
    w = world
    w.go(OPEN - MIN)
    w.go(w.minutes[0], miss=range(40))
    assert count(conn, "spot_bar") == 0
    w.go(w.minutes[1], miss=range(10))                                                 # 다음 조회로 그 칸을 채운다
    r = conn.execute("SELECT * FROM spot_bar").fetchone()
    assert (r["slot"], r["got"]) == (0, 110) and np.isnan(np.frombuffer(r["body"], np.float32)[:10]).all()


def test_no_close_no_score(conn, world):
    w = world
    w.go(OPEN - MIN)
    for at in w.minutes[:30]:
        w.go(at)
    for m in (2, 10, 29):
        w.go(CLOSE + m * MIN, miss=range(60))
    assert w.go(CLOSE + 40 * MIN) == 60 and count(conn, "spot_done") == 0
    with pytest.raises(Exception, match="종가를 받지 못해"):
        spotter.settle(conn, D, CLOSE + 40 * MIN)


def test_failures_are_told_once(conn, world, monkeypatch):
    w = world
    w.go(OPEN - MIN)
    n = [0]

    def broken(symbols):
        n[0] += 1
        raise ApiError("X", "앱키 APPKEY-SECRET-1 오류")
    monkeypatch.setattr(w.spotter.kis, "quotes", broken)
    for at in w.minutes[:7]:
        w.go(at)
    alerts = conn.execute("SELECT message FROM alert_log").fetchall()
    assert len(alerts) == 1 and "APPKEY" not in alerts[0]["message"] and n[0] == 3 * 7  # 묶음 셋이 실패하면 이번 조회를 그만둔다
    monkeypatch.undo()


def test_does_not_start_on_old_data(conn, world):
    w = world
    at = OPEN + timedelta(days=1) - MIN                                                # 26일 아침인데 자료는 24일까지다
    assert w.go(at) == 60 and count(conn, "spot_day") == 0
    for m in (2, 5, 20, 40):
        w.go(at + m * MIN)
    assert count(conn, "spot_day") == 0 and [r["message"][:10] for r in conn.execute("SELECT message FROM alert_log")] == ["2027-02-26"]
    assert conn.execute("SELECT count(*) AS n FROM job_run WHERE job = 'spot'").fetchone()["n"] == 3  # 10분마다 다시 해 본다
    assert w.go(datetime(2027, 2, 27, 10, 0, tzinfo=KST)) == 60                        # 토요일


def test_halted_stocks_are_left_out(conn, world):
    s = world.b.symbols[3]
    conn.execute("INSERT INTO security_master (symbol, as_of, name, market, group_code, isin, is_spac, is_preferred, is_halted, is_delisting, is_managed, warn_code, overheat_code) "
                 "VALUES (%s, %s, '가', 'KOSPI', 'ST', 'x', false, false, true, false, false, '00', '0')", (s, D))
    world.go(OPEN - MIN)
    got = conn.execute("SELECT symbols FROM spot_day").fetchone()["symbols"]
    assert s not in got and len(got) == len(world.b.symbols) - 1


# ───────────── 고칠 수 없는 기록 ─────────────
def test_the_past_cannot_be_written_later(conn, world):
    w = world
    w.go(OPEN - MIN)
    for at in w.minutes[:60]:
        w.go(at)
    hit = "INSERT INTO spot_hit (day, rule, symbol, at, price, base, detail, made) VALUES (%s, 'risen', %s, %s, 100, 100, '{}', %s)"
    s = w.b.symbols[50]
    for at, made, why in ((OPEN + 5 * MIN, OPEN + 30 * MIN, "그때 적어야"), (OPEN + 30 * MIN, OPEN + 29 * MIN, "그때 적어야"), (OPEN - MIN, OPEN - MIN, "열리기 전"), (CLOSE, CLOSE, "끝난 뒤")):
        with pytest.raises(psycopg.errors.RaiseException, match=why):
            conn.execute(hit, (D, s, at, made))
    for sql in ("UPDATE spot_hit SET price = 1", "DELETE FROM spot_hit", "TRUNCATE spot_look", "UPDATE spot_bar SET got = 1", "DELETE FROM spot_day"):
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(sql)
    with pytest.raises(psycopg.errors.CheckViolation, match="live_means_live"):          # 끝난 날을 장중에 본 것처럼 적을 수 없다
        spotter.save_day(conn, w.b, SPAN | {"trade_date": LAST, "open_at": OPEN - timedelta(1), "close_at": CLOSE - timedelta(1)}, LAST - timedelta(1), True, OPEN)
    for m in (2, 3):
        w.go(CLOSE + m * MIN)
    assert count(conn, "spot_done") == 1
    with pytest.raises(psycopg.errors.RaiseException, match="채점한 날"):
        conn.execute(hit, (D, s, OPEN + 60 * MIN, OPEN + 60 * MIN))


# ───────────── 판정, 화면, 알림 ─────────────
def many(conn, n, lift=0.04, live=True, first=date(2027, 1, 5), seed=4, stocks=200):
    """n거래일을 장중에 본 것처럼(또는 되돌린 것으로) 채운다."""
    g, days = np.random.default_rng(seed), cal.open_days(conn, first, date(2027, 4, 30))[:n]
    for d in days:
        day = cal.get(conn, d)
        b = example.basis(g, stocks)
        minutes, v = example.day(g, b, day["open_at"], day["close_at"], lift=lift)
        spotter.store(conn, b, day, d - timedelta(1), live, day["open_at"] - 20 * MIN if live else day["close_at"] + timedelta(hours=6), minutes, v, day["close_at"] + 2 * MIN)
    return days


@pytest.fixture
def web(conn, settings, tmp_path):
    app = create_app(settings, connect=lambda: nullcontext(conn), dist=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-stockdash": "1"}) as c:
        yield c


def test_judged_every_twenty_live_days_only(conn, settings):
    calendar(conn, settings, date(2027, 1, 4), date(2027, 4, 30))
    past = many(conn, 20, lift=0.06, live=False)
    assert count(conn, "spot_look") == 0                                               # 되돌린 기록은 아무리 좋아도 판정에 쓰지 않는다
    many(conn, 19, first=past[-1] + timedelta(1))
    assert count(conn, "spot_look") == 0
    last = conn.execute("SELECT max(day) AS d FROM spot_day").fetchone()["d"]
    many(conn, 1, first=last + timedelta(1), seed=5)
    got = {r["rule"]: r for r in conn.execute("SELECT * FROM spot_look")}
    live = conn.execute("SELECT count(*) AS n FROM spot_score JOIN spot_day USING (day) WHERE live AND rule = 'quiet' AND state = '채점'").fetchone()["n"]
    assert set(got) == set(spot.RULES) and got["quiet"]["days"] == 20 and got["quiet"]["n"] == live and got["quiet"]["passed"]
    assert {k: spot.state(v) for k, v in spotter.looks(conn).items()}["quiet"] == "pass"


def test_screen_tells_signals_from_surges(conn, world, web, monkeypatch):
    w = world
    empty = web.get("/api/surge/spot").json()
    assert empty["day"] is None and empty["rows"] == [] and [r["state"] for r in empty["rules"]] == ["none"] * 3 and "past" not in empty["sums"]
    w.go(OPEN - MIN)
    for at in w.minutes[:120]:
        w.go(at)
    now = w.minutes[119]
    d = spot_view.overview(conn, None_shelf(), now)
    assert d["today"] and d["open"] and not d["stopped"] and d["targets"] == 120 and d["checked"] == 25
    own = next(r for r in d["rows"] if r["symbol"] == w.b.symbols[5])
    assert own["early"] and own["hits"][0]["score"] is None and len(own["path"]) == 25
    assert own["since"] == pytest.approx(own["price"] / own["hits"][0]["price"] - 1, abs=1e-4)
    assert [r["early"] for r in d["rows"]] == sorted((r["early"] for r in d["rows"]), reverse=True)
    assert spot_view.overview(conn, None_shelf(), now + 20 * MIN)["stopped"] and spot_view.is_late(conn, now + 20 * MIN) and not spot_view.is_late(conn, now)
    ever = lambda: push.found(conn, "spot", datetime(2000, 1, 1, tzinfo=KST), datetime(2100, 1, 1, tzinfo=KST), 0)[0]
    assert ever() == 0                                                                 # 통과한 조건이 없으면 알리지 않는다
    monkeypatch.setattr(spotter, "looks", lambda conn: {k: [{"passed": True, "recent": 0.01, "p": 0.0}] if k == "quiet" else [] for k in spot.RULES})
    n = conn.execute("SELECT count(*) AS n FROM spot_hit WHERE rule = 'quiet'").fetchone()["n"]
    assert ever() == n and n


def None_shelf():
    class Empty:
        def head(self, conn):
            return None
    return Empty()


def test_mail_only_after_a_rule_passes(conn, world, monkeypatch):
    w, sent = world, []
    w.c.settings = replace(w.c.settings, mail_host="smtp.example.com", mail_user="me@example.com", mail_password="pw")
    monkeypatch.setattr(mail, "send", lambda s, subject, body: sent.append(subject + body) or True)
    w.go(OPEN - MIN)
    for at in w.minutes[:60]:
        w.go(at)
    assert count(conn, "spot_hit") and sent == []                                      # 판정 전에는 기록만 한다
    monkeypatch.setattr(spotter, "looks", lambda conn: {k: [{"passed": True, "recent": 0.01, "p": 0.0}] if k == "quiet" else [] for k in spot.RULES})
    for at in w.minutes[60:200]:
        w.go(at)
    assert sent and len(sent) <= 5                                                     # 30분에 한 번까지
    b = w.b
    assert all("건이 기록" in t and not any(s in t for s in (*b.symbols, *b.names)) for t in sent)


def test_verify(conn, settings, capsys):
    calendar(conn, settings, date(2027, 1, 4), date(2027, 4, 30))
    assert not spotter.verify(conn, OPEN)
    days = many(conn, 20, stocks=60)
    now = cal.get(conn, days[-1])["close_at"] + timedelta(hours=2)
    assert spotter.verify(conn, now) and not spotter.verify(conn, now + timedelta(days=5))  # 그 뒤로 보지 않은 날이 있으면 아니다
    spotter.show(conn)
    assert "주문 신호가 아닙니다" in capsys.readouterr().out


# ───────────── 지난 분봉 되돌리기 ─────────────
def serve(conn, fake, shelf, t, scale=1.0):
    """t번째 거래일의 분봉과 그날의 공식 시세를 가짜 증권사와 DB에 넣는다. 봉의 시각은 그 1분이 시작한 때다."""
    d = date.fromisoformat(shelf.day(t))
    day, b = cal.get(conn, d), spot.basis(shelf, t - 1)
    minutes, q = example.day(np.random.default_rng(8), b, day["open_at"], day["close_at"], burst={5: (40, 25, 0.05)})
    for i, s in enumerate(b.symbols):
        before = np.r_[0, q["value"][:-1, i]]
        fake.minutes[s, d] = {f"{at - MIN:%H%M}00": (int(q["price"][k, i]), int(q["price"][k, i]), int(q["price"][k, i]), round((q["value"][k, i] - before[k]) * scale / q["price"][k, i]))
                              for k, at in enumerate(minutes)}
        conn.execute("INSERT INTO price_raw (symbol, trade_date, source, open, high, low, close, diff, volume, value, payload_hash) VALUES (%s, %s, 'KIS', %s, %s, %s, %s, %s, 1, %s, 'x')",
                     (s, d, *[int(q["price"][-1, i])] * 4, int(q["price"][-1, i] - q["base"][-1, i]), int(q["value"][-1, i])))
    return d, b, minutes, q


def test_past_minutes_are_read_as_they_were_known(conn, world, fake, shelf):
    d, b, minutes, q = serve(conn, fake, shelf, shelf.T - 1)
    world.c.now = lambda: datetime(2027, 2, 24, 20, 0, tzinfo=KST)
    assert spotter.past(world.c, 1)
    r = conn.execute("SELECT * FROM spot_day").fetchone()
    assert (r["day"], r["live"], r["as_of"]) == (d, False, date.fromisoformat(shelf.day(shelf.T - 2)))
    assert conn.execute("SELECT bars FROM spot_done").fetchone()["bars"] == 79
    _, when, bars = spotter.load_bars(conn, d, len(b.symbols))
    # 9시 0분 봉은 9시 1분에 안다. 첫 칸은 9시 1분의 값이다
    assert when[0] == minutes[0].replace(second=0) and bars[0, 0] == pytest.approx(q["price"][0]) and bars[-1, 0] == pytest.approx(q["price"][-1])
    assert bars[40, 1] == pytest.approx(q["value"][minutes.index(when[40] + timedelta(seconds=8))], rel=0.01)
    mine = [(h.rule, h.i, h.at) for h in spotter.load_hits(conn, d, b)]
    want = [(h.rule, h.i, h.at.replace(second=0)) for h in spot.replay(b, *(cal.get(conn, d)[k] for k in ("open_at", "close_at")), minutes, q)[0]]
    assert set(mine) == set(want) and any(i == 5 for _, i, _ in mine)
    assert not spotter.past(world.c, 0) or count(conn, "spot_day") == 1


def test_past_refuses_what_it_cannot_trust(conn, world, fake, shelf):
    serve(conn, fake, shelf, shelf.T - 1, scale=3.0)                                   # 거래량의 뜻이 다르면 거래대금이 맞지 않는다
    world.c.now = lambda: datetime(2027, 2, 24, 20, 0, tzinfo=KST)
    assert not spotter.past(world.c, 1) and count(conn, "spot_day") == 0
    assert "거래대금의 3.00배" in conn.execute("SELECT detail->>'error' AS e FROM job_run WHERE job = 'spot_past'").fetchone()["e"]
    world.c.now = lambda: OPEN + 60 * MIN
    with pytest.raises(RuntimeError, match="장이 끝난 뒤"):
        spotter.past(world.c, 1)
