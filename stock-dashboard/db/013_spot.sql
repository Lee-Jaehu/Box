-- 장중 감지. 규칙은 docs/08. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.

CREATE TABLE spot_day (                  -- 하루의 대상 종목과 개장 전에 정해지는 기준값
  day date PRIMARY KEY, as_of date NOT NULL CHECK (as_of < day),                                 -- as_of: 기준값을 계산한 마지막 종가의 날
  live boolean NOT NULL,                 -- 장중에 본 날. 지난 분봉으로 되돌린 날은 거짓이고 판정에 쓰지 않는다
  open_at timestamptz NOT NULL, close_at timestamptz NOT NULL CHECK (close_at > open_at),
  symbols text[] NOT NULL, names text[] NOT NULL CHECK (cardinality(names) = cardinality(symbols)),
  basis bytea NOT NULL CHECK (octet_length(basis) = 16 * cardinality(symbols)),                  -- float32 [거래대금 평균, 변동성, 20일 고점 ÷ 종가, 코스닥] × 종목
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CONSTRAINT live_means_live CHECK (live = (at < close_at))
);
CREATE TABLE spot_bar (                  -- 5분마다의 가격과 그때까지의 거래대금. 채점은 이것으로만 한다
  day date NOT NULL REFERENCES spot_day, slot int NOT NULL CHECK (slot >= 0), at timestamptz NOT NULL, got int NOT NULL,
  body bytea NOT NULL,                   -- float32 [가격, 거래대금] × 종목. 받지 못한 종목은 NaN
  PRIMARY KEY (day, slot)
);
CREATE TABLE spot_hit (                  -- 감지한 순간. 한 종목은 조건마다 하루에 한 번
  day date NOT NULL REFERENCES spot_day, rule text NOT NULL, symbol text NOT NULL, at timestamptz NOT NULL,
  price float8 NOT NULL CHECK (price > 0), base float8 NOT NULL CHECK (base > 0), detail jsonb NOT NULL,
  made timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY (day, rule, symbol)
);
CREATE TABLE spot_done (                 -- 마감하고 채점한 날. 이 행이 생기면 그날에는 더 적을 수 없다
  day date PRIMARY KEY REFERENCES spot_day, bars int NOT NULL, want int NOT NULL CHECK (bars <= want), hits int NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE spot_score (                -- 감지한 뒤 첫 5분 시세에 사서 그날 종가에 팔았을 때
  day date NOT NULL, rule text NOT NULL, symbol text NOT NULL, state text NOT NULL,
  entry_at timestamptz, entry float8, r float8, usual float8,                                    -- usual: 같은 때 산 전 종목 평균
  high float8, low float8, lead int, up_usual float8, down_usual float8,                         -- lead: 산 값보다 5% 오르기까지의 분
  PRIMARY KEY (day, rule, symbol), FOREIGN KEY (day, rule, symbol) REFERENCES spot_hit,
  CHECK ((state = '채점') = (r IS NOT NULL)), CHECK (r IS NULL OR num_nonnulls(entry_at, entry, usual, high, low, up_usual, down_usual) = 7)
);
CREATE TABLE spot_look (                 -- 장중에 본 날이 20거래일 쌓일 때마다 한 번 하는 판정
  rule text NOT NULL, look int NOT NULL CHECK (look > 0), until date NOT NULL REFERENCES spot_done, days int NOT NULL, n int NOT NULL,
  edge float8, se float8, p float8, level float8 NOT NULL, recent float8, passed boolean NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (rule, look)
);

CREATE FUNCTION spot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d spot_day;
BEGIN
  SELECT * INTO d FROM spot_day WHERE day = NEW.day;
  IF EXISTS (SELECT 1 FROM spot_done WHERE day = NEW.day) THEN RAISE EXCEPTION '채점한 날에는 더 적을 수 없습니다'; END IF;
  IF NEW.at < d.open_at THEN RAISE EXCEPTION '장이 열리기 전의 시각입니다'; END IF;
  IF TG_TABLE_NAME = 'spot_hit' THEN
    IF NEW.at >= d.close_at THEN RAISE EXCEPTION '장이 끝난 뒤의 시각입니다'; END IF;
    -- 결과를 보고 지난 시각의 감지를 끼워 넣지 못하게 한다
    IF d.live AND (NEW.made < NEW.at OR NEW.made > NEW.at + interval '2 minutes') THEN RAISE EXCEPTION '장중 감지는 그때 적어야 합니다'; END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT ON spot_bar FOR EACH ROW EXECUTE FUNCTION spot_guard();
CREATE TRIGGER guard BEFORE INSERT ON spot_hit FOR EACH ROW EXECUTE FUNCTION spot_guard();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['spot_day','spot_bar','spot_hit','spot_done','spot_score','spot_look'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
