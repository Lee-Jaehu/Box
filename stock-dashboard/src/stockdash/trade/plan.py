"""오늘 살 종목과 팔 종목. 저장해 둔 예측이나 급등 관찰 후보에서만 고르고, 장중에 새로 판단하지 않는다."""

from collections.abc import Callable
from datetime import date, datetime

import pandas as pd

from .. import cal, scorecard, views
from ..jobs import NotReady
from ..model.rules import STAGES, Forecast, Holding, MarketRules, Stage, decide, entry_cap
from ..prices import adjust, load_prices
from ..screen import exam
from ..screen.store import Shelf
from ..surge import watch
from ..surge.exits import ENTRY_GAP
from ..surge.view import NAMES

LIMIT = STAGES["AUTO"]         # 모의투자는 자동 단계와 같은 한도로 돈다: 모두 2,000만 원, 종목마다 200만 원
NOT_BLOCKED = (None, "보유 중", "자리 없음")
UNSOLD = "전날 미매도 수량"


# ───────────── 고를 수 있는 전략 ─────────────
def choices(conn, now: datetime) -> list[dict]:
    """전략과, 관찰을 마쳤다는 증거. 증거가 없으면 연습으로만 돌릴 수 있다."""
    out = []
    for v in scorecard.versions(conn):
        if v["stage"] != "RETIRED":
            p = scorecard.progress(conn, v["version"], now)
            out.append({"id": f"forecast:{v['version']}", "name": f"5거래일 예측 {v['version']}", "checks": p["checks"], "ready": p["ready"]})
    for r in conn.execute("SELECT rule, count(*) AS days, sum(found)::int AS found, min(as_of) AS first, max(as_of) AS last FROM surge_scan GROUP BY rule ORDER BY rule"):
        want = len(cal.open_days(conn, r["first"], r["last"]))
        # 급등 후보에는 저장한 값을 다시 계산해 보는 점검이 아직 없다. 그래서 네 번째 조건이 비고, 연습만 된다
        checks = [{"id": "days", "value": r["days"], "need": scorecard.NEED_DAYS, "ok": r["days"] >= scorecard.NEED_DAYS},
                  {"id": "signals", "value": r["found"], "need": scorecard.NEED_SIGNALS, "ok": r["found"] >= scorecard.NEED_SIGNALS},
                  {"id": "saved", "value": r["days"], "need": want, "ok": r["days"] >= want}, {"id": "same", "value": 0, "need": 0, "ok": None}]
        out.append({"id": f"surge:{r['rule']}", "name": f"급등 관찰 · {NAMES.get(r['rule'], r['rule'])}", "checks": checks, "ready": False})
    return out


# ───────────── 하루의 계획 ─────────────
def weak(conn, run: dict, day: date) -> str | None:
    """최근 성과가 나빠져 새로 사지 않을 이유"""
    kind, name = run["strategy"].split(":", 1)
    if kind == "forecast":
        return "최근 60거래일 예측 성과 기준 미달" if scorecard.monitor(conn, name)["flags"] else None
    shelf = Shelf()
    if shelf.head(conn) is None:
        return None
    picks = conn.execute("SELECT * FROM surge_watch WHERE rule = %s AND as_of IN (SELECT as_of FROM surge_scan WHERE rule = %s AND target <= %s ORDER BY as_of DESC LIMIT %s) ORDER BY as_of, rank",
                         (name, name, day, scorecard.RECENT)).fetchall()
    c = shelf.cube(conn, [], ("high",))
    s = watch.summary(c, watch.trades(c, picks))
    return f"최근 후보 {s['n']}건의 수익률이 시장 평균보다 낮음" if s["n"] >= exam.LEAST and s["b"] < 0 else None


def make(conn, run: dict, day: date, held: list[dict], late: bool = False, check: Callable = weak) -> tuple[list[dict], str | None]:
    """(계획, 사지 않는 이유). 오늘 쓸 신호가 아직 없으면 NotReady. 주문 시각이 됐는데도 없으면 late로 불러 팔 종목만 고른다."""
    if run["closing_at"]:
        return [_sell(h, "OPEN", ["모의투자 종료"], n) for n, h in enumerate(held)], "모의투자 종료 중"
    left = {r["symbol"] for r in conn.execute("SELECT DISTINCT ON (symbol) symbol, side FROM paper_plan WHERE run_id = %s AND day < %s ORDER BY symbol, day DESC", (run["id"], day)) if r["side"] == "SELL"}
    kind, name = run["strategy"].split(":", 1)
    try:
        rows, no_buy = (_forecast if kind == "forecast" else _surge)(conn, run, name, day, held)
    except NotReady:
        if not late:
            raise
        rows, no_buy = _sells_only(conn, kind, day, held), "오늘의 신호 없음"
    no_buy = no_buy or next((w for w in cal.warnings(conn, day) if w.startswith(str(day))), None)      # 개장 시각을 확인하지 못한 날
    planned = {r["symbol"] for r in rows if r["side"] == "SELL" and r["part"] == "OPEN"}
    rows = [r for r in rows if r["symbol"] not in left or r["symbol"] in planned] + \
        [_sell(h, "OPEN", [UNSOLD], n) for n, h in enumerate(held) if h["symbol"] in left - planned]
    return rows, no_buy or (check(conn, run, day) if any(r["side"] == "BUY" for r in rows) else None)


