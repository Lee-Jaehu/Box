"""명령줄. `stockdash --help`"""

import argparse
import os
import re
import sys
from datetime import date

import psycopg

from . import account, actions, brief, cal, collect, db, demo, doctor, feeds, universe
from .config import KST, ConfigError, load_settings, setup_logging
from .http import LimitReached
from .jobs import FIRST_DAY, Collector, compare_closes
from .watch import Watcher

DAILY = {"morning": "06:30 토큰과 달력", "prep": "07:30 거래 제한과 공시",
         "official": "13:30 어제 공식 시세", "evening": "20:30 당일 시세와 공시"}
FORECAST = {"predict": "21:00 내일 예측 저장", "lock": "07:50 예측 잠그고 해시를 메일로",
            "score": "13:50 어제 예측 다시 계산, 5거래일 지난 예측 채점"}
COLLECT = {"collect": "21:10 분석엔진 자료 쌓기: 수급, 추정 실적, ETF 주수, 환율·금리",
           "news": "매시간 뉴스와 공시 제목"}
FACTORS = {"exam": "이번 달 시험을 지금 한다. 이미 했으면 --again", "daily": "매일 점검만", "list": "확인, 새로 찾음, 약해짐, 제안 (--all이면 근거가 부족한 가설까지)", "show": "하나 자세히",
           "add": "새 가설 등록: 종류 요소 대상 기간 [--when 조건] [--sign +|-] --why 까닭", "approve": "AI의 제안을 받아들인다", "reject": "쓰지 않기로 한다 (--why)"}
# 묶음마다 성공해야 하는 작업. 휴장일에도 도는 것과 거래일에만 도는 것을 나눈다
EXPECTED = ["token", "calendar", "overseas", "brief", "master", "disclosures", "prices_evening", "index", "corp_actions", "breadth", "lock",
            "recheck", "score", "predict", "factor_watch", "macro", "etf", "estimate", *(f"flow_{k}" for k in feeds.FLOWS), "news",
            "sector_daily", "day_path", "move_shape", "fin", "screen", "surge", "spot", "spot_score"]
SURGE = {"register": "급등·급락 모델의 실험 네 개를 등록한다. 결과를 보기 전에 한 번", "run": "등록한 실험을 실행한다. 한 번뿐이다",
         "study": "급등 사례를 거꾸로 살펴 급등 전의 특징을 찾는다. 다음은 120거래일 뒤", "show": "마지막 후보, 연구, 실험의 결과"}
SPOT = {"past": "지난 거래일의 분봉을 받아 장중과 똑같이 돌려 본다. 하루에 종목마다 4번을 부르므로 장이 끝난 뒤에만", "show": "오늘 감지한 종목과 조건마다의 성적"}
PAPER = {"guard": "감시 프로그램: 계좌와 기록을 맞춰 보고 멈추고 푼다. 이것이 꺼져 있으면 주문이 나가지 않는다 (계속 켜 둔다)",
         "check": "주문 없이 접속만 확인한다", "drill": "고장 훈련 열여덟 가지. 모두 통과해야 시작할 수 있고, 주문이나 감시 코드가 바뀌면 다시 한다", "start": "전략을 정해 시작한다. 전략을 빼면 고를 수 있는 것을 보인다",
         "end": "매수를 멈추고 다음 매도 시각에 모두 판 뒤 끝낸다. --now면 팔지 않고 바로 끝낸다", "halt": "긴급 정지. 새 주문을 막고 미체결 주문을 모두 취소한다",
         "release": "정지를 푼다. --why에 사유를 5자 이상 적는다", "show": "상태, 오늘의 계획, 심사 조건"}
SIM = {"ready": "실제 자료로 검증 실험을 돌려도 되는지 확인하고 모자란 것을 알려 준다 (종류를 적지 않으면 대규모 검증)",
       "run": "실험을 하나 돌린다. 종류: 기준 실험, 대규모 검증, 모델 비교, 급등·급락 전조, 변수 제거, 매매 전략, 전체", "list": "실험 목록과 진행", "show": "결과 읽기 (번호)",
       "cancel": "기다리거나 도는 실험을 멈춘다 (번호)", "repeat": "끝난 실험을 다시 계산해 결과가 똑같은지 본다 (번호)", "confirm": "신호 후보를 그 실험이 보지 못한 새 자료로 한 번 확인한다 (번호)", "explain": "급락으로 끝난 예측을 AI가 분석한다. 실험마다 한 번 (번호)",
       "adopt": "AI가 제안한 가설을 채택한다 (가설 번호)", "reject": "가설을 기각한다 (가설 번호)", "retest": "채택한 가설을 새 자료로 한 번 시험한다 (번호)"}
