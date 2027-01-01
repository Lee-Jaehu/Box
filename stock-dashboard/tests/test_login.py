"""패스키 로그인. 가짜 휴대폰(Phone)이 진짜와 같은 모양의 서명을 만들고, 검사는 프로그램이 쓰는 라이브러리가 그대로 한다."""

import hashlib
import json
from contextlib import nullcontext

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from stockdash import login
from stockdash.api import create_app
from stockdash.config import ROOT
from stockdash.push import b64, raw

HOST = "stock.test.ts.net"
OK = {"X-Stockdash": "1"}
VPN = {"X-Forwarded-For": "100.64.0.9", "X-Forwarded-Proto": "https", "X-Forwarded-Host": HOST, "Tailscale-User-Login": "me"}


class Phone:
    """잠금 해제까지 마친 휴대폰. verified=False면 지문이나 얼굴을 확인하지 않은 것이다."""

    def __init__(self, host=HOST, origin=None):
        self.key, self.id, self.count = ec.generate_private_key(ec.SECP256R1()), hashlib.sha256(host.encode()).digest()[:16], 0
        self.host, self.origin, self.verified = host, origin or f"https://{host}", True

    def _data(self, extra=b"", flags=0):
        self.count += 1
        return hashlib.sha256(self.host.encode()).digest() + bytes([1 | 4 * self.verified | flags]) + self.count.to_bytes(4) + extra

    def _client(self, kind, challenge):
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}).encode()

    def make(self, options):
        n = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32), -3: n.y.to_bytes(32)})
        data = self._data(bytes(16) + len(self.id).to_bytes(2) + self.id + cose, 64)
        return {"id": b64(self.id), "rawId": b64(self.id), "type": "public-key", "clientExtensionResults": {},
                "response": {"clientDataJSON": b64(self._client("webauthn.create", options["challenge"])), "attestationObject": b64(cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data}))}}

    def sign(self, options):
        data, client = self._data(), self._client("webauthn.get", options["challenge"])
        signed = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.id), "rawId": b64(self.id), "type": "public-key", "clientExtensionResults": {},
                "response": {"clientDataJSON": b64(client), "authenticatorData": b64(data), "signature": b64(signed), "userHandle": b64(b"stockdash")}}


@pytest.fixture
def app(conn, settings, tmp_path, monkeypatch):
    monkeypatch.setenv("STOCKDASH_HOSTS", HOST)
    return create_app(settings, lambda: nullcontext(conn), tmp_path)


@pytest.fixture
def pc(app):
    return TestClient(app, base_url="http://localhost:8000", headers=OK)


def outside(app):
    return TestClient(app, base_url=f"https://{HOST}", headers=OK | VPN)


def join(pc, web, phone, name="내 폰"):
    code = pc.post("/api/devices/code").json()["code"]
    options = web.post("/api/login/enroll/ask", json={"code": code}).json()
    return web.post("/api/login/enroll", json={"code": code.lower(), "name": name, "credential": phone.make(options)})


def enter(web, phone):
    return web.post("/api/login", json=phone.sign(web.post("/api/login/ask").json()))


def test_every_address_is_locked_from_outside(app, pc):
    """새 주소를 더해도 저절로 잠기는지 실제로 있는 주소 전부에 물어본다."""
    web, seen = outside(app), 0
    for r in app.routes:
        for method in (r.methods or set()) & {"GET", "POST", "DELETE"} if r.path.startswith("/api/") else ():
            if (method, r.path) in login.OPEN:
                continue
            seen += 1
            got = web.request(method, r.path.replace("{symbol}", "005930").replace("{run}", "1").replace("{number}", "1").replace("{id}", "1"), json={} if method != "GET" else None)
            assert got.status_code == 401 or got.status_code == 422 and method != "GET", (method, r.path, got.status_code)
    assert seen > 40
    assert web.get("/api/login").json() == {"local": False, "need": True, "name": None, "known": False}
    assert pc.get("/api/state").status_code == 200 and pc.get("/api/login").json()["need"] is False


