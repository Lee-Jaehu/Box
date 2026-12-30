-- 실계좌 주문 표의 설계 초안. docs/16_실계좌_주문_설계서.md 6절.
-- 아직 `stockdash init-db`가 읽지 않는다. 구현할 때 db/로 옮기고 db.py의 SCHEMAS에 더한다. tests/test_live_design.py가 이 파일을 시험용 DB에서 돌려 본다.
-- schema.sql과 019_approval.sql의 표를 그대로 쓰고, 모의투자 표에는 있는데 실계좌 표에는 없던 보호를 더한다.

-- ───────────── 1. 허가: 실계좌로 주문할 수 있는 기간과 금액 ─────────────
-- 서버에서 사람이 명령으로 연다. 화면, 주문 프로그램, 감시 프로그램의 DB 계정은 넣을 수 없다. 한 달이 지나면 저절로 끝난다
CREATE TABLE live_permit (
  id           int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  version      text NOT NULL REFERENCES strategy_version,
  level        text NOT NULL CHECK (level IN ('TRIAL','SMALL')),        -- 시험 주문, 소액 실전. 자동 단계는 7단계에서 더한다
  total        bigint NOT NULL CHECK (total > 0), per_symbol bigint NOT NULL CHECK (per_symbol > 0),
  slots        int NOT NULL CHECK (slots > 0), buys_a_day int NOT NULL CHECK (buys_a_day BETWEEN 1 AND 20),
  starts_on    date NOT NULL, ends_on date NOT NULL,
  account_mark text NOT NULL,             -- 전용 계좌의 해시. 계좌번호는 적지 않는다. 설정이 가리키는 계좌와 다르면 프로그램이 켜지지 않는다
  evidence     jsonb NOT NULL,            -- 열 때 확인한 조건
  opened_by    text NOT NULL, opened_at timestamptz NOT NULL,
  closed_at    timestamptz, closed_why text,
  CHECK (ends_on BETWEEN starts_on AND starts_on + 30), CHECK ((closed_at IS NULL) = (closed_why IS NULL)),
  CHECK (level <> 'TRIAL' OR (version = 'TRIAL' AND total <= 100000 AND per_symbol <= 50000 AND slots <= 2 AND buys_a_day <= 4)),
  CHECK (level <> 'SMALL' OR (version <> 'TRIAL' AND total <= 5000000 AND per_symbol <= 1000000 AND slots <= 5 AND buys_a_day <= 5))
);
CREATE UNIQUE INDEX live_permit_one ON live_permit ((true)) WHERE closed_at IS NULL;

CREATE FUNCTION live_permit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.level = 'SMALL' AND 'SMALL' IS DISTINCT FROM (SELECT stage FROM stage_history WHERE version = NEW.version ORDER BY id DESC LIMIT 1) THEN
      RAISE EXCEPTION '소액 실전 단계인 모델만 열 수 있습니다';
    END IF;
  ELSIF OLD.closed_at IS NOT NULL OR to_jsonb(NEW) - 'closed_at' - 'closed_why' IS DISTINCT FROM to_jsonb(OLD) - 'closed_at' - 'closed_why' THEN
    RAISE EXCEPTION '허가는 닫을 수만 있습니다. 한도나 기간을 바꾸려면 새로 여세요';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT OR UPDATE ON live_permit FOR EACH ROW EXECUTE FUNCTION live_permit_guard();

-- 소액 실전으로 올리는 것도 사람만 한다. 지금까지는 자동 단계만 막혀 있었다
ALTER TABLE stage_history ADD CONSTRAINT small_by_user CHECK (stage <> 'SMALL' OR decided_by = 'USER');

-- 사는 것은 열린 허가의 기간 안에서만. 파는 것은 보유 종목이 있으면 허가가 끝난 뒤에도 된다. 허가가 끝났다고 가진 종목을 못 파는 일이 없어야 한다
CREATE FUNCTION live_permit_of(v text, s text, sd text, d date) RETURNS live_permit LANGUAGE sql STABLE AS $$
  SELECT p FROM live_permit p WHERE version = v AND CASE sd
    WHEN 'BUY' THEN closed_at IS NULL AND d BETWEEN starts_on AND ends_on
                    AND (level = 'TRIAL' OR 'SMALL' = (SELECT stage FROM stage_history WHERE version = v ORDER BY id DESC LIMIT 1))
    ELSE EXISTS (SELECT 1 FROM position WHERE version = v AND symbol = s AND closed_on IS NULL AND qty > 0) END
  ORDER BY id DESC LIMIT 1
