-- 분석엔진 A단계(자료 쌓기)의 표. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 이 표만 더해진다.
-- 원본은 추가만 한다. 값이 고쳐져 오면 지우지 않고 revision을 올려 더한다.
--
-- 언제 알려졌나: received_at이 trade_date 며칠 안이면 그때 받은 값이다. 훨씬 뒤면 나중에 되받은 값이다.
-- 예측 입력을 만들 때(E단계) 이 차이로 '그때 알던 값'과 '되받은 값'을 나눈다.

-- ───────────── 1. 종목별 하루 수급. 네 가지 모두 수량은 주, 금액은 증권사가 준 단위 그대로 ─────────────
CREATE TABLE flow_investor (            -- 투자자별 순매수. 판 것이 많으면 음수
  symbol text NOT NULL, trade_date date NOT NULL,
  volume bigint, frgn_qty bigint, orgn_qty bigint, prsn_qty bigint,
  fund_qty bigint,                      -- 연기금 등
  ivtr_qty bigint, pef_qty bigint, scrt_qty bigint, insu_qty bigint, bank_qty bigint, corp_qty bigint,
  frgn_amt bigint, orgn_amt bigint, prsn_amt bigint, fund_amt bigint,
  revision int NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), payload_hash text NOT NULL,
  PRIMARY KEY (symbol, trade_date, revision)
);
CREATE TABLE flow_short (               -- 공매도. 금지 기간에는 0이거나 행이 없다
  symbol text NOT NULL, trade_date date NOT NULL,
  volume bigint, short_qty bigint, short_amt bigint,
  revision int NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), payload_hash text NOT NULL,
  PRIMARY KEY (symbol, trade_date, revision)
);
CREATE TABLE flow_credit (              -- 신용융자. trade_date는 매매일, settle_date는 결제일
  symbol text NOT NULL, trade_date date NOT NULL, settle_date date,
  new_qty bigint, repaid_qty bigint, left_qty bigint, left_amt bigint, left_rate numeric,
  lent_qty bigint,                      -- 대주 잔고. 개인이 빌려 판 주식
  revision int NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), payload_hash text NOT NULL,
  PRIMARY KEY (symbol, trade_date, revision)
);
CREATE TABLE flow_loan (                -- 대차거래. 기관끼리 빌려 준 주식
  symbol text NOT NULL, trade_date date NOT NULL,
  new_qty bigint, repaid_qty bigint, left_qty bigint, left_amt bigint,
  revision int NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), payload_hash text NOT NULL,
  PRIMARY KEY (symbol, trade_date, revision)
);
CREATE INDEX ON flow_investor (trade_date);
CREATE INDEX ON flow_short (trade_date);
CREATE INDEX ON flow_credit (trade_date);
CREATE INDEX ON flow_loan (trade_date);

-- ───────────── 2. 지난 값을 되받지 못해 오늘부터 쌓는 것 ─────────────
CREATE TABLE estimate_raw (             -- 증권사 추정 실적. 행의 뜻을 확인하기 전이라 받은 그대로 둔다
  symbol text NOT NULL, body jsonb NOT NULL,
  revision int NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), payload_hash text NOT NULL,
  PRIMARY KEY (symbol, revision)        -- 값이 바뀐 날만 한 줄 는다. 매일 확인했다는 기록은 job_run에 있다
);
CREATE TABLE etf_daily (                -- 유통 주수가 늘고 준 몫이 그 ETF에 드나든 돈이다
  trade_date date NOT NULL, symbol text NOT NULL,
  shares bigint NOT NULL CHECK (shares > 0), nav numeric, net_assets numeric, price numeric,
  received_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trade_date, symbol)
);
CREATE TABLE news_title (               -- 제목만 둔다. 본문은 받지 않는다. 나만 본다
  srno text NOT NULL, at timestamptz NOT NULL, title text NOT NULL,
  provider text NOT NULL, source text NOT NULL, symbols text[] NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (srno, at)
);
CREATE INDEX ON news_title (at);
CREATE INDEX ON news_title USING gin (symbols);

-- ───────────── 3. 시장 전체 값: 환율, 해외 지수, 금리, 예탁금 ─────────────
CREATE TABLE macro_raw (                -- 계열 목록은 config/macro.toml
  series text NOT NULL, obs_date date NOT NULL, value numeric NOT NULL,
  name text NOT NULL, source text NOT NULL,
  revision int NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), payload_hash text NOT NULL,
  PRIMARY KEY (series, obs_date, revision)
);

-- ───────────── 4. 어디까지 받았나 ─────────────
CREATE TABLE collect_state (
  kind text NOT NULL, symbol text NOT NULL,
  checked_for date,                     -- 매일 받기: 이 거래일 몫까지 확인했다
  back_to date,                         -- 과거 받기: 이 날까지 거슬러 받았다
  PRIMARY KEY (kind, symbol)
);
CREATE TABLE history_check (            -- 되받을 수 있는 첫날을 물어본 결과. 실험을 몇 개 할지 여기서 정해진다
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(),
  trials int CHECK (trials IN (6, 8)),  -- 비어 있으면 아직 모른다
  detail jsonb NOT NULL
);

CREATE VIEW macro_latest AS
  SELECT DISTINCT ON (series, obs_date) * FROM macro_raw ORDER BY series, obs_date, revision DESC;

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['flow_investor','flow_short','flow_credit','flow_loan','estimate_raw','etf_daily',
                           'news_title','macro_raw','history_check'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
