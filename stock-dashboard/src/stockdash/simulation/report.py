"""`stockdash sim` 명령. 화면의 버튼과 같은 요청 줄을 쓴다."""

from .. import db
from ..jobs import Collector
from . import config, explain, ready, runner, store, view
from .config import BadPlan

STATUS = {"WAIT": "대기", "RUNNING": "실행 중", "DONE": "완료", "FAILED": "실패", "CANCELED": "취소"}


def main(c: Collector, args) -> bool:
    conn, step = c.conn, args.step
    if step is None:
        runner.serve(c)
    if step == "list":
        return listing(conn)
    if step == "ready":
        name = args.what or "대규모 검증"
        ok = ready.check(c, config.preset(name).body() | parse(args.set or []))
        print(f'\n실행 가능: stockdash sim run "{name}"' + "".join(f" --set {x}" for x in args.set or []) if ok else "\n✗ 줄을 위에서부터 해결한 뒤 다시 확인하세요")
        return ok
    if step == "run":
        return start(c, args.what or "기준 실험", args.set or [])
    try:
        n = int(args.what)
    except (TypeError, ValueError):
        raise ValueError("실험 번호를 적어 주세요. `stockdash sim list`에서 볼 수 있습니다") from None
    if step == "show":
        return show(conn, n)
    if step == "repeat":
        if view.alive(conn):
            raise ValueError("실험 프로그램이 켜져 있습니다. 둘이 함께 학습하면 메모리가 모자랄 수 있으니 끄고 다시 실행하세요")
        print("같은 설정으로 처음부터 다시 계산합니다. 저장하지 않습니다", flush=True)
        ok, why = runner.repeat(conn, n)
        print(f"{'✓' if ok else '✗'} {n}번: {why}")
        return ok
    if step == "explain":
        if not c.settings.llm_model:
            raise ValueError("LLM_MODEL을 정해야 합니다")
        if no := explain.after(c, n):
            print(f"✗ {no}")
            return False
        return show_note(conn, n)
    if step in ("adopt", "reject"):
        x = conn.execute("SELECT run_id FROM sim_idea WHERE id = %s", (n,)).fetchone()
        if x is None:
            raise ValueError("없는 가설입니다. `stockdash sim show 실험번호`에서 가설 번호를 볼 수 있습니다")
        store.ask(conn, "IDEA", {"run": x["run_id"], "idea": n, "to": "채택" if step == "adopt" else "기각"})
        return go(c, wait=False)
    store.ask(conn, step.upper(), {"run": n})
    return go(c, wait=step != "cancel")


def parse(pairs: list[str]) -> dict:
    """--set stocks=100 처럼 적은 것. 여러 개를 고르는 칸은 쉼표로 나눈다."""
    out = {}
    for x in pairs:
        k, eq, v = x.partition("=")
        if not eq:
            raise BadPlan(f"이름=값으로 적어 주세요: {x}")
        if k in ("horizons", "models"):
            out[k] = [int(i) if k == "horizons" else i for i in v.split(",") if i]
        elif k in ("returns", "surge", "ablation", "trading"):
            if v not in ("on", "off"):
                raise BadPlan(f"{k}=on이나 {k}=off로 적어 주세요")
            out[k] = v == "on"
        elif k in ("name", "mode", "market", "pick"):
            out[k] = v
        else:
            out[k] = int(v.replace(",", ""))
    return out


def start(c: Collector, name: str, pairs: list[str]) -> bool:
    body = config.preset(name).body() | parse(pairs)
    got = view.check(c.conn, body)
    print(f"{body['name']}: 시점 {got['points']}회 ({got['first']} ~ {got['last']}), 하루 {got['per_day']}종목, 예측 결과 {got['results']:,}건, 학습 {got['fits']:,}번")
    for x in got["notes"]:
        print(f"  {x}")
    if got["refuse"]:
        print(f"✗ {got['refuse']}")
        return False
    store.ask(c.conn, "START", body)
    return go(c, wait=True)


