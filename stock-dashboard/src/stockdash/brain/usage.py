"""AI 사용 현황. 얼마를 썼고, 부르지 않고 넘긴 것이 얼마이고, 그 답이 쓸모가 있었는지. 저장한 기록만 읽는다.

화면이 쓰는 코드라 AI를 부르는 모듈을 가져오지 않는다. 아낀 돈은 적지 않는다. 부르지 않은 것의 비용은 재지 못했기 때문이다.
"""

from datetime import date, datetime, timedelta

from .. import views
from ..config import KST
from ..views import num

NAMES = {"이유": "변동 원인", "요약": "공시 이름 풀이", "검증": "영향 요인 해석", "실험": "실패 사례 분석", "질문": "직접 질의", "노트": "종목 노트", "추출": "뉴스 분류"}
UNBUILT = {"질문", "노트", "추출"}     # 한도에는 있지만 아직 만들지 않은 기능
AFTER, ENOUGH = 5, 30                  # 움직인 뒤 며칠을 볼지, 평균을 말할 수 있는 건수
SPENT = "coalesce(cost_usd, reserved_usd)"      # 도는 중이면 잡아 둔 최대 비용


def page(conn, now: datetime) -> dict:
    day = now.astimezone(KST).date()
    span = {"a": day.replace(day=1), "b": (day.replace(day=1) + timedelta(days=32)).replace(day=1), "day": day}
    cap = conn.execute("SELECT usd_per_day::float8 AS day, usd_per_month::float8 AS month FROM agent_budget").fetchone()
    share = {r["kind"]: r for r in conn.execute("SELECT kind, usd_per_month::float8 AS month, usd_per_day::float8 AS day FROM agent_share")}
    runs = {r["kind"]: r for r in conn.execute(
        f"SELECT kind, count(*) AS calls, count(*) FILTER (WHERE tier = '간단') AS simple, sum({SPENT})::float8 AS usd, coalesce(sum(tokens_in), 0)::bigint AS tokens_in, "
        "coalesce(sum(tokens_out), 0)::bigint AS tokens_out, count(*) FILTER (WHERE status = '버림') AS dropped, count(*) FILTER (WHERE status = '실패') AS failed, "
        "count(*) FILTER (WHERE status = '끝') AS done FROM agent_run WHERE day >= %(a)s AND day < %(b)s AND day <= %(day)s GROUP BY kind", span)}
    gates: dict[str, dict[str, int]] = {}
    for r in conn.execute("SELECT kind, choice, count(*) AS n FROM agent_gate WHERE day >= %(a)s AND day <= %(day)s GROUP BY 1, 2", span):
        gates.setdefault(r["kind"], {})[r["choice"]] = r["n"]
    kinds = []
    for k in (k for k in NAMES if k in share or k in runs or k in gates):
        r, g = runs.get(k, {}), gates.get(k, {})
        kinds.append({"kind": k, "name": NAMES[k], "built": k not in UNBUILT, "limit": share[k]["month"] if k in share else 0.0, **{f: r.get(f, 0) for f in (
            "calls", "simple", "tokens_in", "tokens_out", "dropped", "failed")}, "usd": num(r.get("usd", 0.0), 6), "reused": g.get("재사용", 0), "rule": g.get("규칙", 0) + g.get("변화 없음", 0),
            "sampled": g.get("표본", 0), "blocked": g.get("한도", 0)})
    total = {f: sum(x[f] for x in kinds) for f in ("calls", "tokens_in", "tokens_out", "dropped", "failed", "usd", "reused", "rule", "blocked")}
    today = conn.execute(f"SELECT coalesce(sum({SPENT}), 0)::float8 AS usd FROM agent_run WHERE day = %(day)s", span).fetchone()["usd"]
    spent = {r["day"]: r["usd"] for r in conn.execute(f"SELECT day, sum({SPENT})::float8 AS usd FROM agent_run WHERE day >= %(a)s AND day <= %(day)s GROUP BY day", span)}
    return {"month": span["a"], "day": day, "cap": cap | {"spare": num(max(cap["month"] - sum(s["month"] for s in share.values()), 0), 6)}, "today": num(today, 6), "total": total | {"usd": num(total["usd"], 6)},
            "kinds": kinds, "days": [{"d": span["a"] + timedelta(days=i), "usd": num(spent.get(span["a"] + timedelta(days=i), 0.0), 6)} for i in range(day.day)],
            "quality": quality(conn, span, sum(r["done"] for r in runs.values()), total), "ideas": ideas(conn), "moves": moves(conn, day), "models": models(conn, span),
            "recent": [{"at": r["at"].astimezone(KST), "kind": NAMES.get(r["kind"], r["kind"]), "choice": r["choice"], "why": r["why"], "run": r["run_id"], "usd": num(r["usd"], 6), "status": r["status"]}
                       for r in conn.execute(f"SELECT g.at, g.kind, g.choice, g.why, g.run_id, CASE WHEN g.choice <> '재사용' THEN {SPENT}::float8 END AS usd, r.status FROM agent_gate g "
                                             "LEFT JOIN agent_run r ON r.id = g.run_id WHERE g.day <= %(day)s ORDER BY g.at DESC, g.id DESC LIMIT 8", span)]}


