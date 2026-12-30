"""실계좌 주문의 설계 초안(db/draft/020_live.sql)이 설계서대로 막는지 본다. 주문을 보내는 코드는 없고 표의 규칙만 시험한다."""

import re
from datetime import date, datetime, time, timedelta

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from stockdash import cal
from stockdash.config import KST, ROOT, load_hours

D, V, A, B = date(2027, 3, 10), "v1", "000010", "000020"
DRAFT = ROOT / "db" / "draft"


def at(hhmm, day=D):
    return datetime.combine(day, time.fromisoformat(hhmm), KST)


NOW, END = at("09:10"), at("09:20")


@pytest.fixture
def live(conn, settings):
    """소액 실전 단계의 모델, 열린 허가, 정상 상태, 살아 있는 감시"""
    conn.execute((DRAFT / "020_live.sql").read_text(encoding="utf-8"))
    cal.save_days(conn, {D + timedelta(i): (D + timedelta(i)).weekday() < 5 for i in range(-10, 40)}, load_hours(settings.hours_file), "시험")
    for v in (V, "TRIAL"):
        conn.execute("INSERT INTO strategy_version (version, recipe, recipe_hash) VALUES (%s, '{}', %s)", (v, v))
    stage(conn, "SMALL")
    permit(conn)
    state(conn, "OK")
    beat(conn, NOW)
    return conn


def stage(conn, name, by="USER"):
    conn.execute("INSERT INTO stage_history (version, stage, reason, evidence, decided_by) VALUES (%s, %s, '시험', '{}', %s)", (V, name, by))


def permit(conn, version=V, level="SMALL", total=5_000_000, each=1_000_000, slots=5, buys=5, start=D, end=D + timedelta(days=30)):
    return conn.execute("INSERT INTO live_permit (version, level, total, per_symbol, slots, buys_a_day, starts_on, ends_on, account_mark, evidence, opened_by, opened_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'x', '{}', '시험', %s) RETURNING id", (version, level, total, each, slots, buys, start, end, NOW)).fetchone()["id"]


def close(conn):
    conn.execute("UPDATE live_permit SET closed_at = %s, closed_why = '시험' WHERE closed_at IS NULL", (NOW,))


def state(conn, name, by="SYSTEM", note=None):
    conn.execute("INSERT INTO system_state (state, reasons, by, user_note, judged_at) VALUES (%s, %s, %s, %s, %s)", (name, [] if name == "OK" else ["시험"], by, note, NOW))


def beat(conn, when, ready=True):
    conn.execute("INSERT INTO live_beat (program, at, ready, code) VALUES ('GUARD', %s, %s, 'x') ON CONFLICT (program) DO UPDATE SET at = EXCLUDED.at, ready = EXCLUDED.ready", (when, ready))


def approve(conn, symbol=A, side="BUY", qty=50, bound=10_000, kind="NOW", version=V, shown=True, when=NOW, until=END):
    return conn.execute("INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, granted_at, expires_at, shown_live) VALUES (%s, %s, %s, %s, %s, %s, %s, '시험', %s, %s, %s) RETURNING id",
                        (D, version, symbol, side, qty, bound if side == "BUY" else None, kind, when, until, shown)).fetchone()["id"]


def save(conn, approval, symbol=A, side="BUY", qty=50, price=10_000, attempt=1, version=V, **more):
    risk = conn.execute("INSERT INTO risk_check (trade_date, version, symbol, side, limits, binding, qty, price) VALUES (%s, %s, %s, %s, '{}', 'x', %s, %s) RETURNING id", (D, version, symbol, side, qty, price)).fetchone()["id"]
    row = {"trade_date": D, "version": version, "symbol": symbol, "side": side, "attempt_no": attempt, "approval_id": approval, "risk_check_id": risk, "qty": qty, "limit_price": price} | more
    return conn.execute(sql.SQL("INSERT INTO order_intent ({}) VALUES ({}) RETURNING id").format(sql.SQL(", ").join(map(sql.Identifier, row)), sql.SQL(", ").join(sql.Placeholder() * len(row))), list(row.values())).fetchone()["id"]


