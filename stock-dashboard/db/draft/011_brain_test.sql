-- 분석엔진 초안의 '막아야 하는 일'이 DB에서 실제로 막히는지 확인한다. stock-dashboard 폴더에서 실행한다.
-- psql -v ON_ERROR_STOP=1 -f db/schema.sql -f db/002_screens.sql -f db/004_observe.sql -f db/008_factors.sql -f db/009_brief.sql -f db/010_moves.sql -f db/draft/011_brain_test.sql
\set QUIET on
CREATE ROLE stockdash_agent;
\ir 011_brain.sql
CREATE FUNCTION pg_temp.must_fail(label text, q text) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  BEGIN EXECUTE q; EXCEPTION WHEN OTHERS THEN RETURN '통과  ' || label || '  [' || left(SQLERRM, 70) || ']'; END;
  RAISE EXCEPTION '실패: 막혀야 하는데 허용됨: %', label;
END $$;
\pset tuples_only on
\pset format unaligned

-- 목록 두 개가 그대로 들어간다
CREATE TEMP TABLE f (id text, area int, area_name text, name text, grade text, source text, cycle text, past text, horizon text, first text, top20 int, note text);
\copy f FROM 'config/factors.csv' CSV HEADER
INSERT INTO factor SELECT id, area, area_name, name, grade, source, cycle, past, horizon, coalesce(first, '') = '1', top20, coalesce(note, '') FROM f;
CREATE TEMP TABLE s (id text, grp text, src_kind text, src text, src_factor text, src_grade text, dst_kind text, dst text, dst_factor text, sign text, channel text, lag text, lasts text, why text, condition text);
\copy s FROM 'config/edges_seed.csv' CSV HEADER
INSERT INTO kb_node (kind, name, factor_id) SELECT DISTINCT kind, name, fid FROM (SELECT src_kind, src, src_factor FROM s UNION SELECT dst_kind, dst, dst_factor FROM s) x(kind, name, fid);
INSERT INTO kb_edge (src, dst, sign, channel, lag, lasts, why, condition, basis, origin)
  SELECT a.id, b.id, sign, channel, lag, lasts, why, condition, '원리', '처음 목록' FROM s JOIN kb_node a ON (a.kind, a.name) = (src_kind, src) JOIN kb_node b ON (b.kind, b.name) = (dst_kind, dst) ORDER BY s.id;
SELECT '통과  영향 항목 ' || (SELECT count(*) FROM factor) || '개, 관계 ' || (SELECT count(*) FROM kb_edge) || '개를 넣음';
SELECT '통과  영향 경로: ' || (WITH RECURSIVE p AS (
    SELECT id, name, ARRAY[id] seen, name AS path FROM kb_node WHERE name = '미국 연방준비제도(Fed) 기준금리'
    UNION ALL SELECT n.id, n.name, seen || n.id, path || ' → ' || n.name FROM p JOIN kb_edge e ON e.src = p.id JOIN kb_node n ON n.id = e.dst WHERE NOT n.id = ANY (seen))
  SELECT path FROM p WHERE name = '주가' AND path LIKE '%할인율%' LIMIT 1);