$$;

-- ───────────── 2. 승인: 연습인지 실제인지 DB가 정한다 ─────────────
-- 화면에 '실제 주문'이라고 보였는지를 함께 받는다. 화면이 보여 준 것과 허가가 다르면 어느 쪽이든 받지 않는다
ALTER TABLE approval ADD COLUMN shown_live boolean NOT NULL DEFAULT false;
CREATE FUNCTION approval_mode() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p live_permit;
BEGIN
  p := live_permit_of(NEW.version, NEW.symbol, NEW.side, NEW.trade_date);
  IF NEW.shown_live IS DISTINCT FROM (p.id IS NOT NULL) THEN
    RAISE EXCEPTION '화면의 주문 구분이 지금과 다릅니다. 새로 고침 후 다시 승인';
  END IF;
  IF NEW.shown_live AND NEW.kind = 'AUTO' THEN RAISE EXCEPTION '사람의 승인만 받습니다'; END IF;
  NEW.practice := NOT NEW.shown_live;      -- 넣는 쪽이 무엇을 적었든 여기서 정한 값이 남는다
  RETURN NEW;
END $$;
CREATE TRIGGER mode BEFORE INSERT ON approval FOR EACH ROW EXECUTE FUNCTION approval_mode();

-- 정지 중 매도. 아침에 쓴 매도 승인이 남아 있어도 넣을 수 있어야 한다. 같은 종목의 이중 주문은 intent_one_open이 막는다
DROP INDEX approval_one_live;
CREATE UNIQUE INDEX approval_one_live ON approval (trade_date, version, symbol, side) WHERE revoked_at IS NULL AND kind <> 'HALT_SELL';
ALTER TABLE approval ADD CONSTRAINT halt_sell CHECK (kind <> 'HALT_SELL' OR (side = 'SELL' AND expires_at <= granted_at + interval '10 minutes'));

-- ───────────── 3. 프로그램의 소식과 요청 ─────────────
CREATE TABLE live_beat (                  -- 주문과 감시가 저마다 적는다. 상대가 30초 넘게 조용하면 새 주문을 보내지 않는다
  program text PRIMARY KEY CHECK (program IN ('ORDER','GUARD')),
  at timestamptz NOT NULL, contact_at timestamptz, ready boolean NOT NULL, code text NOT NULL, note text
);
CREATE TABLE live_ask (                   -- 화면의 요청. 처리하지 않은 HALT가 하나라도 있으면 주문을 보낼 수 없다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('HALT','RELEASE','CANCEL','ACCEPTED','NOT_SENT','RECON','ADOPT')),
  source text NOT NULL DEFAULT 'USER' CHECK (source IN ('USER','ORDER')),       -- 주문 프로그램은 정지만 요청할 수 있다
  body jsonb NOT NULL DEFAULT '{}', note text, at timestamptz NOT NULL DEFAULT now(), done_at timestamptz, ok boolean, result text,
  CHECK (source = 'USER' OR kind = 'HALT'), CHECK (kind <> 'RELEASE' OR char_length(note) >= 5)
);
CREATE INDEX ON live_ask (id) WHERE done_at IS NULL;

ALTER TABLE system_state ADD COLUMN by text NOT NULL DEFAULT 'SYSTEM' CHECK (by IN ('SYSTEM','USER'));
ALTER TABLE system_state ADD CONSTRAINT release_note CHECK (NOT (state = 'OK' AND by = 'USER') OR char_length(user_note) >= 5);

-- 정지 요청은 전체 정지를 적은 뒤에만 '처리함'이 된다. 요청의 내용은 바꿀 수 없다
CREATE FUNCTION live_ask_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.done_at IS NOT NULL OR to_jsonb(NEW) - 'done_at' - 'ok' - 'result' IS DISTINCT FROM to_jsonb(OLD) - 'done_at' - 'ok' - 'result' THEN
    RAISE EXCEPTION '요청에는 처리 결과만 한 번 적을 수 있습니다';
  END IF;
  IF OLD.kind = 'HALT' AND NOT EXISTS (SELECT 1 FROM system_state WHERE state = 'FULL_HALT' AND id = (SELECT max(id) FROM system_state)) THEN
    RAISE EXCEPTION '전체 정지를 먼저 적어야 합니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON live_ask FOR EACH ROW EXECUTE FUNCTION live_ask_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON live_ask FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- ───────────── 4. 주문: 한도와 승인을 DB에서 한 번 더 본다 ─────────────
