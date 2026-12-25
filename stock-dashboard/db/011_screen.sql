-- 조건검색과 자동 검증. 규칙은 docs/06의 4.3절. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.

-- ───────────── 1. 재무 자료 ─────────────
CREATE TABLE fin_report (                -- 정기보고서의 주요 계정. OpenDART는 고친 뒤의 값만 주므로, 받을 때마다 달라진 것을 새 행으로 남긴다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  symbol text NOT NULL, corp_code text NOT NULL, year int NOT NULL, code text NOT NULL CHECK (code IN ('11013','11012','11014','11011')),
  fs text NOT NULL CHECK (fs IN ('CFS','OFS')),                        -- 연결, 별도. 연결이 있으면 연결만 둔다
  rcept_no text NOT NULL, rcept_dt date NOT NULL,
  sales numeric, sales_was numeric, op numeric, op_was numeric, net numeric, net_was numeric,   -- 사업연도 처음부터의 누적과 전년 같은 기간
  assets numeric, debt numeric, equity numeric,
  payload_hash text NOT NULL, received_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (symbol, year, code, rcept_no, payload_hash)
);
CREATE INDEX ON fin_report (rcept_no);

-- ───────────── 2. 조건을 재는 자료 묶음 ─────────────
CREATE TABLE screen_set (                -- 밤마다 새로 만든다. 원본에서 다시 만들 수 있으므로 최근 둘만 둔다
  as_of date PRIMARY KEY, info jsonb NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE screen_part (
  as_of date NOT NULL REFERENCES screen_set ON DELETE CASCADE, part text NOT NULL, body bytea NOT NULL, PRIMARY KEY (as_of, part)
);
ALTER TABLE screen_part ALTER COLUMN body SET STORAGE EXTERNAL;        -- 눌러 담는 데 드는 시간이 아낀 자리보다 아깝다

-- ───────────── 3. 시험한 조건과 저장한 조건 ─────────────
CREATE TABLE screen_test (               -- 과거 성적을 본 조건 전부. 줄어들지 않는다
  hash text PRIMARY KEY, conds jsonb NOT NULL, as_of date NOT NULL,
  h int, n int NOT NULL, b float8, se float8, p float8,                -- 그때의 가장 뚜렷한 기간과 결과
  at timestamptz NOT NULL DEFAULT clock_timestamp(), CHECK (num_nonnulls(h, b, se, p) IN (0, 4))
);
CREATE TABLE screen_saved (              -- 가린 기간은 여기에 행이 생길 때 한 번만 열린다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  hash text NOT NULL UNIQUE REFERENCES screen_test, name text NOT NULL CHECK (length(name) BETWEEN 1 AND 40), conds jsonb NOT NULL,
  as_of date NOT NULL, seal_from date NOT NULL CHECK (seal_from <= as_of),
  tests int NOT NULL CHECK (tests > 0), seq int NOT NULL CHECK (seq > 0 AND seq <= tests),       -- 그때까지 시험한 조건의 수, 몇 번째로 연 것인지
  h int NOT NULL CHECK (h IN (1, 5, 20)),                                                        -- 열기 전에 정해진 기간
  n int NOT NULL, b float8, p float8, seal_n int NOT NULL, seal_b float8, seal_p float8,
  verdict text NOT NULL GENERATED ALWAYS AS (CASE
    WHEN n < 30 OR seal_n < 30 OR num_nonnulls(b, p, seal_b, seal_p) < 4 THEN '표본 부족'
    WHEN p < 0.05 / (3 * tests) AND seal_p < 0.05 / seq AND sign(b) = sign(seal_b) THEN '확인' ELSE '미확인' END) STORED,
  body jsonb NOT NULL,                                                                           -- 저장한 순간의 두 기간 성적 전체
  hidden boolean NOT NULL DEFAULT false, at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE screen_hit (                -- 저장한 뒤 날마다 걸린 종목. 그날 적은 것으로만 채점한다
  saved_id bigint NOT NULL REFERENCES screen_saved, trade_date date NOT NULL, symbols text[] NOT NULL,
  at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (saved_id, trade_date)
);

CREATE FUNCTION screen_saved_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.tests <> (SELECT count(*) FROM screen_test) OR NEW.seq <> (SELECT count(*) + 1 FROM screen_saved) THEN
      RAISE EXCEPTION '시험한 조건의 수가 맞지 않습니다';
    END IF;
  ELSIF (to_jsonb(NEW) - '{name,hidden,verdict}'::text[]) <> (to_jsonb(OLD) - '{name,hidden,verdict}'::text[]) THEN      -- verdict는 이 뒤에 계산된다
    RAISE EXCEPTION '저장한 조건은 이름과 숨김만 바꿀 수 있습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE INSERT OR UPDATE ON screen_saved FOR EACH ROW EXECUTE FUNCTION screen_saved_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON screen_saved FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON screen_saved FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['fin_report','screen_test','screen_hit'] LOOP
    EXECUTE format('CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;