def quality(conn, span: dict, done: int, total: dict) -> list[dict]:
    """기준이 있는 것만. 셀 것이 없으면 값을 비운다."""
    again = conn.execute(
        "SELECT count(*) AS n, count(*) FILTER (WHERE EXISTS (SELECT 1 FROM agent_run o WHERE o.input_hash = r.input_hash AND o.id < r.id AND o.status = '끝' AND o.reply IS NOT NULL "
        "AND (o.forgotten_at IS NULL OR o.forgotten_at > r.started_at))) AS bad FROM agent_run r WHERE day >= %(a)s AND day <= %(day)s AND input_hash IS NOT NULL", span).fetchone()
    # 규칙이 '볼 것 없음'으로 거른 것을 AI에게도 물어 무엇을 놓쳤는지 센다. 달마다 몇 건뿐이라 지금까지의 것을 모두 센다
    miss = conn.execute("SELECT count(*) AS n, count(*) FILTER (WHERE e.verdict IN ('찾음','짐작')) AS bad FROM agent_gate g JOIN explanation e ON e.run_id = g.run_id "
                        "WHERE g.choice = '표본' AND g.kind = '이유' AND e.verdict IN ('찾음','짐작','못 찾음') AND g.day <= %(day)s", span).fetchone()
    ended = done + total["dropped"]
    row = lambda name, bad, n, limit, text: {"name": name, "bad": bad, "n": n, "rate": num(bad / n, 6) if n else None, "limit": limit, "ok": None if not n else bad / n <= limit if limit is not None else None, "text": text}
    return [row("같은 질문 재구매", again["bad"], again["n"], 0.01, "입력이 같은 답이 있는데 다시 부른 비율"),
            row("버린 답", total["dropped"], ended, 0.01, "형식이나 근거 검사를 지나지 못한 답의 비율"),
            row("규칙이 놓친 변동", miss["bad"], miss["n"], 0.1, "호출 없이 끝낸 변동의 표본에서 AI가 소식을 찾은 비율 · 누적")]


