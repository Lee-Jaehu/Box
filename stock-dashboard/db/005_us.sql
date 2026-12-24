-- 미국 주식(미니스탁 등) 잔고 기록. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 이 표만 더해진다.
-- 국내 총평가금액, 수익률, 예측, 주문 한도와 섞지 않으려고 따로 둔다. 계좌번호는 넣지 않는다.

CREATE TABLE us_daily (
  day       date PRIMARY KEY,          -- 뉴욕 날짜. 주말에는 금요일 줄을 고친다. 가장 마지막 줄이 지금 값이다
  at        timestamptz NOT NULL,
  value_krw bigint NOT NULL,           -- 평가금액 (증권사가 준 그날 환율)
  cost_krw  bigint,                    -- 산 금액. 원화로 산 금액을 하나라도 모르면 비운다
  body      jsonb NOT NULL
);
