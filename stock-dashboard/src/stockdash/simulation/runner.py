"""실험을 처음부터 끝까지 돌린다. 계속 켜 두면 화면의 요청을 하나씩 실행하고, 중간에 꺼지면 끝낸 학습부터 이어 간다."""

import logging
import shutil
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd

from .. import db
from ..brain import data as brain_data
from ..brain import stats
from ..jobs import Collector
from ..model import panel
from ..model.rules import MarketRules
from ..screen.exam import Cube
from ..surge import cases
from . import cases as failed
from . import (
    dataset,
    evaluation,
    execution,
    failures,
    leakage,
    montecarlo,
    portfolio,
    stamp,
    store,
    surge,
    universe,
)
from .config import LEARNED, Plan
from .execution import Prices
from .walk import STEP_H, Pred, Walk

log = logging.getLogger("stockdash")
POLL = 10                      # 요청을 확인하는 간격(초)
TELL = 3                       # 진행을 적는 간격(초)


class Canceled(Exception):
    """실험을 중단해 달라는 요청을 받았다."""


class Leaky(RuntimeError):
    """나중 정보가 섞인 것 같아 멈췄다."""


# ───────────── 계산 ─────────────
def compute(c: Cube, macro: dict[str, np.ndarray], plan: Plan, prices: Callable[[], Prices] | None = None, *, before: int = 1, after: int | None = None,
            folder: Path | None = None, tell: Callable[[str, int, int], None] = lambda *_: None) -> tuple[dict, dict, dict]:
    """(화면마다의 결과, 예측 배열, 요약). DB를 쓰지 않는다."""
    timing = dataset.plan_time(c, plan, after)
    w = dataset.build(c, macro, plan, timing)
    k = Walk(w, plan, timing, folder)
    universe.enough(plan, len(timing.points), universe.per_round(k.t, timing.points))
    tasks, blocks = k.tasks(), len(timing.blocks)
    more = 2 + (len(execution.STRATEGIES) + (len(montecarlo.SCENES) if plan.paths else 0) if plan.trading else 0)
    total, done = len(tasks) * blocks + more, 0

    def step(text: str) -> None:
        nonlocal done
        done += 1
        tell(text, done, total)

    checks = leakage.check(k)
    if bad := [x["name"] for x in checks if not x["ok"]]:
        raise Leaky(f"미래 정보 점검 실패: {', '.join(bad)}")
    step("미래 정보 점검")
    k.tick = lambda task: step(task_name(task))
    pred = {t: k.run(t) for t in tasks}
    up = {h: pred[f"up:{h}"] for h in plan.horizons}
    missing = sorted({b for p in pred.values() for b in p.miss})
    if missing and plan.mode == "verify":
        raise universe.Short(f"검증 실험 중단: 자료가 모자라 학습하지 못한 묶음 {len(missing)}/{blocks}개")
    tier, group = w.tier[k.at], w.group[k.at]
    sample = np.ones(len(k.at), dtype=bool) if plan.pick == "all" else universe.sample(k.t, tier, group, plan.stocks, np.random.default_rng([plan.seed, 0]))
    m, near = evaluation.main_model(plan.models), min(plan.horizons, key=lambda h: (abs(h - STEP_H), h))
    every = dataset.phases(c, macro)
    phases = {name: v & np.isin(np.arange(c.T), timing.points) for name, v in every.items()}
    cells = evaluation.models(k, up, sample, before)
    parts = {"checks": checks, "models": cells, "time": {"h": near, **evaluation.by_time(k, up, sample, near)},
             "calibration": {str(h): evaluation.calibration(k, up[h], sample, m, h) for h in plan.horizons},
             "phases": [{**r, "how": dataset.PHASE_HOW[r["name"]]} for r in evaluation.sliced(k, up, sample, {n: v[k.t] for n, v in phases.items()})],
             "phase_points": {n: int(v.sum()) for n, v in phases.items()},
             "groups": evaluation.sliced(k, up, sample, {str(g): group == g for g in sorted(set(group))}),
             "tiers": evaluation.sliced(k, up, sample, {n: tier == i for i, n in enumerate(universe.TIERS)}),
             "symbols": {"model": m, "h": near, "rows": evaluation.symbols(k, up[near], sample, m, near)},
             "inputs": evaluation.inputs(k, sample, near, k.gain.get(f"up:{near}"), before),
             "failures": failures.study(k, up[near], sample, m, near, phases, before)}
    if plan.returns:
        parts["returns"] = evaluation.returns(k, {h: pred[f"ret:{h}"] for h in plan.horizons}, sample)
    if plan.resamples:
        parts["resample"] = {"h": near, "rows": evaluation.resampled(k, up[near], near, group, tier, min(100, plan.stocks), plan.resamples, plan.seed)}
    if plan.surge:
        parts["surge"] = surge.study(k, {x: pred[f"level:{x}"] for x in dataset.LEVELS}, sample, before)
    if plan.ablation:
        parts["steps"] = evaluation.steps(k, {t[5:]: p for t, p in pred.items() if t.startswith("step:")}, sample, STEP_H, before)
    step("채점")
    if plan.trading:
        p = prices() if prices else execution.of_cube(c)
        cols = _match(p, c)
        score = up[STEP_H].score[m]
        known = cols[k.w.col[k.at]] >= 0
        t, col, score = _day_match(p, c)[k.t][known], cols[k.w.col[k.at]][known], score[known]
        rules = MarketRules()
        rows, curve, best = portfolio.compare(p, rules, t, col, score, plan, before, lambda code: step(f"매매 전략 {code}"))
        parts["trades"] = {"model": m, "h": STEP_H, "capital": plan.capital, "rows": rows, **curve}
        if plan.paths:                                 # 가장 단순한 A 전략으로 고정한다. 성적이 좋은 전략을 고르면 결과가 좋게 치우친다
            s = execution.CODE["A"]
            span = (int(t.min()) + 1, min(len(p.days) - 1, int(t.max()) + execution.LONGEST))
            parts["montecarlo"] = montecarlo.simulate(execution.Market(p, rules, plan.slip), s, portfolio.signals(t, col, score), span, plan, best["A"], lambda x: step(f"몬테카를로 {x}"))
    arrays = {"t": k.t.astype(np.int32), "col": k.w.col[k.at].astype(np.int32), "sample": sample, "days": np.array(c.info["days"], dtype="S10"),
              "symbols": np.array(c.info["symbols"], dtype="S6"), "names": np.char.encode(np.array(c.info["names"], dtype=str), "utf-8")}
    for h in plan.horizons:
        arrays[f"prob:{h}"] = np.stack([up[h].prob[x] for x in plan.models]).astype(np.float32)
        arrays[f"ret:{h}"] = w.ret[h][k.at]
    arrays |= failed.table(k, up[near], sample, m, near, every)
    return parts, arrays, summary(c, plan, k, cells, sample, up, missing)


