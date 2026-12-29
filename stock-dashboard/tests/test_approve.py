"""실계좌 주문 승인. 승인은 적히기만 하고, 주문 직전의 재확인까지 가짜 증권사로 끝까지 돌린다. 실계좌로 주문을 보내는 길은 없다."""

import re
from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from test_login import HOST, OK, Phone, enter, join, outside

from stockdash import account, approve, cal, db, push
from stockdash.api import create_app
from stockdash.config import KST, ROOT, load_hours
from stockdash.http import ApiError
from stockdash.model import observe

D, EVE = date(2027, 3, 10), date(2027, 3, 9)                 # 수요일과 전날
A, B, C = "000010", "000020", "000030"
V = "v1"


def at(hhmm, day=D):
    return datetime.combine(day, time.fromisoformat(hhmm), KST)


NIGHT, ORDER = at("21:15", EVE), at("09:10")


@pytest.fixture
def ready(conn, settings):
    """전날 저녁에 예측을 저장하고 아침에 확정한 상태. 선정 종목 셋, 전일 종가 10,000원, 매수 상한 10,050원"""
    days = [date(2027, 1, 4) + timedelta(i) for i in range(90)]
    cal.save_days(conn, {d: d.weekday() < 5 for d in days}, load_hours(settings.hours_file), "시험")
    model(conn)
    past = [d for d in days if d.weekday() < 5 and d < D]
    db.save_prices(conn, [{"source": "DATA_GO_KR", "trade_date": d, "symbol": s, "name": f"종목 {s[-2]}", "market": "KOSPI", "open": 10_000, "high": 10_000, "low": 10_000, "close": 10_000, "diff": 0,
                           "volume": 1_000_000, "value": 10_000_000_000, "shares": 1_000_000, "ex_code": None} for d in past for s in (A, B, C)])
    db.save_master(conn, EVE, [{"symbol": s, "isin": f"KR7{s}000", "name": f"종목 {s[-2]}", "market": "KOSPI", "group_code": "ST", "is_spac": False, "is_preferred": False, "is_halted": False, "is_delisting": False,
                               "is_managed": False, "warn_code": "00", "overheat_code": "0", "listed_on": date(2010, 1, 4), "sector": None} for s in (A, B, C)])
    forecast(conn)
    money(conn, at("09:10"))
    return conn


def model(conn):
    conn.execute("INSERT INTO strategy_version (version, recipe, recipe_hash) VALUES (%s, '{}', 'x')", (V,))


def forecast(conn, day=D, last=EVE, caps=((A, 10_050), (B, 10_050), (C, 10_050)), no_buy=None):
    saved = at("21:01", last)
    conn.execute("INSERT INTO model_artifact (model_id, version, fit_from, fit_to, valid_from, valid_to, data_hash, code_commit, seed, file_path, file_sha256, calibration, tech_checks) VALUES ('m', %s, '2020-01-01', '2026-12-01', '2027-01-01', '2027-06-30', 'x', 'x', 0, 'x', 'x', '{}', '{}') ON CONFLICT DO NOTHING", (V,))
    conn.execute("INSERT INTO prediction_run (trade_date, version, model_id, last_day, known_at, row_count, candidates, odd_inputs, no_buy, range_kind, detail, input_hash, saved_at) "
                 "VALUES (%s, %s, 'm', %s, %s, %s, %s, '{}', %s, 'SIMPLE', '{}', 'x', %s)", (day, V, last, saved, len(caps), len(caps), no_buy, saved))
    for n, (s, cap) in enumerate(caps, 1):
        conn.execute("INSERT INTO prediction (trade_date, version, symbol, model_id, prob, base_prob, exp_net, rank, entry_cap, is_candidate, input_hash, saved_at) VALUES (%s, %s, %s, 'm', 0.5, 0.43, 0.01, %s, %s, true, 'x', %s)",
                     (day, V, s, n, cap, saved))
        conn.execute("INSERT INTO price_range_forecast VALUES (%s, %s, %s, 1, 10000, -0.02, 0, 0.02)", (day, V, s))
    digest, n = observe.digest(conn, day, V)
    conn.execute("INSERT INTO prediction_digest (trade_date, version, row_count, digest, locked_at) VALUES (%s, %s, %s, %s, %s)", (day, V, n, digest, at("07:50", day)))


