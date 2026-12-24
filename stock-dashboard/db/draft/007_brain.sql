-- 분석엔진(세컨브레인) 표의 설계 초안. docs/04_분석엔진_설계서.md 4절.
-- 아직 `stockdash init-db`가 읽지 않는다. 구현할 때 db/로 옮기고 db.py의 SCHEMAS에 더한다.
-- schema.sql과 004_observe.sql 다음에 실행한다.

-- ───────────── 1. 영향 항목과 관측값 ─────────────
CREATE TABLE factor (                    -- config/factors.csv를 그대로 옮긴 것
  id text PRIMARY KEY, area int NOT NULL CHECK (area BETWEEN 0 AND 20), area_name text NOT NULL, name text NOT NULL,
  grade text NOT NULL CHECK (grade IN ('A','B','C','D','E','X')),
  source text NOT NULL, cycle text NOT NULL,
  past text NOT NULL CHECK (past IN ('있음','수정값','확인','없음')),
  horizon text NOT NULL CHECK (horizon IN ('초단기','단기','중장기')),
  first boolean NOT NULL, top20 int, note text NOT NULL DEFAULT '',
  UNIQUE (area, name)
);

CREATE TABLE factor_obs (                -- 값 하나. 나중에 고쳐 발표하면 지우지 않고 revision을 올려 더한다
  factor_id  text NOT NULL REFERENCES factor,
  scope      text NOT NULL DEFAULT '',   -- 시장 전체면 빈 값, 아니면 종목코드나 업종코드
  period     text NOT NULL,              -- 이 값이 가리키는 때: 2026-12, 2026Q3, 2026-12-24
  revision   int  NOT NULL DEFAULT 0 CHECK (revision >= 0),
  actual     numeric NOT NULL,
  expected   numeric,                    -- 발표 전 예상. 없으면 빈 값으로 둔다. 짐작해서 채우지 않는다
  surprise   numeric GENERATED ALWAYS AS (actual - expected) STORED,
  known_at   timestamptz NOT NULL,       -- 세상에 알려진 때. 모르면 받은 때를 적는다
  received_at timestamptz NOT NULL DEFAULT now(),
  as_first   boolean NOT NULL,           -- 그때 발표된 값 그대로면 참. 나중에 고친 값을 되받은 것이면 거짓이고 실험에 쓰지 못한다
  source_ref text NOT NULL,
  PRIMARY KEY (factor_id, scope, period, revision),
  CHECK (known_at <= received_at + interval '1 minute')
);
CREATE INDEX ON factor_obs (factor_id, scope, known_at DESC);

-- ───────────── 2. 지식 그래프 ─────────────
CREATE TABLE kb_node (
  id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('요인','변수','중간','특성','업종','종목')),
  name text NOT NULL, factor_id text REFERENCES factor, symbol text,
  UNIQUE (kind, name),
  CHECK ((kind = '요인') = (factor_id IS NOT NULL)), CHECK ((kind = '종목') = (symbol IS NOT NULL))
);

CREATE TABLE kb_edge (                   -- '무엇이 무엇에 어떤 길로 영향을 준다'는 주장 하나
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  src       bigint NOT NULL REFERENCES kb_node, dst bigint NOT NULL REFERENCES kb_node,
  sign      text NOT NULL CHECK (sign IN ('+','-','?')),
  channel   text NOT NULL CHECK (channel IN ('수익성','성장성','위험','기대','자금')),
  lag       text NOT NULL CHECK (lag IN ('즉시','수일','1~3개월','1~4분기','1년 이상')),
  lasts     text NOT NULL CHECK (lasts IN ('일시','지속')),
  why       text NOT NULL CHECK (length(why) >= 5),          -- 길을 말로 적지 못하는 관계는 등록하지 않는다
  condition text,                                            -- 방향이 조건부면 꼭 적는다
  basis     text NOT NULL CHECK (basis IN ('원리','연구','통계','사용자')),
  source_url text,
  origin    text NOT NULL CHECK (origin IN ('처음 목록','사용자','에이전트')),
  status    text NOT NULL DEFAULT '가설' CHECK (status IN ('제안','가설','확인','기각','보류')),
  approved_by text, valid_from date NOT NULL DEFAULT current_date, valid_to date,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (src <> dst), CHECK (sign <> '?' OR coalesce(condition, '') <> ''),
  CHECK (basis <> '연구' OR source_url IS NOT NULL),
  CHECK (origin <> '에이전트' OR status = '제안' OR approved_by IS NOT NULL)   -- 에이전트의 제안은 사람이 받아들여야 쓰인다
);
CREATE UNIQUE INDEX kb_edge_live ON kb_edge (src, dst) WHERE valid_to IS NULL;

