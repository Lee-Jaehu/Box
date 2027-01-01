"""`stockdash paper` 명령. 화면의 버튼과 같은 요청 줄을 쓰므로 어느 쪽에서 해도 결과가 같다."""

import time
from datetime import datetime

from .. import cal, mail
from ..http import ApiError
from ..jobs import Collector
from . import book, drill, view
from .broker import PaperBroker, PaperReader
from .guard import SKEW, Guard
from .plan import choices
from .trader import Trader

STATE = {"OK": "정상", "BUY_HALT": "매수 정지", "FULL_HALT": "전체 정지"}
KIND = {"PRACTICE": "연습", "PAPER": "모의투자"}


def main(c: Collector, args) -> bool:
    if args.step is None:
        s = c.settings.for_paper()
        Trader(c.conn, PaperBroker(c.settings, now=c.now), now=c.now, secrets=s.secrets).run()
    if args.step == "guard":
        s = c.settings.for_paper()
        Guard(c.conn, PaperReader(c.settings, now=c.now), now=c.now, tell=lambda title, body: mail.send(c.settings, title, body), secrets=s.secrets).run()
    if args.step == "check":
        return check(c)
    if args.step == "drill":
        return run_drills(c)
    if args.step == "show":
        return show(c.conn, c.now())
    body = {"START": {"strategy": args.what}, "END": {"now": True} if args.now else {}, "RELEASE": {"adopt": True} if args.adopt else {}, "HALT": {}}[args.step.upper()]
    if args.step == "start" and not args.what:
        print("어떤 전략으로 할지 적어 주세요. 예: stockdash paper start surge:volume\n")
        for x in choices(c.conn, c.now()):
            print(f"  {x['id']:24} {x['name']}  {'관찰 조건 충족' if x['ready'] else '연습만 가능'}")
        return False
    return ask(c.conn, args.step.upper(), body, args.why)


def ask(conn, kind: str, body: dict, note: str, wait: float = 40) -> bool:
    try:
        n = view.request(conn, kind, body, note)
    except view.Refused as e:
        print(f"✗ {e}")
        return False
    end = time.monotonic() + wait
    while time.monotonic() < end:
        r = conn.execute("SELECT done_at, ok, result FROM paper_ask WHERE id = %s", (n,)).fetchone()
        if r["done_at"]:
            print(f"{'✓' if r['ok'] else '✗'} {r['result']}")
            return r["ok"]
        time.sleep(1)
    print(f"요청을 남겼지만 {'감시' if kind in Guard.ASKS else '주문'} 프로그램이 답하지 않습니다. `stockdash paper{' guard' if kind in Guard.ASKS else ''}`가 켜져 있는지 확인하세요. 10분이 지나면 정지 말고는 처리하지 않습니다")
    return False


def check(c: Collector) -> bool:
    """주문 없이 접속만 확인한다. 금액은 화면에 남기지 않는다."""
    b, ok = PaperBroker(c.settings, now=c.now), True
    day = c.today if cal.get(c.conn, c.today)["is_open"] else cal.prev_open(c.conn, c.today)
    for name, look in (("토큰", lambda: b.token() and "발급됨"), ("잔고", lambda: f"보유 {len(b.holdings()['rows'])}종목"), ("주문 내역", lambda: f"{day} {len(b.orders(day))}건"),
                       ("호가", lambda: "수신" if b.ask("005930") else ""), ("매수 가능 금액", lambda: "수신" if b.cash("005930", 50_000) >= 0 else ""),
                       ("시계", lambda: skew(b.skews))):
        try:
            print(f"✓ {name}: {look()}")
        except ApiError as e:
            ok = False
            print(f"✗ {name}: {e}")
    print("\n모의투자 서버에 접속됩니다. 주문은 보내지 않았습니다" if ok else "\n✗ 표시한 것을 먼저 해결하세요. 모의투자 앱키와 계좌는 실전과 따로 신청해야 합니다")
    return ok


def skew(seen: list[float]) -> str:
    if not seen:
        return "응답에 시각이 없어 견줄 수 없음"
    if abs(seen[-1]) > SKEW:
        raise ApiError("CLOCK", f"증권사와 {abs(seen[-1]):.1f}초 다름. 이 기계의 시각 맞추기를 켜세요")
    return f"차이 {abs(seen[-1]):.1f}초"