def send(conn, order, when=NOW):
    return conn.execute("UPDATE order_intent SET status = 'SENT', sent_at = %s WHERE id = %s AND status = 'SAVED'", (when, order)).rowcount


def move(conn, order, status, **cols):
    conn.execute(sql.SQL("UPDATE order_intent SET status = %s{} WHERE id = %s").format(sql.SQL("").join(sql.SQL(", {} = {}").format(sql.Identifier(k), sql.Literal(v)) for k, v in cols.items())), (status, order))


def hold(conn, symbol=A, qty=50, cost=500_000, version=V):
    conn.execute("INSERT INTO position (version, symbol, opened_on, qty, cost_amount, stop_price) VALUES (%s, %s, '2027-03-02', %s, %s, 1)", (version, symbol, qty, cost))


def ask(conn, kind="HALT", note=None, source="USER"):
    return conn.execute("INSERT INTO live_ask (kind, note, source) VALUES (%s, %s, %s) RETURNING id", (kind, note, source)).fetchone()["id"]


def refuses(text):
    return pytest.raises(psycopg.Error, match=text)


# ───────────── 허가 ─────────────
def test_a_normal_order_is_sent_once(live):
    o = save(live, approve(live))
    assert send(live, o) == 1 and send(live, o) == 0                         # 두 번째는 바뀐 행이 없다


@pytest.mark.parametrize("over", [{"total": 5_000_001}, {"each": 1_000_001}, {"slots": 6}, {"buys": 6}, {"end": D + timedelta(days=31)}, {"level": "TRIAL"}, {"version": "TRIAL", "level": "TRIAL"}])
def test_permit_cannot_exceed_the_design(live, over):
    close(live)
    with refuses("violates check"):
        permit(live, **over)


def test_permit_needs_the_stage_and_only_closes(live):
    with refuses("live_permit_one"):
        permit(live)
    with refuses("닫을 수만"):
        live.execute("UPDATE live_permit SET total = 1000")
    close(live)
    with refuses("닫을 수만"):
        live.execute("UPDATE live_permit SET closed_at = NULL, closed_why = NULL")
    stage(live, "PAPER", "SYSTEM")
    with refuses("소액 실전 단계인"):
        permit(live)
    with refuses("small_by_user"):
        stage(live, "SMALL", "SYSTEM")


def test_buying_stops_with_the_permit_but_selling_does_not(live):
    first, second = save(live, approve(live)), approve(live, B)
    hold(live, "000030")
    close(live)
    with refuses("허가가 없습니다"):
        save(live, second, B)
    with refuses("허가가 없습니다"):
        send(live, first)
    with refuses("주문 구분이 지금과 다릅니다"):
        approve(live, "000040")
    assert send(live, save(live, approve(live, "000030", "SELL"), "000030", "SELL")) == 1    # 허가가 끝나도 가진 종목은 판다


def test_buying_stops_when_the_stage_goes_down(live):
    o = save(live, approve(live))
    stage(live, "PAPER", "SYSTEM")
    with refuses("허가가 없습니다"):
        send(live, o)


# ───────────── 승인 ─────────────
def test_the_screen_and_the_permit_must_agree(live):
    with refuses("주문 구분이 지금과 다릅니다"):
        approve(live, shown=False)                                             # 화면은 연습인데 실제로 나가는 때
    real = approve(live)
    close(live)
    with refuses("주문 구분이 지금과 다릅니다"):
        approve(live, B)                                                       # 화면은 실제인데 닫힌 때
    drill = approve(live, B, shown=False)
    rows = {r["id"]: r["practice"] for r in live.execute("SELECT id, practice FROM approval")}
    assert rows == {real: False, drill: True}
    permit(live)
    with refuses("연습이거나 취소한"):
        save(live, drill, B)


