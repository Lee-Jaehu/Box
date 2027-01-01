"""휴대폰 알림. 가짜 알림 서버로 보내고, 받은 것을 브라우저의 키로 실제로 풀어 본다. 진짜 Apple·Google 서버로는 보내 보지 않았다."""

import json
import os
from datetime import date, datetime, timedelta

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from stockdash import push
from stockdash.config import KST
from stockdash.push import KINDS, Sender, b64, raw

DAY = datetime(2027, 2, 25, 11, 0, tzinfo=KST)


class Browser:
    def __init__(self, host="web.push.apple.com"):
        self.key, self.auth = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        self.public, self.endpoint = push.point(self.key.public_key()), f"https://{host}/{b64(os.urandom(12))}"

    def sub(self, kinds):
        return {"endpoint": self.endpoint, "p256dh": b64(self.public), "auth": b64(self.auth), "kinds": kinds}

    def open(self, body: bytes) -> dict:
        salt, theirs = body[:16], body[21:21 + body[20]]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
        secret = push._hkdf(self.auth, shared, b"WebPush: info\0" + self.public + theirs, 32)
        text = AESGCM(push._hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)).decrypt(push._hkdf(salt, secret, b"Content-Encoding: nonce\0", 12), body[21 + body[20]:], None)
        assert text[-1:] == b"\x02"
        return json.loads(text[:-1])


class Post:
    """가짜 알림 서버"""

    def __init__(self):
        self.got, self.answer = [], lambda r: httpx.Response(201)

    def __call__(self, request):
        self.got.append(request)
        return self.answer(request)


@pytest.fixture
def post():
    return Post()


@pytest.fixture
def clock():
    return [DAY]


@pytest.fixture
def sender(conn, tmp_path, post, clock):
    return Sender(conn, tmp_path / "state", now=lambda: clock[0], transport=httpx.MockTransport(post))


def turn_on(conn, b, kinds, at=DAY - timedelta(hours=2)):
    push.save(conn, **b.sub(kinds), passkey=None)
    conn.execute("UPDATE push_kind SET upto = %s WHERE sub_id = (SELECT id FROM push_sub WHERE endpoint = %s)", (at, b.endpoint))


def alarm(conn, at, level="ACTION", text="005930 삼성전자 실패 1,234,567원"):
    conn.execute("INSERT INTO alert_log (level, message, at) VALUES (%s, %s, %s)", (level, text, at))


