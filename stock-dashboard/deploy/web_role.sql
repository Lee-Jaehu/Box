-- 화면(stockdash-web.service)이 쓰는 DB 계정. 읽기와 관심종목, '지금 보는 종목' 표시만 할 수 있다.
-- README의 설치 순서에서 한 번 실행한다: sudo -u stockdash psql stockdash -f deploy/web_role.sql
-- 계정 자체는 먼저 만들어야 한다: sudo -u postgres createuser stockdash_web
-- 새 버전에서 init-db로 표가 더해져도 읽을 수 있게 앞으로 만들 표의 권한도 정해 둔다.
GRANT USAGE ON SCHEMA public TO stockdash_web;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO stockdash_web;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO stockdash_web;
GRANT INSERT, UPDATE, DELETE ON pin TO stockdash_web;
GRANT INSERT, UPDATE ON quote_watch TO stockdash_web;