def money(conn, when, cash=10_000_000, **have):
    account.save_now(conn, {"holdings": [{"symbol": s, "name": s, "qty": q, "avg": 1, "cost": q, "price": 1, "value": q, "pnl": 0, "bought_today": 0} for s, q in have.items()],
                            "total": cash, "stock": 0, "cash": cash, "cost": 0, "buy_amt": 0, "sell_amt": 0, "cost_amt": 0}, when)


def buy(symbol, qty=50, bound=10_050):
    return {"symbol": symbol, "side": "BUY", "max_qty": qty, "price_bound": bound}


def give(conn, *items, now=NIGHT, day=D):
    approve.grant(conn, now, "시험 기기", day, list(items))


class Kis:
    """호가만 주는 증권사"""

    def __init__(self, ask=10_000, bid=9_990, when=ORDER, fail=()):
        self.now, self.q, self.fail, self.asked = when, (ask, bid), set(fail), []

    def _now(self):
        return self.now

    def call(self, path, tr_id, params):
        self.asked.append((path, tr_id))
        s = params["FID_INPUT_ISCD"]
        if s in self.fail:
            raise ApiError("TIMEOUT", "끊김")
        ask, bid = self.q[0][s] if isinstance(self.q[0], dict) else self.q[0], self.q[1]
        return {"output1": {"askp1": str(ask), "bidp1": str(bid), "aspr_acpt_hour": f"{self.now:%H%M%S}"}, "output2": {}}, ""


def check(conn, now=ORDER, **kw):
    approve.recheck(conn, Kis(when=now, **kw), now)
    return {r["symbol"]: r for r in conn.execute("SELECT a.symbol, c.* FROM approval_check c JOIN approval a ON a.id = c.approval_id").fetchall()}


# ───────────── 승인 ─────────────
def test_candidates_carry_the_small_stage_limits(ready):
    d = approve.page(ready, NIGHT)
    assert (d["day"], d["phase"], d["opens"], d["first"], d["until"]) == (D, "RESERVED", at("21:10", EVE), at("09:10"), at("09:20"))
    assert [(r["symbol"], r["qty"], r["binding"], r["blocked"]) for r in d["buys"]] == [(A, 99, "symbol", None), (B, 99, "symbol", None), (C, 99, "symbol", None)]      # 100만 원 ÷ (10,050원 + 수수료)
    assert d["room"] == {"total": 5_000_000, "symbol": 1_000_000, "slots": 5, "left": 5_000_000, "slots_left": 5} and d["no_buy"] is None
    give(ready, buy(A, 90))
    d = approve.page(ready, NIGHT)
    assert d["room"]["left"] == 5_000_000 - 90 * 10_050 and d["room"]["slots_left"] == 4
    g = d["given"][0]
    assert (g["name"], g["kind"], g["max_qty"], g["bound"], g["by"], g["checked_at"]) == ("종목 1", "RESERVED", 90, 10_050, "시험 기기", None)
    assert ready.execute("SELECT practice, expires_at, seen->>'exp' AS e FROM approval").fetchone() == {"practice": True, "expires_at": at("09:20"), "e": "0.01"}


@pytest.mark.parametrize("now, kind", [(at("21:09", EVE), None), (at("21:10", EVE), "RESERVED"), (at("09:09"), "RESERVED"), (at("09:10"), "NOW"), (at("09:19"), "NOW"), (at("09:20"), None)])
def test_window(ready, now, kind):
    if kind is None:
        with pytest.raises(approve.Refused, match="시간 아님"):
            give(ready, buy(A), now=now)
    else:
        give(ready, buy(A), now=now)
        assert ready.execute("SELECT kind FROM approval").fetchone()["kind"] == kind


