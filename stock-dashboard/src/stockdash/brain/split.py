"""장중 움직임 나누기. 전일 종가부터 지금까지의 수익률을 1분마다 시장, 업종, 확인된 요소, 설명되지 않는 몫으로 나눈다.

    실제 = 시장 몫 + 업종 몫 + 확인된 요소의 몫 + 설명되지 않는 몫
    평소의 몇 배(z) = 설명되지 않는 몫 ÷ (하루 고유 변동 × √그 시각까지 쌓이는 변동의 몫)

계수는 어제까지의 자료로만 잰다. 받지 못한 값을 0으로 채우지 않고, 나누지 못한 까닭을 적는다. AI를 쓰지 않는다.
"""

import logging
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from .. import account, cal, feeds, pins, us, views
from ..config import redact
from ..http import ApiError
from ..jobs import Collector, QualityError
from ..prices import StaleData, load_prices, with_factors
from . import catalog as cat
from . import data, view
from .live import THRESHOLD, threshold

log = logging.getLogger("stockdash")

MOST = 30                              # 지켜보는 종목
FIT_DAYS, SD_DAYS, NEED = 250, 60, 120 # 업종 민감도, 고유 변동을 재는 거래일. 이보다 적으면 나누지 않는다
QUIET = timedelta(minutes=10)          # 개장 뒤 이만큼은 부르지 않는다
COOL = timedelta(minutes=60)           # 같은 종목을 다시 부르기까지
A_DAY = 3                              # 종목마다 하루에 부르는 횟수
FRESH = timedelta(seconds=60)          # 이보다 오래된 가격은 나누지 않는다
STEPS = 78                             # 하루를 나눈 칸
KEEP = timedelta(days=120)             # 1분 기록을 두는 날
WATCH_FOR = timedelta(minutes=2)       # 화면이 이 시간 안에 찾은 종목만 '지금 보는 종목'이다
LIVE = ("USDKRW", "USDJPY")            # 장중에 1분마다 받는 요소. 나머지 국내 값은 저녁에야 안다


def watching(conn, now: datetime) -> list[str]:
    """보유 종목, 지금 화면에서 보는 종목, 관심종목 순서로 30개. 보유 종목은 빼지 않는다."""
    a = account.load_now(conn)
    held = [h["symbol"] for h in a["body"]["holdings"]] if a else []
    seen = [r["symbol"] for r in conn.execute("SELECT symbol FROM quote_watch WHERE touched_at > %s ORDER BY touched_at DESC LIMIT %s",
                                              (now - WATCH_FOR, MOST))]
    return [*dict.fromkeys([*held, *seen, *(p["symbol"] for p in pins.load(conn) if not p["us"])])][:max(MOST, len(held))]


