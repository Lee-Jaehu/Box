-- 보유한 미국 주식의 일봉. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 이 표만 더해진다.
-- 액면분할이 있으면 과거 가격까지 모두 바뀌므로 하루씩 쌓지 않고 종목마다 통째로 바꾼다. 화면에만 쓴다.

CREATE TABLE us_bars (
  symbol text PRIMARY KEY,
  market text NOT NULL,                -- 찾은 거래소: NAS 나스닥, NYS 뉴욕, AMS 아멕스
  at     timestamptz NOT NULL,         -- 받은 시각. 이때 장이 열려 있었으면 마지막 줄은 지금 값이다
  bars   jsonb NOT NULL                -- [[뉴욕 날짜, 시가, 고가, 저가, 종가, 거래량], ...] 오래된 날부터, 달러
);