SELECT pg_temp.must_fail('조건 없는 조건부 관계', $$INSERT INTO kb_edge (src,dst,sign,channel,lag,lasts,why,basis,origin) VALUES (1,2,'?','위험','즉시','일시','설명을 적음','원리','사용자')$$);
SELECT pg_temp.must_fail('처음부터 확인된 관계', $$UPDATE kb_edge SET valid_to = current_date WHERE id = 1; INSERT INTO kb_edge (src,dst,sign,channel,lag,lasts,why,basis,origin,status) SELECT src,dst,'+','위험','즉시','일시','설명을 적음','원리','사용자','확인' FROM kb_edge WHERE id = 1$$);
SELECT e.id AS car FROM kb_edge e JOIN kb_node a ON a.id = e.src JOIN kb_node b ON b.id = e.dst WHERE a.name = '원·달러 환율' AND b.name = '자동차' \gset
SELECT set_config('t.car', :'car', false) \g /dev/null
INSERT INTO factor_run (as_of, first, split, fit_days, tested, passed, info, code_commit) VALUES ('2027-01-29','2020-01-02','2026-01-22',1470,800,1,'{}','시험');
INSERT INTO factor_hypo (id, kind, driver, target, horizon, sign, origin, status) VALUES ('SENS:USDKRW:자동차:0','SENS','USDKRW','자동차',0,1,'SEED','가설'), ('SENS:X:자동차:0','SENS','X','자동차',0,1,'SCAN','후보');
CREATE FUNCTION pg_temp.tested(hypo text, b numeric, later numeric, dir int, ok boolean) RETURNS void LANGUAGE sql AS $$
  INSERT INTO factor_run (as_of, first, split, fit_days, tested, passed, info, code_commit) VALUES ('2027-01-29','2020-01-02','2026-01-22',1470,800,1,'{}','시험');
  INSERT INTO factor_exam (run_id,hypo_id,n,effect,se,sxx,p,q,later,later_n,whole,whole_se,direction,passed) VALUES ((SELECT max(id) FROM factor_run),hypo,1470,b,.1,1,.0001,.02,later,250,b,.1,dir,ok) $$;
SELECT pg_temp.must_fail('처음부터 확인된 가설', $$INSERT INTO factor_hypo (id,kind,driver,target,horizon,origin,status) VALUES ('x','SENS','X','은행',0,'SEED','확인')$$);
SELECT pg_temp.must_fail('시험 없이 확인으로', $$UPDATE factor_hypo SET status = '확인' WHERE id = 'SENS:USDKRW:자동차:0'$$);
SELECT pg_temp.must_fail('뒤 기간에 방향이 바뀐 시험을 통과로 적기', $$SELECT pg_temp.tested('SENS:USDKRW:자동차:0', .4, -.1, 1, true)$$);
SELECT pg_temp.tested('SENS:USDKRW:자동차:0', -.4, -.3, -1, true) \g /dev/null
SELECT pg_temp.must_fail('적어 둔 방향과 반대로 나온 가설을 확인으로', $$UPDATE factor_hypo SET status = '확인' WHERE id = 'SENS:USDKRW:자동차:0'$$);
SELECT pg_temp.must_fail('검증이 확인하지 않은 관계를 확인으로', $$UPDATE kb_edge SET status = '확인', hypo_id = 'SENS:USDKRW:자동차:0' WHERE id = current_setting('t.car')::int$$);
SELECT pg_temp.tested('SENS:USDKRW:자동차:0', .4, .3, 1, true) \g /dev/null
UPDATE factor_hypo SET status = '확인', reason = '통과' WHERE id = 'SENS:USDKRW:자동차:0';
UPDATE kb_edge SET status = '확인', hypo_id = 'SENS:USDKRW:자동차:0' WHERE id = :car;
SELECT '통과  시험을 통과하면 확인으로, 기록 ' || (SELECT count(*) FROM factor_log) || '줄과 ' || (SELECT count(*) FROM kb_edge_log) || '줄';
SELECT pg_temp.tested('SENS:X:자동차:0', .4, .3, 1, true) \g /dev/null
UPDATE factor_hypo SET status = '관찰', found_on = '2027-01-29' WHERE id = 'SENS:X:자동차:0';
SELECT pg_temp.must_fail('나중에 찾은 가설을 새 자료 없이 확인으로', $$UPDATE factor_hypo SET status = '확인' WHERE id = 'SENS:X:자동차:0'$$);
SELECT pg_temp.must_fail('가설의 방향 고치기', $$UPDATE factor_hypo SET sign = -1 WHERE id = 'SENS:USDKRW:자동차:0'$$);
SELECT pg_temp.must_fail('길을 적지 않은 AI 제안', $$INSERT INTO factor_hypo (id,kind,driver,target,horizon,origin,status) VALUES ('y','PAIR','a*b','전체 종목',5,'AI','제안')$$);
INSERT INTO factor_hypo (id,kind,driver,target,horizon,cond,why,origin,status) VALUES ('z','SENS','WTI','항공',0,'KRW_WEAK','연료비와 환율이 함께 오른다','AI','제안');
SELECT pg_temp.must_fail('AI의 제안을 사람 없이 시험에 올리기', $$UPDATE factor_hypo SET status = '가설' WHERE id = 'z'$$);
SELECT pg_temp.must_fail('관계의 방향 고치기', $$UPDATE kb_edge SET sign = '+', why = '다른 설명' WHERE id = 3$$);
SELECT pg_temp.must_fail('떨어진 시험 지우기', $$DELETE FROM factor_exam$$);
WITH n AS (INSERT INTO kb_node (kind, name) VALUES ('변수','새 변수') RETURNING id)
INSERT INTO kb_edge (src,dst,sign,channel,lag,lasts,why,basis,origin,status) SELECT id, 1, '+','위험','즉시','일시','에이전트가 찾은 관계','통계','에이전트','제안' FROM n;
SELECT pg_temp.must_fail('에이전트의 제안을 사람 없이 쓰기', $$UPDATE kb_edge SET status = '가설' WHERE origin = '에이전트'$$);

