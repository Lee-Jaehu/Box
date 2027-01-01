"""고장 훈련. 가짜 증권사에 고장을 일으키고, 진짜 주문 프로그램과 감시 프로그램이 중복 주문도 수량 차이도 없이 빠져나오는지 본다.

두 프로그램의 코드나 표가 바뀌면 지난 통과는 쓸 수 없다. 모두 통과해야 모의투자를 시작할 수 있다.
"""

import tempfile
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .. import cal, db
from ..config import KST, Settings
from . import book
from .base import SILENT, Program, code
from .broker import PaperBroker, PaperReader, plain
from .guard import CLOCK, Guard
from .sim import Clock, Killed, Sim
from .trader import Trader

DAY = date(2027, 3, 3)
HOURS = {"regular": {"open": "09:00", "close": "15:30"}}
KEYS = {"kis_paper_app_key": "drill", "kis_paper_app_secret": "drill", "kis_paper_account": "00000000-01"}
LIMITS = (20_000_000, 1_000_000)


def results(conn) -> list[dict]:
    """훈련마다 지금 코드로 한 마지막 결과"""
    last = {r["name"]: r for r in conn.execute("SELECT DISTINCT ON (name) name, ok, detail, at FROM paper_drill WHERE code = %s ORDER BY name, id DESC", (code(),))}
    return [{"name": n, "ok": last[n]["ok"] if n in last else None, "detail": last[n]["detail"] if n in last else None, "at": last[n]["at"] if n in last else None} for n in DRILLS]


def missing(conn) -> list[str]:
    return [r["name"] for r in results(conn) if not r["ok"]]


def play(programs: Callable[[], list[Program]], clock: Clock, end: datetime, idle: float = 60) -> None:
    """시계를 돌려 하루를 지나간다. 켜져 있는 프로그램을 번갈아 한 걸음씩 돌린다.

    둘 다 할 일이 없는 동안은 idle초씩 건너뛰되 정한 시각은 넘지 않는다. 건너뛴 사이에도 켜져 있었으므로 소식을 새로 적는다.
    """
    due: dict[int, datetime] = {}
    day = None
    while (now := clock.now()) < end:
        on = programs()
        if day is None:
            day = cal.get(on[0].conn, end.date())
            stops = [day["open_at"] + timedelta(minutes=m) for m in (-50, -20, 0, 10, 15, 20)] + [day["close_at"] + timedelta(minutes=m) for m in (-20, -15, -11, 0, 10)] + [end]
        waits = []
        for p in on:
            if due.get(id(p), now) <= clock.now():
                wait = p.step()
                due[id(p)] = clock.now() + timedelta(seconds=max(wait, 0.2))
                waits.append(wait)
        now = clock.now()
        quiet = min(waits, default=0) >= 5 and len(waits) == len(on) and not book.unfinished(on[0].conn)
        to = min([now + timedelta(seconds=idle), *(s for s in stops if s > now)]) if quiet else min(due[id(p)] for p in on)
        clock.sleep(max(0.0, (min(to, end) - now).total_seconds()))
        if quiet:
            due.clear()
            for p in on:
                p.beat()


