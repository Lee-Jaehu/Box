"""실험의 등록과 저장. 화면과 명령은 요청을 남기고, 실험 프로그램이 하나씩 등록해 실행한다."""

import numpy as np
from psycopg.types.json import Jsonb

from ..parse import payload_hash
from ..screen import store as screen_store
from . import config, dataset, execution, montecarlo, portfolio, predictor, timeline
from .config import BadPlan, Plan

KEEP = 3                       # 예측 하나하나를 남기는 실험의 수
CONFIRM_DAYS = 120             # 확인 실험에 필요한 새 거래일
LEVEL = 0.05
ASKS = {"START": "실행", "CONFIRM": "확인", "CANCEL": "취소"}


def recipe(plan: Plan) -> dict:
    """설정 말고 코드에 정해 둔 것. 나중에 코드가 바뀌면 다른 실험이라는 것을 알 수 있다."""
    return {"models": {k: v for k, v in predictor.RECIPE.items() if k in plan.models}, "trees": predictor.TREES, "patience": predictor.PATIENCE,
            "stop": timeline.STOP, "calib": timeline.CALIB, "levels": {k: list(v) for k, v in dataset.LEVELS.items()}, "steps": [[a, b, c if c is None or isinstance(c, str) else list(c)] for a, b, c in dataset.STEPS],
            "strategies": [[s.code, s.how] for s in execution.STRATEGIES], "account": {"slots": portfolio.SLOTS, "weight": portfolio.WEIGHT, "stop": execution.STOP, "target": execution.TARGET},
            "montecarlo": {"block": montecarlo.BLOCK, "scenes": [s[0] for s in montecarlo.SCENES]}}


def refuse(conn, plan: Plan) -> str | None:
    """실행할 수 없는 까닭. 공식 실험을 등록하기 전에 같은 기간의 성적을 보면 그 실험을 고치게 된다."""
    if screen_store.locked(conn):
        return "예측 모델 실험 등록 후 실행 가능 (stockdash trials register)"
    if plan.surge and not conn.execute("SELECT EXISTS (SELECT 1 FROM surge_trial) AS x").fetchone()["x"]:
        return "급등 모델 실험 등록 후 실행 가능 (stockdash surge register)"
    if not conn.execute("SELECT EXISTS (SELECT 1 FROM screen_set) AS x").fetchone()["x"]:
        return "조건 자료 없음 (stockdash screen)"
    return None


def register(conn, plan: Plan) -> int:
    if no := refuse(conn, plan):
        raise BadPlan(no)
    r = recipe(plan)
    key = payload_hash(r)
    if conn.execute("SELECT 1 FROM sim_run WHERE status IN ('WAIT','RUNNING') AND kind = 'RESEARCH' AND plan_hash = %s AND recipe_hash = %s", (plan.key, key)).fetchone():
        raise BadPlan("같은 설정의 실험이 이미 대기 중")
    before = conn.execute("SELECT count(*) AS n FROM sim_run WHERE kind = 'RESEARCH' AND status IN ('WAIT','RUNNING','DONE')").fetchone()["n"] + 1
    return conn.execute("INSERT INTO sim_run (kind, name, plan, plan_hash, recipe, recipe_hash, before) VALUES ('RESEARCH',%s,%s,%s,%s,%s,%s) RETURNING id",
                        (plan.name, Jsonb(plan.body()), plan.key, Jsonb(r), key, before)).fetchone()["id"]


def register_confirm(conn, run_id: int) -> int:
    """앞의 실험에서 가장 확실했던 모델과 기간 하나만, 그 실험이 보지 못한 날로 한 번 확인한다."""
    r = conn.execute("SELECT * FROM sim_run WHERE id = %s AND kind = 'RESEARCH' AND status = 'DONE'", (run_id,)).fetchone()
    if r is None:
        raise BadPlan("끝난 연구 실험이 아님")
    claim = r["summary"].get("claim")
    if not claim:
        raise BadPlan("신호 후보가 없어 확인할 것이 없음")
    fresh = fresh_days(conn, r["seen_to"])
    need = CONFIRM_DAYS + claim["h"]
    if fresh < need:
        raise BadPlan(f"새 거래일 {fresh}일. {need}일이 쌓이면 확인 가능")
    if conn.execute("SELECT 1 FROM sim_run WHERE base_id = %s AND status NOT IN ('FAILED','CANCELED')", (run_id,)).fetchone():
        raise BadPlan("확인은 한 번만 가능")
    models = r["plan"]["models"] if claim["model"] == "M9" else ["M0", "M1", claim["model"]]
    plan = Plan(**{**r["plan"], "name": f"{r['name']} 확인"[:40], "horizons": (claim["h"],), "models": tuple(models), "returns": False, "surge": False, "ablation": False,
                   "trading": False, "resamples": 0, "paths": 0})
    rec = recipe(plan)
    if any(rec["models"].get(m) != r["recipe"]["models"].get(m) for m in plan.models if m in config.LEARNED):
        raise BadPlan("모델 설정이 앞의 실험과 다름")
    return conn.execute("INSERT INTO sim_run (kind, base_id, claim, name, plan, plan_hash, recipe, recipe_hash, before) VALUES ('CONFIRM',%s,%s,%s,%s,%s,%s,%s,1) RETURNING id",
                        (run_id, Jsonb(claim), plan.name, Jsonb(plan.body()), plan.key, Jsonb(rec), payload_hash(rec))).fetchone()["id"]


