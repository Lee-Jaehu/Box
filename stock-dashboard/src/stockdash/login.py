"""패스키 로그인. 인터넷이나 VPN으로 온 요청은 로그인해야 자료를 볼 수 있다. docs/14

- 이 PC에서 바로 연 화면(localhost)은 로그인 없이 열린다. DB와 키가 있는 곳이라 여기를 막아도 지켜지는 것이 없다. STOCKDASH_LOGIN=all이면 여기도 로그인한다.
- 새 기기는 PC에서 만든 1회용 코드가 있어야 등록된다. 비밀번호는 없다.
- 쿠키와 코드는 해시만, 패스키는 공개키만 저장한다. 서명 검사는 webauthn 라이브러리가 한다.
"""

import hashlib
import json
import os
import secrets
import time
from datetime import timedelta

import webauthn
from fastapi import HTTPException, Request, Response
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

IDLE = timedelta(hours=12)             # 마지막으로 본 뒤 이만큼 지나면 다시 로그인한다
LONGEST = timedelta(days=7)            # 계속 쓰고 있어도 이만큼 지나면 다시 로그인한다
CODE = timedelta(minutes=10)
FRESH = timedelta(minutes=5)           # 돈이 움직이는 요청은 이 안에 패스키로 확인한 화면만 할 수 있다
TRIES = 5
LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"      # 헷갈리는 0, 1, I, O를 뺀 32자. 여덟 자면 1조 가지
MOST = 10                              # 등록할 수 있는 패스키
HERE = ("localhost", "127.0.0.1")
USER = b"stockdash"                    # 쓰는 사람이 하나뿐이라 모든 패스키가 같은 이름을 쓴다
OPEN = {("GET", "/api/login"), ("POST", "/api/login"), ("DELETE", "/api/login"), ("POST", "/api/login/ask"),
        ("POST", "/api/login/enroll/ask"), ("POST", "/api/login/enroll")}


