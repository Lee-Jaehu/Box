-- 3단계 예측 모델용 표. `stockdash init-db`를 다시 실행하면 이 표만 더해진다.

CREATE TABLE model_check (              -- 실험 전 점검과 가격 범위 검증. 실패한 것도 남긴다
  id bigserial PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('LEAK','SHUFFLE','REPEAT','RULE','RANGE','RETRAIN')),
  passed boolean NOT NULL, detail jsonb NOT NULL, data_hash text NOT NULL,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE trial_data (               -- 실험 6개가 똑같은 자료를 쓰게 처음 실행할 때 고정한다
  id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  last_day date NOT NULL,               -- 이 날까지의 시세
  known_at timestamptz NOT NULL,        -- 이 시각까지 받은 개정
  data_hash text NOT NULL, detail jsonb NOT NULL,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE trial_verdict (            -- 등록한 실험이 모두 끝난 뒤의 판정. 실험을 더하면 다시 판정해 한 줄을 더한다
  id bigserial PRIMARY KEY,
  trials int[] NOT NULL UNIQUE, passed_trial int REFERENCES trial_result, verdict jsonb NOT NULL,
  at timestamptz NOT NULL DEFAULT now()
);

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['model_check','trial_data','trial_verdict'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