SELECT pg_temp.must_fail('아직 알려지지 않은 값', $$INSERT INTO factor_obs (factor_id,period,actual,known_at,as_first,source_ref) VALUES ('F01-02','2026-12',2.1,now()+interval '1 day',true,'x')$$);
INSERT INTO factor_obs (factor_id,period,actual,expected,known_at,as_first,source_ref) VALUES ('F01-02','2026-11',2.1,2.4,now(),true,'x');
SELECT '통과  예상과의 차이 ' || surprise FROM factor_obs;
SELECT pg_temp.must_fail('발표된 값 고쳐 쓰기', $$UPDATE factor_obs SET actual = 2.0$$);

INSERT INTO agent_run (kind,tier,prompt_version,reserved_usd) VALUES ('이유','분석','v1',1.5);
SELECT pg_temp.must_fail('하루 비용 한도 넘기', $$INSERT INTO agent_run (kind,tier,prompt_version,reserved_usd) VALUES ('질문','분석','v1',0.6)$$);
UPDATE agent_run SET status = '끝', ended_at = now(), cost_usd = 0.18;
INSERT INTO agent_run (kind,tier,prompt_version,reserved_usd) VALUES ('질문','분석','v1',0.6);
SELECT '통과  실제 비용이 정해지면 남은 한도를 다시 씀';

INSERT INTO event (type,source,certainty,source_ref,title,quote,facts,known_at) VALUES ('공급계약','공시','확정','20270114000123','단일판매ㆍ공급계약체결',null,'{"금액": 412000000000}','2027-01-14 11:21+09');
INSERT INTO event (type,source,certainty,source_ref,title,quote,known_at) VALUES ('공급계약','뉴스','보도','n1','가상종목 A, 4120억 원 공급계약','4120억 원 공급계약','2027-01-14 11:29+09');
SELECT pg_temp.must_fail('기사만 보고 확정이라고 적기', $$INSERT INTO event (type,source,certainty,source_ref,title,known_at) VALUES ('x','뉴스','확정','n2','제목',now())$$);
SELECT pg_temp.must_fail('제목에 없는 말을 따온 것처럼 적기', $$INSERT INTO event (type,source,certainty,source_ref,title,quote,known_at) VALUES ('x','뉴스','보도','n3','가상종목 A 신제품','사상 최대 실적',now())$$);

