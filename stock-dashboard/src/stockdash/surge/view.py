"""급등 관찰과 급등 연구 화면의 자료. 저장한 것을 읽고 모의 거래만 그때 계산한다. 화면 프로그램이 학습 도구까지 불러오지 않게 model은 쓰지 않는다."""

from datetime import datetime, time

from ..config import KST
from ..model.features import KIND_TEXT
from ..model.rules import COST
from ..screen import exam, store
from . import exits, study, watch
from .cases import TARGETS, UP

RECENT = 40                    # 화면에 보이는 모의 거래
NAMES = {k: r.name for k, r in watch.RULES.items()} | {watch.MODEL: "급등 모델"}


def ready(conn) -> bool:
    """과거의 성적을 보여도 되는지. 두 모델의 실험을 모두 등록한 뒤여야 한다."""
    return not store.locked(conn) and conn.execute("SELECT EXISTS (SELECT 1 FROM surge_trial) AS x").fetchone()["x"]


def count(conn, day) -> int:
    return conn.execute("SELECT count(DISTINCT symbol) AS n FROM surge_watch WHERE as_of = %s", (day,)).fetchone()["n"]


def winners(conn) -> dict[str, dict]:
    """급등, 급락마다 합격한 실험 가운데 확률 오차가 가장 작은 것"""
    return {r["target"]: r for r in conn.execute(
        "SELECT DISTINCT ON (t.target) t.*, r.metrics FROM surge_trial t JOIN surge_result r USING (trial_no) WHERE r.passed ORDER BY t.target, (r.metrics->>'brier')::float8, t.trial_no")}


def text(r: dict) -> str:
    return f"{TARGETS[r['target']].name} · {KIND_TEXT[r['kind']]}"


def _stage(conn) -> str:
    """none 등록 전, wait 등록함, fail 합격한 급등 모델 없음, pass 합격"""
    r = conn.execute("SELECT count(t.*) AS n, count(r.*) AS done, bool_or(r.passed AND t.target = %s) AS ok FROM surge_trial t LEFT JOIN surge_result r USING (trial_no)", (UP,)).fetchone()
    return "none" if not r["n"] else "wait" if not r["done"] else "pass" if r["ok"] else "fail"


def latest(conn) -> dict | None:
    """마지막으로 적은 날과 후보의 수. 알림에 쓴다."""
    r = conn.execute("SELECT max(as_of) AS as_of, max(target) AS target FROM surge_scan").fetchone()
    return r | {"n": count(conn, r["as_of"])} if r["as_of"] else None


def overview(conn, shelf: store.Shelf, now: datetime) -> dict:
    last = latest(conn)
    base = {"stage": _stage(conn), "ready": ready(conn), "cost": COST, "hold": watch.HOLD, "gap": exits.ENTRY_GAP, "alike": watch.ALIKE,
            "goals": {k: g.name for k, g in TARGETS.items()}, "rules": [{"id": k, "name": r.name, "how": r.how} for k, r in watch.RULES.items()]}
    if last is None:
        return base | {"as_of": None, "rows": [], "scans": [], "trades": [], "sums": {}, "since": None}
    picks = conn.execute("SELECT * FROM surge_watch ORDER BY as_of, rule, rank").fetchall()
    scans = conn.execute("SELECT rule, scanned, found, at FROM surge_scan WHERE as_of = %s", (last["as_of"],)).fetchall()
    since = conn.execute("SELECT min(as_of) AS d, count(DISTINCT as_of) AS n FROM surge_scan").fetchone()
    c = shelf.cube(conn, [], ("high",))
    trades = watch.trades(c, picks)
    held = {(t["rule"], t["symbol"]) for t in trades if t["state"] == watch.STATES[0]}
    scanned = [r["as_of"] for r in conn.execute("SELECT DISTINCT as_of FROM surge_scan ORDER BY as_of DESC")]
    seen = {(p["as_of"], p["symbol"]) for p in picks}
    rows = {}
    for p in picks:
        if p["as_of"] != last["as_of"]:
            continue
        own = rows.setdefault(p["symbol"], {"symbol": p["symbol"], "name": p["name"], "rules": [], "held": False,
                                            "days": next((n for n, d in enumerate(scanned) if (d, p["symbol"]) not in seen), len(scanned))} | p["detail"])
        own.update({k: v for k, v in p["detail"].items() if k not in own})
        own["rules"].append(p["rule"])
        own["held"] |= (p["rule"], p["symbol"]) in held
        own["risen"] = (own["ret_1"] or 0) >= watch.RISEN
    order = sorted(rows.values(), key=lambda r: (-(r.get("up") or 0), -len(r["rules"]), -(r["value_surge"] or 0)))
    return base | last | {"upcoming": now < datetime.combine(last["target"], time(9), KST), "names": NAMES, "rows": order, "scans": scans, "since": since["d"], "days": since["n"], "least": exam.LEAST,
                          "trades": [t for t in trades if t["state"] != watch.STATES[1]][:RECENT], "sums": {k: watch.summary(c, [t for t in trades if t["rule"] == k]) for k in dict.fromkeys(p["rule"] for p in picks)}}


def research(conn) -> dict:
    rows = conn.execute("SELECT t.trial_no, t.target, t.kind, t.at, t.recipe, r.as_of, r.passed, r.metrics FROM surge_trial t LEFT JOIN surge_result r USING (trial_no) ORDER BY trial_no").fetchall()
    win = {r["trial_no"] for r in winners(conn).values()}
    s = conn.execute("SELECT * FROM surge_study ORDER BY id DESC LIMIT 1").fetchone()
    return {"stage": _stage(conn), "ready": ready(conn), "goals": {k: g.name for k, g in TARGETS.items()}, "cost": COST,
            "study": s and {"as_of": s["as_of"], "seal_from": s["seal_from"], "body": s["body"], "rules": NAMES,
                            "basis": {"back": list(study.BACK), "peers": study.PEERS, "q": study.Q, "gap": study.LEAST_GAP, "flag": study.LEAST_FLAG, "top": study.TOP, "exit_level": exits.LEVEL}},
            "trials": [{k: r[k] for k in ("trial_no", "target", "kind", "at", "as_of", "passed", "metrics")} | {"name": text(r), "valid": r["recipe"]["valid"], "used": r["trial_no"] in win} for r in rows]}
