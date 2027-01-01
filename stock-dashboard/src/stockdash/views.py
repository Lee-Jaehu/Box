"""화면에 보낼 자료. DB만 읽는다. 어떤 용어를 붙일지도 여기서 정해 id로 보낸다(screens/terms.json)."""

import json
import math
from datetime import date, datetime, time, timedelta

import pandas as pd

from . import account, cal, scorecard, us
from .config import KST, ROOT
from .costs import Costs
from .prices import StaleData, adjust, load_prices

TERMS = json.loads((ROOT / "screens" / "terms.json").read_text(encoding="utf-8"))
STALE_AFTER = timedelta(seconds=60)
MOVE = 0.10                            # 떡상·떡락
BURST = 2.0                            # 거래량 터짐: 앞 20일 평균의 배수
MINOR = ("소유상황보고서", "소유주식변동신고서")   # 임원·대주주 지분 보고. 너무 잦아 화면에서 뺀다


def num(v, digits: int | None = None):
    """JSON에 넣을 수. NaN은 빈 값으로 보낸다."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    v = float(v)
    return round(v, digits) if digits is not None else int(v) if v.is_integer() else v


# ───────────── 가격 ─────────────
def last_day(conn) -> date | None:
    return conn.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"]


def history(conn, symbols: list[str], back: int) -> tuple[pd.DataFrame, date | None]:
    """최근 back일의 수정주가와 '마지막 종가 날짜'. 오늘 현재가가 있으면 live 행으로 붙인다."""
    end = last_day(conn)
    if end is None or not symbols:
        return pd.DataFrame(), end
    since = end - timedelta(days=back)
    try:
        df = load_prices(conn, end, since=since, symbols=symbols)
    except StaleData:  # 공식 시세가 이틀 넘게 비었다. 이어지는 날까지만 보여주고 todo에서 알린다
        end = conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE source = 'DATA_GO_KR'").fetchone()["d"]
        if end is None:
            return pd.DataFrame(), None
        df = load_prices(conn, end, since=since, symbols=symbols)
    if df.empty:
        return df, end
    df["live"] = False
    rows = [
        {"symbol": q["symbol"], "trade_date": pd.Timestamp(q["trade_date"]), "open": float(q["open"] or 0),
         "high": float(q["high"] or 0), "low": float(q["low"] or 0), "close": float(q["price"]),
         "diff": float(q["price"] - q["base"]), "volume": float(q["volume"]), "value": float(q["value"] or 0),
         "live": True}
        for q in quotes(conn, symbols).values()
        # 바로 앞 거래일의 종가가 없으면 기준가 차이를 권리 변동으로 잘못 읽으므로 붙이지 않는다
        if q["trade_date"] > end and q["volume"] > 0 and _prev_open(conn, q["trade_date"]) == end]
    if rows:
        df = pd.concat([df, pd.DataFrame(rows)], ignore_index=True)
    return adjust(df, df["trade_date"].max().date()), end


def _prev_open(conn, day: date) -> date | None:
    try:
        return cal.prev_open(conn, day)
    except cal.CalendarGap:
        return None


def quotes(conn, symbols: list[str]) -> dict[str, dict]:
    return {r["symbol"]: r for r in conn.execute("SELECT * FROM quote_now WHERE symbol = ANY(%s)", (symbols,))}


def changes(conn, symbols: list[str]) -> dict[str, float]:
    """종목 → 전일 대비 등락률. 현재가가 마지막 종가보다 오래됐으면 종가의 등락률을 쓴다."""
    out = {r["symbol"]: (r["d"], float(r["close"]) / float(r["close"] - r["diff"]) - 1) for r in conn.execute(
        "SELECT DISTINCT ON (symbol) symbol, trade_date AS d, close, diff FROM price_raw WHERE symbol = ANY(%s) "
        "ORDER BY symbol, trade_date DESC, source = 'DATA_GO_KR' DESC, revision DESC", (symbols,)) if r["diff"] is not None and r["close"] > r["diff"]}
    for s, q in quotes(conn, symbols).items():
        if q["base"] > 0 and (s not in out or q["trade_date"] >= out[s][0]):
            out[s] = (q["trade_date"], float(q["price"] / q["base"]) - 1)
    return {s: num(v, 6) for s, (_, v) in out.items()}


def bars(df: pd.DataFrame) -> list[dict]:
    return [{"d": r.trade_date.date().isoformat(), "o": num(r.open, 2), "h": num(r.high, 2), "l": num(r.low, 2),
             "c": num(r.close, 2), "v": num(r.volume, 0), "live": bool(r.live)} for r in df.itertuples()]


# ───────────── 시장 ─────────────
def index_closes(conn, code: str = "KOSPI", count: int = 400) -> pd.Series:
    rows = conn.execute(
        "SELECT DISTINCT ON (trade_date) trade_date, close::float8 AS close FROM index_raw WHERE index_code = %s "
        "ORDER BY trade_date DESC, revision DESC LIMIT %s", (code, count)).fetchall()
    return pd.Series({r["trade_date"]: r["close"] for r in reversed(rows)}, dtype=float)


def market(conn, days: int = 60) -> dict:
    c = index_closes(conn, count=days + 60)
    ma20, ma60 = c.rolling(20).mean(), c.rolling(60).mean()
    breadth = {r["trade_date"]: r for r in conn.execute("SELECT * FROM breadth_daily")}
    rows = [{"d": d.isoformat(), "c": num(c[d], 2), "ma20": num(ma20[d], 2),
             "above": _share(breadth.get(d))} for d in c.index[-days:]]
    out = {"as_of": None, "mood": None, "align": None, "above": None, "surge": None, "plunge": None, "rows": rows}
    if len(c) < 60:
        return out
    d = c.index[-1]
    b, up = breadth.get(d), ma20[d] > ma60[d]
    above = _share(b)
    out |= {"as_of": d.isoformat(), "align": "up" if up else "down", "above": above}
    if b:
        out |= {"surge": b["surge"], "plunge": b["plunge"]}
        # 비율을 모르면 분위기도 정하지 않는다
        out["mood"] = "bull" if c[d] > ma20[d] and up and above >= 60 else \
            "bear" if c[d] < ma20[d] and not up and above <= 40 else "flat"
    return out


def _share(b: dict | None) -> int | None:
    return round(b["above20"] / b["universe"] * 100) if b and b["universe"] else None


# ───────────── 보유 종목 ─────────────
def floor_text(price: float) -> str:
    """산 가격대. 23,950원 → 2만 3천 층"""
    p = int(price)
    if p >= 10_000:
        man, chun = divmod(p, 10_000)
        return f"{man}만{f' {chun // 1000}천' if chun >= 1000 else ''} 층"
    return f"{p // 1000}천 층" if p >= 1000 else f"{p}원 층"


def holdings(conn, costs: Costs) -> dict | None:
    now = account.load_now(conn)
    if not now:
        return None
    a, at = now["body"], now["at"].astimezone(KST)
    symbols = [h["symbol"] for h in a["holdings"]]
    df, _ = history(conn, symbols, 60)
    qs = quotes(conn, symbols)
    groups = {r["symbol"]: r["group_code"] for r in conn.execute(
        "SELECT symbol, group_code FROM security_master WHERE as_of = (SELECT max(as_of) FROM security_master) "
        "AND symbol = ANY(%s)", (symbols,))}
    limits = restrictions(conn, symbols)
    stops = {r["symbol"]: r for r in conn.execute("SELECT symbol, stop_price, opened_on FROM position "
                                                  "WHERE closed_on IS NULL")}
    opened = cal.open_days(conn, min(x["opened_on"] for x in stops.values()), at.date()) if stops else []
    rows = []
    for h in a["holdings"]:
        s, group = h["symbol"], groups.get(h["symbol"])
        own = df[df["symbol"] == s] if len(df) else df
        base = _base(own, qs.get(s), at.date())
        bought_all_today = h["bought_today"] >= h["qty"]
        start = h["avg"] if bought_all_today else base
        net = costs.net(h["qty"], h["cost"], h["price"], group)
        change = round(h["price"] / base - 1, 9) if base else None
        labels = ["win" if net >= 0 else "stuck"]
        if net >= 0 and base and h["bought_today"] == 0 and costs.net(h["qty"], h["cost"], base, group) < 0:
            labels.append("rescue")
        if change is not None and abs(change) >= MOVE:
            labels.append("surge" if change > 0 else "plunge")
        stop = stops.get(s)
        rows.append({
            "symbol": s, "name": h["name"], "qty": h["qty"], "avg": num(h["avg"], 2), "cost": h["cost"],
            "price": h["price"], "value": h["value"], "pnl": h["pnl"],
            "diff": num(h["price"] - base, 2) if base else None, "change": num(change, 6),
            "today": round(h["qty"] * (h["price"] - start)) if start else None,
            "net": round(net), "net_pct": num(net / h["cost"], 6) if h["cost"] else None,
            "even_pct": num(costs.even_price(h["qty"], h["cost"], group) / h["price"] - 1, 6) if h["price"] else None,
            "stop": num(stop["stop_price"]) if stop else None,
            "days": sum(d >= stop["opened_on"] for d in opened) if stop else None,
            "labels": labels, "floor": floor_text(h["avg"]) if net < 0 else None,
            "limits": limits.get(s, []), "bars": bars(own.tail(21)) if len(own) else [],
        })
    rows.sort(key=lambda r: -r["value"])
    known = [r["today"] for r in rows]
    return {
        "at": at.isoformat(), "total": a["total"], "stock": a["stock"], "cash": a["cash"], "cost": a["cost"],
        "today": sum(known) if None not in known else None, "net": sum(r["net"] for r in rows),
        "net_pct": num(sum(r["net"] for r in rows) / a["cost"], 6) if a["cost"] else None,
        "rows": rows, "checks": account.check(a),
    }


def _base(own: pd.DataFrame, q: dict | None, day: date) -> float | None:
    """잔고를 받은 날의 기준가. 권리락일에는 어제 종가와 다르므로 증권사가 준 기준가를 먼저 쓴다."""
    if q and q["trade_date"] == day:
        return float(q["base"])
    if not len(own):
        return None
    last = own.iloc[-1]
    return float(last["base"] if last["trade_date"].date() == day else last["close"])


def restrictions(conn, symbols: list[str]) -> dict[str, list[str]]:
    return {r["symbol"]: r["reasons"] for r in conn.execute(
        "SELECT DISTINCT ON (symbol) symbol, blocked, reasons FROM restriction WHERE symbol = ANY(%s) "
        "ORDER BY symbol, id DESC", (symbols,)) if r["blocked"]}


# ───────────── 성적 ─────────────
def performance(conn) -> dict:
    days = account.series(conn)
    out = {"days": len(days), "from": None, "seed": None, "cum": None, "kospi": None, "weekly": [],
           "equity": [{"d": d["date"].isoformat(), "v": d["total"]} for d in days],
           "unexplained": [{"d": d["date"].isoformat(), "amount": d["unexplained"]} for d in days if d["unexplained"]]}
    if days:
        out |= {"from": days[0]["date"].isoformat(), "seed": days[0]["total"] + sum(d["flow"] for d in days)}
    if len(days) > 1:
        out |= {"cum": num(account.chain([d["ret"] for d in days[1:]]), 6),
                "kospi": num(account.chain([d["kospi"] for d in days[1:]]), 6),
                "weekly": [{"from": w["from"].isoformat(), "to": w["to"].isoformat(), "mine": num(w["mine"], 6),
                            "kospi": num(w["kospi"], 6)} for w in account.weekly(days)]}
    return out


# ───────────── 종목 ─────────────
def search(conn, q: str) -> list[dict]:
    """이름, 코드, 줄임말로 찾는다. 빈 말이면 보유 종목을 준다. 미국 주식은 가진 것만 나온다."""
    q = q.strip()
    abroad = [{"symbol": s, "name": h["name"], "held": True, "us": True} for s, h in us.held(conn).items()
              if not q or s.startswith(q.upper()) or q.upper() in h["name"].upper()]
    if not q:
        now = account.load_now(conn)
        held = now["body"]["holdings"] if now else []
        return [{"symbol": h["symbol"], "name": h["name"], "held": True, "us": False} for h in held] + abroad
    code = TERMS["aliases"].get(q, "")
    like = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute("""
        SELECT symbol, name FROM security_master WHERE as_of = (SELECT max(as_of) FROM security_master)
          AND group_code IN ('ST', 'FS', 'DR', 'RT', 'IF')
          AND (symbol = %(code)s OR symbol LIKE %(q)s || '%%' OR name ILIKE '%%' || %(q)s || '%%')
        ORDER BY symbol = %(code)s DESC, name ILIKE %(q)s || '%%' DESC, length(name), symbol LIMIT 12""",
                        {"q": like, "code": code}).fetchall()
    return (abroad + [{**r, "held": False, "us": False} for r in rows])[:12]


def name_of(conn, symbol: str) -> str | None:
    r = conn.execute("SELECT name FROM security_master WHERE symbol = %s ORDER BY as_of DESC LIMIT 1",
                     (symbol,)).fetchone() or conn.execute(
        "SELECT name FROM price_raw WHERE symbol = %s AND name IS NOT NULL ORDER BY trade_date DESC LIMIT 1",
        (symbol,)).fetchone()
    return r["name"] if r else None


def chart(conn, symbol: str, days: int, now: datetime) -> dict | None:
    name = name_of(conn, symbol)
    if name is None:
        return None
    df, as_of = history(conn, [symbol], 520)
    q = quotes(conn, [symbol]).get(symbol)
    out = _blank(symbol, name) | {
        "as_of": as_of.isoformat() if as_of else None, "events": events(conn, symbol, days),
        "limits": restrictions(conn, [symbol]).get(symbol, []), "closes": {}}
    if len(df):
        done = _trend(out, df.reset_index(drop=True), days, 0)
        out["closes"] = {t.date(): float(c) for t, c in zip(done["trade_date"], done["close"], strict=True)}
        out["value20"] = num(done["value"].tail(20).mean(), 0) if len(done) >= 20 else None
        if len(done) > 20:
            a, b, k = done["trade_date"].iloc[-21].date(), done["trade_date"].iloc[-1].date(), index_closes(conn)
            out["kospi20"] = num(k[b] / k[a] - 1, 6) if a in k.index and b in k.index else None
    if q:
        out["price"] = {"price": num(q["price"]), "diff": num(q["price"] - q["base"]),
                        "change": num(q["price"] / q["base"] - 1, 6), "day": q["trade_date"].isoformat()}
        out |= {"quote_at": q["at"].astimezone(KST).isoformat(), "quote_late": is_late(q["at"], now, session(conn, now)[1])}
    closed = [b for b in out["bars"] if not b["live"]]
    if closed and (not q or closed[-1]["d"] > q["trade_date"].isoformat()):
        last = df[~df["live"]].iloc[-1]
        out["price"] = {"price": num(last["close"]), "diff": num(last["close"] - last["base"]),
                        "change": num(last["close"] / last["base"] - 1, 6), "day": closed[-1]["d"]}
        out |= {"quote_at": None, "quote_late": False}
    return _moved(out)


def us_chart(conn, symbol: str, days: int, now: datetime) -> dict | None:
    """미국 주식 차트. 국내와 같은 모양이고 가격은 달러다. 가진 적이 없는 종목은 자료가 없다."""
    own = us.held(conn).get(symbol)
    saved = conn.execute("SELECT at, bars FROM us_bars WHERE symbol = %s", (symbol,)).fetchone()
    if not own and not saved:
        return None
    out = _blank(symbol, own["name"] if own else symbol) | {"own": us.position(own) if own else None, "at": None, "late": False}
    if not saved:
        return out
    df = pd.DataFrame(saved["bars"], columns=["trade_date", "open", "high", "low", "close", "volume"])
    df = df.astype({c: float for c in df.columns[1:]})
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["live"] = [us.is_live(d.date(), saved["at"]) for d in df["trade_date"]]
    done, last = _trend(out, df, days, 2), df.iloc[-1]
    base = float(df["close"].iloc[-2]) if len(df) > 1 else float(last["close"])
    end = us.settled(now)
    out |= {"at": saved["at"].astimezone(KST).isoformat(), "late": saved["at"] < end and now - end > us.STALE_AFTER,
            "as_of": done["trade_date"].iloc[-1].date().isoformat() if len(done) else None,
            "price": {"price": num(last["close"], 4), "diff": num(last["close"] - base, 4),
                      "change": num(last["close"] / base - 1, 6), "day": last["trade_date"].date().isoformat()}}
    if last["live"]:
        out["quote_at"] = out["at"]
    return _moved(out)


def _blank(symbol: str, name: str) -> dict:
    return {"symbol": symbol, "name": name, "as_of": None, "bars": [], "labels": [], "crosses": [], "events": [], "limits": [],
            "bursts20": 0, "ma20": None, "ma60": None, "ret20": None, "kospi20": None, "range52": None, "value20": None,
            "price": None, "quote_at": None, "quote_late": False}


def _moved(out: dict) -> dict:
    if out["price"] and abs(out["price"]["change"]) >= MOVE:
        out["labels"].append("surge" if out["price"]["change"] > 0 else "plunge")
    return out


def _trend(out: dict, df: pd.DataFrame, days: int, digits: int) -> pd.DataFrame:
    """이동평균과 용어는 종가로만 정한다. 장중 값으로 바뀌지 않는다. 종가가 정해진 날만 돌려준다."""
    done = df[~df["live"]]
    ma20, ma60 = done["close"].rolling(20).mean(), done["close"].rolling(60).mean()
    burst = done["volume"] >= BURST * done["volume"].shift().rolling(20).mean()
    gap = ma20 - ma60
    cross = (gap * gap.shift() < 0)
    n = min(days + int(df["live"].any()), len(df))
    first = len(df) - n
    rows = bars(df)
    for i, row in enumerate(rows):
        row |= {"ma20": num(ma20.get(i), 2), "ma60": num(ma60.get(i), 2), "burst": bool(burst.get(i, False))}
    out["bars"] = rows[first:]
    out["crosses"] = [{"d": rows[i]["d"], "at": num(ma60[i], 2), "term": "golden" if gap[i] > 0 else "dead"}
                      for i in done.index[cross] if i >= first]
    year = df.tail(250)
    out["range52"] = {"low": num(year["low"].min(), digits), "high": num(year["high"].max(), digits), "days": len(year)}
    if done.empty:                             # 상장한 첫날
        return done
    i, c = done.index[-1], done["close"].iloc[-1]
    if not math.isnan(ma60[i]):
        out["labels"].append("up" if ma20[i] > ma60[i] else "down")
        if ma60[i] < c < ma20[i]:
            out["labels"].append("dip")
        out["ma60"] = num(ma60[i], digits)
    out |= {"ma20": num(ma20[i], digits), "bursts20": int(burst.tail(20).sum())}
    if len(done) > 20:
        out["ret20"] = num(c / done["close"].iloc[-21] - 1, 6)
    return done


def events(conn, symbol: str, days: int) -> list[dict]:
    """공시, 권리 변동, 거래 제한을 최근 것부터."""
    end = last_day(conn) or date.today()
    since = end - timedelta(days=days * 3 // 2 + 10)
    found = [{"d": r["rcept_dt"], "kind": "공시", "text": r["report_nm"].strip(),
              "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={r['rcept_no']}"}
             for r in conn.execute("SELECT rcept_no, rcept_dt, report_nm FROM disclosure WHERE symbol = %s "
                                   "AND rcept_dt >= %s", (symbol, since))
             if not any(m in r["report_nm"] for m in MINOR)]
    names = {"RIGHTS": "유상증자", "BONUS": "무상증자", "STOCK_DIV": "주식배당", "SPLIT": "액면 변경",
             "CAP_REDUCTION": "감자", "MERGER": "합병·분할", "UNKNOWN": "권리 변동"}
    for r in conn.execute("SELECT ex_date, kind, factor, status FROM corp_action_now WHERE symbol = %s "
                          "AND ex_date >= %s AND status <> 'REJECTED'", (symbol, since)):
        text = f"{names.get(r['kind'], r['kind'])}, 이전 가격에 {float(r['factor']):.3f} 반영"
        if r["status"] == "DETECTED":
            text = "기준가 변경 사유 확인 중"
        found.append({"d": r["ex_date"], "kind": "권리락", "text": text, "url": None})
    for r in conn.execute("SELECT checked_at, reasons, blocked FROM restriction WHERE symbol = %s AND checked_at >= %s",
                          (symbol, since)):
        found.append({"d": r["checked_at"].astimezone(KST).date(), "kind": "거래 제한",
                      "text": ", ".join(r["reasons"]) if r["blocked"] else "거래 제한 해제", "url": None})
    found.sort(key=lambda e: e["d"], reverse=True)
    return [{**e, "d": e["d"].isoformat()} for e in found]


# ───────────── 머리글과 확인할 것 ─────────────
def session(conn, now: datetime) -> tuple[dict | None, bool]:
    """오늘의 달력과 지금 장이 열려 있는지"""
    try:
        day = cal.get(conn, now.astimezone(KST).date())
    except cal.CalendarGap:
        return None, False
    return day, bool(day["is_open"] and day["open_at"] <= now <= day["close_at"])


def is_late(at: datetime | None, now: datetime, is_open: bool) -> bool:
    """장중인데 1분 넘게 지난 가격인지. 장이 끝났으면 마지막 값이 맞는 값이다."""
    return is_open and at is not None and now - at > STALE_AFTER


def price_days(conn, today: date) -> dict:
    """저장한 종가가 있어야 할 날까지 왔는지. 달력이 비어 알 수 없으면 late가 None"""
    out = {"day": last_day(conn), "official": conn.execute(
        "SELECT max(trade_date) AS d FROM price_raw WHERE source = 'DATA_GO_KR'").fetchone()["d"], "late": None}
    try:  # 어제 시세는 어제 저녁에, 어제의 공식 시세는 오늘 낮에 들어온다
        want = cal.prev_open(conn, today)
        out["late"] = out["day"] is None or out["day"] < want or out["official"] is None or \
            out["official"] < cal.prev_open(conn, want)
    except cal.CalendarGap:
        pass
    return out


def state(conn, now: datetime, demo: bool) -> dict:
    now = now.astimezone(KST)
    day, is_open = session(conn, now)
    label = "달력 없음" if day is None else "휴장일" if not day["is_open"] else "장중" if is_open \
        else "개장 전" if now < day["open_at"] else "장 마감"
    acct = account.load_now(conn)
    age = (now - acct["at"]).total_seconds() if acct else None
    stale = is_open and (age is None or age > STALE_AFTER.total_seconds())
    prices = price_days(conn, now.date())
    return {"now": now.isoformat(), "demo": demo, "market": label, "session": is_open, "prices": prices,
            "account_at": acct["at"].astimezone(KST).isoformat() if acct else None,
            "account_age": round(age) if age is not None else None, "stale": stale,
            "diff": max((abs(c["diff"]) for c in account.check(acct["body"])), default=0) if acct else None,
            "todo": todo(conn, now, acct, stale, prices)}


JOB_NAMES = {"token": "접속 토큰", "calendar": "거래일 달력", "master": "종목 목록", "disclosures": "공시",
             "prices_official": "공식 시세", "prices_evening": "당일 시세", "index": "지수", "schedules": "권리 일정",
             "corp_actions": "권리 변동", "compare": "종가 비교", "breadth": "시장 요약", "account_close": "마감 잔고",
             "overseas": "해외 시장"}
WORK_NAMES = {"predict": "다음 거래일 예측", "lock": "예측 확정", "recheck": "예측 재계산", "score": "예측 성과 집계",
              "factor_exam": "영향 요인 검증", "factor_watch": "영향 요인 일일 점검", "factor_agent": "영향 요인 AI 해석",
              "brief": "아침 요약 작성", "brief_ai": "공시 이름 AI 풀이", "brief_mail": "아침 요약 알림 발송"}


def todo(conn, now: datetime, acct: dict | None, stale: bool, prices: dict) -> list[dict]:
    """사람이 봐야 할 것. 문제가 없으면 비어 있다."""
    out = []

    def add(title, text, to=None):  # to는 바로 처리할 화면
        out.append({"title": title, "text": text, "to": to})

    if acct is None:
        add("국내 잔고 미수신", "계좌 연결 설정 필요", "sources")
    elif stale:
        add("국내 잔고 수신 중단", f"마지막 수신 {acct['at'].astimezone(KST):%-m월 %-d일 %H:%M}", "sources")
    if acct:
        for c in account.check(acct["body"]):
            if c["diff"]:
                add("잔고 합계 불일치", f"{c['item']} · 증권사와 {abs(c['diff']):,}원 차이")
        held = {h["symbol"]: h["name"] for h in acct["body"]["holdings"]}
        for s, reasons in restrictions(conn, list(held)).items():
            add(f"{held[s]} 거래 제한", ", ".join(reasons))
        for r in conn.execute("SELECT symbol, ex_date FROM corp_action_now WHERE status = 'DETECTED' "
                              "AND symbol = ANY(%s)", (list(held),)):
            add(f"{held[r['symbol']]} 기준가 변경 사유 미확인",
                f"{r['ex_date']:%-m월 %-d일} 변경 · 증자·분할 공시 확인 필요")
    for d in account.series(conn):
        if d["unexplained"]:
            add(f"{d['date']:%-m월 %-d일} 미확인 금액 {d['unexplained']:+,}원", "입출금 기록 필요 · 기록 전까지 수익률 계산 제외")
    if (at := us.last_at(conn)) and now - at > us.STALE_AFTER:
        add("미국 주식 잔고 수신 중단", f"마지막 수신 {at.astimezone(KST):%-m월 %-d일 %H:%M}", "sources")
    if prices["day"] is None:
        add("저장된 시세 없음", "과거 시세 수신 필요", "sources")
    elif prices["late"] is None:
        add("거래일 달력 없음", "달력 수신 필요", "sources")
    elif prices["late"]:
        add("시세 지연", " · ".join(f"{n} {d:%-m월 %-d일}까지" if d else f"{n} 없음" for n, d in (("공식 시세", prices["official"]), ("당일 시세", prices["day"]))), "sources")
    for r in conn.execute("SELECT DISTINCT ON (job, run_date) job, run_date, status, detail FROM job_run "
                          "WHERE run_date >= %s ORDER BY job, run_date, started_at DESC",
                          (now.date() - timedelta(days=1),)):
        if r["status"] == "FAILED" and not (r["detail"] or {}).get("not_ready"):
            what = WORK_NAMES.get(r["job"]) or f"{JOB_NAMES.get(r['job'], r['job'])} 수신"
            add(f"{what} 실패", (r["detail"] or {}).get("error", "")[:160])
    _forecast_todo(conn, now, add)
    from .brain import view  # 이 파일을 불러다 쓰는 쪽이라 여기서만 부른다
    view.todo(conn, add)
    from .trade import view as paper
    if found := paper.trouble(conn, now):
        add(*found, "paper")
    from . import approve
    if found := approve.todo(conn, now):
        add(*found, "approve")
    for w in cal.warnings(conn, now.date()):
        add("개장 시각 확인 필요", w)
    return out


def _forecast_todo(conn, now: datetime, add) -> None:
    """예측이 빠질 것 같을 때, 재계산이 어긋났을 때"""
    try:
        today = now.date()
        late = cal.get(conn, today)["is_open"] and now.time() >= time(21, 45)
        d = cal.next_open(conn, today) if late else today if now.time() < scorecard.DEADLINE or cal.get(conn, today)["is_open"] else None
    except cal.CalendarGap:
        return
    if d and cal.get(conn, d)["is_open"]:
        done = {r["version"] for r in conn.execute("SELECT version FROM prediction_run WHERE trade_date = %s", (d,))}
        left = now < datetime.combine(d, scorecard.DEADLINE, KST)
        for m in scorecard.models_for(conn, d):
            if m["version"] not in done:
                add(f"{d:%-m월 %-d일} 예측 없음", f"{m['version']} · " + ("07:50까지 저장 가능" if left else "07:50 마감 · 성과 집계 제외"))
            if d > m["valid_to"]:
                add("모델 재학습 필요", f"{m['version']} 사용 기간 종료 · 신규 매수 제외 중", "model")
    for r in conn.execute("SELECT trade_date, version, same, digest_ok FROM prediction_check WHERE at >= %s AND "
                          "(NOT same OR digest_ok = false) ORDER BY trade_date", (now - timedelta(days=2),)):
        add(f"{r['trade_date']:%-m월 %-d일} 예측 기록 불일치", "저장된 예측이 확정 후 변경됨" if r["digest_ok"] is False else
            "확정 시세로 재계산한 선정 종목과 다름", "records")