def _sells_only(conn, kind: str, day: date, held: list[dict]) -> list[dict]:
    """신호가 없는 날. 보유 종목의 청산 조건 가운데 신호가 필요 없는 것만 본다."""
    if kind != "forecast":
        return _surge_sells(conn, day, held)
    try:
        return _forecast_sells(held, decide([], _holdings(conn, day, held), LIMIT).sells)
    except NotReady:
        return []


def _sell(h: dict, part: str, reasons: list[str], rank: int) -> dict:
    return {"symbol": h["symbol"], "side": "SELL", "name": h["name"], "part": part, "rank": rank + 1, "reasons": reasons, "close": round(h["avg"], 2), "detail": {}}


def _stage(run: dict) -> Stage:
    return Stage(run["capital"], run["per_symbol"])


def _shut(conn, symbols: list[str], day: date) -> set[str]:
    """오늘 사지 않는 종목: 거래 제한이 있거나, 권리락이라 어제 종가를 기준으로 삼을 수 없는 종목"""
    return {*views.restrictions(conn, symbols), *(r["symbol"] for r in conn.execute("SELECT symbol FROM corp_schedule WHERE ex_date = %s AND symbol = ANY(%s)", (day, symbols)))}


def _markets(conn, symbols: list[str], day: date) -> dict[str, dict]:
    """오늘 아침 종목 파일의 시장과 거래 제한"""
    return {r["symbol"]: r for r in conn.execute(
        "SELECT symbol, name, market, is_halted OR is_delisting OR is_managed AS shut FROM security_master WHERE symbol = ANY(%s) AND as_of = (SELECT max(as_of) FROM security_master WHERE as_of <= %s)", (symbols, day))}


def _closes(conn, symbols: list[str], last: date) -> dict[str, float]:
    return {r["symbol"]: r["close"] for r in conn.execute(
        "SELECT DISTINCT ON (symbol) symbol, close::float8 AS close FROM price_raw WHERE trade_date = %s AND symbol = ANY(%s) ORDER BY symbol, source = 'DATA_GO_KR' DESC, revision DESC", (last, symbols))}


# ───────────── 5거래일 예측 ─────────────
def _forecast(conn, run: dict, version: str, day: date, held: list[dict]) -> tuple[list[dict], str | None]:
    """저녁에 저장한 예측과 모의 보유 종목으로 백테스트와 같은 decide()를 부른다."""
    r = conn.execute("SELECT * FROM prediction_run WHERE trade_date = %s AND version = %s", (day, version)).fetchone()
    if r is None:
        raise NotReady(f"{day} 예측이 없습니다")
    late = None if scorecard.on_time(r) else "예측 저장 시각 초과"
    every = conn.execute("SELECT p.symbol, p.exp_net::float8 AS exp, p.prob::float8 AS prob, p.excluded_by, f.base_close::float8 AS close FROM prediction p "
                         "JOIN price_range_forecast f USING (trade_date, version, symbol) WHERE trade_date = %s AND version = %s AND f.horizon = 1", (day, version)).fetchall()
    limits = _shut(conn, [x["symbol"] for x in every], day)                   # 예측한 뒤 아침에 새로 걸린 제한까지
    forecasts = [Forecast(x["symbol"], x["exp"], x["close"], x["excluded_by"] not in NOT_BLOCKED or x["symbol"] in limits) for x in every]
    d = decide(forecasts, _holdings(conn, day, held), _stage(run))
    rules, info, own = MarketRules(), _markets(conn, [f.symbol for f in d.buys], day), {x["symbol"]: x for x in every}
    atr = {x["symbol"]: x["atr"] for x in conn.execute("SELECT symbol, (features->>'atr_pct')::float8 AS atr FROM feature_snapshot WHERE trade_date = %s AND version = %s AND symbol = ANY(%s)",
                                                       (day, version, [f.symbol for f in d.buys]))}
    buys = [{"symbol": f.symbol, "side": "BUY", "name": info[f.symbol]["name"], "part": "OPEN", "rank": n, "reasons": [f"기대수익률 {f.exp_net:+.1%}"], "close": f.close,
             "cap": entry_cap(f, day, info[f.symbol]["market"], rules), "detail": {"exp": f.exp_net, "prob": own[f.symbol]["prob"], "atr": atr[f.symbol] * f.close}}
            for n, f in enumerate(d.buys, 1) if f.symbol in info and not info[f.symbol]["shut"] and atr.get(f.symbol)]
    return _forecast_sells(held, d.sells) + buys, late or r["no_buy"]