def go(c: Collector, wait: bool) -> bool:
    """실험 프로그램이 켜져 있으면 맡기고, 아니면 여기서 돌린다."""
    if view.alive(c.conn):
        print("실험 프로그램에 요청했습니다. `stockdash sim list`에서 진행을 볼 수 있습니다")
        return True
    if not wait:
        store.handle(c.conn)
        return last_ask(c.conn)
    print("실행합니다. 꺼져도 다시 실행하면 이어서 합니다", flush=True)
    with db.lock(c.conn, "sim"):
        runner.drain(c)
    if not last_ask(c.conn):
        return False
    r = c.conn.execute("SELECT id, status, error FROM sim_run ORDER BY id DESC LIMIT 1").fetchone()
    if r["status"] != "DONE":
        print(f"✗ {r['id']}번 {STATUS[r['status']]}: {r['error']}")
        return False
    return show(c.conn, r["id"])


def last_ask(conn) -> bool:
    a = conn.execute("SELECT ok, result FROM sim_ask ORDER BY id DESC LIMIT 1").fetchone()
    print(f"{'✓' if a['ok'] else '✗'} {a['result']}")
    return a["ok"]


def listing(conn) -> bool:
    for a in view.asks(conn):
        print(f"{'거절' if a['done_at'] else '접수'} {a['at']:%m-%d %H:%M} {store.ASKS[a['kind']]} {a['name'] or a['run'] or ''}  {a['result'] or '실험 프로그램이 읽기를 기다림'}")
    rows = conn.execute("SELECT * FROM sim_run ORDER BY id DESC LIMIT 30").fetchall()
    if not rows:
        print("실험이 없습니다. `stockdash sim run`으로 시작하세요. 종류: " + ", ".join(config.PRESETS))
        return True
    for r in rows:
        s = r["summary"] or {}
        tail = f"시점 {s['points']}회, 신호 후보 {s['candidates']}/{s['tested']}" if s else f"{r['step'] or ''} {r['done']}/{r['total']}" if r["status"] == "RUNNING" else r["error"] or ""
        print(f"{r['id']:4} {STATUS[r['status']]:5} {r['asked_at']:%m-%d %H:%M} {r['name']}  {tail}")
    return True


def show(conn, n: int) -> bool:
    r = view.detail(conn, n)
    if r is None:
        raise ValueError(f"{n}번 실험이 없습니다")
    if r["status"] != "DONE":
        print(f"{n}번 {STATUS[r['status']]} {r['step'] or ''} {r['done']}/{r['total']} {r['error'] or ''}")
        return r["status"] != "FAILED"
    s, p, name = r["summary"], r["parts"], r["model_names"]
    pct = lambda x, d=1: "·" if x is None else f"{x * 100:.{d}f}%"
    print(f"{n}번 {r['name']}: 시점 {s['points']}회 ({s['first']} ~ {s['last']}), {s['symbols']:,}종목 (지금 거래되지 않는 {s['gone']}종목 포함), 예측 {s['predictions']:,}건")
    for x in counts(s):
        print(f"  {x}")
    for x in p["checks"]:
        print(f"  {'✓' if x['ok'] else '✗'} {x['name']}: {x['detail']}")
    print("\n모델 비교: 순위 일치도(t), 상위 10%의 이익 비율과 평소 비율, 평균 대비 초과 수익률")
    for x in p["models"]:
        print(f"  {x['h']:3}일 {name[x['model']]:14} {x['ic'] or 0:+.3f} ({x['t'] or 0:+.1f})  {pct(x['top'])} / {pct(x['base'])}  {pct(x['gain'], 2)}  {x['verdict']}")
    if p.get("surge"):
        print("\n급등: 시점마다 고른 5종목의 발생률과 평소 발생률")
        for x in p["surge"]:
            print(f"  {x['name']:12} {name[x['model']]:14} {pct(x['rate'])} / {pct(x['base'])}  {x['lift'] or 0:.1f}배  {x.get('verdict') or '비교 기준'}")
    if p.get("steps"):
        print("\n변수 제거: 순위 일치도와 앞 단계(또는 전체)와의 차이")
        for x in p["steps"]:
            print(f"  {x['code']} {x['name']:12} {x['ic'] or 0:+.3f}  " + ("추가할 자료 없음" if x.get("empty") else f"{x['diff']:+.3f} (q {x['q']:.2f})" if x["diff"] is not None else ""))
    if p.get("trades"):
        t = p["trades"]
        print(f"\n가상 계좌 {t['capital']:,}원 (코스피 {pct(t['kospi_ret'])}, 최대 낙폭 {pct(t['kospi_mdd'])})")
        for x in t["rows"]:
            print(f"  {x['code']} {x['name']:12} {pct(x['ret'])}  최대 낙폭 {pct(x['mdd'])}  거래 {x['trades']}회  무작위 종목 {x['of']}번 중 {x['beat']}번 앞섬")
    if p.get("montecarlo"):
        print(f"\n1년 뒤의 범위 ({p['montecarlo']['paths']:,}회 재표본추출): 하위 5% / 중앙 / 상위 5%, 손실 확률")
        for x in p["montecarlo"]["scenes"]:
            print(f"  {x['name']:12} {pct(x['low'])} / {pct(x['mid'])} / {pct(x['high'])}  {pct(x['lose'], 0)}")
    if f := p.get("failures"):
        print(f"\n손실로 끝난 예측 {f['lost']:,}/{f['picks']:,}건: " + ", ".join(f"{x['name']} {pct(x['share'], 0)}" for x in f["causes"]))
        for x in f["ideas"]:
            print(f"  {x}")
    for x in s.get("retest", []):
        print(f"  가설 {x['id']}번 {x['status']}: {x['result']['why']}. {crashed(x['result'])}")
    if s.get("retest"):
        return True
    if s.get("confirm"):
        print(f"\n확인 결과: {'확인' if s['confirm']['ok'] else '확인 실패'}. {s['confirm']['why']}")
    elif s["claim"] and s.get("mode") != "verify":
        print(f"\n신호 후보: {name[s['claim']['model']]} {s['claim']['h']}거래일. 탐색 실험은 참고용이라 확인으로 이어지지 않습니다. `--set mode=verify`로 검증 실험을 실행하세요")
    elif s["claim"]:
        print(f"\n신호 후보: {name[s['claim']['model']]} {s['claim']['h']}거래일. 이 실험이 본 {r['seen_to']}까지의 자료로는 확인할 수 없습니다. "
              f"새 거래일 {store.CONFIRM_DAYS + s['claim']['h']}일이 쌓이면 `stockdash sim confirm {n}`")
    else:
        print("\n신호 후보 없음")
    return show_note(conn, n) if r["note"] else True