def ideas(conn) -> list[dict]:
    """AI가 낸 가설이 어디까지 갔나. 확인은 제안한 뒤에 쌓인 자료로 시험을 지난 것뿐이다."""
    a = conn.execute("SELECT count(*) AS made, count(*) FILTER (WHERE status = '제안') AS waiting, count(*) FILTER (WHERE status = '기각') AS refused, count(*) FILTER (WHERE status IN ('확인','보류')) AS judged, "
                     "count(*) FILTER (WHERE status = '확인') AS kept FROM factor_hypo WHERE origin = 'AI'").fetchone()
    b = conn.execute("SELECT count(*) AS made, count(*) FILTER (WHERE status = '제안') AS waiting, count(*) FILTER (WHERE status = '기각') AS refused, count(*) FILTER (WHERE retest_id IS NOT NULL) AS judged, "
                     "count(*) FILTER (WHERE status = '확인') AS kept FROM sim_idea").fetchone()
    usd = {r["kind"]: r["usd"] for r in conn.execute(f"SELECT kind, sum({SPENT})::float8 AS usd FROM agent_run WHERE kind IN ('검증','실험') GROUP BY kind")}
    return [{"name": name, **r, "usd": num(usd.get(kind, 0.0), 6), "each": num(usd.get(kind, 0.0) / r["kept"], 6) if r["kept"] else None}
            for name, kind, r in (("영향 요인", "검증", a), ("급락 조건", "실험", b))]


def moves(conn, day: date) -> dict:
    """소식을 찾은 변동과 못 찾은 변동은 그 뒤가 달랐나. 변동과 같은 쪽으로 더 갔으면 +, 되돌렸으면 −. 시장을 뺀 5거래일이다."""
    rows = conn.execute(
        "SELECT DISTINCT ON (m.symbol, (m.at AT TIME ZONE 'Asia/Seoul')::date) m.symbol, (m.at AT TIME ZONE 'Asia/Seoul')::date AS d, sign(m.rest) AS way, f.index_code, e.verdict "
        "FROM move m JOIN move_fit f ON f.symbol = m.symbol AND f.day = (m.at AT TIME ZONE 'Asia/Seoul')::date "
        "JOIN LATERAL (SELECT verdict FROM explanation WHERE move_id = m.id ORDER BY id DESC LIMIT 1) e ON true "
        "WHERE e.verdict IN ('찾음','짐작','못 찾음') AND m.at > %s::date - interval '400 days' ORDER BY m.symbol, 2, m.at", (day,)).fetchall()
    out = {"찾음": [], "짐작": [], "못 찾음": []}
    if rows:
        index = {k: dict(views.index_closes(conn, k)) for k in {r["index_code"] for r in rows}}
        steps: dict[str, list[tuple]] = {}
        # 전일 대비는 권리락을 반영한 기준가에서 잰 값이라 그대로 곱하면 조정 수익률이 된다
        for p in conn.execute("SELECT DISTINCT ON (symbol, trade_date) symbol, trade_date AS d, (close / nullif(close - diff, 0))::float8 AS up FROM price_raw WHERE symbol = ANY(%s) AND trade_date > %s "
                              "AND diff IS NOT NULL ORDER BY symbol, trade_date, source, revision DESC", ([*{r["symbol"] for r in rows}], min(r["d"] for r in rows))):
            steps.setdefault(p["symbol"], []).append((p["d"], p["up"]))
        for r in rows:
            later = [x for x in steps.get(r["symbol"], []) if x[0] > r["d"]][:AFTER]
            base = index[r["index_code"]]
            if len(later) < AFTER or None in (x[1] for x in later) or r["d"] not in base or later[-1][0] not in base:
                continue
            gain = 1.0
            for _, up in later:
                gain *= up
            out[r["verdict"]].append(float(r["way"]) * (gain - base[later[-1][0]] / base[r["d"]]))
    mean = lambda v: num(sum(v) / len(v), 6) if len(v) >= ENOUGH else None
    return {"days": AFTER, "need": ENOUGH, "rows": [{"verdict": k, "n": len(v), "mean": mean(v)} for k, v in out.items()]}


def models(conn, span: dict) -> list[dict]:
    return [{"name": r["name"], "tier": r["tier"], "calls": r["calls"], "dropped": r["dropped"], "usd": num(r["usd"], 6), "each": num(r["usd"] / r["done"], 6) if r["done"] else None}
            for r in conn.execute(f"SELECT coalesce(detail->>'model', '기록 없음') AS name, tier, count(*) AS calls, count(*) FILTER (WHERE status = '버림') AS dropped, count(*) FILTER (WHERE status = '끝') AS done, "
                                  f"sum({SPENT})::float8 AS usd FROM agent_run WHERE day >= %(a)s AND day <= %(day)s GROUP BY 1, 2 ORDER BY usd DESC", span)]


