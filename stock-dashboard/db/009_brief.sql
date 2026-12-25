-- 아침 요약과 관심종목. docs/06_개선_방향.md 4.1절. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 요약은 고치지 않는다. 빠진 값이 나중에 나오면 새 판을 더한다. 링크, 자료 기준일, 받은 시각이 없는 줄은 DB가 받지 않는다.

ALTER TABLE agent_run DROP CONSTRAINT agent_run_kind_check;
ALTER TABLE agent_run ADD CONSTRAINT agent_run_kind_check CHECK (kind IN ('추출','이유','노트','질문','검증','요약'));

CREATE TABLE pin (                       -- 관심종목. 화면이 쓸 수 있는 것은 이 표와 quote_watch뿐이다
  symbol text NOT NULL, us boolean NOT NULL, name text NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp(),        -- 나중에 넣은 것이 앞에 온다
  PRIMARY KEY (us, symbol)
);

CREATE TABLE cash_dividend (             -- 예탁원의 현금배당 일정. 기준가를 바꾸지 않아 corp_schedule과 따로 둔다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, symbol text NOT NULL,
  record_date date NOT NULL, ex_date date, pay_date date,
  amount numeric CHECK (amount > 0),     -- 한 주에 주는 돈. 아직 모르면 비어 있다
  payload jsonb NOT NULL, payload_hash text NOT NULL, received_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (symbol, payload_hash)
);
CREATE INDEX ON cash_dividend (symbol, record_date);

CREATE TABLE brief (
  day date NOT NULL, version int NOT NULL CHECK (version > 0), at timestamptz NOT NULL,
  since date NOT NULL CHECK (since < day),                  -- 이날부터 새로 나온 것을 담는다
  meta jsonb NOT NULL, PRIMARY KEY (day, version)           -- 아직 안 나온 값, 뺀 줄의 수
);
CREATE TABLE brief_line (
  day date NOT NULL, version int NOT NULL, no int NOT NULL,
  part text NOT NULL CHECK (part IN ('market','filing','schedule','care','relation')),
  basis text NOT NULL CHECK (basis IN ('fact','est')),      -- 확인된 사실, 통계적 추정. AI의 글은 brief_note에만 있다
  symbol text, us boolean NOT NULL DEFAULT false,
  as_of date NOT NULL, got_at timestamptz NOT NULL,         -- 자료 기준일(공시는 접수일), 우리가 받은 시각
  url text NOT NULL CHECK (url ~ '^(https?://[^ ]+|#/factors/[^ ]+)$'), place text NOT NULL CHECK (place <> ''),
  text text NOT NULL CHECK (text <> ''), body jsonb NOT NULL,
  PRIMARY KEY (day, version, no), FOREIGN KEY (day, version) REFERENCES brief,
  CHECK (basis = 'est' OR url LIKE 'http%')                 -- 우리가 계산한 것만 우리 화면을 근거로 댄다
);
CREATE TABLE brief_note (                -- AI가 줄을 이어 적은 문장. 검사를 지난 것만
  day date NOT NULL, version int NOT NULL, agent_run_id bigint NOT NULL REFERENCES agent_run,
  body jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (day, version), FOREIGN KEY (day, version) REFERENCES brief
);

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['cash_dividend','brief','brief_line','brief_note'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