def test_practice_cannot_be_written_by_hand(live):
    close(live)
    live.execute("INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, granted_at, expires_at, practice) VALUES (%s, %s, %s, 'BUY', 1, 1, 'NOW', 'x', %s, %s, false)", (D, V, A, NOW, at("09:20")))
    assert live.execute("SELECT practice FROM approval").fetchone()["practice"] is True


@pytest.mark.parametrize("bad, text", [
    ({"symbol": B}, "승인한 종목"), ({"qty": 51}, "승인한 수량"), ({"price": 10_050}, "매수 상한"), ({"attempt": 2}, "더 시도"), ({"status": "SENT", "sent_at": NOW}, "저장 상태로만"), ({"filled_qty": 1}, "저장 상태로만")])
def test_an_order_stays_inside_the_approval(live, bad, text):
    with refuses(text):
        save(live, approve(live), **bad)


def test_two_sells_never_exceed_the_approval(live):
    hold(live)
    a = approve(live, side="SELL")
    first = save(live, a, side="SELL")
    send(live, first)
    move(live, first, "PARTIAL", filled_qty=30, broker_order_no="1")
    move(live, first, "CANCELED", canceled_qty=20)
    with refuses("승인한 수량"):
        save(live, a, side="SELL", qty=21, attempt=2)
    second = save(live, a, side="SELL", qty=20, attempt=2)
    move(live, second, "NOT_SENT")
    with refuses("더 시도"):
        save(live, a, side="SELL", qty=20, attempt=3)


# ───────────── 한도 ─────────────
def test_limits_count_positions_and_open_orders(live):
    hold(live, "000030", 10, 3_600_000)
    save(live, approve(live, qty=100), qty=90)                                  # 90만 원. 남은 50만 원
    save(live, approve(live, "000040"), "000040", qty=1)                         # 남은 49만 원
    with refuses("전체 한도"):
        save(live, approve(live, B), B)
    with refuses("종목 한도"):
        save(live, approve(live, "000050", qty=101), "000050", qty=101)


def test_slots_and_daily_count(live):
    for n in range(4):
        hold(live, f"10000{n}", 1, 10_000)
    save(live, approve(live), qty=1)
    with refuses("종목 수 한도"):
        save(live, approve(live, B), B, qty=1)
    live.execute("UPDATE position SET closed_on = %s", (D,))
    for n in range(4):
        save(live, approve(live, f"20000{n}"), f"20000{n}", qty=1)
    live.execute("UPDATE order_intent SET status = 'NOT_SENT'")
    with refuses("하루 매수 건수"):
        save(live, approve(live, "300000"), "300000", qty=1)


def test_cannot_sell_more_than_held_or_buy_twice(live):
    with refuses("주문 구분이 지금과 다릅니다"):
        approve(live, side="SELL")                                             # 가진 것이 없으면 실제 매도 승인도 없다
    hold(live, qty=10)
    with refuses("보유 수량"):
        save(live, approve(live, side="SELL"), side="SELL", qty=11)
    with refuses("이미 보유"):
        save(live, approve(live))


def test_trial_is_one_share(live):
    close(live)
    permit(live, "TRIAL", "TRIAL", 100_000, 50_000, 2, 2, D, D + timedelta(days=7))
    a = approve(live, version="TRIAL")
    with refuses("한 주만"):
        save(live, a, version="TRIAL", qty=2)
    assert send(live, save(live, a, version="TRIAL", qty=1)) == 1


# ───────────── 보내기 직전 ─────────────
@pytest.mark.parametrize("spoil, text", [
    (lambda c: state(c, "BUY_HALT"), "정지 상태"), (lambda c: state(c, "FULL_HALT"), "정지 상태"), (ask, "정지 요청"),
    (lambda c: beat(c, NOW - timedelta(seconds=31)), "감시 프로그램"), (lambda c: beat(c, NOW, False), "감시 프로그램"), (lambda c: beat(c, NOW + timedelta(minutes=1)), "감시 프로그램"),
    (lambda c: c.execute("DELETE FROM live_beat"), "감시 프로그램")])