@pytest.mark.parametrize("item, word", [
    (buy("999999"), "모델 선정"), (buy(A, 100), "99주 초과"), (buy(A, bound=10_060), "매수 상한"), (buy(A, bound=10_045), "매수 상한"), (buy(A, bound=None), "매수 상한"),
    ({"symbol": A, "side": "SELL", "max_qty": 1, "price_bound": None}, "매도 대상 아님")])
def test_refused(ready, item, word):
    with pytest.raises(approve.Refused, match=word):
        give(ready, buy(B), item)
    assert ready.execute("SELECT count(*) AS n FROM approval").fetchone()["n"] == 0                       # 하나가 틀리면 다른 것도 적지 않는다


def test_other_day_twice_and_total(ready):
    with pytest.raises(approve.Refused, match="예측 갱신됨"):
        give(ready, buy(A), day=EVE)
    with pytest.raises(approve.Refused, match="중복"):
        give(ready, buy(A), buy(A))
    give(ready, buy(A))
    with pytest.raises(approve.Refused, match="이미 승인됨"):
        give(ready, buy(A))
    own(ready, "000099", 100, 4_000_000)
    with pytest.raises(approve.Refused, match="전체 한도 초과"):
        give(ready, buy(B, 60))
    give(ready, buy(B, 40))
    for n in range(2):
        own(ready, f"00008{n}", 1, 1)
    with pytest.raises(approve.Refused, match="종목 수 한도"):
        give(ready, buy(C, 1))


def own(conn, symbol, qty, cost, opened=date(2027, 3, 2)):
    conn.execute("INSERT INTO position (version, symbol, opened_on, qty, cost_amount, stop_price) VALUES (%s, %s, %s, %s, %s, 9000)", (V, symbol, opened, qty, cost))


def test_days_without_new_buys(ready):
    ready.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, now(), true, '{투자경고}', '{}')", (A,))
    with pytest.raises(approve.Refused, match="투자경고"):
        give(ready, buy(A))
    ready.execute("INSERT INTO system_state (state, reasons) VALUES ('BUY_HALT', '{하루 손실}')")
    with pytest.raises(approve.Refused, match="하루 손실"):
        give(ready, buy(B))
    assert approve.page(ready, NIGHT)["no_buy"] == "하루 손실"
    sell(ready)
    give(ready, SELL)                                                                                   # 매수 정지에서는 판다
    ready.execute("INSERT INTO system_state (state, reasons) VALUES ('FULL_HALT', '{보유 수량 불일치}')")
    assert "전체 정지" in check(ready)["000050"]["reason"]


SELL = {"symbol": "000050", "side": "SELL", "max_qty": 30, "price_bound": None}


def sell(conn):
    own(conn, "000050", 30, 300_000)
    conn.execute("INSERT INTO exit_decision (decided_for, version, symbol, decision, reasons, close, stop_price, holding_days) VALUES (%s, %s, '000050', 'SELL', '{손절}', 8900, 9000, 5)", (D, V))


def test_revoke(ready):
    give(ready, buy(A))
    first = ready.execute("SELECT id FROM approval").fetchone()["id"]
    approve.revoke(ready, at("21:20", EVE), first)
    approve.revoke(ready, at("21:21", EVE), first)                                                     # 두 번 눌러도 같다
    assert check(ready) == {}                                                                          # 취소한 것은 확인하지 않는다
    give(ready, buy(A), now=at("09:11"))                                                               # 취소한 종목은 다시 승인할 수 있다
    money(ready, at("09:12"))
    check(ready, at("09:12"))
    second = ready.execute("SELECT max(id) AS i FROM approval").fetchone()["i"]
    with pytest.raises(approve.Refused, match="취소 불가"):
        approve.revoke(ready, at("09:13"), second)
    with pytest.raises(approve.Refused, match="기록 없음"):
        approve.revoke(ready, NIGHT, 999)


