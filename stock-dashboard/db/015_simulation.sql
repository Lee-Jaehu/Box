-- 시뮬레이션 실험실. 규칙은 docs/10. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 공식 검증(trial_log, surge_trial)과 다른 표를 쓴다. 여기의 결과는 매매와 예측 화면에 쓰이지 않는다.

CREATE TABLE sim_run (                   -- 실험 하나. 설정은 실행 전에 저장하고 바꾸지 않는다
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('RESEARCH','CONFIRM')),             -- CONFIRM은 앞의 실험이 보지 못한 날로만 한 번 확인하는 것
  base_id int REFERENCES sim_run, claim jsonb,
  name text NOT NULL, plan jsonb NOT NULL, plan_hash text NOT NULL, recipe jsonb NOT NULL, recipe_hash text NOT NULL,
  before int NOT NULL CHECK (before >= 1),                               -- 이것까지 몇 번째 연구 실험인지. 많이 할수록 문턱이 높아진다
  status text NOT NULL DEFAULT 'WAIT' CHECK (status IN ('WAIT','RUNNING','DONE','FAILED','CANCELED')),
  asked_at timestamptz NOT NULL DEFAULT clock_timestamp(), started_at timestamptz, finished_at timestamptz,
  step text, done int NOT NULL DEFAULT 0, total int NOT NULL DEFAULT 0, cancel boolean NOT NULL DEFAULT false, error text,
  as_of date, seen_from date, seen_to date,                              -- seen_to까지는 이미 본 기간이라 최종 확인에 다시 쓰지 않는다
  summary jsonb,
  CHECK ((kind = 'CONFIRM') = (base_id IS NOT NULL AND claim IS NOT NULL)),
  CHECK (status <> 'DONE' OR (summary IS NOT NULL AND seen_to IS NOT NULL AND finished_at IS NOT NULL)),
  CHECK (seen_from <= seen_to)
);
CREATE UNIQUE INDEX sim_run_one ON sim_run ((true)) WHERE status = 'RUNNING';
CREATE UNIQUE INDEX sim_confirm_one ON sim_run (base_id) WHERE kind = 'CONFIRM' AND status NOT IN ('FAILED','CANCELED');

CREATE FUNCTION sim_run_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.kind, NEW.base_id, NEW.claim, NEW.plan, NEW.plan_hash, NEW.recipe, NEW.recipe_hash, NEW.before)
     IS DISTINCT FROM (OLD.kind, OLD.base_id, OLD.claim, OLD.plan, OLD.plan_hash, OLD.recipe, OLD.recipe_hash, OLD.before) THEN
    RAISE EXCEPTION '등록한 실험의 설정은 바꿀 수 없습니다. 새 실험을 만드세요';
  END IF;
  IF OLD.status IN ('DONE','FAILED','CANCELED') THEN RAISE EXCEPTION '끝난 실험은 바꿀 수 없습니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON sim_run FOR EACH ROW EXECUTE FUNCTION sim_run_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON sim_run FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE TABLE sim_result (                -- 화면 하나에 보일 만큼씩 나눈 결과
  run_id int NOT NULL REFERENCES sim_run, part text NOT NULL, body jsonb NOT NULL, PRIMARY KEY (run_id, part)
);
CREATE TABLE sim_pred (                  -- 예측 하나하나. 크기가 커서 마지막 몇 번의 실험만 남긴다
  run_id int NOT NULL REFERENCES sim_run, part text NOT NULL, dtype text NOT NULL, shape int[] NOT NULL, body bytea NOT NULL, PRIMARY KEY (run_id, part)
);
CREATE TABLE sim_note (                  -- 실패 사례를 읽은 AI의 글. 코드가 낸 숫자와 섞지 않는다
  run_id int NOT NULL REFERENCES sim_run, agent_run_id bigint NOT NULL REFERENCES agent_run, body jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, agent_run_id)
);
CREATE TABLE sim_ask (                   -- 화면의 요청. 화면은 넣기만 하고 실험 프로그램이 처리한다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, kind text NOT NULL CHECK (kind IN ('START','CONFIRM','CANCEL')), body jsonb NOT NULL,
  at timestamptz NOT NULL DEFAULT now(), done_at timestamptz, ok boolean, result text, run_id int REFERENCES sim_run
);
CREATE INDEX ON sim_ask (id) WHERE done_at IS NULL;

ALTER TABLE agent_run DROP CONSTRAINT agent_run_kind_check;
ALTER TABLE agent_run ADD CONSTRAINT agent_run_kind_check CHECK (kind IN ('추출','이유','노트','질문','검증','요약','실험'));

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['sim_result','sim_note'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['sim_run','sim_result','sim_note'] LOOP
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