# ───────────── 명령 ─────────────
def main(conn, now: datetime, args) -> bool:
    if args.step == "limit":
        return limit(conn, args.what, args.day, args.month)
    if args.step == "forget":
        return forget(conn, args.what)
    d = page(conn, now)
    print(f"{d['month']:%Y년 %-m월} AI 비용 ${d['total']['usd']:.2f} / ${d['cap']['month']:.2f}. 오늘 ${d['today']:.2f} / ${d['cap']['day']:.2f}. 예비 ${d['cap']['spare']:.2f}")
    for x in d["kinds"]:
        print(f"  {x['name']:9} ${x['usd']:.2f} / ${x['limit']:.2f}  호출 {x['calls']}, 재사용 {x['reused']}, 호출 없이 끝냄 {x['rule']}, 한도로 막힘 {x['blocked']}" + ("" if x["built"] else "  (아직 만들지 않은 기능)"))
    for q in d["quality"]:
        print(f"  {q['name']}: " + (f"{q['rate']:.1%} ({q['bad']}/{q['n']}), 기준 {q['limit']:.0%} 이하" if q["n"] else "셀 것이 아직 없음"))
    return True


def limit(conn, kind: str | None, day: float | None, month: float | None) -> bool:
    """한도 바꾸기. 기능을 적지 않으면 전체 한도다. 기능의 몫을 더한 것이 한 달 한도보다 크면 한 달 한도가 먼저 막는다."""
    if day is None and month is None:
        raise ValueError("--day나 --month로 달러를 적어 주세요")
    if any(v is not None and not 0 <= v <= 1000 for v in (day, month)):
        raise ValueError("한도는 0달러부터 1,000달러까지입니다")
    if kind is None:
        conn.execute("UPDATE agent_budget SET usd_per_day = coalesce(%s, usd_per_day), usd_per_month = coalesce(%s, usd_per_month)", (day, month))
    else:
        code = next((k for k, name in NAMES.items() if kind in (k, name)), None)
        if code is None:
            raise ValueError(f"기능 이름은 {', '.join(NAMES.values())} 가운데 하나입니다")
        conn.execute("INSERT INTO agent_share (kind, usd_per_month, usd_per_day) VALUES (%(k)s, coalesce(%(m)s, 0), %(d)s) ON CONFLICT (kind) DO UPDATE SET "
                     "usd_per_month = coalesce(%(m)s, agent_share.usd_per_month), usd_per_day = coalesce(%(d)s, agent_share.usd_per_day)", {"k": code, "m": month, "d": day})
    r = conn.execute("SELECT usd_per_day AS d, usd_per_month AS m, (SELECT sum(usd_per_month) FROM agent_share) AS s FROM agent_budget").fetchone()
    print(f"하루 ${r['d']:.2f}, 한 달 ${r['m']:.2f}. 기능의 몫 합계 ${r['s']:.2f}, 예비 ${max(r['m'] - r['s'], 0):.2f}")
    return True


def forget(conn, run: str | None) -> bool:
    """틀린 답을 다시 쓰지 않게 한다. 기록은 남는다."""
    if not (run or "").isdigit():
        raise ValueError("실행 번호를 적어 주세요. AI 사용 현황 화면에 있습니다")
    if conn.execute("UPDATE agent_run SET forgotten_at = now() WHERE id = %s AND status = '끝' AND forgotten_at IS NULL RETURNING id", (int(run),)).fetchone() is None:
        raise ValueError(f"다시 쓰고 있는 답이 아닙니다: {run}")
    print(f"{run}번 답을 다시 쓰지 않습니다. 같은 질문이 오면 새로 부릅니다")
    return True
