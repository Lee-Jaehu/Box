"""저장한 예측의 성적. 비율에는 언제나 오차를 붙이고, 5일씩 겹치는 표본은 날짜를 묶어 오차를 구한다."""

from datetime import date, datetime, time, timedelta

import numpy as np
from psycopg.rows import tuple_row

from . import cal
from .config import KST
from .model import judge
from .model.rules import COST

DEADLINE = time(7, 50)         # 이때까지 저장하지 않은 예측은 무효다
RECENT = 60                    # 감시하는 거래일 수
BLOCK = 5
NEED_DAYS, NEED_SIGNALS = 40, 30     # 관찰 → 모의 (초안)
MIN_SCORED = 20                # 확률 묶음을 그릴 수 있는 채점 일수
STAGE_TEXT = {"OBSERVE": "관찰", "PAPER": "모의", "SMALL": "소액 실전", "AUTO": "자동", "RETIRED": "사용 안 함"}


def error(day: np.ndarray, value: np.ndarray, count: int = 2000) -> float | None:
    """평균의 95% 오차. day는 거래일 번호이고 5거래일을 한 묶음으로 다시 뽑는다. 묶음이 4개보다 적으면 구하지 않는다."""
    if not len(day):
        return None
    _, block = np.unique(day // BLOCK, return_inverse=True)
    k = block.max() + 1
    if k < 4:
        return None
    total, n = np.bincount(block, value, k), np.bincount(block, minlength=k)
    pick = np.random.default_rng(0).integers(0, k, (count, k))
    return float(1.96 * np.std(total[pick].sum(axis=1) / n[pick].sum(axis=1)))


def _pairs(conn, version: str, days: list[date], only_candidates: bool = False) -> np.ndarray:
    """(날짜 번호, 확률, 평소 확률, 맞음, 실제 수익, 코스피) 행"""
    cur = conn.cursor(row_factory=tuple_row)
    rows = cur.execute(
        "SELECT trade_date, prob::float8, base_prob::float8, hit::int, realized_ret::float8, kospi_ret::float8 "
        "FROM prediction JOIN score USING (trade_date, version, symbol) WHERE version = %s AND trade_date = ANY(%s) "
        "AND (is_candidate OR NOT %s) ORDER BY trade_date, symbol", (version, days, only_candidates)).fetchall()
    number = {d: i for i, d in enumerate(days)}
    return np.array([(number[r[0]], *r[1:]) for r in rows], dtype=float).reshape(-1, 6)


def monitor(conn, version: str, count: int = RECENT) -> dict:
    """최근 count거래일의 전 종목 예측 성적"""
    rows = conn.execute("SELECT trade_date, scored, ic::float8, brier::float8, brier_base::float8, cover::float8[] FROM score_day "
                        "WHERE version = %s ORDER BY trade_date DESC LIMIT %s", (version, count)).fetchall()[::-1]
    out = {"days": len(rows), "first": None, "last": None, "ic": None, "ic_err": None, "gain": None, "gain_err": None,
           "cover": None, "slope": None, "rows": 0, "daily": [], "deciles": [], "flags": []}
    if not rows:
        return out
    n = np.arange(len(rows))
    ic, brier, plain = (np.array([r[k] for r in rows]) for k in ("ic", "brier", "brier_base"))
    out |= {"first": rows[0]["trade_date"], "last": rows[-1]["trade_date"], "rows": sum(r["scored"] for r in rows),
            "ic": float(ic.mean()), "ic_err": error(n, ic),
            # 평소 확률보다 오차가 몇 % 작은지. 분모는 거의 변하지 않으므로 고정으로 본다
            "gain": float(1 - brier.mean() / plain.mean()),
            "gain_err": None if (e := error(n, plain - brier)) is None else e / float(plain.mean()),
            "cover": float(np.mean([r["cover"] for r in rows])),
            "daily": [{"d": r["trade_date"], "ic": r["ic"]} for r in rows]}
    p = _pairs(conn, version, [r["trade_date"] for r in rows])
    spread = p[:, 1] - p[:, 1].mean()
    if spread.any():
        out["slope"] = float(spread @ p[:, 3] / (spread @ spread))   # 예측이 1%p 높을 때 실제로는 몇 %p 높았나
    if len(rows) >= MIN_SCORED:
        out["deciles"] = judge.deciles(p[:, 0].astype(int), p[:, 1], p[:, 3])
    if len(rows) >= count:
        bad = {"ic": out["ic"] <= 0, "brier": out["gain"] < 0, "slope": out["slope"] is None or out["slope"] < 0.5,
               "cover": not 0.75 <= out["cover"] <= 0.85}
        out["flags"] = [k for k, v in bad.items() if v]
    return out


def signals(conn, version: str) -> dict:
    """실제 후보만의 성적. D일 시가에 사서 5거래일째 종가에 팔고 비용 0.43%를 뺀 값이다."""
    days = [r["d"] for r in conn.execute("SELECT trade_date AS d FROM score_day WHERE version = %s ORDER BY 1", (version,))]
    p = _pairs(conn, version, days, only_candidates=True)
    out = {"n": len(p), "hits": 0, "hit_err": None, "base": None, "net": None, "net_err": None, "kospi": None, "weekly": []}
    if not len(p):
        return out
    net = p[:, 4] - COST
    out |= {"hits": int(p[:, 3].sum()), "hit_err": error(p[:, 0], p[:, 3]), "base": float(p[:, 2].mean()),
            "net": float(net.mean()), "net_err": error(p[:, 0], net), "kospi": float(p[:, 5].mean())}
    week = np.array([days[int(i)] - timedelta(days=days[int(i)].weekday()) for i in p[:, 0]])
    out["weekly"] = [{"from": w, "to": max(days[int(i)] for i in p[week == w, 0]), "n": int((week == w).sum()),
                      "mine": float(net[week == w].mean()), "kospi": float(p[week == w, 5].mean())} for w in sorted(set(week))]
    return out


def on_time(run: dict) -> bool:
    return run["saved_at"] < datetime.combine(run["trade_date"], DEADLINE, KST)


def progress(conn, version: str, now: datetime) -> dict | None:
    """관찰에서 모의로 올라가는 조건 네 가지. 저장과 재계산은 최근 40거래일을 본다."""
    runs = {r["trade_date"]: r for r in conn.execute(
        "SELECT r.trade_date, r.saved_at, r.candidates, r.row_count, k.same, k.digest_ok, d.digest, d.emailed_at, "
        "s.trade_date IS NOT NULL AS scored FROM prediction_run r LEFT JOIN prediction_check k USING (trade_date, version) "
        "LEFT JOIN prediction_digest d USING (trade_date, version) LEFT JOIN score_day s USING (trade_date, version) "
        "WHERE version = %s", (version,))}
    if not runs:
        return None
    end = now.date() if now.time() >= DEADLINE else now.date() - timedelta(days=1)
    expected = cal.open_days(conn, min(runs), end)
    good = [d for d in expected if d in runs and on_time(runs[d])]
    window = expected[-NEED_DAYS:]
    missing = [d for d in window if d not in good]
    seen = [runs[d] for d in window if d in runs and runs[d]["same"] is not None]
    wrong = [r["trade_date"] for r in seen if not r["same"] or r["digest_ok"] is False]
    count = sum(runs[d]["candidates"] for d in good)
    checks = [
        {"id": "days", "value": len(good), "need": NEED_DAYS, "ok": len(good) >= NEED_DAYS},
        {"id": "signals", "value": count, "need": NEED_SIGNALS, "ok": count >= NEED_SIGNALS},
        {"id": "saved", "value": len(window) - len(missing), "need": len(window), "ok": not missing if window else None},
        {"id": "same", "value": len(seen) - len(wrong), "need": len(seen), "ok": not wrong if seen else None}]
    return {"first": min(runs), "checks": checks, "ready": all(c["ok"] for c in checks), "missing": missing, "wrong": wrong,
            "records": [{"d": d, **({"saved_at": runs[d]["saved_at"].astimezone(KST), "on_time": on_time(runs[d]),
                                     "rows": runs[d]["row_count"], "candidates": runs[d]["candidates"],
                                     "digest": (runs[d]["digest"] or "")[:12] or None, "emailed": runs[d]["emailed_at"] is not None,
                                     "same": runs[d]["same"], "scored": runs[d]["scored"]} if d in runs else {"saved_at": None})}
                        for d in sorted({*window, *(x for x in runs if x > end)}, reverse=True)]}


def models_for(conn, d: date) -> list[dict]:
    """그날 쓸 모델. 은퇴하지 않은 버전마다 가장 새것 하나이고, 쓰는 기간이 지났을 수도 있다."""
    rows = conn.execute(
        "SELECT DISTINCT ON (m.version) m.*, v.recipe, v.recipe_hash, (SELECT stage FROM stage_history s "
        "WHERE s.version = m.version ORDER BY id DESC LIMIT 1) AS stage FROM model_artifact m "
        "JOIN strategy_version v USING (version) WHERE valid_from <= %s "
        "ORDER BY m.version, m.valid_from DESC, m.created_at DESC", (d,)).fetchall()
    return [r for r in rows if r["stage"] != "RETIRED"]


def versions(conn) -> list[dict]:
    """예측을 저장한 버전. 가장 새것이 앞이다."""
    return conn.execute(
        "SELECT v.version, coalesce((SELECT stage FROM stage_history s WHERE s.version = v.version ORDER BY id DESC LIMIT 1), "
        "'OBSERVE') AS stage FROM strategy_version v WHERE EXISTS (SELECT 1 FROM prediction_run r WHERE r.version = v.version) "
        "ORDER BY v.created_at DESC, v.version DESC").fetchall()


def card(conn, now: datetime, version: str | None = None) -> dict:
    """S5 성적표"""
    every = versions(conn)
    pick = next((v for v in every if v["version"] == version), every[0] if every else None)
    out = {"versions": [v["version"] for v in every], "version": None, "stage": None, "progress": None, "signals": None, "live": None}
    if pick:
        out |= {"version": pick["version"], "stage": pick["stage"], "progress": progress(conn, pick["version"], now),
                "signals": signals(conn, pick["version"]), "live": monitor(conn, pick["version"])}
    return out
