"""휴대폰 알림. DB에 새로 쌓인 기록을 읽어 건수만 보낸다. docs/14

`stockdash push`가 10초마다 본다. 기록을 만드는 작업은 알림을 모르므로, 여기가 멈춰도 수집이나 주문이 늦어지지 않는다.
잠금 화면에 뜨므로 종목과 금액은 넣지 않는다. 문구는 아래 표에만 있고, 기록에서 가져오는 것은 수뿐이다.
"""

import base64
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import brief, db, scorecard
from .config import KST

log = logging.getLogger("stockdash")

EVERY = 10                             # 초
SETTLE = timedelta(seconds=30)         # 적힌 시각과 저장된 때가 조금 다를 수 있어 이만큼 지난 기록부터 센다
NIGHT = (22, 7)                        # 밤에는 급한 것만 보낸다. 나머지는 07시에 한 번에
ALIVE = timedelta(minutes=2)
MOST = 10
# 브라우저 회사의 알림 서버. 받은 주소로 요청을 보내므로 이 밖의 곳은 받지 않는다
SERVERS = re.compile(r"(?:web\.push\.apple\.com|[\w-]+\.push\.apple\.com|fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com|[\w-]+\.notify\.windows\.com)")


class Kind(NamedTuple):
    name: str                          # 설정에 보이는 이름
    title: str
    body: str                          # {n}은 건수
    to: str                            # 누르면 여는 화면
    fresh: timedelta                   # 이보다 오래된 기록은 알리지 않는다
    gap: timedelta = timedelta(0)      # 같은 알림 사이의 시간. 그동안의 것은 모아서 보낸다
    urgent: bool = False               # 밤에도 보낸다
    quick: bool = False                # 휴대폰을 깨워서라도 바로 보인다


H, M = (lambda n: timedelta(hours=n)), (lambda n: timedelta(minutes=n))
KINDS = {
    "brief": Kind("아침 요약", "아침 요약 작성 완료", "해외 시장과 오늘의 일정", "#/brief", H(5)),
    "filing": Kind("보유·관심종목 공시", "보유·관심종목 공시", "새 공시 {n}건", "#/brief", H(12), M(60)),
    "move": Kind("보유 종목 급변", "보유 종목 급변", "평소보다 큰 변동 {n}건", "#/analysis", M(30), M(30), quick=True),
    "spot": Kind("장중 감지", "장중 감지", "기준을 통과한 조건 {n}건", "#/surge/spot", M(30), M(30), quick=True),
    "surge": Kind("급등 관찰 후보", "급등 관찰 후보 갱신", "새 후보 {n}종목", "#/surge", H(12)),
    "check": Kind("작업 실패와 확인 필요", "대시보드 확인 필요", "확인할 항목 {n}건", "#/sources", H(12), M(60)),
    "halt": Kind("긴급 정지와 기록 이상", "긴급 확인 필요", "자동매매 정지 또는 기록 이상 {n}건", "#/paper", H(12), urgent=True, quick=True),
    "approve": Kind("주문 승인 시작", "주문 승인 시작", "다음 거래일 모델 선정 {n}종목", "#/approve", H(10)),
    "approved": Kind("주문 직전 확인 결과", "승인 종목 주문 직전 확인", "확인 결과 {n}건", "#/approve", H(3), quick=True),
    "login": Kind("새 기기 등록", "새 패스키 등록", "직접 등록한 기기가 아니면 PC에서 삭제", "#/more", H(24), urgent=True, quick=True),
    "test": Kind("시험", "시험 알림", "알림 수신 정상", "#/more", M(5), urgent=True, quick=True),
}
ALWAYS = ("login", "test")             # 끌 수 없는 것
CHOICE = [k for k in KINDS if k not in ALWAYS]
CONTACT = "mailto:stockdash@example.com"       # 알림 서버가 요구하는 연락처 칸. 내 메일 주소를 넘기지 않는다. PUSH_CONTACT로 바꾼다


# ───────────── 새 기록 세기 ─────────────
def found(conn, kind: str, since: datetime, until: datetime, sub: int) -> tuple[int, datetime | None]:
    """그 사이에 새로 생긴 수와 마지막 시각. 이 둘 말고는 아무것도 꺼내지 않는다."""
    a = {"a": since, "b": until, "sub": sub}
    if kind == "filing":
        a["who"] = [r["symbol"] for r in brief.mine(conn) if not r["us"]]
    elif kind == "move":
        a["who"] = [r["symbol"] for r in brief.mine(conn) if r["held"] and not r["us"]]
    elif kind == "spot":
        from .surge import spot, spotter
        a["good"] = [k for k, v in spotter.looks(conn).items() if spot.state(v) == "pass"]
    elif kind == "approve":
        a["version"] = next((v["version"] for v in scorecard.versions(conn)), None)
    r = conn.execute(COUNTS[kind], a).fetchone()
    return r["n"], r["at"]