ALTER TABLE order_intent ADD COLUMN note text, ADD COLUMN closed_at timestamptz;
ALTER TABLE order_intent ADD CONSTRAINT sent_needs_time CHECK (status IN ('SAVED','NOT_SENT') OR sent_at IS NOT NULL);
ALTER TABLE order_intent ALTER COLUMN risk_check_id SET NOT NULL;

CREATE FUNCTION live_intent_new() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a approval; p live_permit; used bigint; taken int; mine bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('stockdash:live'));           -- 한도 계산이 겹치지 않게 차례로 넣는다
  IF NEW.status <> 'SAVED' OR NEW.sent_at IS NOT NULL OR NEW.broker_order_no IS NOT NULL OR NEW.filled_qty + NEW.canceled_qty + NEW.rejected_qty > 0 THEN
    RAISE EXCEPTION '주문은 저장 상태로만 만들 수 있습니다';
  END IF;
  SELECT * INTO a FROM approval WHERE id = NEW.approval_id;
  IF (a.trade_date, a.version, a.symbol, a.side) IS DISTINCT FROM (NEW.trade_date, NEW.version, NEW.symbol, NEW.side) THEN
    RAISE EXCEPTION '승인한 종목이나 방향이 아닙니다';
  END IF;
  p := live_permit_of(NEW.version, NEW.symbol, NEW.side, NEW.trade_date);
  IF p.id IS NULL THEN RAISE EXCEPTION '실계좌 주문 허가가 없습니다'; END IF;
  IF NEW.attempt_no > (CASE WHEN a.kind = 'HALT_SELL' THEN 3 WHEN NEW.side = 'SELL' THEN 2 ELSE 1 END) THEN RAISE EXCEPTION '더 시도할 수 없습니다'; END IF;
  SELECT coalesce(sum(filled_qty), 0) INTO mine FROM order_intent WHERE approval_id = a.id;
  IF mine + NEW.qty > a.max_qty THEN RAISE EXCEPTION '승인한 수량을 넘습니다'; END IF;
  IF p.level = 'TRIAL' AND NEW.qty <> 1 THEN RAISE EXCEPTION '시험 주문은 한 주만 됩니다'; END IF;
  IF NEW.side = 'SELL' THEN
    IF NEW.qty > coalesce((SELECT qty FROM position WHERE symbol = NEW.symbol AND closed_on IS NULL), 0) THEN RAISE EXCEPTION '보유 수량을 넘습니다'; END IF;
    RETURN NEW;
  END IF;
  IF (SELECT count(*) FROM order_intent WHERE trade_date = NEW.trade_date AND side = 'BUY') >= p.buys_a_day THEN RAISE EXCEPTION '하루 매수 건수를 넘습니다'; END IF;
  IF NEW.limit_price > a.price_bound THEN RAISE EXCEPTION '승인한 매수 상한을 넘습니다'; END IF;
  IF EXISTS (SELECT 1 FROM position WHERE symbol = NEW.symbol AND closed_on IS NULL) THEN RAISE EXCEPTION '이미 보유한 종목입니다'; END IF;
  -- 보유 종목의 산 금액 + 아직 끝나지 않은 매수의 남은 금액. 수수료는 프로그램이 더 넉넉히 계산한다
  SELECT coalesce(sum(cost_amount), 0), count(*) INTO used, taken FROM position WHERE closed_on IS NULL;
  SELECT used + coalesce(sum(limit_price * (qty - filled_qty - canceled_qty - rejected_qty)), 0)::bigint, taken + count(*) FILTER (WHERE filled_qty = 0) INTO used, taken
    FROM order_intent WHERE side = 'BUY' AND status IN ('SAVED','SENT','ACCEPTED','PARTIAL','CANCELING','UNKNOWN','NEEDS_USER');
  IF NEW.limit_price * NEW.qty > p.per_symbol THEN RAISE EXCEPTION '종목 한도를 넘습니다'; END IF;
  IF used + NEW.limit_price * NEW.qty > p.total THEN RAISE EXCEPTION '전체 한도를 넘습니다'; END IF;
  IF taken >= p.slots THEN RAISE EXCEPTION '종목 수 한도를 넘습니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER live_new BEFORE INSERT ON order_intent FOR EACH ROW EXECUTE FUNCTION live_intent_new();

