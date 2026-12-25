"""장중 감지 화면의 자료. 저장한 것을 읽기만 한다."""

from datetime import date, datetime, timedelta

import numpy as np

from .. import cal
from ..config import KST
from ..model.rules import COST
from ..screen import exam, store
from . import spot, spotter

LATE = timedelta(minutes=12)           # 5분마다 남기는 시세가 이보다 오래되면 멈춘 것으로 본다
STATE = {"none": "판정 전", "few": "표본 부족", "wait": "기준 미달", "pass": "기준 통과", "stop": "통과 후 부진"}


def totals(conn, cube: exam.Cube | None = None) -> dict[str, dict[str, dict]]:
    """live: 장중에 본 기록, past: 지난 분봉으로 되돌린 기록. 섞지 않는다."""
    rows = conn.execute("SELECT s.*, d.live FROM spot_score s JOIN spot_day d USING (day) ORDER BY day").fetchall()
    out = {}
    for name, live in (("live", True), ("past", False)):
        part = [r for r in rows if r["live"] == live]
        if part or live:
            own = {k: [r for r in part if r["rule"] == k] for k in spot.RULES}
            out[name] = {k: spot.summary(v) | ({"next": _next(cube, v)} if cube else {}) for k, v in own.items()}
    return out


def _next(c: exam.Cube, rows: list[dict]) -> float | None:
    """팔지 않고 다음 거래일 종가까지 들고 갔을 때 전 종목 평균보다 더 번 몫"""
    at, where = {d: t for t, d in enumerate(c.info["days"])}, {s: i for i, s in enumerate(c.info["symbols"])}
    own = [(at[str(r["day"])], where[r["symbol"]]) for r in rows if r["state"] == spot.STATES[0] and str(r["day"]) in at and r["symbol"] in where]
    own = [(t, i) for t, i in own if t + 1 < c.T]
    if len(own) < exam.LEAST:
        return None
    t, i = np.array(own).T
    close = c.parts["close"]
    usual = {}
    for d in np.unique(t):
        all_ = c.parts["col"][c.parts["t"] == d]
        usual[d] = np.nanmean(close[d + 1, all_] / close[d, all_] - 1) if len(all_) else np.nan
    return exam.tidy(float(np.nanmean(close[t + 1, i] / close[t, i] - 1 - np.array([usual[d] for d in t]))))


def _session(conn, now: datetime, day: date | None) -> dict:
    """지금이 장중인지, 오늘의 기록이 돌고 있는지"""
    today = conn.execute("SELECT * FROM trading_calendar WHERE trade_date = %s", (now.astimezone(KST).date(),)).fetchone()
    on = bool(today and today["is_open"] and today["open_at"] <= now < today["close_at"])
    last = conn.execute("SELECT max(at) AS at FROM spot_bar WHERE day = %s", (day,)).fetchone()["at"] if day else None
    return {"open": on, "at": last, "stopped": on and (last is None or now - last > LATE) and now - today["open_at"] > LATE, "today": bool(today and day == today["trade_date"])}


