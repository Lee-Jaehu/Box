"""검증 에이전트가 하는 일의 순서: 달마다 시험, 매일 점검, 상태 바꾸기.

숫자는 모두 exam.py가 계산한다. 여기서는 결과를 고치지 않고 쌓고, 미리 정한 규칙으로만 상태를 옮긴다.
"""

import logging
from datetime import date

import pandas as pd
from psycopg.types.json import Jsonb

from .. import db
from ..collect import last_finished
from ..http import NotReady
from ..jobs import Collector
from ..model.trials import commit
from . import catalog as cat
from . import data, exam
from .stats import Est, state_of

log = logging.getLogger("stockdash")

FRESH = {"EVENT": 10}                  # 새로 찾은 관계가 확인되려면 그 뒤에 쌓여야 하는 수. 나머지는 60거래일
WARMUP = 420                           # 매일 점검에서 확인 기간 앞에 더 읽는 거래일 수 (특징 150일과 시장 상황 250일)
WATCHED = ("관찰", "가설", "확인", "보류")


# ───────────── 1. 가설 ─────────────
def register(conn) -> int:
    """처음 목록과 예측 모델의 입력을 가설로 올린다. 이미 있는 것은 그대로 둔다."""
    n = 0
    for h in cat.seeds():
        n += conn.execute(
            "INSERT INTO factor_hypo (id, kind, driver, target, horizon, sign, channel, why, origin, edge_id, status, reason) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'가설','처음부터 등록') ON CONFLICT DO NOTHING",
            (cat.hypo_id(h["kind"], h["driver"], h["target"], h["horizon"]), h["kind"], h["driver"], h["target"], h["horizon"], h["sign"],
             h["channel"], h["why"], h["origin"], h["edge_id"])).rowcount
    return n


def hypos(conn) -> list[dict]:
    """방향을 적어 두지 않은 가설은 처음 통과했을 때의 방향을 그 뒤로 지켜야 할 방향으로 삼는다."""
    return conn.execute(
        "SELECT id, kind, driver, target, horizon, cond, origin, status, found_on, sign AS written, coalesce(sign, CASE WHEN status IN "
        "('관찰','확인','보류') THEN (SELECT direction FROM factor_exam e WHERE e.hypo_id = h.id AND e.passed ORDER BY run_id LIMIT 1) END) AS sign "
        "FROM factor_hypo h").fetchall()


# ───────────── 2. 상태 규칙 ─────────────
def enough_fresh(kind: str, h: int, direction: int, fresh: tuple[float, int]) -> bool:
    b, n = fresh
    return n >= max(FRESH.get(kind, 60), 3 * h if kind != "EVENT" else 0) and b * direction > 0


def next_status(h: dict, i: exam.Item, before: bool | None, faded: bool) -> tuple[str, str] | None:
    """(새 상태, 까닭). 바뀌지 않으면 None. before는 지난달 시험을 통과했는지, faded는 매일 점검이 '약해짐'인지."""
    now, old = h["status"], h["origin"] in ("SEED", "MODEL")
    fresh = old or enough_fresh(i.kind, i.h, i.direction, i.fresh)
    twice = "두 번 이어서 기준을 넘지 못했어요"
    if now == "후보" and i.passed and not i.covered:
        return "관찰", "처음으로 기준을 넘었어요. 이제부터 쌓이는 자료로 다시 확인해요"
    if now == "관찰":
        if i.passed and not i.covered and fresh:
            return "확인", f"찾은 날 뒤에 쌓인 {i.fresh[1]:,}{'건' if i.kind == 'EVENT' else '일'}에서도 방향이 같고 다시 기준을 넘었어요"
        if not i.passed and before is False:
            return "후보", twice
    if now == "가설" and i.passed and fresh:
        return "확인", "앞 기간과 뒤 기간에서 모두 기준을 넘었어요"
    if now == "확인":
        if faded:
            return "보류", "최근 자료에서 힘이 사라졌다는 증거가 문턱을 넘었어요"
        if not i.passed and before is False:
            return "보류", twice
    if now == "보류" and i.passed and before and not faded and fresh:
        return "확인", "두 번 이어서 기준을 넘었어요"
    return None


# ───────────── 3. 달마다 시험 ─────────────
def due(conn, day: date) -> bool:
    return conn.execute("SELECT 1 FROM factor_run WHERE date_trunc('month', as_of) = date_trunc('month', %s::date) LIMIT 1", (day,)).fetchone() is None


def examine(conn, day: date) -> dict:
    register(conn)
    try:
        d = data.load(conn, day)
        items, info = exam.exam(d, hypos(conn))
    except ValueError as e:
        raise NotReady(str(e)) from e
    return store(conn, d, items, info)