def _hash(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


def _name(request: Request) -> str:
    return request.headers.get("host", "").partition(":")[0].lower()


def local(request: Request) -> bool:
    """이 PC의 브라우저가 바로 연 것인가. VPN의 주소 전달은 접속 이름을 localhost로 꾸며 보내도 전달한 표시를 남긴다."""
    passed = any(k == "forwarded" or k.startswith(("x-forwarded-", "x-real-", "tailscale-")) for k in request.headers)
    return _name(request) in HERE and not passed


def needed(request: Request) -> bool:
    return not local(request) or os.environ.get("STOCKDASH_LOGIN", "").strip().lower() == "all"


def _cookie(request: Request) -> str:
    return "stockdash" if local(request) else "__Host-stockdash"


def session(conn, request: Request) -> dict | None:
    """로그인한 브라우저면 그 패스키. 쓰는 동안에는 5분에 한 번 본 시각을 고친다."""
    token = request.cookies.get(_cookie(request))
    if not token:
        return None
    row = conn.execute("SELECT s.token, s.seen_at < now() - interval '5 minutes' AS old, p.id, p.name FROM login_session s JOIN passkey p ON p.id = s.passkey_id "
                       "WHERE s.token = %s AND p.host = %s AND s.seen_at > now() - %s AND s.at > now() - %s", (_hash(token), _name(request), IDLE, LONGEST)).fetchone()
    if row and row["old"]:
        conn.execute("UPDATE login_session SET seen_at = now() WHERE token = %s", (row["token"],))
    return row


def guard(conn, request: Request) -> None:
    """모든 /api/ 요청이 거친다. 새 주소를 더해도 저절로 잠긴다."""
    if (request.method, request.url.path) in OPEN or not needed(request):
        return
    if session(conn, request) is None:
        raise HTTPException(401, "로그인 필요")


def only_here(request: Request) -> None:
    if not local(request):
        raise HTTPException(403, "PC에서 연 화면에서만 가능")


class Challenges:
    """한 번 쓰고 버리는 문제. 화면 프로그램이 하나라 메모리에 둔다. 다시 켜면 로그인을 한 번 더 누르면 된다."""

    def __init__(self, clock=time.monotonic):
        self.made, self.clock = {}, clock

    def new(self, use: str) -> bytes:
        now = self.clock()
        self.made = {k: v for k, v in self.made.items() if v[1] > now}
        while len(self.made) >= 200:
            self.made.pop(next(iter(self.made)))
        key = secrets.token_bytes(32)
        self.made[key] = (use, now + 300)
        return key

    def take(self, use: str, credential: dict) -> bytes:
        """브라우저가 서명한 자료에서 문제를 꺼내, 우리가 낸 것이면 돌려주고 지운다."""
        try:
            key = base64url_to_bytes(json.loads(base64url_to_bytes(credential["response"]["clientDataJSON"]))["challenge"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "로그인 요청 형식 오류") from None
        got = self.made.pop(key, None)
        if got is None or got[0] != use or got[1] <= self.clock():
            raise HTTPException(400, "요청 시간 만료 · 다시 시도")
        return key


def _where(request: Request) -> dict:
    """패스키가 묶이는 주소. 접속 이름은 허용한 것뿐이라(TrustedHost) 여기서는 그대로 쓴다."""
    name = _name(request)
    if name == "127.0.0.1" or name in HERE and not local(request):
        raise HTTPException(400, "localhost 또는 등록한 VPN 주소로 접속 필요")
    return {"expected_rp_id": name, "expected_origin": ("http://" if local(request) else "https://") + request.headers["host"].lower()}


def _open(conn, request: Request, response: Response, passkey: int) -> None:
    conn.execute("DELETE FROM login_session WHERE seen_at <= now() - %s OR at <= now() - %s", (IDLE, LONGEST))
    if old := request.cookies.get(_cookie(request)):       # 다시 확인한 것이면 앞의 로그인을 새것으로 바꾼다
        conn.execute("DELETE FROM login_session WHERE token = %s", (_hash(old),))
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO login_session (token, passkey_id) VALUES (%s, %s)", (_hash(token), passkey))
    response.set_cookie(_cookie(request), token, max_age=int(LONGEST.total_seconds()), path="/", secure=not local(request), httponly=True, samesite="strict")


def confirmed(conn, request: Request) -> dict | None:
    """방금 패스키로 확인한 화면이면 그 패스키와 끝나는 시각. 로그인을 묻지 않는 PC 화면도 여기서는 똑같이 본다."""
    me = session(conn, request)
    return me and conn.execute("SELECT %s::text AS name, at + %s AS until FROM login_session WHERE token = %s AND at > now() - %s", (me["name"], FRESH, me["token"], FRESH)).fetchone()


def look(conn, request: Request) -> dict:
    here, me = local(request), session(conn, request)
    return {"local": here, "need": needed(request), "name": me and me["name"],
            "known": conn.execute("SELECT count(*) AS n FROM passkey WHERE host = %s", (_name(request),)).fetchone()["n"] > 0}


# ───────────── 로그인 ─────────────
def ask(request: Request, box: Challenges) -> dict:
    options = webauthn.generate_authentication_options(rp_id=_where(request)["expected_rp_id"], challenge=box.new("login"), user_verification=UserVerificationRequirement.REQUIRED)
    return json.loads(webauthn.options_to_json(options))


def enter(conn, request: Request, response: Response, box: Challenges, credential: dict) -> None:
    where, challenge = _where(request), box.take("login", credential)
    try:
        key = conn.execute("SELECT * FROM passkey WHERE credential = %s AND host = %s", (base64url_to_bytes(credential["id"]), where["expected_rp_id"])).fetchone()
        if key is None:
            raise HTTPException(401, "등록되지 않았거나 삭제된 패스키")
        done = webauthn.verify_authentication_response(credential=credential, expected_challenge=challenge, credential_public_key=key["public_key"],
                                                       credential_current_sign_count=key["sign_count"], require_user_verification=True, **where)
    except (WebAuthnException, KeyError, TypeError, ValueError):
        raise HTTPException(401, "패스키 확인 실패") from None
    conn.execute("UPDATE passkey SET sign_count = %s, used_at = now() WHERE id = %s", (done.new_sign_count, key["id"]))
    _open(conn, request, response, key["id"])


def leave(conn, request: Request, response: Response) -> None:
    if token := request.cookies.get(_cookie(request)):
        conn.execute("DELETE FROM login_session WHERE token = %s", (_hash(token),))
    response.delete_cookie(_cookie(request), path="/", secure=not local(request), httponly=True, samesite="strict")


# ───────────── 등록 ─────────────
def hosts() -> list[str]:
    return [h.strip().lower() for h in os.environ.get("STOCKDASH_HOSTS", "").split(",") if h.strip()]


def new_code(conn) -> str:
    code = "".join(secrets.choice(LETTERS) for _ in range(8))
    conn.execute("INSERT INTO login_code (code) VALUES (%s) ON CONFLICT (one) DO UPDATE SET code = EXCLUDED.code, at = now(), tries = 0", (_hash(code),))
    return f"{code[:4]}-{code[4:]}"


def _check(conn, code: str, use: bool = False) -> None:
    """맞으면 넘어가고 틀리면 횟수를 센다. 등록을 마칠 때 지운다. 한 문장으로 하므로 여러 곳에서 함께 넣어도 다섯 번을 넘지 못한다."""
    want = _hash("".join(ch for ch in code.upper() if ch.isalnum()))
    live = "at > now() - %s AND tries < %s"
    if use:
        ok = conn.execute(f"DELETE FROM login_code WHERE code = %s AND {live} RETURNING 1", (want, CODE, TRIES)).fetchone()
    else:
        ok = conn.execute(f"SELECT 1 FROM login_code WHERE code = %s AND {live}", (want, CODE, TRIES)).fetchone()
    if ok:
        return
    left = conn.execute(f"UPDATE login_code SET tries = tries + 1 WHERE {live} RETURNING tries", (CODE, TRIES)).fetchone()
    raise HTTPException(403, f"등록 코드 불일치 · {TRIES - left['tries']}회 남음" if left and left["tries"] < TRIES else "등록 코드 없음 또는 만료 · PC에서 새로 발급")


def enroll_ask(conn, request: Request, box: Challenges, code: str) -> dict:
    name = _where(request)["expected_rp_id"]
    _check(conn, code)
    rows = conn.execute("SELECT credential, host FROM passkey").fetchall()
    if len(rows) >= MOST:
        raise HTTPException(409, f"패스키는 최대 {MOST}개 · PC에서 삭제 후 등록")
    options = webauthn.generate_registration_options(
        rp_id=name, rp_name="내 주식", user_id=USER, user_name="내 주식", challenge=box.new("enroll"),
        authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        # 같은 계정으로 이어진 기기끼리는 패스키를 함께 쓴다. 다시 만들면 앞의 것을 덮어쓰므로 이미 있는 것을 알려 준다
        exclude_credentials=[PublicKeyCredentialDescriptor(id=r["credential"]) for r in rows if r["host"] == name])
    return json.loads(webauthn.options_to_json(options))


def enroll(conn, request: Request, response: Response, box: Challenges, code: str, name: str, credential: dict) -> None:
    where, challenge = _where(request), box.take("enroll", credential)
    try:
        done = webauthn.verify_registration_response(credential=credential, expected_challenge=challenge, require_user_verification=True, **where)
    except (WebAuthnException, KeyError, TypeError, ValueError):
        raise HTTPException(400, "패스키 등록 실패") from None
    _check(conn, code, use=True)
    row = conn.execute("INSERT INTO passkey (credential, public_key, sign_count, host, name) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (credential) DO NOTHING RETURNING id",
                       (done.credential_id, done.credential_public_key, done.sign_count, where["expected_rp_id"], name.strip()[:30] or "이름 없음")).fetchone()
    if row is None:
        raise HTTPException(409, "이미 등록된 패스키")
    _open(conn, request, response, row["id"])


# ───────────── 관리 ─────────────
def devices(conn) -> list[dict]:
    return conn.execute("SELECT p.id, p.name, p.host, p.at, p.used_at, (SELECT count(*) FROM push_sub WHERE passkey_id = p.id)::int AS push FROM passkey p ORDER BY p.at, p.id").fetchall()


def remove(conn, number: int) -> bool:
    """로그인한 브라우저와 알림도 함께 끊긴다(ON DELETE CASCADE)."""
    return conn.execute("DELETE FROM passkey WHERE id = %s RETURNING 1", (number,)).fetchone() is not None


def main(conn, step: str, number: int | None) -> bool:
    """명령줄. 화면을 쓸 수 없는 서버에서 등록하거나 잃어버린 기기를 지울 때"""
    from .config import KST
    if step == "code":
        print(f"등록 코드: {new_code(conn)}  (10분 안에 한 번)")
        print("휴대폰에서 VPN 주소를 열고 '이 기기 등록'에 넣으세요")
        return True
    if step == "remove":
        if number is None:
            raise ValueError("지울 번호를 적으세요. 번호는 `stockdash login list`에 있습니다")
        if not remove(conn, number):
            raise ValueError(f"{number}번 패스키가 없습니다")
        print(f"{number}번을 지웠습니다. 그 기기의 로그인과 알림도 끊겼습니다")
        return True
    rows = devices(conn)
    for r in rows:
        used = f"{r['used_at'].astimezone(KST):%Y-%m-%d %H:%M}" if r["used_at"] else "없음"
        print(f"{r['id']:>3}  {r['name']}  {r['host']}  등록 {r['at'].astimezone(KST):%Y-%m-%d}  마지막 로그인 {used}  알림 {'켬' if r['push'] else '끔'}")
    if not rows:
        print("등록한 기기가 없습니다. `stockdash login code`로 코드를 만드세요")
    return True