def test_encryption_matches_the_standard():
    """RFC 8291 부록 A의 예시와 한 글자도 다르지 않아야 한다."""
    key = ec.derive_private_key(int.from_bytes(raw("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")), ec.SECP256R1())
    out = push.seal(b"When I grow up, I want to be a watermelon", raw("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
                    raw("BTBZMqHH6r4Tts7J_aSIgg"), key, raw("DGv6ra1nlYgDCS1FRnbzlw"))
    assert b64(out) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                        "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_message_is_signed_sealed_and_says_only_a_count(conn, sender, post, tmp_path):
    b = Browser()
    turn_on(conn, b, ["check"])
    alarm(conn, DAY - timedelta(minutes=5))
    alarm(conn, DAY - timedelta(minutes=4))
    alarm(conn, DAY - timedelta(minutes=3), "INFO")
    assert sender.step() == 1 and sender.step() == 0
    r = post.got[0]
    said = b.open(r.content)
    assert said == {"title": "대시보드 확인 필요", "body": "확인할 항목 2건", "to": "#/sources", "tag": "stockdash-check"}
    with pytest.raises(InvalidTag):
        thief = Browser()
        thief.public, thief.auth = b.public, b.auth
        thief.open(r.content)
    assert r.headers["ttl"] == str(12 * 3600 - 240) and r.headers["urgency"] == "normal" and r.headers["topic"] == "check" and r.headers["content-encoding"] == "aes128gcm"
    t, k = (x.split("=", 1)[1] for x in r.headers["authorization"].removeprefix("vapid ").split(", "))
    head, claims, mark = t.split(".")
    c, s = json.loads(raw(claims)), raw(mark)
    assert json.loads(raw(head))["alg"] == "ES256" and c["aud"] == "https://web.push.apple.com" and c["sub"].startswith("mailto:") and 0 < c["exp"] - datetime.now().timestamp() < 86400
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw(k)).verify(encode_dss_signature(int.from_bytes(s[:32]), int.from_bytes(s[32:])), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    assert k == push.meta(conn, "push_key")
    file = tmp_path / "state" / "push_key.pem"
    assert file.stat().st_mode & 0o077 == 0 and "PRIVATE" not in str(conn.execute("SELECT * FROM app_meta").fetchall())


def test_wording_has_no_place_for_names_or_money():
    from test_words import bad
    for k in KINDS.values():
        text = f"{k.name} {k.title} {k.body}"
        assert set(__import__("re").findall(r"\{(\w*)\}", text)) <= {"n"} and "원" not in k.body and not bad(text)
        assert k.to.startswith("#/")


def test_quiet_at_night_except_urgent(conn, sender, post, clock):
    b = Browser()
    turn_on(conn, b, ["surge", "check", "halt"])
    clock[0] = DAY.replace(hour=22, minute=55)
    alarm(conn, clock[0] - timedelta(minutes=3))
    alarm(conn, clock[0] - timedelta(minutes=2), "CRITICAL")
    assert sender.step() == 1 and b.open(post.got[0].content)["tag"] == "stockdash-halt" and post.got[0].headers["urgency"] == "high"
    clock[0] += timedelta(hours=8, minutes=4)
    assert clock[0].hour == 6 and sender.step() == 0
    clock[0] += timedelta(minutes=2)
    assert sender.step() == 1 and b.open(post.got[1].content)["tag"] == "stockdash-check"


def test_old_news_is_dropped_and_bursts_are_joined(conn, sender, post, clock):
    b = Browser()
    turn_on(conn, b, ["check"], DAY - timedelta(days=9))
    alarm(conn, DAY - timedelta(hours=13))
    assert sender.step() == 0                                         # PC를 며칠 끈 뒤 켜도 지난 알림이 쏟아지지 않는다
    alarm(conn, DAY - timedelta(minutes=1))
    assert sender.step() == 1
    clock[0] += timedelta(minutes=10)
    for i in range(3):
        alarm(conn, clock[0] - timedelta(minutes=i + 1))
    assert sender.step() == 0
    clock[0] += timedelta(minutes=51)
    assert sender.step() == 1 and b.open(post.got[-1].content)["body"] == "확인할 항목 3건"


def test_failure_waits_and_keeps_the_news(conn, sender, post, clock):
    a, b = Browser(), Browser("fcm.googleapis.com")
    turn_on(conn, a, ["check"])
    turn_on(conn, b, ["check"])
    alarm(conn, DAY - timedelta(minutes=2))
    post.answer = lambda r: httpx.Response(503 if "apple" in r.url.host else 201)
    assert sender.step() == 1 and len(post.got) == 2                  # 한 곳이 막혀도 다른 곳에는 간다
    assert sender.step() == 0 and len(post.got) == 2                  # 쉬는 동안에는 두드리지 않는다
    assert "503" in push.look(conn, DAY, a.endpoint)["error"]
    clock[0] += timedelta(minutes=2)
    post.answer = lambda r: httpx.Response(429, headers={"Retry-After": "3600"})
    assert sender.step() == 0 and len(post.got) == 3
    clock[0] += timedelta(minutes=45)
    assert sender.step() == 0 and len(post.got) == 3
    clock[0] += timedelta(minutes=16)

    def broken(r):
        raise httpx.ConnectTimeout("x")
    post.answer = broken
    assert sender.step() == 0 and len(post.got) == 4
    clock[0] += timedelta(minutes=31)
    post.answer = lambda r: httpx.Response(201)
    assert sender.step() == 1 and a.open(post.got[-1].content)["body"] == "확인할 항목 1건" and push.look(conn, DAY, a.endpoint)["error"] is None
    post.answer = lambda r: httpx.Response(410)
    alarm(conn, clock[0] - timedelta(minutes=1))
    clock[0] += timedelta(hours=2)
    sender.step()
    assert conn.execute("SELECT count(*) AS n FROM push_sub").fetchone()["n"] == 0       # 앱을 지운 폰은 목록에서 뺀다


def test_each_kind_counts_the_right_records(conn, sender, post, clock, monkeypatch):
    from stockdash import brief, db
    b, ago = Browser(), lambda **k: DAY - timedelta(**k)
    turn_on(conn, b, push.CHOICE)
    monkeypatch.setattr(brief, "mine", lambda c: [{"symbol": "000001", "us": False, "held": True}, {"symbol": "000002", "us": False, "held": False}])
    file = lambda no, symbol, name, day=date(2027, 2, 25): {"rcept_no": no, "symbol": symbol, "corp_code": "1", "report_nm": name, "rcept_dt": day, "usable_from": day + timedelta(days=1)}
    db.save_disclosures(conn, [file("1", "000001", "주요사항보고서(유상증자결정)"), file("2", "000002", "단일판매ㆍ공급계약체결"), file("3", "000003", "합병"),
                               file("4", "000001", "임원ㆍ주요주주특정증권등소유상황보고서"), file("5", "000001", "분기보고서", DAY.date() - timedelta(days=3))], ago(minutes=9))
    for symbol in ("000001", "000002"):                               # 관심종목의 급변은 알리지 않는다
        conn.execute("INSERT INTO move (symbol, at, total, market, sector, factors, factor_sum, rest, z, sd, threshold) VALUES (%s, %s, 0.05, 0, 0, '{}', 0, 0.05, 5, 0.01, 3.5)", (symbol, ago(minutes=8)))
    conn.execute("INSERT INTO brief (day, version, at, since, meta) VALUES (%(d)s, 1, %(a)s, %(s)s, '{}'), (%(d)s, 2, %(b)s, %(s)s, '{}')", {"d": DAY.date(), "a": ago(hours=1), "b": ago(minutes=5), "s": date(2027, 2, 24)})
    for rule in ("X", "Y"):                                           # 두 조건에 함께 걸린 종목은 하나로 센다
        conn.execute("INSERT INTO surge_scan (rule, as_of, target, scanned, found, at) VALUES (%s, %s, %s, 10, 1, %s)", (rule, DAY.date(), date(2027, 2, 26), ago(minutes=7)))
        conn.execute("INSERT INTO surge_watch (rule, as_of, symbol, rank, name, detail) VALUES (%s, %s, '000009', 1, '가상', '{}')", (rule, DAY.date()))
    assert sender.step() == 4
    said = {m["tag"].removeprefix("stockdash-"): m["body"] for m in (b.open(r.content) for r in post.got)}
    assert said == {"filing": "새 공시 2건", "move": "평소보다 큰 변동 1건", "brief": KINDS["brief"].body, "surge": "새 후보 1종목"}


def test_spot_counts_only_rules_that_passed(conn, monkeypatch):
    from stockdash.surge import spot, spotter
    rule = next(iter(spot.RULES))
    seen = []
    monkeypatch.setattr(spotter, "looks", lambda c: {rule: [{"passed": True, "p": 0.01, "recent": 0.01}], "다른 조건": []})
    fake = type("C", (), {"execute": lambda self, q, a: seen.append((q, a)) or type("R", (), {"fetchone": lambda self: {"n": 3, "at": DAY}})()})()
    assert push.found(fake, "spot", DAY, DAY, 1) == (3, DAY) and seen[0][1]["good"] == [rule] and "d.live" in seen[0][0]
    a = {"a": DAY - timedelta(hours=1), "b": DAY, "sub": 1, "good": [rule], "who": []}
    assert conn.execute(push.COUNTS["spot"], a).fetchone()["n"] == 0


def test_register_test_and_change_choice(conn, sender, post, clock):
    b = Browser()
    push.save(conn, **b.sub(["surge", "check"]), passkey=None)
    got = push.look(conn, DAY, b.endpoint)
    assert got["kinds"] == ["surge", "check"] and not got["tested"] and got["alive"] is False and {c["id"] for c in got["choice"]} == set(KINDS) - {"login", "test"}
    assert push.look(conn, DAY, "https://web.push.apple.com/x")["kinds"] is None and push.look(conn, DAY, None)["kinds"] is None
    clock[0] = datetime.now(KST)
    assert push.test(conn, b.endpoint) and not push.test(conn, "https://web.push.apple.com/x")
    clock[0] = datetime.now(KST)
    assert sender.step() == 1 and b.open(post.got[0].content)["title"] == "시험 알림"
    got = push.look(conn, clock[0], b.endpoint)
    assert got["tested"] and got["alive"]
    push.save(conn, **b.sub(["check"]), passkey=None)
    assert push.look(conn, DAY, b.endpoint)["kinds"] == ["check"]
    for change in ({"endpoint": "https://evil.example/x"}, {"endpoint": "http://web.push.apple.com/x"}, {"endpoint": "https://web.push.apple.com.evil.example/x"}, {"endpoint": "https://a@web.push.apple.com/"},
                   {"endpoint": "https://web.push.apple.com:8443/x"}, {"p256dh": b64(b"\x04" + bytes(64))}, {"auth": "AAAA"}, {"kinds": ["login"]}, {"kinds": ["x"]}, {"p256dh": "가"}):
        with pytest.raises(push.BadSub):
            push.save(conn, **(b.sub(["check"]) | change), passkey=None)
    for _ in range(push.MOST - 1):
        push.save(conn, **Browser().sub([]), passkey=None)
    with pytest.raises(push.BadSub, match="최대"):
        push.save(conn, **Browser().sub([]), passkey=None)
    push.save(conn, **b.sub(["check"]), passkey=None)
    push.drop(conn, b.endpoint)
    assert push.look(conn, DAY, b.endpoint)["kinds"] is None


def test_new_passkey_is_told_to_the_others(conn, sender, post, clock):
    b = Browser()
    turn_on(conn, b, [])
    clock[0] = DAY.replace(hour=3)
    conn.execute("UPDATE push_kind SET upto = %s", (clock[0] - timedelta(hours=1),))
    conn.execute("INSERT INTO passkey (credential, public_key, sign_count, host, name, at) VALUES ('a', 'b', 0, 'x', '폰', %s)", (clock[0] - timedelta(minutes=1),))
    assert sender.step() == 1 and b.open(post.got[0].content)["title"] == "새 패스키 등록"


def test_losing_the_key_file_clears_the_list(conn, sender, tmp_path):
    push.save(conn, **Browser().sub([]), passkey=None)
    Sender(conn, tmp_path / "state")
    assert conn.execute("SELECT count(*) AS n FROM push_sub").fetchone()["n"] == 1        # 같은 키로 다시 켜면 그대로다
    Sender(conn, tmp_path / "other")
    assert conn.execute("SELECT count(*) AS n FROM push_sub").fetchone()["n"] == 0
