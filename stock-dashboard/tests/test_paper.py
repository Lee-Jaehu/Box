"""5단계 모의투자: 가짜 증권사 서버에 고장을 내며 진짜 주문 프로그램과 감시 프로그램을 처음부터 끝까지 돌린다."""

import json
import os
import re
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from stockdash import cal, db
from stockdash.config import KIS_BASE, KST, ROOT, ConfigError, Settings
from stockdash.http import ApiError, Http
from stockdash.jobs import NotReady
from stockdash.model.rules import FEE, STAGES, Forecast, MarketRules, decide, entry_cap
from stockdash.trade import base, book, drill, guard, plan, report, trader, view
from stockdash.trade.broker import (
    BEFORE,
    CANCEL,
    CASH,
    ORDER,
    PaperBroker,
    PaperReader,
    Refused,
    Unclear,
    plain,
)
from stockdash.trade.sim import Clock, Killed, Sim

A, B, C = "0A0010", "0A0020", "0A0030"


@pytest.fixture
def room(conn, tmp_path):
    return drill.Room(conn, tmp_path)


def state(r):
    s = book.state(r.conn)
    return s["state"], s["reasons"]


def results(r):
    return {(p["symbol"], p["side"]): p["result"] for p in r.conn.execute("SELECT symbol, side, result FROM paper_plan")}


def one(r, symbol, side="BUY"):
    return [o for o in r.orders() if (o["symbol"], o["side"]) == (symbol, side)][-1]


# ───────────── 1. 고장 훈련 ─────────────
@pytest.mark.parametrize("name", [*drill.DRILLS])
def test_drill(name):
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_DATABASE_URL이 없습니다")
    with drill.room(dsn) as r:
        assert drill.DRILLS[name](r)
        assert r.fair() == []


def test_a_drill_can_fail_and_counts_only_for_the_same_code(conn, monkeypatch):
    dsn = os.environ["TEST_DATABASE_URL"]
    now = datetime(2027, 3, 3, 8, tzinfo=KST)
    assert drill.missing(conn) == [*drill.DRILLS]
    # 답을 못 받은 주문을 거절로 치는 고장 난 프로그램이면 훈련이 잡아낸다
    with monkeypatch.context() as m:
        m.setattr(trader.Trader, "_lost", lambda self, o, why: book.refused(self.conn, o, "X", why, self.now()))
        assert not drill.run(conn, dsn, now, ["응답 없음"])[0]["ok"]
    assert drill.run(conn, dsn, now, ["응답 없음"])[0]["ok"]
    assert "응답 없음" not in drill.missing(conn) and len(drill.missing(conn)) == len(drill.DRILLS) - 1
    monkeypatch.setattr(drill, "code", lambda: "다른 코드")
    assert len(drill.missing(conn)) == len(drill.DRILLS)
    assert conn.execute("SELECT count(*) AS n FROM pg_namespace WHERE nspname LIKE 'paper_drill_%%'").fetchone()["n"] == 0      # 훈련장은 지운다


# ───────────── 2. 실전 주문은 할 수 없다 ─────────────
def test_real_orders_are_impossible(tmp_path):
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py"))
    assert not re.search(r"TTTC00\d\dU|TTTC08\d\dU", re.sub(r"VTTC\w+", "", source))                   # 실전 주문의 거래 ID가 소스에 없다
    assert {t for t in re.findall(r"\w?TTC\d{4}U", source)} == {"VTTC0011U", "VTTC0012U", "VTTC0013U"}
    real = Settings(dsn="", state_dir=tmp_path, kis_env="real", kis_app_key="REALKEY", kis_app_secret="REALSECRET", kis_account="11111111-01", **drill.KEYS)
    seen = []

    def server(req):
        seen.append(req)
        if req.url.path == "/oauth2/tokenP":
            return httpx.Response(200, json={"access_token": "t", "access_token_token_expired": "2099-01-01 00:00:00"})
        return httpx.Response(200, json={"rt_cd": "0", "output": {"ODNO": "1", "KRX_FWDG_ORD_ORGNO": "2"}})

    b = PaperBroker(real, transport=httpx.MockTransport(server), sleep=lambda s: None)
    b.order("BUY", A, 3, 1000)
    b.cancel("2", "1")
    assert {f"{r.url.scheme}://{r.url.host}:{r.url.port}" for r in seen} == {KIS_BASE["demo"]}
    sent = "\n".join(str(r.headers) + r.content.decode() for r in seen)
    assert "REAL" not in sent and "11111111" not in sent
    with pytest.raises(ApiError, match="모의투자 주문이 아닙니다"):
        b._send(ORDER, "TTT" + "C0012U", {})
    assert b._token_file.name == "kis_token_paper.json"
    with pytest.raises(ConfigError, match="KIS_PAPER"):
        PaperBroker(Settings(dsn="", state_dir=tmp_path, kis_app_key="k", kis_app_secret="s", kis_account="11111111-01"))


def test_paper_keys_must_be_complete_and_different(tmp_path):
    with pytest.raises(ConfigError, match="모두 넣어야"):
        Settings(dsn="", state_dir=tmp_path, kis_paper_app_key="k")
    with pytest.raises(ConfigError, match="실전과 같습니다"):
        Settings(dsn="", state_dir=tmp_path, kis_account="0000000001", **drill.KEYS)
    s = Settings(dsn="", state_dir=tmp_path, **drill.KEYS)
    assert "00000000" in s.secrets and "drill" not in repr(s)


# ───────────── 3. 요청과 응답 ─────────────
def broker(tmp_path, answer):
    calls = []

    def server(req):
        if req.url.path == "/oauth2/tokenP":
            return httpx.Response(200, json={"access_token": "t", "access_token_token_expired": "2099-01-01 00:00:00"})
        calls.append(req)
        return answer(req)

    return PaperBroker(Settings(dsn="", state_dir=tmp_path, **drill.KEYS), transport=httpx.MockTransport(server), sleep=lambda s: None), calls


def test_requests_match_the_official_examples(tmp_path):
    b, calls = broker(tmp_path, lambda req: httpx.Response(200, json={"rt_cd": "0", "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": "0000001234", "ORD_TMD": "091000"}}))
    assert b.order("SELL", A, 24, 40050) == ("00950", "0000001234")
    b.cancel("00950", "0000001234")
    sell, cancel = calls
    who = {"CANO": "00000000", "ACNT_PRDT_CD": "01"}
    assert (sell.method, sell.url.path, sell.headers["tr_id"]) == ("POST", "/uapi/domestic-stock/v1/trading/order-cash", "VTTC0011U")
    assert json.loads(sell.content) == who | {"PDNO": A, "ORD_DVSN": "00", "ORD_QTY": "24", "ORD_UNPR": "40050", "EXCG_ID_DVSN_CD": "KRX", "SLL_TYPE": "", "CNDT_PRIC": ""}
    assert (cancel.url.path, cancel.headers["tr_id"]) == ("/uapi/domestic-stock/v1/trading/order-rvsecncl", "VTTC0013U")
    assert json.loads(cancel.content) == who | {"KRX_FWDG_ORD_ORGNO": "00950", "ORGN_ODNO": "0000001234", "ORD_DVSN": "00", "RVSE_CNCL_DVSN_CD": "02", "ORD_QTY": "0", "ORD_UNPR": "0",
                                                "QTY_ALL_ORD_YN": "Y", "EXCG_ID_DVSN_CD": "KRX"}


def _raise(error):
    def answer(req):
        raise error("x", request=req)
    return answer