COUNTS = {
    # 08:20의 둘째 판은 알리지 않는다
    "brief": "SELECT count(*) AS n, max(at) AS at FROM brief WHERE version = 1 AND at > %(a)s AND at <= %(b)s",
    "filing": "SELECT count(*) AS n, max(received_at) AS at FROM disclosure WHERE symbol = ANY(%(who)s) AND received_at > %(a)s AND received_at <= %(b)s "
              "AND rcept_dt = (received_at AT TIME ZONE 'Asia/Seoul')::date AND report_nm !~ '소유상황보고서|소유주식변동신고서'",
    "move": "SELECT count(DISTINCT symbol) AS n, max(at) AS at FROM move WHERE symbol = ANY(%(who)s) AND at > %(a)s AND at <= %(b)s",
    "spot": "SELECT count(*) AS n, max(h.made) AS at FROM spot_hit h JOIN spot_day d USING (day) WHERE d.live AND h.rule = ANY(%(good)s) AND h.made > %(a)s AND h.made <= %(b)s",
    "surge": "SELECT count(DISTINCT w.symbol) AS n, max(s.at) AS at FROM surge_scan s JOIN surge_watch w USING (rule, as_of) WHERE s.at > %(a)s AND s.at <= %(b)s",
    "check": "SELECT count(*) AS n, max(at) AS at FROM alert_log WHERE level = 'ACTION' AND at > %(a)s AND at <= %(b)s",
    "halt": "SELECT count(*) AS n, max(at) AS at FROM alert_log WHERE level = 'CRITICAL' AND at > %(a)s AND at <= %(b)s",
    # 예측은 21:01에 저장되지만 승인은 21:10부터 받는다
    "approve": "SELECT coalesce(sum(candidates), 0)::int AS n, max(at) AS at FROM (SELECT candidates, greatest(saved_at, (last_day + time '21:10') AT TIME ZONE 'Asia/Seoul') AS at FROM prediction_run "
               "WHERE version = %(version)s AND no_buy IS NULL) r WHERE at > %(a)s AND at <= %(b)s",
    "approved": "SELECT count(*) AS n, max(at) AS at FROM approval_check WHERE at > %(a)s AND at <= %(b)s",
    "login": "SELECT count(*) AS n, max(at) AS at FROM passkey WHERE at > %(a)s AND at <= %(b)s",
    "test": "SELECT count(*) AS n, max(test_at) AS at FROM push_sub WHERE id = %(sub)s AND test_at > %(a)s AND test_at <= %(b)s",
}


# ───────────── 암호화와 서명 (RFC 8291, 8188, 8292) ─────────────
def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def raw(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def point(key) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _hkdf(salt: bytes, secret: bytes, info: bytes, size: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=size, salt=salt, info=info).derive(secret)


def seal(body: bytes, theirs: bytes, auth: bytes, mine: ec.EllipticCurvePrivateKey | None = None, salt: bytes | None = None) -> bytes:
    """그 브라우저만 풀 수 있게 잠근다. 알림 서버(Apple, Google)도 내용을 읽지 못한다. mine과 salt는 시험에서만 준다."""
    mine, salt = mine or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    ours = point(mine.public_key())
    shared = mine.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    secret = _hkdf(auth, shared, b"WebPush: info\0" + theirs + ours, 32)
    key, nonce = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16), _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4) + bytes([len(ours)]) + ours + AESGCM(key).encrypt(nonce, body + b"\x02", None)