def run_drills(c: Collector) -> bool:
    rows = drill.run(c.conn, c.settings.dsn, c.now())
    for r in rows:
        print(f"{'✓' if r['ok'] else '✗'} {r['name']}: {r['detail']}")
    good = all(r["ok"] for r in rows)
    print("\n고장 훈련을 모두 통과했습니다" if good else "\n통과하지 못한 훈련이 있어 모의투자를 시작할 수 없습니다")
    return good


def show(conn, now: datetime) -> bool:
    s, run = book.state(conn), book.run_now(conn)
    print(f"[상태] {STATE[s['state']]}" + (f" ({', '.join(s['reasons'])})" if s["reasons"] else ""))
    off = view.silent(conn, now)
    print("[프로그램] " + ", ".join(f"{name} {'꺼짐' if name in off else '켜짐'}" for name in view.PROGRAMS.values()))
    print("[훈련] " + ", ".join(f"{d['name']} {'통과' if d['ok'] else '실패' if d['ok'] is False else '안 함'}" for d in drill.results(conn)))
    if run is None:
        print("[운용] 없음")
        return True
    print(f"[운용] {run['name']}, {KIND[run['kind']]}, {run['started_on']}부터" + (", 종료 중" if run["closing_at"] else ""))
    p = view.page(conn, now)
    if p["day"]:
        print(f"\n[계획 {p['day']['day']}]" + (f" 매수 없음: {p['day']['no_buy']}" if p["day"]["no_buy"] else ""))
        for r in p["plan"]:
            o = r["orders"][-1] if r["orders"] else None
            print(f"  {'매수' if r['side'] == 'BUY' else '매도'} {r['symbol']} {r['name']}  " + (f"{o['status']} {o['filled']}/{o['qty']}주" if o else r["result"] or "주문 전"))
    print(f"\n[보유] {len(p['held'])}종목, [끝난 매매] {p['trades']['n']}건, [대조] {p['recon']['n']}번 가운데 {p['recon']['bad']}번 불일치")
    for k in p["checks"]["rows"]:
        print(f"  {'✓' if k['ok'] else '✗'} {k['id']}: {k['value']} / {k['need']}")
    return True


def verify(conn, now: datetime, days: int = 20, out=print) -> bool:
    """빠짐없이 돌았는지. 운용한 거래일마다 계획과 마지막 대조가 있고, 체결 합계와 주문, 보유 수량이 서로 맞아야 한다."""
    runs = conn.execute("SELECT * FROM paper_run ORDER BY id").fetchall()
    want, have = set(), {r["day"]: r for r in conn.execute("SELECT day, bool_and(done_at IS NOT NULL) AS done FROM paper_day GROUP BY day")}
    for r in runs:
        last = (r["ended_at"] or now).date()
        want |= {d for d in cal.open_days(conn, r["started_on"], last) if d > r["started_on"] and (d < last or r["ended_at"] is None and now > cal.get(conn, d)["close_at"] + 2 * view.ALIVE * 10)}
    ended = sorted(want)[-days:]
    miss = [d for d in ended if d not in have or not have[d]["done"]]
    wrong = [r["id"] for r in conn.execute("SELECT o.id FROM paper_order o LEFT JOIN paper_fill f ON f.order_id = o.id GROUP BY o.id HAVING o.filled <> coalesce(sum(f.qty), 0)")]
    lost = conn.execute("SELECT count(*) AS n FROM paper_order WHERE status IN ('UNKNOWN', 'NEEDS_USER')").fetchone()["n"]
    bad = conn.execute("SELECT count(*) AS n FROM paper_recon WHERE NOT ok").fetchone()["n"]
    lines = [(len(ended) >= days and not miss, f"최근 {len(ended)}거래일 가운데 끝까지 돌지 않은 날 {len(miss)}일" + (f": {', '.join(map(str, miss[:5]))}" if miss else "")),
             (not wrong, f"체결 합계가 주문과 다른 것 {len(wrong)}건"), (not lost, f"접수 여부를 모르는 주문 {lost}건"), (not bad, f"계좌와 다른 대조 {bad}번")]
    for ok, text in lines:
        out(f"{'✓' if ok else '✗'} {text}")
    good = all(ok for ok, _ in lines)
    out("\n이 단계를 끝내도 됩니다." if good else "\n아직 끝나지 않았습니다. ✗ 표시한 것을 먼저 해결하세요.")
    return good
