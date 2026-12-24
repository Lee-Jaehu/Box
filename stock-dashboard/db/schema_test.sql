-- 설계서의 '막아야 하는 일'이 DB에서 실제로 막히는지 확인한다. 실행: psql -v ON_ERROR_STOP=1 -f schema.sql -f schema_test.sql
BEGIN;
CREATE FUNCTION pg_temp.must_fail(label text, q text) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  BEGIN EXECUTE q; EXCEPTION WHEN OTHERS THEN RETURN '통과  ' || label || '  [' || left(SQLERRM, 70) || ']'; END;
  RAISE EXCEPTION '실패: 막혀야 하는데 허용됨: %', label;
END $$;

INSERT INTO strategy_version VALUES ('v1.2','{}','h1');
INSERT INTO model_artifact VALUES ('v1.2-2027H1','v1.2','2024-01-02','2026-11-30','2027-01-04','2027-06-30','d','c',7,'f','s','{}','{}');
INSERT INTO prediction(trade_date,version,symbol,model_id,prob,base_prob,exp_net,rank,entry_cap,is_candidate,input_hash)
  VALUES ('2027-01-14','v1.2','A','v1.2-2027H1',.48,.43,.0117,1,40200,true,'x');
INSERT INTO approval(trade_date,version,symbol,side,max_qty,price_bound,kind,granted_by,expires_at)
  VALUES ('2027-01-14','v1.2','A','BUY',24,40200,'NOW','me','2027-01-14 09:20+09');
INSERT INTO order_intent(trade_date,version,symbol,side,approval_id,qty,limit_price) VALUES ('2027-01-14','v1.2','A','BUY',1,24,40050);

SELECT pg_temp.must_fail('저장한 예측 수정', $$UPDATE prediction SET prob=.9$$);
SELECT pg_temp.must_fail('저장한 예측 삭제', $$DELETE FROM prediction$$);
SELECT pg_temp.must_fail('실험 기록 비우기', $$TRUNCATE trial_log CASCADE$$);
SELECT pg_temp.must_fail('PC·휴대폰 이중 승인', $$INSERT INTO approval(trade_date,version,symbol,side,max_qty,price_bound,kind,granted_by,expires_at) VALUES ('2027-01-14','v1.2','A','BUY',24,40200,'NOW','me',now())$$);
SELECT pg_temp.must_fail('같은 종목에 열린 주문 두 개', $$INSERT INTO order_intent(trade_date,version,symbol,side,attempt_no,approval_id,qty,limit_price) VALUES ('2027-01-14','v1.2','A','BUY',2,1,6,40050)$$);
SELECT pg_temp.must_fail('보내지 않고 체결로 건너뛰기', $$UPDATE order_intent SET status='FILLED', filled_qty=24$$);
SELECT pg_temp.must_fail('주문 내용 바꾸기', $$UPDATE order_intent SET qty=30$$);
SELECT pg_temp.must_fail('시스템이 스스로 자동 단계로 승급', $$INSERT INTO stage_history(version,stage,reason,evidence,decided_by) VALUES ('v1.2','AUTO','x','{}','SYSTEM')$$);
SELECT pg_temp.must_fail('접수일 당일에 공시 사용', $$INSERT INTO disclosure VALUES ('1','A','c','r','2027-01-13','2027-01-13')$$);

-- 설계서 3절의 사례: 24주 주문, 10주 체결, 끊김, REST로 18주 확인, 6주 취소
UPDATE order_intent SET status='SENT', sent_at=now();
DO $$ BEGIN  -- 주문 프로그램이 전송 전에 쓰는 조건부 갱신. 이미 보냈으면 0행이라 전송하지 않는다
  UPDATE order_intent SET status='SENT' WHERE id=1 AND status='SAVED';
  IF FOUND THEN RAISE EXCEPTION '실패: 같은 의도를 두 번 보낼 수 있음'; END IF;
END $$;
SELECT '통과  이미 보낸 의도 다시 보내기  [조건부 갱신 0행]';
UPDATE order_intent SET status='ACCEPTED', broker_org='06010', broker_order_no='0000012345';
UPDATE order_intent SET status='PARTIAL', filled_qty=10; INSERT INTO fill(intent_id,cum_qty_after,qty,amount) VALUES (1,10,10,400500);
UPDATE order_intent SET filled_qty=18;                   INSERT INTO fill(intent_id,cum_qty_after,qty,amount) VALUES (1,18,8,320400);
SELECT pg_temp.must_fail('늦게 온 통보를 또 더하기', $$INSERT INTO fill(intent_id,cum_qty_after,qty,amount) VALUES (1,18,8,320400)$$);
SELECT pg_temp.must_fail('누적 체결 줄이기', $$UPDATE order_intent SET filled_qty=10$$);
UPDATE order_intent SET status='CANCELING';
SELECT pg_temp.must_fail('수량이 안 맞는데 종료', $$UPDATE order_intent SET status='CANCELED', canceled_qty=5$$);
UPDATE order_intent SET status='CANCELED', canceled_qty=6;
-- 끝난 뒤에는 새 시도 번호로만 다시 주문할 수 있다
SELECT pg_temp.must_fail('같은 시도 번호 재사용', $$INSERT INTO order_intent(trade_date,version,symbol,side,approval_id,qty,limit_price) VALUES ('2027-01-14','v1.2','A','BUY',1,6,40050)$$);
INSERT INTO order_intent(trade_date,version,symbol,side,attempt_no,approval_id,qty,limit_price) VALUES ('2027-01-14','v1.2','A','BUY',2,1,6,40050);
DO $$ BEGIN
  IF (SELECT (sum(qty), sum(amount)) IS DISTINCT FROM (18::bigint, 720900::numeric) FROM fill) THEN RAISE EXCEPTION '실패: 체결 합계'; END IF;
END $$;
SELECT '통과  체결 합계 18주, 720,900원';
INSERT INTO recon_result(item,mine,broker) VALUES ('A',10,18),('A',18,18),('CASH',1,NULL);
DO $$ BEGIN
  IF (SELECT array_agg(ok ORDER BY id) FROM recon_result) IS DISTINCT FROM ARRAY[false,true,false] THEN RAISE EXCEPTION '실패: 대조 판정'; END IF;
END $$;
SELECT '통과  대조: 불일치와 값 없음은 모두 실패로 판정';
ROLLBACK;
