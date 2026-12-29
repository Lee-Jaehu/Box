"""종목 분석(S9)과 S7·S1의 '지금 왜 움직이나'. 1분마다 나눠 둔 값과 찾아 둔 이유를 읽기만 한다.

화면이 쓰는 코드라 나누는 split.py와 AI를 부르는 why.py를 가져오지 않는다. 거꾸로 두 모듈이 여기 있는 조회를 함께 쓴다.
"""

from datetime import date, datetime, time, timedelta

from .. import filings, forecast_view, views
from ..config import KST
from ..views import num
from . import catalog as cat
from . import view

THRESHOLD = 3.5                        # 평소의 이 배수를 넘으면 이유를 찾는다. `verify moves`로 다시 맞춘다
STOPPED = timedelta(minutes=2)         # 1분마다 나누는 값이나 이유 찾기의 신호가 이보다 오래되면 멈춘 것으로 본다
WORK = timedelta(minutes=6)            # AI에게 묻는 동안에는 신호가 없다. 가장 오래 걸리는 시간보다 길다
SHOWN = 6                              # S1에 보이는 종목
HEADLINES = 10                         # S9에 보이는 뉴스 제목


def threshold(conn) -> float:
    r = conn.execute("SELECT value FROM app_meta WHERE key = 'move_threshold'").fetchone()
    return float(r["value"]) if r else THRESHOLD


def since_close(conn, day: date) -> datetime:
    """그날의 앞 거래일 마감. 그 뒤에 나온 소식부터 오늘의 움직임이 될 수 있다."""
    return conn.execute("SELECT close_at FROM trading_calendar WHERE is_open AND trade_date < %s ORDER BY trade_date DESC LIMIT 1", (day,)).fetchone()["close_at"]


def news_near(conn, symbol: str, since: datetime, until: datetime, most: int = 30) -> list[dict]:
    """그 종목의 공시와 뉴스 제목. 알려진 시각 순서"""
    out = []
    for r in conn.execute("SELECT rcept_no, symbol, report_nm, rcept_dt, received_at FROM disclosure WHERE symbol = %s AND rcept_dt BETWEEN %s AND %s AND received_at <= %s "
                          "ORDER BY rcept_no DESC LIMIT %s", (symbol, since.astimezone(KST).date(), until.astimezone(KST).date(), until, most)):
        # 접수한 날이 지나서 받은 공시는 적어도 그날 안에는 알려져 있었다
        known = min(r["received_at"], datetime.combine(r["rcept_dt"], time(23, 59), KST))
        if known <= since:
            continue
        out.append({"kind": "공시", "ref": r["rcept_no"], "symbol": r["symbol"], "text": r["report_nm"].strip(), "url": filings.URL.format(r["rcept_no"]),
                    "place": "전자공시", "known_at": known, "body": {k: v for k, v in (("plain", filings.explain(r["report_nm"])), ("earlier", filings.earlier(conn, r))) if v}})
    for r in conn.execute("SELECT srno, at, title, provider FROM news_title WHERE symbols @> ARRAY[%s] AND at > %s AND at <= %s ORDER BY at DESC LIMIT %s",
                          (symbol, since, until, most)):
        out.append(headline(r, symbol))
    return sorted(out, key=lambda x: x["known_at"])


def headline(r: dict, symbol: str | None) -> dict:
    return {"kind": "뉴스", "ref": f"{r['srno']} {r['at']:%Y%m%d%H%M%S}", "symbol": symbol, "text": r["title"].strip()[:400], "url": None, "place": r["provider"],
            "known_at": r["at"], "body": {}}


# ───────────── 이유 찾기의 상태 ─────────────
def _meta(conn, key: str) -> datetime | None:
    r = conn.execute("SELECT value FROM app_meta WHERE key = %s", (key,)).fetchone()
    return datetime.fromisoformat(r["value"]) if r else None


def beat(conn) -> datetime | None:
    """이유 찾기가 마지막으로 신호를 적은 때"""
    return _meta(conn, "why_alive")


def alive(conn, now: datetime) -> bool:
    """이유 찾기가 켜져 있나. 켜져 있으면 15초마다 신호를 적고, AI에게 묻는 동안에만 몇 분 쉰다."""
    at = beat(conn)
    if at is None or now - at > WORK:
        return False
    asking = conn.execute("SELECT 1 FROM agent_run WHERE kind = '이유' AND status = '실행 중' AND started_at > %s LIMIT 1", (now - WORK,)).fetchone()
    return now - at <= STOPPED or asking is not None