def test_db_keeps_approvals_as_they_were_given(ready):
    give(ready, buy(A), buy(B))
    a, b = (r["id"] for r in ready.execute("SELECT id FROM approval ORDER BY id"))
    approve.revoke(ready, NIGHT, b)
    for q in (f"UPDATE approval SET max_qty = 999 WHERE id = {a}", f"UPDATE approval SET practice = false WHERE id = {a}", f"UPDATE approval SET revoked_at = NULL WHERE id = {b}", "DELETE FROM approval"):
        with pytest.raises(psycopg.errors.RaiseException):
            ready.execute(q)
    with pytest.raises(psycopg.errors.UniqueViolation):
        ready.execute("INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, expires_at) VALUES (%s, %s, %s, 'BUY', 1, 1, 'NOW', 'x', 'infinity')", (D, V, A))
    # 연습 승인으로는 주문을 만들 수 없다
    with pytest.raises(psycopg.errors.RaiseException, match="연습이거나 취소한"):
        ready.execute("INSERT INTO order_intent (trade_date, version, symbol, side, approval_id, qty, limit_price) VALUES (%s, %s, %s, 'BUY', %s, 1, 1)", (D, V, A, a))
    check(ready)
    with pytest.raises(psycopg.errors.RaiseException):
        ready.execute("UPDATE approval_check SET reason = 'x'")


# ───────────── 주문 직전의 재확인 ─────────────
def test_quantity_is_the_smaller_of_approval_and_limits(ready):
    give(ready, buy(A, 50), buy(B, 99))
    assert check(ready, at("09:09")) == {}                                                             # 10분 전에는 보지 않는다
    money(ready, at("09:10"), cash=700_000)
    got = check(ready, ask={A: 10_000, B: 9_900})
    assert (got[A]["reason"], got[A]["price"], got[A]["qty"], got[A]["binding"]) == (None, 10_000, 50, "approved")
    assert (got[B]["price"], got[B]["qty"], got[B]["binding"]) == (9_900, 20, "cash") and got[B]["limits"]["cash"] == 200_000      # 앞의 50만 원을 쓴 것으로 치고 남은 예수금
    assert approve.recheck(ready, Kis(), at("09:11")) == 0                                              # 한 번만 적는다


@pytest.mark.parametrize("change, word", [
    ("UPDATE prediction SET exp_net = 0.02", "확정한 예측과 다름"),
    ("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES ('000010', now(), true, '{거래정지}', '{}')", "거래 제한 · 거래정지"),
    ("INSERT INTO disclosure VALUES ('1', '000010', '1', '유상증자결정', '2027-03-10', '2027-03-11', '2027-03-10 08:00+09')", "승인 후 새 공시 · 유상증자결정"),
    ("INSERT INTO system_state (state, reasons) VALUES ('BUY_HALT', '{하루 손실}')", "하루 손실")])
def test_something_new_after_approval_stops_the_order(ready, change, word):
    give(ready, buy(A))
    ready.execute("ALTER TABLE prediction DISABLE TRIGGER USER")
    ready.execute(change)
    kis = Kis()
    approve.recheck(ready, kis, at("09:10"))
    assert word in ready.execute("SELECT reason FROM approval_check").fetchone()["reason"] and kis.asked == []


def test_disclosure_seen_before_approval_does_not_stop(ready):
    ready.execute("INSERT INTO disclosure VALUES ('1', %s, '1', '분기보고서', %s, %s, %s)", (A, EVE, D, at("21:05", EVE)))
    assert approve.page(ready, NIGHT)["buys"][0]["news"] == ["분기보고서"]
    give(ready, buy(A))
    assert check(ready)[A]["reason"] is None


