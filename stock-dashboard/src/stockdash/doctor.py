"""0단계 점검. 출처마다 실제로 한 번씩 불러 보고 받은 응답을 증거로 저장한다."""

import json
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import account, cal, feeds, fin, us
from .config import DATA_GO_PRICE_URLS, KST, ConfigError, load_hours, redact
from .dart import Dart
from .data_go import DataGo
from .http import ApiError, NotReady
from .kis import SCHEDULES, Kis, foreign_symbols


def _latest_weekday(day: date) -> date:
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def run(settings, conn, today: date, http_kw: dict | None = None, out=print) -> bool:
    kw = http_kw or {}
    folder = settings.state_dir / "samples" / today.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    recent = _latest_weekday(today - timedelta(days=4))  # 연휴가 아니면 공식 시세가 올라와 있는 날
    failed = []

    def check(name: str, work, note: str = ""):
        try:
            sample = work()
        except (ApiError, ConfigError, NotReady, cal.CalendarGap, KeyError, RuntimeError) as e:
            text = redact(f"{type(e).__name__}: {e}", settings.secrets)
            out(f"✗ {name}: {text}" + (f"\n    → {note}" if note else ""))
            failed.append(name)
            return None
        text = json.dumps(sample, ensure_ascii=False, indent=1, default=str)
        path = Path(folder) / f"{name.replace(' ', '_')}.json"
        path.write_text(redact(text, settings.secrets), encoding="utf-8")
        out(f"✓ {name}")
        return sample

    check("DB", lambda: conn.execute("SELECT count(*) AS price_rows FROM price_raw").fetchone(),
          "`stockdash init-db`를 먼저 실행하세요")
    check("개장 시각 설정", lambda: load_hours(settings.hours_file))

    def data_go():
        errors = []
        order = [settings.data_go_version, *(v for v in DATA_GO_PRICE_URLS if v != settings.data_go_version)]
        for v in order:
            try:
                rows = DataGo(replace(settings, data_go_version=v), **kw).prices(recent)
            except ApiError as e:
                errors.append(f"{v}: {e}")
                continue
            if v != settings.data_go_version:
                out(f"  ! 키가 {v} 주소에서만 됩니다. DATA_GO_KR_VERSION={v}로 바꾸세요")
            return {"version": v, "rows": len(rows), "first": rows[0]}
        raise ApiError("DATA_GO_KR", " / ".join(errors))

    check("공공데이터 주식시세", data_go, "포털에서 '금융위원회_주식시세정보' 활용신청이 승인됐는지 확인하세요")
    check("OpenDART 공시", lambda: Dart(settings, **kw).disclosures(recent, recent)[:3])
    check("OpenDART 재무 자료", lambda: fin.probe(Dart(settings, **kw), today.year - 2),
          "응답의 모양이 우리가 아는 것과 다릅니다. 저장한 재무 자료는 없습니다")

    try:
        kis = Kis(settings, **kw)
    except ConfigError as e:
        out(f"✗ 한국투자증권: {e}")
        failed.append("한국투자증권")
    else:
        if check("한투 토큰", lambda: {"issued": bool(kis.token())}, "앱키와 KIS_ENV(real/demo)가 맞는지 확인하세요"):
            check("한투 종목 일봉", lambda: _some(kis.daily_bars("005930", recent - timedelta(days=10), today)))
            check("한투 지수 일봉", lambda: _some(kis.index_bars("KOSPI", recent - timedelta(days=10), today)))
            check("한투 휴장일", lambda: {str(k): v for k, v in kis.holidays(today).items()},
                  "모의투자 앱키로는 안 될 수 있습니다. 수집에는 실전 앱키를 쓰세요")
            for kind in SCHEDULES:
                check(f"한투 예탁원 {kind}",
                      lambda kind=kind: kis.schedules(kind, today - timedelta(days=60), today)[:3])
            check("한투 현재가", lambda: _some(kis.quotes(["005930", "000660"])))
            if settings.kis_account:
                check("한투 잔고", lambda: _balance(kis.balance()), "KIS_ACCOUNT가 이 앱키의 계좌인지 확인하세요")
            else:
                out("· 한투 잔고: KIS_ACCOUNT가 없어 건너뜁니다")
        if settings.kis_us_account:
            check("한투 미국 주식", lambda: _us(Kis(settings.for_us(), **kw)),
                  "KIS_US_ACCOUNT가 이 앱키의 계좌인지, 해외주식 거래를 신청했는지 확인하세요")
            check("한투 미국 일봉", lambda: _us_bars(Kis(settings.for_us(), **kw)))
        else:
            out("· 한투 미국 주식: KIS_US_ACCOUNT가 없어 건너뜁니다")
        check("한투 종목 파일", lambda: kis.master("KOSPI")[:3] + kis.master("KOSDAQ")[:3])
        for kind, f in feeds.FLOWS.items():
            check(f"한투 {f.name}", lambda kind=kind: _flow(kis, kind, today))
        check("한투 추정 실적", lambda: _some([e] if (e := feeds.estimate(kis, "005930")) else []))
        check("한투 ETF 유통 주수", lambda: feeds.etf(kis, "069500"))
        check("한투 뉴스 제목", lambda: _news(kis))
        check("한투 예탁금", lambda: _some(feeds.market_funds(kis, today - timedelta(days=21), today)))
        check("한투 국내 금리", lambda: _some(feeds.korea_rates(kis)))
        for s in feeds.load_series():
            if s.source == "kis" and not check(f"한투 {s.name}", lambda s=s: _some(
                    feeds.overseas_daily(kis, s, today - timedelta(days=14), today))):
                _candidates(kis, settings, s, today, kw, out)
        # 장중에 1분마다 쓰는 값. 칸 이름을 공식 문서로 확인하지 못해 여기서 처음 확인한다
        for market in ("KOSPI", "KOSDAQ"):
            check(f"한투 업종 지수 {market}", lambda market=market: _sectors(kis, conn, market))
        for s in feeds.load_series():
            if s.id in ("USDKRW", "USDJPY"):
                check(f"한투 지금 {s.name}", lambda s=s: {"now": feeds.fx_now(kis, s)})
        check("한투 지난 분봉", lambda: _minutes(kis, conn, recent))
        check("한투 업종 일봉", lambda: _some(kis.index_bars("0013", recent - timedelta(days=10), today)))
    us_rates = [s for s in feeds.load_series() if s.source == "treasury"]
    check("미국 재무부 금리", lambda: _some(feeds.Treasury(**kw).rates(us_rates, f"{recent:%Y%m}")))
    out(f"\n받은 응답: {folder}")
    out("모두 됩니다." if not failed else f"안 되는 것 {len(failed)}개: {', '.join(failed)}")
    return not failed