def summary(c: Cube, plan: Plan, k: Walk, cells: list[dict], sample: np.ndarray, up: dict[int, Pred], missing: list[int]) -> dict:
    points, per = k.time.points, universe.per_round(k.t[sample], k.time.points)
    known = {h: np.isfinite(k.w.ret[h][k.at][sample]) for h in plan.horizons}                 # 사지 못했거나 결과를 모르는 것은 정답이 없다
    scored = sum(int((known[h] & np.isfinite(up[h].score[m][sample])).sum()) for h in plan.horizons for m in plan.models)
    good = [x for x in cells if x["verdict"] == "후보" and x["model"] in (*LEARNED, "M9")]
    top = min(good, key=lambda x: (x["q"], -abs(x["t"])), default=None)
    return {"points": len(points), "wanted": plan.rounds, "mode": plan.mode, "stocks": {"wanted": plan.stocks if plan.pick == "strata" else None, "low": int(per.min()), "high": int(per.max())},
            "scored": scored, "dropped": int(sample.sum()) * len(plan.models) * len(plan.horizons) - scored, "apart": {str(h): len(np.unique(stats.block_of(points, h))) for h in plan.horizons},
            "first": c.day(int(points[0])), "last": c.day(int(points[-1])), "trained": len(k.time.blocks),
            "rows": int(sample.sum()), "predictions": int(sample.sum()) * len(plan.models) * len(plan.horizons), "per_day": round(float(len(k.t) / len(points))),
            "symbols": len(np.unique(k.w.col[k.at[sample]])), "gone": int((np.isnan(k.w.c.parts["open"][-1, np.unique(k.w.col[k.at[sample]])])).sum()),
            "inputs": len(k.w.names), "missing": missing, "main": evaluation.main_model(plan.models), "candidates": len(good),
            "tested": sum(x["model"] != "M0" for x in cells), "claim": {x: top[x] for x in ("model", "h", "ic", "t", "gain", "q")} if top else None}


