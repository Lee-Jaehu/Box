-- 실패 사례를 읽는 AI의 가설과 재시험. 규칙은 docs/10의 9절. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.

ALTER TABLE sim_run DROP CONSTRAINT sim_run_kind_check, DROP CONSTRAINT sim_run_check;
ALTER TABLE sim_run ADD CONSTRAINT sim_run_kind_check CHECK (kind IN ('RESEARCH','CONFIRM','RETEST')),    -- RETEST는 채택한 가설을 새 자료로 한 번 시험하는 것
  ADD CONSTRAINT sim_run_check CHECK ((kind <> 'RESEARCH') = (base_id IS NOT NULL AND claim IS NOT NULL));
CREATE UNIQUE INDEX sim_retest_one ON sim_run (base_id) WHERE kind = 'RETEST' AND status NOT IN ('FAILED','CANCELED');
ALTER TABLE sim_ask DROP CONSTRAINT sim_ask_kind_check;
ALTER TABLE sim_ask ADD CONSTRAINT sim_ask_kind_check CHECK (kind IN ('START','CONFIRM','CANCEL','EXPLAIN','IDEA','RETEST'));

CREATE TABLE sim_idea (                  -- '이 조건이면 급락이 더 잦다'는 가설. 조건과 기준값은 제안할 때 정해지고 바뀌지 않는다
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id int NOT NULL REFERENCES sim_run, agent_run_id bigint NOT NULL REFERENCES agent_run,
  conds jsonb NOT NULL, label text NOT NULL, why text NOT NULL, other text NOT NULL,
  found jsonb NOT NULL,                  -- 제안할 때의 비교 결과. 이미 본 자료의 값이라 증거로 쓰지 않는다
  status text NOT NULL DEFAULT '제안' CHECK (status IN ('제안','채택','기각','확인','확인 실패','판정 불가')),
  at timestamptz NOT NULL DEFAULT clock_timestamp(), decided_at timestamptz,
  known_to date,                         -- 채택할 때 어느 실험이든 이미 본 마지막 날. 재시험은 이날 뒤의 자료만 쓴다
  retest_id int REFERENCES sim_run, result jsonb,
  UNIQUE (run_id, conds),
  CHECK (status NOT IN ('채택','확인','확인 실패','판정 불가') OR known_to IS NOT NULL),
  CHECK ((status IN ('확인','확인 실패','판정 불가')) = (retest_id IS NOT NULL AND result IS NOT NULL))
);

CREATE FUNCTION sim_idea_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> '제안' THEN RAISE EXCEPTION '새 가설은 제안으로만 시작합니다'; END IF;
    RETURN NEW;
  END IF;
  IF (NEW.run_id, NEW.agent_run_id, NEW.conds, NEW.label, NEW.why, NEW.other, NEW.found, NEW.at)
     IS DISTINCT FROM (OLD.run_id, OLD.agent_run_id, OLD.conds, OLD.label, OLD.why, OLD.other, OLD.found, OLD.at) THEN
    RAISE EXCEPTION '가설의 내용은 바꿀 수 없습니다';
  END IF;
  IF NOT ((OLD.status = '제안' AND NEW.status IN ('채택','기각')) OR (OLD.status = '채택' AND NEW.status = '기각')
          OR (OLD.status = '채택' AND NEW.status IN ('확인','확인 실패','판정 불가') AND NEW.known_to = OLD.known_to
              AND EXISTS (SELECT 1 FROM sim_run r WHERE r.id = NEW.retest_id AND r.kind = 'RETEST' AND r.base_id = OLD.run_id))) THEN
    RAISE EXCEPTION '가설의 상태를 %에서 %(으)로 바꿀 수 없습니다', OLD.status, NEW.status;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT OR UPDATE ON sim_idea FOR EACH ROW EXECUTE FUNCTION sim_idea_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON sim_idea FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON sim_idea FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
