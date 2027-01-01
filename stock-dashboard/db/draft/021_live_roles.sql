-- 실계좌 주문의 DB 계정 초안. 구현할 때 deploy/로 옮긴다. docs/16_실계좌_주문_설계서.md 3절.
-- 주문은 주문과 체결만, 감시는 판정만 적는다. 어느 쪽도 허가, 단계, 승인을 만들 수 없다.
GRANT USAGE ON SCHEMA public TO stockdash_order, stockdash_guard;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO stockdash_order, stockdash_guard;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO stockdash_order, stockdash_guard;

-- 주문 프로그램
GRANT INSERT ON approval_check, risk_check, order_intent, order_event, fill, cash_reservation, position TO stockdash_order;
GRANT UPDATE (status, filled_qty, canceled_qty, rejected_qty, broker_org, broker_order_no, broker_time, sent_at, closed_at, note) ON order_intent TO stockdash_order;
GRANT UPDATE (released_at) ON cash_reservation TO stockdash_order;
GRANT UPDATE (qty, cost_amount, bought_qty, buy_amount, sell_amount, closed_on) ON position TO stockdash_order;
GRANT INSERT (kind, source, body, note, at), UPDATE (done_at, ok, result) ON live_ask TO stockdash_order;
GRANT INSERT, UPDATE ON live_beat TO stockdash_order, stockdash_guard;

-- 대조·감시 프로그램
GRANT INSERT ON system_state, broker_snapshot, recon_result, live_settle, live_adjust, cost_actual, equity_daily, alert_log TO stockdash_guard;
GRANT UPDATE (done_at, ok, result) ON live_ask TO stockdash_guard;

-- 화면. 요청은 넣기만 하고 요청한 쪽(source)을 적을 수 없다
GRANT INSERT (kind, body, note) ON live_ask TO stockdash_web;
GRANT INSERT (shown_live) ON approval TO stockdash_web;
