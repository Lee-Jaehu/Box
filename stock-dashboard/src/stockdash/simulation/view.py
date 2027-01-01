"""시뮬레이션 화면이 읽는 것"""

import threading

import numpy as np

from ..brain import stats
from . import config, dataset, execution, explain, store, timeline, universe
from .config import BadPlan, Plan

RUNS = 30
_lock, _seen = threading.Lock(), {}


def outline(conn) -> dict | None:
    """가장 새 조건 자료의 크기: 거래일, 시장마다의 첫날과 하루 적격 종목 수"""
    head = conn.execute("SELECT as_of, at, info->'days' AS days, info->'parts' AS parts FROM screen_set ORDER BY as_of DESC LIMIT 1").fetchone()
    if head is None:
        return None
    with _lock:
        if _seen.get("at") != head["at"]:
            part = {}
            for k in ("t", "f:market"):
                kind, shape = head["parts"][k]
                body = conn.execute("SELECT body FROM screen_part WHERE as_of = %s AND part = %s", (head["as_of"], k), binary=True).fetchone()["body"]
                part[k] = np.frombuffer(body, dtype=kind).reshape(shape)
            T, out = len(head["days"]), {}
            for m in config.MARKETS:
                t = part["t"][np.ones(len(part["t"]), dtype=bool) if m == "ALL" else part["f:market"] == (m == "KOSDAQ")]
                if len(t):
                    out[m] = {"first": int(t.min()), "per_day": round(len(t[t >= T - 500]) / len(np.unique(t[t >= T - 500]))), "each": np.bincount(t, minlength=T)}
            _seen.update(at=head["at"], got={"T": T, "from": head["days"][0], "to": head["days"][-1], "days": head["days"], "markets": out})
        return _seen["got"]


def check(conn, body: dict) -> dict:
    """실행하기 전에 보이는 것: 할 수 있는 시점의 수, 예측 결과의 수, 학습 횟수, 알아 둘 점"""
    plan = config.clean(body)
    o = outline(conn)
    if o is None:
        raise BadPlan("조건 자료 없음 (stockdash screen)")
    m = o["markets"].get(plan.market)
    if m is None:
        raise BadPlan("대상 종목 없음")
    longest = max([*plan.horizons, *(x[1] for x in dataset.LEVELS.values() if plan.surge)])
    notes = []
    try:
        t = timeline.build(o["T"], m["first"], plan.rounds, plan.step, plan.train_years, plan.retrain, longest)
    except ValueError as e:
        raise BadPlan(f"예측할 시점 없음. 학습 {plan.train_years}년과 결과 확인 {longest}거래일을 빼면 남는 날이 없음") from e
    n = len(t.points)
    if n < plan.rounds:
        room = int(t.points[-1]) - m["first"] - plan.train_years * timeline.YEAR
        fit = room // max(1, plan.rounds - 1)
        notes.append(f"자료로 가능한 시점 {n}회. " + (f"이동 간격을 {fit}거래일로 줄이면 {plan.rounds}회 가능" if fit >= 1 else "학습 기간을 줄이거나 자료가 더 쌓여야 함"))
    each = m["each"][t.points]                         # 시점마다의 적격 종목 수
    taken = np.minimum(each, plan.stocks) if plan.pick == "strata" else each
    if lack := int((each < plan.stocks).sum()) if plan.pick == "strata" else 0:
        notes.append(f"적격 종목이 {plan.stocks}종목보다 적은 시점 {lack}회 (가장 적은 날 {int(each.min())}종목)")
    try:
        universe.enough(plan, n, each)
        stop = None
    except universe.Short as e:
        stop = str(e).replace("중단", "불가", 1)
    apart = {h: len(np.unique(stats.block_of(t.points, h))) for h in plan.horizons}
    if apart[max(plan.horizons)] < 12:
        notes.append(f"{max(plan.horizons)}거래일 예측은 겹치지 않는 구간이 {apart[max(plan.horizons)]}개뿐이라 확실한 판정이 어려움")
    done = conn.execute("SELECT count(*) AS n FROM sim_run WHERE kind = 'RESEARCH' AND status IN ('WAIT','RUNNING','DONE')").fetchone()["n"]
    if done:
        notes.append(f"지금까지 연구 실험 {done}회. 우연히 좋은 결과를 거르려고 판정 문턱이 {done + 1}배 엄격")
    learned = sum(x in config.LEARNED for x in plan.models)
    targets = len(plan.horizons) * (2 if plan.returns else 1) + (len(dataset.LEVELS) if plan.surge else 0)
    return {"plan": plan.body(), "points": n, "wanted": plan.rounds, "first": o["days"][int(t.points[0])], "last": o["days"][int(t.points[-1])], "per_day": round(float(taken.mean())), "low": int(taken.min()),
            "apart": apart[max(plan.horizons)], "results": int(taken.sum()) * len(plan.models) * len(plan.horizons), "blocks": len(t.blocks), "fits": len(t.blocks) * (targets * learned + (len(dataset.STEPS) if plan.ablation else 0)),
            "seen_to": o["to"], "notes": notes, "refuse": store.refuse(conn, plan) or stop}


