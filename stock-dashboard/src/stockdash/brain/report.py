"""명령줄 `stockdash factors`. 상태를 바꾸는 사람의 결정은 여기서만 받는다. 화면은 조회만 한다."""

from ..collect import last_finished
from . import catalog as cat
from . import run, view

SHOWN = ("확인", "보류", "관찰", "제안")


def main(c, a) -> bool:
    conn, step, what = c.conn, a.step, a.what
    if step is None:
        return run.nightly(c)
    if step in ("exam", "daily"):
        day = last_finished(c)
        run._ready(conn, day)
        if step == "exam" and not a.again and not run.due(conn, day):
            raise ValueError("이번 달 시험은 이미 했습니다. 다시 하려면 --again을 붙이세요")
        return c.run("factor_exam", day, lambda: run._brief(run.examine(conn, day))) if step == "exam" else \
            c.run("factor_watch", day, lambda: run.daily(conn, day))
    if step == "list":
        return show_list(conn, a.all)
    if step == "add":
        if len(what) != 4 or not what[3].isdigit():
            raise ValueError("이렇게 적습니다: stockdash factors add SENS WTI 항공 0 --sign - --why '연료비가 큰 비용이에요'")
        key = run.add(conn, what[0], what[1], what[2], int(what[3]), a.when, {"+": 1, "-": -1, None: None}[a.sign], a.why)
        print(f"등록했습니다: {cat.label(key)} ({key})\n다음 시험부터 재고, 오늘 뒤에 새로 쌓인 자료에서도 맞아야 확인으로 바뀝니다")
        return True
    if len(what) != 1:
        raise ValueError("가설 번호 하나를 적으세요. 번호는 `stockdash factors list`에 나옵니다")
    if step == "show":
        return show_one(conn, what[0])
    print(f"{what[0]}: {run.decide(conn, what[0], step == 'approve', a.why)}")
    return True


def show_list(conn, every: bool) -> bool:
    rows = conn.execute("SELECT id, status, reason, why FROM factor_hypo WHERE status = ANY(%s) ORDER BY array_position(%s, status), kind, id",
                        ([*SHOWN, *(["가설"] if every else [])], [*SHOWN, "가설"])).fetchall()
    for r in rows:
        print(f"[{cat.SHOW[r['status']]}] {cat.label(r['id'])}\n       {r['id']}\n       {r['why'] if r['status'] == '제안' else r['reason']}")
    if not rows:
        print("아직 보여줄 것이 없습니다. `stockdash factors`가 시험을 한 번 해야 합니다")
    return True


def show_one(conn, key: str) -> bool:
    d = view.detail(conn, key)
    if d is None:
        raise ValueError(f"시험한 적이 없는 번호입니다: {key}")
    print(f"{d['name']}\n상태 {d['mark']}{', 등급 ' + d['grade'] if d['grade'] else ''}: {d['reason'] or d['status_help']}\n")
    for x in d["answers"]:
        print(f"  {x['q']}\n    {x['a']}")
    if d["why"]:
        print(f"\n  닿는 길{' (AI가 적음)' if d['by_ai'] else ''}: {d['why']}")
    if d["other"]:
        print(f"  다른 설명: {d['other']}")
    return True
