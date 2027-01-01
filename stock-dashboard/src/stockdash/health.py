"""데이터 상태 화면. 자료마다 언제까지 받았고, 지금 그만큼 와 있어야 하는지를 견준다. DB만 읽는다."""

from datetime import date, datetime, timedelta

from . import account, brief, cal, forecast_view, us, views
from .brain import live
from .config import KST
from .surge import spot_view
from .trade import view as paper


def sources(conn, now: datetime) -> dict:
    now = now.astimezone(KST)
    try:
        want = cal.prev_open(conn, now.date())
        before = cal.prev_open(conn, want)
    except cal.CalendarGap:
        want = before = None
    groups = [
        {"name": "실시간 자료", "note": "장중 10초마다 수신, 변동 요인은 1분마다 계산", "rows": _live(conn, now)},
        {"name": "일별 자료", "note": "공식 시세는 다음 거래일 공개 · 그전에는 증권사 당일 시세 사용",
         "rows": _daily(conn, now.date(), want, before)},
        {"name": "예측과 검증", "note": None, "rows": _made(conn, now, before)},
        {"name": "분석 자료", "note": "최근 10거래일의 누락일 기준",
         "rows": _collected(conn, now.date())},
        {"name": "정확성 확인", "note": "수신한 값을 다른 출처와 비교한 기록",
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
    out.append(_row("현재가", "보유 종목과 조회 중인 종목의 가격", at,
                    "none" if at is None else "late" if gone or views.is_late(at, now, session) else "ok",
                    f"{gone}종목 가격 없음" if at and gone else "보유 종목 없음 · 화면에서 조회한 종목만 수신" if acct and not held else "",
                    "stockdash watch"))
    at, opened = _one(conn, "SELECT max(at) FROM move_minute"), conn.execute("SELECT open_at FROM trading_calendar WHERE trade_date = %s", (now.date(),)).fetchone()
    out.append(_row("변동 요인 분해", "변동 원인, 주요 변동 종목", at,
                    "none" if at is None else "late" if session and now - max(at, opened["open_at"]) > live.STOPPED else "ok",
                    "" if at else "보유·관심종목이 있으면 장중 1분마다 계산", "stockdash watch"))
    # 켜지 않은 것은 고장이 아니다. AI 없이도 나눈 숫자와 공시 목록은 나온다
    at = live.beat(conn)
    out.append(_row("AI 원인 분석", "주요 변동 종목의 원인", at, "none" if at is None else "late" if session and not live.alive(conn, now) else "ok",
                    "" if at else "AI 미사용 · 수치와 공시는 정상 표시", "stockdash why"))
    at = spot_view.last_seen(conn)
    out.append(_row("장중 감지", "거래 급증, 고점 돌파, 급등 진행", at, "none" if at is None else "late" if spot_view.is_late(conn, now) else "ok",
                    "장중 1분마다 조회, 5분마다 저장", "stockdash spot"))
    if at := paper.last_beat(conn):
        run = conn.execute("SELECT 1 FROM paper_run WHERE ended_at IS NULL").fetchone()
        off = paper.silent(conn, now)
        out.append(_row("모의투자", "모의 계좌의 주문, 체결, 대조", at, "late" if run and session and off else "ok", "" if run else "운용 중인 전략 없음", "stockdash paper guard" if off == ["감시"] else "stockdash paper"))
    if at := us.last_at(conn):
        out.append(_row("미국 주식 잔고", "미국 주식 평가액과 손익", at, "late" if now - at > us.STALE_AFTER else "ok",
                        "국내 정규장 중에는 수신 안 함", "stockdash doctor"))
    return out


def _daily(conn, today: date, want: date | None, before: date | None) -> list[dict]:
    def upto(name, used, sql, need, fix, text=""):
        last = _one(conn, sql)
        return _row(name, used, last, "none" if last is None else "late" if need is None or last < need else "ok", text, fix)

    until = _one(conn, "SELECT max(trade_date) FROM trading_calendar")
    return [
        upto("공식 시세", "수정주가, 예측 모델 학습, 성과 집계", "SELECT max(trade_date) FROM price_raw WHERE source = 'DATA_GO_KR'", before,
             "stockdash official"),
        upto("당일 시세", "다음 날 예측, 차트의 마지막 날", "SELECT max(trade_date) FROM price_raw", want, "stockdash evening"),
        upto("코스피 지수", "시장 흐름, 수익률 비교", "SELECT max(trade_date) FROM index_raw", want, "stockdash evening"),
        upto("시장 요약", "20일 평균 위 종목의 비율", "SELECT max(trade_date) FROM breadth_daily", want, "stockdash evening"),
        upto("업종 지수", "변동 요인 분해", "SELECT max(trade_date) FROM sector_daily", want, "stockdash moves"),
        upto("종목 목록", "종목 검색, 거래정지·관리종목 확인", "SELECT max(as_of) FROM security_master", want, "stockdash prep"),
        upto("공시", "종목별 공시", "SELECT max(run_date) FROM job_run WHERE job = 'disclosures' AND status = 'OK'", want,
             "stockdash prep", "공시가 없는 날도 확인일에 포함"),
        _row("거래일 달력", "휴장일, 예측 날짜", until, "none" if until is None else "late" if until < today + timedelta(days=7) else "ok",
             "확정된 마지막 날짜" if until else "", "stockdash morning")]


def _made(conn, now: datetime, before: date | None) -> list[dict]:
    run = forecast_view.latest(conn)
    watched = _one(conn, "SELECT max(as_of) FROM factor_watch")
    made = _one(conn, "SELECT max(as_of) FROM screen_set")
    seen = _one(conn, "SELECT max(as_of) FROM surge_scan")
    asked = _one(conn, "SELECT max(run_date) FROM job_run WHERE job = 'fin' AND status = 'OK'")
    note = conn.execute("SELECT day, version, at FROM brief ORDER BY day DESC, version DESC LIMIT 1").fetchone()
    return [
        _row("5거래일 예측", "예측 범위와 수익 확률", run["saved_at"] if run else None,
             "none" if not run else "ok" if forecast_view.is_current(conn, run, now) else "late",
             f"{run['trade_date']:%-m월 %-d일} 예측" if run else "모델 검증 통과 후 매일 저장",
             "stockdash predict" if run else None),
        _row("아침 요약", "내 자산", note["at"] if note else None,
             "none" if not note else "late" if brief.view(conn, now)["late"] or before and note["day"] < before else "ok",
             f"{note['version']}차 갱신" if note and note["version"] > 1 else "", "stockdash brief"),
        _row("영향 요인 점검", "변동 요인 분해, 예측 근거의 상태", watched,
             "none" if not watched else "ok" if before and watched >= before else "late", "", "stockdash factors"),
        _row("조건 검색 자료", "종목 검색 조건, 과거 성적", made, "none" if not made else "ok" if before and made >= before else "late", "", "stockdash screen"),
        _row("급등 관찰 후보", "급등 관찰, 모의 매매", seen, "none" if not seen else "ok" if before and seen >= before else "late", "", "stockdash surge"),
        # 보고서는 석 달에 한 번 몰려 나온다. 받은 날이 아니라 확인한 날을 본다
        _row("재무 자료", "실적·재무 조건", asked, "none" if not asked else "ok" if before and asked >= before else "late", "새 보고서가 없는 날도 확인일에 포함" if asked else "",
             "stockdash screen")]


def _collected(conn, today: date) -> list[dict]:
    from .collect import missing  # 수집 코드라 이 화면에서만 부른다
    out = []
    for name, r in missing(conn, today).items():
        n = len(r["missing"])
        out.append(_row(name, "", r["last"], "none" if r["last"] is None else "late" if n else "ok",
                        f"{r['count']}거래일 중 {n}일 누락" if r["last"] and n else "", "stockdash collect"))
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
        _row("증권사 앱 평가액", "잔고 계산의 정확성", app["at"] if app else None, "none" if not app else "bad" if gap else "ok",
             f"{abs(gap):,.0f}원 차이" if gap else "일치" if app else "장 마감 후 앱 금액 입력 필요",
             "stockdash check-app 금액"),
        _row("종가 비교", "증권사 시세와 공식 시세의 일치 여부", same["run_date"] if same else None,
             "none" if not same else "ok" if same["status"] == "OK" else "bad",
             "" if not same else f"{same['detail']['both']:,}종목 일치" if same["status"] == "OK" else same["detail"]["error"][:160],
             "stockdash verify"),
        _row("예측 재계산", "저장한 예측과 확정 시세 기준 재계산의 일치 여부", again["trade_date"] if again else None,
             "none" if not again else "ok" if again["ok"] else "bad", "일치" if again and again["ok"] else "불일치" if again else "")]