# ───────────── 1. 계수: 아침에 한 번, 어제까지의 자료로 ─────────────
def _ols(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """절편을 뺀 계수"""
    return np.linalg.lstsq(np.column_stack([np.ones(len(y)), x]), y, rcond=None)[0][1:]


def fit(conn, symbol: str, day: date) -> dict | str:
    """그날 쓸 계수. 잴 수 없으면 까닭을 글로 돌려준다."""
    if old := conn.execute("SELECT * FROM move_fit WHERE symbol = %s AND day = %s", (symbol, day)).fetchone():
        return old
    last = conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE trade_date < %s", (day,)).fetchone()["d"]
    if last is None or last < cal.prev_open(conn, day):
        return "어제 종가를 아직 받지 못했어요"
    try:
        df = with_factors(load_prices(conn, last, since=last - timedelta(days=420), symbols=[symbol]))
    except (StaleData, ValueError):
        return "지난 시세가 비어 있어요"
    if df.empty or df["trade_date"].iloc[-1].date() != last:
        return "어제 거래가 없던 종목이에요"
    r = pd.Series((df["close"] / df["base"] - 1).to_numpy(), df["trade_date"].dt.date)
    index_code = "KOSDAQ" if df["market"].dropna().iloc[-1:].tolist() == ["KOSDAQ"] else "KOSPI"
    index = views.index_closes(conn, index_code, 420)
    index = index[[d <= last for d in index.index]]
    if index.empty or index.index[-1] != last:
        return "어제 지수를 아직 받지 못했어요"
    m = index.pct_change().iloc[1:]
    days = [d for d in m.index if d in r.index][-FIT_DAYS:]
    if len(days) < NEED:
        return f"시세가 {NEED}거래일보다 짧은 종목이에요"
    r, m = r[days].to_numpy(), m[days].to_numpy()

    known = conn.execute("SELECT s.grp, s.market, s.betas FROM factor_stock s JOIN factor_run f ON f.id = s.run_id WHERE s.symbol = %s AND f.as_of < %s "
                         "ORDER BY s.run_id DESC LIMIT 1", (symbol, day)).fetchone()
    betas = {k: b for k, (b, _) in known["betas"].items()} if known else {}
    x = np.zeros((len(days), 0))
    if betas:
        found = data.drivers(conn, pd.DatetimeIndex(pd.to_datetime(days)))
        x = np.column_stack([found.get(k, np.full(len(days), np.nan)) for k in betas])
    b = np.array([*betas.values()])
    market = float(known["market"]) if known else float(_ols(r, m)[0])
    left = r - market * m - np.nan_to_num(x) @ b                    # 시장과 요소로 설명되지 않는 몫

    code = conn.execute("SELECT sector FROM security_master WHERE symbol = %s AND as_of <= %s AND sector IS NOT NULL ORDER BY as_of DESC LIMIT 1",
                        (symbol, day)).fetchone()
    sector = {"sector_code": None, "sector": None, "sector_market": None, "sector_betas": None}
    if code:
        closes = pd.Series({k["d"]: k["close"] for k in conn.execute("SELECT trade_date AS d, close FROM sector_daily WHERE code = %s AND trade_date <= %s "
                                                                     "ORDER BY 1", (code["sector"], last))}, dtype=float)
        s = closes.reindex(index.index).pct_change(fill_method=None)[days].to_numpy()
        ok = np.isfinite(s) & np.isfinite(x).all(axis=1)
        if ok.sum() < NEED or not np.isfinite(s[-1]):
            return "업종 지수의 지난 값이 모자라요"
        # 업종 지수에서 시장과 요소를 따라간 부분을 빼야 같은 움직임을 두 번 세지 않는다
        g = _ols(s[ok], np.column_stack([m[ok], x[ok]]))
        own = s - g[0] * m - np.nan_to_num(x) @ g[1:]
        c = own[ok] - own[ok].mean()
        beta = float(np.clip(c @ left[ok] / (c @ c), 0, 2)) if c @ c > 0 else 0.0
        left = left - beta * np.nan_to_num(own)
        sector = {"sector_code": code["sector"], "sector": beta, "sector_market": float(g[0]),
                  "sector_betas": Jsonb({k: float(v) for k, v in zip(betas, g[1:], strict=True)})}
    sd = float(np.sqrt(np.mean(left[-SD_DAYS:] ** 2)))
    if not sd > 1e-5:
        return "거의 움직이지 않는 종목이에요"
    row = {"symbol": symbol, "day": day, "as_of": last, "index_code": index_code, "grp": known["grp"] if known else None, "market": market,
           "betas": Jsonb(betas), **sector, "sd": sd, "n": len(days)}
    conn.execute(f"INSERT INTO move_fit ({', '.join(row)}) VALUES ({', '.join(f'%({k})s' for k in row)}) ON CONFLICT DO NOTHING", row)
    return conn.execute("SELECT * FROM move_fit WHERE symbol = %s AND day = %s", (symbol, day)).fetchone()


# ───────────── 2. 나누기 ─────────────
def share_at(share: list[float], at: datetime, day: dict) -> float:
    """개장부터 at까지 쌓이는 변동의 몫. 밤사이의 몫이 들어 있어 개장 때도 0이 아니다."""
    t = (at - day["open_at"]) / (day["close_at"] - day["open_at"])
    return float(np.interp(t * STEPS, np.arange(STEPS + 1), share))


def divide(f: dict, total: float, index: dict[str, float], sectors: dict[str, float], factors: dict[str, float | None], usual: float | None) -> dict:
    """한 종목의 한 순간. index와 sectors에 없는 값이 필요하면 나누지 않는다. 더하면 언제나 실제 움직임이 된다."""
    out = {"total": total, "index_move": index.get(f["index_code"]), "sector_move": sectors.get(f["sector_code"]) if f["sector_code"] else None,
           "market": None, "sector": None, "factors": {}, "factor_sum": None, "rest": None, "z": None, "why": None}
    lost = [cat.DRIVER[k].name for k in LIVE if k in f["betas"] and factors.get(k) is None]
    if out["index_move"] is None:
        return out | {"why": "지수를 받지 못했어요"}
    if f["sector_code"] and out["sector_move"] is None:
        return out | {"why": "업종 지수를 받지 못했어요"}
    if lost:
        return out | {"why": f"{view.josa(lost[0], '을', '를')} 받지 못했어요"}
    x = {k: v for k in f["betas"] if (v := factors.get(k)) is not None}
    parts = {k: {"move": v, "effect": f["betas"][k] * v} for k, v in x.items()}
    market, factor_sum = f["market"] * out["index_move"], sum(p["effect"] for p in parts.values())
    sector = 0.0
    if f["sector_code"]:
        sector = f["sector"] * (out["sector_move"] - f["sector_market"] * out["index_move"] - sum(f["sector_betas"].get(k, 0) * v for k, v in x.items()))
    rest = total - market - sector - factor_sum
    return out | {"market": market, "sector": sector, "factors": parts, "factor_sum": factor_sum, "rest": rest, "z": rest / (f["sd"] * usual ** 0.5) if usual else None}


def crossed(row: dict, sd: float, usual: float, at: datetime, day: dict, today: list[dict], limit: float = THRESHOLD) -> bool:
    """이유를 찾아야 하는 순간인가. today는 이 종목이 오늘 이미 넘은 순간들이고 새것이 앞이다."""
    if row["z"] is None or abs(row["z"]) < limit or abs(row["rest"]) <= sd or not day["open_at"] + QUIET <= at <= day["close_at"]:
        return False
    if not today:
        return True
    # 넘은 채로 머물러 있는 것은 같은 움직임이다. 한 시간 안에는 문턱만큼, 그 뒤에는 하루 고유 변동만큼 더 움직여야 새 일로 본다
    more = abs(row["rest"] - today[0]["rest"])
    return len(today) < A_DAY and more > (limit * sd * usual ** 0.5 if at - today[0]["at"] < COOL else sd)


def night_moves(conn, day: date, now: datetime) -> dict[str, float | None]:
    """밤사이에 정해진 요소(미국 지수, 금리, 유가)의 변화. 지난밤 값이 아직이면 '변화 없음'이 아니라 모르는 것이다."""
    want = us.settled(now).date()
    last = {r["series"]: r["d"] for r in conn.execute("SELECT series, max(obs_date) AS d FROM macro_latest WHERE obs_date < %s GROUP BY 1", (day,))}
    found = view.moves(conn, day)
    return {k: v for k, v in found.items() if (d := cat.DRIVER[k]).before and v is not None
            and max((last[s] for s in d.series if s in last), default=date.min) >= want}


class Minute:
    """장중에 1분마다 한 번. 받지 못한 출처는 그 출처가 필요한 종목만 나누지 못하게 한다."""

    def __init__(self, c: Collector):
        self.c, self.conn = c, c.conn
        self.day, self.fits, self.night, self.night_at = None, {}, {}, None
        self.fx = {s.id: s for s in feeds.load_series() if s.id in LIVE}
        self.failed: list[str] = []

    def step(self, day: dict, now: datetime) -> list[int]:
        """나눈 것을 적고, 문턱을 넘은 순간의 번호를 돌려준다."""
        today = day["trade_date"]
        if self.day != today:
            self.day, self.fits, self.night_at = today, {}, None
        if self.night_at is None or now - self.night_at > timedelta(minutes=30):      # 늦게 들어온 자료가 있으면 그때부터 나눈다
            self.night, self.night_at = night_moves(self.conn, today, now), now
            self.fits = {s: f for s, f in self.fits.items() if not isinstance(f, str)}
        for s in watching(self.conn, now):
            if s not in self.fits:
                self.fits[s] = fit(self.conn, s, today)
        quotes = [q for q in views.quotes(self.conn, list(self.fits)).values() if q["trade_date"] == today and now - q["at"] <= FRESH]
        if not quotes:
            return []
        self.failed = []
        index, sectors = {}, {}
        for market in sorted({f["index_code"] for f in self.fits.values() if not isinstance(f, str)}):
            if got := self._try(market, lambda m=market: feeds.sectors(self.c.kis, m)):
                index[market] = got[feeds.INDEX_CODES[market]]
                sectors |= got
        factors = {**self.night, **self._rates(today)}
        shape = self.conn.execute("SELECT share FROM move_shape WHERE as_of < %s ORDER BY as_of DESC LIMIT 1", (today,)).fetchone()
        usual = share_at(shape["share"], now, day) if shape else None
        closes = {r["symbol"]: float(r["close"]) for r in self.conn.execute(
            "SELECT DISTINCT ON (symbol) symbol, close FROM price_raw WHERE symbol = ANY(%s) AND trade_date < %s ORDER BY symbol, trade_date DESC, source, revision DESC",
            ([q["symbol"] for q in quotes], today))}
        found = []
        for q in quotes:
            total, f = float(q["price"] / q["base"] - 1), self.fits[q["symbol"]]
            if isinstance(f, str):
                row = _undivided(total, f)
            elif q["volume"] <= 0:
                row = _undivided(total, "오늘 거래가 없어요")
            elif abs(float(q["base"]) / closes[q["symbol"]] - 1) > 1e-6:
                row = _undivided(total, "오늘은 기준가가 바뀐 날이라 나누지 않아요")
            else:
                row = divide(f, total, index, sectors, factors, usual)
            if (n := save(self.conn, q["symbol"], now, q["price"], row, f, usual, day)):
                found.append(n)
        return found

    def _try(self, name: str, ask):
        try:
            return ask()
        except ApiError as e:
            self.failed.append(name)
            log.error("%s의 장중 값을 받지 못했습니다: %s", name, redact(str(e), self.c.settings.secrets))
            return None

    def _rates(self, today: date) -> dict[str, float]:
        """환율이 어제 값에서 움직인 비율. 쓰는 종목이 있을 때만 묻는다."""
        need = {k for f in self.fits.values() if not isinstance(f, str) for k in f["betas"]} & self.fx.keys()
        out = {}
        for k in sorted(need):
            old = self.conn.execute("SELECT value::float8 AS v FROM macro_latest WHERE series = %s AND obs_date BETWEEN %s AND %s ORDER BY obs_date DESC LIMIT 1",
                                    (k, today - timedelta(days=data.STALE_OBS), today - timedelta(days=1))).fetchone()
            now = self._try(self.fx[k].name, lambda k=k: feeds.fx_now(self.c.kis, self.fx[k])) if old else None
            if now and abs(now / old["v"] - 1) < 0.1:       # 하루에 10%가 넘으면 자리수나 심볼이 다른 것이다
                out[k] = float(np.log(now / old["v"]))
        return out


def _undivided(total: float, why: str) -> dict:
    return {"total": total, "index_move": None, "sector_move": None, "market": None, "sector": None, "factors": {}, "factor_sum": None, "rest": None, "z": None, "why": why}


def save(conn, symbol: str, at: datetime, price, row: dict, f: dict | str, usual: float | None, day: dict) -> int | None:
    """1분 기록을 적고, 문턱을 넘었으면 move에도 적어 번호를 돌려준다."""
    args = {**row, "symbol": symbol, "at": at, "price": price, "factors": Jsonb(row["factors"])}
    conn.execute("INSERT INTO move_minute (symbol, at, price, total, index_move, sector_move, market, sector, factors, factor_sum, rest, z, why) VALUES (%(symbol)s, %(at)s, "
                 "%(price)s, %(total)s, %(index_move)s, %(sector_move)s, %(market)s, %(sector)s, %(factors)s, %(factor_sum)s, %(rest)s, %(z)s, %(why)s) ON CONFLICT DO NOTHING", args)
    if row["z"] is None:
        return None
    past = conn.execute("SELECT at, rest FROM move WHERE symbol = %s AND at >= %s AND at < %s ORDER BY at DESC", (symbol, day["open_at"], at)).fetchall()
    limit = threshold(conn)
    if not crossed(row, f["sd"], usual, at, day, past, limit):
        return None
    r = conn.execute("INSERT INTO move (symbol, at, total, market, sector, factors, factor_sum, rest, z, sd, threshold) VALUES (%(symbol)s, %(at)s, %(total)s, %(market)s, "
                     "%(sector)s, %(factors)s, %(factor_sum)s, %(rest)s, %(z)s, %(sd)s, %(threshold)s) ON CONFLICT DO NOTHING RETURNING id",
                     {**args, "sd": f["sd"], "threshold": limit}).fetchone()
    return r and r["id"]


# ───────────── 3. 저녁에 한 번: 업종 지수의 종가, 하루의 길, 쌓이는 변동의 몫 ─────────────
def nightly(c: Collector) -> bool:
    ok = c.run("sector_daily", c.today, lambda: sector_closes(c))
    ok &= c.run("day_path", c.today, lambda: paths(c))
    ok &= c.run("move_shape", c.today, lambda: shape(c.conn, c.today))
    c.conn.execute("DELETE FROM move_minute WHERE at < %s", (c.now() - KEEP,))
    return ok


def sector_closes(c: Collector) -> dict:
    """업종마다 마지막으로 받은 날의 뒤부터. 처음에는 계수를 잴 만큼 거슬러 받는다."""
    codes = [r["sector"] for r in c.conn.execute("SELECT DISTINCT sector FROM security_master WHERE as_of = (SELECT max(as_of) FROM security_master) "
                                                 "AND sector IS NOT NULL ORDER BY 1")]
    if not codes:
        raise QualityError("종목 파일에 업종이 없습니다. `stockdash prep`을 먼저 실행하세요")
    have = {r["code"]: r["d"] for r in c.conn.execute("SELECT code, max(trade_date) AS d FROM sector_daily GROUP BY 1")}
    end = _last_close(c)
    saved, empty = 0, []
    for code in codes:
        rows = c.kis.index_bars(code, have[code] + timedelta(days=1) if code in have else end - timedelta(days=400), end) if have.get(code, date.min) < end else []
        if not rows and code not in have:
            empty.append(code)
        with c.conn.transaction(), c.conn.cursor() as cur:
            cur.executemany("INSERT INTO sector_daily (code, trade_date, close) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                            [(code, r["trade_date"], float(r["close"])) for r in rows if r["close"]])
        saved += len(rows)
    if len(empty) > len(codes) / 4:
        raise QualityError(f"업종 {len(codes)}개 중 {len(empty)}개의 지수가 비었습니다. 업종 코드가 다를 수 있습니다: {', '.join(empty[:5])}")
    return {"sectors": len(codes), "saved": saved, "empty": empty}


def _last_close(c: Collector) -> date:
    """종가가 정해진 마지막 거래일"""
    day = cal.get(c.conn, c.today)
    return c.today if day["is_open"] and c.now() > day["close_at"] + timedelta(minutes=10) else cal.prev_open(c.conn, c.today)


def paths(c: Collector) -> dict:
    """지켜보는 종목의 하루 길. 30종목이 안 되면 거래대금이 큰 종목으로 채운다. 처음에는 60거래일이라 10분 넘게 걸린다."""
    end = c.conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE trade_date <= %s", (_last_close(c),)).fetchone()["d"]
    if end is None:
        raise QualityError("시세가 없습니다")
    who = watching(c.conn, c.now())
    who += [r["symbol"] for r in c.conn.execute("SELECT symbol FROM (SELECT DISTINCT ON (symbol) symbol, value FROM price_raw WHERE trade_date = %s ORDER BY symbol, source, "
                                                "revision DESC) x WHERE NOT symbol = ANY(%s) ORDER BY value DESC NULLS LAST, symbol LIMIT %s", (end, who, max(0, MOST - len(who))))]
    days = {r["trade_date"]: r for r in c.conn.execute("SELECT * FROM trading_calendar WHERE is_open AND trade_date <= %s ORDER BY trade_date DESC LIMIT %s", (end, SD_DAYS))}
    have = {(r["symbol"], r["trade_date"]) for r in c.conn.execute("SELECT symbol, trade_date FROM day_path WHERE trade_date = ANY(%s)", (list(days),))}
    price = {(r["symbol"], r["trade_date"]): r for r in c.conn.execute(
        "SELECT DISTINCT ON (symbol, trade_date) symbol, trade_date, close::float8 AS close, (close - diff)::float8 AS base FROM price_raw WHERE symbol = ANY(%s) "
        "AND trade_date = ANY(%s) AND diff IS NOT NULL AND volume > 0 ORDER BY symbol, trade_date, source, revision DESC", (who, list(days)))}
    todo = [k for k in price if k not in have and price[k]["base"] > 0]
    odd = []
    for symbol, d in todo:
        bars = feeds.minute_bars(c.kis, symbol, d, days[d]["close_at"])
        p, path = price[symbol, d], path_of(bars, days[d], price[symbol, d]["base"])
        if path is None or abs(p["base"] * np.exp(path[-1]) / p["close"] - 1) > 0.01:     # 봉의 끝이 그날 종가와 다르면 다른 날이거나 다른 값이다
            odd.append(f"{symbol} {d}")
            continue
        c.conn.execute("INSERT INTO day_path (symbol, trade_date, path) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (symbol, d, path))
    if len(odd) > max(5, len(todo) / 5):
        raise QualityError(f"분봉 {len(todo)}일치 중 {len(odd)}일치를 쓸 수 없습니다: {', '.join(odd[:3])}")
    c.conn.execute("DELETE FROM day_path WHERE trade_date < %s", (end - timedelta(days=200),))
    return {"symbols": len(who), "saved": len(todo) - len(odd), "odd": odd[:20]}


def path_of(bars: dict[datetime, float], day: dict, base: float) -> list[float] | None:
    """칸마다 그때까지의 마지막 가격. 개장 때 봉이 없으면 처음 거래된 가격을 쓴다."""
    at = sorted(t for t in bars if day["open_at"] <= t <= day["close_at"])
    if len(at) < 30:
        return None
    step = (day["close_at"] - day["open_at"]) / STEPS
    where = np.searchsorted([t.timestamp() for t in at], [(day["open_at"] + k * step).timestamp() for k in range(STEPS + 1)], side="right") - 1
    return [float(np.log(bars[at[max(i, 0)]] / base)) for i in where]


def shape(conn, day: date) -> dict:
    """그 시각까지의 변동 ÷ 하루의 변동. 같은 날 함께 움직인 몫은 빼고, 많이 움직이는 종목이 결과를 정하지 않게 종목마다 크기를 맞춘다."""
    rows = conn.execute("SELECT symbol, trade_date, path FROM day_path WHERE trade_date <= %s AND trade_date > (SELECT min(d) FROM (SELECT DISTINCT trade_date AS d FROM day_path "
                        "WHERE trade_date <= %s ORDER BY 1 DESC LIMIT %s) x) - 1", (day, day, SD_DAYS)).fetchall()
    df = pd.DataFrame(rows, columns=["symbol", "trade_date", "path"])
    days = df["trade_date"].nunique()
    if len(df) < 300 or days < 20:
        raise QualityError(f"하루의 길이 {len(df)}개({days}거래일)뿐입니다. 300개와 20거래일이 모여야 합니다")
    v = np.array(df["path"].tolist())
    v = v - pd.DataFrame(v).groupby(df["trade_date"]).transform("mean").to_numpy()
    size = pd.Series(v[:, -1] ** 2).groupby(df["symbol"]).transform("mean").to_numpy()
    use = size > 0
    total = (v[use] ** 2 / size[use, None]).mean(axis=0)
    share = np.maximum.accumulate(total) / total.max()             # 뒤로 갈수록 줄어드는 우연을 없앤다. 큰 z가 거짓으로 나오지 않는 쪽이다
    share[-1] = 1.0
    if share[0] <= 0.001:
        raise QualityError("개장 때의 변동이 0입니다. 분봉의 시각을 확인하세요")
    conn.execute("INSERT INTO move_shape (as_of, share, rows, days) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING", (day, [round(float(x), 6) for x in share], int(use.sum()), days))
    return {"rows": int(use.sum()), "days": days, "open": round(float(share[0]), 3), "noon": round(float(share[STEPS // 2]), 3)}


# ───────────── 4. 단계를 끝내도 되는지 ─────────────
def verify(conn, days: int = 20, out=print) -> bool:
    """B단계가 끝났다는 증거: 합이 늘 실제와 같고, 지켜보는 종목을 모두 합쳐 이유를 찾은 일이 하루 두 번을 넘지 않는다."""
    rows = conn.execute("SELECT (at AT TIME ZONE 'Asia/Seoul')::date AS d, count(DISTINCT symbol) AS symbols, count(*) AS n, count(rest) AS good, count(z) AS sized, "
                        "max(abs(total - market - sector - factor_sum - rest)) AS gap FROM move_minute GROUP BY 1 ORDER BY 1 DESC LIMIT %s", (days,)).fetchall()
    if not rows:
        out("나눈 기록이 없습니다. 장중에 `stockdash watch`가 돌아야 합니다")
        return False
    since = rows[-1]["d"]
    found = {r["d"]: r for r in conn.execute(
        "SELECT (m.at AT TIME ZONE 'Asia/Seoul')::date AS d, count(*) AS n, count(*) FILTER (WHERE e.verdict = '찾음') AS yes, count(*) FILTER (WHERE e.verdict = '짐작') AS maybe, "
        "count(*) FILTER (WHERE e.verdict = '못 찾음') AS no FROM move m LEFT JOIN LATERAL (SELECT verdict FROM explanation WHERE move_id = m.id ORDER BY id DESC LIMIT 1) e ON true "
        "WHERE m.at >= %s::date AT TIME ZONE 'Asia/Seoul' GROUP BY 1", (since,))}
    out("날짜        종목  나눈 비율  이유를 찾은 일  찾음  짐작  못 찾음")
    for r in reversed(rows):
        f = found.get(r["d"], {"n": 0, "yes": 0, "maybe": 0, "no": 0})
        out(f"{r['d']}  {r['symbols']:4}  {r['good'] / r['n']:8.1%}  {f['n']:12}  {f['yes']:4}  {f['maybe']:4}  {f['no']:6}")
    gap, a_day = max((r["gap"] or 0) for r in rows), sum(f["n"] for f in found.values()) / len(rows)
    vain = sum(f["no"] for f in found.values()) / len(rows)
    share = sum(r["good"] for r in rows) / sum(r["n"] for r in rows)
    out(f"\n합과 실제의 가장 큰 차이 {gap:.1e}, 나눈 비율 {share:.1%}, 하루 평균 {a_day:.1f}번 찾고 그중 {vain:.1f}번은 이유가 없었습니다 (문턱 {threshold(conn):g}배)")
    peak = [r["z"] for r in conn.execute("SELECT max(abs(z)) AS z FROM move_minute WHERE z IS NOT NULL AND at >= %s::date AT TIME ZONE 'Asia/Seoul' "
                                         "GROUP BY symbol, (at AT TIME ZONE 'Asia/Seoul')::date", (since,))]
    out("문턱을 바꾸면 하루에 한 번이라도 넘는 종목: " + ", ".join(f"{t:g}배 {sum(p >= t for p in peak) / len(rows):.1f}개" for t in (3, 3.5, 4, 4.5, 5)))
    good = len(rows) >= days and gap < 1e-9 and vain <= 2 and share >= 0.95
    out("\n이 단계를 끝내도 됩니다." if good else f"\n아직 끝나지 않았습니다. {days}거래일이 모이고, 95% 넘게 나누고, 이유가 없던 일이 하루 2번 이하여야 합니다.")
    return good
