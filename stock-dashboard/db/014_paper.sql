-- 모의투자 자동매매. 규칙은 docs/09. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 실전 주문에 쓸 표(schema.sql 4절과 5절)와 섞지 않는다. 모의 체결이 실제 보유 종목으로 읽히는 일이 없게 표부터 나눈다.

-- ───────────── 1. 운용과 하루 ─────────────
CREATE TABLE paper_run (                 -- 한 번에 전략 하나만 돌린다
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, strategy text NOT NULL, name text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('PRACTICE','PAPER')),              -- 연습은 절차 확인용이라 소액 실전 심사에 넣지 않는다
  capital bigint NOT NULL CHECK (capital > 0), per_symbol bigint NOT NULL CHECK (per_symbol BETWEEN 1 AND capital),
  evidence jsonb NOT NULL, started_on date NOT NULL, started_at timestamptz NOT NULL,
  closing_at timestamptz, ended_at timestamptz CHECK (ended_at IS NULL OR closing_at IS NOT NULL)
);
CREATE UNIQUE INDEX paper_run_one ON paper_run ((true)) WHERE ended_at IS NULL;

CREATE TABLE paper_day (
  run_id int NOT NULL REFERENCES paper_run, day date NOT NULL, planned_at timestamptz NOT NULL, no_buy text,
  checked_at timestamptz, done_at timestamptz, cash bigint, stock bigint, broker_cash bigint,
  PRIMARY KEY (run_id, day), CHECK (done_at IS NULL OR (cash IS NOT NULL AND stock IS NOT NULL))
);

CREATE TABLE paper_plan (                -- 그날 살 종목과 팔 종목. 여기 없는 주문은 DB가 받지 않는다
  run_id int NOT NULL, day date NOT NULL, symbol text NOT NULL, side text NOT NULL CHECK (side IN ('BUY','SELL')),
  name text NOT NULL, part text NOT NULL CHECK (part IN ('OPEN','CLOSE')), rank int NOT NULL, reasons text[] NOT NULL,
  close numeric NOT NULL, cap numeric, low numeric, detail jsonb NOT NULL,
  result text,                           -- 주문하지 않은 이유
  PRIMARY KEY (run_id, day, symbol, side), FOREIGN KEY (run_id, day) REFERENCES paper_day,
  CHECK (side = 'SELL' OR cap > 0)
);

-- ───────────── 2. 주문과 체결 ─────────────
CREATE TABLE paper_order (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id int NOT NULL, day date NOT NULL, symbol text NOT NULL, side text NOT NULL,
  attempt int NOT NULL CHECK (attempt BETWEEN 1 AND 3),
  qty int NOT NULL CHECK (qty > 0), price bigint NOT NULL CHECK (price > 0),
  reserved bigint NOT NULL CHECK (reserved >= 0),                       -- 사는 데 묶어 둔 돈. 남은 수량만큼만 센다
  limits jsonb NOT NULL, binding text NOT NULL,
  status text NOT NULL DEFAULT 'SAVED' CHECK (status IN
    ('SAVED','SENT','ACCEPTED','PARTIAL','CANCELING','UNKNOWN','NEEDS_USER','FILLED','CANCELED','REJECTED','NOT_SENT')),
  filled int NOT NULL DEFAULT 0, canceled int NOT NULL DEFAULT 0, rejected int NOT NULL DEFAULT 0,
  broker_org text, broker_no text, note text, created_at timestamptz NOT NULL, sent_at timestamptz, closed_at timestamptz,
  UNIQUE (run_id, day, symbol, side, attempt),
  FOREIGN KEY (run_id, day, symbol, side) REFERENCES paper_plan,
  CHECK (filled >= 0 AND canceled >= 0 AND rejected >= 0 AND filled + canceled + rejected <= qty),
  CHECK (status NOT IN ('FILLED','CANCELED','REJECTED') OR filled + canceled + rejected = qty),
  CHECK (status IN ('SAVED','NOT_SENT') OR sent_at IS NOT NULL)
);
CREATE UNIQUE INDEX paper_order_one_open ON paper_order (symbol)
  WHERE status IN ('SAVED','SENT','ACCEPTED','PARTIAL','CANCELING','UNKNOWN','NEEDS_USER');
CREATE UNIQUE INDEX paper_order_no ON paper_order (day, broker_no) WHERE broker_no IS NOT NULL;

