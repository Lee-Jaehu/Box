-- 개인용 국내 주식 대시보드: PostgreSQL 16 스키마
-- 규칙: 금액은 원 단위 정수(bigint), 가격은 numeric, 시각은 timestamptz(UTC 저장, 화면은 KST).
-- 이미 저장한 사실을 바꾸면 안 되는 표는 append-only 트리거로 UPDATE/DELETE/TRUNCATE를 막는다.

CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% 표는 추가만 가능합니다 (%)', TG_TABLE_NAME, TG_OP;
END $$;

-- ───────────── 1. 기준 정보 ─────────────
CREATE TABLE trading_calendar (
  trade_date   date PRIMARY KEY,
  is_open      boolean NOT NULL,
  open_at      timestamptz,             -- 1월 첫 거래일, 수능일은 10:00
  close_at     timestamptz,
  source       text NOT NULL,
  checked_at   timestamptz NOT NULL DEFAULT now(),
  CHECK (NOT is_open OR (open_at IS NOT NULL AND close_at > open_at))
);

CREATE TABLE strategy_version (
  version        text PRIMARY KEY,      -- 예: v1.2
  recipe         jsonb NOT NULL,        -- 특징, 라벨, 하이퍼파라미터, 재학습 주기, 매매 규칙 전부
  recipe_hash    text NOT NULL UNIQUE,
  created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE stage_history (            -- 현재 단계 = 버전별 마지막 행
  id           bigserial PRIMARY KEY,
  version      text NOT NULL REFERENCES strategy_version,
  stage        text NOT NULL CHECK (stage IN ('BACKTEST','OBSERVE','PAPER','SMALL','AUTO','RETIRED')),
  reason       text NOT NULL,
  evidence     jsonb NOT NULL,          -- 승급·강등 판정에 쓴 값
  decided_by   text NOT NULL CHECK (decided_by IN ('USER','SYSTEM')),
  at           timestamptz NOT NULL DEFAULT now(),
  -- 자동 단계로 올리는 것은 사람만 할 수 있다
  CHECK (stage <> 'AUTO' OR decided_by = 'USER')
);

-- ───────────── 2. 원본 데이터 ─────────────
CREATE TABLE security_master (          -- 증권사 종목 파일을 받은 날마다 통째로 저장한다
  as_of        date NOT NULL,
  symbol       text NOT NULL,
  isin         text NOT NULL,
  name         text NOT NULL,
  market       text NOT NULL CHECK (market IN ('KOSPI','KOSDAQ')),
  group_code   text NOT NULL,           -- ST 주권, RT 리츠, EF ETF, FS 외국주권 등
  is_spac      boolean NOT NULL,
  is_preferred boolean NOT NULL,
  is_halted    boolean NOT NULL,        -- 거래정지
  is_delisting boolean NOT NULL,        -- 정리매매
  is_managed   boolean NOT NULL,        -- 관리종목
  warn_code    text NOT NULL,           -- 00 없음, 01 주의, 02 경고, 03 위험
  overheat_code text NOT NULL,          -- 단기과열. 0 없음, 1 지정예고, 2 지정, 3 연장
  listed_on    date,
  received_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (as_of, symbol)
);

CREATE TABLE price_raw (
  id           bigserial PRIMARY KEY,
  source       text NOT NULL CHECK (source IN ('DATA_GO_KR','KIS')),
  trade_date   date NOT NULL,
  symbol       text NOT NULL,
  name         text,                    -- 그날의 종목명. 과거의 스팩·리츠를 가리는 데 쓴다
  market       text CHECK (market IN ('KOSPI','KOSDAQ')),
  open         numeric, high numeric, low numeric,
  close        numeric NOT NULL,
  diff         numeric,                 -- 전일 대비 (vs / prdy_vrss)
  volume       bigint, value bigint,
  shares       bigint,                  -- 상장주식수
  ex_code      text,                    -- 락 구분 (KIS만). 00 없음, 01 권리락, 02 배당락 등
  revision     int NOT NULL DEFAULT 1,  -- 값이 정정되면 번호를 올려 새 행을 넣는다
  received_at  timestamptz NOT NULL DEFAULT now(),
  payload_hash text NOT NULL,
  UNIQUE (source, trade_date, symbol, revision)
);
CREATE INDEX ON price_raw (symbol, trade_date DESC, revision DESC);

CREATE VIEW price_latest AS             -- 출처와 날짜마다 가장 최근에 받은 값
  SELECT DISTINCT ON (source, trade_date, symbol) *
  FROM price_raw ORDER BY source, trade_date, symbol, revision DESC;

CREATE TABLE index_raw (
  source text NOT NULL, trade_date date NOT NULL, index_code text NOT NULL,
  open numeric, close numeric NOT NULL,
  revision int NOT NULL DEFAULT 1,
  received_at timestamptz NOT NULL DEFAULT now(),
  payload_hash text NOT NULL,
  PRIMARY KEY (source, trade_date, index_code, revision)
);

CREATE TABLE corp_action (
  id bigserial PRIMARY KEY, symbol text NOT NULL, kind text NOT NULL,
  ex_date date, factor numeric CHECK (factor > 0),
  status text NOT NULL CHECK (status IN ('DETECTED','CONFIRMED','REJECTED')),
  source text NOT NULL, payload jsonb NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON corp_action (symbol, ex_date);
CREATE VIEW corp_action_now AS          -- 현재 상태 = 종목과 날짜마다 마지막 행
  SELECT DISTINCT ON (symbol, ex_date) * FROM corp_action ORDER BY symbol, ex_date, id DESC;

CREATE TABLE corp_schedule (            -- 예탁원 일정 원본. corp_action을 확인하는 근거
  id bigserial PRIMARY KEY, symbol text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('RIGHTS','BONUS','STOCK_DIV','SPLIT','CAP_REDUCTION','MERGER')),
  ex_date date, payload jsonb NOT NULL, payload_hash text NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (kind, symbol, payload_hash)
);
CREATE INDEX ON corp_schedule (symbol, ex_date);

CREATE TABLE disclosure (
  rcept_no text PRIMARY KEY, symbol text, corp_code text NOT NULL,
  report_nm text NOT NULL, rcept_dt date NOT NULL,
  usable_from date NOT NULL,            -- 접수일 다음 거래일
  received_at timestamptz NOT NULL DEFAULT now(),
  CHECK (usable_from > rcept_dt)
);

CREATE TABLE restriction (
  id bigserial PRIMARY KEY, symbol text NOT NULL, checked_at timestamptz NOT NULL,
  blocked boolean NOT NULL, reasons text[] NOT NULL, payload jsonb NOT NULL
);

CREATE TABLE quote_at_decision (
  id bigserial PRIMARY KEY, symbol text NOT NULL, at timestamptz NOT NULL,
  ask1 numeric NOT NULL, bid1 numeric NOT NULL, tick numeric NOT NULL,
  CHECK (ask1 >= bid1)
);

-- ───────────── 3. 예측 모델 ─────────────
CREATE TABLE trial_log (                -- 실험은 여기서 번호를 받아야 실행된다
  trial_no     serial PRIMARY KEY,
  recipe       jsonb NOT NULL, recipe_hash text NOT NULL UNIQUE,
  hypothesis   text NOT NULL,           -- 실행 전에 적는다
  registered_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE trial_result (
  trial_no int PRIMARY KEY REFERENCES trial_log,
  status text NOT NULL CHECK (status IN ('DONE','FAILED','ABORTED')),
  metrics jsonb NOT NULL, daily_returns_path text, finished_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE model_artifact (
  model_id     text PRIMARY KEY,        -- 예: v1.2-2027H1
  version      text NOT NULL REFERENCES strategy_version,
  fit_from date NOT NULL, fit_to date NOT NULL,
  valid_from date NOT NULL, valid_to date NOT NULL,
  data_hash    text NOT NULL, code_commit text NOT NULL, seed int NOT NULL,
  file_path    text NOT NULL, file_sha256 text NOT NULL,
  calibration  jsonb NOT NULL, tech_checks jsonb NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  CHECK (fit_from < fit_to AND fit_to < valid_from AND valid_from < valid_to)
);

CREATE TABLE feature_snapshot (
  trade_date date NOT NULL, symbol text NOT NULL, version text NOT NULL REFERENCES strategy_version,
  features jsonb NOT NULL, input_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trade_date, symbol, version)
);

CREATE TABLE prediction (               -- 매수 후보만이 아니라 대상 종목 전체를 저장한다
  trade_date   date NOT NULL,           -- D: 매매할 날
  version      text NOT NULL REFERENCES strategy_version,
  symbol       text NOT NULL,
  model_id     text NOT NULL REFERENCES model_artifact,
  prob         numeric NOT NULL CHECK (prob BETWEEN 0 AND 1),
  base_prob    numeric NOT NULL CHECK (base_prob BETWEEN 0 AND 1),
  exp_net      numeric NOT NULL,        -- 비용을 뺀 기대 수익률
  rank         int NOT NULL,
  entry_cap    numeric,                 -- 진입 상한가 (후보만)
  is_candidate boolean NOT NULL,
  excluded_by  text,                    -- 제외 이유. 제외한 후보도 남긴다
  input_hash   text NOT NULL,
  saved_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trade_date, version, symbol),
  CHECK (NOT is_candidate OR entry_cap IS NOT NULL)
);
CREATE INDEX ON prediction (symbol, trade_date DESC);

CREATE TABLE price_range_forecast (     -- 화면용. 주문 판단에 쓰지 않는다
  trade_date date NOT NULL, version text NOT NULL, symbol text NOT NULL,
  horizon int NOT NULL CHECK (horizon BETWEEN 1 AND 5),
  base_close numeric NOT NULL, q10 numeric NOT NULL, q50 numeric NOT NULL, q90 numeric NOT NULL,
  PRIMARY KEY (trade_date, version, symbol, horizon),
  FOREIGN KEY (trade_date, version, symbol) REFERENCES prediction (trade_date, version, symbol),
  CHECK (q10 <= q50 AND q50 <= q90)
);

CREATE TABLE prediction_digest (        -- 07:50 외부 이메일로 보내는 해시
  trade_date date NOT NULL, version text NOT NULL, row_count int NOT NULL,
  digest text NOT NULL, locked_at timestamptz NOT NULL DEFAULT now(), emailed_at timestamptz,
  PRIMARY KEY (trade_date, version)
);

CREATE TABLE score (
  trade_date date NOT NULL, version text NOT NULL, symbol text NOT NULL,
  realized_ret numeric NOT NULL, hit boolean NOT NULL, kospi_ret numeric NOT NULL,
  scored_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trade_date, version, symbol),
  FOREIGN KEY (trade_date, version, symbol) REFERENCES prediction (trade_date, version, symbol)
);

