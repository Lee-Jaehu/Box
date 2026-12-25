"""장이 열린 동안 1분마다 대상 종목 전체의 현재가를 묻고, 조건에 맞는 종목을 그때 적는다. 주문은 하지 않는다.

30종목씩 묶어 물으므로 천 종목이 넘어도 1분에 40번쯤이다. 감지는 기록만 하고, 알림은 기준을 통과한 조건에만 건수로 보낸다.
"""

import logging
import time
from datetime import date, datetime, timedelta

import numpy as np
from psycopg.types.json import Jsonb

from .. import cal, db, feeds, mail
from ..config import redact
from ..http import ApiError
from ..jobs import Collector, NotReady, QualityError
from ..kis import Kis
from ..screen.store import Shelf
from . import spot
from .spot import Basis, Day

log = logging.getLogger("stockdash")

EVERY = timedelta(minutes=1)
READY = timedelta(minutes=30)          # 개장 전에 준비를 시작하는 때
OVER = timedelta(minutes=30)           # 마감하고 이때까지 종가를 받지 못하면 그날은 채점하지 않는다
REST = timedelta(minutes=10)           # 준비가 안 됐을 때 다시 해 보는 간격
SHARE = 0.5                            # 잔고·현재가 수집과 함께 돌므로 초당 호출 한도의 절반만 쓴다
ALERT_AFTER = 5
MAIL_EVERY = timedelta(minutes=30)
PAST = 20                              # 한 번에 되돌리는 거래일


# ───────────── 하루의 준비 ─────────────
def cube(conn):
    if Shelf().head(conn) is None:
        raise NotReady("조건 검색 자료가 아직 없습니다. `stockdash screen`이 먼저 끝나야 합니다")
    return Shelf().cube(conn, [], spot.NEEDS)


