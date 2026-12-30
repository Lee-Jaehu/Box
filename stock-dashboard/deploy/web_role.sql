-- 화면(stockdash-web.service)이 쓰는 DB 계정. 읽기 말고는 관심종목, '지금 보는 종목' 표시, 조건 검색의 기록, 모의투자와 시뮬레이션의 요청, 실계좌 주문의 승인, 로그인과 알림 받을 곳만 쓸 수 있다.
-- README의 설치 순서에서 한 번 실행한다: sudo -u stockdash psql stockdash -f deploy/web_role.sql
-- 계정 자체는 먼저 만들어야 한다: sudo -u postgres createuser stockdash_web
-- 새 버전에서 init-db로 표가 더해져도 읽을 수 있게 앞으로 만들 표의 권한도 정해 둔다.
GRANT USAGE ON SCHEMA public TO stockdash_web;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO stockdash_web;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO stockdash_web;
GRANT INSERT, UPDATE, DELETE ON pin TO stockdash_web;
GRANT INSERT, UPDATE ON quote_watch TO stockdash_web;
-- 시험한 조건은 더하기만 한다. 저장한 조건은 이름과 숨김만 바꾼다(표의 트리거도 같은 것을 막는다)
GRANT INSERT ON screen_test, screen_saved TO stockdash_web;
GRANT UPDATE (name, hidden) ON screen_saved TO stockdash_web;
-- 모의투자는 요청 한 줄을 넣기만 한다. 주문 표에는 손댈 수 없고, 요청을 처리한 결과는 주문과 감시 프로그램만 적는다
GRANT INSERT (kind, body, note) ON paper_ask TO stockdash_web;
-- 실계좌 주문 승인은 넣고 거둘 수만 있다. 연습 표시(practice)를 풀거나 주문 직전의 확인 결과를 적을 수 없다
GRANT INSERT (trade_date, version, symbol, side, max_qty, price_bound, kind, granted_by, granted_at, expires_at, seen), UPDATE (revoked_at) ON approval TO stockdash_web;
GRANT USAGE ON SEQUENCE approval_id_seq TO stockdash_web;
-- 시뮬레이션도 요청 한 줄만 넣는다. 실험의 등록과 결과는 실험 프로그램만 적는다
GRANT INSERT (kind, body) ON sim_ask TO stockdash_web;
-- 로그인. 패스키의 공개키와 등록한 주소는 고칠 수 없다. 저장된 것은 공개키와 해시뿐이라 읽어도 로그인할 수 없다
GRANT INSERT, DELETE, UPDATE (sign_count, used_at) ON passkey TO stockdash_web;
GRANT INSERT, DELETE, UPDATE (seen_at) ON login_session TO stockdash_web;
GRANT INSERT, UPDATE, DELETE ON login_code TO stockdash_web;
-- 알림 받을 곳. 보내는 일과 개인키는 stockdash-push만 가진다
GRANT INSERT, UPDATE, DELETE ON push_sub, push_kind TO stockdash_web;
