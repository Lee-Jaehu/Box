-- 영향 요소 검증 에이전트의 표. docs/05_영향요소_검증_설계서.md. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 시험 결과는 떨어진 것까지 모두 남기고 고치지 않는다. '확인'은 DB가 조건을 다시 보고 나서만 허락한다.

ALTER TABLE security_master ADD COLUMN sector text;   -- 거래소 업종 코드(중분류, 없으면 대분류). 이 칸이 생기기 전에 받은 파일은 비어 있다

-- ───────────── 1. 가설 ─────────────
CREATE TABLE factor_hypo (               -- '무엇이 움직이면 무엇이 어떻게 된다' 하나
  id       text PRIMARY KEY,             -- 종류:요소:대상:기간[:조건]
  kind     text NOT NULL CHECK (kind IN ('SENS','PRED','PAIR','EVENT')),
  driver   text NOT NULL, target text NOT NULL,
  horizon  int  NOT NULL CHECK (horizon BETWEEN 0 AND 60),
  cond     text,                         -- 이 시장 상황에서만. 비어 있으면 언제나
  sign     int  CHECK (sign IN (-1, 1)), -- 시험하기 전에 적어 둔 방향. 비어 있으면 몰랐다
  channel  text CHECK (channel IN ('수익성','성장성','위험','기대','자금')),
  why      text, other text,             -- 닿는 길, 다르게 볼 수 있는 설명. SCAN과 AI의 글은 AI가 적은 것이다
  plausible text CHECK (plausible IN ('높음','보통','낮음')),
  origin   text NOT NULL CHECK (origin IN ('SEED','MODEL','SCAN','AI','USER')),
  edge_id  text,                         -- config/edges_seed.csv의 번호
  status   text NOT NULL DEFAULT '후보' CHECK (status IN ('후보','관찰','제안','가설','확인','보류','기각')),
  reason   text NOT NULL DEFAULT '',     -- 지금 상태가 된 까닭
  found_on date,                         -- 찾거나 제안한 자료의 마지막 날. 그 뒤에 쌓인 자료로 한 번 더 확인한다
  approved_by text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (origin <> 'AI' OR status IN ('제안','기각') OR approved_by IS NOT NULL),       -- AI의 제안은 사람이 받아들여야 쓰인다
  CHECK (origin NOT IN ('AI','USER') OR coalesce(length(why), 0) >= 5),                 -- 길을 말로 적지 못하면 등록하지 않는다
  CHECK (status NOT IN ('관찰','확인') OR origin IN ('SEED','MODEL') OR found_on IS NOT NULL)
);
CREATE INDEX ON factor_hypo (status);

-- ───────────── 2. 시험 ─────────────
CREATE TABLE factor_run (                -- 달마다 한 번 하는 시험
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  as_of date NOT NULL, first date NOT NULL, split date NOT NULL,      -- split부터는 확인에만 쓴 뒤 기간
  fit_days int NOT NULL, tested int NOT NULL, passed int NOT NULL, info jsonb NOT NULL, code_commit text NOT NULL,
  at timestamptz NOT NULL DEFAULT now(), CHECK (first < split AND split < as_of)
);
CREATE TABLE factor_exam (
  run_id bigint NOT NULL REFERENCES factor_run, hypo_id text NOT NULL REFERENCES factor_hypo,
  n int NOT NULL, effect float8 NOT NULL, se float8 NOT NULL CHECK (se > 0), sxx float8 NOT NULL,
  p float8 NOT NULL CHECK (p BETWEEN 0 AND 1), q float8 NOT NULL CHECK (q BETWEEN 0 AND 1),   -- q는 함께 시험한 묶음 안에서 조정한 값
  later float8, later_se float8, later_n int NOT NULL,                                        -- 재는 데 쓰지 않은 마지막 250거래일
  fresh float8, fresh_n int,                                                                  -- 가설을 찾은 날 뒤에 새로 쌓인 자료
  whole float8 NOT NULL, whole_se float8 NOT NULL,                                            -- 전체 기간. 화면에 보이는 값
  direction int NOT NULL CHECK (direction IN (-1, 1)), passed boolean NOT NULL,
  grade text CHECK (grade IN ('A','B','C')), covered text, detail jsonb NOT NULL DEFAULT '{}',
  PRIMARY KEY (run_id, hypo_id),
  CHECK (NOT passed OR (q < 0.1 AND sign(effect) = direction AND sign(later) = direction)),
  CHECK (passed OR grade IS NULL OR grade = 'C')
);
CREATE INDEX ON factor_exam (hypo_id, run_id DESC);
CREATE TABLE factor_stock (              -- 종목마다의 민감도. 업종 평균 쪽으로 당긴 값
  run_id bigint NOT NULL REFERENCES factor_run, symbol text NOT NULL, grp text,
  market float8 NOT NULL, rest_sd float8 NOT NULL, n int NOT NULL, betas jsonb NOT NULL,      -- {요소: [계수, 오차]}
  PRIMARY KEY (run_id, symbol)
);