def _forecast_sells(held: list[dict], sells: dict[str, list[str]]) -> list[dict]:
    return [_sell(h, "OPEN", sells[h["symbol"]], n) for n, h in enumerate([h for h in held if h["symbol"] in sells])]


def _holdings(conn, day: date, held: list[dict]) -> list[Holding]:
    """어제 종가와 견줄 모양으로. 산 뒤의 권리 변동만큼 손절 기준가를 고친다."""
    if not held:
        return []
    last = cal.prev_open(conn, day)
    df = load_prices(conn, last, since=min(h["opened_on"] for h in held), symbols=[h["symbol"] for h in held])
    now = adjust(df, last).set_index(["symbol", "trade_date"])["close"] if len(df) else pd.Series(dtype=float)
    raw = df.set_index(["symbol", "trade_date"])["close"] if len(df) else now
    pending = {r["symbol"] for r in conn.execute("SELECT symbol FROM corp_action_now WHERE status = 'DETECTED' AND symbol = ANY(%s)", ([h["symbol"] for h in held],))}
    out = []
    for h in held:
        s, bought = h["symbol"], (h["symbol"], pd.Timestamp(h["opened_on"]))
        if s not in now.index.get_level_values(0) or bought not in now.index:
            raise NotReady(f"보유 종목 {s}의 시세가 없습니다")
        days = len(cal.open_days(conn, h["opened_on"], day))
        out.append(Holding(s, float(now[s].iloc[-1]), h["stop"] * float(now[bought] / raw[bought]), days, s in pending))
    return out


# ───────────── 급등 관찰 후보 ─────────────
def _surge(conn, run: dict, rule: str, day: date, held: list[dict]) -> tuple[list[dict], str | None]:
    """어젯밤에 적은 후보를 순서대로. 급등 연구와 같은 규칙으로 사고판다: 전일 종가의 ±3% 안에서만 사서 5거래일째 장 끝 무렵에 판다."""
    scan = conn.execute("SELECT as_of FROM surge_scan WHERE rule = %s AND target = %s", (rule, day)).fetchone()
    if scan is None:
        raise NotReady(f"{day}의 급등 관찰 후보가 없습니다")
    picks = conn.execute("SELECT symbol, name, rank FROM surge_watch WHERE rule = %s AND as_of = %s ORDER BY rank", (rule, scan["as_of"])).fetchall()
    symbols = [p["symbol"] for p in picks]
    limits, info, close, mine = _shut(conn, symbols, day), _markets(conn, symbols, day), _closes(conn, symbols, scan["as_of"]), {h["symbol"] for h in held}
    rules, good = MarketRules(), [p for p in picks if p["symbol"] not in mine and p["symbol"] not in limits and p["symbol"] in close and p["symbol"] in info and not info[p["symbol"]]["shut"]]
    buys = [{"symbol": p["symbol"], "side": "BUY", "name": p["name"], "part": "OPEN", "rank": p["rank"], "reasons": [f"{NAMES.get(rule, rule)} {p['rank']}순위"], "close": close[p["symbol"]],
             "cap": rules.floor(close[p["symbol"]] * (1 + ENTRY_GAP), day, info[p["symbol"]]["market"]), "low": close[p["symbol"]] * (1 - ENTRY_GAP), "detail": {}}
            for p in good][:max(0, _stage(run).slots - len(held))]
    return _surge_sells(conn, day, held) + buys, None


def _surge_sells(conn, day: date, held: list[dict]) -> list[dict]:
    out = []
    for n, h in enumerate(held):
        days = len(cal.open_days(conn, h["opened_on"], day))
        if days >= watch.HOLD:
            out.append(_sell(h, "CLOSE" if days == watch.HOLD else "OPEN", [f"{watch.HOLD}거래일 보유"] if days == watch.HOLD else [UNSOLD], n))
    return out