# ───────────── 훈련장 ─────────────
class Room:
    """하루짜리 시장. 종목 넷, 오늘 살 계획과 팔 계획, 가짜 증권사, 진짜 주문 프로그램과 감시 프로그램"""

    def __init__(self, conn, folder: Path, *, dsn: str | None = None, day: date = DAY, opens: str = "09:00", at: str = "08:35", limits: tuple[int, int] = LIMITS):
        self.dsn = dsn
        self.conn, self.folder, self.day, self.limits = conn, folder, day, limits
        if not conn.execute("SELECT 1 FROM trading_calendar LIMIT 1").fetchone():
            days = [day + timedelta(n) for n in range(-45, 15)]
            cal.save_days(conn, {d: d.weekday() < 5 for d in days}, HOURS | {"override": [{"date": day, "open": opens, "close": "15:30", "source": "훈련"}]}, "훈련")
        self.clock = Clock(datetime.combine(day, time.fromisoformat(at), KST))
        self.sim = Sim(self.clock)
        self.rows: list[dict] = []
        self.no_buy: str | None = None
        self.guard: Guard | None = self.boot_guard()
        self.trader: Trader | None = self.boot()

    def boot(self, conn=None) -> Trader:
        """주문 프로그램을 켠다. 꺼졌다 켜진 것처럼 DB에 적힌 것만 가지고 시작한다."""
        self.trader = Trader(conn or self.conn, PaperBroker(self._keys(), now=self.clock.now, **self.sim.http_kw()), now=self.clock.now, sleep=self.clock.sleep, planner=lambda *a: (self.rows, self.no_buy))
        self.trader.start()
        return self.trader

    def boot_guard(self) -> Guard:
        self.guard = Guard(self.conn, PaperReader(self._keys(), now=self.clock.now, **self.sim.http_kw()), now=self.clock.now, sleep=self.clock.sleep)
        self.guard.start()
        return self.guard

    def _keys(self) -> Settings:
        return Settings(dsn="", state_dir=self.folder, **KEYS)

    def link(self):
        """같은 훈련장에 붙은 다른 DB 연결"""
        c = db.connect(self.dsn)
        c.execute(f"SET search_path = {self.conn.execute('SELECT current_schema() AS s').fetchone()['s']}")
        return c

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
        book.adjust(self.conn, book.run_now(self.conn), symbol, qty, self.clock.now())
        self.conn.execute("UPDATE paper_adjust SET applied_at = at WHERE applied_at IS NULL")
        self.sim.held[symbol] = [qty, qty * price]

    def ask(self, kind: str, note: str | None = None, **body) -> None:
        """화면의 버튼을 누른다."""
        self.conn.execute("INSERT INTO paper_ask (kind, body, note, at) VALUES (%s, %s, %s, %s)", (kind, Jsonb(body), note, self.clock.now()))

    def until(self, hhmm: str) -> None:
        play(lambda: [p for p in (self.trader, self.guard) if p], self.clock, datetime.combine(self.day, time.fromisoformat(hhmm), KST))

    def orders(self) -> list[dict]:
        return self.conn.execute("SELECT * FROM paper_order ORDER BY id").fetchall()

    def fair(self) -> list[str]:
        """어떤 고장 뒤에도 참이어야 하는 것. 어긋난 것을 글로 돌려준다."""
        # 사람이 낸 주문은 해제할 때 확인한 것만 뺀다
        seen = {r["no"] for r in self.conn.execute("SELECT body->>'no' AS no FROM paper_event WHERE kind = 'STRANGER'")}
        bad, mine, theirs = [], self.orders(), [o for o in self.sim.orders if not o.origin and o.no not in seen]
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
            yield Room(c, Path(folder), dsn=dsn, **kw)
        finally:
            c.close()
            admin.execute(f"DROP SCHEMA {name} CASCADE")


# ───────────── 1~6: 증권사와 주문 프로그램의 고장 ─────────────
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


# ───────────── 7~18: 두 프로그램 사이와 사람, 시계, 시장 ─────────────
def _at(r: Room, hhmm: str) -> datetime:
    return datetime.combine(r.day, time.fromisoformat(hhmm), KST)


def _state(r: Room) -> tuple[str, list[str]]:
    s = book.state(r.conn)
    return s["state"], s["reasons"]


def alone(r: Room) -> str:
    """첫 주문 25초 전에 감시가 꺼진다."""
    _two(r)
    r.until("09:09:35")
    r.guard, off = None, r.clock.now()
    r.until("09:18")
    sent = [o["sent_at"] for o in r.orders() if o["sent_at"]]
    _need(all(t - off <= SILENT for t in sent), "감시가 꺼진 지 30초 뒤에 주문을 보냄")
    _need(len(sent) < 3, "감시가 꺼진 동안 주문이 모두 나감")
    r.boot_guard()
    before = len(sent)
    r.until("15:45")
    after = [o for o in r.orders() if o["sent_at"] and o["sent_at"] > off + SILENT]
    _need(len(r.sim.sent) == before + len(after) and _state(r)[0] == "OK", "감시를 다시 켠 뒤 이어지지 않음")
    return f"꺼진 뒤 30초 안에 {before}건, 그 뒤로는 다시 켤 때까지 0건"