def fresh_days(conn, seen_to) -> int:
    """앞의 실험이 본 마지막 날 뒤에 조건 자료에 더해진 거래일"""
    r = conn.execute("SELECT info->'days' AS days FROM screen_set ORDER BY as_of DESC LIMIT 1").fetchone()
    return sum(d > str(seen_to) for d in r["days"]) if r else 0


# ───────────── 저장 ─────────────
def save(conn, run_id: int, parts: dict, arrays: dict[str, np.ndarray], summary: dict, as_of: str, seen: tuple[str, str]) -> None:
    with conn.transaction():
        for k, v in parts.items():
            conn.execute("INSERT INTO sim_result (run_id, part, body) VALUES (%s, %s, %s)", (run_id, k, Jsonb(v)))
        for k, v in arrays.items():
            conn.execute("INSERT INTO sim_pred (run_id, part, dtype, shape, body) VALUES (%s, %s, %s, %s, %b)", (run_id, k, v.dtype.str, list(v.shape), v.tobytes()))
        conn.execute("DELETE FROM sim_pred WHERE run_id NOT IN (SELECT DISTINCT run_id FROM sim_pred ORDER BY run_id DESC LIMIT %s)", (KEEP,))
        conn.execute("UPDATE sim_run SET status = 'DONE', finished_at = clock_timestamp(), step = NULL, done = total, summary = %s, as_of = %s, seen_from = %s, seen_to = %s WHERE id = %s",
                     (Jsonb(summary), as_of, *seen, run_id))


def array(conn, run_id: int, part: str) -> np.ndarray | None:
    r = conn.execute("SELECT dtype, shape, body FROM sim_pred WHERE run_id = %s AND part = %s", (run_id, part), binary=True).fetchone()
    return None if r is None else np.frombuffer(r["body"], dtype=r["dtype"]).reshape(r["shape"])


# ───────────── 요청 ─────────────
def ask(conn, kind: str, body: dict) -> int:
    """화면과 명령이 함께 쓴다. 틀린 요청은 받을 때 바로 알려 준다."""
    if kind == "START":
        plan = config.clean(body)
        if no := refuse(conn, plan):
            raise BadPlan(no)
        body = plan.body()
    elif kind in ("CONFIRM", "CANCEL"):
        if set(body) != {"run"} or not isinstance(body["run"], int) or isinstance(body["run"], bool):
            raise BadPlan("실험 번호 확인 필요")
    else:
        raise BadPlan("알 수 없는 요청")
    if conn.execute("SELECT count(*) AS n FROM sim_ask WHERE done_at IS NULL").fetchone()["n"] >= 20:
        raise BadPlan("처리하지 않은 요청이 많음. 실험 프로그램 실행 여부 확인 필요")
    return conn.execute("INSERT INTO sim_ask (kind, body) VALUES (%s, %s) RETURNING id", (kind, Jsonb(body))).fetchone()["id"]


def cancel(conn, run_id: int) -> str:
    r = conn.execute("SELECT status FROM sim_run WHERE id = %s", (run_id,)).fetchone()
    if r is None or r["status"] not in ("WAIT", "RUNNING"):
        raise BadPlan("대기 중이거나 실행 중인 실험이 아님")
    if r["status"] == "WAIT":
        conn.execute("UPDATE sim_run SET status = 'CANCELED', finished_at = clock_timestamp() WHERE id = %s", (run_id,))
        return f"{run_id}번 실험 취소"
    conn.execute("UPDATE sim_run SET cancel = true WHERE id = %s", (run_id,))
    return f"{run_id}번 실험을 이번 학습이 끝나는 대로 중단"


def handle(conn) -> int:
    """쌓인 요청을 순서대로 처리한다. 처리한 수를 돌려준다."""
    n = 0
    for a in conn.execute("SELECT * FROM sim_ask WHERE done_at IS NULL ORDER BY id").fetchall():
        run, ok = None, True
        try:
            if a["kind"] == "START":
                run = register(conn, config.clean(a["body"]))
                text = f"{run}번 실험 등록"
            elif a["kind"] == "CONFIRM":
                run = register_confirm(conn, a["body"]["run"])
                text = f"{run}번 확인 실험 등록"
            else:
                run, text = a["body"]["run"], cancel(conn, a["body"]["run"])
        except (BadPlan, ValueError) as e:
            ok, text = False, str(e)
        conn.execute("UPDATE sim_ask SET done_at = clock_timestamp(), ok = %s, result = %s, run_id = %s WHERE id = %s", (ok, text, run if ok else None, a["id"]))
        n += 1
    return n