def test_nothing_is_sent_when_something_is_wrong(live, spoil, text):
    o = save(live, approve(live))
    spoil(live)
    with refuses(text):
        send(live, o)
    assert live.execute("SELECT status FROM order_intent").fetchone()["status"] == "SAVED"


def test_no_state_means_stopped(conn, settings):
    conn.execute((DRAFT / "020_live.sql").read_text(encoding="utf-8"))
    cal.save_days(conn, {D: True}, load_hours(settings.hours_file), "시험")
    conn.execute("INSERT INTO strategy_version (version, recipe, recipe_hash) VALUES (%s, '{}', 'x')", (V,))
    stage(conn, "SMALL")
    permit(conn)
    beat(conn, NOW)
    o = save(conn, approve(conn))
    with refuses("정지 상태"):
        send(conn, o)


def test_only_in_regular_hours_and_while_approved(live):
    o = save(live, approve(live))
    with refuses("승인이 끝났습니다"):
        send(live, o, at("09:20"))
    late = save(live, approve(live, B, until=at("20:00")), B)
    beat(live, at("16:30"))
    with refuses("정규장 시간"):
        send(live, late, at("16:30"))                                          # 애프터마켓에는 보내지 않는다


def test_selling_during_a_halt(live):
    hold(live)
    a = approve(live, side="SELL")                                             # 아침의 매도 승인. 정지로 쓰지 못했다
    morning = save(live, a, side="SELL")
    state(live, "FULL_HALT")
    with refuses("정지 상태"):
        send(live, morning)
    move(live, morning, "NOT_SENT")
    with refuses("halt_sell"):
        approve(live, side="SELL", kind="HALT_SELL", until=NOW + timedelta(minutes=11))
    h = approve(live, side="SELL", kind="HALT_SELL", until=NOW + timedelta(minutes=10))      # 아침 승인이 남아 있어도 들어간다
    assert send(live, save(live, h, side="SELL", attempt=2)) == 1


def test_daily_loss_stops_buying_only(live):
    hold(live, B)
    state(live, "BUY_HALT")
    assert send(live, save(live, approve(live, B, "SELL"), B, "SELL")) == 1


# ───────────── 정지 요청과 기록 ─────────────
def test_a_halt_request_closes_only_after_the_halt(live):
    n = ask(live)
    done = "UPDATE live_ask SET done_at = now(), ok = true WHERE id = %s"
    with refuses("전체 정지를 먼저"):
        live.execute(done, (n,))
    state(live, "FULL_HALT")
    live.execute(done, (n,))
    with refuses("한 번 적을"):
        live.execute(done, (n,))
    with refuses("violates check"):
        ask(live, "RELEASE", "확인")
    with refuses("release_note"):
        state(live, "OK", "USER", "확인")
    with refuses("violates check"):
        ask(live, "RELEASE", "원인을 확인했음", source="ORDER")


def test_sent_orders_keep_their_identity(live):
    o = save(live, approve(live))
    send(live, o)
    move(live, o, "ACCEPTED", broker_order_no="7")
    for q in ("UPDATE order_intent SET broker_order_no = '8'", "UPDATE order_intent SET sent_at = now()", "DELETE FROM order_intent", "UPDATE order_intent SET qty = 1"):
        with pytest.raises(psycopg.Error):
            live.execute(q)


def test_holding_is_counted_from_fills(live):
    o = save(live, approve(live))
    send(live, o)
    live.execute("INSERT INTO fill (intent_id, cum_qty_after, qty, amount) VALUES (%s, 30, 30, 300000), (%s, 50, 20, 200000)", (o, o))
    assert live.execute("SELECT * FROM live_holding").fetchall() == [{"symbol": A, "qty": 50}]
    live.execute("INSERT INTO live_adjust (symbol, day, qty, ask_id, at) VALUES (%s, %s, 50, %s, %s)", (A, D, ask(live, "ADOPT"), NOW))
    assert live.execute("SELECT qty FROM live_holding").fetchone()["qty"] == 100