def stops(r: Room) -> str:
    """주문을 보내기 직전에, 보낸 직후에, DB가 확인하고 증권사에 닿기 전에 한 번씩 긴급 정지를 누른다."""
    _two(r)
    r.sim.depth = {"0A0010": 0, "0A0020": 5}
    r.sim.on = [("order-cash", "뒤", lambda: r.sim.on.append(("inquire-psbl-order", "뒤", lambda: r.ask("HALT"))))]          # 매도가 나간 다음, 첫 매수의 금액을 묻는 순간
    r.until("09:12")
    got = r.orders()
    _need(_state(r) == ("FULL_HALT", ["직접 정지"]) and got[-1]["status"] == "NOT_SENT" and len(r.sim.sent) == 1, "보내기 직전에 누른 정지를 지나침")
    r.ask("RELEASE", "훈련을 이어 감")
    r.sim.on = [("order-cash", "뒤", lambda: r.ask("HALT"))]
    r.until("09:14")
    o = r.orders()[-1]
    _need(o["status"] == "CANCELED" and book.events(r.conn, o["id"], "CANCEL")[0] - o["sent_at"] <= timedelta(seconds=10), "보낸 직후에 누른 정지가 주문을 취소하지 않음")
    r.ask("RELEASE", "훈련을 이어 감")
    r.sim.on = [("order-cash", "전", lambda: r.ask("HALT"))]
    r.until("09:16")
    o = r.orders()[-1]
    _need((o["symbol"], o["filled"], o["canceled"]) == ("0A0020", 5, o["qty"] - 5) and o["status"] == "CANCELED", "DB가 확인한 뒤에 누른 정지가 남은 수량을 취소하지 않음")
    n = len(r.sim.sent)
    r.until("15:45")
    _need(len(r.sim.sent) == n, "멈춘 뒤 새 주문을 보냄")
    return "직전에 누르면 보내지 않음, 확인 뒤나 직후에 누르면 바로 취소하고 체결된 5주는 보유로 기록"


def by_hand(r: Room) -> str:
    """장중에 사람이 증권사 앱에서 다른 종목을 산다."""
    _two(r)
    r.until("09:05")
    r.sim.by_hand("0A0020", "BUY", 3, 12_010)
    r.until("09:18")
    _need(_state(r)[0] == "FULL_HALT" and "프로그램 밖의 주문 발견" in _state(r)[1] and not r.sim.sent, "내가 보내지 않은 주문을 지나침")
    r.sim.by_hand("0A0020", "SELL", 3, 12_000)
    r.ask("RELEASE", "앱에서 산 것을 되팔았음")
    r.until("15:45")
    _need(_state(r)[0] == "OK", "되돌린 뒤에도 풀리지 않음")
    return "첫 주문 전에 전체 정지, 되팔아 수량을 맞춘 뒤 해제"


def crossing(r: Room) -> str:
    """취소 요청이 가는 사이에 하나는 일부, 하나는 모두 체결된다."""
    _two(r)
    r.sim.depth = {"0A0010": 10, "0A0020": 0}
    r.sim.on = [("order-rvsecncl", "전", lambda: r.sim.depth.update({"0A0010": 18, "0A0020": 10_000}))]
    r.until("15:45")
    a, b = ([o for o in r.orders() if o["symbol"] == s][-1] for s in ("0A0010", "0A0020"))
    _need((a["filled"], a["canceled"], a["status"]) == (18, 6, "CANCELED"), "취소와 함께 체결된 수량을 놓침")
    _need(b["filled"] == b["qty"] and b["status"] == "FILLED", "취소 전에 모두 체결된 주문을 놓침")
    return f"취소 직전에 체결된 8주와 {b['qty']}주 모두 보유로 기록"


