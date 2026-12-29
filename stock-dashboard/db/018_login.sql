-- 로그인과 푸시 알림. docs/14. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 여기에는 되돌려 쓸 수 있는 비밀을 두지 않는다. 패스키는 공개키만, 로그인 표시와 등록 코드는 해시만, 알림을 보내는 개인키는 서버의 파일에만 있다.

CREATE TABLE passkey (                   -- 등록한 패스키. 휴대폰을 잃어버리면 PC에서 지운다
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, credential bytea NOT NULL UNIQUE, public_key bytea NOT NULL,
  sign_count bigint NOT NULL CHECK (sign_count >= 0), host text NOT NULL,                        -- 패스키는 만든 주소에서만 쓸 수 있다
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 30), at timestamptz NOT NULL DEFAULT now(), used_at timestamptz
);
CREATE TABLE login_session (             -- 로그인한 브라우저
  token bytea PRIMARY KEY CHECK (octet_length(token) = 32),                                      -- 쿠키에 준 값의 SHA-256
  passkey_id bigint NOT NULL REFERENCES passkey ON DELETE CASCADE, at timestamptz NOT NULL DEFAULT now(), seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE login_code (                -- PC에서 만든 1회용 등록 코드. 한 줄뿐이라 새로 만들면 앞의 것은 못 쓴다
  one boolean PRIMARY KEY DEFAULT true CHECK (one), code bytea NOT NULL CHECK (octet_length(code) = 32),
  at timestamptz NOT NULL DEFAULT now(), tries int NOT NULL DEFAULT 0 CHECK (tries BETWEEN 0 AND 5)
);

CREATE TABLE push_sub (                  -- 알림을 받는 브라우저
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, endpoint text NOT NULL UNIQUE CHECK (endpoint LIKE 'https://%' AND length(endpoint) < 1000),
  p256dh bytea NOT NULL CHECK (octet_length(p256dh) = 65), auth bytea NOT NULL CHECK (octet_length(auth) = 16),
  passkey_id bigint REFERENCES passkey ON DELETE CASCADE,                                        -- PC에서 바로 연 화면이면 비어 있다
  at timestamptz NOT NULL DEFAULT now(), test_at timestamptz,                                    -- test_at: 시험 발송을 누른 때
  fails int NOT NULL DEFAULT 0, error text, wait_until timestamptz                               -- 잇달아 실패하면 쉬었다 보낸다
);
CREATE TABLE push_kind (                 -- 브라우저마다 고른 알림. upto까지의 기록은 이미 알렸거나 켜기 전의 것이다
  sub_id bigint NOT NULL REFERENCES push_sub ON DELETE CASCADE,
  kind text NOT NULL CHECK (kind IN ('brief','filing','move','spot','surge','check','halt','login','test')),
  upto timestamptz NOT NULL DEFAULT now(), sent_at timestamptz, PRIMARY KEY (sub_id, kind)
);
