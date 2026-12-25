"""데이터 상태 화면. 자료마다 언제까지 받았고, 지금 그만큼 와 있어야 하는지를 견준다. DB만 읽는다."""

from datetime import date, datetime, timedelta

from . import account, brief, cal, forecast_view, us, views
from .brain import live
from .config import KST


def sources(conn, now: datetime) -> dict:
    now = now.astimezone(KST)
    try:
        want = cal.prev_open(conn, now.date())
        before = cal.prev_open(conn, want)
    except cal.CalendarGap:
        want = before = None
    groups = [
        {"name": "지금 값", "note": "장중에 10초마다 받고, 움직임은 1분마다 나눠요. 멈추면 1~2분 안에 밀림으로 바뀌어요.", "rows": _live(conn, now)},
        {"name": "날마다 받는 값", "note": "공식 시세는 하루 늦게 나와서, 그사이에는 증권사의 당일 시세를 써요.",
         "rows": _daily(conn, now.date(), want, before)},
        {"name": "예측과 검증", "note": None, "rows": _made(conn, now, before)},
        {"name": "분석에 쓰는 자료", "note": "최근 10거래일에 빠진 날을 세요. 자료마다 올라오는 날이 달라요.",
         "rows": _collected(conn, now.date())},
        {"name": "실제와 맞춰 본 기록", "note": "받은 것과 맞는 것은 달라요. 여기가 비어 있으면 아직 맞는지 확인하지 않은 거예요.",
         "rows": _checked(conn)}]
    return {"at": now, "groups": groups, "late": sum(r["state"] in ("late", "bad") for g in groups for r in g["rows"])}


def _row(name: str, used: str, last, state: str, text: str = "", fix: str | None = None) -> dict:
    """state: ok 제때 옴, late 밀림, bad 맞지 않음, none 아직 없음"""
    if isinstance(last, datetime):
        last = last.astimezone(KST)
    return {"name": name, "used": used, "last": last.isoformat() if last else None, "state": state, "text": text,
            "fix": fix if state != "ok" else None}


def _one(conn, sql: str, args=()):
    return next(iter(conn.execute(sql, args).fetchone().values()))


def _live(conn, now: datetime) -> list[dict]:
    session, acct = views.session(conn, now)[1], account.load_now(conn)
    at = acct["at"] if acct else None
    out = [_row("잔고", "평가액, 손익, 보유 종목", at,
                "none" if at is None else "late" if session and now - at > views.STALE_AFTER else "ok", fix="stockdash watch")]
    held = [h["symbol"] for h in acct["body"]["holdings"]] if acct else []
    # 보유 종목은 늘 함께 받으므로 가장 오래된 것으로 본다. 다른 종목은 화면을 볼 때만 받는다
    got = [q["at"] for q in views.quotes(conn, held).values()]
    at, gone = min(got, default=None), len(held) - len(got)
    out.append(_row("현재가", "보유 종목과 지금 보는 종목의 가격", at,
                    "none" if at is None else "late" if gone or views.is_late(at, now, session) else "ok",
                    f"{gone}종목의 가격이 없어요" if at and gone else "보유한 종목이 없어서 화면에서 보는 종목만 받아요" if acct and not held else "",
                    "stockdash watch"))
    at, opened = _one(conn, "SELECT max(at) FROM move_minute"), conn.execute("SELECT open_at FROM trading_calendar WHERE trade_date = %s", (now.date(),)).fetchone()
    out.append(_row("움직임 나누기", "종목 분석, 눈에 띄는 움직임", at,
                    "none" if at is None else "late" if session and now - max(at, opened["open_at"]) > live.STOPPED else "ok",
                    "" if at else "보유 종목이나 관심종목이 있으면 장중에 1분마다 나눠요", "stockdash watch"))
    # 켜지 않은 것은 고장이 아니다. AI 없이도 나눈 숫자와 공시 목록은 나온다
    at = live.beat(conn)
    out.append(_row("이유 찾기", "크게 움직인 종목의 이유", at, "none" if at is None else "late" if session and not live.alive(conn, now) else "ok",
                    "" if at else "AI를 켜면 크게 움직인 종목의 이유를 찾아요. 켜지 않아도 숫자와 공시는 나와요", "stockdash why"))
    if at := us.last_at(conn):
        out.append(_row("미국 주식 잔고", "미국 주식 평가액과 손익", at, "late" if now - at > us.STALE_AFTER else "ok",
                        "국내 장이 열린 동안에는 쉬어요", "stockdash doctor"))
    return out