def cutoff(r: Room) -> str:
    """주문을 보낸 직후 주문 프로그램의 DB 연결이 끊긴다."""
    _two(r)
    other = r.link()
    r.boot(other)
    r.sim.on = [("order-cash", "뒤", other.close)]
    try:
        r.until("09:12")
        raise AssertionError("DB가 끊겼는데 주문 프로그램이 계속 동작함")
    except psycopg.OperationalError:
        pass
    _need(len(r.sim.sent) == 1 and r.orders()[-1]["status"] == "SENT", "보낸 주문을 적어 두지 않음")
    r.boot()
    _need(r.orders()[-1]["status"] == "UNKNOWN", "다시 켠 뒤 답을 못 받은 주문으로 두지 않음")
    r.until("15:45")
    _need(r.orders()[0]["status"] == "FILLED" and len(r.sim.sent) == 3, "보낸 주문을 찾지 못했거나 다시 보냄")
    return "보낸 주문을 내역에서 찾아 연결, 다시 보낸 주문 없음"


def torn(r: Room) -> str:
    """주문 내역을 이어 읽는 중간에 20초 동안 끊긴다."""
    _two(r)
    r.sim.page = 1
    a, b = _at(r, "09:10:08"), _at(r, "09:10:28")
    r.sim.torn = lambda at: a <= at < b
    r.until("09:12")
    rows = r.conn.execute("SELECT at, ok FROM paper_recon WHERE at >= %s ORDER BY id", (a,)).fetchall()
    _need(r.sim.tore > 0, "이어 읽는 중에 끊기지 않음")
    _need(not any(x["at"] < b for x in rows), "끝까지 읽지 못했는데 대조 결과를 적음")
    _need(bool(rows) and all(x["ok"] for x in rows), "다시 이어진 뒤 맞춰 보지 않음")
    r.until("15:45")
    return f"끝까지 읽지 못한 {r.sim.tore}번은 대조 기록 없음, 이어진 뒤 일치"


def ending(r: Room) -> str:
    """매도가 나간 다음, 매수 전에 운용 종료를 요청한다."""
    _two(r)
    r.sim.on = [("order-cash", "뒤", lambda: r.ask("END"))]
    r.until("15:45")
    got = r.orders()
    _need([(o["side"], o["status"]) for o in got] == [("SELL", "FILLED")], "종료를 요청한 뒤 매수를 보냄")
    _need(book.run_now(r.conn) is None, "모두 판 뒤에도 끝나지 않음")
    return "매도는 체결, 매수 2종목은 보내지 않음, 마감 뒤 종료"


def clock(r: Room) -> str:
    """이 기계의 시계가 5초 느리다. 바로잡은 뒤에는 5초 빠르다."""
    _two(r)
    r.sim.skew = 5
    r.until("09:12")
    _need(_state(r) == ("BUY_HALT", [CLOCK]), "시계가 느린데 매수를 멈추지 않음")
    _need([(o["side"], o["status"]) for o in r.orders()] == [("SELL", "FILLED")], "매수를 보냈거나 매도를 멈춤")
    r.sim.skew = 0
    r.until("09:16")
    _need(_state(r)[0] == "OK", "시계가 맞는데 풀리지 않음")
    r.sim.skew = -5
    r.until("09:30")
    _need(_state(r) == ("BUY_HALT", [CLOCK]), "시계가 빠른데 매수를 멈추지 않음")
    r.until("15:45")
    return "어긋난 동안 매수 정지, 매도는 계속. 맞으면 저절로 해제"


def late(r: Room) -> str:
    """주문의 답이 없고, 30초 뒤에야 주문 내역에 나타난다."""
    _two(r)
    r.sim.faults = [("order-cash", "늦은 접수")]
    r.until("09:10:25")
    _need(len(r.orders()) == 1 and r.orders()[0]["status"] == "UNKNOWN", "답을 모르는 동안 새 주문을 보냄")
    r.until("15:45")
    got = r.orders()
    _need(got[0]["status"] == "FILLED" and len(r.sim.orders) == 3, "늦게 나타난 주문을 찾지 못했거나 다시 보냄")
    return "나타날 때까지 새 주문 0건, 나타난 뒤 같은 주문으로 연결"