-- 보내기 직전. '저장됨 → 보냄'으로 바꾸는 문장이 여기를 지나야 하고, 바뀐 행이 하나일 때만 보낸다
CREATE FUNCTION live_intent_send() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a approval; s text; d trading_calendar;
BEGIN
  IF OLD.broker_order_no IS NOT NULL AND NEW.broker_order_no IS DISTINCT FROM OLD.broker_order_no THEN RAISE EXCEPTION '주문번호는 바꿀 수 없습니다'; END IF;
  IF OLD.sent_at IS NOT NULL AND NEW.sent_at IS DISTINCT FROM OLD.sent_at THEN RAISE EXCEPTION '보낸 시각은 바꿀 수 없습니다'; END IF;
  IF NOT (OLD.status = 'SAVED' AND NEW.status = 'SENT') THEN RETURN NEW; END IF;
  SELECT * INTO a FROM approval WHERE id = NEW.approval_id;
  IF a.revoked_at IS NOT NULL OR NEW.sent_at >= a.expires_at THEN RAISE EXCEPTION '승인이 끝났습니다'; END IF;
  IF (live_permit_of(NEW.version, NEW.symbol, NEW.side, NEW.trade_date)).id IS NULL THEN RAISE EXCEPTION '실계좌 주문 허가가 없습니다'; END IF;
  SELECT * INTO d FROM trading_calendar WHERE trade_date = NEW.trade_date AND is_open;
  IF d.open_at IS NULL OR NOT (NEW.sent_at >= d.open_at AND NEW.sent_at < d.close_at) THEN RAISE EXCEPTION '정규장 시간이 아닙니다'; END IF;
  IF EXISTS (SELECT 1 FROM live_ask WHERE kind = 'HALT' AND done_at IS NULL) THEN RAISE EXCEPTION '처리하지 않은 정지 요청이 있습니다'; END IF;
  IF NOT EXISTS (SELECT 1 FROM live_beat WHERE program = 'GUARD' AND ready AND at BETWEEN NEW.sent_at - interval '30 seconds' AND NEW.sent_at + interval '5 seconds') THEN
    RAISE EXCEPTION '감시 프로그램의 소식이 없습니다';
  END IF;
  SELECT state INTO s FROM system_state ORDER BY id DESC LIMIT 1;      -- 한 번도 적은 적이 없으면 정지로 본다
  IF s = 'OK' AND a.kind <> 'HALT_SELL' OR s = 'BUY_HALT' AND NEW.side = 'SELL' AND a.kind <> 'HALT_SELL' OR s = 'FULL_HALT' AND a.kind = 'HALT_SELL' THEN RETURN NEW; END IF;
  RAISE EXCEPTION '정지 상태입니다';
END $$;
CREATE TRIGGER live_send BEFORE UPDATE ON order_intent FOR EACH ROW EXECUTE FUNCTION live_intent_send();
CREATE TRIGGER no_delete BEFORE DELETE ON order_intent FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON order_intent FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

-- ───────────── 5. 원장과 실제 비용 ─────────────
ALTER TABLE position ADD COLUMN bought_qty int, ADD COLUMN buy_amount bigint, ADD COLUMN sell_amount bigint NOT NULL DEFAULT 0;
CREATE TABLE live_adjust (                -- 무상증자나 분할로 바뀐 수량. 사람이 확인한 것만
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, symbol text NOT NULL, day date NOT NULL, qty int NOT NULL CHECK (qty <> 0), ask_id bigint NOT NULL REFERENCES live_ask, at timestamptz NOT NULL
);
CREATE VIEW live_holding AS               -- 체결만 더한 수량. 감시는 주문 프로그램이 적은 position이 아니라 이것을 계좌와 견준다
  SELECT symbol, sum(qty)::int AS qty FROM (
    SELECT i.symbol, CASE i.side WHEN 'BUY' THEN f.qty ELSE -f.qty END AS qty FROM fill f JOIN order_intent i ON i.id = f.intent_id
    UNION ALL SELECT symbol, qty FROM live_adjust) x GROUP BY symbol HAVING sum(qty) <> 0;
CREATE TABLE live_settle (                -- 증권사가 다음 날 알려 주는 확정 금액. 주문마다가 아니라 종목·방향마다 온다
  trade_date date NOT NULL, symbol text NOT NULL, side text NOT NULL CHECK (side IN ('BUY','SELL')),
  qty int NOT NULL CHECK (qty > 0), amount bigint NOT NULL, fee bigint NOT NULL CHECK (fee >= 0), tax bigint NOT NULL CHECK (tax >= 0),
  payload jsonb NOT NULL, at timestamptz NOT NULL, PRIMARY KEY (trade_date, symbol, side), CHECK (side = 'SELL' OR tax = 0)
);

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['live_adjust','live_settle','system_state'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