SELECT pg_temp.must_fail('더해도 실제 움직임이 안 되는 분해', $$INSERT INTO move (symbol,at,total,market,sector,factors,factor_sum,rest,z,sd,threshold) VALUES ('A',now(),.0612,.008,.009,'{}',0,.03,3.8,.02,3.5)$$);
INSERT INTO move (symbol,at,total,market,sector,factors,factor_sum,rest,z,sd,threshold) VALUES ('A','2027-01-14 11:24+09',.0612,.008,.009,'{}',0,.0442,3.8,.02,3.5);
INSERT INTO move_fact (move_id,no,kind,ref,symbol,text,url,place,known_at,before) VALUES ((SELECT id FROM move),1,'공시','20270114000123','A','단일판매ㆍ공급계약체결','https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20270114000123','전자공시','2027-01-14 11:21+09',true), ((SELECT id FROM move),2,'뉴스','n1','A','가상종목 A, 공급계약',null,'가상통신','2027-01-14 11:29+09',false);
INSERT INTO explanation (move_id,run_id,verdict) SELECT m.id, 1, v FROM move m, unnest(ARRAY['찾음','못 찾음']) WITH ORDINALITY x(v, o) ORDER BY o;
INSERT INTO claim (explanation_id,seq,text,role,nos) VALUES (1,1,'공급계약을 공시했어요','이유','{1}'), (1,2,'5분 뒤 같은 내용이 보도됐어요','뒤에 나온 보도','{2}');
SELECT pg_temp.must_fail('근거 없는 문장', $$INSERT INTO claim (explanation_id,seq,text,role,nos) VALUES (1,3,'큰손이 샀어요','이유','{}')$$);
SELECT pg_temp.must_fail('보여준 적 없는 근거', $$INSERT INTO claim (explanation_id,seq,text,role,nos) VALUES (1,3,'큰손이 샀어요','이유','{7}')$$);
SELECT pg_temp.must_fail('움직임보다 늦은 기사를 이유로', $$INSERT INTO claim (explanation_id,seq,text,role,nos) VALUES (1,3,'보도가 나왔어요','이유','{2}')$$);
SELECT pg_temp.must_fail('못 찾았는데 이유 적기', $$INSERT INTO claim (explanation_id,seq,text,role,nos) VALUES (2,1,'계약 때문이에요','이유','{1}')$$);
SELECT pg_temp.must_fail('틀릴 조건 없는 내 생각', $$INSERT INTO thesis (symbol,why,wrong_if) VALUES ('A','좋아 보여서','')$$);

INSERT INTO strategy_version VALUES ('v1.2','{}','h1');
INSERT INTO model_artifact VALUES ('m1','v1.2','2024-01-02','2026-11-30','2027-01-04','2027-06-30','d','c',7,'f','s','{}','{}');
INSERT INTO prediction(trade_date,version,symbol,model_id,prob,base_prob,exp_net,rank,entry_cap,is_candidate,input_hash) VALUES ('2027-01-14','v1.2','A','m1',.49,.43,.0062,1,40200,true,'x');
SELECT pg_temp.must_fail('잠그지 않은 예측을 장중에 갱신', $$INSERT INTO intraday_forecast VALUES ('2027-01-14','v1.2','A',now(),'계산',.0599,.928,.892,.488,.002,.063,.123)$$);
INSERT INTO prediction_digest (trade_date,version,row_count,digest) VALUES ('2027-01-14','v1.2',1,'d');
INSERT INTO intraday_forecast VALUES ('2027-01-14','v1.2','A',now(),'계산',.0599,.928,.892,.488,.002,.063,.123);
SELECT pg_temp.must_fail('장중 확률 고치기', $$UPDATE intraday_forecast SET prob_open = .9$$);
SELECT '통과  아침 예측은 그대로 ' || prob FROM prediction;

GRANT EXECUTE ON FUNCTION pg_temp.must_fail TO PUBLIC;
SET ROLE stockdash_agent;
SELECT '통과  에이전트가 사건을 읽음 ' || count(*) FROM event;
SELECT pg_temp.must_fail('에이전트가 잔고 읽기', $$SELECT * FROM account_now$$);
SELECT pg_temp.must_fail('에이전트가 주문 읽기', $$SELECT * FROM order_intent$$);
SELECT pg_temp.must_fail('에이전트가 주문 넣기', $$INSERT INTO order_intent(trade_date,version,symbol,side,approval_id,qty,limit_price) VALUES ('2027-01-14','v1.2','A','BUY',1,24,40050)$$);
SELECT pg_temp.must_fail('에이전트가 관계 바꾸기', $$UPDATE kb_edge SET status = '확인'$$);
RESET ROLE;