def task_name(task: str) -> str:
    kind, _, x = task.partition(":")
    return {"up": f"{x}거래일 이익 확률", "ret": f"{x}거래일 수익률", "level": f"급등 {dataset.LEVELS[x][0]}" if x in dataset.LEVELS else x, "step": f"변수 제거 {x}"}[kind]


def _match(p: Prices, c: Cube) -> np.ndarray:
    """묶음의 종목 번호 → 시세의 종목 번호. 없으면 −1"""
    where = {s: i for i, s in enumerate(p.symbols)}
    return np.array([where.get(s, -1) for s in c.info["symbols"]])


def _day_match(p: Prices, c: Cube) -> np.ndarray:
    where = {str(d): i for i, d in enumerate(p.days)}
    if missing := [d for d in c.info["days"] if d not in where]:
        raise RuntimeError(f"시세에 없는 거래일이 있습니다: {missing[0]}")
    return np.array([where[d] for d in c.info["days"]])


# ───────────── DB와 함께 ─────────────
def prices_of(conn, c: Cube) -> Prices:
    """원가격과 권리락, 배당. 묶음을 만든 날까지만 읽는다."""
    last = pd.Timestamp(c.info["days"][-1]).date()
    p = panel.load(conn, last)
    opens = {pd.Timestamp(r["trade_date"]): r["open"] for r in conn.execute(
        "SELECT DISTINCT ON (trade_date) trade_date, open::float8 AS open FROM index_raw WHERE index_code = 'KOSPI' ORDER BY trade_date, revision DESC") if r["open"]}
    kospi = p.index["KOSPI"]
    first = pd.Series(opens, dtype=float).reindex(p.days).to_numpy()
    before = np.r_[np.nan, kospi[:-1]]
    where, days = {str(s): i for i, s in enumerate(p.symbols)}, p.days
    paid: dict[int, list] = {}
    for r in conn.execute("SELECT DISTINCT ON (symbol, record_date) symbol, ex_date, pay_date, amount::float8 AS amount FROM cash_dividend ORDER BY symbol, record_date, id DESC"):
        if r["ex_date"] and r["amount"] and r["symbol"] in where and days[0].date() <= r["ex_date"] <= last:
            at = int(days.searchsorted(pd.Timestamp(r["ex_date"])))
            due = pd.Timestamp(r["pay_date"] or r["ex_date"])
            paid.setdefault(at, []).append((where[r["symbol"]], r["amount"], int(days.searchsorted(due))))
    return execution.of_panel(p, np.where(np.isfinite(first), first, before), paid)