def store(conn, d: data.Data, items: list[exam.Item], info: dict) -> dict:
    """시험 하나를 통째로 저장한다. 중간에 실패하면 아무것도 남지 않는다."""
    first, split, last = info["days"]
    own = {h["id"]: h for h in hypos(conn)}
    good = [i for i in items if i.fit.n and i.whole.n and i.fit.se > 0 and i.direction]
    with conn.transaction(), conn.cursor() as cur:
        run = cur.execute("INSERT INTO factor_run (as_of, first, split, fit_days, tested, passed, info, code_commit) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                          "RETURNING id", (last, first, split, info["fit_days"], info["tested"], info["passed"], Jsonb(info), commit())).fetchone()["id"]
        cur.executemany("INSERT INTO factor_hypo (id, kind, driver, target, horizon, origin, status) VALUES (%s,%s,%s,%s,%s,'SCAN','후보') "
                        "ON CONFLICT DO NOTHING", [(i.id, i.kind, i.driver, i.target, i.h) for i in good if i.id not in own])
        before = {r["hypo_id"]: r["passed"] for r in cur.execute(
            "SELECT DISTINCT ON (hypo_id) hypo_id, e.passed FROM factor_exam e JOIN factor_run r ON r.id = e.run_id "
            "WHERE date_trunc('month', r.as_of) < date_trunc('month', %s::date) ORDER BY hypo_id, run_id DESC", (last,))}
        cur.executemany(
            "INSERT INTO factor_exam (run_id, hypo_id, n, effect, se, sxx, p, q, later, later_se, later_n, fresh, fresh_n, whole, whole_se, direction, "
            "passed, grade, covered, detail) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [(run, i.id, i.fit.n, i.fit.b, i.fit.se, i.fit.sxx, i.fit.p, i.q, *((i.later.b, i.later.se) if i.later.n else (None, None)), i.later.n,
              *(i.fresh if i.fresh[1] else (None, None)), i.whole.b, i.whole.se, i.direction, i.passed, i.grade, i.covered, Jsonb(i.detail)) for i in good])
        lab, split_t, changes = exam.Lab(d), info["fit_days"], []
        for i in good:
            h = own.get(i.id, {"status": "후보", "origin": "SCAN"})
            if h["status"] in ("제안", "기각"):
                continue
            w = exam.watch(lab, i, i.fit, split_t, split_t) if h["status"] == "확인" else None
            move = next_status(h, i, before.get(i.id), bool(w) and state_of(w["score"]) == "약해짐")
            if move:
                cur.execute("UPDATE factor_hypo SET status = %s, reason = %s, found_on = CASE WHEN %s THEN %s ELSE found_on END WHERE id = %s",
                            (*move, move[0] == "관찰", last, i.id))
                changes.append({"id": i.id, "was": h["status"], "now": move[0]})
        table = exam.stock_table(d, confirmed(cur, run))
        cur.executemany("INSERT INTO factor_stock (run_id, symbol, grp, market, rest_sd, n, betas) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        [(run, r["symbol"], r["grp"], r["market"], r["rest_sd"], r["n"], Jsonb(r["betas"])) for r in table])
    return {"run": run, "as_of": last, "tested": info["tested"], "passed": info["passed"], "changes": changes, "stocks": len(table)}


def confirmed(cur, run: int) -> dict[str, list[tuple[str, float]]]:
    """업종마다 확인된 시장 요소. 겹치는 것과 조건이 붙은 것은 종목 민감도에 넣지 않는다."""
    out: dict[str, list] = {}
    for r in cur.execute("SELECT h.driver, h.target, e.whole_se FROM factor_hypo h JOIN factor_exam e ON e.hypo_id = h.id AND e.run_id = %s "
                         "WHERE h.kind = 'SENS' AND h.horizon = 0 AND h.cond IS NULL AND h.status = '확인' AND e.passed AND e.covered IS NULL "
                         "ORDER BY abs(e.whole / e.whole_se) DESC", (run,)).fetchall():
        out.setdefault(r["target"], []).append((r["driver"], r["whole_se"]))
    return out


# ───────────── 4. 매일 점검 ─────────────
def daily(conn, day: date) -> dict:
    """지난 시험에서 잰 힘이 그 뒤로도 남아 있는지 오늘 자료까지 넣어 본다."""
    run = conn.execute("SELECT * FROM factor_run WHERE as_of <= %s ORDER BY id DESC LIMIT 1", (day,)).fetchone()
    if run is None:
        raise NotReady("아직 시험한 적이 없습니다")
    since = conn.execute("SELECT min(d) AS d FROM (SELECT trade_date AS d FROM trading_calendar WHERE is_open AND trade_date <= %s "
                         "ORDER BY 1 DESC LIMIT %s) x", (run["split"], WARMUP)).fetchone()["d"]
    return check(conn, data.load(conn, day, max(since, run["first"])), run)


def check(conn, d: data.Data, run: dict) -> dict:
    day = d.p.days[-1].date()
    lab, split = exam.Lab(d), int(d.p.days.searchsorted(pd.Timestamp(run["split"])))
    rows = conn.execute("SELECT h.id, h.kind, h.driver, h.target, h.horizon, h.cond, h.status, e.effect, e.se, e.n, e.p, e.sxx, e.direction FROM factor_hypo h "
                        "JOIN factor_exam e ON e.hypo_id = h.id AND e.run_id = %s WHERE h.status = ANY(%s)", (run["id"], list(WATCHED))).fetchall()
    was = {r["hypo_id"]: r["state"] for r in conn.execute(
        "SELECT hypo_id, state FROM factor_watch WHERE as_of = (SELECT max(as_of) FROM factor_watch WHERE as_of < %s)", (day,))}
    out, faded = [], []
    for r in rows:
        if r["kind"] == "SENS" and (r["driver"] not in d.moves or r["target"] not in d.y):
            continue
        i = exam.Item(r["kind"], r["driver"], r["target"], r["horizon"], r["cond"], r["direction"])
        w = exam.watch(lab, i, Est(r["effect"], r["se"], r["n"], r["p"], r["sxx"]), split, run["fit_days"])
        if w is None:
            continue
        out.append((day, r["id"], run["id"], w["score"], Jsonb(w["recent"]), Jsonb(w["path"])))
        if r["status"] == "확인" and state_of(w["score"]) == "약해짐" and was.get(r["id"]) != "약해짐":
            faded.append(r["id"])
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany("INSERT INTO factor_watch (as_of, hypo_id, run_id, score, recent, path) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", out)
        for i in faded:
            db.alert(conn, "INFO", f"영향 요소 '{cat.label(i)}'의 힘이 약해졌습니다. 다음 달 시험에서 보류할지 정합니다")
    return {"checked": len(out), "faded": faded, "run": run["id"]}


# ───────────── 5. 밤마다 부르는 순서 ─────────────
def nightly(c: Collector) -> bool:
    """22:20. 이번 달 시험을 아직 안 했으면 시험하고, 매일 점검은 늘 한다. 시험 뒤에는 AI가 새로 찾은 것을 읽는다."""
    day = last_finished(c)
    _ready(c.conn, day)
    ok = True
    if due(c.conn, day):
        ok = c.run("factor_exam", day, lambda: _brief(examine(c.conn, day)))
    from . import agent
    agent.after_exam(c)                                              # 실패해도 시험과 점검은 그대로 쓴다. 다음 날 밤에 다시 해 본다
    return c.run("factor_watch", day, lambda: daily(c.conn, day), once=True) and ok


def _ready(conn, day: date) -> None:
    last = conn.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"]
    if last is None or last < day:
        raise RuntimeError(f"{day} 시세가 아직 없습니다. `stockdash evening`을 먼저 실행하세요")


def _brief(r: dict) -> dict:
    return r | {"changes": len(r["changes"]), "confirmed": sum(x["now"] == "확인" for x in r["changes"]), "found": sum(x["now"] == "관찰" for x in r["changes"])}


# ───────────── 6. 사람이 정하는 것 ─────────────
def add(conn, kind: str, driver: str, target: str, h: int, cond: str | None, sign: int | None, why: str, origin: str = "USER",
        channel: str | None = None, other: str | None = None) -> str:
    """새 가설. 이미 시험한 적이 있는 조합은 결과를 보고 고르는 셈이 되므로 받지 않는다."""
    sector, fixed = cat.load_groups()
    if (no := cat.usable(kind, driver, target, h, cond, sorted({*sector.values(), *fixed.values()}))):
        raise ValueError(no)
    if kind == "PAIR":
        driver = "*".join(sorted(driver.split("*"), key=lambda x: list(cat.PRED_LABEL).index(x)))
    if len(why.strip()) < 5:
        raise ValueError("왜 그럴 것 같은지 한 문장으로 적어 주세요")
    key = cat.hypo_id(kind, driver, target, h, cond)
    if conn.execute("SELECT 1 FROM factor_hypo WHERE id = %s", (key,)).fetchone():
        raise ValueError(f"이미 시험하고 있는 조합입니다: {key}")
    seen = conn.execute("SELECT max(as_of) AS d FROM factor_run").fetchone()["d"] or date.today()
    conn.execute("INSERT INTO factor_hypo (id, kind, driver, target, horizon, cond, sign, channel, why, other, origin, status, reason, found_on) "
                 "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                 (key, kind, driver, target, h, cond, sign, channel, why.strip(), other, origin, "제안" if origin == "AI" else "가설",
                  "AI가 제안했어요" if origin == "AI" else "직접 등록했어요", seen))
    return key


def decide(conn, hypo_id: str, yes: bool, reason: str = "") -> str:
    """제안을 받아들이거나, 어느 가설이든 쓰지 않기로 한다."""
    h = conn.execute("SELECT status FROM factor_hypo WHERE id = %s", (hypo_id,)).fetchone()
    if h is None:
        raise ValueError(f"그런 가설이 없습니다: {hypo_id}")
    if yes and h["status"] not in ("제안", "기각"):
        raise ValueError(f"받아들일 것은 제안이나 기각한 것뿐입니다. 지금은 '{h['status']}'입니다")
    if not yes and len(reason.strip()) < 2:
        raise ValueError("쓰지 않는 까닭을 --why로 적어 주세요")
    new = "가설" if yes else "기각"
    conn.execute("UPDATE factor_hypo SET status = %s, reason = %s, approved_by = CASE WHEN %s THEN '나' ELSE approved_by END WHERE id = %s",
                 (new, reason.strip() or "받아들였어요. 다음 시험부터 재요", yes, hypo_id))
    return new