def _daily(conn, today: date, want: date | None, before: date | None) -> list[dict]:
    def upto(name, used, sql, need, fix, text=""):
        last = _one(conn, sql)
        return _row(name, used, last, "none" if last is None else "late" if need is None or last < need else "ok", text, fix)

    until = _one(conn, "SELECT max(trade_date) FROM trading_calendar")
    return [
        upto("공식 시세", "수정주가, 예측 모델 학습, 채점", "SELECT max(trade_date) FROM price_raw WHERE source = 'DATA_GO_KR'", before,
             "stockdash official"),
        upto("당일 시세", "다음 날 예측, 차트의 마지막 날", "SELECT max(trade_date) FROM price_raw", want, "stockdash evening"),
        upto("코스피 지수", "시장 분위기, 수익률 비교", "SELECT max(trade_date) FROM index_raw", want, "stockdash evening"),
        upto("시장 요약", "20일 평균 위 종목의 비율", "SELECT max(trade_date) FROM breadth_daily", want, "stockdash evening"),
        upto("업종 지수", "움직임 나누기", "SELECT max(trade_date) FROM sector_daily", want, "stockdash moves"),
        upto("종목 목록", "종목 찾기, 거래정지와 관리종목", "SELECT max(as_of) FROM security_master", want, "stockdash prep"),
        upto("공시", "종목 이벤트, 새 공시 표시", "SELECT max(run_date) FROM job_run WHERE job = 'disclosures' AND status = 'OK'", want,
             "stockdash prep", "공시가 없던 날도 확인한 날로 세요"),
        _row("거래일 달력", "휴장일, 예측 날짜", until, "none" if until is None else "late" if until < today + timedelta(days=7) else "ok",
             "앞으로 이날까지 알고 있어요" if until else "", "stockdash morning")]


def _made(conn, now: datetime, before: date | None) -> list[dict]:
    run = forecast_view.latest(conn)
    watched = _one(conn, "SELECT max(as_of) FROM factor_watch")
    note = conn.execute("SELECT day, version, at FROM brief ORDER BY day DESC, version DESC LIMIT 1").fetchone()
    return [
        _row("5거래일 예측", "예측 범위와 수익 확률", run["saved_at"] if run else None,
             "none" if not run else "ok" if forecast_view.is_current(conn, run, now) else "late",
             f"{run['trade_date']:%-m월 %-d일}에 쓰는 예측" if run else "예측 모델이 검증을 통과하면 매일 저장해요",
             "stockdash predict" if run else None),
        _row("아침 요약", "종합 현황 맨 위", note["at"] if note else None,
             "none" if not note else "late" if brief.view(conn, now)["late"] or before and note["day"] < before else "ok",
             f"{note['version']}번째 판" if note and note["version"] > 1 else "", "stockdash brief"),
        _row("영향 요소 점검", "움직임 나누기, 예측 이유의 상태", watched,
             "none" if not watched else "ok" if before and watched >= before else "late", "", "stockdash factors")]


def _collected(conn, today: date) -> list[dict]:
    from .collect import missing  # 수집 코드라 이 화면에서만 부른다
    out = []
    for name, r in missing(conn, today).items():
        n = len(r["missing"])
        out.append(_row(name, "", r["last"], "none" if r["last"] is None else "late" if n else "ok",
                        f"{r['count']}거래일 중 {n}일 빠짐" if r["last"] and n else "", "stockdash collect"))
    return out


def _checked(conn) -> list[dict]:
    app = conn.execute("SELECT * FROM recon_result WHERE item = '증권사 앱 총평가금액' ORDER BY id DESC LIMIT 1").fetchone()
    # 한 종목이라도 다르면 작업이 실패로 끝난다. 자료가 아직 안 온 날은 견준 것이 아니다
    same = conn.execute("SELECT run_date, status, detail FROM job_run WHERE job = 'compare' AND (status = 'OK' OR status = 'FAILED' "
                        "AND detail -> 'not_ready' = 'false') ORDER BY run_date DESC, started_at DESC LIMIT 1").fetchone()
    again = conn.execute("SELECT trade_date, same AND digest_ok IS NOT FALSE AS ok FROM prediction_check "
                         "ORDER BY trade_date DESC LIMIT 1").fetchone()
    gap = app["mine"] - app["broker"] if app else 0
    return [
        _row("증권사 앱의 평가액", "잔고 계산이 맞는지", app["at"] if app else None, "none" if not app else "bad" if gap else "ok",
             f"{abs(gap):,.0f}원 달라요" if gap else "1원까지 같아요" if app else "장이 끝난 뒤 앱의 금액을 넣어 견줘요",
             "stockdash check-app 금액"),
        _row("두 출처의 종가", "증권사 값과 공식 값이 같은지", same["run_date"] if same else None,
             "none" if not same else "ok" if same["status"] == "OK" else "bad",
             "" if not same else f"{same['detail']['both']:,}종목이 모두 같아요" if same["status"] == "OK" else same["detail"]["error"][:160],
             "stockdash verify"),
        _row("다시 계산한 예측", "저장한 예측이 확정 시세로도 같은지", again["trade_date"] if again else None,
             "none" if not again else "ok" if again["ok"] else "bad", "같아요" if again and again["ok"] else "달라요. 성적표의 저장 기록에서 볼 수 있어요" if again else "")]