def execute(conn, run_id: int, state_dir: Path, load: Callable | None = None) -> bool:
    """등록한 실험 하나. 꺼졌던 실험이면 저장해 둔 학습부터 이어 간다."""
    r = conn.execute("SELECT * FROM sim_run WHERE id = %s", (run_id,)).fetchone()
    plan = Plan(**{k: tuple(v) if isinstance(v, list) else v for k, v in r["plan"].items()})
    if store.payload_hash(store.recipe(plan)) != r["recipe_hash"]:
        _close(conn, run_id, "FAILED", "등록한 뒤 코드의 설정이 달라짐. 새 실험 필요")
        return False
    if no := store.refuse(conn, plan):
        _close(conn, run_id, "FAILED", no)
        return False
    conn.execute("UPDATE sim_run SET status = 'RUNNING', started_at = coalesce(started_at, clock_timestamp()), step = '자료 읽기' WHERE id = %s", (run_id,))
    told, folder = 0.0, state_dir / "sim" / str(run_id)

    def tell(text: str, done: int, total: int) -> None:
        nonlocal told
        if time.monotonic() - told < TELL and done < total:
            return
        told = time.monotonic()
        if conn.execute("UPDATE sim_run SET step = %s, done = %s, total = %s WHERE id = %s RETURNING cancel", (text, done, total, run_id)).fetchone()["cancel"]:
            raise Canceled

    try:
        c, macro, prices = (load or _load)(conn)
        after, prices = start_after(conn, r, c), prices and cache(prices)
        folder = folder / c.info["days"][-1]           # 자료가 하루라도 달라지면 처음부터 다시 학습한다
        parts, arrays, got = compute(c, macro, plan, prices, before=r["before"], after=after, folder=folder, tell=tell)
        made = conn.execute("SELECT at FROM screen_set WHERE as_of = %s", (c.info["days"][-1],)).fetchone()
        got["stamp"] = stamp.make(plan, c.info["days"][-1], made and made["at"], stamp.inputs(c, macro, prices() if prices and plan.trading else None), parts, arrays)
        if r["kind"] == "CONFIRM":
            got["confirm"] = verdict(r["claim"], parts["models"])
        ideas = failed.retest(arrays, r["claim"]["h"], r["claim"]["ideas"]) if r["kind"] == "RETEST" else []
        if ideas:
            got["retest"] = ideas
        with conn.transaction():
            store.save(conn, run_id, parts, arrays, got, c.info["days"][-1], (got["first"], c.info["days"][-1]))
            store.judged(conn, run_id, ideas)
    except Canceled:
        _close(conn, run_id, "CANCELED", "요청으로 중단")
        return False
    except Exception as e:
        _close(conn, run_id, "FAILED", str(e)[:300] if isinstance(e, ValueError | RuntimeError) else type(e).__name__)
        if not isinstance(e, ValueError | RuntimeError):
            raise
        return False
    finally:
        now = conn.execute("SELECT status FROM sim_run WHERE id = %s", (run_id,)).fetchone()["status"] if not conn.closed else "RUNNING"
        if now != "RUNNING":
            shutil.rmtree(state_dir / "sim" / str(run_id), ignore_errors=True)
    return True


def start_after(conn, r: dict, c: Cube) -> int | None:
    """새 자료로 보는 실험이 시작하는 날. 이날까지는 앞의 실험이 이미 봤다."""
    if r["kind"] == "RESEARCH":
        return None
    seen = r["claim"]["known_to"] if r["kind"] == "RETEST" else conn.execute("SELECT seen_to FROM sim_run WHERE id = %s", (r["base_id"],)).fetchone()["seen_to"]
    return int(np.searchsorted(c.info["days"], str(seen), side="right")) - 1


