"""실제 자료로 검증 실험을 돌려도 되는지 차례로 본다. 막힌 줄마다 다음에 할 명령을 적는다. 성적은 보지 않는다."""

from .. import cal
from ..jobs import FIRST_DAY, Collector
from ..model.panel import GONE
from ..screen import fields
from . import config, view
from .config import BadPlan

THIN = 0.5                     # 값이 있는 칸이 이보다 적은 입력은 이름을 알려 준다


def check(c: Collector, body: dict, out=print) -> bool:
    conn, good = c.conn, True

    def line(ok: bool, text: str, todo: str = "") -> bool:
        nonlocal good
        good &= ok
        out(f"{'✓' if ok else '✗'} {text}" + (f"\n    → {todo}" if todo and not ok else ""))
        return ok

    last = conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE source = 'DATA_GO_KR'").fetchone()["d"]
    if last is None:
        return line(False, "공식 시세 없음", "stockdash backfill")
    opened, miss = cal.open_days(conn, FIRST_DAY, last), c.missing_official(FIRST_DAY, last)
    # 빠진 날은 달력과 견줘 찾으므로 달력이 처음부터 있어야 한다
    known = conn.execute("SELECT min(trade_date) AS d FROM trading_calendar").fetchone()["d"]
    full, more = known is not None and known <= FIRST_DAY, ""
    if miss:
        more = f", 빠진 날 {len(miss)}일: {', '.join(map(str, miss[:3]))}{' 등' if len(miss) > 3 else ''}"
    elif not full:
        more = f", 달력이 {known}부터만 있음" if known else ", 달력 없음"
    line(full and not miss, f"공식 시세 {len(opened) - len(miss):,}거래일 (~{last}){more}", "stockdash backfill")
    # 상장폐지된 종목이 빠지면 살아남은 종목만으로 시험하게 되어 성적이 좋게 나온다
    edge = opened[-GONE] if len(opened) >= GONE else last
    gone = conn.execute("SELECT count(*) AS n FROM (SELECT symbol FROM price_raw WHERE source = 'DATA_GO_KR' GROUP BY symbol HAVING max(trade_date) < %s) x", (edge,)).fetchone()["n"]
    line(gone > 0, f"지금은 거래되지 않는 종목 {gone:,}개 포함" if gone else "사라진 종목이 하나도 없음. 살아남은 종목만으로 시험하면 성적이 실제보다 좋게 나옴", "받은 시세가 모든 종목인지 `stockdash doctor`로 확인")
    head = conn.execute("SELECT as_of, info->'cover' AS cover FROM screen_set ORDER BY as_of DESC LIMIT 1").fetchone()
    if head is None:
        line(False, "조건 자료 없음", "stockdash screen")
    else:
        behind = len(cal.open_days(conn, head["as_of"], last)) - 1
        line(behind <= 0, f"조건 자료 {head['as_of']}까지" + (f", 시세보다 {behind}거래일 늦음" if behind > 0 else ""), "stockdash screen")
        low = [fields.FIELD[k].name for k, v in head["cover"].items() if k in fields.FIELD and v < THIN] + [f.name for f in fields.FIELDS if f.id not in head["cover"]]
        if low:
            out(f"  ! 절반 넘게 빈 입력 {len(low)}개: {', '.join(low[:6])}{' 등' if len(low) > 6 else ''}. 없는 채로도 실행됨. 수급과 재무 자료는 `stockdash history --fill`로 받음")
    if lack := [name for k, (name, _) in config.MODELS.items() if not config.tools()[k]]:
        out(f"  ! 설치되지 않은 모델: {', '.join(lack)}. 함께 견주려면 먼저 `pip install -e '.[sim]'`")
    if head is None:
        return False
    try:
        got = view.check(conn, body)
    except BadPlan as e:
        line(False, f"{body['name']}: {e}")
        return False
    line(not got["refuse"], got["refuse"] or f"{body['name']}: {got['points']}회 ({got['first']} ~ {got['last']}), 가장 적은 날 {got['low']}종목, 학습 {got['fits']:,}번")
    for x in got["notes"]:
        out(f"  ! {x}")
    return good