def prepare(c: Collector, day: dict) -> dict:
    """어젯밤 자료로 대상 종목과 기준값을 정해 적는다. 오늘 거래가 막힌 종목은 뺀다."""
    want = cal.prev_open(c.conn, day["trade_date"])
    q = cube(c.conn)
    if q.day(-1) != str(want):
        raise NotReady(f"{want}의 조건 검색 자료가 없습니다. 장중 감지를 시작하지 못합니다")
    b = spot.basis(q, q.T - 1)
    shut = {r["symbol"] for r in c.conn.execute("SELECT symbol FROM security_master WHERE as_of = %s AND (is_halted OR is_delisting OR is_managed)", (day["trade_date"],))}
    keep = np.array([s not in shut for s in b.symbols], dtype=bool)
    b = Basis([s for s, k in zip(b.symbols, keep, strict=True) if k], [n for n, k in zip(b.names, keep, strict=True) if k], b.adv[keep], b.vol[keep], b.top[keep], b.kosdaq[keep])
    if len(b.symbols) < spot.FEWEST:
        raise NotReady(f"대상 종목이 {len(b.symbols)}개뿐입니다")
    save_day(c.conn, b, day, want, True, c.now())
    return {"symbols": len(b.symbols), "calls": -(-len(b.symbols) // 30)}


# ───────────── 저장 ─────────────
def save_day(conn, b: Basis, day: dict, as_of: date, live: bool, at: datetime) -> None:
    conn.execute("INSERT INTO spot_day (day, as_of, live, open_at, close_at, symbols, names, basis, at) VALUES (%s, %s, %s, %s, %s, %s, %s, %b, %s)",
                 (day["trade_date"], as_of, live, day["open_at"], day["close_at"], b.symbols, b.names, b.pack(), at))


def save_bar(conn, day: date, slot: int, at: datetime, body: np.ndarray) -> None:
    conn.execute("INSERT INTO spot_bar (day, slot, at, got, body) VALUES (%s, %s, %s, %s, %b) ON CONFLICT DO NOTHING",
                 (day, slot, at, int(np.isfinite(body[0]).sum()), body.astype(np.float32).tobytes()))


def save_hits(conn, day: date, b: Basis, hits: list[spot.Hit], made: datetime | None = None) -> None:
    """made: 적은 때. 장중에는 감지한 때와 2분 넘게 벌어지면 DB가 막는다."""
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO spot_hit (day, rule, symbol, at, price, base, detail, made) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        [(day, h.rule, b.symbols[h.i], h.at, h.price, h.base, Jsonb(h.detail), made or h.at) for h in hits])


def load_day(conn, day: date) -> tuple[dict, Basis] | None:
    r = conn.cursor(binary=True).execute("SELECT * FROM spot_day WHERE day = %s", (day,)).fetchone()
    return r and (r, Basis.unpack(r["symbols"], r["names"], r["basis"]))


def load_bars(conn, day: date, n: int) -> tuple[list[int], list[datetime], np.ndarray]:
    """(칸, 시각, [칸, 가격·거래대금, 종목])"""
    rows = conn.cursor(binary=True).execute("SELECT slot, at, body FROM spot_bar WHERE day = %s ORDER BY slot", (day,)).fetchall()
    return [r["slot"] for r in rows], [r["at"] for r in rows], np.array([np.frombuffer(r["body"], dtype=np.float32).reshape(2, n) for r in rows], dtype=float).reshape(len(rows), 2, n)


def load_hits(conn, day: date, b: Basis) -> list[spot.Hit]:
    where = {s: i for i, s in enumerate(b.symbols)}
    return [spot.Hit(r["rule"], where[r["symbol"]], r["at"], r["price"], r["base"], r["detail"])
            for r in conn.execute("SELECT * FROM spot_hit WHERE day = %s ORDER BY at, rule, symbol", (day,))]


# ───────────── 마감 뒤 채점 ─────────────
SCORED = ("day", "rule", "symbol", "state", "entry_at", "entry", "r", "usual", "high", "low", "lead", "up_usual", "down_usual")


def settle(conn, day: date, at: datetime) -> dict:
    """그날의 감지를 채점하고, 장중에 본 날이 20거래일째면 조건마다 판정한다."""
    info, b = load_day(conn, day)
    slot, when, bars = load_bars(conn, day, len(b.symbols))
    want = spot.slots(info["open_at"], info["close_at"])
    if not slot or slot[-1] != want - 1:
        raise QualityError(f"{day}의 종가를 받지 못해 채점하지 않습니다")
    hits = load_hits(conn, day, b)
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(f"INSERT INTO spot_score ({', '.join(SCORED)}) VALUES ({', '.join(f'%({k})s' for k in SCORED)})",
                        [dict.fromkeys(SCORED) | {"day": day, "rule": h.rule, "symbol": b.symbols[h.i]} | x for h, x in zip(hits, spot.score(hits, when, bars[:, 0]), strict=True)])
        conn.execute("INSERT INTO spot_done (day, bars, want, hits, at) VALUES (%s, %s, %s, %s, %s)", (day, len(slot), want, len(hits), at))
        looked = look(conn, day, at) if info["live"] else 0
    return {"bars": len(slot), "want": want, "hits": len(hits), "looked": looked}


def look(conn, day: date, at: datetime) -> int:
    days = [r["day"] for r in conn.execute("SELECT day FROM spot_done JOIN spot_day USING (day) WHERE live ORDER BY day")]
    n, rest = divmod(len(days), spot.LOOK)
    if rest or not n:
        return 0
    rows = conn.execute("SELECT s.* FROM spot_score s JOIN spot_day USING (day) WHERE live").fetchall()
    for k in spot.RULES:
        r = spot.judge([x for x in rows if x["rule"] == k], n, days)
        conn.execute("INSERT INTO spot_look (rule, look, until, days, n, edge, se, p, level, recent, passed, at) VALUES "
                     "(%(rule)s, %(look)s, %(until)s, %(days)s, %(n)s, %(edge)s, %(se)s, %(p)s, %(level)s, %(recent)s, %(passed)s, %(at)s)", r | {"rule": k, "at": at})
    return n


def looks(conn) -> dict[str, list[dict]]:
    out = {k: [] for k in spot.RULES}
    for r in conn.execute("SELECT * FROM spot_look ORDER BY rule, look"):
        if r["rule"] in out:
            out[r["rule"]].append(r)
    return out


# ───────────── 장중 ─────────────
class Spotter:
    def __init__(self, c: Collector):
        self.c, self.conn = c, c.conn
        self.day: Day | None = None
        self.date: date | None = None
        self.retry: datetime | None = None
        self.slot, self.failures, self.mailed, self.untold = -1, 0, None, 0

    @property
    def kis(self) -> Kis:
        if not hasattr(self, "_kis"):
            self._kis = Kis(self.c.settings, now=self.c.now, share=SHARE, **{**self.c._http_kw, "attempts": 2})
        return self._kis

    def step(self) -> float:
        """한 번 돌고 다음까지 쉴 시간(초)을 돌려준다."""
        now = self.c.now()
        day = cal.get(self.conn, now.date())
        if not day["is_open"] or not day["open_at"] - READY <= now <= day["close_at"] + OVER or self._over(day["trade_date"]):
            return 60
        if self.date != day["trade_date"] and not self._open(day, now):
            return 60
        if now < day["open_at"]:
            return min(60, (day["open_at"] - now).total_seconds())
        if day["close_at"] <= now < day["close_at"] + spot.CLOSED:
            return (day["close_at"] + spot.CLOSED - now).total_seconds()
        try:
            self._look(day)
            self.failures = 0
        except ApiError as e:
            self.failures += 1
            text = redact(str(e), self.c.settings.secrets)
            log.error("장중 감지 시세 %s번째 실패: %s", self.failures, text)
            if self.failures == ALERT_AFTER:
                db.alert(self.conn, "ACTION", f"장중 감지의 시세를 받지 못하고 있습니다: {text[:200]}")
        after = self.c.now()
        return max(0.0, (now.replace(second=0, microsecond=0) + EVERY - after).total_seconds())

    def _over(self, day: date) -> bool:
        return self.conn.execute("SELECT 1 FROM spot_done WHERE day = %s", (day,)).fetchone() is not None

    def _open(self, day: dict, now: datetime) -> bool:
        """오늘의 대상을 정하거나, 껐다 켰으면 적어 둔 것에서 이어 간다."""
        if self.retry and now < self.retry:
            return False
        today = day["trade_date"]
        if load_day(self.conn, today) is None:
            if now >= day["close_at"]:
                return False
            if not self.c.run("spot", today, lambda: prepare(self.c, day)):
                self.retry = now + REST
                if now >= day["open_at"] and not self.conn.execute("SELECT 1 FROM alert_log WHERE message LIKE %s", (f"{today} 장중 감지%",)).fetchone():
                    db.alert(self.conn, "ACTION", f"{today} 장중 감지를 시작하지 못했습니다. 어젯밤의 조건 검색 자료를 확인하세요")
                return False
        info, b = load_day(self.conn, today)
        self.day = Day(b, info["open_at"], info["close_at"], {(h.rule, h.i) for h in load_hits(self.conn, today, b)})
        self.date, self.retry = today, None
        self.slot = self.conn.execute("SELECT coalesce(max(slot), -1) AS n FROM spot_bar WHERE day = %s", (today,)).fetchone()["n"]
        log.info("장중 감지 %s: %s종목", today, len(b.symbols))
        return True

    def _quotes(self) -> dict[str, np.ndarray]:
        """대상 종목의 지금 값. 묶음 하나가 실패하면 그 종목만 비우고, 세 번째 실패에서 이번 조회를 그만둔다."""
        symbols = self.day.b.symbols
        where, out = {s: i for i, s in enumerate(symbols)}, {k: np.full(len(symbols), np.nan) for k in spot.COLS}
        bad = 0
        for k in range(0, len(symbols), 30):
            try:
                rows = self.kis.quotes(symbols[k:k + 30])
            except ApiError:
                bad += 1
                if bad == 3 or len(symbols) <= 30:
                    raise
                continue
            for r in rows:
                if (i := where.get(r["symbol"])) is not None:
                    for k in spot.COLS:
                        out[k][i] = np.nan if r[k] is None else float(r[k])
        return out

    def _look(self, day: dict) -> None:
        q, at, today = self._quotes(), self.c.now(), day["trade_date"]
        hits = self.day.look(at, q)
        slot, over = spot.slot_at(day["open_at"], day["close_at"], at), at >= day["close_at"] + spot.CLOSED
        enough = np.isfinite(q["price"]).sum() >= spot.SEEN * len(q["price"])
        with self.conn.transaction():
            # 많이 빠진 시세는 남기지 않고 다음 조회로 채운다
            if enough and slot is not None and slot > self.slot:
                save_bar(self.conn, today, slot, at, np.stack([q["price"], q["value"]]))
                self.slot = slot
            save_hits(self.conn, today, self.day.b, hits, self.c.now())
        if hits:
            log.info("장중 감지 %s건", len(hits))
            self._tell(hits, at)
        if over and self.slot == slot:
            self.c.run("spot_score", today, lambda: settle(self.conn, today, at), once=True)

    def _tell(self, hits: list[spot.Hit], at: datetime) -> None:
        """기준을 통과한 조건의 감지만 건수로 메일을 보낸다. 30분에 한 번까지다."""
        good = {k for k, v in looks(self.conn).items() if spot.state(v) == "pass"}
        self.untold += sum(h.rule in good for h in hits)
        if not self.untold or not self.c.settings.mail_ready or self.mailed and at - self.mailed < MAIL_EVERY:
            return
        self.mailed, n, self.untold = at, self.untold, 0
        self.c.run("spot_mail", at.date(), lambda: {"sent": mail.send(self.c.settings, "장중 감지", f"장중 감지 {n}건이 기록됐습니다. 종목은 대시보드에서 확인하세요.\n")})

    def run(self) -> None:
        with db.lock(self.conn, "spot"):
            log.info("장중 감지를 시작합니다")
            while True:
                try:
                    wait = self.step()
                except cal.CalendarGap as e:
                    log.error("장중 감지: %s", e)
                    wait = 300
                time.sleep(wait)


# ───────────── 지난 날 되돌리기 ─────────────
def past(c: Collector, most: int) -> bool:
    """지난 거래일의 1분 봉을 받아 장중과 똑같이 돌려 본다. 하루에 종목마다 4번을 부르므로 장이 열린 동안에는 하지 않는다."""
    today = cal.get(c.conn, c.today)
    if today["is_open"] and today["open_at"] - READY <= c.now() <= today["close_at"] + OVER:
        raise RuntimeError("장이 열린 동안에는 시세 호출을 나눠 쓸 수 없습니다. 장이 끝난 뒤에 실행하세요")
    q = cube(c.conn)
    have = {str(r["day"]) for r in c.conn.execute("SELECT day FROM spot_day")}
    todo = [t for t in range(q.T - 1, max(q.first, 20), -1) if q.day(t) not in have][:most]
    with db.lock(c.conn, "spot_past"):
        for n, t in enumerate(todo, 1):
            day = cal.get(c.conn, date.fromisoformat(q.day(t)))
            if not c.run("spot_past", day["trade_date"], lambda day=day, t=t: rebuild(c, q, t, day)):
                return False
            print(f"{day['trade_date']} 되돌림 ({n}/{len(todo)})", flush=True)
    return True


def rebuild(c: Collector, q, t: int, day: dict) -> dict:
    b, d = spot.basis(q, t - 1), day["trade_date"]
    known = {r["symbol"]: r for r in c.conn.execute("SELECT DISTINCT ON (symbol) symbol, (close - diff)::float8 AS base, close::float8 AS close, value::float8 AS value FROM price_raw "
                                                    "WHERE trade_date = %s AND diff IS NOT NULL AND symbol = ANY(%s) ORDER BY symbol, source, revision DESC", (d, b.symbols))}
    # 봉의 시각은 그 1분이 시작한 때다. 값을 알 수 있던 것은 1분 뒤다
    minutes = [day["open_at"] + timedelta(minutes=k + 1) for k in range(int((day["close_at"] - day["open_at"]).total_seconds() // 60) + 1)]
    v = {k: np.full((len(minutes), len(b.symbols)), np.nan) for k in spot.COLS}
    failed, ratio = 0, []
    for i, s in enumerate(b.symbols):
        k = known.get(s)
        if k is None or not k["base"] or k["base"] <= 0:
            continue
        try:
            rows = feeds.minute_rows(c.kis, s, d, day["close_at"])
        except ApiError as e:
            failed += 1
            if e.code == "NETWORK" or failed > max(5, len(b.symbols) / 20):
                raise
            continue
        rows = {at + EVERY: r for at, r in rows.items() if day["open_at"] <= at <= day["close_at"]}
        if len(rows) < 30:                                                       # 거래가 멈췄거나 봉이 없는 날
            continue
        fill(v, i, minutes, rows, k["base"])
        if abs(v["price"][-1, i] / k["close"] - 1) > 0.01:                       # 봉의 끝이 종가와 다르면 다른 날이거나 다른 값이다
            for x in v.values():
                x[:, i] = np.nan
            continue
        ratio.append(v["value"][-1, i] / k["value"] if k["value"] else np.nan)
    got = int(np.isfinite(v["price"][-1]).sum())
    if got < spot.SEEN * len(b.symbols):
        raise QualityError(f"{d}: 대상 {len(b.symbols)}종목 가운데 {got}종목의 분봉만 쓸 수 있습니다")
    if not 0.7 <= (r := float(np.nanmedian(ratio))) <= 1.3:
        raise QualityError(f"{d}: 분봉을 더한 거래대금이 그날 거래대금의 {r:.2f}배입니다. 거래량의 뜻이 다른지 확인하세요")
    store(c.conn, b, day, date.fromisoformat(q.day(t - 1)), False, c.now(), minutes, v)
    return {"symbols": len(b.symbols), "got": got}


def fill(v: dict[str, np.ndarray], i: int, minutes: list[datetime], rows: dict[datetime, dict], base: float) -> None:
    """거래가 없던 분은 앞의 값을 잇는다. 처음 거래되기 전은 비워 둔다."""
    last, high, low, value = np.nan, -np.inf, np.inf, 0.0
    for k, at in enumerate(minutes):
        if r := rows.get(at):
            last, high, low = r["price"], max(high, r["high"]), min(low, r["low"])
            value += r["price"] * r["volume"]
        if value > 0:
            v["price"][k, i], v["high"][k, i], v["low"][k, i], v["value"][k, i], v["base"][k, i] = last, high, low, value, base


def store(conn, b: Basis, day: dict, as_of: date, live: bool, at: datetime, minutes: list[datetime], v: dict[str, np.ndarray], done: datetime | None = None) -> None:
    """하루를 통째로 돌려 적고 채점한다. 마지막 시각이 마감 전이면 채점하지 않는다."""
    with conn.transaction():
        save_day(conn, b, day, as_of, live, at)
        hits, where, bars = spot.replay(b, day["open_at"], day["close_at"], minutes, v)
        for slot, (t, body) in zip(where, bars, strict=True):
            save_bar(conn, day["trade_date"], slot, t, body)
        save_hits(conn, day["trade_date"], b, hits, None if live else at)
        if minutes[-1] >= day["close_at"] + spot.CLOSED:
            settle(conn, day["trade_date"], done or at)


# ───────────── 글로 보기와 단계 확인 ─────────────
def show(conn) -> None:
    from .spot_view import STATE, totals
    r = conn.execute("SELECT max(day) AS d FROM spot_day WHERE live").fetchone()["d"]
    rows = conn.execute("SELECT h.*, d.names[array_position(d.symbols, h.symbol)] AS name FROM spot_hit h JOIN spot_day d USING (day) WHERE day = %s ORDER BY at", (r,)).fetchall()
    print(f"[장중 감지] {r or '기록 없음'}, {len(rows)}건. 주문 신호가 아닙니다")
    for x in rows:
        print(f"  {x['at']:%H:%M} {x['symbol']} {x['name']}  {spot.RULES[x['rule']].name if x['rule'] in spot.RULES else x['rule']}, 당일 {x['detail']['ret']:+.1%}, 거래 배수 {x['detail']['times']:.1f}")
    for name, part in totals(conn).items():
        print(f"\n[{'장중 기록' if name == 'live' else '지난 분봉으로 되돌린 기록'}]")
        for k, v in part.items():
            print(f"  {spot.RULES[k].name}: 채점 {v['n']}건 ({v['days']}거래일)" + (f", 비용 빼고 {v['net']:+.2%}, 같은 때 산 전 종목 평균보다 {v['edge']:+.2%}p" if "net" in v else ""))
    print("\n[판정] " + ", ".join(f"{spot.RULES[k].name} {STATE[spot.state(v)]}" for k, v in looks(conn).items()))


def verify(conn, now: datetime, days: int = 20, out=print) -> bool:
    """장중에 빠짐없이 봤는지. 하루의 5분 시세가 90% 넘게 있고 채점까지 끝난 날만 센다."""
    first = conn.execute("SELECT min(day) AS d FROM spot_day WHERE live").fetchone()["d"]
    ended = [d for d in cal.open_days(conn, first, now.date()) if d < now.date() or now > cal.get(conn, d)["close_at"] + OVER][-days:] if first else []
    done = {r["day"]: r for r in conn.execute("SELECT f.* FROM spot_done f JOIN spot_day USING (day) WHERE live")}
    miss = [d for d in ended if d not in done or done[d]["bars"] < 0.9 * done[d]["want"]]
    good = len(ended) >= days and not miss
    out(f"{'✓' if good else '✗'} 최근 {len(ended)}거래일 가운데 빠짐없이 보지 못한 날 {len(miss)}일" + (f": {', '.join(map(str, miss[:5]))}" if miss else ""))
    out("\n이 단계를 끝내도 됩니다." if good else "\n아직 끝나지 않았습니다. ✗ 표시한 것을 먼저 해결하세요.")
    return good