def cost(conn, day: date) -> dict:
    """오늘과 이번 달에 쓴 비용. 아직 도는 것은 잡아 둔 만큼 센다."""
    month = conn.execute("SELECT (SELECT usd_per_month FROM agent_budget)::float8 AS cap, coalesce(sum(coalesce(cost_usd, reserved_usd)), 0)::float8 AS used FROM agent_run "
                         "WHERE day >= %(d)s AND day < %(d)s + interval '1 month'", {"d": day.replace(day=1)}).fetchone()
    r = conn.execute("SELECT (SELECT usd_per_day FROM agent_budget)::float8 AS cap, coalesce(sum(coalesce(cost_usd, reserved_usd)), 0)::float8 AS used FROM agent_run WHERE day = %s",
                     (day,)).fetchone()
    return {"used": round(r["used"], 2), "limit": r["cap"], "month_used": round(month["used"], 2), "month_limit": month["cap"]}


def _state(m: dict, today: bool, on: bool) -> str:
    """찾음, 짐작, 못 찾음, 버림, 한도, 실패 / 찾는 중, 꺼짐"""
    return m["verdict"] or ("찾는 중" if today and on else "꺼짐")


def _moves(conn, day: date, symbols: list[str] | None = None) -> list[dict]:
    """그날 문턱을 넘은 순간과 마지막 답. 새것이 앞이다."""
    return conn.execute(
        "SELECT m.*, e.id AS told, e.verdict, e.unknown, e.missing, e.rule, e.at AS told_at FROM move m LEFT JOIN LATERAL (SELECT * FROM explanation WHERE move_id = m.id ORDER BY id DESC LIMIT 1) e "
        "ON true WHERE m.at >= %(a)s AND m.at < %(b)s AND (%(s)s::text[] IS NULL OR m.symbol = ANY(%(s)s)) ORDER BY m.at DESC, m.id DESC",
        {"a": datetime.combine(day, time(), KST), "b": datetime.combine(day + timedelta(days=1), time(), KST), "s": symbols}).fetchall()


def _claims(conn, m: dict) -> list[dict]:
    if m["told"] is None:
        return []
    facts = {f["no"]: f for f in conn.execute("SELECT no, kind, symbol, text, url, place, known_at, before FROM move_fact WHERE move_id = %s", (m["id"],))}
    return [{"text": c["text"], "role": c["role"], "quote": c["quote"],
             "sources": [{**facts[n], "known_at": facts[n]["known_at"].astimezone(KST), "own": facts[n]["symbol"] == m["symbol"]} for n in c["nos"]]}
            for c in conn.execute("SELECT * FROM claim WHERE explanation_id = %s ORDER BY seq", (m["told"],))]


# ───────────── S9와 S7 ─────────────
def stock(conn, now: datetime, symbol: str) -> dict | None:
    now = now.astimezone(KST)
    name = views.name_of(conn, symbol)
    if name is None:
        return None
    opened = views.session(conn, now)[1]
    q = views.quotes(conn, [symbol]).get(symbol)
    f = forecast_view.stock(conn, now, symbol, {})
    out = {"symbol": symbol, "name": name, "now": now, "session": opened, "day": None, "today": False, "group": None, "line": [], "last": None, "moves": [], "news": [], "after": [],
           "threshold": threshold(conn), "alive": alive(conn, now), "cost": cost(conn, now.date()), "heard": {k: _meta(conn, f"heard_{k}") for k in ("filings", "news")},
           "price": {"price": num(q["price"]), "diff": num(q["price"] - q["base"]), "change": num(q["price"] / q["base"] - 1, 6), "at": q["at"].astimezone(KST),
                     "late": views.is_late(q["at"], now, opened)} if q else None,
           "forecast": {k: f[k] for k in ("status", "date", "prob", "base", "why")}}
    at = conn.execute("SELECT max(at) AS at FROM move_minute WHERE symbol = %s AND at <= %s", (symbol, now)).fetchone()["at"]
    day = at.astimezone(KST).date() if at else None
    if day is None or conn.execute("SELECT count(*) AS n FROM trading_calendar WHERE is_open AND trade_date > %s AND trade_date < %s", (day, now.date())).fetchone()["n"]:
        return out                                                   # 앞 거래일보다 오래된 날의 움직임은 '지금'이 아니다
    today = day == now.date()
    hours = conn.execute("SELECT open_at, close_at FROM trading_calendar WHERE trade_date = %s", (day,)).fetchone()
    rows = conn.execute("SELECT * FROM move_minute WHERE symbol = %s AND at >= %s AND at <= %s ORDER BY at", (symbol, hours["open_at"], now)).fetchall()
    if not rows:
        return out
    fit = conn.execute("SELECT * FROM move_fit WHERE symbol = %s AND day = %s", (symbol, day)).fetchone()
    last, moves = rows[-1], _moves(conn, day, [symbol])
    since, until = since_close(conn, day), now if today else hours["close_at"]
    near = news_near(conn, symbol, since, until)
    near = [x for x in near if x["kind"] == "공시" and not any(w in x["text"] for w in views.MINOR)] + [x for x in near if x["kind"] == "뉴스"][-HEADLINES:]
    return out | {
        "day": day, "today": today, "group": fit["grp"] if fit else None, "open": hours["open_at"].astimezone(KST), "close": hours["close_at"].astimezone(KST),
        # 분, 실제로 움직인 폭, 따라 움직인 폭. 나누지 못한 분에는 뒤의 값이 없다
        "line": [[round((r["at"] - hours["open_at"]).total_seconds() / 60), num(r["total"], 6), None if r["rest"] is None else num(r["total"] - r["rest"], 6)] for r in rows],
        "last": _last(last, fit) | {"late": today and opened and now - last["at"] > STOPPED},
        "moves": [{"id": m["id"], "at": m["at"].astimezone(KST), "total": num(m["total"], 6), "rest": num(m["rest"], 6), "z": num(m["z"], 2), "state": _state(m, today, out["alive"]),
                   "told_at": m["told_at"] and m["told_at"].astimezone(KST), "unknown": m["unknown"] or "", "by_rule": m["rule"] is not None, "missing": m["missing"] or [], "claims": _claims(conn, m)} for m in moves],
        "news": [{**{k: x[k] for k in ("kind", "text", "url", "place")}, "known_at": x["known_at"].astimezone(KST), "plain": " · ".join(v for k in ("plain", "earlier") if (v := x["body"].get(k))) or None} for x in sorted(near, key=lambda x: x["known_at"], reverse=True)],
        "after": [x for x in view.after(conn, symbol) if x["d"] >= since.astimezone(KST).date()]}