CREATE TABLE exit_decision (
  id bigserial PRIMARY KEY, decided_for date NOT NULL, version text NOT NULL REFERENCES strategy_version,
  symbol text NOT NULL,
  decision text NOT NULL CHECK (decision IN ('HOLD','SELL','DEFER')),
  reasons text[] NOT NULL, close numeric NOT NULL, stop_price numeric NOT NULL,
  holding_days int NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (decided_for, version, symbol)
);

-- ───────────── 4. 주문 ─────────────
CREATE TABLE risk_check (
  id bigserial PRIMARY KEY, trade_date date NOT NULL, version text NOT NULL, symbol text NOT NULL,
  side text NOT NULL CHECK (side IN ('BUY','SELL')),
  limits jsonb NOT NULL, binding text NOT NULL, qty int NOT NULL CHECK (qty >= 0),
  price numeric NOT NULL, at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE approval (                 -- 승인 1건은 주문 의도 1개 이상(재시도 포함)의 상한을 정한다
  id bigserial PRIMARY KEY, trade_date date NOT NULL,
  version text NOT NULL REFERENCES strategy_version, symbol text NOT NULL,
  side text NOT NULL CHECK (side IN ('BUY','SELL')),
  max_qty int NOT NULL CHECK (max_qty > 0), price_bound numeric,  -- 매수는 상한가
  kind text NOT NULL CHECK (kind IN ('NOW','RESERVED','AUTO','HALT_SELL')),
  granted_by text NOT NULL, granted_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL, revoked_at timestamptz,
  CHECK (side = 'SELL' OR price_bound IS NOT NULL)
);
CREATE UNIQUE INDEX approval_one_live ON approval (trade_date, version, symbol, side)
  WHERE revoked_at IS NULL;             -- PC와 휴대폰에서 동시에 눌러도 1건

CREATE TABLE order_intent (
  id bigserial PRIMARY KEY, trade_date date NOT NULL,
  version text NOT NULL REFERENCES strategy_version, symbol text NOT NULL,
  side text NOT NULL CHECK (side IN ('BUY','SELL')),
  attempt_no int NOT NULL DEFAULT 1 CHECK (attempt_no BETWEEN 1 AND 3),
  approval_id bigint NOT NULL REFERENCES approval,
  risk_check_id bigint REFERENCES risk_check,
  qty int NOT NULL CHECK (qty > 0), limit_price numeric NOT NULL CHECK (limit_price > 0),
  status text NOT NULL DEFAULT 'SAVED' CHECK (status IN
    ('SAVED','SENT','ACCEPTED','PARTIAL','CANCELING','UNKNOWN','NEEDS_USER','FILLED','CANCELED','REJECTED','NOT_SENT')),
  filled_qty int NOT NULL DEFAULT 0, canceled_qty int NOT NULL DEFAULT 0, rejected_qty int NOT NULL DEFAULT 0,
  broker_org text, broker_order_no text, broker_time text,
  sent_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (trade_date, version, symbol, side, attempt_no),
  CHECK (filled_qty >= 0 AND canceled_qty >= 0 AND rejected_qty >= 0),
  CHECK (filled_qty + canceled_qty + rejected_qty <= qty),
  CHECK (status NOT IN ('FILLED','CANCELED','REJECTED') OR filled_qty + canceled_qty + rejected_qty = qty)
);
CREATE UNIQUE INDEX intent_one_open ON order_intent (symbol)
  WHERE status IN ('SAVED','SENT','ACCEPTED','PARTIAL','CANCELING','UNKNOWN','NEEDS_USER');
CREATE UNIQUE INDEX intent_broker_no ON order_intent (trade_date, broker_org, broker_order_no)
  WHERE broker_order_no IS NOT NULL;

CREATE OR REPLACE FUNCTION check_intent_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ok boolean;
BEGIN
  IF (NEW.trade_date, NEW.version, NEW.symbol, NEW.side, NEW.attempt_no, NEW.qty, NEW.limit_price, NEW.approval_id)
     IS DISTINCT FROM
     (OLD.trade_date, OLD.version, OLD.symbol, OLD.side, OLD.attempt_no, OLD.qty, OLD.limit_price, OLD.approval_id) THEN
    RAISE EXCEPTION '주문 의도의 내용은 바꿀 수 없습니다. 새 의도를 만드세요';
  END IF;
  IF NEW.filled_qty < OLD.filled_qty THEN RAISE EXCEPTION '누적 체결 수량은 줄어들 수 없습니다'; END IF;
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
CREATE TRIGGER intent_transition BEFORE UPDATE ON order_intent
  FOR EACH ROW EXECUTE FUNCTION check_intent_transition();

CREATE TABLE order_event (
  id bigserial PRIMARY KEY, intent_id bigint REFERENCES order_intent,
  kind text NOT NULL, source text NOT NULL CHECK (source IN ('LOCAL','REST','WS','USER')),
  payload jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE fill (                     -- REST 누적값의 증가분만 넣는다
  id bigserial PRIMARY KEY, intent_id bigint NOT NULL REFERENCES order_intent,
  cum_qty_after int NOT NULL, qty int NOT NULL CHECK (qty > 0),
  amount bigint NOT NULL CHECK (amount > 0),
  at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (intent_id, cum_qty_after)     -- 같은 누적 수량을 두 번 넣을 수 없다
);
CREATE TABLE cash_reservation (
  intent_id bigint PRIMARY KEY REFERENCES order_intent,
  amount bigint NOT NULL CHECK (amount >= 0), released_at timestamptz
);

-- ───────────── 5. 원장 ─────────────
CREATE TABLE broker_snapshot (
  id bigserial PRIMARY KEY, kind text NOT NULL, page_count int NOT NULL,
  complete boolean NOT NULL,            -- 연속조회를 끝까지 읽었는가
  payload jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cash_flow (
  id bigserial PRIMARY KEY, flow_date date NOT NULL,
  kind text NOT NULL CHECK (kind IN ('DEPOSIT','WITHDRAW','DIVIDEND','INTEREST','OTHER')),
  amount bigint NOT NULL, note text NOT NULL, at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE position (
  id bigserial PRIMARY KEY, version text NOT NULL REFERENCES strategy_version, symbol text NOT NULL,
  opened_on date NOT NULL, qty int NOT NULL CHECK (qty >= 0), cost_amount bigint NOT NULL,
  stop_price numeric NOT NULL, closed_on date
);
CREATE UNIQUE INDEX position_one_open ON position (symbol) WHERE closed_on IS NULL;
CREATE TABLE recon_result (
  id bigserial PRIMARY KEY, snapshot_id bigint REFERENCES broker_snapshot, item text NOT NULL,
  mine bigint, broker bigint, diff bigint GENERATED ALWAYS AS (mine - broker) STORED,
  ok boolean GENERATED ALWAYS AS (mine IS NOT NULL AND broker IS NOT NULL AND mine = broker) STORED,
  at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cost_actual (
  trade_date date NOT NULL, intent_id bigint NOT NULL REFERENCES order_intent,
  fee bigint, tax bigint, slippage numeric, missed_ret numeric,
  confirmed_at timestamptz, PRIMARY KEY (trade_date, intent_id)
);
CREATE TABLE equity_daily (
  trade_date date NOT NULL, version text NOT NULL REFERENCES strategy_version,
  base_capital bigint NOT NULL,         -- 운용금액 = 그날 단계의 총액 한도
  cash bigint NOT NULL, stock_value bigint NOT NULL,
  net_ret numeric NOT NULL, kospi_ret numeric NOT NULL, drawdown numeric NOT NULL,
  PRIMARY KEY (trade_date, version)
);

-- ───────────── 6. 운영 ─────────────
CREATE TABLE system_state (             -- 현재 상태 = 마지막 행
  id bigserial PRIMARY KEY,
  state text NOT NULL CHECK (state IN ('OK','BUY_HALT','FULL_HALT')),
  reasons text[] NOT NULL, user_note text,
  judged_at timestamptz NOT NULL DEFAULT now(),
  CHECK (state = 'OK' OR cardinality(reasons) > 0)
);
CREATE TABLE job_run (
  job text NOT NULL, run_date date NOT NULL, status text NOT NULL CHECK (status IN ('RUNNING','OK','FAILED')),
  detail jsonb, started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  PRIMARY KEY (job, run_date, started_at)
);
CREATE TABLE alert_log (
  id bigserial PRIMARY KEY, level text NOT NULL CHECK (level IN ('INFO','ACTION','CRITICAL')),
  message text NOT NULL, sent_at timestamptz, at timestamptz NOT NULL DEFAULT now()
);

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['stage_history','strategy_version','security_master','price_raw','index_raw','corp_action','corp_schedule','disclosure',
    'restriction','quote_at_decision','trial_log','trial_result','model_artifact','feature_snapshot','prediction',
    'price_range_forecast','score','exit_decision','risk_check','order_event','fill','broker_snapshot',
    'cash_flow','recon_result'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
