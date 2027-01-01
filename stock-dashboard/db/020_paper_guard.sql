-- 모의투자의 주문과 감시를 두 프로그램으로 나눈다. 규칙은 docs/09 5절과 docs/16 3절. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 주문은 주문과 체결을, 감시는 대조와 상태를 적는다. 보내기 직전의 마지막 확인은 어느 프로그램도 건너뛸 수 없게 여기서 한다.

-- ───────────── 1. 두 프로그램의 소식 ─────────────
DELETE FROM paper_beat;                   -- 한 프로그램이던 때의 소식. 다시 켜면 새로 적는다
ALTER TABLE paper_beat DROP COLUMN id;
ALTER TABLE paper_beat ADD COLUMN program text PRIMARY KEY CHECK (program IN ('ORDER','GUARD')),
  ADD COLUMN code text NOT NULL,          -- 켤 때 읽은 주문 코드의 해시. 하나만 새로 켜면 서로 달라진다
  ADD COLUMN needs text CHECK (needs IN ('TOKEN','NEW_TOKEN'));         -- 감시는 토큰을 받지 않는다. 없거나 막히면 주문 프로그램에 알린다

-- ───────────── 2. 요청: 정지는 전체 정지를 적은 뒤에만 '처리함'이 된다 ─────────────
ALTER TABLE paper_ask ADD COLUMN source text NOT NULL DEFAULT 'USER' CHECK (source IN ('USER','ORDER'));
ALTER TABLE paper_ask ADD CONSTRAINT order_only_halts CHECK (source = 'USER' OR kind = 'HALT');         -- 주문 프로그램은 정지만 요청한다

CREATE FUNCTION paper_ask_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.done_at IS NOT NULL OR to_jsonb(NEW) - 'done_at' - 'ok' - 'result' IS DISTINCT FROM to_jsonb(OLD) - 'done_at' - 'ok' - 'result' THEN
    RAISE EXCEPTION '요청에는 처리 결과만 한 번 적을 수 있습니다';
  END IF;
  IF OLD.kind = 'HALT' AND 'FULL_HALT' IS DISTINCT FROM (SELECT state FROM paper_state ORDER BY id DESC LIMIT 1) THEN
    RAISE EXCEPTION '전체 정지를 먼저 적어야 합니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON paper_ask FOR EACH ROW EXECUTE FUNCTION paper_ask_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON paper_ask FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- ───────────── 3. 보내기 직전 ─────────────
-- '전송 전 → 전송'으로 바꾸는 문장이 여기를 지난다. 바뀐 행이 하나일 때만 증권사로 보낸다
CREATE FUNCTION paper_order_send() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE s text; d trading_calendar;
BEGIN
  IF NOT (OLD.status = 'SAVED' AND NEW.status = 'SENT') THEN RETURN NEW; END IF;
  IF EXISTS (SELECT 1 FROM paper_ask WHERE kind = 'HALT' AND done_at IS NULL) THEN RAISE EXCEPTION '정지 요청'; END IF;
  SELECT state INTO s FROM paper_state ORDER BY id DESC LIMIT 1;        -- 한 번도 적은 적이 없으면 정지로 본다
  IF s IS NULL OR s = 'FULL_HALT' THEN RAISE EXCEPTION '전체 정지'; END IF;
  IF s <> 'OK' AND NEW.side = 'BUY' THEN RAISE EXCEPTION '매수 정지'; END IF;
  IF NOT EXISTS (SELECT 1 FROM paper_beat WHERE program = 'GUARD' AND ready AND at BETWEEN NEW.sent_at - interval '30 seconds' AND NEW.sent_at + interval '5 seconds') THEN
    RAISE EXCEPTION '감시 프로그램 신호 없음';
  END IF;
  SELECT * INTO d FROM trading_calendar WHERE trade_date = NEW.day AND is_open;
  IF d.open_at IS NULL OR NEW.sent_at < d.open_at OR NEW.sent_at >= d.close_at THEN RAISE EXCEPTION '정규장 시간 아님'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER send BEFORE UPDATE ON paper_order FOR EACH ROW EXECUTE FUNCTION paper_order_send();

-- ───────────── 4. 체결만 더한 보유 수량 ─────────────
CREATE TABLE paper_adjust (               -- 무상증자나 분할로 바뀐 수량. 사람이 해제하며 고른 것을 감시가 적고, 주문 프로그램이 보유 기록에 옮긴다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run_id int NOT NULL REFERENCES paper_run, symbol text NOT NULL, qty int NOT NULL CHECK (qty <> 0),
  at timestamptz NOT NULL, applied_at timestamptz
);
CREATE FUNCTION paper_adjust_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.applied_at IS NOT NULL OR to_jsonb(NEW) - 'applied_at' IS DISTINCT FROM to_jsonb(OLD) - 'applied_at' THEN RAISE EXCEPTION '맞춘 수량은 바꿀 수 없습니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON paper_adjust FOR EACH ROW EXECUTE FUNCTION paper_adjust_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON paper_adjust FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- 나누기 전에 맞춘 수량. 체결만 더한 수와 보유 기록이 다르면 그 차이다
INSERT INTO paper_adjust (run_id, symbol, qty, at, applied_at)
  SELECT p.run_id, p.symbol, p.qty - coalesce(f.qty, 0), now(), now() FROM paper_position p LEFT JOIN (
    SELECT o.run_id, o.symbol, sum(CASE o.side WHEN 'BUY' THEN f.qty ELSE -f.qty END) AS qty FROM paper_fill f JOIN paper_order o ON o.id = f.order_id GROUP BY 1, 2) f USING (run_id, symbol)
  WHERE p.closed_on IS NULL AND p.qty <> coalesce(f.qty, 0);

CREATE VIEW paper_holding AS              -- 감시는 주문 프로그램이 적은 paper_position이 아니라 이것을 계좌와 견준다
  SELECT run_id, symbol, sum(qty)::int AS qty FROM (
    SELECT o.run_id, o.symbol, CASE o.side WHEN 'BUY' THEN f.qty ELSE -f.qty END AS qty FROM paper_fill f JOIN paper_order o ON o.id = f.order_id
    UNION ALL SELECT run_id, symbol, qty FROM paper_adjust) x GROUP BY run_id, symbol HAVING sum(qty) <> 0;