def repeat(conn, run_id: int, load: Callable | None = None, tell: Callable[[str, int, int], None] = lambda *_: None) -> tuple[bool, str]:
    """끝난 실험을 같은 설정으로 처음부터 다시 돌려 결과가 똑같은지 본다. 저장하지 않는다."""
    r = conn.execute("SELECT * FROM sim_run WHERE id = %s AND status = 'DONE'", (run_id,)).fetchone()
    if r is None:
        raise ValueError(f"끝난 {run_id}번 실험이 없습니다")
    old = r["summary"].get("stamp")
    if old is None:
        return False, "재현 정보를 남기기 전의 실험"
    plan = Plan(**{k: tuple(v) if isinstance(v, list) else v for k, v in r["plan"].items()})
    if store.payload_hash(store.recipe(plan)) != r["recipe_hash"]:
        return False, "코드에 정해 둔 설정이 그때와 다름. 그때의 커밋에서 다시 실행 필요: " + old["code"]["commit"]
    try:
        c, macro, prices = (load or (lambda x: _load(x, old["as_of"])))(conn)
    except LookupError:
        return False, f"{old['as_of']}의 조건 자료가 남아 있지 않음"
    prices = prices and cache(prices)
    now = stamp.inputs(c, macro, prices() if prices and "prices" in old["inputs"] else None)
    if differ := [stamp.NAMES[k] for k in old["inputs"] if now.get(k) != old["inputs"][k]]:
        return False, f"입력 자료가 그때와 다름: {', '.join(differ)}"
    parts, arrays, _ = compute(c, macro, plan, prices, before=r["before"], after=start_after(conn, r, c), tell=tell)
    same, more = stamp.digest(arrays, parts) == old["result"], []
    if stamp.code()["source"] != old["code"]["source"]:
        more.append("코드")
    if changed := [k for k, v in stamp.tools().items() if old["tools"].get(k) != v]:
        more.append("실행 환경 " + ", ".join(changed))
    tail = f" (그때와 다른 것: {'; '.join(more)})" if more else ""
    return same, ("결과가 모두 같음" if same else "결과가 다름") + tail


def _load(conn, as_of: str | None = None):
    c = cases.load(conn, as_of)
    if c is None:
        raise LookupError(as_of) if as_of else RuntimeError("조건 자료 없음 (stockdash screen)")
    return c, brain_data.drivers(conn, pd.DatetimeIndex(c.info["days"])), lambda: prices_of(conn, c)


def _close(conn, run_id: int, status: str, why: str) -> None:
    conn.execute("UPDATE sim_run SET status = %s, error = %s, finished_at = clock_timestamp() WHERE id = %s", (status, why, run_id))


def verdict(claim: dict, cells: list[dict]) -> dict:
    """미리 정한 하나만 본다. 한쪽 방향의 시험이라 p값을 절반으로 잡는다."""
    x = next((c for c in cells if c["model"] == claim["model"] and c["h"] == claim["h"]), None)
    if x is None or x["p"] is None:
        return {"ok": False, "why": "시점이 모자라 판정하지 못함"}
    p = x["p"] / 2 if x["ic"] > 0 else 1 - x["p"] / 2
    ok = p < store.LEVEL and (x["gain"] or 0) > 0
    return {"ok": bool(ok), "p": evaluation.num(p), "ic": x["ic"], "gain": x["gain"], "points": x["points"], "why": "새 자료에서도 같은 방향" if ok else "새 자료에서는 확인되지 않음"}


def waiting(conn) -> int | None:
    """꺼졌던 실험이 먼저, 그다음 기다린 순서"""
    r = conn.execute("SELECT id FROM sim_run WHERE status IN ('RUNNING','WAIT') ORDER BY status = 'WAIT', id LIMIT 1").fetchone()
    return r and r["id"]


def drain(c: Collector, load: Callable | None = None) -> int:
    """쌓인 요청과 실험을 모두 끝낸다."""
    from . import explain
    n = 0
    while True:
        store.handle(c.conn, lambda run: explain.after(c, run))
        if (run := waiting(c.conn)) is None:
            return n
        log.info("시뮬레이션 %s번 시작", run)
        ok = execute(c.conn, run, c.settings.state_dir, load)
        log.info("시뮬레이션 %s번 %s", run, "완료" if ok else "중단")
        if ok and c.settings.llm_model and c.conn.execute("SELECT kind FROM sim_run WHERE id = %s", (run,)).fetchone()["kind"] == "RESEARCH" and (no := explain.after(c, run, auto=True)):
            log.info("AI 분석 안 함: %s", no)
        n += 1


def serve(c: Collector) -> None:
    with db.lock(c.conn, "sim"):
        stamp.code()                   # 켜 둔 동안 새 버전을 받아도 도는 것은 지금 읽은 코드다
        log.info("시뮬레이션 요청을 기다립니다")
        while True:
            drain(c)
            time.sleep(POLL)
