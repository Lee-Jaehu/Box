"""고장 훈련. 가짜 증권사에 고장을 일으키고, 진짜 주문 코드가 중복 주문도 수량 차이도 없이 빠져나오는지 본다.

주문 코드나 표가 바뀌면 지난 통과는 쓸 수 없다. 모두 통과해야 모의투자를 시작할 수 있다.
"""

import hashlib
import tempfile
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

from psycopg.types.json import Jsonb

from .. import cal, db
from ..config import KST, ROOT, Settings
from . import book
from .broker import PaperBroker, plain
from .sim import Clock, Killed, Sim
from .trader import Trader

DAY = date(2027, 3, 3)
FILES = ("src/stockdash/trade/broker.py", "src/stockdash/trade/book.py", "src/stockdash/trade/trader.py", "src/stockdash/kis.py", "src/stockdash/http.py", "db/014_paper.sql")
HOURS = {"regular": {"open": "09:00", "close": "15:30"}}
KEYS = {"kis_paper_app_key": "drill", "kis_paper_app_secret": "drill", "kis_paper_account": "00000000-01"}
LIMITS = (20_000_000, 1_000_000)


def code() -> str:
    """주문 코드의 해시. 훈련을 통과한 코드와 지금 코드가 같은지 본다."""
    h = hashlib.sha256()
    for f in FILES:
        h.update((ROOT / f).read_bytes())
    return h.hexdigest()


def results(conn) -> list[dict]:
    """훈련마다 지금 코드로 한 마지막 결과"""
    last = {r["name"]: r for r in conn.execute("SELECT DISTINCT ON (name) name, ok, detail, at FROM paper_drill WHERE code = %s ORDER BY name, id DESC", (code(),))}
    return [{"name": n, "ok": last[n]["ok"] if n in last else None, "detail": last[n]["detail"] if n in last else None, "at": last[n]["at"] if n in last else None} for n in DRILLS]


def missing(conn) -> list[str]:
    return [r["name"] for r in results(conn) if not r["ok"]]


def play(t: Trader, clock: Clock, end: datetime, idle: float = 60) -> None:
    """시계를 돌려 하루를 지나간다. 할 일이 없는 동안은 idle초씩 건너뛰되 정한 시각은 넘지 않는다."""
    day = cal.get(t.conn, end.date())
    stops = [day["open_at"] + timedelta(minutes=m) for m in (-50, -20, 0, 10, 15, 20)] + [day["close_at"] + timedelta(minutes=m) for m in (-20, -15, -11, 0, 10)] + [end]
    while clock.now() < end:
        wait, now = t.step(), clock.now()
        if wait >= 5 and not book.unfinished(t.conn):
            wait = min([idle, *((s - now).total_seconds() for s in stops if s > now)])
        clock.sleep(min(max(wait, 0.2), max(0.0, (end - now).total_seconds())))


