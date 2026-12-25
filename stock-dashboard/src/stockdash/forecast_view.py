"""S1, S2, S4, S7에 보이는 예측. 저장한 예측만 읽고 다시 계산하지 않는다."""

from datetime import date, datetime, timedelta

import numpy as np

from . import cal, scorecard, universe, views
from .brain import view as factor_view
from .config import KST
from .model.features import LABELS
from .model.rules import COST, FEE, HORIZON, STAGES, VALUE_SHARE
from .views import num

EXCLUDED = 10                  # 후보에서 빠진 종목은 기대가 큰 순서로 이만큼만 보여준다
MIN_PAST = 20                  # 지난 예측을 그릴 수 있는 건수


def latest(conn) -> dict | None:
    """가장 새 버전의 마지막 예측 묶음"""
    v = scorecard.versions(conn)
    return conn.execute("SELECT * FROM prediction_run WHERE version = %s ORDER BY trade_date DESC LIMIT 1",
                        (v[0]["version"],)).fetchone() | {"stage": v[0]["stage"]} if v else None


def is_current(conn, run: dict, now: datetime) -> bool:
    """오늘(휴장이면 지난 거래일)이나 그 뒤를 위한 예측인지"""
    try:
        today = cal.prev_open(conn, now.date() + timedelta(days=1))
    except cal.CalendarGap:
        return False
    return run["trade_date"] >= today


# ───────────── S2 5거래일 예측 ─────────────
def signals(conn, now: datetime, day: date | None = None) -> dict:
    v = scorecard.versions(conn)
    out = {"version": None, "stage": None, "date": None, "dates": [], "current": False, "saved_at": None, "no_buy": None,
           "rows": [], "more": 0, "count": 0, "total": 0, "base": None, "cost": COST, "leaning": factor_view.leaning(conn)}
    if not v:
        return out
    version = v[0]["version"]
    dates = [r["d"] for r in conn.execute("SELECT trade_date AS d FROM prediction_run WHERE version = %s ORDER BY 1 DESC LIMIT 60",
                                          (version,))]
    day = day if day in dates else dates[0]
    run = conn.execute("SELECT * FROM prediction_run WHERE version = %s AND trade_date = %s", (version, day)).fetchone()
    current = day == dates[0] and is_current(conn, run, now)
    rows = conn.execute(
        "SELECT p.symbol, p.prob::float8, p.base_prob::float8, p.exp_net::float8, p.rank, p.entry_cap::float8, p.is_candidate, "
        "p.excluded_by, f.base_close::float8 AS close, s.realized_ret::float8 AS ret, s.kospi_ret::float8 AS kospi "
        "FROM prediction p LEFT JOIN price_range_forecast f ON f.trade_date = p.trade_date AND f.version = p.version "
        "AND f.symbol = p.symbol AND f.horizon = 1 LEFT JOIN score s ON s.trade_date = p.trade_date AND s.version = p.version "
        "AND s.symbol = p.symbol WHERE p.version = %s AND p.trade_date = %s AND p.exp_net > 0 "
        "ORDER BY p.is_candidate DESC, p.rank", (version, day)).fetchall()
    buys = [r for r in rows if r["is_candidate"]]
    left = [r for r in rows if not r["is_candidate"]]
    symbols = [r["symbol"] for r in buys + left[:EXCLUDED]]
    extra = _today(conn, run, v[0]["stage"], [r["symbol"] for r in buys]) if current else {}
    quotes, is_open = (views.quotes(conn, symbols), views.session(conn, now)[1]) if current else ({}, False)
    out |= {"version": version, "stage": v[0]["stage"], "date": day, "dates": dates, "current": current,
            "saved_at": run["saved_at"].astimezone(KST), "on_time": scorecard.on_time(run), "no_buy": run["no_buy"],
            "count": len(buys), "more": max(0, len(left) - EXCLUDED), "total": run["row_count"],
            "base": rows[0]["base_prob"] if rows else None}
    for r in buys + left[:EXCLUDED]:
        s, q = r["symbol"], quotes.get(r["symbol"])
        q = q if q and q["trade_date"] == day else None
        price = float(q["price"]) if q else None
        x = extra.get(s, {})
        status, reason = "out", r["excluded_by"]
        if r["is_candidate"]:
            status, reason = ("out", ", ".join(x["blocked"])) if x.get("blocked") else \
                ("over", None) if price is not None and price > r["entry_cap"] else ("ok", None)
        out["rows"].append({
            "symbol": s, "name": views.name_of(conn, s), "close": num(r["close"]), "cap": num(r["entry_cap"]),
            "prob": r["prob"], "exp": r["exp_net"], "rank": r["rank"], "candidate": r["is_candidate"], "status": status,
            "reason": reason, "price": num(price), "change": num(price / float(q["base"]) - 1, 6) if q else None,
            "late": views.is_late(q["at"], now, is_open) if q else False,
            "net": None if r["ret"] is None else r["ret"] - COST, "kospi": r["kospi"],
            "news": x.get("news", []), "ex_dates": x.get("ex_dates", []), "size": x.get("size")})
    return out