CREATE TABLE kb_edge_test (              -- 관계를 자료로 확인한 기록. 떨어진 것도 남긴다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  edge_id bigint NOT NULL REFERENCES kb_edge, symbol text,   -- 빈 값이면 업종 전체를 모아 본 것
  family text NOT NULL,                  -- 함께 센 시험 묶음. q는 이 묶음 안에서 계산한다
  lag_days int NOT NULL CHECK (lag_days BETWEEN 0 AND 60),
  data_from date NOT NULL, data_to date NOT NULL, n int NOT NULL CHECK (n > 0),
  beta numeric NOT NULL, se numeric NOT NULL CHECK (se > 0), p numeric NOT NULL CHECK (p BETWEEN 0 AND 1), q numeric NOT NULL CHECK (q BETWEEN 0 AND 1),
  later_beta numeric NOT NULL, later_n int NOT NULL,         -- 계산에 쓰지 않은 뒷기간의 값
  passed boolean GENERATED ALWAYS AS (q < 0.1 AND sign(beta) = sign(later_beta) AND n >= 250) STORED,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION kb_test_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN                                    -- 중간 단계(할인율, 고정비 부담)는 수익률로 잴 수 없다. 끝이 주가, 업종, 종목인 관계만 시험한다
  IF NOT EXISTS (SELECT 1 FROM kb_edge e JOIN kb_node n ON n.id = e.dst WHERE e.id = NEW.edge_id AND (n.kind IN ('업종','종목','특성') OR n.name = '주가')) THEN
    RAISE EXCEPTION '끝이 주가가 아닌 관계는 수익률로 시험할 수 없습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER priced BEFORE INSERT ON kb_edge_test FOR EACH ROW EXECUTE FUNCTION kb_test_guard();

CREATE TABLE kb_edge_log (               -- 상태가 바뀐 기록
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, edge_id bigint NOT NULL REFERENCES kb_edge,
  was text NOT NULL, now text NOT NULL, by text, at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION kb_edge_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.src, NEW.dst, NEW.sign, NEW.channel, NEW.why, NEW.condition, NEW.basis, NEW.origin, NEW.created_at)
     IS DISTINCT FROM (OLD.src, OLD.dst, OLD.sign, OLD.channel, OLD.why, OLD.condition, OLD.basis, OLD.origin, OLD.created_at) THEN
    RAISE EXCEPTION '관계의 내용은 고치지 않습니다. 끝내고(valid_to) 새로 적으세요';
  END IF;
  IF NEW.status = '확인' AND OLD.status <> '확인' AND NOT EXISTS (SELECT 1 FROM kb_edge_test t WHERE t.edge_id = NEW.id AND t.passed
       AND (NEW.sign = '?' OR sign(t.beta) = (NEW.sign || '1')::int)) THEN
    RAISE EXCEPTION '적어 둔 방향으로 통과한 시험이 없는 관계는 확인으로 바꿀 수 없습니다';
  END IF;
  IF NEW.status <> OLD.status THEN INSERT INTO kb_edge_log (edge_id, was, now, by) VALUES (NEW.id, OLD.status, NEW.status, NEW.approved_by); END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE ON kb_edge FOR EACH ROW EXECUTE FUNCTION kb_edge_guard();
CREATE FUNCTION kb_edge_new() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = '확인' OR (NEW.origin = '에이전트' AND NEW.status <> '제안') THEN RAISE EXCEPTION '새 관계는 가설이나 제안으로만 시작합니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER start_low BEFORE INSERT ON kb_edge FOR EACH ROW EXECUTE FUNCTION kb_edge_new();

-- ───────────── 3. 에이전트 실행과 비용 ─────────────
CREATE TABLE agent_budget (one boolean PRIMARY KEY DEFAULT true CHECK (one), usd_per_day numeric NOT NULL CHECK (usd_per_day >= 0));

CREATE TABLE agent_run (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('추출','이유','노트','질문')),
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

-- ───────────── 4. 사건 ─────────────
CREATE TABLE event (                     -- 본문은 저장하지 않는다. 제목, 링크, 뽑아낸 사실만 둔다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  type text NOT NULL, factor_id text REFERENCES factor,
  source text NOT NULL CHECK (source IN ('공시','뉴스','일정','사용자')),
  certainty text NOT NULL CHECK (certainty IN ('확정','보도','예정')),
  source_ref text NOT NULL, url text,
  title text NOT NULL CHECK (length(title) <= 300),
  facts jsonb NOT NULL DEFAULT '{}', quote text,             -- quote: 사실을 뽑은 원문 조각
  known_at timestamptz NOT NULL, received_at timestamptz NOT NULL DEFAULT now(),
  same_as bigint REFERENCES event,       -- 같은 일을 다룬 앞선 기사
  run_id bigint REFERENCES agent_run,
  UNIQUE (source, source_ref),
  CHECK (source <> '뉴스' OR certainty <> '확정'),           -- 기사만으로는 확정이라고 적지 않는다
  CHECK (source <> '뉴스' OR quote IS NULL OR position(quote IN title) > 0),
  CHECK (length(quote) <= 300)
);
CREATE INDEX ON event (known_at DESC);
CREATE TABLE event_symbol (event_id bigint NOT NULL REFERENCES event, symbol text NOT NULL, relation text NOT NULL CHECK (relation IN ('직접','같은 업종')), PRIMARY KEY (event_id, symbol));
CREATE INDEX ON event_symbol (symbol);
CREATE TABLE event_reaction (            -- 시장과 업종을 뺀 수익률. 사건 뒤 h거래일
  event_id bigint NOT NULL, symbol text NOT NULL, h int NOT NULL CHECK (h IN (1, 5)), rest numeric NOT NULL,
  at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (event_id, symbol, h), FOREIGN KEY (event_id, symbol) REFERENCES event_symbol
);

-- ───────────── 5. 움직임과 설명 ─────────────
CREATE TABLE move (                      -- 설명되지 않는 움직임이 문턱을 넘은 순간
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  symbol text NOT NULL, at timestamptz NOT NULL,
  total numeric NOT NULL, market numeric NOT NULL, sector numeric NOT NULL, factors jsonb NOT NULL DEFAULT '{}', factor_sum numeric NOT NULL DEFAULT 0,
  rest numeric NOT NULL, z numeric NOT NULL, threshold numeric NOT NULL,
  UNIQUE (symbol, at),
  CHECK (abs(total - market - sector - factor_sum - rest) < 0.00005),   -- 나눈 몫을 더하면 실제 움직임이 된다
  CHECK (abs(z) >= threshold)
);
CREATE TABLE explanation (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, move_id bigint NOT NULL REFERENCES move, run_id bigint NOT NULL REFERENCES agent_run,
  verdict text NOT NULL CHECK (verdict IN ('찾음','짐작','못 찾음')), unknown text,   -- 자료에 없어서 모르는 것
  at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE claim (                     -- 설명의 문장 하나. 근거가 없으면 저장되지 않는다
  explanation_id bigint NOT NULL REFERENCES explanation, seq int NOT NULL, text text NOT NULL,
  role text NOT NULL CHECK (role IN ('이유','뒤에 나온 보도','배경')),
  event_id bigint REFERENCES event, edge_id bigint REFERENCES kb_edge,
  obs jsonb,                             -- {"factor_id":…, "scope":…, "period":…, "revision":…}
  PRIMARY KEY (explanation_id, seq),
  CHECK (num_nonnulls(event_id, edge_id, obs) >= 1), CHECK (role <> '이유' OR event_id IS NOT NULL OR obs IS NOT NULL)
);
CREATE FUNCTION claim_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v text; moved timestamptz; known timestamptz;
BEGIN
  SELECT e.verdict, m.at INTO v, moved FROM explanation e JOIN move m ON m.id = e.move_id WHERE e.id = NEW.explanation_id;
  IF v = '못 찾음' AND NEW.role <> '배경' THEN RAISE EXCEPTION '이유를 못 찾았다고 해 놓고 이유를 적을 수 없습니다'; END IF;
  SELECT known_at INTO known FROM event WHERE id = NEW.event_id;
  IF NEW.role = '이유' AND known > moved THEN RAISE EXCEPTION '움직임보다 늦게 알려진 사건은 이유가 될 수 없습니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT ON claim FOR EACH ROW EXECUTE FUNCTION claim_guard();

-- ───────────── 6. 종목 노트와 내 생각 ─────────────
CREATE TABLE stock_note (                -- 저녁에 바뀐 종목만 새 판을 더한다
  symbol text NOT NULL, version int NOT NULL CHECK (version > 0), body jsonb NOT NULL, run_id bigint NOT NULL REFERENCES agent_run,
  at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (symbol, version)
);
CREATE TABLE thesis (                    -- 내가 산 이유와 틀렸다고 볼 조건. 처음에는 에이전트에게 보여주지 않는다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, symbol text NOT NULL, why text NOT NULL,
  wrong_if text NOT NULL,                -- 틀렸다고 볼 조건을 적지 않으면 저장되지 않는다
  rule jsonb,                            -- 기계가 확인할 수 있으면: {"factor_id":…, "op":"<", "value":…}
  hit_at timestamptz, closed_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (length(wrong_if) >= 5)
);

-- ───────────── 7. 장중에 갱신한 확률 ─────────────
CREATE TABLE intraday_forecast (         -- 잠근 아침 예측은 그대로 두고 여기에 따로 더한다. 주문에 쓰지 않는다
  trade_date date NOT NULL, version text NOT NULL, symbol text NOT NULL, at timestamptz NOT NULL,
  method text NOT NULL CHECK (method IN ('계산','모델')),    -- 계산: 지금까지의 움직임만 반영한 산수
  since_open numeric NOT NULL, var_left numeric NOT NULL CHECK (var_left > 0 AND var_left <= 1),
  prob_open numeric NOT NULL CHECK (prob_open BETWEEN 0 AND 1),   -- 아침 시가에 산 사람의 확률
  prob_now  numeric NOT NULL CHECK (prob_now  BETWEEN 0 AND 1),   -- 지금 가격에 사는 사람의 확률
  q10 numeric NOT NULL, q50 numeric NOT NULL, q90 numeric NOT NULL, CHECK (q10 <= q50 AND q50 <= q90),
  PRIMARY KEY (trade_date, version, symbol, method, at),
  FOREIGN KEY (trade_date, version, symbol) REFERENCES prediction (trade_date, version, symbol)
);
CREATE FUNCTION intraday_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM prediction_digest d WHERE d.trade_date = NEW.trade_date AND d.version = NEW.version) THEN
    RAISE EXCEPTION '잠그지 않은 예측은 장중에 갱신할 수 없습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER needs_lock BEFORE INSERT ON intraday_forecast FOR EACH ROW EXECUTE FUNCTION intraday_guard();

-- ───────────── 8. 추가만 되는 표, 에이전트의 권한 ─────────────
DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['factor_obs','kb_edge_test','kb_edge_log','event_symbol','event_reaction','move','explanation','claim','stock_note','intraday_forecast'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['kb_edge','event','agent_run','thesis'] LOOP
    EXECUTE format('CREATE TRIGGER no_delete BEFORE DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
  -- 에이전트의 도구가 쓰는 계정. 잔고, 주문, 승인 표는 읽을 수도 없다
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'stockdash_agent') THEN
    GRANT SELECT ON factor, factor_obs, kb_node, kb_edge, kb_edge_test, event, event_symbol, event_reaction, move, explanation, claim, stock_note, intraday_forecast,
                    price_raw, index_raw, quote_now, disclosure, prediction, price_range_forecast, prediction_reason TO stockdash_agent;
  END IF;
END $$;
