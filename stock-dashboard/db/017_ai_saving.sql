-- AI를 꼭 필요할 때만 부르기. 규칙은 docs/12. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 부를지 말지는 코드가 정하고(agent_gate에 남는다), 같은 입력의 답은 다시 사지 않고, 하루·한 달·기능마다의 한도는 DB가 지킨다.

-- ───────────── 1. 한도 ─────────────
ALTER TABLE agent_budget ADD COLUMN usd_per_month numeric NOT NULL DEFAULT 10 CHECK (usd_per_month >= 0);
CREATE TABLE agent_share (               -- 기능마다의 몫. 다 쓰면 예비(한 달 한도에서 몫의 합을 뺀 것) 안에서만 더 쓴다
  kind text PRIMARY KEY, usd_per_month numeric NOT NULL CHECK (usd_per_month >= 0),
  usd_per_day numeric CHECK (usd_per_day >= 0)              -- 비어 있으면 전체 하루 한도만 따른다
);
INSERT INTO agent_share VALUES ('이유', 3.5, 1), ('요약', 0.5, NULL), ('검증', 1, NULL), ('실험', 1, NULL), ('질문', 3, NULL);

CREATE OR REPLACE FUNCTION agent_budget_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cap agent_budget; used numeric; mine agent_share; first date := date_trunc('month', NEW.day)::date; spare numeric; borrowed numeric;
BEGIN
  SELECT * INTO cap FROM agent_budget FOR UPDATE;            -- 두 실행이 동시에 한도를 넘지 못하게 한 줄을 잡는다
  SELECT coalesce(sum(coalesce(cost_usd, reserved_usd)), 0) INTO used FROM agent_run WHERE day = NEW.day;
  IF cap IS NULL OR used + NEW.reserved_usd > cap.usd_per_day THEN
    RAISE EXCEPTION '오늘 쓸 수 있는 비용을 넘습니다 (한도 %, 쓴 것 %)', coalesce(cap.usd_per_day, 0), round(used, 4);
  END IF;
  SELECT * INTO mine FROM agent_share WHERE kind = NEW.kind;
  IF mine.usd_per_month = 0 OR mine.usd_per_day = 0 THEN     -- 0은 끈 것이다. 예비도 쓰지 못한다
    RAISE EXCEPTION '이 기능의 AI 호출을 꺼 두었습니다 (한도 0)';
  END IF;
  SELECT coalesce(sum(coalesce(cost_usd, reserved_usd)), 0) INTO used FROM agent_run WHERE day = NEW.day AND kind = NEW.kind;
  IF used + NEW.reserved_usd > mine.usd_per_day THEN
    RAISE EXCEPTION '오늘 이 기능에 쓸 수 있는 비용을 넘습니다 (한도 %, 쓴 것 %)', mine.usd_per_day, round(used, 4);
  END IF;
  SELECT coalesce(sum(coalesce(cost_usd, reserved_usd)), 0) INTO used FROM agent_run WHERE day >= first AND day < first + interval '1 month';
  IF used + NEW.reserved_usd > cap.usd_per_month THEN
    RAISE EXCEPTION '이번 달 쓸 수 있는 비용을 넘습니다 (한도 %, 쓴 것 %)', cap.usd_per_month, round(used, 4);
  END IF;
  -- 몫을 넘긴 만큼은 예비에서 쓴 것이다. 예비는 모든 기능이 함께 쓴다
  SELECT greatest(cap.usd_per_month - coalesce(sum(usd_per_month), 0), 0) INTO spare FROM agent_share;
  SELECT coalesce(sum(greatest(x.usd - coalesce(s.usd_per_month, 0), 0)), 0) INTO borrowed FROM (
    SELECT kind, sum(usd) AS usd FROM (SELECT kind, coalesce(cost_usd, reserved_usd) AS usd FROM agent_run WHERE day >= first AND day < first + interval '1 month'
                                       UNION ALL SELECT NEW.kind, NEW.reserved_usd) a GROUP BY kind) x LEFT JOIN agent_share s USING (kind);
  SELECT coalesce(sum(coalesce(cost_usd, reserved_usd)), 0) INTO used FROM agent_run WHERE day >= first AND day < first + interval '1 month' AND kind = NEW.kind;
  IF used + NEW.reserved_usd > coalesce(mine.usd_per_month, 0) AND borrowed > spare THEN
    RAISE EXCEPTION '이번 달 이 기능에 쓸 수 있는 비용을 넘습니다 (한도 %, 쓴 것 %)', coalesce(mine.usd_per_month, 0), round(used, 4);
  END IF;
  RETURN NEW;
