"""매일 도는 예측: 21:00 예측 → 07:50 잠금 → 다음 날 확정 시세로 다시 계산 → 5거래일 뒤 채점.

저장한 예측은 고치지 않는다. 틀린 예측이 조용히 사라지지 않도록 대상 종목 전부를 저장하고 전부 채점한다.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
from psycopg.types.json import Jsonb

from .. import cal, db, mail
from ..http import NotReady
from ..jobs import Collector
from ..parse import payload_hash
from ..scorecard import DEADLINE, models_for, monitor
from . import features, judge, learn, panel, train, trials
from .dataset import labels
from .features import NAMES, SETS, Rows
from .rules import (
    HORIZON,
    STAGES,
    Decision,
    Forecast,
    Holding,
    MarketRules,
    decide,
    entry_cap,
)

log = logging.getLogger("stockdash")

HISTORY = 420                  # 읽는 거래일 수. 시장 정보의 250일 평균 앞에 대상 종목 조건 150일이 더 필요하다
MIN_COVER = 0.99               # 어제 대상이던 종목 가운데 오늘 시세가 있어야 하는 비율
MAX_ODD = 3                    # 이상한 입력이 이보다 많으면 사지 않는다


def target(conn, now: datetime) -> tuple[date, date]:
    """(예측할 날 D, 자료의 마지막 날 D−1). 그날 07:50 전이면 아직 오늘 것을 예측할 수 있다."""
    today = now.date()
    d = today if cal.get(conn, today)["is_open"] and now.time() < DEADLINE else cal.next_open(conn, today)
    return d, cal.prev_open(conn, d)


def load(conn, last: date, known_at: datetime, final_prices: bool = False) -> tuple[panel.Panel, Rows]:
    days = conn.execute("SELECT trade_date AS d FROM trading_calendar WHERE is_open AND trade_date <= %s AND trade_date >= "
                        "(SELECT min(trade_date) FROM price_raw) ORDER BY 1 DESC LIMIT %s", (last, HISTORY)).fetchall()
    if len(days) < 2:
        raise NotReady("시세가 부족합니다")
    p = panel.load(conn, last, since=days[-1]["d"], known_at=known_at, final_prices=final_prices)
    return p, features.build(p, first=len(p.days) - 1)


def coverage(p: panel.Panel) -> float:
    """어제 대상이던 종목 가운데 오늘 시세가 들어온 비율"""
    before = features.eligible(p.upto(len(p.days) - 2))[-1]
    return float(np.mean(p.f["present"][-1][before] > 0)) if before.any() else 0.0


# ───────────── 계산 ─────────────
@dataclass(frozen=True)
class Daily:
    """하루치 계산 결과. 저장할 때와 다음 날 견줄 때 같은 함수로 만든다."""
    symbols: list[str]
    close: np.ndarray
    raw: np.ndarray
    prob: np.ndarray
    base: float
    exp: np.ndarray
    rank: np.ndarray
    caps: dict[str, int]                       # 모델이 고른 종목 → 매수 상한
    excluded: dict[str, str]                   # 기대가 0보다 큰데 후보가 아닌 종목 → 이유
    decision: Decision
    holdings: list[Holding]
    odd: dict[str, float | None]
    no_buy: str | None
    rows: Rows
    ranges: np.ndarray
    range_kind: str
    skipped: int                               # 변동성을 구하지 못해 예측하지 않은 종목

    @property
    def hash(self) -> str:
        h = hashlib.sha256("\n".join(self.symbols).encode())
        for a in (self.rows.X, self.rows.vol, self.close):
            h.update(np.ascontiguousarray(a).tobytes())
        return h.hexdigest()


def compute(conn, m: dict, models: dict, p: panel.Panel, r: Rows, d: date, at: datetime) -> Daily:
    """at: 거래 제한을 어느 시각까지 받은 것으로 볼지"""
    good = np.isfinite(r.vol)
    skipped, r = int((~good).sum()), Rows(r.t[good], r.col[good], r.X[good], r.vol[good])
    if not len(r.t):
        raise RuntimeError("예측할 종목이 없습니다")
    raw, c = models["model"].predict(r.X), models["calib"]
    prob, exp = c.prob(raw), c.exp_net(raw, r.vol)
    symbols, close = p.symbols[r.col].tolist(), p.f["close"][-1, r.col]
    order = sorted(range(len(symbols)), key=lambda i: (-exp[i], symbols[i]))
    rank = np.empty(len(symbols), dtype=int)
    rank[order] = np.arange(1, len(symbols) + 1)

    odd = models["inputs"].odd(r.X)
    # 재학습이 늦으면 이전 모델로 청산 판정과 기록만 이어 간다
    no_buy = "이번 반기 모델 없음" if d > m["valid_to"] else "보정 구간에서 예측력이 없음" if c.b == 0 or c.c == 0 else "입력 이상" if len(odd) > MAX_ODD else None
    limits = {x["symbol"]: x["reasons"] for x in conn.execute(
        "SELECT DISTINCT ON (symbol) symbol, blocked, reasons FROM restriction WHERE checked_at <= %s "
        "ORDER BY symbol, id DESC", (at,)) if x["blocked"]}
    held = positions(conn, m["version"], p)
    # 후보를 모두 빼는 날에도 백테스트처럼 매도 판정은 그대로 한다
    forecasts = [Forecast(s, float(e), float(cl), no_buy is not None or s in limits)
                 for s, e, cl in zip(symbols, exp, close, strict=True)]
    stage = STAGES["SMALL" if m["stage"] == "SMALL" else "AUTO"]        # 관찰과 모의는 자동과 같은 한도로 본다
    decision = decide(forecasts, held, stage)
    rules, kosdaq = MarketRules(), dict(zip(symbols, p.f["kosdaq"][-1, r.col] == 1, strict=True))
    caps = {f.symbol: entry_cap(f, d, "KOSDAQ" if kosdaq[f.symbol] else "KOSPI", rules) for f in decision.buys}
    mine = {h.symbol for h in held}
    excluded = {f.symbol: "보유 중" if f.symbol in mine else ", ".join(limits[f.symbol]) if f.symbol in limits
                else no_buy or "자리 없음" for f in forecasts if f.exp_net > 0 and f.symbol not in caps}
    ranges = models["range"].predict(r.X, r.vol) if "range" in models else learn.simple_range(r.vol)
    return Daily(symbols, close, raw, prob, c.base, exp, rank, caps, excluded, decision, held, odd, no_buy, r, ranges,
                 "MODEL" if "range" in models else "SIMPLE", skipped)


def positions(conn, version: str, p: panel.Panel) -> list[Holding]:
    """D−1일 저녁에 가지고 있던 종목. 산 뒤의 권리 변동만큼 손절 기준가를 고친다."""
    last, out = p.days[-1].date(), []
    where = {s: i for i, s in enumerate(p.symbols.tolist())}
    for h in conn.execute("SELECT symbol, opened_on, stop_price::float8 AS stop FROM position WHERE version = %s AND qty > 0 "
                          "AND opened_on <= %s AND (closed_on IS NULL OR closed_on > %s) ORDER BY symbol", (version, last, last)):
        i, t = where.get(h["symbol"]), int(np.searchsorted(p.days, np.datetime64(h["opened_on"])))
        if i is None or not np.isfinite(cum := panel._ffill(p.f["cum"][:, [i]])[:, 0])[t]:
            raise RuntimeError(f"보유 종목 {h['symbol']}의 시세가 없어 판정하지 못합니다")
        close = panel._ffill(p.f["close"][:, [i]])[-1, 0]
        out.append(Holding(h["symbol"], float(close), float(h["stop"] * cum[-1] / cum[t]), len(p.days) - t + 1,
                           bool(p.f["pending"][-1, i] > 0)))
    return out


# ───────────── 21:00 예측 ─────────────
def predict(c: Collector) -> bool:
    return c.run("predict", c.today, lambda: _predict(c))


def _predict(c: Collector) -> dict:
    conn = c.conn
    d, last = target(conn, c.now())
    models = models_for(conn, d)
    if not models:
        return {"skipped": "아직 쓸 모델이 없습니다"}
    done = {r["version"] for r in conn.execute("SELECT version FROM prediction_run WHERE trade_date = %s", (d,))}
    left = [m for m in models if m["version"] not in done]
    if not left:
        return {"skipped": f"{d} 예측이 이미 있습니다"}
    newest = {r["i"]: r["d"] for r in conn.execute(
        "SELECT 'price' AS i, max(trade_date) AS d FROM price_raw UNION ALL SELECT i, (SELECT max(trade_date) FROM index_raw "
        "WHERE index_code = i) FROM unnest(ARRAY['KOSPI','KOSDAQ']) i")}
    if any(v is None or v < last for v in newest.values()):
        raise NotReady(f"{last} 시세나 지수가 아직 다 들어오지 않았습니다")
    known = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    p, r = load(conn, last, known)
    cover = coverage(p)
    if cover < MIN_COVER:
        raise NotReady(f"대상 종목 가운데 {cover:.1%}만 {last} 시세가 있습니다")
    out = {}
    for m in left:
        recipe = m["recipe"]
        if payload_hash(trials.recipe(recipe["model"], recipe["info"])) != m["recipe_hash"]:
            raise RuntimeError(f"코드의 설정이 {m['version']}과 다릅니다. 바꾼 방법은 새 실험으로 등록해야 합니다")
        models_ = train.open_model(m)
        day = compute(conn, m, models_, p, r, d, c.now())
        why = learn.reasons(SETS[recipe["info"]], models_["model"].explain(day.rows.X), day.raw, models_["calib"])
        now = c.now()
        if target(conn, now)[0] != d:
            raise RuntimeError(f"{DEADLINE:%H:%M}이 지나 {d} 예측을 저장하지 않습니다")
        save(conn, m, day, why, d, last, known, now, cover)
        text = f"{d:%-m월 %-d일}에 모델 선정 종목 {len(day.caps)}개, 팔 종목 {len(day.decision.sells)}개"
        db.alert(conn, "ACTION" if d > m["valid_to"] else "INFO", f"{m['version']}: {text}" + (f" ({day.no_buy})" if day.no_buy else ""))
        out[m["version"]] = {"rows": len(day.symbols), "candidates": len(day.caps), "no_buy": day.no_buy, "odd": day.odd}
    return {"trade_date": str(d), **out}


def save(conn, m: dict, x: Daily, why: list, d: date, last: date, known: datetime, now: datetime, cover: float) -> None:
    """한 묶음으로 저장한다. 하나라도 실패하면 모두 되돌린다."""
    v = m["version"]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "INSERT INTO prediction_run (trade_date, version, model_id, last_day, known_at, row_count, candidates, odd_inputs, "
            "no_buy, range_kind, detail, input_hash, saved_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (d, v, m["model_id"], last, known, len(x.symbols), len(x.caps), list(x.odd), x.no_buy, x.range_kind,
             Jsonb({"cover": cover, "skipped": x.skipped, "psi": x.odd}), x.hash, now))
        hashes = []
        for i in range(len(x.symbols)):
            row = {n: None if np.isnan(a) else round(float(a), 6) for n, a in zip(NAMES, x.rows.X[i], strict=True)}
            hashes.append((row, payload_hash({**row, "vol": float(x.rows.vol[i]), "close": float(x.close[i])})))
        cur.executemany("INSERT INTO feature_snapshot (trade_date, symbol, version, features, input_hash, created_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        [(d, s, v, Jsonb(f), h, now) for s, (f, h) in zip(x.symbols, hashes, strict=True)])
        cur.executemany(
            "INSERT INTO prediction (trade_date, version, symbol, model_id, prob, base_prob, exp_net, rank, entry_cap, "
            "is_candidate, excluded_by, input_hash, saved_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [(d, v, s, m["model_id"], float(x.prob[i]), x.base, float(x.exp[i]), int(x.rank[i]), x.caps.get(s), s in x.caps,
              x.excluded.get(s), hashes[i][1], now) for i, s in enumerate(x.symbols)])
        with cur.copy("COPY price_range_forecast (trade_date, version, symbol, horizon, base_close, q10, q50, q90) "
                      "FROM STDIN") as copy:
            for i, s in enumerate(x.symbols):
                for h in range(HORIZON):
                    copy.write_row((d, v, s, h + 1, float(x.close[i]), *map(float, x.ranges[i, h])))
        cur.executemany("INSERT INTO prediction_reason (trade_date, version, symbol, top, rest) VALUES (%s, %s, %s, %s, %s)",
                        [(d, v, s, Jsonb(top), rest) for s, (top, rest) in zip(x.symbols, why, strict=True)])
        for h in x.holdings:
            sell, wait = x.decision.sells.get(h.symbol), h.symbol in x.decision.defers
            cur.execute("INSERT INTO exit_decision (decided_for, version, symbol, decision, reasons, close, stop_price, "
                        "holding_days) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (d, v, h.symbol, "DEFER" if wait else "SELL" if sell else "HOLD",
                         ["권리 변동 확인 중"] if wait else sell or [], h.close, h.stop, h.day_tomorrow))


# ───────────── 07:50 잠금 ─────────────
def digest(conn, d: date, version: str) -> tuple[str, int]:
    """저장한 예측 전체의 해시. 한 글자라도 바뀌면 달라진다."""
    h, n = hashlib.sha256(), 0
    run = conn.execute("SELECT model_id, input_hash, saved_at::text AS at FROM prediction_run WHERE trade_date = %s "
                       "AND version = %s", (d, version)).fetchone()
    h.update(f"{d}|{version}|{run['model_id']}|{run['input_hash']}|{run['at']}\n".encode())
    for r in conn.execute(
            "SELECT concat_ws('|', symbol, prob, base_prob, exp_net, rank, coalesce(entry_cap::text, '-'), is_candidate, "
            "coalesce(excluded_by, '-'), input_hash) AS line FROM prediction WHERE trade_date = %s AND version = %s "
            "ORDER BY symbol COLLATE \"C\"", (d, version)):
        h.update((r["line"] + "\n").encode())
        n += 1
    return h.hexdigest(), n


def lock(c: Collector) -> bool:
    return c.run("lock", c.today, lambda: _lock(c), once=True)


def _lock(c: Collector) -> dict:
    conn, d = c.conn, c.today
    if not cal.get(conn, d)["is_open"]:
        return {"skipped": "휴장"}
    if c.now().time() < DEADLINE:
        raise NotReady(f"{DEADLINE:%H:%M}부터 잠급니다")
    if not (versions := [m["version"] for m in models_for(conn, d)]):
        return {"skipped": "아직 쓸 모델이 없습니다"}
    runs = {r["version"] for r in conn.execute("SELECT version FROM prediction_run WHERE trade_date = %s", (d,))}
    locked = {r["version"] for r in conn.execute("SELECT version FROM prediction_digest WHERE trade_date = %s", (d,))}
    for v in sorted(runs - locked):
        text, n = digest(conn, d, v)
        conn.execute("INSERT INTO prediction_digest (trade_date, version, row_count, digest, locked_at) VALUES (%s, %s, %s, %s, %s)",
                     (d, v, n, text, c.now()))
    if missing := [v for v in versions if v not in runs]:
        text = f"{d} 예측이 없습니다: {', '.join(missing)}. 이날은 관찰 기록에서 빠집니다"
        if not conn.execute("SELECT 1 FROM alert_log WHERE message = %s", (text,)).fetchone():
            db.alert(conn, "ACTION", text)
    rows = conn.execute("SELECT * FROM prediction_digest WHERE trade_date = %s AND emailed_at IS NULL ORDER BY version", (d,)).fetchall()
    body = "".join(f"{r['trade_date']} {r['version']} {r['row_count']}건\n{r['digest']}\n\n" for r in rows)
    sent = bool(rows) and mail.send(c.settings, f"예측 해시 {d}", body)
    if sent:
        conn.execute("UPDATE prediction_digest SET emailed_at = %s WHERE trade_date = %s AND emailed_at IS NULL", (c.now(), d))
    return {"locked": len(runs), "missing": missing, "email": "보냄" if sent else "설정 없음" if rows else "이미 보냄"}


# ───────────── 다음 날 13:50 다시 계산하고 채점 ─────────────
def score(c: Collector) -> bool:
    return all([c.run("recheck", c.today, lambda: _each(c, _pending_checks(c), _recheck)),
                c.run("score", c.today, lambda: _score_all(c))])


def _official(conn) -> date:
    return conn.execute("SELECT coalesce(max(trade_date), '1900-01-01') AS d FROM price_raw WHERE source = 'DATA_GO_KR'").fetchone()["d"]


def _each(c: Collector, todo: list[tuple[dict, date]], work) -> dict:
    """(예측 묶음, 필요한 공식 시세 날짜)를 차례로 한다. 하나가 실패해도 나머지는 한다."""
    have, done, failed = _official(c.conn), [], []
    ready = [r for r, need in todo if need <= have]
    for r in ready:
        try:
            work(c, r)
            done.append(str(r["trade_date"]))
        except (ValueError, RuntimeError, OSError) as e:
            failed.append(f"{r['trade_date']} {r['version']}: {e}")
    if failed:
        raise RuntimeError("; ".join(failed))
    if len(ready) < len(todo):
        raise NotReady(f"공식 시세가 {have}까지 있습니다. 아직 {len(todo) - len(ready)}건을 기다립니다")
    return {"done": done}


def _pending_checks(c: Collector) -> list[tuple[dict, date]]:
    rows = c.conn.execute("SELECT r.* FROM prediction_run r LEFT JOIN prediction_check k USING (trade_date, version) "
                          "WHERE k.version IS NULL AND r.last_day < %s ORDER BY trade_date, version", (c.today,)).fetchall()
    return [(r, r["last_day"]) for r in rows]


def _recheck(c: Collector, run: dict) -> None:
    """그때 알던 공시와 제한은 그대로 두고, 시세만 확정된 공식 값으로 바꿔 같은 신호가 나오는지 본다."""
    conn, d, v = c.conn, run["trade_date"], run["version"]
    m = conn.execute("SELECT m.*, (SELECT stage FROM stage_history s WHERE s.version = m.version AND at <= %s ORDER BY id DESC "
                     "LIMIT 1) AS stage FROM model_artifact m WHERE model_id = %s", (run["known_at"], run["model_id"])).fetchone()
    p, r = load(conn, run["last_day"], run["known_at"], final_prices=True)
    x = compute(conn, m, train.open_model(m), p, r, d, run["saved_at"])
    old = {q["symbol"]: q for q in conn.execute("SELECT symbol, prob::float8 AS prob, entry_cap::int AS cap FROM prediction "
                                                "WHERE trade_date = %s AND version = %s", (d, v))}
    before = {s: q["cap"] for s, q in old.items() if q["cap"] is not None}
    now = dict(zip(x.symbols, x.prob, strict=True))
    both = [abs(now[s] - q["prob"]) for s, q in old.items() if s in now]
    detail = {"max_prob_diff": float(max(both, default=0)), "gone": sorted(set(old) - set(now))[:20],
              "new": sorted(set(now) - set(old))[:20],
              "changed": {s: [before.get(s), x.caps.get(s)] for s in sorted({*before, *x.caps}) if before.get(s) != x.caps.get(s)}}
    locked = conn.execute("SELECT digest FROM prediction_digest WHERE trade_date = %s AND version = %s", (d, v)).fetchone()
    digest_ok = digest(conn, d, v)[0] == locked["digest"] if locked else None
    same = not detail["changed"]
    with conn.transaction():
        conn.execute("INSERT INTO prediction_check (trade_date, version, same, digest_ok, detail) VALUES (%s, %s, %s, %s, %s)",
                     (d, v, same, digest_ok, Jsonb(detail)))
        if not same:
            db.alert(conn, "ACTION", f"{d} {v}: 확정 시세로 다시 계산하니 모델 선정 종목이 {len(detail['changed'])}건 다릅니다")
        if digest_ok is False:
            db.alert(conn, "CRITICAL", f"{d} {v}: 저장한 예측이 잠근 뒤에 바뀌었습니다")


def _score_all(c: Collector) -> dict:
    conn, todo = c.conn, []
    for r in conn.execute("SELECT r.* FROM prediction_run r LEFT JOIN score_day s USING (trade_date, version) "
                          "WHERE s.version IS NULL ORDER BY trade_date, version").fetchall():
        days = [d for d in cal.open_days(conn, r["trade_date"], c.today) if d < c.today]
        if len(days) >= HORIZON:
            todo.append((r, days[HORIZON - 1]))
    before = conn.execute("SELECT detail FROM job_run WHERE job = 'score' AND status = 'OK' ORDER BY started_at DESC LIMIT 1").fetchone()
    out = _each(c, todo, _score)
    out["flags"] = {}
    for m in models_for(conn, c.today):
        now = out["flags"][m["version"]] = monitor(conn, m["version"])["flags"]
        old = ((before or {}).get("detail") or {}).get("flags", {}).get(m["version"], [])
        for f in now:
            if f not in old:
                db.alert(conn, "ACTION", f"{m['version']}: {FLAG_TEXT[f]}")
    return out


FLAG_TEXT = {"ic": "최근 60일 예측 순위가 실제와 맞지 않습니다", "brier": "최근 60일 확률이 평소 확률보다 정확하지 않습니다",
             "slope": "확률의 차이가 실제 차이로 이어지지 않습니다", "cover": "가격 범위에 들어온 비율이 75~85%를 벗어났습니다"}


def _score(c: Collector, run: dict) -> None:
    conn, d, v = c.conn, run["trade_date"], run["version"]
    days = cal.open_days(conn, d, c.today)[:HORIZON]
    p = panel.load(conn, days[-1], since=run["last_day"])
    old = conn.execute("SELECT symbol, prob::float8 AS prob, base_prob::float8 AS base FROM prediction WHERE trade_date = %s "
                       "AND version = %s ORDER BY symbol", (d, v)).fetchall()
    where = {s: i for i, s in enumerate(p.symbols.tolist())}
    col = np.array([where[q["symbol"]] for q in old])
    # 학습할 때와 같은 함수로 정답을 만든다
    lab = labels(p, Rows(np.zeros(len(old), dtype=int), col, np.empty((len(old), 0)), np.empty(len(old))))
    q = np.full((len(old), HORIZON, 2), np.nan)
    spot = {x["symbol"]: i for i, x in enumerate(old)}
    for x in conn.execute("SELECT symbol, horizon, q10::float8, q90::float8 FROM price_range_forecast WHERE trade_date = %s "
                          "AND version = %s", (d, v)):
        q[spot[x["symbol"]], x["horizon"] - 1] = x["q10"], x["q90"]
    prob, base = (np.array([x[k] for x in old]) for k in ("prob", "base"))
    ok = np.isfinite(lab.ret)
    if not ok.any():
        raise RuntimeError("시가가 있는 종목이 하나도 없습니다")
    ks = {x["trade_date"]: x for x in conn.execute(
        "SELECT DISTINCT ON (trade_date) trade_date, open::float8, close::float8 FROM index_raw WHERE index_code = 'KOSPI' "
        "AND trade_date = ANY(%s) ORDER BY trade_date, revision DESC", ([days[0], days[-1]],))}
    if len(ks) < 2 or not ks[days[0]]["open"]:
        raise RuntimeError("코스피 시가나 종가가 없습니다")
    kospi = ks[days[-1]]["close"] / ks[days[0]]["open"] - 1
    ic = float(judge.daily_ic(np.zeros(ok.sum(), dtype=int), prob[ok], lab.ret[ok]).iloc[0])
    model, plain = judge.brier(np.zeros(ok.sum()), prob[ok], base[ok], lab.y[ok])
    inside = (lab.path >= q[:, :, 0]) & (lab.path <= q[:, :, 1])
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany("INSERT INTO score (trade_date, version, symbol, realized_ret, hit, kospi_ret) VALUES (%s, %s, %s, %s, %s, %s)",
                        [(d, v, old[i]["symbol"], float(lab.ret[i]), bool(lab.y[i]), kospi) for i in np.flatnonzero(ok)])
        cur.execute("INSERT INTO score_day (trade_date, version, scored, missing, ic, brier, brier_base, cover) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (d, v, int(ok.sum()), int((~ok).sum()), ic, model, plain, inside.mean(axis=0).tolist()))
