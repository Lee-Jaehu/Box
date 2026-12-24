-- 2단계 화면(S1, S4, S7)용 표. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 이 표만 더해진다.
-- 여기 있는 표는 '지금 값' 또는 다시 계산할 수 있는 값이라 고칠 수 있다. 원본 표와 섞지 않는다.

CREATE TABLE app_meta (key text PRIMARY KEY, value text NOT NULL);  -- demo_now: 예시 자료 DB의 고정 시각

CREATE TABLE account_now (              -- 증권사 잔고의 마지막 값. 계좌번호는 넣지 않는다
  id   smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  at   timestamptz NOT NULL,
  body jsonb NOT NULL
);

CREATE TABLE account_daily (            -- 거래일마다 마감 뒤의 잔고 한 줄
  trade_date date PRIMARY KEY,
  total      bigint NOT NULL,           -- 총평가금액
  stock      bigint NOT NULL,           -- 주식 평가금액
  cash       bigint NOT NULL,           -- 이틀 뒤 결제까지 끝났을 때의 현금
  buy_amt    bigint NOT NULL, sell_amt bigint NOT NULL, cost_amt bigint NOT NULL,
  body       jsonb NOT NULL,
  at         timestamptz NOT NULL
);

CREATE TABLE quote_now (                -- 보유 종목과 화면에서 보는 종목의 현재가
  symbol text PRIMARY KEY, trade_date date NOT NULL, at timestamptz NOT NULL,
  price numeric NOT NULL, base numeric NOT NULL CHECK (base > 0),   -- base: 오늘의 기준가. 권리락일에는 어제 종가와 다르다
  open numeric, high numeric, low numeric, volume bigint NOT NULL, value bigint
);

CREATE TABLE quote_watch (              -- 화면이 보고 있는 종목. 웹 서버가 적고 수집 프로그램이 읽는다
  symbol text PRIMARY KEY, touched_at timestamptz NOT NULL
);

CREATE TABLE breadth_daily (            -- 예측 대상 종목 가운데 20일 평균 위, 10% 넘게 오르고 내린 수
  trade_date date PRIMARY KEY, universe int NOT NULL, above20 int NOT NULL,
  surge int NOT NULL, plunge int NOT NULL, at timestamptz NOT NULL DEFAULT now()
);