END $$;

-- ───────────── 2. 답의 보관과 재사용 ─────────────
ALTER TABLE agent_run DROP CONSTRAINT agent_run_tier_check;
ALTER TABLE agent_run ADD CONSTRAINT agent_run_tier_check CHECK (tier IN ('분석','추출','간단')),   -- 간단: 값이 싼 모델
  ADD COLUMN input_hash text,            -- 기능, 지시문의 버전, 지시문, 보낸 자료, 답의 틀. 같으면 같은 질문이다
  ADD COLUMN reply jsonb,                -- 틀에 맞는 답
  ADD COLUMN counted bigint, ADD COLUMN tokens_in bigint, ADD COLUMN tokens_out bigint,            -- 부르기 전에 센 입력, 실제로 쓴 입력과 출력
  ADD COLUMN forgotten_at timestamptz;   -- 사람이 '다시 쓰지 않는다'고 한 때
UPDATE agent_run SET tokens_out = (detail->>'output')::bigint, tokens_in = (detail->>'input')::bigint + coalesce((detail->>'cache_write')::bigint, 0) + coalesce((detail->>'cache_read')::bigint, 0)
  WHERE detail ? 'input';
CREATE INDEX ON agent_run (input_hash) WHERE status = '끝';

CREATE FUNCTION agent_run_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status <> '실행 중' AND (to_jsonb(NEW) - 'forgotten_at') IS DISTINCT FROM (to_jsonb(OLD) - 'forgotten_at') THEN
    RAISE EXCEPTION '끝난 AI 실행의 기록은 고치지 않습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON agent_run FOR EACH ROW EXECUTE FUNCTION agent_run_guard();

CREATE TABLE agent_gate (                -- 부를지 말지 정한 기록. 부르지 않은 것도 남겨야 놓친 것을 잴 수 있다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(),
  day date NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Seoul')::date,
  kind text NOT NULL, about text NOT NULL, -- 무엇에 대한 것인지. 예: move:12, exam:3
  choice text NOT NULL CHECK (choice IN ('호출','표본','재사용','규칙','변화 없음','한도')),
  why text NOT NULL CHECK (why <> ''), run_id bigint REFERENCES agent_run,
  CHECK (run_id IS NOT NULL OR choice NOT IN ('호출','표본','재사용')), CHECK (run_id IS NULL OR choice IN ('호출','표본','재사용'))
);
CREATE INDEX ON agent_gate (day);
CREATE INDEX ON agent_gate (kind, about);

-- ───────────── 3. 코드가 정한 답 ─────────────
CREATE TABLE filing_word (               -- 쉬운 말을 정해 두지 않은 공시 이름의 풀이. 이름 하나를 한 번만 묻고 계속 쓴다
  title text PRIMARY KEY, plain text NOT NULL CHECK (length(plain) BETWEEN 1 AND 80),
  agent_run_id bigint NOT NULL REFERENCES agent_run, at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE explanation ADD COLUMN rule text;               -- AI를 부르지 않고 코드가 정한 까닭
ALTER TABLE explanation DROP CONSTRAINT explanation_check;
ALTER TABLE explanation ADD CONSTRAINT explanation_check CHECK (run_id IS NOT NULL OR verdict IN ('한도','실패') OR (verdict = '못 찾음' AND coalesce(rule, '') <> '')),
  ADD CONSTRAINT explanation_rule_check CHECK (rule IS NULL OR run_id IS NULL);

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['agent_gate','filing_word'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