-- ───────────── 3. 매일 점검과 바뀐 기록 ─────────────
CREATE TABLE factor_watch (
  as_of date NOT NULL, hypo_id text NOT NULL REFERENCES factor_hypo, run_id bigint NOT NULL REFERENCES factor_run,
  score float8 NOT NULL CHECK (score >= 0),                       -- '힘이 사라졌다'는 증거. 1이 문턱이다
  state text GENERATED ALWAYS AS (CASE WHEN score >= 1 THEN '약해짐' WHEN score >= 0.6 THEN '지켜보기' ELSE '유지' END) STORED,
  recent jsonb, path jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (as_of, hypo_id)
);
CREATE TABLE factor_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, hypo_id text NOT NULL REFERENCES factor_hypo,
  was text NOT NULL, now text NOT NULL, reason text NOT NULL, as_of date, at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE factor_note (               -- 시험이 끝난 뒤 AI가 적은 요약. 숫자는 코드가 맞춰 본 것만 남긴다
  run_id bigint NOT NULL REFERENCES factor_run, body text NOT NULL, agent_run_id bigint NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, agent_run_id)
);

CREATE FUNCTION factor_hypo_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE e factor_exam;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status IN ('확인','관찰','보류') OR (NEW.origin = 'AI' AND NEW.status <> '제안') THEN RAISE EXCEPTION '새 가설은 후보, 가설, 제안으로만 시작합니다'; END IF;
    RETURN NEW;
  END IF;
  IF (NEW.id, NEW.kind, NEW.driver, NEW.target, NEW.horizon, NEW.cond, NEW.sign, NEW.origin, NEW.created_at)
     IS DISTINCT FROM (OLD.id, OLD.kind, OLD.driver, OLD.target, OLD.horizon, OLD.cond, OLD.sign, OLD.origin, OLD.created_at) THEN
    RAISE EXCEPTION '가설의 내용은 고치지 않습니다. 새 가설로 등록하세요';
  END IF;
  IF NEW.status = '확인' AND OLD.status <> '확인' THEN
    SELECT * INTO e FROM factor_exam WHERE hypo_id = NEW.id ORDER BY run_id DESC LIMIT 1;
    IF NOT FOUND OR NOT e.passed OR (NEW.sign IS NOT NULL AND NEW.sign <> e.direction) THEN
      RAISE EXCEPTION '적어 둔 방향으로 통과한 시험이 없으면 확인으로 바꿀 수 없습니다';
    END IF;
    IF NEW.origin NOT IN ('SEED','MODEL') AND (coalesce(e.fresh_n, 0) < CASE WHEN NEW.kind = 'EVENT' THEN 10 ELSE 60 END OR sign(e.fresh) <> e.direction) THEN
      RAISE EXCEPTION '나중에 찾은 가설은 찾은 날 뒤에 쌓인 자료에서도 방향이 같아야 합니다';
    END IF;
  END IF;
  IF NEW.status <> OLD.status THEN
    INSERT INTO factor_log (hypo_id, was, now, reason, as_of) VALUES (NEW.id, OLD.status, NEW.status, NEW.reason,
      (SELECT max(as_of) FROM factor_run));
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT OR UPDATE ON factor_hypo FOR EACH ROW EXECUTE FUNCTION factor_hypo_guard();

-- ───────────── 4. AI 실행과 비용 한도 ─────────────
CREATE TABLE agent_budget (one boolean PRIMARY KEY DEFAULT true CHECK (one), usd_per_day numeric NOT NULL CHECK (usd_per_day >= 0));
INSERT INTO agent_budget VALUES (true, 2);

CREATE TABLE agent_run (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('추출','이유','노트','질문','검증')),
  tier text NOT NULL CHECK (tier IN ('분석','추출')),        -- 실제 모델 이름은 detail에
  prompt_version text NOT NULL, day date NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Seoul')::date,
  started_at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz,
  reserved_usd numeric NOT NULL CHECK (reserved_usd > 0),    -- 부르기 전에 최대 비용을 잡아 둔다
  cost_usd numeric CHECK (cost_usd >= 0),
  status text NOT NULL DEFAULT '실행 중' CHECK (status IN ('실행 중','끝','버림','실패')),
  detail jsonb NOT NULL DEFAULT '{}',
  CHECK (status = '실행 중' OR (ended_at IS NOT NULL AND cost_usd IS NOT NULL))
);
CREATE INDEX ON agent_run (day);
CREATE FUNCTION agent_budget_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cap numeric; used numeric;
BEGIN
  SELECT usd_per_day INTO cap FROM agent_budget FOR UPDATE;  -- 두 실행이 동시에 한도를 넘지 못하게 한 줄을 잡는다
  SELECT coalesce(sum(coalesce(cost_usd, reserved_usd)), 0) INTO used FROM agent_run WHERE day = NEW.day;
  IF cap IS NULL OR used + NEW.reserved_usd > cap THEN RAISE EXCEPTION '오늘 쓸 수 있는 비용을 넘습니다 (한도 %, 쓴 것 %)', coalesce(cap, 0), used; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER budget BEFORE INSERT ON agent_run FOR EACH ROW EXECUTE FUNCTION agent_budget_check();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['factor_run','factor_exam','factor_stock','factor_watch','factor_log','factor_note'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['factor_hypo','agent_run'] LOOP
    EXECUTE format('CREATE TRIGGER no_delete BEFORE DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