def overview(conn, shelf: store.Shelf, now: datetime) -> dict:
    day = conn.execute("SELECT max(day) AS d FROM spot_day WHERE live").fetchone()["d"]
    looks = spotter.looks(conn)
    lived = conn.execute("SELECT count(*) AS n, min(day) AS since FROM spot_done JOIN spot_day USING (day) WHERE live").fetchone()
    past = conn.execute("SELECT count(*) AS n, min(day) AS since, max(day) AS until FROM spot_done JOIN spot_day USING (day) WHERE NOT live").fetchone()
    cube = shelf.cube(conn, []) if shelf.head(conn) else None
    base = {"day": day, "cost": COST, "least": exam.LEAST, "look": spot.LOOK, "left": spot.LOOK - lived["n"] % spot.LOOK, "days": lived["n"], "since": lived["since"], "past": past if past["n"] else None,
            "rules": [{"id": k, "name": r.name, "how": r.how, "early": r.early, "state": spot.state(looks[k]), "judged": looks[k][-1] if looks[k] else None} for k, r in spot.RULES.items()],
            "sums": totals(conn, cube)} | _session(conn, now, day)
    if day is None:
        return base | {"targets": 0, "checked": 0, "times": [], "rows": []}
    info, b = spotter.load_day(conn, day)
    slot, when, bars = spotter.load_bars(conn, day, len(b.symbols))
    scored = {(r["rule"], r["symbol"]): r for r in conn.execute("SELECT * FROM spot_score WHERE day = %s", (day,))}
    rows: dict[int, dict] = {}
    for h in spotter.load_hits(conn, day, b):
        own = rows.get(h.i)
        s = scored.get((h.rule, b.symbols[h.i]))
        hit = {"rule": h.rule, "at": h.at, "price": h.price} | {k: h.detail[k] for k in ("ret", "times", "burst", "push", "market")} | {
            "score": s and ({"state": s["state"]} | ({"net": s["r"] - COST, "edge": s["r"] - s["usual"] - COST, "high": s["high"], "low": s["low"], "lead": s["lead"]} if s["r"] is not None else {}))}
        if own is None:
            price = bars[:, 0, h.i] if len(bars) else np.empty(0)
            known = price[np.isfinite(price)]
            now_price = float(known[-1]) if len(known) and when[-1] > h.at else h.price
            rows[h.i] = own = {"symbol": b.symbols[h.i], "name": b.names[h.i], "early": h.rule in spot.RULES and spot.RULES[h.rule].early, "hits": [], "price": now_price,
                               "change": now_price / h.base - 1, "since": now_price / h.price - 1, "path": [None if not np.isfinite(p) else round(p / h.base - 1, 5) for p in price]}
        own["hits"].append(hit)
    order = sorted(rows.values(), key=lambda r: (not r["early"], -r["hits"][0]["at"].timestamp(), r["symbol"]))
    return base | {"targets": len(b.symbols), "checked": len(slot), "opened": info["open_at"], "closed": info["close_at"], "times": when, "rows": _short(order)}


def _short(rows: list[dict]) -> list[dict]:
    """시각은 그대로 두고 숫자만 줄인다."""
    def f(v):
        if isinstance(v, dict):
            return {k: f(x) for k, x in v.items()}
        if isinstance(v, list):
            return [f(x) for x in v]
        return exam.tidy(v) if isinstance(v, float) else v
    return [f(r) for r in rows]


def told(conn, now: datetime) -> dict | None:
    """오늘 알릴 감지의 수. 기준을 통과한 조건만 센다."""
    good = [k for k, v in spotter.looks(conn).items() if spot.state(v) == "pass"]
    if not good:
        return None
    r = conn.execute("SELECT count(*) AS n FROM spot_hit WHERE day = %s AND rule = ANY(%s)", (now.astimezone(KST).date(), good)).fetchone()
    return {"day": now.astimezone(KST).date(), "n": r["n"]} if r["n"] else None


def last_seen(conn) -> datetime | None:
    return conn.execute("SELECT max(b.at) AS at FROM spot_bar b JOIN spot_day USING (day) WHERE live").fetchone()["at"]


def is_late(conn, now: datetime) -> bool:
    """장중이면 마지막 시세, 장이 끝났으면 마지막 거래일의 채점을 본다."""
    today = cal.get(conn, now.astimezone(KST).date())
    if today["is_open"] and today["open_at"] + LATE < now < today["close_at"]:
        return now - last_seen(conn) > LATE
    before = today["trade_date"] if today["is_open"] and now > today["close_at"] + spotter.OVER else cal.prev_open(conn, today["trade_date"])
    return not conn.execute("SELECT EXISTS (SELECT 1 FROM spot_done JOIN spot_day USING (day) WHERE live AND day >= %s) AS x", (before,)).fetchone()["x"]