@pytest.mark.parametrize("mark", ["X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "Forwarded", "Tailscale-User-Login", "X-Real-IP"])
def test_vpn_cannot_pretend_to_be_this_pc(app, mark):
    """접속 이름을 localhost로 꾸며 보내도, 주소를 전달한 표시가 하나라도 있으면 밖에서 온 것이다."""
    web = TestClient(app, base_url="http://localhost:8000", headers=OK | {mark: "x"})
    assert web.get("/api/state").status_code == 401 and web.post("/api/devices/code").status_code == 401
    assert web.post("/api/login/ask").status_code == 400
    assert TestClient(app, base_url="http://evil.example").get("/api/login").status_code == 400


def test_enroll_login_and_logout(app, pc, conn):
    phone, web = Phone(), outside(app)
    got = join(pc, web, phone)
    assert got.status_code == 200, got.text
    cookie = got.headers["set-cookie"]
    assert cookie.startswith("__Host-stockdash=") and all(x in cookie for x in ("HttpOnly", "Secure", "SameSite=strict", "Path=/")) and "Domain" not in cookie
    assert web.get("/api/state").status_code == 200 and web.get("/api/login").json()["name"] == "내 폰"
    assert web.get("/api/devices").json()["rows"][0]["name"] == "내 폰"
    assert web.post("/api/devices/code").status_code == 403 and web.delete("/api/devices/1").status_code == 403           # 기기 관리는 PC에서만
    old = dict(web.cookies)
    assert web.delete("/api/login").status_code == 200 and web.get("/api/state").status_code == 401
    web.cookies.update(old)
    assert web.get("/api/state").status_code == 401                                                                     # 로그아웃한 쿠키는 다시 쓸 수 없다
    web.cookies.clear()
    assert enter(web, phone).status_code == 200 and web.get("/api/state").status_code == 200
    saved = json.dumps([str(bytes(r["token"])) for r in conn.execute("SELECT token FROM login_session")])
    assert web.cookies["__Host-stockdash"] not in saved
    assert len(pc.delete("/api/devices/1").json()["rows"]) == 0
    assert web.get("/api/state").status_code == 401 and enter(web, phone).status_code == 401                              # 잃어버린 폰을 지우면 바로 끊긴다


def test_only_a_proper_signature_opens(app, pc):
    phone = Phone()
    assert join(pc, outside(app), phone).status_code == 200
    web = outside(app)
    ask = lambda: web.post("/api/login/ask").json()
    good = phone.sign(ask())
    assert web.post("/api/login", json=good).status_code == 200
    web.cookies.clear()
    assert web.post("/api/login", json=good).status_code == 400                                                         # 같은 서명을 다시 보낸 것
    for change in ({"origin": "https://evil.example"}, {"host": "evil.example"}, {"verified": False}, {"key": ec.generate_private_key(ec.SECP256R1())}, {"count": 0}, {"id": b"x" * 16}):
        keep = {k: getattr(phone, k) for k in change}
        for k, v in change.items():
            setattr(phone, k, v)
        assert web.post("/api/login", json=phone.sign(ask())).status_code == 401, change
        for k, v in keep.items():
            setattr(phone, k, v)
    enrolling = web.post("/api/login/enroll/ask", json={"code": pc.post("/api/devices/code").json()["code"]}).json()
    assert web.post("/api/login", json=phone.sign(enrolling)).status_code == 400                                         # 등록용 문제로는 로그인할 수 없다
    for junk in ({}, {"response": None}, {"response": {"clientDataJSON": "!!"}}, {"response": {"clientDataJSON": b64(b"[]")}}):
        assert web.post("/api/login", json=junk).status_code == 400
    assert web.get("/api/state").status_code == 401
    phone.count = 50
    assert enter(web, phone).status_code == 200
    assert web.post("/api/login/ask", headers={"X-Stockdash": "0"}).status_code == 403


def test_code_is_short_lived_single_use_and_limited(app, pc, conn):
    web, phone = outside(app), Phone()
    code = pc.post("/api/devices/code").json()["code"]
    assert len(code) == 9 and code.replace("-", "") not in str(conn.execute("SELECT * FROM login_code").fetchall())
    tell = [web.post("/api/login/enroll/ask", json={"code": "AAAA-AAAA"}).json()["detail"] for _ in range(6)]
    assert "4회 남음" in tell[0] and "1회 남음" in tell[3] and "새로 발급" in tell[4] and tell[4] == tell[5]
    assert web.post("/api/login/enroll/ask", json={"code": code}).status_code == 403                                     # 다섯 번 틀리면 맞는 코드도 못 쓴다
    assert join(pc, web, phone).status_code == 200
    assert conn.execute("SELECT count(*) AS n FROM login_code").fetchone()["n"] == 0
    old = pc.post("/api/devices/code").json()["code"]
    new = pc.post("/api/devices/code").json()["code"]
    assert web.post("/api/login/enroll/ask", json={"code": old}).status_code == 403
    options = web.post("/api/login/enroll/ask", json={"code": new}).json()
    assert [raw(x["id"]) for x in options["excludeCredentials"]] == [phone.id] and options["authenticatorSelection"]["userVerification"] == "required"
    conn.execute("UPDATE login_code SET at = now() - interval '11 minutes'")
    late = Phone()
    late.id = b"y" * 16
    assert web.post("/api/login/enroll", json={"code": new, "name": "늦음", "credential": late.make(options)}).status_code == 403      # 문제를 받은 뒤 시간이 지났다
    assert len(login.devices(conn)) == 1


def test_session_ends_when_idle_or_old(app, pc, conn):
    web = outside(app)
    assert join(pc, web, Phone()).status_code == 200
    for column, ago, status in (("seen_at", "11 hours", 200), ("seen_at", "13 hours", 401), ("at", "6 days", 200), ("at", "8 days", 401)):
        conn.execute("UPDATE login_session SET seen_at = now(), at = now()")
        conn.execute(f"UPDATE login_session SET {column} = now() - interval '{ago}'")
        assert web.get("/api/state").status_code == status, (column, ago)
    conn.execute("UPDATE login_session SET at = now(), seen_at = now() - interval '1 hour'")
    assert web.get("/api/state").status_code == 200
    assert conn.execute("SELECT now() - seen_at < interval '1 minute' AS ok FROM login_session").fetchone()["ok"]


def test_login_can_be_required_on_this_pc_too(app, pc, conn, monkeypatch):
    monkeypatch.setenv("STOCKDASH_LOGIN", "all")
    assert pc.get("/api/state").status_code == 401 and pc.post("/api/devices/code").status_code == 401
    code, me = login.new_code(conn), Phone("localhost", "http://localhost:8000")                                         # 첫 코드는 명령으로 만든다
    options = pc.post("/api/login/enroll/ask", json={"code": code}).json()
    got = pc.post("/api/login/enroll", json={"code": code, "name": "이 PC", "credential": me.make(options)})
    assert got.status_code == 200 and "Secure" not in got.headers["set-cookie"]
    assert pc.get("/api/state").status_code == 200 and pc.post("/api/devices/code").status_code == 200
    assert outside(app).get("/api/state").status_code == 401


def test_challenges_expire_and_do_not_pile_up():
    at = [0.0]
    box = login.Challenges(clock=lambda: at[0])
    told = lambda k: {"response": {"clientDataJSON": b64(json.dumps({"challenge": b64(k)}).encode())}}
    key = box.new("login")
    at[0] = 301
    with pytest.raises(Exception, match="만료"):
        box.take("login", told(key))
    for _ in range(500):
        last = box.new("login")
    assert len(box.made) == 200 and box.take("login", told(last)) == last


def test_command_line(conn, capsys, app, pc):
    assert login.main(conn, "list", None) and "등록한 기기가 없습니다" in capsys.readouterr().out
    assert login.main(conn, "code", None)
    code, web = capsys.readouterr().out.split()[2], outside(app)
    options = web.post("/api/login/enroll/ask", json={"code": code}).json()
    assert web.post("/api/login/enroll", json={"code": code, "name": "폰", "credential": Phone().make(options)}).status_code == 200
    assert login.main(conn, "list", None) and "폰" in (out := capsys.readouterr().out) and HOST in out
    with pytest.raises(ValueError, match="번호"):
        login.main(conn, "remove", None)
    assert login.main(conn, "remove", int(out.split()[0])) and web.get("/api/state").status_code == 401


def test_web_account_can_run_login_and_push(conn, settings, tmp_path, monkeypatch):
    """deploy/web_role.sql의 권한만으로 등록, 로그인, 알림 켜기가 되고 공개키는 바꾸지 못한다."""
    import psycopg
    from psycopg import sql
    monkeypatch.setenv("STOCKDASH_HOSTS", HOST)
    schema = conn.execute("SELECT current_schema() AS s").fetchone()["s"]
    role = f"{schema}_web"
    conn.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    try:
        conn.execute((ROOT / "deploy" / "web_role.sql").read_text(encoding="utf-8").replace("SCHEMA public", f"SCHEMA {schema}").replace("stockdash_web", role))
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        app = create_app(settings, lambda: nullcontext(conn), tmp_path)
        pc, web, phone = TestClient(app, base_url="http://localhost", headers=OK), outside(app), Phone()
        assert join(pc, web, phone).status_code == 200 and enter(web, phone).status_code == 200
        from test_push import Browser
        b = Browser()
        assert web.post("/api/push", json=b.sub(["surge"])).json()["kinds"] == ["surge"]
        assert web.post("/api/push/test", json={"endpoint": b.endpoint}).status_code == 200
        assert web.request("DELETE", "/api/push", json={"endpoint": b.endpoint}).status_code == 200
        assert web.delete("/api/login").status_code == 200 and pc.delete("/api/devices/1").status_code == 200
        for q in ("UPDATE passkey SET public_key = ''", "UPDATE passkey SET host = 'x'", "UPDATE login_session SET at = now()"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(q)
    finally:
        conn.execute("RESET ROLE")
        conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