def test_price_and_missing_values(ready):
    give(ready, buy(A), buy(B, bound=9_900), buy(C))
    got = check(ready, ask={A: 10_050, B: 9_910, C: 0}, fail=())
    assert got[A]["reason"] is None and "9,910원 · 매수 상한 초과" in got[B]["reason"] and C not in got        # 낮춰 둔 상한을 따른다. 매도 호가가 없으면 기다린다
    assert check(ready, at("09:15"), fail=[C]).keys() == {A, B}
    money(ready, at("09:10"))
    assert check(ready, at("09:18")).keys() == {A, B}                                                   # 잔고가 오래됐다
    assert approve.todo(ready, at("09:21"))[1].startswith("1건")
    assert check(ready, at("09:20"))[C]["reason"] == approve.LATE and approve.todo(ready, at("09:21"))


def test_no_slot_or_already_held(ready):
    give(ready, buy(A), buy(B))
    own(ready, A, 1, 1)
    for n in range(4):
        own(ready, f"00008{n}", 1, 1)
    got = check(ready)
    assert got[A]["reason"] == "보유 중" and got[B]["reason"] == "보유 종목 수 한도"


def test_sell_needs_the_same_quantity_in_the_account(ready):
    sell(ready)
    d = approve.page(ready, NIGHT)["sells"][0]
    assert (d["symbol"], d["qty"], d["reasons"], d["avg"]) == ("000050", 30, ["손절"], 10_000)
    give(ready, SELL | {"max_qty": 20}, buy(A))
    money(ready, at("09:10"), **{"000050": 30})
    got = check(ready)
    assert (got["000050"]["price"], got["000050"]["qty"], got["000050"]["binding"]) == (9_990, 20, "approved")
    assert got["000050"]["at"] <= got[A]["at"]


def test_sell_stops_when_the_account_differs(ready):
    sell(ready)
    give(ready, SELL)
    money(ready, at("09:10"), **{"000050": 29})
    assert check(ready)["000050"]["reason"] == "보유 수량 불일치 · 기록 30주, 계좌 29주"


def test_only_quotes_are_asked_and_there_is_no_way_to_order(ready):
    """승인은 어디로도 주문을 보내지 않는다. 실전 주문의 거래 ID가 없다는 것은 test_paper가 본다."""
    give(ready, buy(A))
    kis = Kis()
    approve.recheck(ready, kis, at("09:10"))
    assert kis.asked == [("/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn", "FHKST01010200")]
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py"))
    assert not re.search(r"INSERT INTO order_intent|practice\s*=\s*false", source)
    assert ready.execute("SELECT count(*) AS n FROM order_intent").fetchone()["n"] == 0


def test_watcher_checks_every_ten_seconds(ready, settings, fake, http_kw, monkeypatch):
    from stockdash.jobs import Collector
    from stockdash.watch import Watcher
    give(ready, buy(A))
    w = Watcher(Collector(ready, replace(settings, kis_account="12345678-01"), now=lambda: at("09:10"), http_kw=http_kw))
    monkeypatch.setattr(w, "tick", lambda: "장중")
    monkeypatch.setattr(w, "moves", lambda: None)
    monkeypatch.setattr(w.quick.kis, "call", Kis().call)
    w.step()
    assert ready.execute("SELECT reason, qty FROM approval_check").fetchone() == {"reason": None, "qty": 50}


# ───────────── 화면의 요청 ─────────────
@pytest.fixture
def app(ready, settings, tmp_path, monkeypatch):
    monkeypatch.setenv("STOCKDASH_HOSTS", HOST)
    real = datetime

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NIGHT if tz else real.now()
    monkeypatch.setattr("stockdash.api.datetime", Clock)
    return create_app(settings, lambda: nullcontext(ready), tmp_path)


BODY = {"day": str(D), "items": [buy(A)]}


