"""`stockdash surge`의 출력과 단계 확인"""

from .. import cal
from ..jobs import Collector
from . import exits, model, nightly, watch
from .cases import DOWN, TARGETS, UP
from .view import NAMES, text


def main(c: Collector, step: str | None) -> bool:
    if step is None:
        return nightly.run(c)
    if step == "register":
        rows = nightly.register(c)
        print(f"실험 {len(rows)}개를 등록했습니다. 정답을 섞은 점검 t = {rows[0]['checks']['shuffle_t']:.1f}")
    elif step == "run":
        nightly.experiment(c)
        show_trials(c.conn)
    elif step == "study":
        nightly.research(c)
        show_study(c.conn)
    else:
        show_watch(c.conn)
        show_study(c.conn)
        show_trials(c.conn)
    return True


def show_watch(conn) -> None:
    rows = conn.execute("SELECT s.rule, s.as_of, s.scanned, w.rank, w.symbol, w.name, w.detail FROM surge_scan s LEFT JOIN surge_watch w USING (rule, as_of) "
                        "WHERE s.as_of = (SELECT max(as_of) FROM surge_scan) ORDER BY s.rule, w.rank").fetchall()
    if not rows:
        print("적어 둔 후보가 없습니다. 밤 작업(`stockdash surge`)이 거래일마다 적습니다")
        return
    print(f"[후보] {rows[0]['as_of']} 종가, {rows[0]['scanned']:,}종목 검사. 주문 신호가 아닙니다")
    for r in rows:
        if r["symbol"] is None:
            print(f"  {NAMES[r['rule']]}: 없음")
            continue
        d = r["detail"]
        chance = f", 급등 {d['up']:.1%} (평소 {d['usual']:.1%})" if d.get("up") is not None else ""
        print(f"  {NAMES[r['rule']]} {r['rank']}. {r['symbol']} {r['name']}  당일 {d['ret_1']:+.1%}, 거래대금 {d['value_surge']:.1f}배{chance}")


def show_study(conn) -> None:
    s = conn.execute("SELECT * FROM surge_study ORDER BY id DESC LIMIT 1").fetchone()
    if s is None:
        print("\n[연구] 아직 하지 않았습니다")
        return
    b = s["body"]
    n, r = b["cases"], b["rates"]["open"]["all"]
    print(f"\n[연구] {s['as_of']}까지. 급등 {n['open']['up']:,}건으로 찾고 {s['seal_from']}부터의 {n['seal']['up']:,}건으로 확인")
    print("  발생률: " + ", ".join(f"{TARGETS[k].name} {v:.1%}" for k, v in r.items() if v is not None))
    print(f"  시험 {b['tests']}개, 찾은 특징 {b['found']}개, 확인 {b['sure']}개")
    for x in [x for x in b["traits"] if x["found"]][:10]:
        g = (x.get("signal") or {}).get("open") or {}
        times = f"급등 {g[UP]['rate'] / g[UP]['usual']:.1f}배, 급락 {g[DOWN]['rate'] / g[DOWN]['usual']:.1f}배" if g.get(UP) and g[UP]["usual"] and g[DOWN]["usual"] else "신호 30건 미만"
        print(f"  {'확인' if x['sure'] else '미확인'} {x['name']}: 전날 차이 {x['back'][-1]['b']:+.2f}, D−{x['lead']}부터, {times}{', 급락 전에도 같음' if x['both'] else ''}")
    for rule, e in b["exits"].items():
        rows = e["open"]["rows"]
        good = [x for x in rows if x["id"] != exits.BASE and x["diff"] > 0 and x["diff_p"] is not None and x["diff_p"] < exits.LEVEL]
        print(f"  파는 방법 ({watch.RULES[rule].name}, {e['open']['n']}건): " + (", ".join(f"{x['name']} {x['diff']:+.2%}p" for x in good) or "5거래일 보유보다 나은 방법 없음"))


def show_trials(conn) -> None:
    rows = conn.execute("SELECT * FROM surge_trial t LEFT JOIN surge_result r USING (trial_no) ORDER BY trial_no").fetchall()
    print("\n[모델] " + ("등록한 실험이 없습니다" if not rows else ""))
    for r in rows:
        m = r["metrics"]
        if m is None:
            print(f"  {r['trial_no']}. {text(r)}: 실행 전")
            continue
        bad = [k["id"] for k in m["checks"] if not k["ok"]]
        print(f"  {r['trial_no']}. {text(r)}: 상위 10개 {m['p10']:.1%} (평소 {m['usual']:.1%}, 변동성 순 {m['vol10']:.1%}), {'합격' if r['passed'] else '불합격: ' + ', '.join(bad)}")


def verify(conn, today, days: int = 20, out=print) -> bool:
    """관찰 단계가 끝났다는 증거. 후보를 빠짐없이 장이 열리기 전에 적었는지는 표의 규칙이 지키므로 빠진 날만 센다."""
    first = conn.execute("SELECT min(as_of) AS d FROM surge_scan").fetchone()["d"]
    opened = cal.open_days(conn, first, today)[-days - 1:-1] if first else []
    ran = {r["as_of"] for r in conn.execute("SELECT as_of FROM surge_scan GROUP BY as_of HAVING count(*) FILTER (WHERE rule = ANY(%s)) = %s", (list(watch.RULES), len(watch.RULES)))}
    miss = [d for d in opened if d not in ran]
    done = conn.execute("SELECT (SELECT count(*) FROM surge_result) AS trials, (SELECT count(*) FROM surge_study) AS studies").fetchone()
    lines = [(len(opened) >= days and not miss, f"최근 {len(opened)}거래일 가운데 후보를 적지 못한 날 {len(miss)}일"),
             (done["trials"] == len(model.TRIALS), f"실험 {done['trials']}/{len(model.TRIALS)}개 실행"), (done["studies"] > 0, f"급등 사례 연구 {done['studies']}번")]
    for ok, line in lines:
        out(f"{'✓' if ok else '✗'} {line}")
    good = all(ok for ok, _ in lines)
    out("\n이 단계를 끝내도 됩니다." if good else "\n아직 끝나지 않았습니다. ✗ 표시한 것을 먼저 해결하세요.")
    return good