def _today(conn, run: dict, stage_name: str, symbols: list[str]) -> dict[str, dict]:
    """후보마다 예측을 저장한 뒤 새로 생긴 제한과 공시, 앞으로 5거래일의 권리락, 한도로 계산한 수량"""
    if not symbols:
        return {}
    d, last = run["trade_date"], run["last_day"]
    until = (cal.open_days(conn, d, d + timedelta(days=20)) or [d])[:HORIZON][-1]
    limits = views.restrictions(conn, symbols)
    out = {s: {"blocked": list(limits.get(s, [])), "news": [], "ex_dates": []} for s in symbols}
    for r in conn.execute("SELECT DISTINCT symbol, ex_date FROM corp_schedule WHERE symbol = ANY(%s) AND ex_date BETWEEN %s AND %s "
                          "ORDER BY ex_date", (symbols, d, until)):
        out[r["symbol"]]["ex_dates"].append(r["ex_date"])
        if r["ex_date"] == d:
            out[r["symbol"]]["blocked"].append("권리락")
    for r in conn.execute("SELECT symbol, report_nm FROM disclosure WHERE symbol = ANY(%s) AND received_at > %s "
                          "AND rcept_dt >= %s ORDER BY rcept_no", (symbols, run["known_at"], last)):
        out[r["symbol"]]["news"].append(r["report_nm"].strip())
    caps = {r["symbol"]: float(r["entry_cap"]) for r in conn.execute(
        "SELECT symbol, entry_cap FROM prediction WHERE trade_date = %s AND version = %s AND symbol = ANY(%s)",
        (d, run["version"], symbols))}
    days = conn.execute("SELECT trade_date AS d FROM trading_calendar WHERE is_open AND trade_date <= %s ORDER BY 1 DESC LIMIT 20",
                        (last,)).fetchall()
    # 거래가 없던 날도 0원으로 쳐서 20으로 나눈다
    adv = {r["symbol"]: float(r["v"]) / 20 for r in conn.execute(
        "SELECT symbol, sum(value) AS v FROM (SELECT DISTINCT ON (symbol, trade_date) symbol, value FROM price_raw "
        "WHERE symbol = ANY(%s) AND trade_date BETWEEN %s AND %s ORDER BY symbol, trade_date, source = 'DATA_GO_KR' DESC, "
        "revision DESC) x GROUP BY symbol", (symbols, days[-1]["d"], last))}
    stage = STAGES["SMALL" if stage_name == "SMALL" else "AUTO"]
    for s in symbols:
        room = [("symbol", stage.per_symbol), ("total", stage.total), ("volume", adv.get(s, 0.0) * VALUE_SHARE)]
        rows = [{"id": k, "amount": round(v), "qty": int(v / (caps[s] * (1 + FEE)))} for k, v in room]
        out[s]["size"] = {"price": num(caps[s]), "rows": rows, "binding": min(rows, key=lambda x: x["amount"])["id"],
                          "qty": min(x["qty"] for x in rows)}
    return out


def brief(conn, now: datetime) -> dict | None:
    """S1 '모델 선정 종목'. 앞의 셋, 관찰이 어디까지 왔는지, 지난 선정이 얼마나 맞았는지"""
    run = latest(conn)
    if not run:
        return None
    s = signals(conn, now) if (current := is_current(conn, run, now)) else None
    p, past = scorecard.progress(conn, run["version"], now), scorecard.signals(conn, run["version"])
    return {"version": run["version"], "stage": run["stage"], "current": current, "date": run["trade_date"],
            "count": s["count"] if s else 0, "rows": [r for r in s["rows"] if r["candidate"]][:3] if s else [],
            "base": s["base"] if s else None, "no_buy": run["no_buy"],
            "checks": p["checks"], "ready": p["ready"], "record": {k: past[k] for k in ("n", "hits", "hit_err", "base")}}


# ───────────── S7 종목 ─────────────
EMPTY = {"status": "NONE", "why": None, "date": None, "prob": None, "base": None, "exp": None, "rank": None, "total": None,
         "last_day": None, "path": [], "range_kind": None, "reasons": [], "rest": None, "past": [], "past_need": MIN_PAST,
         "candidate": False, "cap": None, "cover": None}