CREATE FUNCTION paper_order_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ok boolean;
BEGIN
  IF (NEW.run_id, NEW.day, NEW.symbol, NEW.side, NEW.attempt, NEW.qty, NEW.price, NEW.reserved)
     IS DISTINCT FROM (OLD.run_id, OLD.day, OLD.symbol, OLD.side, OLD.attempt, OLD.qty, OLD.price, OLD.reserved) THEN
    RAISE EXCEPTION '주문 내용은 바꿀 수 없습니다. 새 주문을 만드세요';
  END IF;
  IF NEW.filled < OLD.filled THEN RAISE EXCEPTION '누적 체결 수량은 줄어들 수 없습니다'; END IF;
  IF OLD.broker_no IS NOT NULL AND NEW.broker_no IS DISTINCT FROM OLD.broker_no THEN RAISE EXCEPTION '주문번호는 바꿀 수 없습니다'; END IF;
  IF OLD.sent_at IS NOT NULL AND NEW.sent_at IS DISTINCT FROM OLD.sent_at THEN RAISE EXCEPTION '보낸 시각은 바꿀 수 없습니다'; END IF;
  IF NEW.status = OLD.status THEN RETURN NEW; END IF;
  ok := CASE OLD.status
    WHEN 'SAVED'      THEN NEW.status IN ('SENT','NOT_SENT')
    WHEN 'SENT'       THEN NEW.status IN ('ACCEPTED','PARTIAL','FILLED','REJECTED','UNKNOWN')
    WHEN 'UNKNOWN'    THEN NEW.status IN ('ACCEPTED','PARTIAL','FILLED','CANCELED','REJECTED','NEEDS_USER')
    WHEN 'NEEDS_USER' THEN NEW.status IN ('ACCEPTED','PARTIAL','FILLED','CANCELED','REJECTED','NOT_SENT')
    WHEN 'ACCEPTED'   THEN NEW.status IN ('PARTIAL','FILLED','CANCELING','CANCELED','REJECTED')
    WHEN 'PARTIAL'    THEN NEW.status IN ('FILLED','CANCELING','CANCELED')
    WHEN 'CANCELING'  THEN NEW.status IN ('CANCELED','FILLED','ACCEPTED','PARTIAL')
    ELSE false END;
  IF NOT ok THEN RAISE EXCEPTION '허용되지 않은 상태 변화: % → %', OLD.status, NEW.status; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON paper_order FOR EACH ROW EXECUTE FUNCTION paper_order_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON paper_order FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE TABLE paper_event (               -- 주문마다 일어난 일. 계좌번호와 키는 넣지 않는다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, order_id bigint REFERENCES paper_order, kind text NOT NULL,
  body jsonb NOT NULL, at timestamptz NOT NULL
);
CREATE INDEX ON paper_event (order_id, kind);

CREATE TABLE paper_fill (                -- 증권사 누적 체결에서 늘어난 만큼만
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, order_id bigint NOT NULL REFERENCES paper_order,
  cum int NOT NULL, qty int NOT NULL CHECK (qty > 0), amount bigint NOT NULL CHECK (amount > 0), at timestamptz NOT NULL,
  UNIQUE (order_id, cum), CHECK (cum >= qty)
);

-- ───────────── 3. 보유와 대조 ─────────────
CREATE TABLE paper_position (
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run_id int NOT NULL REFERENCES paper_run, symbol text NOT NULL, name text NOT NULL,
  opened_on date NOT NULL, qty int NOT NULL CHECK (qty >= 0), bought int NOT NULL CHECK (bought >= qty),
  buy_amount bigint NOT NULL, sell_amount bigint NOT NULL DEFAULT 0, atr numeric, closed_on date,
  CHECK (closed_on IS NOT NULL OR qty > 0)                              -- 수량이 남은 채 닫혔으면 판 기록 없이 끝낸 것이라 성적에서 뺀다
);
CREATE UNIQUE INDEX paper_position_one ON paper_position (symbol) WHERE closed_on IS NULL;

CREATE TABLE paper_recon (               -- 내 기록과 모의 계좌를 견준 결과
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run_id int NOT NULL REFERENCES paper_run, day date NOT NULL, why text NOT NULL,
  items jsonb NOT NULL, wrong int NOT NULL, strangers int NOT NULL,     -- 수량이 다른 종목, 내가 보내지 않은 주문
  ok boolean GENERATED ALWAYS AS (wrong = 0 AND strangers = 0) STORED, at timestamptz NOT NULL
);
CREATE INDEX ON paper_recon (run_id, at DESC);

-- ───────────── 4. 정지, 요청, 점검 ─────────────
CREATE TABLE paper_state (               -- 지금 상태 = 마지막 행
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, state text NOT NULL CHECK (state IN ('OK','BUY_HALT','FULL_HALT')),
  reasons text[] NOT NULL, note text, by text NOT NULL CHECK (by IN ('SYSTEM','USER')), at timestamptz NOT NULL,
  CHECK (state = 'OK' OR cardinality(reasons) > 0),
  CHECK (NOT (state = 'OK' AND by = 'USER') OR char_length(note) >= 5)  -- 사람이 풀 때는 이유를 적는다
);
CREATE TABLE paper_ask (                 -- 화면의 요청. 화면은 넣기만 하고 주문 프로그램이 처리한다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('START','END','HALT','RELEASE','SKIP','NOT_SENT')),
  body jsonb NOT NULL DEFAULT '{}', note text, at timestamptz NOT NULL DEFAULT now(), done_at timestamptz, ok boolean, result text
);
CREATE INDEX ON paper_ask (id) WHERE done_at IS NULL;
CREATE TABLE paper_drill (               -- 고장 훈련. 주문 코드가 바뀌면 다시 통과해야 한다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL, code text NOT NULL, ok boolean NOT NULL, detail text NOT NULL, at timestamptz NOT NULL
);
CREATE TABLE paper_beat (
  id boolean PRIMARY KEY DEFAULT true CHECK (id), at timestamptz NOT NULL, contact_at timestamptz, ready boolean NOT NULL, note text
);

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['paper_event','paper_fill','paper_recon','paper_state','paper_drill'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
