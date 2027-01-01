-- 4단계 관찰용 표. `stockdash init-db`를 다시 실행하면 이 표만 더해진다.

CREATE TABLE prediction_run (           -- 하루치 예측 한 묶음. 무엇을 보고 계산했는지 남긴다
  trade_date date NOT NULL,             -- D: 매매할 날
  version    text NOT NULL REFERENCES strategy_version,
  model_id   text NOT NULL REFERENCES model_artifact,
  last_day   date NOT NULL,             -- D−1. 이 날까지의 시세
  known_at   timestamptz NOT NULL,      -- 이 시각까지 받은 자료
  row_count  int NOT NULL CHECK (row_count > 0),
  candidates int NOT NULL,
  odd_inputs text[] NOT NULL,           -- 학습 때와 분포가 크게 다른 입력
  no_buy     text,                      -- 후보를 통째로 뺀 이유. 없으면 정상
  range_kind text NOT NULL CHECK (range_kind IN ('MODEL','SIMPLE')),
  detail     jsonb NOT NULL, input_hash text NOT NULL,
  saved_at   timestamptz NOT NULL,
  PRIMARY KEY (trade_date, version),
  CHECK (last_day < trade_date)
);

CREATE TABLE prediction_reason (        -- 확률을 평소보다 올리고 내린 정보. 위 다섯과 나머지의 합이 (확률 − 평소 확률)이다
  trade_date date NOT NULL, version text NOT NULL, symbol text NOT NULL,
  top jsonb NOT NULL, rest numeric NOT NULL,
  PRIMARY KEY (trade_date, version, symbol),
  FOREIGN KEY (trade_date, version, symbol) REFERENCES prediction (trade_date, version, symbol)
);

CREATE TABLE prediction_check (         -- 다음 날 확정 시세로 다시 계산해 견준 결과
  trade_date date NOT NULL, version text NOT NULL,
  same       boolean NOT NULL,          -- 살 후보와 매수 상한이 모두 같음
  digest_ok  boolean,                   -- 잠근 뒤 저장한 예측이 바뀌지 않음. 잠근 적이 없으면 빈 값
  detail     jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trade_date, version),
  FOREIGN KEY (trade_date, version) REFERENCES prediction_run
);

CREATE TABLE score_day (                -- 하루치 채점. 종목별 결과는 score에 있다
  trade_date date NOT NULL, version text NOT NULL,
  scored     int NOT NULL, missing int NOT NULL,     -- missing: 거래가 없어 살 수 없던 종목
  ic numeric NOT NULL, brier numeric NOT NULL, brier_base numeric NOT NULL,
  cover      numeric[] NOT NULL CHECK (cardinality(cover) = 5),   -- 1~5거래일째 범위에 들어온 비율
  at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trade_date, version),
  FOREIGN KEY (trade_date, version) REFERENCES prediction_run
);

COMMENT ON COLUMN price_range_forecast.q10 IS 'base_close 대비 수익률. 권리락이 있어도 그대로 쓸 수 있다';

-- 잠근 날의 예측은 더하지도 못한다
CREATE FUNCTION forbid_after_lock() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM prediction_digest d WHERE d.trade_date = NEW.trade_date AND d.version = NEW.version) THEN
    RAISE EXCEPTION '%의 예측은 이미 잠겼습니다', NEW.trade_date;
  END IF;
  RETURN NEW;
END $$;

-- 해시는 바꿀 수 없고, 이메일을 보낸 시각만 한 번 적을 수 있다
CREATE FUNCTION digest_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.emailed_at IS NOT NULL OR (NEW.trade_date, NEW.version, NEW.row_count, NEW.digest, NEW.locked_at)
     IS DISTINCT FROM (OLD.trade_date, OLD.version, OLD.row_count, OLD.digest, OLD.locked_at) THEN
    RAISE EXCEPTION '잠근 기록은 바꿀 수 없습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER digest_once BEFORE UPDATE ON prediction_digest FOR EACH ROW EXECUTE FUNCTION digest_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON prediction_digest FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON prediction_digest FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['prediction','price_range_forecast','prediction_run','prediction_reason'] LOOP
    EXECUTE format('CREATE TRIGGER locked BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION forbid_after_lock()', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['prediction_run','prediction_reason','prediction_check','score_day'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