def test_approval_needs_a_passkey_within_five_minutes(app, ready):
    pc, web, phone = TestClient(app, base_url="http://localhost:8000", headers=OK), outside(app), Phone()
    assert web.post("/api/approvals", json=BODY).status_code == 401
    assert pc.get("/api/approvals").json()["confirmed"] is None and pc.post("/api/approvals", json=BODY).status_code == 403          # PC도 예외가 아니다
    join(pc, web, phone)
    ready.execute("UPDATE login_session SET at = now() - interval '5 minutes 1 second'")
    assert web.get("/api/approvals").status_code == 200 and web.post("/api/approvals", json=BODY).json()["detail"] == "패스키 확인 필요"
    enter(web, phone)
    assert ready.execute("SELECT count(*) AS n FROM login_session").fetchone()["n"] == 1                 # 다시 확인하면 앞의 로그인을 바꾼다
    d = web.post("/api/approvals", json=BODY).json()
    assert d["given"][0]["by"] == "내 폰" and d["confirmed"] and d["passkey"]
    r = web.post("/api/approvals", json=BODY)
    assert r.status_code == 409 and "이미 승인됨" in r.json()["detail"]
    ready.execute("UPDATE login_session SET at = now() - interval '1 hour'")
    assert web.delete(f"/api/approvals/{d['given'][0]['id']}").json()["given"][0]["revoked_at"]            # 거두는 데는 다시 묻지 않는다
    assert web.post("/api/approvals", json=BODY, headers={"X-Stockdash": "0"}).status_code == 403


def test_pc_can_register_its_own_passkey(app, ready):
    pc = TestClient(app, base_url="http://localhost:8000", headers=OK)
    assert not pc.get("/api/approvals").json()["passkey"]
    join(pc, pc, Phone("localhost", "http://localhost:8000"), "내 PC")
    assert pc.get("/api/approvals").json()["passkey"] and pc.post("/api/approvals", json=BODY).status_code == 200


def test_web_account_cannot_make_a_real_approval(ready):
    schema = ready.execute("SELECT current_schema() AS s").fetchone()["s"]
    role = f"{schema}_web"
    ready.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    try:
        ready.execute((ROOT / "deploy" / "web_role.sql").read_text(encoding="utf-8").replace("SCHEMA public", f"SCHEMA {schema}").replace("stockdash_web", role))
        ready.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        give(ready, buy(A), buy(B))
        approve.revoke(ready, NIGHT, ready.execute("SELECT max(id) AS i FROM approval").fetchone()["i"])
        for q in ("INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, expires_at, practice) VALUES ('2027-03-10', 'v1', '000030', 'BUY', 1, 1, 'NOW', 'x', 'infinity', false)",
                  "UPDATE approval SET practice = false", "UPDATE approval SET max_qty = 1", "INSERT INTO approval_check (approval_id, at, reason) VALUES (1, now(), 'x')", "INSERT INTO system_state (state, reasons) VALUES ('OK', '{}')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ready.execute(q)
    finally:
        ready.execute("RESET ROLE")
        ready.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        ready.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_no_model_or_old_forecast(ready):
    assert approve.page(ready, at("10:00", date(2027, 3, 11)))["day"] is None                          # 오늘의 예측이 없으면 승인할 것도 없다
    gate = {g["id"]: g for g in approve.page(ready, NIGHT)["gate"]}
    assert gate["sender"]["value"] == 0 and gate["paper"]["value"] == 0


def test_notices(ready):
    def n(kind, a, b):
        return push.found(ready, kind, a, b, 0)[0]
    assert n("approve", at("21:00", EVE), at("21:09", EVE)) == 0 and n("approve", at("21:00", EVE), at("21:10", EVE)) == 3 and n("approve", at("21:10", EVE), at("22:00", EVE)) == 0
    give(ready, buy(A))
    check(ready)
    assert n("approved", at("09:00"), at("09:11")) == 1
    assert push.KINDS["approve"].body.format(n=3) == "다음 거래일 모델 선정 3종목"