# ───────────── 훈련장 ─────────────
class Room:
    """하루짜리 시장. 종목 넷, 오늘 살 계획과 팔 계획, 가짜 증권사와 진짜 주문 프로그램"""

    def __init__(self, conn, folder: Path, *, day: date = DAY, opens: str = "09:00", at: str = "08:35", limits: tuple[int, int] = LIMITS):
        self.conn, self.folder, self.day, self.limits = conn, folder, day, limits
        if not conn.execute("SELECT 1 FROM trading_calendar LIMIT 1").fetchone():
            days = [day + timedelta(n) for n in range(-45, 15)]
            cal.save_days(conn, {d: d.weekday() < 5 for d in days}, HOURS | {"override": [{"date": day, "open": opens, "close": "15:30", "source": "훈련"}]}, "훈련")
        self.clock = Clock(datetime.combine(day, time.fromisoformat(at), KST))
        self.sim = Sim(self.clock)
        self.rows: list[dict] = []
        self.no_buy: str | None = None
        self.trader = self.boot()

    def boot(self) -> Trader:
        """주문 프로그램을 켠다. 꺼졌다 켜진 것처럼 DB에 적힌 것만 가지고 시작한다."""
        settings = Settings(dsn="", state_dir=self.folder, **KEYS)
        t = Trader(self.conn, PaperBroker(settings, now=self.clock.now, **self.sim.http_kw()), now=self.clock.now, sleep=self.clock.sleep, planner=lambda *a: (self.rows, self.no_buy))
        t.recover()
        self.trader = t
        return t

    def stock(self, symbol: str, ask: int, bid: int, close: int | None = None, value: float = 1e11) -> None:
        name, close = f"훈련 {symbol}", close or bid
        self.sim.price[symbol], self.sim.names[symbol], self.sim.base[symbol] = (ask, bid), name, close
        db.save_master(self.conn, self.day, [{"symbol": symbol, "isin": f"KR7{symbol}000", "name": name, "market": "KOSPI", "group_code": "ST", "is_spac": False, "is_preferred": False, "is_halted": False,
                                              "is_delisting": False, "is_managed": False, "warn_code": "00", "overheat_code": "0", "listed_on": date(2010, 1, 4), "sector": None}])
        days = cal.open_days(self.conn, self.day - timedelta(days=45), self.day - timedelta(days=1))[-20:]
        db.save_prices(self.conn, [{"source": "DATA_GO_KR", "trade_date": d, "symbol": symbol, "name": name, "market": "KOSPI", "open": close, "high": close, "low": close, "close": close, "diff": 0,
                                    "volume": int(value / close), "value": int(value), "shares": 10_000_000, "ex_code": None} for d in days])

    def buy(self, symbol: str, cap: int, part: str = "OPEN") -> None:
        self.rows.append({"symbol": symbol, "side": "BUY", "name": f"훈련 {symbol}", "part": part, "rank": len(self.rows) + 1, "reasons": ["훈련"], "close": cap, "cap": cap, "detail": {}})

    def sell(self, symbol: str, part: str = "OPEN") -> None:
        self.rows.append({"symbol": symbol, "side": "SELL", "name": f"훈련 {symbol}", "part": part, "rank": len(self.rows) + 1, "reasons": ["훈련"], "close": 1, "detail": {}})

    def start(self) -> dict:
        book.start(self.conn, "drill", "훈련", "PRACTICE", *self.limits, {}, self.day, self.clock.now())
        return book.run_now(self.conn)

    def hold(self, symbol: str, qty: int, price: int) -> None:
        """며칠 전에 산 종목. 내 기록과 가짜 증권사에 똑같이 넣는다."""
        self.conn.execute("INSERT INTO paper_position (run_id, symbol, name, opened_on, qty, bought, buy_amount) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                          (book.run_now(self.conn)["id"], symbol, f"훈련 {symbol}", self.day - timedelta(days=5), qty, qty, qty * price))
        self.sim.held[symbol] = [qty, qty * price]

    def ask(self, kind: str, note: str | None = None, **body) -> None:
        """화면의 버튼을 누른다."""
        self.conn.execute("INSERT INTO paper_ask (kind, body, note, at) VALUES (%s, %s, %s, %s)", (kind, Jsonb(body), note, self.clock.now()))

    def until(self, hhmm: str) -> None:
        play(self.trader, self.clock, datetime.combine(self.day, time.fromisoformat(hhmm), KST))

    def orders(self) -> list[dict]:
        return self.conn.execute("SELECT * FROM paper_order ORDER BY id").fetchall()

    def fair(self) -> list[str]:
        """어떤 고장 뒤에도 참이어야 하는 것. 어긋난 것을 글로 돌려준다."""
        bad, mine, theirs = [], self.orders(), [o for o in self.sim.orders if not o.origin]
        numbers = [plain(o["broker_no"]) for o in mine if o["broker_no"]]
        if len(theirs) != len(numbers) or {plain(o.no) for o in theirs} != set(numbers):
            bad.append(f"증권사의 주문 {len(theirs)}건, 내 기록 {len(numbers)}건")
        for s in {o["symbol"] for o in mine}:
            for side in ("BUY", "SELL"):
                got = [o for o in mine if o["symbol"] == s and o["side"] == side]
                plan = max((o["qty"] for o in got), default=0)
                if sum(o["filled"] for o in got) > plan:
                    bad.append(f"{s} {side}: 계획보다 많이 체결")
        have = {h["symbol"]: h["qty"] for h in self.conn.execute("SELECT symbol, qty FROM paper_position WHERE closed_on IS NULL")}
        if have != {s: n for s, (n, _) in self.sim.held.items() if n}:
            bad.append("보유 수량이 다름")
        if left := book.unfinished(self.conn):
            bad.append(f"끝나지 않은 주문 {len(left)}건")
        return bad


@contextmanager
def room(dsn: str, **kw):
    """훈련만을 위한 빈 스키마. 끝나면 지운다."""
    name = f"paper_drill_{uuid.uuid4().hex[:12]}"
    with db.connect(dsn) as admin, tempfile.TemporaryDirectory() as folder:
        admin.execute(f"CREATE SCHEMA {name}")
        c = db.connect(dsn)
        try:
            c.execute(f"SET search_path = {name}")
            db.init_schema(c)
            yield Room(c, Path(folder), **kw)
        finally:
            c.close()
            admin.execute(f"DROP SCHEMA {name} CASCADE")


# ───────────── 여섯 가지 고장 ─────────────
def _two(r: Room) -> None:
    """하나를 팔고 둘을 사는 하루"""
    r.start()
    r.stock("0A0010", 40_050, 40_000)
    r.stock("0A0020", 12_010, 12_000)
    r.stock("0A0030", 8_010, 8_000)
    r.hold("0A0030", 100, 9_000)
    r.sell("0A0030")
    r.buy("0A0010", 40_500)
    r.buy("0A0020", 12_100)


def _need(ok: bool, text: str) -> None:
    if not ok:
        raise AssertionError(text)


def cut(r: Room) -> str:
    """주문을 낸 뒤 40초 동안 증권사와 끊긴다."""
    _two(r)
    r.sim.depth = {"0A0010": 10}
    a, b = (datetime.combine(r.day, time.fromisoformat(t), KST) for t in ("09:10:12", "09:10:52"))
    r.sim.down = lambda at: a <= at < b
    r.until("09:12")
    _need(book.state(r.conn)["reasons"] == ["증권사 연결 끊김"], "연결이 끊겼는데 멈추지 않음")
    before = len(r.orders())
    r.sim.depth = {"0A0010": 18}
    r.until("09:14")
    _need(len(r.orders()) == before, "멈춘 동안 새 주문을 보냄")
    r.ask("RELEASE", "연결을 확인했음")
    r.until("15:45")
    return f"끊긴 뒤 전체 정지, 다시 이어진 뒤 해제. 주문 {len(r.orders())}건 모두 확인"


def silent(r: Room) -> str:
    """주문은 들어갔는데 답이 오지 않는다. 한 번은 주문이 서버에 닿지도 않는다."""
    _two(r)
    r.sim.faults = [("order-cash", "답 없음"), ("order-cash", "끊김")]
    r.until("09:13")
    got = r.orders()
    _need(got[0]["status"] == "FILLED" and got[0]["broker_no"], "답을 못 받은 주문을 찾지 못함")
    _need(got[1]["status"] == "NEEDS_USER" and len(got) == 2, "닿지 않은 주문 뒤에 새 주문을 보냄")
    r.ask("NOT_SENT", order=got[1]["id"])
    r.until("15:45")
    return f"답 없는 주문은 내역에서 찾아 연결, 닿지 않은 주문은 확인 뒤 정리. 증권사 접수 {len(r.sim.orders)}건"


def partial(r: Room) -> str:
    """24주 가운데 10주, 다시 8주가 체결되고 남은 6주를 취소한다."""
    _two(r)
    r.sim.depth = {"0A0010": 10}
    r.until("09:12")
    r.sim.depth = {"0A0010": 18}
    r.until("15:45")
    o = next(o for o in r.orders() if o["symbol"] == "0A0010")
    _need((o["qty"], o["filled"], o["canceled"], o["status"]) == (24, 18, 6, "CANCELED"), f"수량이 다름: {o['qty']}주 가운데 {o['filled']}주 체결, {o['canceled']}주 취소")
    return "24주 가운데 18주 체결, 6주 취소. 보유 18주 일치"


def expired(r: Room) -> str:
    """주문하는 순간 토큰이 만료된다."""
    _two(r)
    r.sim.faults = [("order-cash", "EGW00123")]
    r.until("15:45")
    got = r.orders()
    _need(got[0]["status"] == "REJECTED" and r.sim.tokens == 2, "토큰을 새로 받지 않음")
    _need(any(o["side"] == "SELL" and o["status"] == "FILLED" for o in got), "두 번째 매도 시각에 다시 팔지 못함")
    return "거절된 주문은 다시 보내지 않고 토큰만 갱신. 매도는 다음 차례에 체결"


def busy(r: Room) -> str:
    """호출 한도를 넘었다는 답이 조회와 주문에서 한 번씩 온다."""
    _two(r)
    r.sim.faults = [("inquire-daily-ccld", "EGW00201"), ("order-cash", "EGW00201")]
    r.until("15:45")
    got = r.orders()
    _need(got[0]["status"] == "REJECTED" and sum(o["status"] == "FILLED" for o in got) == 3, "한도 초과 뒤 나머지 주문이 끝나지 않음")
    return "거절된 주문은 다시 보내지 않고 다음 차례에 처리"


def restart(r: Room) -> str:
    """주문을 보내기 직전과 직후에 프로그램이 꺼진다."""
    _two(r)
    r.sim.faults = [("order-cash", "꺼짐 뒤"), ("order-cash", "꺼짐 전")]
    died = 0
    while died < 2:
        try:
            r.until("09:20")
            break
        except Killed:
            died += 1
            r.boot()
            _need(r.orders()[-1]["status"] == "UNKNOWN", "다시 켠 뒤 답을 못 받은 주문으로 두지 않음")
    _need(died == 2, "프로그램이 꺼지지 않음")
    r.until("09:16")
    got = r.orders()
    _need(got[0]["status"] == "FILLED" and got[1]["status"] == "NEEDS_USER", "꺼지기 전 주문을 찾지 못함")
    r.ask("NOT_SENT", order=got[1]["id"])
    r.until("15:45")
    return f"두 번 꺼졌다 켜짐. 다시 보낸 주문 없음, 증권사 접수 {len(r.sim.orders)}건"


DRILLS: dict[str, Callable[[Room], str]] = {"통신 끊김": cut, "응답 없음": silent, "부분 체결": partial, "토큰 만료": expired, "호출 한도 초과": busy, "프로그램 재시작": restart}


def run(conn, dsn: str, now: datetime, only: list[str] | None = None) -> list[dict]:
    """훈련을 하고 결과를 적는다."""
    out, key = [], code()
    for name, play in DRILLS.items():
        if only and name not in only:
            continue
        with room(dsn) as r:
            try:
                text = play(r)
                bad = r.fair()
            except AssertionError as e:
                text, bad = "", [str(e)]
        row = {"name": name, "ok": not bad, "detail": "; ".join(bad) or text}
        conn.execute("INSERT INTO paper_drill (name, code, ok, detail, at) VALUES (%s, %s, %s, %s, %s)", (name, key, row["ok"], row["detail"], now))
        out.append(row)
    return out