AI = {"limit": "한도를 바꾼다. 예: limit --month 10 --day 2, limit '변동 원인' --month 5", "forget": "저장한 답을 다시 쓰지 않게 한다 (실행 번호)"}
FLOWS = {"입금": "DEPOSIT", "출금": "WITHDRAW", "배당": "DIVIDEND", "이자": "INTEREST"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="stockdash", description="국내 주식 대시보드")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="표 만들기. 새 버전에서 다시 실행하면 새 표만 더한다")
    sub.add_parser("doctor", help="키와 접속을 하나씩 실제로 확인")
    b = sub.add_parser("backfill", help="과거 자료 받기. 끊기면 다시 실행해 이어 간다")
    b.add_argument("--from", dest="start", type=date.fromisoformat, default=FIRST_DAY)
    b.add_argument("--max-calls", type=int, default=9000, help="오늘 쓸 공공데이터 호출 수")
    for name, text in {**DAILY, **FORECAST, **COLLECT}.items():
        sub.add_parser(name, help=text)
    m = sub.add_parser("brief", help="06:40 아침 요약. 08:20에는 달라진 것이 있을 때만 새 판을 만든다")
    m.add_argument("--again", action="store_true", help="달라진 것이 없어도 새 판을 만든다")
    m.add_argument("--show", action="store_true", help="만들지 않고 오늘 요약을 읽는다")
    x = sub.add_parser("factors", help="22:20 영향 요소 검증: 달마다 시험하고 매일 점검한다", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="\n".join(f"{k:8} {v}" for k, v in FACTORS.items()))
    x.add_argument("step", choices=[*FACTORS], nargs="?")
    x.add_argument("what", nargs="*", help="show·approve·reject: 가설 번호. add: 종류 요소 대상 기간")
    x.add_argument("--when", help="시장 상황 코드. 예: KRW_WEAK")
    x.add_argument("--sign", choices=["+", "-"], help="시험 전에 정하는 방향")
    x.add_argument("--why", default="", help="왜 그럴 것 같은지, 또는 쓰지 않는 까닭")
    x.add_argument("--again", action="store_true", help="이번 달 시험을 한 번 더 한다")
    x.add_argument("--all", action="store_true", help="기준을 넘지 못한 가설까지")
    g = sub.add_parser("moves", help="22:05 움직임을 나눌 준비: 업종 지수 종가, 하루의 길. 처음에는 60거래일을 받아 10분 넘게 걸린다")
    g.add_argument("--threshold", type=float, help="이유를 찾기 시작하는 문턱(평소의 몇 배)을 바꾼다. 처음 값은 3.5")
    e = sub.add_parser("screen", help="22:40 조건 검색 자료: 새로 나온 재무 자료를 받고, 저장한 조건에 오늘 걸린 종목을 적는다")
    e.add_argument("--again", action="store_true", help="오늘 만든 것이 있어도 다시 만든다")
    z = sub.add_parser("scenario", help="경제 시나리오: 환율·유가·금리가 함께 움직였을 때 내 종목의 과거 반응. 적지 않으면 고를 수 있는 요소를 보인다")
    z.add_argument("moves", nargs="*", help="요소=크기. 비율은 %%, 금리는 %%p. 예: USDKRW=3 WTI=10 US10Y=0.3")
    z.add_argument("--days", type=int, default=5, choices=(1, 5, 20), help="그만큼 움직이는 데 걸린 거래일 (기본 5)")
    n = sub.add_parser("surge", help="22:50 급등 관찰: 오늘의 후보를 적고 건수를 메일로 알린다", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="\n".join(f"{k:8} {v}" for k, v in SURGE.items()))
    n.add_argument("step", choices=[*SURGE], nargs="?")
    o = sub.add_parser("spot", help="장중 감지: 1분마다 대상 종목 전체를 보고 기록만 한다 (계속 켜 둔다)", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="\n".join(f"{k:8} {v}" for k, v in SPOT.items()))
    o.add_argument("step", choices=[*SPOT], nargs="?")
    o.add_argument("--days", type=int, default=20, help="past에서 되돌릴 거래일. 최근 것부터 하고, 끊기면 다시 실행해 이어 간다")
    t = sub.add_parser("paper", help="모의투자 자동매매: 정한 시각에 모의 계좌로 사고판다 (계속 켜 둔다)", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="\n".join(f"{k:8} {v}" for k, v in PAPER.items()))
    t.add_argument("step", choices=[*PAPER], nargs="?")
    t.add_argument("what", nargs="?", help="start: 전략. 예: surge:volume")
    t.add_argument("--why", default="", help="release: 해제 사유")
    t.add_argument("--now", action="store_true", help="end: 보유 종목을 팔지 않고 바로 끝낸다. 남은 종목은 성적에서 뺀다")
    t.add_argument("--adopt", action="store_true", help="release: 다른 수량을 모의 계좌에 맞춘다 (무상증자와 분할)")
    q = sub.add_parser("sim", help="시뮬레이션 실험실: 과거 시점으로 돌아가 예측하고 채점한다. 요청을 기다린다 (계속 켜 둔다)", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="\n".join(f"{k:8} {v}" for k, v in SIM.items()))
    q.add_argument("step", choices=[*SIM], nargs="?")
    q.add_argument("what", nargs="?", help="ready와 run: 실험 종류, adopt와 reject: 가설 번호, 나머지: 실험 번호")
    q.add_argument("--set", action="append", metavar="이름=값", help="ready와 run: 설정을 바꾼다. 예: --set stocks=100 --set horizons=1,5,20 --set trading=on")
    y = sub.add_parser("why", help="크게 움직인 이유 찾기 (계속 켜 둔다)")
    y.add_argument("--once", action="store_true", help="남은 것만 하고 끝낸다")
    i = sub.add_parser("ai", help="AI 사용 현황: 이번 달 비용, 기능별 호출과 재사용", formatter_class=argparse.RawDescriptionHelpFormatter, epilog="\n".join(f"{k:8} {v}" for k, v in AI.items()))
    i.add_argument("step", choices=[*AI], nargs="?")
    i.add_argument("what", nargs="?", help="limit: 기능 이름(적지 않으면 전체), forget: 실행 번호")
    i.add_argument("--day", type=float, help="limit: 하루 한도(달러)")
    i.add_argument("--month", type=float, help="limit: 한 달 한도(달러)")
    sub.add_parser("status", help="오늘 작업과 남은 문제")
    h = sub.add_parser("history", help="자료마다 되받을 수 있는 첫날을 물어보고 실험을 몇 개 할지 정한다")
    h.add_argument("--fill", action="store_true", help="2020년부터의 수급과 환율·금리, 2018년 사업보고서부터의 재무 자료를 받는다. 끊기면 다시 실행해 이어 간다")
    v = sub.add_parser("verify", help="단계를 끝내도 되는지 확인")
    v.add_argument("what", choices=["prices", "collect", "brief", "moves", "screen", "surge", "spot", "paper"], nargs="?", default="prices",
                   help="prices: 1단계 (기본), collect: 분석엔진 A단계, brief: 아침 요약 20거래일, moves: 변동 원인 20거래일, "
                        "screen: 조건 검색 20거래일, surge: 급등 관찰 20거래일, spot: 장중 감지 20거래일, "
                        "paper: 모의투자 20거래일")
    v.add_argument("--days", type=int, help="기본 10거래일. brief, moves, screen, surge, spot, paper는 20거래일")
    u = sub.add_parser("universe", help="예측 대상 종목")
    u.add_argument("day", type=date.fromisoformat, nargs="?", help="이 날까지의 자료로 고른다 (기본: 마지막 자료)")
    a = sub.add_parser("corp-action", help="권리 변동을 사람이 확인")
    a.add_argument("symbol")
    a.add_argument("day", type=date.fromisoformat)
    a.add_argument("decision", choices=["confirm", "reject"])
    a.add_argument("--note", required=True, help="확인한 근거 (예: 공시 접수번호)")
    w = sub.add_parser("web", help="화면 켜기")
    w.add_argument("--port", type=int, default=8000)
    j = sub.add_parser("login", help="휴대폰 로그인: 등록 코드 만들기(code), 등록한 기기(list), 지우기(remove 번호)")
    j.add_argument("step", choices=["code", "list", "remove"])
    j.add_argument("number", type=int, nargs="?")
    sub.add_parser("push", help="휴대폰 알림 보내기 (계속 켜 둔다)")
    sub.add_parser("watch", help="장중 잔고와 현재가 받기 (계속 켜 둔다)")
    sub.add_parser("demo", help="빈 DB를 예시 자료로 채워 화면을 먼저 본다")
    f = sub.add_parser("cash-flow", help="입출금과 배당 적기. 수익률에서 뺀다")
    f.add_argument("day", type=date.fromisoformat)
    f.add_argument("kind", choices=[*FLOWS])
    f.add_argument("amount", type=int, help="원. 출금도 양수로")
    f.add_argument("--note", default="")
    k = sub.add_parser("check-app", help="증권사 앱의 총평가금액과 1원까지 같은지 확인")
    k.add_argument("total", type=lambda t: int(t.replace(",", "")), help="앱에 보이는 총평가금액")
    t = sub.add_parser("trials", help="예측 모델 실험: 점검(check) → 등록(register) → 실행(run) → 결과(show)")
    t.add_argument("step", choices=["check", "register", "run", "show"])
    t.add_argument("--keep-rule", default="", help="확률 50%% 이상 종목이 많이 나와도 지금 매매 규칙을 쓰는 이유")
    r = sub.add_parser("train", help="합격한 방법으로 쓸 모델 학습. 1월과 7월 첫 거래일 전에 한 번")
    r.add_argument("half", nargs="?", help="예: 2027H1 (기본: 이번 반기, 6월과 12월에는 다음 반기)")
    args = p.parse_args(argv)
    if args.cmd == "sim":                # 학습 도구 여럿이 코어를 두고 다투면 몇십 배 느려진다. 도구를 불러오기 전에 정해야 한다
        os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")

    try:
        settings = load_settings()
        setup_logging(settings)
        with db.connect(settings.dsn) as conn:
            return 0 if _run(args, settings, conn) else 1
    except LimitReached as e:
        print(f"{e}. 내일 다시 실행하면 이어서 받습니다", file=sys.stderr)
        return 1
    except psycopg.errors.UndefinedTable:
        print("표가 없습니다. `stockdash init-db`를 먼저 실행하세요", file=sys.stderr)
        return 2
    except psycopg.OperationalError:
        print("DB에 연결하지 못했습니다. DATABASE_URL과 PostgreSQL이 켜져 있는지 확인하세요", file=sys.stderr)
        return 2
    except (ConfigError, cal.CalendarGap, RuntimeError, ValueError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2


def _run(args, settings, conn) -> bool:
    if args.cmd == "init-db":
        done = db.init_schema(conn)
        print(f"표를 만들었습니다 ({', '.join(done)})" if done else "이미 최신입니다")
        return True
    if args.cmd == "web":
        return serve(settings, conn, args.port)
    if args.cmd == "demo":
        demo.fill(conn, settings)
        print("예시 자료를 넣었습니다. `stockdash web`으로 화면을 켜세요")
        return True
    if args.cmd == "login":
        from . import login
        return login.main(conn, args.step, args.number)
    if args.cmd == "push":
        from . import push
        push.Sender(conn, settings.state_dir).run()
    demo.check(conn)
    c = Collector(conn, settings)
    if args.cmd == "watch":
        Watcher(c).run()
    if args.cmd == "cash-flow":
        account.add_flow(conn, args.day, FLOWS[args.kind], args.amount, args.note)
        print(f"{args.day} {args.kind} {args.amount:,}원을 적었습니다")
        return True
    if args.cmd == "check-app":
        return check_app(conn, args.total)
    if args.cmd == "doctor":
        return doctor.run(settings, conn, c.today)
    if args.cmd in DAILY:
        return getattr(c, args.cmd)()
    if args.cmd in FORECAST:
        from .model import observe
        return getattr(observe, args.cmd)(c)
    if args.cmd == "brief":
        ok = args.show or brief.run(c, args.again)
        return brief.show(conn, c.today) and ok if args.show or cal.get(conn, c.today)["is_open"] else ok
    if args.cmd == "factors":
        from .brain import report
        return report.main(c, args)
    if args.cmd == "collect":
        return collect.collect(c)
    if args.cmd == "news":
        return collect.collect_news(c)
    if args.cmd == "history":
        return collect.fill(c) if args.fill else collect.history(c)
    if args.cmd == "backfill":
        return c.backfill(args.start, args.max_calls)
    if args.cmd == "moves":
        from .brain import split
        if args.threshold is None:
            return split.nightly(c)
        if not 2 <= args.threshold <= 10:
            raise ValueError("문턱은 2배부터 10배까지 정할 수 있습니다")
        conn.execute("INSERT INTO app_meta VALUES ('move_threshold', %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (str(args.threshold),))
        print(f"평소의 {args.threshold:g}배를 넘으면 이유를 찾습니다")
        return True
    if args.cmd == "screen":
        from .screen import nightly
        return nightly.run(c, args.again)
    if args.cmd == "scenario":
        from .brain import scenario
        from .screen.store import Shelf
        return scenario.told(conn, Shelf(), args.moves, args.days)
    if args.cmd == "surge":
        from .surge import report
        return report.main(c, args.step)
    if args.cmd == "spot":
        from .surge import spotter
        if args.step == "past":
            return spotter.past(c, args.days)
        if args.step == "show":
            spotter.show(conn)
            return True
        spotter.Spotter(c).run()
    if args.cmd == "paper":
        from .trade import report
        return report.main(c, args)
    if args.cmd == "sim":
        from .simulation import report
        return report.main(c, args)
    if args.cmd == "why":
        from .brain import why
        return why.run(c, once=args.once)
    if args.cmd == "ai":
        from .brain import usage
        return usage.main(conn, c.now(), args)
    if args.cmd == "status":
        return status(conn, c.today)
    if args.cmd == "verify":
        if args.what == "brief":
            return brief.verify(conn, c.now(), args.days or 20)
        if args.what == "moves":
            from .brain import split
            return split.verify(conn, args.days or 20)
        if args.what == "screen":
            from .screen import nightly
            return nightly.verify(conn, c.today, args.days or 20)
        if args.what == "surge":
            from .surge import report
            return report.verify(conn, c.today, args.days or 20)
        if args.what == "spot":
            from .surge import spotter
            return spotter.verify(conn, c.now(), args.days or 20)
        if args.what == "paper":
            from .trade import report
            return report.verify(conn, c.now(), args.days or 20)
        return collect.verify(conn, c.today, args.days or 10) if args.what == "collect" else verify(conn, args.days or 10)
    if args.cmd == "universe":
        return show_universe(conn, args.day)
    if args.cmd == "trials":
        return run_trials(conn, settings, args)
    if args.cmd == "train":
        return run_train(conn, settings, args.half or "", c.today)
    actions.decide(conn, args.symbol, args.day, "CONFIRMED" if args.decision == "confirm" else "REJECTED", args.note)
    print(f"{args.symbol} {args.day}: {args.decision}")
    return True


def run_trials(conn, settings, args) -> bool:
    from .model import panel, report, trials  # 학습 도구는 여기서만 불러온다
    if args.step == "check":
        last = conn.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"]
        if last is None:
            raise RuntimeError("시세가 없습니다. `stockdash backfill`을 먼저 실행하세요")
        d = trials.Data(panel.load(conn, last))
        for note in d.p.warnings:
            print(f"참고: {note}")
        return report.show_checks(trials.precheck(conn, d))
    if args.step == "register":
        numbers = trials.register(conn, args.keep_rule)
        print(f"실험 {len(numbers)}개를 등록했습니다 ({', '.join(map(str, numbers))}번)")
        return True
    if args.step == "run":
        trials.run_all(conn, settings.state_dir / "trials")
    return report.show_trials(conn)


def run_train(conn, settings, half: str, today: date) -> bool:
    from .model import report, train
    if half and not re.fullmatch(r"20\d\dH[12]", half):
        raise ValueError("반기는 2027H1처럼 적습니다")
    return report.show_train(train.run(conn, half or train.next_half(today), settings.state_dir / "models"))


def serve(settings, conn, port: int) -> bool:
    """이 컴퓨터에서만 열리는 화면. 밖에서는 VPN의 주소 전달을 거쳐 본다."""
    import uvicorn

    from .api import DIST, create_app
    db.demo_now(conn)  # 표가 없으면 켜기 전에 알려준다
    conn.close()
    if not (DIST / "index.html").is_file():
        print("화면을 먼저 만드세요: cd web && npm ci && npm run build", file=sys.stderr)
        return False
    print(f"http://127.0.0.1:{port} 에서 볼 수 있습니다. 끄려면 Ctrl+C")
    uvicorn.run(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    return True


def check_app(conn, total: int) -> bool:
    """2단계가 끝났다는 증거. 장이 끝난 뒤 앱에 보이는 금액을 넣는다."""
    now = account.load_now(conn)
    if now is None:
        raise RuntimeError("저장한 잔고가 없습니다. `stockdash watch`를 먼저 켜세요")
    mine = now["body"]["total"]
    conn.execute("INSERT INTO recon_result (item, mine, broker) VALUES ('증권사 앱 총평가금액', %s, %s)", (mine, total))
    print(f"화면 {mine:,}원 ({now['at'].astimezone(KST):%m-%d %H:%M}), 앱 {total:,}원, 차이 {mine - total:+,}원")
    return mine == total


def status(conn, today: date) -> bool:
    ok = True
    for job in EXPECTED:
        r = conn.execute("SELECT status, detail, finished_at FROM job_run WHERE job = %s AND run_date = %s "
                         "ORDER BY started_at DESC LIMIT 1", (job, today)).fetchone()
        mark = "·" if r is None else "✓" if r["status"] == "OK" else "✗"
        when = f"{r['finished_at']:%H:%M}" if r and r["finished_at"] else ""
        print(f"{mark} {job:16} {when} {(r['detail'] or {}).get('error', '') if r else '아직 안 돌았습니다'}")
        ok &= r is None or r["status"] == "OK"
    last = conn.execute("SELECT source, max(trade_date) AS d, count(DISTINCT trade_date) AS n FROM price_raw "
                        "GROUP BY source ORDER BY source").fetchall()
    for r in last:
        print(f"  {r['source']:10} {r['n']}거래일, 마지막 {r['d']}")
    waiting = conn.execute("SELECT count(*) AS n FROM corp_action_now WHERE status = 'DETECTED'").fetchone()["n"]
    print(f"  확인할 권리 변동 {waiting}건")
    for w in cal.warnings(conn, today):
        print(f"! {w}")
        ok = False
    return ok


def verify(conn, days: int) -> bool:
    """1단계가 끝났다는 증거: 권리락 10건과 두 출처 종가 10거래일."""
    print(f"[1] 두 출처의 종가 (최근 {days}거래일)")
    dates = [r["trade_date"] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM price_raw WHERE source = 'KIS' AND trade_date <= "
        "(SELECT max(trade_date) FROM price_raw WHERE source = 'DATA_GO_KR') ORDER BY 1 DESC LIMIT %s", (days,))]
    good = 0
    for d in dates:
        r = compare_closes(conn, d)
        good += bool(r["both"]) and not r["diff"]
        print(f"  {d} {r['both']}종목 비교, 다른 종목 {len(r['diff'])}개 {', '.join(r['diff'][:3])}")
    print(f"  → {good}/{days}거래일 일치")
    print("\n[2] 권리 변동 (예탁원 일정으로 확인된 최근 10건)")
    acts = conn.execute("SELECT * FROM corp_action_now WHERE status = 'CONFIRMED' AND source = 'KSD' "
                        "ORDER BY ex_date DESC LIMIT 10").fetchall()
    for r in acts:
        e = r["payload"]["expected"]
        print(f"  {r['ex_date']} {r['symbol']} {r['kind']:13} 가격 {float(r['factor']):.4f} / 일정 {e:.4f}"
              f" / 차이 {abs(e / float(r['factor']) - 1):.2%}")
    print(f"  → {len(acts)}/10건")
    left = conn.execute("SELECT count(*) AS n FROM corp_action_now WHERE status = 'DETECTED'").fetchone()["n"]
    print(f"  아직 확인하지 못한 권리 변동 {left}건 (그 종목은 매수 후보에서 빠집니다)")
    done = good >= days and len(acts) >= 10
    print("\n1단계를 끝내도 됩니다." if done else "\n아직 끝나지 않았습니다.")
    return done


def show_universe(conn, day: date | None) -> bool:
    day = day or conn.execute("SELECT max(trade_date) AS d FROM price_raw").fetchone()["d"]
    if day is None:
        raise ValueError("저장한 시세가 없습니다")
    out = universe.select(conn, day)
    print(f"{day}까지의 자료: 전체 {len(out)}종목 중 대상 {out['eligible'].sum()}종목")
    print(out["reasons"].explode().value_counts().to_string())
    if out.attrs["master_as_of"] is None:
        print("이 날짜의 종목 파일이 없어 거래정지·관리종목 조건은 빼고 판정했습니다")
    return True


if __name__ == "__main__":
    sys.exit(main())