def stock(conn, now: datetime, symbol: str, closes: dict[date, float]) -> dict:
    """closes: 화면과 같은 수정종가. 예측 범위는 '전일 종가 대비'로 저장해 두어 권리락 뒤에도 맞는다."""
    out = dict(EMPTY)
    run = latest(conn)
    if not run:
        return out
    out |= {"past": _past(conn, run["version"], symbol, closes)}
    if not is_current(conn, run, now):
        return out | {"status": "MISSING", "date": run["trade_date"]}
    d, v = run["trade_date"], run["version"]
    out |= {"date": d, "last_day": run["last_day"], "range_kind": run["range_kind"], "total": run["row_count"],
            "cover": _cover(conn, v, run["range_kind"])}
    r = conn.execute("SELECT p.*, x.top, x.rest FROM prediction p LEFT JOIN prediction_reason x USING (trade_date, version, symbol) "
                     "WHERE trade_date = %s AND version = %s AND symbol = %s", (d, v, symbol)).fetchone()
    if not r:
        return out | {"status": "OUT", "why": _why_not(conn, symbol, run["last_day"])}
    start = closes.get(run["last_day"])
    ranges = conn.execute("SELECT horizon, q10::float8, q50::float8, q90::float8 FROM price_range_forecast WHERE trade_date = %s "
                          "AND version = %s AND symbol = %s ORDER BY horizon", (d, v, symbol)).fetchall()
    ahead, marks = _ahead(conn, d), factor_view.inputs(conn)
    return out | {
        "status": "OK", "prob": num(r["prob"], 6), "base": num(r["base_prob"], 6), "exp": num(r["exp_net"], 6), "rank": r["rank"],
        "candidate": r["is_candidate"], "cap": num(r["entry_cap"]),
        "path": [{"d": ahead[x["horizon"] - 1] if x["horizon"] <= len(ahead) else None,
                  **{k: num(start * (1 + x[k]), 2) for k in ("q10", "q50", "q90")}} for x in ranges] if start else [],
        "reasons": [{"label": LABELS[n], "gain": g, **(marks.get(n) or {"mark": None, "id": None})} for n, g in r["top"] or []], "rest": num(r["rest"], 6)}


def _cover(conn, version: str, kind: str) -> dict:
    """5거래일째 예측 범위에 실제로 들어온 비율. 전 종목 채점과 검증 기간의 값"""
    rows = conn.execute("SELECT scored, cover[5]::float8 AS c FROM score_day WHERE version = %s ORDER BY trade_date DESC LIMIT %s",
                        (version, scorecard.RECENT)).fetchall()[::-1]
    c = np.array([r["c"] for r in rows])
    real = float(c.mean()) if rows else None
    # 단순한 범위를 쓰는 날에는 모델이 만든 범위의 검증 성적을 붙이지 않는다
    exam = conn.execute("SELECT detail -> 'by_day' -> 4 AS c FROM model_check WHERE kind = 'RANGE' ORDER BY id DESC LIMIT 1"
                        ).fetchone() if kind == "MODEL" else None
    return {"goal": 0.8, "real": real, "err": scorecard.error(np.arange(len(c)), c), "days": len(rows), "rows": sum(r["scored"] for r in rows),
            "exam": exam["c"] if exam else None,
            "state": "few" if len(rows) < scorecard.MIN_SCORED else "narrow" if real < 0.75 else "wide" if real > 0.85 else "ok"}


def _ahead(conn, d: date) -> list[date]:
    return cal.open_days(conn, d, d + timedelta(days=21))[:HORIZON]


def _why_not(conn, symbol: str, last: date) -> str:
    got = universe.select(conn, last, [symbol])
    found = got["reasons"].iloc[0] if len(got) else []
    return universe.REASON_TEXT[found[0]] if found else "전일 거래 자료가 없어 예측 제외"


def _past(conn, version: str, symbol: str, closes: dict[date, float]) -> list[dict]:
    """5거래일째 종가를 예측한 범위와 실제"""
    if not closes:
        return []
    out = []
    for r in conn.execute(
            "SELECT f.trade_date, r.last_day, f.q10::float8, f.q90::float8 FROM price_range_forecast f JOIN prediction_run r "
            "USING (trade_date, version) WHERE version = %s AND symbol = %s AND horizon = 5 ORDER BY trade_date DESC LIMIT 60",
            (version, symbol)).fetchall():
        start, ahead = closes.get(r["last_day"]), _ahead(conn, r["trade_date"])
        real = closes.get(ahead[-1]) if len(ahead) == HORIZON else None
        if start and real:
            low, high = start * (1 + r["q10"]), start * (1 + r["q90"])
            out.append({"d": ahead[-1], "from": r["trade_date"], "low": num(low, 2), "high": num(high, 2), "real": num(real, 2),
                        "inside": low <= real <= high})
    return out[::-1]


def expected(conn, now: datetime, symbols: list[str]) -> dict[str, float]:
    """S4 '앞으로 5일 기대'. 이미 산 종목이므로 매수 비용을 다시 빼지 않는다."""
    run = latest(conn)
    if not run or not symbols or not is_current(conn, run, now):
        return {}
    return {r["symbol"]: r["exp"] for r in conn.execute(
        "SELECT symbol, (exp_net + %s)::float8 AS exp FROM prediction WHERE trade_date = %s AND version = %s AND symbol = ANY(%s)",
        (COST, run["trade_date"], run["version"], symbols))}
