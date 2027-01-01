"""밤마다 후보를 적고 건수만 알린다. 등록, 실험, 연구는 사람이 명령으로 한 번씩 한다."""

from .. import mail
from ..collect import last_finished
from ..jobs import Collector, NotReady
from ..model.trials import needed_day
from . import model, study, watch
from .cases import UP, load, outcomes
from .view import count, ready, winners


def run(c: Collector) -> bool:
    day = last_finished(c)
    ok = c.run("surge", day, lambda: make(c, day), once=True)
    if ok and c.settings.mail_ready and not c.done("surge_mail", day):
        n = count(c.conn, day)
        if n:
            c.run("surge_mail", day, lambda: {"sent": mail.send(c.settings, "급등 관찰 후보 갱신", f"급등 관찰 후보 {n}종목이 기록됐습니다. 종목은 대시보드에서 확인하세요.\n")})
    return ok


def cube(conn, day=None):
    c = load(conn)
    if c is None or day and c.day(-1) != str(day):
        raise NotReady(f"{day or '마지막 거래일'}의 조건 검색 자료가 아직 없습니다. `stockdash screen`이 먼저 끝나야 합니다")
    if "high" not in c.parts:
        raise NotReady("조건 검색 자료가 이전 버전으로 만든 것입니다. `stockdash screen --again`을 실행하세요")
    return c


def make(c: Collector, day) -> dict:
    q = cube(c.conn, day)
    alike, picks = None, {}
    if ready(c.conn):
        o = outcomes(q)
        alike = watch.Alike(q, o)
        if UP in winners(c.conn):
            picks = model.predict(c.conn, model.Data(q, o), c.settings.state_dir / "models")
    return watch.scan(c.conn, q, c.now(), alike, picks)


# ───────────── 사람이 한 번씩 ─────────────
def register(c: Collector) -> list[dict]:
    q = cube(c.conn)
    return model.register(c.conn, model.Data(q, outcomes(q)))


def experiment(c: Collector) -> list[dict]:
    q = cube(c.conn)
    return model.run(c.conn, model.Data(q, outcomes(q)), needed_day(c.conn))


def research(c: Collector) -> dict:
    return study.save(c.conn, cube(c.conn))
