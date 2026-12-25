-- 급등 관찰, 급등 사례 연구, 급등·급락 모델. 규칙은 docs/07. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.

-- ───────────── 1. 저녁마다의 후보 ─────────────
CREATE TABLE surge_scan (                -- 규칙마다 검사한 날. 후보가 없던 날도 남긴다
  rule text NOT NULL, as_of date NOT NULL, target date NOT NULL CHECK (target > as_of),            -- target: 사는 것으로 치는 날
  scanned int NOT NULL, found int NOT NULL CHECK (found <= scanned), at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (rule, as_of),
  CONSTRAINT before_open CHECK (at < (target + time '09:00') AT TIME ZONE 'Asia/Seoul')           -- 장이 열린 뒤에는 어제의 후보를 적을 수 없다
);
CREATE TABLE surge_watch (               -- 그때 적은 후보. 손익은 저장하지 않고 이 목록과 시세로 늘 다시 계산한다
  rule text NOT NULL, as_of date NOT NULL, symbol text NOT NULL, rank int NOT NULL CHECK (rank > 0), name text NOT NULL, detail jsonb NOT NULL,
  PRIMARY KEY (rule, as_of, symbol), UNIQUE (rule, as_of, rank), FOREIGN KEY (rule, as_of) REFERENCES surge_scan
);

-- ───────────── 2. 급등·급락 모델의 실험 ─────────────
CREATE TABLE surge_trial (               -- 결과를 보기 전에 등록한다
  trial_no int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, target text NOT NULL, kind text NOT NULL, recipe jsonb NOT NULL,
  recipe_hash text NOT NULL UNIQUE, checks jsonb NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE surge_result (
  trial_no int PRIMARY KEY REFERENCES surge_trial, as_of date NOT NULL, passed boolean NOT NULL, metrics jsonb NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE surge_model (               -- 합격한 방법으로 반기마다 다시 학습한 모델. 파일은 서버에만 있다
  trial_no int NOT NULL REFERENCES surge_result, half text NOT NULL, as_of date NOT NULL, file_path text NOT NULL, sha256 text NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY (trial_no, half)
);

-- ───────────── 3. 급등 사례 연구 ─────────────
CREATE TABLE surge_study (               -- 가린 기간(seal_from부터 as_of까지)은 행이 생길 때 한 번만 열린다
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, as_of date NOT NULL, seal_from date NOT NULL CHECK (seal_from <= as_of),
  body jsonb NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE FUNCTION surge_study_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM surge_trial) THEN RAISE EXCEPTION '급등 모델의 실험을 먼저 등록해야 합니다'; END IF;
  IF NEW.seal_from <= (SELECT max(as_of) FROM surge_study) THEN RAISE EXCEPTION '이미 연 기간은 다시 열 수 없습니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT ON surge_study FOR EACH ROW EXECUTE FUNCTION surge_study_guard();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['surge_scan','surge_watch','surge_trial','surge_result','surge_model','surge_study'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
