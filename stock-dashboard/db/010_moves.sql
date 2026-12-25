-- 변동 원인: 1분마다 나눈 움직임, 문턱을 넘은 순간, 찾은 이유. 설계는 docs/04의 3.3절과 3.7절
-- 나눈 값은 모두 전일 종가(기준가)부터 그 시각까지의 수익률이다.

CREATE TABLE sector_daily (              -- 거래소 업종 지수의 종가. 코드는 종목 파일의 업종 코드와 같다
  code text NOT NULL, trade_date date NOT NULL, close float8 NOT NULL CHECK (close > 0),
  received_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (code, trade_date)
);
CREATE TABLE day_path (                  -- 하루의 길. 개장부터 마감까지를 78칸으로 나눈 곳마다 기준가부터의 로그 수익률
  symbol text NOT NULL, trade_date date NOT NULL, path float8[] NOT NULL CHECK (cardinality(path) = 79),
  PRIMARY KEY (symbol, trade_date)
);
CREATE TABLE move_shape (                -- 그 시각까지 쌓이는 변동의 몫. 첫 칸은 밤사이의 몫, 끝 칸은 1
  as_of date PRIMARY KEY, share float8[] NOT NULL CHECK (cardinality(share) = 79 AND share[1] > 0 AND share[79] = 1),
  rows int NOT NULL, days int NOT NULL, at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE move_fit (                  -- 그날 쓰는 계수. day 앞의 자료로만 잰다
  symbol text NOT NULL, day date NOT NULL, as_of date NOT NULL CHECK (as_of < day), index_code text NOT NULL CHECK (index_code IN ('KOSPI','KOSDAQ')),
  grp text, market float8 NOT NULL, betas jsonb NOT NULL DEFAULT '{}',       -- 시장 민감도, {확인된 요소: 계수}
  sector_code text, sector float8, sector_market float8, sector_betas jsonb, -- 업종 민감도, 업종 지수가 시장과 요소를 따라가는 정도
  sd float8 NOT NULL CHECK (sd > 0), n int NOT NULL, PRIMARY KEY (symbol, day), -- sd: 최근 60일의 하루 고유 변동
  CHECK (num_nonnulls(sector, sector_market, sector_betas) IN (0, 3))
);
CREATE TABLE move_minute (               -- 1분마다 나눈 값. 화면의 하루 선과 문턱 맞추기에 쓰고 넉 달 뒤 지운다
  symbol text NOT NULL, at timestamptz NOT NULL, price numeric NOT NULL, total float8 NOT NULL,
  index_move float8, sector_move float8, market float8, sector float8, factors jsonb NOT NULL DEFAULT '{}', factor_sum float8,
  rest float8, z float8, why text,       -- why: 나누지 못한 까닭. 0으로 채우지 않는다
  PRIMARY KEY (symbol, at),
  CHECK ((why IS NULL) = (rest IS NOT NULL)), CHECK (rest IS NULL OR num_nonnulls(market, sector, factor_sum) = 3),
  CHECK (rest IS NULL OR abs(total - market - sector - factor_sum - rest) < 1e-9)
);
CREATE INDEX ON move_minute (at);

CREATE TABLE move (                      -- 설명되지 않는 몫이 문턱을 넘은 순간
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  symbol text NOT NULL, at timestamptz NOT NULL,
  total float8 NOT NULL, market float8 NOT NULL, sector float8 NOT NULL, factors jsonb NOT NULL, factor_sum float8 NOT NULL,
  rest float8 NOT NULL, z float8 NOT NULL, sd float8 NOT NULL, threshold float8 NOT NULL,
  UNIQUE (symbol, at),
  CHECK (abs(total - market - sector - factor_sum - rest) < 1e-9),           -- 나눈 몫을 더하면 실제 움직임이 된다
  CHECK (abs(z) >= threshold AND abs(rest) > sd)
);
CREATE INDEX ON move (at DESC);
CREATE TABLE move_fact (                 -- 이유를 찾을 때 실제로 본 자료. AI가 댈 수 있는 근거는 여기 있는 것뿐이다
  move_id bigint NOT NULL REFERENCES move, no int NOT NULL CHECK (no > 0),
  kind text NOT NULL CHECK (kind IN ('공시','뉴스','업종','종목','요소','과거','수급')),
  ref text NOT NULL, symbol text, text text NOT NULL CHECK (length(text) BETWEEN 1 AND 400), url text, place text NOT NULL,
  known_at timestamptz NOT NULL,         -- 세상에 알려진 시각. 공시는 우리가 받은 시각이라 1분 남짓 늦다
  before boolean NOT NULL,               -- 움직임보다 먼저 알려졌나
  body jsonb NOT NULL DEFAULT '{}', at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (move_id, no), UNIQUE (move_id, kind, ref),
  CHECK (kind <> '공시' OR url LIKE 'https://dart.fss.or.kr/%')
);
CREATE TABLE explanation (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, move_id bigint NOT NULL REFERENCES move, run_id bigint REFERENCES agent_run,
  verdict text NOT NULL CHECK (verdict IN ('찾음','짐작','못 찾음','버림','한도','실패')),   -- 뒤의 셋은 보여줄 답이 없다
  unknown text NOT NULL DEFAULT '', missing text[] NOT NULL DEFAULT '{}',      -- 자료에 없어서 모르는 것, 받지 못한 자료
  at timestamptz NOT NULL DEFAULT now(), CHECK (run_id IS NOT NULL OR verdict IN ('한도','실패'))
);
CREATE INDEX ON explanation (move_id, id DESC);
CREATE TABLE claim (                     -- 설명의 문장 하나. 근거가 없으면 저장되지 않는다
  explanation_id bigint NOT NULL REFERENCES explanation, seq int NOT NULL, text text NOT NULL CHECK (length(text) BETWEEN 1 AND 200),
  role text NOT NULL CHECK (role IN ('이유','뒤에 나온 보도','배경')),
  nos int[] NOT NULL CHECK (cardinality(nos) >= 1), quote text NOT NULL DEFAULT '' CHECK (length(quote) <= 300),
  PRIMARY KEY (explanation_id, seq)
);

CREATE FUNCTION move_fact_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.before AND NEW.known_at > (SELECT at FROM move WHERE id = NEW.move_id) + (CASE WHEN NEW.kind = '공시' THEN interval '90 seconds' ELSE interval '0' END) THEN
    RAISE EXCEPTION '움직임보다 늦게 알려진 자료를 먼저 알려졌다고 적을 수 없습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT ON move_fact FOR EACH ROW EXECUTE FUNCTION move_fact_guard();

CREATE FUNCTION claim_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v text; m bigint; found int; late int; proof int;
BEGIN
  SELECT verdict, move_id INTO v, m FROM explanation WHERE id = NEW.explanation_id;
  IF v IN ('버림','한도','실패') THEN RAISE EXCEPTION '답이 없는 설명에 문장을 적을 수 없습니다'; END IF;
  IF v = '못 찾음' AND NEW.role <> '배경' THEN RAISE EXCEPTION '이유를 못 찾았다고 해 놓고 이유를 적을 수 없습니다'; END IF;
  SELECT count(*), count(*) FILTER (WHERE NOT before), count(*) FILTER (WHERE kind IN ('공시','뉴스','종목'))
    INTO found, late, proof FROM move_fact WHERE move_id = m AND no = ANY(NEW.nos);
  IF found <> (SELECT count(DISTINCT n) FROM unnest(NEW.nos) n) THEN RAISE EXCEPTION '보여준 적 없는 자료를 근거로 댔습니다'; END IF;
  IF NEW.role = '이유' AND (late > 0 OR proof = 0) THEN RAISE EXCEPTION '이유는 움직임보다 먼저 알려진 공시, 뉴스, 다른 종목의 움직임에만 붙일 수 있습니다'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT ON claim FOR EACH ROW EXECUTE FUNCTION claim_guard();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['sector_daily','move_shape','move_fit','move','move_fact','explanation','claim'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