def overview(conn) -> dict:
    o, have = outline(conn), config.tools()
    runs = conn.execute("SELECT id, kind, base_id, name, status, asked_at, started_at, finished_at, step, done, total, cancel, error, as_of, seen_from, seen_to, summary FROM sim_run "
                        "ORDER BY id DESC LIMIT %s", (RUNS,)).fetchall()
    fresh = {r["id"]: store.fresh_days(conn, r["seen_to"]) for r in runs if r["status"] == "DONE" and r["kind"] == "RESEARCH" and r["summary"].get("mode") == "verify" and r["summary"].get("claim")}
    return {"refuse": store.refuse(conn, Plan(surge=False)), "refuse_surge": store.refuse(conn, Plan()), "on": alive(conn),
            "data": o and {**{k: o[k] for k in ("T", "from", "to")}, "markets": {k: {x: v[x] for x in ("first", "per_day")} for k, v in o["markets"].items()}},
            "options": {"modes": config.MODES, "verify": config.VERIFY, "markets": config.MARKETS, "picks": config.PICKS, "horizons": config.HORIZONS, "limits": config.LIMITS, "names": config.NAMES,
                        "models": [{"id": k, "name": v[0], "ok": have[k]} for k, v in config.MODELS.items()]},
            "presets": {k: config.preset(k).body() for k in config.PRESETS},
            "runs": [{**r, "fresh": fresh.get(r["id"]), "need": store.need(r["summary"]["claim"]["h"]) if r["id"] in fresh else None} for r in runs],
            "asks": asks(conn)}


def asks(conn, run: int | None = None) -> list[dict]:
    """기다리는 요청과 하루 안에 거절된 요청"""
    return conn.execute("SELECT id, kind, body->>'name' AS name, (body->>'run')::int AS run, (body->>'idea')::int AS idea, at, done_at, ok, result FROM sim_ask "
                        "WHERE (done_at IS NULL OR (NOT ok AND done_at > now() - interval '1 day')) AND (%s::int IS NULL OR body->>'run' = %s::text) ORDER BY id DESC LIMIT %s",
                        (run, run, 5 if run is None else 20)).fetchall()


def alive(conn) -> bool:
    """실험 프로그램이 켜져 있는지. 켜져 있는 동안 잡고 있는 자물쇠로 안다."""
    return conn.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND objid = (hashtext('stockdash:sim')::bigint & 4294967295)::oid "
                        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())) AS x").fetchone()["x"]


def detail(conn, run_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM sim_run WHERE id = %s", (run_id,)).fetchone()
    if r is None:
        return None
    parts = {x["part"]: x["body"] for x in conn.execute("SELECT part, body FROM sim_result WHERE run_id = %s", (run_id,))}
    confirm = conn.execute("SELECT id, status, summary FROM sim_run WHERE base_id = %s AND kind = 'CONFIRM' ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
    return {**r, "parts": parts, "note": store.note(conn, run_id), "confirm": confirm, "no_ai": explain.refuse(conn, run_id), "retest": store.retest_state(conn, run_id), "on": alive(conn),
            "ideas": conn.execute("SELECT id, conds, label, why, other, found, status, at, decided_at, known_to, retest_id, result FROM sim_idea WHERE run_id = %s ORDER BY id", (run_id,)).fetchall(),
            "asks": [a for a in asks(conn, run_id) if a["kind"] in ("EXPLAIN", "IDEA", "RETEST")], "verify": config.VERIFY, "model_names": {k: v[0] for k, v in config.MODELS.items()} | {"VOL": "변동성이 큰 순서"},
            "strategies": {s.code: s.name for s in execution.STRATEGIES}, "levels": {k: v[0] for k, v in dataset.LEVELS.items()},
            "kept": conn.execute("SELECT EXISTS (SELECT 1 FROM sim_pred WHERE run_id = %s) AS x", (run_id,)).fetchone()["x"]}


def history(conn, run_id: int, symbol: str) -> dict | None:
    """종목 하나의 예측과 실제. 예측 배열은 마지막 몇 번의 실험만 남아 있다."""
    symbols = store.array(conn, run_id, "symbols")
    if symbols is None:
        return None
    at = np.flatnonzero(symbols == symbol.encode())
    if not len(at):
        return None
    rows = np.flatnonzero(store.array(conn, run_id, "col") == at[0])
    r = conn.execute("SELECT plan, summary FROM sim_run WHERE id = %s", (run_id,)).fetchone()
    days, t = store.array(conn, run_id, "days"), store.array(conn, run_id, "t")[rows]
    main, models, out = r["summary"]["main"], r["plan"]["models"], {}
    num = lambda v: None if not np.isfinite(v) else round(float(v), 4)
    for h in r["plan"]["horizons"]:
        prob, ret = store.array(conn, run_id, f"prob:{h}")[models.index(main)][rows], store.array(conn, run_id, f"ret:{h}")[rows]
        out[str(h)] = [[num(a), num(b)] for a, b in zip(prob, ret, strict=True)]
    return {"symbol": symbol, "name": store.array(conn, run_id, "names")[at[0]].decode(), "model": main, "days": [days[i].decode() for i in t], "rows": out}