def _balance(raw: dict) -> dict:
    """금액은 파일에 남기지 않는다. 개수와 합계가 맞는지만 적는다."""
    a = account.parse(raw)
    return {"holdings": len(a["holdings"]), "pages": raw["pages"], "fields": sorted(raw["summary"]),
            "diff": {c["item"]: c["diff"] for c in account.check(a)}}


def _us(kis: Kis) -> dict:
    """종목과 금액은 남기지 않는다. 계좌 종류마다 몇 종목이 왔는지, 소수점 수량이 왔는지만 적는다."""
    raw = {k: kis.us_balance(code) for k, code in us.KINDS.items()}
    rows = us.parse(raw)["rows"]
    return {"holdings": {k: sum(r["kind"] == k for r in rows) for k in raw},
            "fractional": sum(r["qty"] % 1 > 0 for r in rows), "won_cost": all(r["cost_krw"] for r in rows),
            "fields": sorted({f for items in raw.values() for r in items for f in r})}


def _us_bars(kis: Kis) -> dict:
    """내 종목 대신 누구나 아는 종목으로 본다. 날수와 앞뒤 하루만 적는다."""
    market, rows = kis.us_bars("AAPL")
    return {"market": market, "days": len(rows), "first": rows[0], "last": rows[-1]}


def _flow(kis: Kis, kind: str, today: date) -> dict:
    """한 번에 며칠이 오는지와 마지막 날짜. 되받기에 걸리는 시간과 늦게 올라오는 정도를 알 수 있다."""
    rows = _some_all(feeds.flow(kis, kind, "005930", today))
    return {"days": len(rows), "last": rows[0], "first": rows[-1]}


def _sectors(kis: Kis, conn, market: str) -> dict:
    """종목 파일의 업종 코드와 업종 지수의 코드가 같은지 함께 본다."""
    got = feeds.sectors(kis, market)
    want = {r["sector"] for r in conn.execute("SELECT DISTINCT sector FROM security_master WHERE market = %s AND sector IS NOT NULL", (market,))}
    if want and len(want & got.keys()) < len(want) / 2:
        raise ApiError("CODES", f"종목 파일의 업종 코드 {len(want)}개 중 {len(want & got.keys())}개만 업종 지수에 있습니다")
    return {"indexes": len(got), "missing": sorted(want - got.keys()), "values": got}


def _minutes(kis: Kis, conn, day: date) -> dict:
    row = conn.execute("SELECT close_at FROM trading_calendar WHERE trade_date = %s AND is_open", (day,)).fetchone()
    bars = feeds.minute_bars(kis, "005930", day, row["close_at"] if row else datetime.combine(day, time(15, 30), KST))
    if len(bars) < 30:
        raise ApiError("EMPTY", f"{day}의 분봉이 {len(bars)}개뿐입니다")
    return {"count": len(bars), "first": min(bars), "last": max(bars)}


def _news(kis: Kis) -> dict:
    rows = _some_all(feeds.news(kis))
    older = feeds.news(kis, rows[-1]["at"])
    return {"rows": len(rows), "last": rows[0], "first": rows[-1], "next_page_first": older[-1] if older else None}


def _candidates(kis: Kis, settings, s: feeds.Series, today: date, kw: dict, out) -> None:
    if k := feeds.other_kinds(kis, s, today):
        out(f"    심볼은 맞고 구분이 다릅니다. config/macro.toml의 {s.id}에서 kind를 {'나 '.join(k)}로 고치세요")
        return
    try:
        found = [f"{code}({name})" for _, code, name in foreign_symbols(settings, **kw) if s.find and s.find in name]
    except (ApiError, KeyError, OSError) as e:
        out(f"    종목 파일도 받지 못했습니다: {type(e).__name__}")
        return
    out(f"    종목 파일에서 '{s.find}'가 들어간 심볼: {', '.join(found[:12]) or '없음'}. config/macro.toml의 {s.id}를 고치세요")


def _some_all(rows: list) -> list:
    _some(rows)
    return rows


def _some(rows: list) -> list:
    if not rows:
        raise ApiError("EMPTY", "응답은 왔지만 자료가 비었습니다")
    return rows[:3]