# ───────────── 권한 ─────────────
def test_each_program_writes_only_its_own_part(live):
    schema = live.execute("SELECT current_schema() AS s").fetchone()["s"]
    roles = {n: f"{schema}_{n}" for n in ("order", "guard", "web")}
    text = (ROOT / "deploy" / "web_role.sql").read_text(encoding="utf-8") + (DRAFT / "020_live_roles.sql").read_text(encoding="utf-8")
    text = text.replace("SCHEMA public", f"SCHEMA {schema}")
    for n, r in roles.items():
        live.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(r)))
        text = text.replace(f"stockdash_{n}", r)
    opened = f"INSERT INTO live_permit (version, level, total, per_symbol, slots, buys_a_day, starts_on, ends_on, account_mark, evidence, opened_by, opened_at) VALUES ('{V}', 'SMALL', 1, 1, 1, 1, '{D}', '{D}', 'x', '{{}}', 'x', now())"
    raised = f"INSERT INTO stage_history (version, stage, reason, evidence, decided_by) VALUES ('{V}', 'SMALL', 'x', '{{}}', 'USER')"
    granted = f"INSERT INTO approval (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, expires_at) VALUES ('{D}', '{V}', '000099', 'BUY', 1, 1, 'NOW', 'x', 'infinity')"
    released = "INSERT INTO system_state (state, reasons) VALUES ('OK', '{}')"
    ordered = f"INSERT INTO order_intent (trade_date, version, symbol, side, approval_id, qty, limit_price) VALUES ('{D}', '{V}', '{A}', 'BUY', 1, 1, 1)"
    filled = "INSERT INTO fill (intent_id, cum_qty_after, qty, amount) VALUES (1, 1, 1, 1)"
    try:
        live.execute(text)
        live.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(roles["web"])))
        a = approve(live)
        live.execute("INSERT INTO live_ask (kind, body, note) VALUES ('CANCEL', %s, NULL)", (Jsonb({"order": 1}),))
        denied(live, opened, raised, released, ordered, filled, "INSERT INTO live_ask (kind, source) VALUES ('HALT', 'ORDER')", "UPDATE live_ask SET done_at = now()", "UPDATE live_permit SET closed_at = NULL")
        live.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(roles["order"])))
        assert send(live, save(live, a)) == 1                                   # 주문 프로그램은 주문을 만들고 보낸다
        ask(live, source="ORDER")
        denied(live, opened, raised, released, granted, "INSERT INTO recon_result (item, mine, broker) VALUES ('x', 1, 1)", "UPDATE order_intent SET qty = 1", "ALTER TABLE order_intent DISABLE TRIGGER ALL")
        live.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(roles["guard"])))
        state(live, "FULL_HALT")
        live.execute("UPDATE live_ask SET done_at = now(), ok = true WHERE kind = 'HALT'")
        denied(live, opened, raised, granted, ordered, filled, "UPDATE order_intent SET status = 'NOT_SENT'")
    finally:
        live.execute("RESET ROLE")
        for r in roles.values():
            live.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(r)))
            live.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(r)))


def denied(conn, *queries):
    for q in queries:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(q)


# ───────────── 초안과 문서 ─────────────
def test_the_draft_is_not_installed(conn):
    assert conn.execute("SELECT to_regclass('live_permit') AS t").fetchone()["t"] is None      # init-db는 초안을 읽지 않는다


def test_the_document_and_the_draft_agree():
    doc, draft = (ROOT / "docs" / "16_실계좌_주문_설계서.md").read_text(encoding="utf-8"), (DRAFT / "020_live.sql").read_text(encoding="utf-8")
    for name in re.findall(r"CREATE (?:TABLE|VIEW) (\w+)", draft):
        assert f"`{name}`" in doc, name
    assert not re.search(r"\bTTTC\d{4}U", doc + draft)                            # 실계좌 주문의 거래 ID는 문서에도 적지 않는다