def lag(r: Room) -> str:
    """체결이 잔고에 늦게 나타난다. 오전에는 3초, 오후에는 2분."""
    r.start()
    for s, price in (("0A0010", 40_000), ("0A0020", 12_000), ("0A0030", 8_000)):
        r.stock(s, price + 10 if price < 20_000 else price + 50, price)
    r.buy("0A0010", 40_500)
    r.buy("0A0020", 12_100, "CLOSE")
    r.buy("0A0030", 8_100, "CLOSE")
    r.sim.lag = 3
    r.until("15:00")
    _need(_state(r)[0] == "OK" and r.orders()[0]["status"] == "FILLED", "잔고가 3초 늦은 것을 수량이 다른 것으로 봄")
    r.sim.lag, r.sim.stale = 120, {"0A0030"}
    r.until("15:11:30")
    _need(_state(r) == ("FULL_HALT", ["보유 수량 불일치"]), "잔고가 기록과 다른데 멈추지 않음")
    r.sim.stale, n = set(), len(r.orders())
    r.ask("RELEASE", "아직 잔고가 늦음")
    r.until("15:12")
    _need(_state(r)[0] == "FULL_HALT" and len(r.orders()) == n, "수량이 다른데 풀리거나 주문을 보냄")
    r.sim.lag = 0
    r.ask("RELEASE", "잔고가 맞는 것을 확인")
    r.until("15:45")
    _need(_state(r)[0] == "OK" and len(r.orders()) == n + 1, "잔고가 맞은 뒤 이어지지 않음")
    return "3초 늦으면 다시 보고 계속, 2분 늦으면 전체 정지. 다시 맞을 때까지 해제 거절, 새 주문 0건"


def deploy(r: Room) -> str:
    """주문이 나가는 중에 감시 프로그램만 새 버전으로 바뀐다."""
    _two(r)
    r.sim.on = [("order-cash", "뒤", lambda: setattr(r.guard, "code", "새 버전"))]
    r.until("09:14")
    _need(len(r.sim.sent) == 1 and r.orders()[0]["status"] == "FILLED", "버전이 다른데 새 주문을 보냄")
    r.boot_guard()
    r.until("15:45")
    _need(len(r.sim.sent) == 3, "버전을 맞춘 뒤 이어지지 않음")
    return "보낸 주문은 끝까지 확인, 버전이 같아질 때까지 새 주문 0건"


def market(r: Room) -> str:
    """개장이 한 시간 늦춰지고, 살 종목 하나가 아침에 거래정지된다."""
    _two(r)
    r.until("08:50")
    r.conn.execute("UPDATE trading_calendar SET open_at = open_at + interval '1 hour', close_at = close_at + interval '1 hour' WHERE trade_date = %s", (r.day,))
    r.sim.price["0A0010"] = (0, 0)                   # 거래정지된 종목은 호가가 없다
    r.until("10:09")
    _need(not r.orders(), "늦춰진 개장 전에 주문을 만듦")
    r.until("16:45")
    got = r.orders()
    _need({o["symbol"] for o in got} == {"0A0020", "0A0030"} and all(o["status"] == "FILLED" for o in got), "거래정지된 종목을 주문했거나 나머지를 주문하지 못함")
    return "바뀐 개장 시각 10분 뒤부터 주문, 거래정지 종목은 주문 0건"


DRILLS: dict[str, Callable[[Room], str]] = {
    "통신 끊김": cut, "응답 없음": silent, "부분 체결": partial, "토큰 만료": expired, "호출 한도 초과": busy, "프로그램 재시작": restart,
    "감시 꺼짐": alone, "전송 순간의 긴급 정지": stops, "앱에서 직접 산 주문": by_hand, "취소와 체결 겹침": crossing, "전송 직후 DB 끊김": cutoff,
    "내역 조회 중단": torn, "매도 뒤 종료 요청": ending, "시계 오차": clock,
    "30초 늦은 접수": late, "잔고 반영 지연": lag, "주문 중 버전 교체": deploy, "개장 변경과 거래정지": market}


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