@pytest.mark.parametrize(("answer", "kind"), [
    *[(lambda req, c=c: httpx.Response(500, json={"rt_cd": "1", "msg_cd": c, "msg1": "x"}), Refused) for c in (*BEFORE, "APBK0952", "OPSQ0002")],
    (lambda req: httpx.Response(500, json={"rt_cd": "1", "msg_cd": "EGW00500", "msg1": "x"}), Unclear),       # 어디까지 갔는지 모르는 서버 오류
    (lambda req: httpx.Response(200, json={"rt_cd": "1", "msg1": "x"}), Unclear), (lambda req: httpx.Response(502, text="<html>"), Unclear),
    (lambda req: httpx.Response(200, json={"rt_cd": "0", "output": {}}), Unclear),                             # 정상이라면서 주문번호가 없다
    (_raise(httpx.ReadTimeout), Unclear), (_raise(httpx.ConnectError), Unclear), (_raise(httpx.RemoteProtocolError), Unclear)])
def test_an_order_is_sent_once_whatever_comes_back(tmp_path, answer, kind):
    b, calls = broker(tmp_path, answer)
    with pytest.raises(kind):
        b.order("BUY", A, 1, 1000)
    assert len(calls) == 1


def order_row(**kw):
    return {"odno": "0000000007", "orgn_odno": "0000000000", "ord_gno_brno": "00950", "sll_buy_dvsn_cd": "02", "pdno": A, "ord_qty": "24", "ord_unpr": "40050", "ord_tmd": "091003",
            "tot_ccld_qty": "18", "tot_ccld_amt": "720900", "rmn_qty": "6", "rjct_qty": "0", "cncl_yn": "N"} | kw


def test_order_list_reads_to_the_end_and_never_guesses_a_cancel(tmp_path):
    pages = [([order_row(odno=str(n)) for n in range(1, 16)], "M"), ([order_row(odno="16")], "D")]

    def answer(req):
        rows, more = pages[1 if req.headers.get("tr_cont") == "N" else 0]
        return httpx.Response(200, json={"rt_cd": "0", "output1": rows, "ctx_area_nk100": "N1"}, headers={"tr_cont": more})
    b, calls = broker(tmp_path, answer)
    day = date(2027, 3, 3)
    assert [r.no for r in b.orders(day)] == [str(n) for n in range(1, 17)] and calls[1].url.params["CTX_AREA_NK100"] == "N1"

    def rows(*r):
        b, _ = broker(tmp_path, lambda req: httpx.Response(200, json={"rt_cd": "0", "output1": list(r)}))
        return b.orders(day)
    assert (r := rows(order_row())[0]).left == 6 and r.origin is None and r.at == datetime(2027, 3, 3, 9, 10, 3, tzinfo=KST)
    assert rows(order_row(cnc_cfrm_qty="6"))[0].canceled == rows(order_row(cncl_cfrm_qty="6"))[0].canceled == 6            # 문서와 실제 이름이 다르다는 기록이 있어 둘 다 읽는다
    assert rows(order_row(cncl_yn="Y", rmn_qty="0"))[0].canceled == 6
    assert rows(order_row(rmn_qty="0"))[0].canceled == 0                                                                   # 남은 수량이 0이라는 것만으로는 취소가 아니다
    assert rows(order_row(rmn_qty="0"), order_row(odno="8", orgn_odno="7"))[0].canceled == 6                               # 이 주문을 취소한 주문이 있다
    with pytest.raises(ApiError, match="tot_ccld_qty"):
        rows({k: v for k, v in order_row().items() if k != "tot_ccld_qty"})
    b, _ = broker(tmp_path, lambda req: httpx.Response(200, json={"rt_cd": "0", "output1": [order_row()]}, headers={"tr_cont": "M"}))
    with pytest.raises(ApiError, match="되풀이"):
        b.orders(day)


# ───────────── 4. DB가 막는 것 ─────────────
def test_database_refuses_broken_orders(room):
    c, run = room.conn, room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.clock.at = now = datetime.combine(room.day, time(9, 10), KST)
    room.guard.beat()
    book.save_plan(c, run, room.day, room.rows, None, now)
    p = book.plan(c, run, room.day)[0]
    make = lambda attempt=1, **kw: book.create(c, run, room.day, p | kw, attempt, 24, 40_050, {}, "symbol", now)
    n = make()
    with pytest.raises(psycopg.errors.UniqueViolation):                                # 같은 날 같은 종목과 방향의 같은 차례는 한 번뿐이다
        make()
    with pytest.raises(psycopg.errors.UniqueViolation):                                # 끝나지 않은 주문이 있으면 다음 차례도 만들 수 없다
        make(2)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):                            # 계획에 없는 주문
        make(symbol=B)
    assert book.claim(c, n, now) and not book.claim(c, n, now)                         # 전송 허락은 한 번만 난다
    for q in ("qty = 25", "price = 1", "status = 'SAVED'", "status = 'NOT_SENT'", "status = 'NEEDS_USER'", "filled = 25", "sent_at = now()"):
        with pytest.raises(psycopg.Error):
            c.execute(f"UPDATE paper_order SET {q} WHERE id = %s", (n,))
    book.accepted(c, n, "00950", "0000001001", now)
    with pytest.raises(psycopg.Error, match="주문번호"):
        c.execute("UPDATE paper_order SET broker_no = '9' WHERE id = %s", (n,))
    with pytest.raises(psycopg.errors.CheckViolation):                                 # 수량이 다 맞아야 끝난 주문이 된다
        book.mark(c, n, "CANCELED", now, canceled=3)
    for q in ("DELETE FROM paper_order", "UPDATE paper_event SET kind = 'x'", "DELETE FROM paper_event", "TRUNCATE paper_state"):
        with pytest.raises(psycopg.Error, match="추가만"):
            c.execute(q)
    with pytest.raises(psycopg.errors.CheckViolation):                                 # 사람이 풀 때는 이유가 있어야 한다
        book.set_state(c, "OK", [], now, "USER", "그냥")
    with pytest.raises(psycopg.errors.UniqueViolation):                                # 한 번에 전략 하나
        room.start()