def counts(s: dict) -> list[str]:
    """요청한 만큼 했는지, 몇 건을 채점했는지. 이 정보를 남기기 전의 실험은 비어 있다."""
    if "stocks" not in s:
        return []
    k, n = s["stocks"], "" if s["stocks"]["low"] == s["stocks"]["high"] else f"{s['stocks']['low']:,}~"
    return [f"{config.MODES[s['mode']]}{' (참고용)' if s['mode'] == 'explore' else ''}: 종목 {n}{k['high']:,}/{k['wanted'] or '전체'}, 시점 {s['points']}/{s['wanted']}회",
            f"채점한 예측 {s['scored']:,}건, 정답이나 예측이 없어 뺀 것 {s['dropped']:,}건, 겹치지 않는 검증 기간 " + ", ".join(f"{h}일 {v}개" for h, v in s["apart"].items())]


def show_note(conn, n: int) -> bool:
    x = store.note(conn, n)
    if x is None:
        return False
    b = x["body"]
    print(f"\nAI 분석: 급락 {b['total']['crashed']:,}/{b['total']['picked']:,}건, 비교 {b['tested']}가지 (AI가 더한 것 {b['asked']})\n  {b['summary']}")
    for a in b["answers"]:
        print(f"  {a['name']} [{a['grade']}] {a['text']}")
    for m in b["needs"]:
        print(f"  필요한 자료: {m['name']}. {m['why']}")
    ideas = conn.execute("SELECT * FROM sim_idea WHERE run_id = %s ORDER BY id", (n,)).fetchall()
    for i in ideas:
        print(f"  가설 {i['id']}번 [{i['status']}] {i['label']}: {crashed(i['result'] or i['found'])}. {i['why']}")
    if any(i["status"] == "제안" for i in ideas):
        print("  채택은 `stockdash sim adopt 가설번호`, 기각은 `stockdash sim reject 가설번호`")
    if s := store.retest_state(conn, n):
        print(f"  재시험: 새 거래일 {s['fresh']}/{s['need']}일" + (f". `stockdash sim retest {n}`" if s["fresh"] >= s["need"] and not s["run"] else ""))
    return True


def crashed(x: dict) -> str:
    return f"급락 비율 {x['rate']:.1%} (나머지 {x['rest']:.1%})" if x["rate"] is not None else "비율을 낼 만큼 모이지 않음"