def token(key: ec.EllipticCurvePrivateKey, endpoint: str, now: float, contact: str) -> str:
    u = urlsplit(endpoint)
    text = ".".join(b64(json.dumps(x, separators=(",", ":")).encode()) for x in
                    ({"typ": "JWT", "alg": "ES256"}, {"aud": f"{u.scheme}://{u.netloc}", "exp": int(now) + 12 * 3600, "sub": contact}))
    r, s = decode_dss_signature(key.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
    return f"{text}.{b64(r.to_bytes(32) + s.to_bytes(32))}"


def own_key(folder: Path) -> ec.EllipticCurvePrivateKey:
    """이 서버의 서명 키. 처음 한 번 만들어 서버의 파일에만 둔다."""
    path = folder / "push_key.pem"
    if path.is_file():
        return serialization.load_pem_private_key(path.read_bytes(), None)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(pem)
    return key


# ───────────── 보내기 ─────────────
def allowed(endpoint: str) -> bool:
    try:
        u = urlsplit(endpoint)
        return u.scheme == "https" and u.port in (None, 443) and not u.username and SERVERS.fullmatch(u.hostname or "") is not None and len(endpoint) < 1000
    except ValueError:
        return False


def night(now: datetime) -> bool:
    h = now.astimezone(KST).hour
    return h >= NIGHT[0] or h < NIGHT[1]


class Sender:
    def __init__(self, conn, folder: Path, now=lambda: datetime.now(KST), transport: httpx.BaseTransport | None = None):
        self.conn, self.now = conn, now
        self.key, self.contact = own_key(folder), os.environ.get("PUSH_CONTACT", "").strip() or CONTACT
        self.http = httpx.Client(timeout=10, transport=transport, follow_redirects=False)
        self.tokens: dict[str, tuple[float, str]] = {}
        public, old = b64(point(self.key.public_key())), meta(conn, "push_key")
        if old != public:
            if old:                    # 키 파일이 사라졌으면 앞의 등록으로는 보낼 수 없다. 휴대폰에서 다시 켠다
                conn.execute("DELETE FROM push_sub")
                log.warning("알림 서명 키가 바뀌어 받을 곳을 비웠습니다. 휴대폰에서 알림을 다시 켜세요")
            _put(conn, "push_key", public)

    def step(self) -> int:
        now, sent = self.now(), 0
        _put(self.conn, "push_alive", now.isoformat())
        for sub in self.conn.execute("SELECT * FROM push_sub WHERE wait_until IS NULL OR wait_until <= %s ORDER BY id", (now,)).fetchall():
            for r in self.conn.execute("SELECT * FROM push_kind WHERE sub_id = %s", (sub["id"],)).fetchall():
                k = KINDS[r["kind"]]
                if night(now) and not k.urgent or r["sent_at"] and now - r["sent_at"] < k.gap:
                    continue
                until = now if r["kind"] == "test" else now - SETTLE
                n, at = found(self.conn, r["kind"], max(r["upto"], now - k.fresh), until, sub["id"])
                if not n:
                    continue
                if not self._send(sub, r["kind"], n, now, at + k.fresh - now):
                    break              # 이 기기는 쉬었다가 다시 본다. 아직 알리지 않은 기록은 그대로 남는다
                self.conn.execute("UPDATE push_kind SET upto = %s, sent_at = %s WHERE sub_id = %s AND kind = %s", (at, now, sub["id"], r["kind"]))
                sent += 1
        return sent

    def _send(self, sub: dict, kind: str, n: int, now: datetime, left: timedelta) -> bool:
        k, where = KINDS[kind], sub["endpoint"]
        body = json.dumps({"title": k.title, "body": k.body.format(n=n), "to": k.to, "tag": f"stockdash-{kind}"}, ensure_ascii=False).encode()
        host, wait, why = urlsplit(where).hostname, None, None
        try:
            if not allowed(where):
                raise ValueError("허용하지 않은 주소")
            res = self.http.post(where, content=seal(body, bytes(sub["p256dh"]), bytes(sub["auth"])), headers={
                "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(max(60, int(left.total_seconds()))),
                "Urgency": "high" if k.quick else "normal", "Topic": kind, "Authorization": self._auth(where)})
            if res.status_code in (404, 410):      # 휴대폰에서 알림을 껐거나 앱을 지웠다
                self.conn.execute("DELETE FROM push_sub WHERE id = %s", (sub["id"],))
                log.info("알림 받을 곳 하나가 없어져 지웠습니다 (%s)", host)
                return False
            if res.is_success:
                self.conn.execute("UPDATE push_sub SET fails = 0, error = NULL, wait_until = NULL WHERE id = %s", (sub["id"],))
                return True
            why, wait = f"알림 서버 응답 {res.status_code}", _after(res.headers.get("retry-after"), now)
        except httpx.HTTPError as e:
            why = f"알림 서버 연결 실패 ({type(e).__name__})"
        except ValueError as e:
            why = str(e) or type(e).__name__
        wait = max(wait or timedelta(0), timedelta(minutes=min(30, 2 ** min(sub["fails"], 5))))
        self.conn.execute("UPDATE push_sub SET fails = fails + 1, error = %s, wait_until = %s WHERE id = %s", (why, now + wait, sub["id"]))
        log.warning("알림을 보내지 못했습니다: %s, %s", host, why)     # 주소 전체는 비밀이라 남기지 않는다
        return False

    def _auth(self, endpoint: str) -> str:
        """Apple은 서명을 한 시간에 한 번보다 자주 바꾸지 말라고 한다. 서버마다 여섯 시간씩 쓴다."""
        host, now = urlsplit(endpoint).netloc, time.time()
        if host not in self.tokens or self.tokens[host][0] < now:
            self.tokens[host] = (now + 6 * 3600, token(self.key, endpoint, now, self.contact))
        return f"vapid t={self.tokens[host][1]}, k={b64(point(self.key.public_key()))}"

    def run(self) -> None:
        with db.lock(self.conn, "push"):
            log.info("알림 보내기를 시작합니다")
            while True:
                self.step()
                time.sleep(EVERY)


def _after(text: str | None, now: datetime) -> timedelta | None:
    try:
        got = timedelta(seconds=int(text)) if text and text.isdigit() else parsedate_to_datetime(text) - now if text else None
    except (TypeError, ValueError, OverflowError):
        return None
    return got and min(got, H(6))


# ───────────── 화면이 쓰는 것 ─────────────
def meta(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM app_meta WHERE key = %s", (key,)).fetchone()
    return r and r["value"]


def _put(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO app_meta VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (key, value))


def look(conn, now: datetime, endpoint: str | None) -> dict:
    """kinds가 null이면 이 브라우저는 받을 곳으로 등록돼 있지 않다."""
    beat = meta(conn, "push_alive")
    sub = conn.execute("SELECT id, error, test_at FROM push_sub WHERE endpoint = %s", (endpoint or "",)).fetchone()
    mine = {r["kind"]: r for r in conn.execute("SELECT * FROM push_kind WHERE sub_id = %s", (sub["id"],))} if sub else {}
    return {"key": meta(conn, "push_key"), "alive": beat is not None and now - datetime.fromisoformat(beat) <= ALIVE, "choice": [{"id": k, "name": KINDS[k].name} for k in CHOICE],
            "night": list(NIGHT), "kinds": [k for k in CHOICE if k in mine] if sub else None, "error": sub and sub["error"],
            "tested": bool(sub and sub["test_at"] and mine["test"]["upto"] >= sub["test_at"])}


class BadSub(ValueError):
    pass


def save(conn, endpoint: str, p256dh: str, auth: str, kinds: list[str], passkey: int | None) -> None:
    """받을 곳과 고른 종류를 적는다. 새로 켠 종류는 지금부터의 기록만 알린다."""
    try:
        key, secret = raw(p256dh), raw(auth)
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), key)
    except ValueError:
        raise BadSub("알림 등록 형식 오류") from None
    if not allowed(endpoint) or len(secret) != 16 or len(key) != 65 or not set(kinds) <= set(CHOICE):
        raise BadSub("지원하지 않는 브라우저의 알림 주소" if not allowed(endpoint) else "알림 등록 형식 오류")
    with conn.transaction():
        conn.execute("LOCK TABLE push_sub IN SHARE ROW EXCLUSIVE MODE")
        if conn.execute("SELECT count(*) AS n FROM push_sub WHERE endpoint <> %s", (endpoint,)).fetchone()["n"] >= MOST:
            raise BadSub(f"알림 받는 브라우저는 최대 {MOST}개")
        sub = conn.execute("INSERT INTO push_sub (endpoint, p256dh, auth, passkey_id) VALUES (%s, %s, %s, %s) ON CONFLICT (endpoint) DO UPDATE SET p256dh = EXCLUDED.p256dh, "
                           "auth = EXCLUDED.auth, passkey_id = EXCLUDED.passkey_id, wait_until = NULL RETURNING id", (endpoint, key, secret, passkey)).fetchone()["id"]
        want = [*kinds, *ALWAYS]
        conn.execute("DELETE FROM push_kind WHERE sub_id = %s AND NOT kind = ANY(%s)", (sub, want))
        conn.cursor().executemany("INSERT INTO push_kind (sub_id, kind) VALUES (%s, %s) ON CONFLICT DO NOTHING", [(sub, k) for k in want])


def test(conn, endpoint: str) -> bool:
    return conn.execute("UPDATE push_sub SET test_at = clock_timestamp(), wait_until = NULL WHERE endpoint = %s RETURNING 1", (endpoint,)).fetchone() is not None


def drop(conn, endpoint: str) -> None:
    conn.execute("DELETE FROM push_sub WHERE endpoint = %s", (endpoint,))