# ───────────── 5. 하루 ─────────────
def test_the_worked_example_of_24_shares(room):
    """설계서 예: 종목 한도 100만 원, 매도 1호가 40,050원 → 24주, 예약금 961,336원 → 10주 체결 → 끊김 → 18주 → 6주 취소"""
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.sim.depth[A] = 10
    room.until("09:10:20")
    o = one(room, A)
    assert (o["qty"], o["price"], o["reserved"], o["binding"], o["status"], o["filled"]) == (24, 40_050, 961_336, "symbol", "PARTIAL", 10)
    assert book.room(room.conn, book.run_now(room.conn), room.day)[0] == 20_000_000 - 400_500 - -(-961_336 * 14 // 24)      # 체결된 원가와 남은 14주의 예약금을 뺀다
    a = room.clock.now()
    room.sim.depth[A], room.sim.down = 18, lambda at: a <= at < a + timedelta(seconds=20)                                    # 끊긴 사이에 8주가 더 체결된다
    room.until("09:12")
    assert state(room)[0] == "OK" and one(room, A)["filled"] == 18                                                         # 30초 안에 돌아왔다
    room.until("09:21")
    o = one(room, A)
    assert (o["status"], o["filled"], o["canceled"]) == ("CANCELED", 18, 6)
    fills = room.conn.execute("SELECT cum, qty, amount FROM paper_fill ORDER BY id").fetchall()
    assert [(f["cum"], f["qty"]) for f in fills] == [(10, 10), (18, 8)] and sum(f["amount"] for f in fills) == 720_900
    run = book.run_now(room.conn)
    assert book.fees("BUY", 720_900, room.day, MarketRules()) == pytest.approx(101.3, abs=0.05)
    assert book.cash(room.conn, run, MarketRules()) == 20_000_000 - 720_900 - 101
    assert book.room(room.conn, run, room.day) == (20_000_000 - 720_900, 19) and room.fair() == []


def test_a_day_that_opens_at_ten(conn, tmp_path):
    r = drill.Room(conn, tmp_path, opens="10:00")
    r.start()
    r.stock(A, 40_050, 40_000)
    r.buy(A, 40_500)
    r.sim.depth[A] = 0
    r.until("10:09:59")
    assert r.orders() == []
    r.until("10:21")
    o = one(r, A)
    cancel = book.events(conn, o["id"], "CANCEL")[0]
    assert o["created_at"].astimezone(KST).time() >= time(10, 10) and time(10, 20) <= cancel.astimezone(KST).time() < time(10, 20, 5) and o["status"] == "CANCELED"


def test_a_judgement_older_than_30_seconds_is_not_sent(room, monkeypatch):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    slow, real = [31], PaperBroker.cash

    def cash(self, *a):
        if slow:
            room.clock.sleep(slow.pop())
        return real(self, *a)
    monkeypatch.setattr(PaperBroker, "cash", cash)
    room.until("09:12")
    first, second = room.orders()
    assert (first["status"], first["sent_at"], first["note"]) == ("NOT_SENT", None, "판정 뒤 30초 초과")
    assert second["status"] == "FILLED" and len(room.sim.sent) == 1                                                        # 다시 보고 새로 판정한 주문만 나갔다


def test_killed_between_saving_and_sending(room, monkeypatch):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    with monkeypatch.context() as m:
        m.setattr(book, "claim", lambda *a: (_ for _ in ()).throw(Killed()))
        with pytest.raises(Killed):
            room.until("09:12")
    assert one(room, A)["status"] == "SAVED"
    room.boot()
    assert one(room, A)["status"] == "NOT_SENT" and room.sim.sent == []                                                    # 보내지 않은 것이 확실하다
    room.until("09:12")
    assert one(room, A)["status"] == "FILLED" and room.fair() == []


def test_sells_go_first_and_the_second_round_is_cheaper(room):
    room.start()
    for s in (A, B, C):
        room.stock(s, 40_050, 40_000)
    room.hold(B, 5, 41_000)
    room.hold(C, 5, 41_000)
    for s in (B, C):
        room.sell(s)
    room.buy(A, 40_500)
    room.sim.depth = {B: 2, C: 0}
    room.until("09:14")
    assert [(o["symbol"], o["side"], o["price"]) for o in room.orders()] == [(B, "SELL", 40_000), (C, "SELL", 40_000), (A, "BUY", 40_050)]
    room.sim.price |= {B: (39_950, 39_900), C: (28_100, 28_050)}                                                          # C는 하한가 28,000원 바로 위
    room.sim.depth = {}
    room.until("09:16")
    b, c = one(room, B, "SELL"), one(room, C, "SELL")
    assert (b["attempt"], b["qty"], b["price"], b["status"]) == (2, 3, 39_800, "FILLED")                                   # 매수 1호가보다 두 호가(50원씩) 낮게
    assert (c["attempt"], c["price"]) == (2, 28_000)                                                                       # 하한가보다 낮게 내지 않는다
    room.until("15:45")
    assert room.fair() == [] and view.page(room.conn, room.clock.now())["trades"]["n"] == 2


def test_the_last_day_sells_before_the_closing_auction(room):
    room.start()
    room.stock(A, 10_010, 10_000)
    room.hold(A, 7, 9_000)
    room.sell(A, "CLOSE")
    room.sim.depth[A] = 0
    room.until("15:09:59")
    assert room.orders() == []
    room.until("15:21")
    assert [(o["price"], o["status"]) for o in room.orders()] == [(10_000, "CANCELED"), (9_980, "CANCELED")]
    sent = [o["sent_at"].astimezone(KST).time() for o in room.orders()]
    assert time(15, 10) <= sent[0] < time(15, 11) and time(15, 15) <= sent[1] < time(15, 16)
    assert max(o["closed_at"].astimezone(KST).time() for o in room.orders()) < time(15, 20)                                # 15:20에 동시호가가 시작된다


@pytest.mark.parametrize(("limits", "value", "cash", "want"), [
    ((20_000_000, 2_000_000), 1e11, 50_000_000, ("symbol", 49)), ((1_500_000, 1_500_000), 1e11, 1_000_000, ("cash", 24)), ((20_000_000, 2_000_000), 4e8, 50_000_000, ("volume", 9))])
def test_the_smallest_limit_decides(conn, tmp_path, limits, value, cash, want):
    r = drill.Room(conn, tmp_path, limits=limits)
    r.start()
    r.stock(A, 40_050, 40_000, value=value)
    r.buy(A, 40_500)
    r.sim.cash = cash
    r.until("09:11")
    o = one(r, A)
    assert (o["binding"], o["qty"]) == want and o["qty"] * o["price"] * (1 + FEE) <= o["limits"][want[0]]


def test_total_limit_counts_what_was_sold_today(conn, tmp_path):
    r = drill.Room(conn, tmp_path, limits=(2_000_000, 1_000_000))
    r.start()
    for s in (A, B, C):
        r.stock(s, 40_050, 40_000)
    r.hold(B, 30, 40_000)
    r.sell(B)
    r.buy(A, 40_500)
    r.buy(C, 40_500)
    r.until("09:21")
    assert one(r, B, "SELL")["status"] == "FILLED"
    o = one(r, A)
    assert (o["binding"], o["limits"]["total"], o["qty"]) == ("total", 800_000, 19)                                        # 오늘 판 120만 원은 내일부터 쓴다
    assert results(r)[C, "BUY"] == "빈자리 없음"


def test_a_price_out_of_range_is_skipped(room):
    room.start()
    for s in (A, B, C):
        room.stock(s, 40_050, 40_000)
        room.buy(s, 40_000 if s == A else 40_500)
    room.rows[1]["low"] = 40_100
    room.sim.stale.add(C)                                                                                                 # 호가가 5분 전 값에서 멈춘 종목
    room.until("09:21")
    assert room.orders() == [] and results(room) == {(A, "BUY"): "매도 1호가가 매수 상한 초과", (B, "BUY"): "전일 종가 대비 하락폭 초과", (C, "BUY"): "주문 시간 지남"}


def test_no_order_without_a_match_before_the_open(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.stock(B, 10_010, 10_000)
    room.buy(A, 40_500)
    room.sim.held[B] = [3, 30_000]                                                                                       # 내 기록에 없는 종목이 계좌에 있다
    room.until("09:21")
    assert room.orders() == [] and state(room) == ("FULL_HALT", ["보유 수량 불일치"]) and results(room)[A, "BUY"] == "전체 정지"
    room.ask("RELEASE", "그냥 풀기로 함", adopt=True)
    room.until("09:22")
    assert "한쪽에만 있는 종목" in room.conn.execute("SELECT result FROM paper_ask").fetchone()["result"] and state(room)[0] == "FULL_HALT"
    bad = room.conn.execute("SELECT count(*) AS n FROM paper_recon WHERE NOT ok").fetchone()["n"]
    assert bad <= 6                                                                                                      # 멈춘 동안 같은 대조를 쏟아 내지 않는다


# ───────────── 6. 정지와 요청 ─────────────
def test_a_split_is_adopted_only_when_a_person_says_so(room):
    run = room.start()
    room.stock(A, 8_010, 8_000)
    room.hold(A, 10, 40_000)
    room.sim.held[A] = [50, 400_000]                                                                                     # 5대 1 분할
    room.until("08:45")
    assert state(room) == ("FULL_HALT", ["보유 수량 불일치"])
    room.ask("RELEASE", "분할로 수량이 바뀜")
    room.until("08:46")
    assert state(room)[0] == "FULL_HALT"
    room.ask("RELEASE", "분할로 수량이 바뀜", adopt=True)
    room.until("08:48")
    h = book.held(room.conn, run)[0]
    assert state(room)[0] == "OK" and (h["qty"], h["bought"], h["avg"], h["cost"]) == (50, 50, 8_000, 400_000)


def test_an_order_from_outside_stops_everything(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.stock(B, 10_010, 10_000)
    room.buy(A, 40_500)
    room.until("09:00")
    room.sim._add(B, "BUY", 3, 9_000)                                                                                     # 증권사 앱에서 직접 낸 주문
    room.until("09:12")
    assert state(room) == ("FULL_HALT", ["프로그램 밖의 주문 발견"])
    room.ask("RELEASE", "짧음")
    room.until("09:13")
    assert state(room)[0] == "FULL_HALT"
    room.ask("RELEASE", "앱에서 직접 낸 주문임")
    room.until("15:45")
    assert state(room)[0] == "OK" and room.conn.execute("SELECT count(*) AS n FROM paper_state WHERE state = 'FULL_HALT'").fetchone()["n"] == 1    # 확인한 주문으로 또 멈추지 않는다


def test_two_look_alikes_stop_everything(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.sim.faults = [("order-cash", "답 없음")]
    room.sim.depth[A] = 0
    room.until("09:10")
    twice = room.sim._order

    def order(tr, b):
        twice(tr, b)
        return twice(tr, b)
    room.sim._order = order                                                                                              # 증권사 쪽에 같은 주문이 둘 생겼다
    room.until("09:11")
    assert one(room, A)["status"] == "NEEDS_USER" and state(room) == ("FULL_HALT", ["중복 주문 의심"])


def test_a_lost_order_stops_everything_after_ten_minutes(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.sim.faults = [("order-cash", "끊김")]
    room.until("09:12:10")
    assert one(room, A)["status"] == "NEEDS_USER" and state(room)[0] == "OK"
    room.until("09:19")
    assert state(room)[0] == "OK"
    room.until("09:21")
    assert state(room) == ("FULL_HALT", ["접수 미확인 10분 초과"]) and len(room.sim.sent) == 0
    room.ask("RELEASE", "앱에서 확인했음")
    room.until("09:22")
    assert state(room)[0] == "FULL_HALT"                                                                                 # 모르는 주문부터 정리해야 풀린다
    room.ask("NOT_SENT", order=one(room, A)["id"])
    room.ask("RELEASE", "앱에서 확인했음")
    room.until("09:23")
    assert state(room)[0] == "OK" and one(room, A)["status"] == "NOT_SENT"


def test_emergency_stop_cancels_and_blocks(room):
    room.start()
    for s in (A, B, C):
        room.stock(s, 40_050, 40_000)
        room.buy(s, 40_500)
    room.sim.depth[A] = 0
    room.until("08:40")
    room.ask("SKIP", symbol=B)
    room.until("09:10:01")
    assert one(room, A)["status"] in ("ACCEPTED", "CANCELING")
    room.ask("HALT")
    room.until("09:21")
    assert [(o["symbol"], o["status"]) for o in room.orders()] == [(A, "CANCELED")] and results(room) == {(A, "BUY"): None, (B, "BUY"): "직접 제외", (C, "BUY"): "전체 정지"}
    assert book.events(room.conn, one(room, A)["id"], "CANCEL")[0].astimezone(KST).time() < time(9, 10, 20)
    alert = room.conn.execute("SELECT message FROM alert_log").fetchall()
    assert [a["message"] for a in alert] == ["모의투자 전체 정지: 직접 정지"]


def test_a_stop_pressed_while_judging_is_seen_before_sending(room, monkeypatch):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    real = PaperBroker.cash
    monkeypatch.setattr(PaperBroker, "cash", lambda self, *a: (room.ask("HALT"), real(self, *a))[1])
    room.until("09:12")
    assert one(room, A)["note"] == "정지 요청" and room.sim.sent == [] and state(room) == ("FULL_HALT", ["직접 정지"])


def test_two_percent_loss_stops_buying_until_tomorrow(room):
    run = room.start()
    room.stock(A, 40_050, 40_000)
    room.stock(B, 40_050, 40_000)
    room.hold(A, 100, 40_000)
    room.sim.price[A] = (36_050, 36_000)                                                                                 # 운용 금액 2,000만 원에서 40만 원이 줄었다
    room.buy(B, 40_500)
    book.save_plan(room.conn, run, room.day - timedelta(days=1), [], None, room.clock.now())
    room.conn.execute("UPDATE paper_day SET done_at = now(), cash = 16000000, stock = 4000000, broker_cash = 0")
    room.conn.execute("UPDATE paper_position SET buy_amount = 4000000")
    room.conn.execute("INSERT INTO paper_plan (run_id, day, symbol, side, name, part, rank, reasons, close, cap, detail) VALUES (%s, %s, %s, 'BUY', 'x', 'OPEN', 1, '{}', 1, 1, '{}')", (run["id"], room.day - timedelta(days=1), A))
    n = room.conn.execute("INSERT INTO paper_order (run_id, day, symbol, side, attempt, qty, price, reserved, limits, binding, status, filled, broker_no, created_at, sent_at) VALUES "
                          "(%s, %s, %s, 'BUY', 1, 100, 40000, 1, '{}', 'x', 'FILLED', 100, 'z', now(), now()) RETURNING id", (run["id"], room.day - timedelta(days=1), A)).fetchone()["id"]
    room.conn.execute("INSERT INTO paper_fill (order_id, cum, qty, amount, at) VALUES (%s, 100, 100, 4000000, now())", (n,))
    room.conn.execute("INSERT INTO paper_adjust (run_id, symbol, qty, at, applied_at) VALUES (%s, %s, -100, now(), now())", (run["id"], A))            # 체결로 넣었으므로 시작 수량은 뺀다
    room.until("09:21")
    assert state(room) == ("BUY_HALT", ["하루 손실 2% 초과"]) and room.orders()[1:] == [] and results(room)[B, "BUY"] == "매수 정지"
    room.until("15:45")
    room.day += timedelta(days=1)
    room.clock.at = datetime.combine(room.day, time(8, 11), KST)
    room.until("08:12")
    assert state(room)[0] == "OK"


def test_old_requests_are_not_followed_but_a_stop_is(room):
    room.start()
    room.conn.execute("INSERT INTO paper_ask (kind, body, at) VALUES ('END', '{\"now\": true}', %s), ('HALT', '{}', %s)", (room.clock.now() - timedelta(hours=1),) * 2)
    room.until("08:36")
    asks = room.conn.execute("SELECT kind, ok FROM paper_ask ORDER BY id").fetchall()
    assert [(a["kind"], a["ok"]) for a in asks] == [("END", False), ("HALT", True)] and book.run_now(room.conn) and state(room)[0] == "FULL_HALT"


def test_yesterdays_order_is_closed_the_next_morning(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.sim.depth[A] = 5
    room.until("09:11")
    assert one(room, A)["status"] == "PARTIAL"                                                                           # 여기서 컴퓨터가 꺼지고 다음 날 켜진다
    room.rows, room.day = [], room.day + timedelta(days=1)
    room.clock.at = datetime.combine(room.day, time(8, 30), KST)
    room.boot()
    room.until("08:45")
    o = one(room, A)
    assert (o["status"], o["filled"], o["canceled"], o["note"]) == ("CANCELED", 5, 19, "장 마감으로 소멸") and state(room)[0] == "OK" and room.fair() == []


def test_only_one_program_runs(conn, room):
    other = db.connect(os.environ["TEST_DATABASE_URL"])
    try:
        with db.lock(other, "paper"), pytest.raises(RuntimeError, match="이미 돌고"):
            room.trader.run()
    finally:
        other.close()


# ───────────── 7. 시작과 끝 ─────────────
@pytest.fixture
def passed(room):
    for n in drill.DRILLS:
        room.conn.execute("INSERT INTO paper_drill (name, code, ok, detail, at) VALUES (%s, %s, true, '', now())", (n, drill.code()))
    return room


def scan(conn, rule, as_of, target, picks):
    conn.execute("INSERT INTO surge_scan (rule, as_of, target, scanned, found, at) VALUES (%s, %s, %s, 100, %s, %s)", (rule, as_of, target, len(picks), datetime.combine(as_of, time(22, 50), KST)))
    for n, s in enumerate(picks, 1):
        conn.execute("INSERT INTO surge_watch (rule, as_of, symbol, rank, name, detail) VALUES (%s, %s, %s, %s, %s, '{}')", (rule, as_of, s, n, f"훈련 {s}"))


def said(room):
    return room.conn.execute("SELECT ok, result FROM paper_ask ORDER BY id DESC LIMIT 1").fetchone()


def test_start_needs_drills_an_empty_account_and_money(room):
    before = cal.prev_open(room.conn, room.day)
    room.stock(A, 40_050, 40_000)
    scan(room.conn, "volume", before, room.day, [])
    until = iter(f"08:{m}" for m in range(36, 50))

    def start(**body):
        room.ask("START", **body)
        room.until(next(until))
        return said(room)["result"]
    assert "고장 훈련 미통과" in start(strategy="surge:volume")
    for n in drill.DRILLS:
        room.conn.execute("INSERT INTO paper_drill (name, code, ok, detail, at) VALUES (%s, %s, true, '', now())", (n, drill.code()))
    assert start(strategy="surge:nothing") == "고를 수 없는 전략"
    room.sim.held[A] = [3, 120_000]
    assert "보유 종목 1개" in start(strategy="surge:volume")
    room.sim.held.clear()
    room.sim.cash = 1_999_999
    assert "2,000,000원보다 적음" in start(strategy="surge:volume")
    room.sim.cash = 5_000_000
    assert start(strategy="surge:volume") == "연습 시작"                                                                  # 관찰을 마치지 못한 전략은 연습으로만 된다
    run = book.run_now(room.conn)
    assert (run["kind"], run["capital"], run["per_symbol"]) == ("PRACTICE", 4_000_000, 2_000_000)
    assert "이미 운용 중" in start(strategy="surge:volume")
    assert room.conn.execute("SELECT count(*) AS n FROM stage_history").fetchone()["n"] == 0


def test_a_forecast_that_finished_watching_starts_as_paper(passed, monkeypatch):
    c = passed.conn
    c.execute("INSERT INTO strategy_version VALUES ('v1.0', '{}', 'h')")
    monkeypatch.setattr(plan, "choices", lambda conn, now: [{"id": "forecast:v1.0", "name": "5거래일 예측 v1.0", "checks": [{"id": "days", "value": 40, "need": 40, "ok": True}], "ready": True}])
    passed.ask("START", strategy="forecast:v1.0")
    passed.until("08:36")
    h = c.execute("SELECT stage, decided_by, evidence FROM stage_history").fetchone()
    assert said(passed)["result"] == "모의투자 시작" and (h["stage"], h["decided_by"], h["evidence"]["checks"][0]["value"]) == ("PAPER", "USER", 40)


def test_ending_sells_everything_the_next_morning(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.stock(B, 40_050, 40_000)
    room.hold(A, 4, 40_000)
    room.buy(B, 40_500)
    room.until("09:05")
    room.ask("END")
    room.until("15:45")
    assert [o["side"] for o in room.orders()] == [] and results(room)[B, "BUY"] == "모의투자 종료 중" and book.run_now(room.conn)
    room.trader.planner = plan.make
    room.day += timedelta(days=1)
    room.clock.at = datetime.combine(room.day, time(8, 5), KST)
    room.until("15:45")
    assert one(room, A, "SELL")["status"] == "FILLED" and book.run_now(room.conn) is None and room.fair() == []
    past = view.page(room.conn, room.clock.now())["past"]
    assert [(p["name"], p["days"], p["trips"]) for p in past] == [("훈련", 2, 1)]


def test_ending_at_once_leaves_unsold_stocks_out_of_the_record(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.hold(A, 4, 40_000)
    room.ask("END", now=True)
    room.until("08:36")
    assert "1종목은 성적에서 제외" in said(room)["result"] and book.run_now(room.conn) is None
    assert view.page(room.conn, room.clock.now())["past"][0]["trips"] == 0


# ───────────── 8. 계획 ─────────────
def test_surge_plan_follows_the_rules_of_the_study(room):
    run = room.start() | {"strategy": "surge:volume"}
    c, day, before = room.conn, room.day, cal.prev_open(room.conn, room.day)
    with pytest.raises(NotReady):
        plan.make(c, run, day, [])
    assert plan.make(c, run, day, [], late=True) == ([], "오늘의 신호 없음")
    codes = [f"0B{n:03}0" for n in range(1, 25)]
    for s in codes:
        room.stock(s, 10_010, 10_000)
    scan(c, "volume", before, day, codes)
    c.execute("INSERT INTO restriction (symbol, checked_at, blocked, reasons, payload) VALUES (%s, now(), true, '{투자경고}', '{}')", (codes[0],))
    c.execute("INSERT INTO corp_schedule (symbol, kind, ex_date, payload, payload_hash) VALUES (%s, 'BONUS', %s, '{}', 'x')", (codes[1], day))
    days = cal.open_days(c, day - timedelta(days=20), day)
    own = [{"symbol": s, "name": s, "opened_on": days[-n], "avg": 10_000.0, "stop": None} for s, n in ((codes[2], 5), (codes[3], 6), (codes[4], 4))]
    rows, no_buy = plan.make(c, run, day, own)
    buys, sells = [r for r in rows if r["side"] == "BUY"], {r["symbol"]: r for r in rows if r["side"] == "SELL"}
    assert no_buy is None and [r["symbol"] for r in buys] == codes[5:22]                                                   # 자리 20개에서 보유 3종목을 뺀 17개, 제한과 권리락과 보유 종목은 건너뛴다
    assert (buys[0]["cap"], buys[0]["low"], buys[0]["close"]) == (10_300, 9_700, 10_000)
    assert {s: r["part"] for s, r in sells.items()} == {codes[2]: "CLOSE", codes[3]: "OPEN"}                             # 5거래일째는 장 끝 무렵, 못 판 것은 다음 날 아침


def test_yesterdays_unsold_stock_is_sold_without_judging_again(room):
    run = room.start() | {"strategy": "surge:volume"}
    c, day, before = room.conn, room.day, cal.prev_open(room.conn, room.day)
    room.stock(A, 10_010, 10_000)
    scan(c, "volume", before, day, [])
    book.save_plan(c, run, before, [plan._sell({"symbol": A, "name": "x", "avg": 1.0}, "OPEN", ["손절"], 0)], None, room.clock.now())
    own = [{"symbol": A, "name": "x", "opened_on": before, "avg": 10_000.0, "stop": None}]
    rows, _ = plan.make(c, run, day, own)
    assert [(r["symbol"], r["part"], r["reasons"]) for r in rows] == [(A, "OPEN", [plan.UNSOLD])]


def test_forecast_plan_is_the_same_decision_as_the_backtest(room):
    run = room.start() | {"strategy": "forecast:v1.0"}
    c, day, before, codes = room.conn, room.day, cal.prev_open(room.conn, room.day), [f"0C{n:03}0" for n in range(1, 31)]
    c.execute("INSERT INTO strategy_version VALUES ('v1.0', '{}', 'h')")
    c.execute("INSERT INTO model_artifact (model_id, version, fit_from, fit_to, valid_from, valid_to, data_hash, code_commit, seed, file_path, file_sha256, calibration, tech_checks) VALUES "
              "('m', 'v1.0', '2025-01-02', '2026-10-01', '2026-11-02', '2027-06-30', 'h', 'c', 7, 'x', 'x', '{}', '[]')")
    saved = datetime.combine(before, time(21, 0), KST)
    c.execute("INSERT INTO prediction_run (trade_date, version, model_id, last_day, known_at, row_count, candidates, odd_inputs, range_kind, detail, input_hash, saved_at) VALUES (%s, 'v1.0', 'm', %s, %s, 30, 10, '{}', 'MODEL', '{}', 'h', %s)", (day, before, saved, saved))
    exp = {s: round(0.05 - 0.003 * n, 4) for n, s in enumerate(codes)}                                                       # 17번째부터 마이너스
    for n, s in enumerate(codes):
        room.stock(s, 10_010, 10_000)
        c.execute("INSERT INTO feature_snapshot (trade_date, symbol, version, features, input_hash) VALUES (%s, %s, 'v1.0', '{\"atr_pct\": 0.03}', 'h')", (day, s))
        c.execute("INSERT INTO prediction (trade_date, version, symbol, model_id, prob, base_prob, exp_net, rank, is_candidate, excluded_by, entry_cap, input_hash) VALUES (%s, 'v1.0', %s, 'm', 0.5, 0.4, %s, %s, %s, %s, %s, 'h')",
                  (day, s, exp[s], n + 1, n < 10, None if n < 10 else "자리 없음", 10_000 if n < 10 else None))
        c.execute("INSERT INTO price_range_forecast VALUES (%s, 'v1.0', %s, 1, 10000, -0.1, 0, 0.1)", (day, s))
    own = [{"symbol": codes[0], "name": "x", "opened_on": before, "avg": 10_600.0, "stop": 10_100.0}, {"symbol": codes[20], "name": "y", "opened_on": before, "avg": 10_000.0, "stop": 9_000.0}]
    rows, no_buy = plan.make(c, run, day, own, check=lambda *a: None)
    want = decide([Forecast(s, exp[s], 10_000.0) for s in codes], plan._holdings(c, day, own), STAGES["AUTO"])
    buys = [r for r in rows if r["side"] == "BUY"]
    assert no_buy is None and {r["symbol"]: r["reasons"] for r in rows if r["side"] == "SELL"} == want.sells == {codes[0]: ["손절"], codes[20]: ["신호 꺼짐"]}
    assert len(run_slots := [f.symbol for f in decide([Forecast(s, exp[s], 10_000.0) for s in codes], plan._holdings(c, day, own), plan._stage(run)).buys]) == 16 and [r["symbol"] for r in buys] == run_slots
    assert buys[0]["cap"] == entry_cap(Forecast(codes[1], exp[codes[1]], 10_000.0), day, "KOSPI", MarketRules()) == 10_230 and buys[0]["detail"]["atr"] == pytest.approx(300)
    assert plan.weak(c, run, day) is None                                                                                # 채점한 날이 60거래일이 안 되면 아직 판단하지 않는다
    late = datetime.combine(day, time(8, 5), KST)
    c.execute("ALTER TABLE prediction_run DISABLE TRIGGER USER")
    c.execute("UPDATE prediction_run SET saved_at = %s", (late,))
    assert plan.make(c, run, day, own)[1] == "예측 저장 시각 초과"


# ───────────── 9. 화면과 명령 ─────────────
@pytest.fixture
def web(conn, settings, tmp_path):
    from fastapi.testclient import TestClient

    from stockdash.api import create_app
    app = create_app(settings, lambda: nullcontext(conn), tmp_path / "none")
    with TestClient(app, base_url="http://localhost", headers={"x-stockdash": "1"}) as c:
        yield c


def test_page_and_requests(room, monkeypatch):
    c = room.conn
    empty = view.page(c, room.clock.now())
    assert empty["run"] is None and empty["choices"] == [] and [d["ok"] for d in empty["drills"]] == [None] * len(drill.DRILLS)
    room.start()
    for s in (A, B, C):
        room.stock(s, 40_050, 40_000)
    room.hold(C, 5, 38_000)
    room.sell(C)
    room.buy(A, 40_500)
    room.buy(B, 40_000)
    room.sim.depth[A] = 10
    room.until("09:25")
    p = view.page(c, room.clock.now())
    assert all(b["alive"] for b in p["beats"].values()) and p["same"] and p["times"]["first"].astimezone(KST).time() == time(9, 10) and p["recon"]["last"]["ok"] and p["recon"]["last"]["items"] == []
    rows = {r["symbol"]: r for r in p["plan"]}
    assert (rows[A]["orders"][0]["filled"], rows[A]["orders"][0]["paid"], rows[B]["result"]) == (10, 40_050, "매도 1호가가 매수 상한 초과")
    (h,) = p["held"]
    cost, now = 10 * 40_050, 10 * 40_000
    tax = MarketRules().tax(room.day)
    assert (h["qty"], h["days"], h["value"], h["net"]) == (10, 1, now, round(now - cost - (cost + now) * FEE - now * tax))
    t = p["trades"]["rows"][0]
    assert (t["buy"], t["net"], p["trades"]["wins"]) == (190_000, round(10_000 - 390_000 * FEE - 200_000 * tax), 1)
    assert p["kpi"]["worth"] == p["kpi"]["cash"] + now and p["checks"]["counts"] is False and not p["checks"]["ready"]
    assert {(e["what"], e["kind"]) for e in p["log"]} >= {("ORDER", "FILLED"), ("ORDER", "CANCELED")}
    later = room.clock.now() + timedelta(minutes=2)
    assert not view.page(c, later)["beats"]["GUARD"]["alive"] and view.trouble(c, later)[0] == "모의투자 주문·감시 프로그램 꺼짐" and view.trouble(c, room.clock.now()) is None
    json.dumps(p, default=str)


def test_screen_can_only_ask(room, web):
    c = room.conn
    assert web.get("/api/paper").status_code == 200
    ask = lambda **b: web.post("/api/paper/asks", json=b)
    assert web.post("/api/paper/asks", json={"kind": "HALT"}, headers={"x-stockdash": ""}).status_code == 403
    assert ask(kind="BUY").status_code == 400 and ask(kind="RELEASE", note="짧다").status_code == 400
    assert ask(kind="END").status_code == 200 and ask(kind="END").status_code == 400                                      # 처리 중인 요청을 또 넣지 않는다
    assert ask(kind="HALT").status_code == 200 == ask(kind="HALT").status_code                                           # 긴급 정지는 몇 번이든 받는다
    role = f"{c.execute('SELECT current_schema() AS s').fetchone()['s']}_web"
    c.execute(f"CREATE ROLE {role}")
    try:
        sql = (Path(__file__).parents[1] / "deploy" / "web_role.sql").read_text(encoding="utf-8")
        c.execute(sql.replace("SCHEMA public", f"SCHEMA {role.removesuffix('_web')}").replace("stockdash_web", role))
        c.execute(f"SET ROLE {role}")
        c.execute("INSERT INTO paper_ask (kind, body, note) VALUES ('HALT', '{}', NULL)")
        for q in ("INSERT INTO paper_ask (kind, ok) VALUES ('END', true)", "UPDATE paper_ask SET done_at = NULL", "DELETE FROM paper_ask", "INSERT INTO paper_state (state, reasons, by, note, at) VALUES ('OK', '{}', 'USER', '몰래 풀기', now())",
                  "UPDATE paper_order SET note = 'x'", "INSERT INTO paper_drill (name, code, ok, detail, at) VALUES ('x', 'x', true, '', now())"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(q)
    finally:
        c.execute("RESET ROLE")
        c.execute(f"DROP OWNED BY {role}")
        c.execute(f"DROP ROLE {role}")
    c.execute("INSERT INTO app_meta VALUES ('demo_now', '2027-02-25T11:27:04+09:00')")
    assert "예시 자료" in ask(kind="HALT").json()["detail"]


def test_small_stage_needs_real_evidence(room):
    c, run = room.conn, room.start()
    ids = lambda: {r["id"]: r["ok"] for r in view.checks(c, run)["rows"]}
    assert ids() == {"days": False, "trips": False, "wrong": True, "twice": True, "drills": False}
    days = cal.open_days(c, room.day - timedelta(days=40), room.day)[-20:]
    for d in days:
        book.save_plan(c, run, d, [], None, room.clock.now())
        book.close_day(c, run, d, 1, 1, 1, room.clock.now())
        book.recon(c, run, d, "마감 뒤", [], 0, room.clock.now())
    for n in range(20):
        c.execute("INSERT INTO paper_position (run_id, symbol, name, opened_on, qty, bought, buy_amount, sell_amount, closed_on) VALUES (%s, %s, 'x', %s, 0, 1, 1, 1, %s)", (run["id"], f"0D{n:03}0", days[0], days[1]))
    for n in drill.DRILLS:
        c.execute("INSERT INTO paper_drill (name, code, ok, detail, at) VALUES (%s, %s, true, '', now())", (n, drill.code()))
    assert all(ids().values()) and not view.checks(c, run)["ready"]                                                       # 연습은 모두 채워도 심사에 쓰지 않는다
    c.execute("UPDATE paper_run SET kind = 'PAPER'")
    assert view.checks(c, book.run_now(c))["ready"]
    book.recon(c, run, days[3], "정기", [{"symbol": A, "name": "x", "mine": 1, "broker": 2, "price": 1}], 0, room.clock.now())
    assert ids()["days"] is False and ids()["wrong"] is False


def test_verify_and_show(room, capsys):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.until("15:45")
    out = []
    room.conn.execute("UPDATE paper_run SET started_on = %s", (room.day - timedelta(days=1),))
    assert report.verify(room.conn, room.clock.now() + timedelta(minutes=10), 1, out.append) and out[0].startswith("✓ 최근 1거래일")
    assert not report.verify(room.conn, room.clock.now(), 20, out.append)
    assert report.show(room.conn, room.clock.now()) and "훈련 0A0010  FILLED 24/24주" in capsys.readouterr().out


def test_no_account_number_or_name_leaves_the_program(room, caplog):
    """기록과 알림에 계좌번호가 없고, 알림에는 종목과 금액도 없다."""
    told = []
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.guard.tell = lambda title, body: told.append(title + body)
    room.sim.held[A] = [9, 360_000]
    room.until("09:21")
    dump = str(room.conn.execute("SELECT * FROM paper_event").fetchall()) + str(room.conn.execute("SELECT * FROM paper_recon").fetchall()) + caplog.text
    assert drill.KEYS["kis_paper_account"][:8] not in dump
    said = " ".join(told + [r["message"] for r in room.conn.execute("SELECT message FROM alert_log")])
    assert len(told) == 1 and A not in said and "훈련" not in said and not re.search(r"\d,\d{3}", said)


def test_command_explains_a_refused_request(room, capsys):
    """받을 수 없는 요청은 까닭을 적고 끝난다. 요청 줄도 남기지 않는다."""
    assert not report.ask(room.conn, "RELEASE", {}, "짧음", wait=0) and capsys.readouterr().out.startswith("✗ 해제 사유를 5자 이상")
    assert not room.conn.execute("SELECT 1 FROM paper_ask").fetchone()


def test_sim_refuses_what_a_broker_would(tmp_path):
    clock = Clock(datetime(2027, 3, 3, 10, tzinfo=KST))
    sim = Sim(clock, cash=100_000, price={A: (10_010, 10_000)})
    b = PaperBroker(Settings(dsn="", state_dir=tmp_path, **drill.KEYS), now=clock.now, **sim.http_kw())
    for side, qty in (("BUY", 100), ("SELL", 1)):
        with pytest.raises(Refused):
            b.order(side, A, qty, 10_010)
    org, no = b.order("BUY", A, 3, 9_000)
    assert b.cash(A, 10_010) < 100_000 - 27_000
    b.cancel(org, no)
    rows = b.orders(clock.now().date())
    assert (rows[0].canceled, rows[1].origin, plain(no)) == (3, rows[0].no.lstrip("0"), rows[0].no.lstrip("0")) and CASH and Jsonb


# ───────────── 10. 주문과 감시의 역할 ─────────────
def test_only_the_guard_writes_the_state_and_it_cannot_order(tmp_path):
    """상태는 감시만 적고, 감시의 연결에는 주문도 취소도 토큰 발급도 없다."""
    folder = ROOT / "src" / "stockdash"
    writers = {p.name for p in folder.rglob("*.py") if re.search(r"set_state\(|INTO paper_state", p.read_text(encoding="utf-8"))}
    assert writers == {"book.py", "guard.py"}
    text = (folder / "trade" / "guard.py").read_text(encoding="utf-8")
    assert "PaperBroker" not in text and "Trader" not in text and "from .trader" not in text
    assert not {"order", "cancel", "_send", "ready"} & set(dir(PaperReader)) and CASH not in PaperReader.TRADE
    calls = []
    b = PaperReader(Settings(dsn="", state_dir=tmp_path, **drill.KEYS), transport=httpx.MockTransport(lambda req: calls.append(req)), sleep=lambda s: None)
    for path in (ORDER, CANCEL, CASH):
        with pytest.raises(ApiError, match="조회 주소가 아닙니다"):
            b.call(path, "VTTC0012U", {})
    with pytest.raises(ApiError) as e:
        b.holdings()
    assert e.value.code == "TOKEN" and calls == []                                                                        # 토큰이 없어도 스스로 받지 않는다
    assert {f"src/stockdash/trade/{p.name}" for p in (folder / "trade").glob("*.py")} - set(base.FILES) == {f"src/stockdash/trade/{n}.py" for n in ("__init__", "drill", "plan", "report", "sim", "view")}


def test_database_checks_everything_right_before_sending(room):
    c, run = room.conn, room.start()
    room.stock(A, 40_050, 40_000)
    room.stock(B, 40_050, 40_000)
    room.hold(B, 5, 40_000)
    room.buy(A, 40_500)
    room.sell(B)
    now = datetime.combine(room.day, time(9, 10), KST)
    book.save_plan(c, run, room.day, room.rows, None, now)
    buy, sell = (book.create(c, run, room.day, next(p for p in book.plan(c, run, room.day) if p["side"] == side), 1, 5, 40_000, {}, "x", now) for side in ("BUY", "SELL"))

    def why(order, at=now):
        """보내 보고 되돌린다."""
        try:
            with c.transaction(force_rollback=True):
                return None if book.claim(c, order, at) else "없음"
        except book.Blocked as e:
            return str(e)
    beat = lambda at=now, ready=True: book.beat(c, "GUARD", at, None, ready, "x", None, None)
    beat()
    assert why(buy) is None is why(sell)
    for old in (now - timedelta(seconds=31), now + timedelta(seconds=6)):
        beat(old)
        assert why(buy) == why(sell) == "감시 프로그램 신호 없음"
    beat(ready=False)
    assert why(sell) == "감시 프로그램 신호 없음"
    for at in (datetime.combine(room.day, time(8, 59, 59), KST), datetime.combine(room.day, time(15, 30), KST)):
        beat(at)
        assert why(sell, at) == "정규장 시간 아님"
    beat()
    book.set_state(c, "BUY_HALT", ["x"], now)
    assert why(buy) == "매수 정지" and why(sell) is None
    book.set_state(c, "FULL_HALT", ["x"], now)
    assert why(sell) == "전체 정지"
    book.set_state(c, "OK", [], now)
    room.ask("HALT")
    assert why(buy) == why(sell) == "정지 요청"                                                                            # 감시가 처리하기 전이라도 누른 순간부터 막힌다
    a = book.asks(c)[0]
    with pytest.raises(psycopg.Error, match="전체 정지를 먼저"):
        book.answer(c, a, True, "처리함", now)
    with pytest.raises(psycopg.errors.CheckViolation):
        c.execute("INSERT INTO paper_ask (kind, source) VALUES ('RELEASE', 'ORDER')")
    with pytest.raises(psycopg.Error, match="추가만"):
        c.execute("DELETE FROM paper_ask")
    c.execute("ALTER TABLE paper_state DISABLE TRIGGER USER")
    c.execute("DELETE FROM paper_state")
    c.execute("ALTER TABLE paper_ask DISABLE TRIGGER USER")
    c.execute("DELETE FROM paper_ask")
    assert why(sell) == "전체 정지"                                                                                        # 상태를 적은 적이 없으면 정지로 본다


def test_a_stop_works_even_when_the_guard_is_dead(room):
    room.start()
    for s in (A, B):
        room.stock(s, 40_050, 40_000)
        room.buy(s, 40_500)
    room.sim.depth = {A: 0}
    room.until("09:10:01")
    room.guard = None
    room.ask("HALT")
    room.until("09:12")
    assert one(room, A)["status"] == "CANCELED" and len(room.sim.sent) == 2 and state(room)[0] == "OK"          # 취소까지 했지만 상태는 아직 적히지 않았다
    room.boot_guard()
    room.until("09:13")
    assert state(room) == ("FULL_HALT", ["직접 정지"]) and book.asks(room.conn) == []


def test_a_silent_order_program_stops_everything(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.until("08:50")
    room.trader = None
    room.until("08:59:59")
    assert state(room)[0] == "OK"                                                                                          # 주문이 나가지 않는 때에는 꺼져 있어도 멈추지 않는다
    room.until("09:02")
    assert state(room) == ("FULL_HALT", ["주문 프로그램 신호 없음"])
    room.ask("RELEASE", "다시 켤 예정임")
    room.until("09:04")
    assert "주문 프로그램이 꺼져 있음" in said(room)["result"]
    room.boot()
    room.ask("RELEASE", "다시 켰음")
    room.until("15:45")
    assert state(room)[0] == "OK" and one(room, A)["status"] == "FILLED" and room.fair() == []


def test_three_refusals_for_the_same_reason_stop_buying(room):
    room.start()
    for s in (A, B, C, "0A0040"):
        room.stock(s, 40_050, 40_000)
        room.buy(s, 40_500)
    free, room.sim._free = room.sim._free, lambda: 50_000_000                                                              # 살 수 있다고 답하고는 주문을 거절한다
    order = room.sim._order
    room.sim._order = lambda tr, b: room.sim._no("APBK0952", "주문가능금액을 초과했습니다.")
    room.until("09:21")
    assert [o["status"] for o in room.orders()] == ["REJECTED"] * 3 and state(room) == ("BUY_HALT", ["같은 이유의 주문 거절 3번"]) and results(room)["0A0040", "BUY"] == "매수 정지"
    room.until("15:45")
    room.sim._free, room.sim._order, room.day = free, order, room.day + timedelta(days=1)
    room.clock.at = datetime.combine(room.day, time(8, 5), KST)
    room.until("08:12")
    assert state(room)[0] == "OK"


def test_the_guard_does_not_trust_what_the_order_program_wrote(room):
    """체결과 계좌는 맞는데 주문 프로그램의 보유 기록만 틀린 때. 그대로 두면 다음 날 틀린 수량을 판다."""
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.until("09:12")
    room.conn.execute("UPDATE paper_position SET qty = qty - 1")
    room.until("09:40")
    assert state(room) == ("FULL_HALT", ["보유 수량 불일치"])
    (i,) = view.page(room.conn, room.clock.now())["recon"]["last"]["items"]
    assert (i["mine"], i["broker"], i["kept"]) == (24, 24, 23)
    room.ask("RELEASE", "계좌에 맞추기", adopt=True)
    room.until("09:42")
    assert "체결 합계와 보유 기록이 서로 다름" in said(room)["result"] and state(room)[0] == "FULL_HALT"


def test_two_versions_do_not_trade_together(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.buy(A, 40_500)
    room.guard.code = "옛 코드"
    room.until("09:21")
    assert room.orders() == [] and results(room)[A, "BUY"] == "주문과 감시 프로그램의 버전이 다름" and not view.page(room.conn, room.clock.now())["same"]
    room.ask("END", now=True)
    room.until("09:22")
    room.ask("START", strategy="surge:volume")
    room.until("09:24")
    assert "감시 프로그램이 꺼져 있거나 버전이 다름" in said(room)["result"]


def test_the_order_program_renews_a_token_the_guard_was_refused(room):
    room.start()
    room.stock(A, 40_050, 40_000)
    room.until("09:05")
    assert room.sim.tokens == 1 and book.beats(room.conn)["GUARD"]["needs"] is None
    room.sim.faults = [("inquire-daily-ccld", "EGW00123")] * 3
    room.until("09:08")
    assert room.sim.tokens == 2 and room.sim.faults == [] and book.beats(room.conn)["GUARD"]["ready"] and state(room)[0] == "OK"


def test_programs_with_one_key_share_the_turns(tmp_path):
    clock, sent = Clock(datetime(2027, 3, 3, 9, tzinfo=KST)), []

    def server(req):
        sent.append(clock.now())
        return httpx.Response(200, headers={"date": "Wed, 03 Mar 2027 00:00:05 GMT"})
    a, b = (Http(per_second=0.5, timeout=1, secrets=[], transport=httpx.MockTransport(server), sleep=clock.sleep, clock=clock.monotonic, turns=tmp_path / "turn", wall=clock.now) for _ in range(2))
    for h in (a, b, a, a, b):
        h.request("GET", "https://x/", lambda res: None)
    assert [(y - x).total_seconds() for x, y in pairwise(sent)] == [2, 2, 2, 2]
    assert (list(a.skews), list(b.skews)) == ([1.5, -0.5], [3.5, -2.5])                                                    # 서버는 늘 5초라고 답한다. 초 아래는 모르므로 가운데로 본다
    b.take_turn()
    ready = clock.now()
    b.request("GET", "https://x/", lambda res: None)
    assert clock.now() == ready                                                                                            # 미리 받은 차례는 기다리지 않는다
    (tmp_path / "turn").write_text("9e12")                                                                                 # 기계를 다시 켜 시계가 처음부터 센 것과 같다
    a.request("GET", "https://x/", lambda res: None)
    assert clock.now() == ready


def test_an_existing_ledger_is_carried_over(conn):
    """한 프로그램이던 때의 DB에 새 표를 더한다. 사람이 맞춘 수량은 체결 합계와 달라 그 차이를 옮긴다."""
    c = conn
    with c.transaction(force_rollback=True):
        c.execute("DROP VIEW paper_holding")
        c.execute("DROP TABLE paper_adjust, paper_beat")
        c.execute("DROP TRIGGER guard ON paper_ask; DROP TRIGGER no_delete ON paper_ask; DROP TRIGGER send ON paper_order")
        c.execute("DROP FUNCTION paper_ask_guard(), paper_order_send(), paper_adjust_guard()")
        c.execute("ALTER TABLE paper_ask DROP COLUMN source")
        c.execute("CREATE TABLE paper_beat (id boolean PRIMARY KEY DEFAULT true CHECK (id), at timestamptz NOT NULL, contact_at timestamptz, ready boolean NOT NULL, note text)")
        c.execute("INSERT INTO paper_beat (at, ready) VALUES (now(), true)")
        day = date(2027, 3, 3)
        book.start(c, "x", "x", "PRACTICE", 20_000_000, 1_000_000, {}, day, datetime.now(KST))
        run = book.run_now(c)
        c.execute("INSERT INTO paper_position (run_id, symbol, name, opened_on, qty, bought, buy_amount) VALUES (%s, %s, 'x', %s, 50, 50, 400000)", (run["id"], A, day))
        assert "020_paper_guard.sql" in db.init_schema(c)
        assert book.compare(c, run, [{"symbol": A, "name": "x", "qty": 50, "price": 8000}])[0] == {"symbol": A, "name": "x", "mine": 50, "broker": 50, "kept": 50, "price": 8000}
        assert book.beats(c) == {} and guard.LOSS == 0.02