def _last(r: dict, fit: dict | None) -> dict:
    """마지막으로 나눈 값. 더하면 실제 움직임이 된다."""
    betas = fit["betas"] if fit else {}
    parts = [{"id": k, "name": cat.DRIVER[k].name, "diff": cat.DRIVER[k].diff, "move": num(x["move"], 6), "effect": num(x["effect"], 6)} for k, x in r["factors"].items()]
    return {"at": r["at"].astimezone(KST), "total": num(r["total"], 6), "why": r["why"], "index": "코스닥" if fit and fit["index_code"] == "KOSDAQ" else "코스피",
            "index_move": num(r["index_move"], 6), "sector_move": num(r["sector_move"], 6), "market": num(r["market"], 6), "sector": num(r["sector"], 6) if fit and fit["sector_code"] else None,
            "parts": sorted(parts, key=lambda p: -abs(p["effect"])), "rest": num(r["rest"], 6), "z": num(r["z"], 2), "usual": num(fit["sd"], 6) if fit else None,
            "missing": [cat.DRIVER[k].name for k in betas if k not in r["factors"]] if r["rest"] is not None else []}


# ───────────── S1 ─────────────
def movers(conn, now: datetime) -> dict:
    """지켜보는 종목의 설명되지 않는 몫. 오늘 문턱을 넘은 종목이 앞이고, 나머지는 평소보다 많이 움직인 순서다."""
    now = now.astimezone(KST)
    start = datetime.combine(now.date(), time(), KST)
    out = {"day": now.date(), "at": None, "late": False, "threshold": threshold(conn), "watching": 0, "crossed": 0, "undivided": 0, "rows": []}
    at = conn.execute("SELECT max(at) AS at FROM move_minute WHERE at >= %s AND at <= %s", (start, now)).fetchone()["at"]
    if at is None:
        return out
    rows = conn.execute("SELECT DISTINCT ON (symbol) symbol, at, total, rest, z, why FROM move_minute WHERE at > %s AND at <= %s ORDER BY symbol, at DESC",
                        (at - STOPPED, at)).fetchall()
    moved, on = {}, alive(conn, now)
    for m in _moves(conn, now.date()):
        moved.setdefault(m["symbol"], m)
    for s in moved.keys() - {r["symbol"] for r in rows}:            # 더 지켜보지 않아도 오늘 크게 움직인 것은 남긴다
        rows.append(conn.execute("SELECT symbol, at, total, rest, z, why FROM move_minute WHERE symbol = %s AND at <= %s ORDER BY at DESC LIMIT 1", (s, now)).fetchone())
    rows.sort(key=lambda r: (r["symbol"] not in moved, -abs(r["z"] or 0), r["symbol"]))
    for r in rows[:max(SHOWN, len(moved))]:
        m = moved.get(r["symbol"])
        first = next((c["text"] for c in _claims(conn, m) if c["role"] == "이유"), None) if m else None
        out["rows"].append({"symbol": r["symbol"], "name": views.name_of(conn, r["symbol"]) or r["symbol"], "total": num(r["total"], 6), "rest": num(r["rest"], 6), "z": num(r["z"], 2), "why": r["why"],
                            "move": {"at": m["at"].astimezone(KST), "z": num(m["z"], 2), "state": _state(m, True, on), "text": first} if m else None})
    return out | {"at": at.astimezone(KST), "late": views.session(conn, now)[1] and now - at > STOPPED, "watching": len(rows), "crossed": len(moved),
                  "undivided": sum(r["rest"] is None for r in rows)}
