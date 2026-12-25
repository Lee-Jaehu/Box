"""분석엔진 A단계: 자료 쌓기, 되받을 수 있는 첫날 점검, 과거 수급 받기."""

import logging
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from psycopg.types.json import Jsonb

from . import cal, db, feeds, fin
from .config import KST
from .feeds import FLOWS
from .http import ApiError, NotReady
from .jobs import FIRST_DAY, SETTLED_AFTER_CLOSE, Collector, QualityError
from .universe import is_common_by_rule

log = logging.getLogger("stockdash")

RECENT = timedelta(days=21)              # 매일 받을 때 거슬러 보는 길이. 며칠 멈춰도 저절로 채워진다
NEWS_OVERLAP = timedelta(minutes=10)     # 늦게 올라온 제목을 놓치지 않게 겹쳐 본다
NEWS_PAGES = 600
START_BY = date(2020, 1, 31)             # 이 날까지 자료가 있으면 2020년부터 되받을 수 있다고 본다
MACRO_COLS = ("series", "obs_date", "value", "name", "source")


# ───────────── 1. 매일 쌓기 ─────────────
def collect(c: Collector) -> bool:
    """21:10 시장 전체 값, ETF 주수, 추정 실적, 종목별 수급. 다시 돌리면 남은 것만 받는다."""
    day = last_finished(c)
    ok = [c.run("macro", c.today, lambda: macro(c)),
          c.run("etf", day, lambda: etf(c, day), once=True),
          c.run("estimate", day, lambda: estimates(c, day), once=True)]
    for kind in FLOWS:
        ok.append(c.run(f"flow_{kind}", day, lambda kind=kind: flows(c, kind, day), once=True))
    return all(ok)


def last_finished(c: Collector) -> date:
    """시간외 거래까지 끝난 마지막 거래일"""
    today = cal.get(c.conn, c.today)
    if today["is_open"] and c.now() >= today["close_at"] + SETTLED_AFTER_CLOSE:
        return c.today
    return cal.prev_open(c.conn, c.today)


def symbols_now(c: Collector, common: bool) -> list[str]:
    """지금 상장된 보통주 또는 ETF"""
    want = "group_code = 'ST' AND NOT is_spac AND NOT is_preferred" if common else "group_code = 'EF'"
    rows = c.conn.execute(f"SELECT symbol FROM security_master WHERE as_of = (SELECT max(as_of) FROM security_master) "
                          f"AND {want} ORDER BY 1").fetchall()
    if not rows:
        raise NotReady("종목 파일이 없습니다. `stockdash prep`을 먼저 실행하세요")
    return [r["symbol"] for r in rows]


def _each(c: Collector, kind: str, day: date, symbols: list[str], fetch: Callable, save: Callable,
          least: float = 0) -> dict:
    """종목마다 1건씩 받아 200종목마다 저장한다. 끊겨도 받은 종목은 남고, 다시 돌리면 나머지만 받는다.

    least는 자료가 있어야 하는 최소 종목 수다. 그보다 적으면 확인한 표시를 지워 다음에 처음부터 다시 받는다.
    """
    done = {r["symbol"] for r in c.conn.execute(
        "SELECT symbol FROM collect_state WHERE kind = %s AND checked_for >= %s", (kind, day))}
    todo = [s for s in symbols if s not in done]
    saved, empty, failed, seen = 0, [], [], []
    for i in range(0, len(todo), 200):
        rows, ok = [], []
        for n, symbol in enumerate(todo[i:i + 200], i + 1):
            try:
                got = fetch(symbol)
            except ApiError as e:
                failed.append(f"{symbol} {e.code}")
                if len(failed) > 20 and len(failed) > n / 2:
                    raise QualityError(f"절반 넘게 실패해 멈췄습니다: {failed[-1]}") from None
                continue
            ok.append(symbol)
            rows += got
            seen += [r["trade_date"] for r in got[:1] if "trade_date" in r]
            if not got:
                empty.append(symbol)
        with c.conn.transaction(), c.conn.cursor() as cur:
            saved += save(rows)
            cur.executemany("INSERT INTO collect_state (kind, symbol, checked_for) VALUES (%s, %s, %s) "
                            "ON CONFLICT (kind, symbol) DO UPDATE SET checked_for = EXCLUDED.checked_for",
                            [(kind, s, day) for s in ok])
    if len(todo) == len(symbols) and len(todo) - len(empty) - len(failed) < least:
        c.conn.execute("UPDATE collect_state SET checked_for = NULL WHERE kind = %s AND checked_for = %s", (kind, day))
        raise QualityError(f"{len(todo)}개 중 {len(empty)}개 종목이 비었습니다")
    if failed:
        raise QualityError(f"{len(todo)}개 중 {len(failed)}개를 받지 못했습니다: {', '.join(failed[:5])}")
    detail = {"symbols": len(todo), "saved": saved, "empty": len(empty)}
    if seen:
        latest, n = Counter(seen).most_common(1)[0]
        detail |= {"latest": str(latest), "latest_symbols": n}
    return detail


def flows(c: Collector, kind: str, day: date) -> dict:
    """전 종목의 하루 수급. 마지막 날짜를 함께 적어 자료마다 며칠 늦게 올라오는지 알 수 있게 한다."""
    odd = []

    def fetch(symbol):
        # 장중에 부르면 오늘 몫이 덜 찬 채로 올 수 있다. 끝난 날까지만 받는다
        return clean(kind, feeds.flow(c.kis, kind, symbol, day, day - RECENT), odd)

    symbols = symbols_now(c, common=True)
    detail = _each(c, kind, day, symbols, fetch, lambda rows: save_flow(c.conn, kind, rows), len(symbols) / 2)
    try:
        check_odd(kind, odd, detail["symbols"])
    except QualityError:
        # 표시를 남기면 다시 돌렸을 때 받을 것이 없다며 성공으로 끝난다
        c.conn.execute("UPDATE collect_state SET checked_for = NULL WHERE kind = %s AND checked_for = %s", (kind, day))
        raise
    return {**detail, "odd": odd[:20]}


def clean(kind: str, rows: list[dict], odd: list[str]) -> list[dict]:
    """칸을 잘못 읽으면 드러나는 관계만 본다. 산 양도 공매도 양도 그날의 거래량을 넘을 수 없다."""
    good = []
    for r in rows:
        volume = r.get("volume")
        over = [k for k in ("frgn_qty", "orgn_qty", "prsn_qty", "short_qty")
                if volume is not None and r.get(k) is not None and abs(r[k]) > volume]
        over += [k for k in ("short_qty", "left_qty", "lent_qty") if (r.get(k) or 0) < 0]
        if over:
            odd.append(f"{r['symbol']} {r['trade_date']} {over[0]}")
        else:
            good.append(r)
    return good


def check_odd(kind: str, odd: list[str], symbols: int) -> None:
    n = len({o.split()[0] for o in odd})
    if n > max(5, symbols * 0.01):
        raise QualityError(f"{FLOWS[kind].name}: {n}개 종목의 값이 거래량과 맞지 않습니다. 칸을 잘못 읽었을 수 있습니다: {odd[0]}")


def save_flow(conn, kind: str, rows: list[dict]) -> int:
    return db.save_revisions(conn, f"flow_{kind}", FLOWS[kind].table_cols, ("symbol", "trade_date"), rows)


def estimates(c: Collector, day: date) -> dict:
    """증권사 추정 실적. 값이 바뀐 종목만 새 줄로 남긴다. 지난 값을 되받을 수 없어 매일 확인한다."""
    before = c.conn.execute("SELECT count(DISTINCT symbol) AS n FROM estimate_raw").fetchone()["n"]

    def fetch(symbol):
        row = feeds.estimate(c.kis, symbol)
        return [row] if row else []

    detail = _each(c, "estimate", day, symbols_now(c, common=True), fetch,
                   lambda rows: db.save_revisions(c.conn, "estimate_raw", ("symbol", "body"), ("symbol",), rows),
                   max(before * 0.8, 1))
    if before > 100 and detail["saved"] > before / 2:
        db.alert(c.conn, "ACTION", f"추정 실적이 하루에 {detail['saved']}종목이나 바뀌었습니다. 날마다 바뀌는 칸이 섞였는지 보세요")
    return detail


def etf(c: Collector, day: date) -> dict:
    """모든 ETF의 유통 주수. 지금 값만 주므로 그날 밤에 받아야 한다."""
    if day != c.today:
        raise NotReady(f"{day}의 ETF 유통 주수는 그날 밤에만 받을 수 있습니다")

    def save(rows):
        with c.conn.cursor() as cur:
            cur.executemany("INSERT INTO etf_daily (trade_date, symbol, shares, nav, net_assets, price) VALUES "
                            "(%(trade_date)s, %(symbol)s, %(shares)s, %(nav)s, %(net_assets)s, %(price)s) "
                            "ON CONFLICT DO NOTHING", rows)
            return cur.rowcount if rows else 0

    return _each(c, "etf", day, symbols_now(c, common=False),
                 lambda s: [{**feeds.etf(c.kis, s), "trade_date": day}], save)


def macro(c: Collector, start: date | None = None, overseas: bool = False) -> dict:
    """환율, 해외 지수, 금리, 예탁금. 출처 하나가 막혀도 나머지는 저장하고, 막힌 것은 실패로 남긴다. overseas면 해외 값만 받는다."""
    end, start = c.today, start or c.today - RECENT
    series = feeds.load_series()
    us = [s for s in series if s.source == "treasury"]
    # 그달만 받으면 월말의 값과 늦은 정정을 놓친다
    months = sorted({f"{d:%Y%m}" for d in (start, end)}) if start > end - timedelta(days=60) \
        else [str(y) for y in range(start.year, end.year + 1)]
    parts = {s.name: (lambda s=s: feeds.overseas_daily(c.kis, s, start, end)) for s in series if s.source == "kis"}
    parts["미국 국채금리"] = lambda: [r for m in months for r in c.treasury.rates(us, m)]
    if not overseas:
        parts["예탁금과 펀드"] = lambda: feeds.market_funds(c.kis, start, end)
        parts["국내 금리"] = lambda: feeds.korea_rates(c.kis)
    saved, bad = {}, []
    for name, work in parts.items():
        try:
            rows = work()
            if not rows:
                raise ApiError("EMPTY", "자료가 비었습니다")
            saved[name] = db.save_revisions(c.conn, "macro_raw", MACRO_COLS, ("series", "obs_date"), rows)
        except ApiError as e:
            bad.append(f"{name} {e}")
    if bad:
        raise QualityError(f"{len(parts)}가지 중 {len(bad)}가지를 받지 못했습니다: {' / '.join(bad)}")
    return saved


def collect_news(c: Collector) -> bool:
    """매시간 뉴스와 공시 제목"""
    return c.run("news", c.today, lambda: news(c))


def new_filings(c: Collector) -> int:
    """오늘 새로 올라온 공시. 목록에 시각이 없어 우리가 받은 시각을 알려진 시각으로 적는다."""
    known = {r["rcept_no"] for r in c.conn.execute("SELECT rcept_no FROM disclosure WHERE rcept_dt = %s", (c.today,))}
    rows, at = c.dart.fresh(c.today, known), c.now()
    after = cal.next_open(c.conn, c.today)
    n = db.save_disclosures(c.conn, [{**r, "usable_from": after} for r in rows if r["rcept_dt"] == c.today], at)
    heard(c, "filings")
    return n


def heard(c: Collector, what: str) -> None:
    """공시(filings)와 뉴스(news)를 마지막으로 확인한 시각. 새것이 없어도 적는다."""
    c.conn.execute("INSERT INTO app_meta VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (f"heard_{what}", c.now().isoformat()))


def news(c: Collector) -> dict:
    """지난번에 받은 곳까지 거슬러 간다. 다 받은 뒤 한꺼번에 저장해, 중간에 끊겨도 구멍이 생기지 않게 한다."""
    last = c.conn.execute("SELECT max(at) AS at FROM news_title WHERE at <= %s", (c.now(),)).fetchone()["at"]
    since = last - NEWS_OVERLAP if last else datetime.combine(c.today, time(), KST)
    found, cursor = {}, None
    for _ in range(NEWS_PAGES):
        page = feeds.news(c.kis, cursor)
        fresh = [r for r in page if (r["srno"], r["at"]) not in found]
        found |= {(r["srno"], r["at"]): r for r in fresh}
        if not page or page[-1]["at"] <= since:
            break
        if cursor and page[0]["at"] > cursor:
            raise ApiError("PAGING", "뉴스 조회가 물은 시각을 무시합니다")
        # 같은 초의 제목이 한 쪽을 넘으면 나아가지 않으므로 1초 앞으로 옮긴다
        cursor = page[-1]["at"] if fresh and page[-1]["at"] != cursor else page[-1]["at"] - timedelta(seconds=1)
    if not found:
        raise QualityError("뉴스 제목이 비었습니다")
    rows = [r for r in found.values() if r["at"] > since]
    with c.conn.transaction(), c.conn.cursor() as cur:
        cur.executemany("INSERT INTO news_title (srno, at, title, provider, source, symbols) VALUES "
                        "(%(srno)s, %(at)s, %(title)s, %(provider)s, %(source)s, %(symbols)s) ON CONFLICT DO NOTHING", rows)
        saved = cur.rowcount if rows else 0
    heard(c, "news")
    until = min(at for _, at in found)
    if last is None or until <= last:   # 지난번 마지막 제목까지 다시 만났으면 사이에 빠진 것이 없다
        return {"saved": saved, "gap": None}
    db.alert(c.conn, "ACTION", f"뉴스 제목이 {last:%m-%d %H:%M}부터 {until:%m-%d %H:%M}까지 비었습니다")
    return {"saved": saved, "gap": [last.date().isoformat(), until.date().isoformat()]}


# ───────────── 2. 되받을 수 있는 첫날 ─────────────
def first_day(has: Callable[[date], date | None], low: date, high: date) -> date | None:
    """has(달의 끝)는 그 달에 자료가 있으면 가장 이른 날을 준다. 달을 반씩 좁혀 처음 나오는 날을 찾는다.

    한번 나오기 시작하면 그 뒤로는 계속 나온다고 본다.
    """
    ends = []
    d = low
    while d < high:
        ends.append(d)
        d = (d.replace(day=1) + timedelta(days=62)).replace(day=1) - timedelta(days=1)
    ends.append(high)
    if found := has(ends[0]):
        return found
    best = has(ends[-1])
    if best is None:
        return None
    a, b = 0, len(ends) - 1               # a에는 없고 b에는 있다
    while b - a > 1:
        m = (a + b) // 2
        if found := has(ends[m]):
            b, best = m, found
        else:
            a = m
    return best


def sample(conn) -> list[dict]:
    """점검할 종목: 지금 거래대금이 아니라 2020년 1월의 거래대금으로 고른다.

    큰 종목 2개, 그 뒤 상장폐지된 종목 5개, 거래대금이 그와 비슷했던 지금 종목 5개.
    살아남은 종목만 이력이 있으면 '빈칸'이 상장폐지를 미리 알려 주는 셈이라 예측에 쓸 수 없다.
    """
    rows = conn.execute("""
        WITH past AS (SELECT symbol, max(name) AS name, sum(value) AS value FROM price_raw
                      WHERE source = 'DATA_GO_KR' AND trade_date BETWEEN %s AND %s GROUP BY symbol)
        SELECT p.*, (SELECT max(trade_date) FROM price_raw r WHERE r.source = 'DATA_GO_KR' AND r.symbol = p.symbol) AS last
        FROM past p ORDER BY value DESC, symbol""", (FIRST_DAY, START_BY)).fetchall()
    rows = [r for r in rows if is_common_by_rule(r["symbol"], r["name"] or "")]
    if len(rows) < 12:
        raise RuntimeError("2020년 1월의 공식 시세가 있어야 합니다. `stockdash backfill`을 먼저 끝내세요")
    newest = max(r["last"] for r in rows)
    gone = [r for r in rows if r["last"] < newest - timedelta(days=60)][:5]
    alive = [r for r in rows if r["last"] >= newest - timedelta(days=60)]
    picked = [{**r, "group": "큰 종목"} for r in alive[:2]] + [{**r, "group": "상장폐지"} for r in gone]
    rest = alive[2:]
    for g in gone:
        near = min(rest, key=lambda r: (abs(r["value"] - g["value"]), r["symbol"]))
        rest.remove(near)
        picked.append({**near, "group": "비슷한 종목"})
    return picked


def history(c: Collector, out=print) -> bool:
    """자료마다 되받을 수 있는 첫날을 물어보고, 예측 실험을 8개로 할지 6개로 할지 정한다."""
    rows = []

    def ask(kind: str, name: str, group: str, high: date, has: Callable, need: bool = False,
            other: Callable | None = None):
        try:
            first, error = first_day(has, START_BY, high), None
        except (ApiError, KeyError) as e:
            first, error = None, f"{type(e).__name__}: {e}"
        row = {"kind": kind, "name": name, "group": group, "first": str(first) if first else None,
               "error": error, "need": need}
        rows.append(row)
        if other and first is None and (k := other()):
            # 조회를 잘못한 것이지 이력이 짧은 것이 아니다. 이대로 실험을 6개로 정하면 안 된다
            row["error"] = f"config/macro.toml의 {group}에서 kind를 {'나 '.join(k)}로 고치세요"
        out(f"  {kind:10} {group:8} {name}: {first or row['error'] or '없음'}")

    def month(rows, key="obs_date"):
        return min((r[key] for r in rows), default=None)

    picked = sample(c.conn)
    today = last_finished(c)
    out("종목별 수급")
    for kind in FLOWS:
        for s in picked:
            ask(kind, f"{s['name']}({s['symbol']})", s["group"], min(s["last"], today),
                lambda d, kind=kind, s=s: month(feeds.flow(c.kis, kind, s["symbol"], d, d - timedelta(days=40)), "trade_date"))
    out("시장 전체 값")
    for s in feeds.load_series(probe=True):
        if s.source == "kis":
            ask("macro", s.name, s.id, today, lambda d, s=s: month(feeds.overseas_daily(c.kis, s, d.replace(day=1), d)),
                s.trial, lambda s=s: feeds.other_kinds(c.kis, s, today))
        else:
            ask("macro", s.name, s.id, today, lambda d, s=s: month(c.treasury.rates([s], f"{d:%Y%m}")), s.trial)
    ask("macro", "예탁금과 펀드", "FUND", today,
        lambda d: month(feeds.market_funds(c.kis, d.replace(day=1), d)))
    ask("news", "뉴스·공시 제목", "NEWS", today,
        lambda d: month([{"obs_date": r["at"].date()} for r in feeds.news(c.kis, datetime.combine(d, time(23, 59, 59), KST))
                         if d - timedelta(days=40) < r["at"].date() <= d]))
    trials, why = judge(rows)
    if n := c.conn.execute("SELECT count(*) AS n FROM trial_log").fetchone()["n"]:
        trials, why = n, [f"이미 {n}개를 등록했으므로 바꾸지 않습니다"]
    c.conn.execute("INSERT INTO history_check (trials, detail) VALUES (%s, %s)", (trials, Jsonb({"rows": rows, "why": why})))
    out("\n지금 값만 주는 것: 추정 실적, ETF 유통 주수, 국내 금리(위의 국고채가 나오면 그것은 되받을 수 있다). 저장하기 시작한 날부터 쌓인다")
    for w in why:
        out(f"- {w}")
    out(f"→ 예측 실험 {trials}개로 정합니다" if trials else "→ 아직 정할 수 없습니다")
    return trials is not None


def judge(rows: list[dict]) -> tuple[int | None, list[str]]:
    """수급 네 가지와 바깥 네 가지를 모두 2020년부터 되받을 수 있어야 8개다. 하나라도 짧으면 6개다."""
    used = [r for r in rows if r["kind"] in FLOWS or r["need"]]
    broken = [f"{r['name']} {r['kind']}: {r['error']}" for r in used if r["error"]]
    if broken:
        return None, [f"조회가 실패해 이력이 짧은지 알 수 없습니다: {b}" for b in broken[:5]]

    def early(rs):
        return sum(bool(r["first"]) and r["first"] <= str(START_BY) for r in rs)

    why = []
    for kind, f in FLOWS.items():
        n = {}
        for group in ("큰 종목", "비슷한 종목", "상장폐지"):
            rs = [r for r in used if r["kind"] == kind and r["group"] == group]
            n[group] = (early(rs), len(rs))
        # 작은 종목은 신용이나 대차가 아예 없었을 수 있어 다섯 가운데 하나는 봐준다
        if n["큰 종목"][0] < n["큰 종목"][1] or any(n[g][0] < n[g][1] - 1 for g in ("비슷한 종목", "상장폐지")) \
                or n["상장폐지"][1] < 5:
            why.append(f"{f.name}: 2020년 1월 자료가 있는 종목이 " + ", ".join(f"{g} {a}/{b}" for g, (a, b) in n.items()))
    why += [f"{r['name']}: {r['first'] or '자료 없음'}부터" for r in used if r["need"] and not early([r])]
    return (6, why) if why else (8, ["수급 네 가지와 바깥 네 가지를 모두 2020년 1월부터 되받을 수 있습니다"])


def decided(conn) -> int | None:
    """마지막 점검에서 정한 실험 수. 점검한 적이 없으면 오류다."""
    row = conn.execute("SELECT trials FROM history_check ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("과거 자료를 어디까지 되받을 수 있는지 먼저 확인하세요: `stockdash history`")
    return row["trials"]


# ───────────── 3. 과거 받기 ─────────────
def fill(c: Collector) -> bool:
    """과거 수급과 시장 전체 값을 2020년부터, 재무 자료를 2018년 사업보고서부터 받는다. 상장폐지된 종목도 함께 받는다. 끊기면 이어서 한다."""
    decided(c.conn)
    ok = [c.run("history_macro", c.today, lambda: macro(c, FIRST_DAY), once=True)]
    day = last_finished(c)
    for kind in FLOWS:
        ok.append(c.run(f"history_{kind}", c.today, lambda kind=kind: fill_flow(c, kind, day)))
    ok.append(fin.fill(c))
    return all(ok)


def fill_flow(c: Collector, kind: str, day: date) -> dict:
    span = c.conn.execute("SELECT symbol, max(name) AS name, min(trade_date) AS first, max(trade_date) AS last FROM price_raw "
                          "WHERE source = 'DATA_GO_KR' GROUP BY symbol ORDER BY symbol").fetchall()
    state = {r["symbol"]: r["back_to"] for r in c.conn.execute(
        "SELECT symbol, back_to FROM collect_state WHERE kind = %s AND back_to IS NOT NULL", (kind,))}
    todo = [r for r in span if is_common_by_rule(r["symbol"], r["name"] or "")
            and (r["symbol"] not in state or state[r["symbol"]] > r["first"])]
    saved, failed, odd = 0, [], []
    for n, r in enumerate(todo, 1):
        end = state[r["symbol"]] - timedelta(days=1) if r["symbol"] in state else min(r["last"], day) + timedelta(days=7)
        try:
            for rows, back_to in feeds.flow_back(c.kis, kind, r["symbol"], min(end, day), r["first"]):
                rows = clean(kind, rows, odd)
                try:
                    check_odd(kind, odd, n)
                except QualityError:      # 뺀 날이 있는 종목은 고친 뒤 처음부터 다시 받는다
                    c.conn.execute("UPDATE collect_state SET back_to = NULL WHERE kind = %s AND symbol = ANY(%s)",
                                   (kind, sorted({o.split()[0] for o in odd})))
                    raise
                with c.conn.transaction():
                    saved += save_flow(c.conn, kind, rows)
                    c.conn.execute("INSERT INTO collect_state (kind, symbol, back_to) VALUES (%s, %s, %s) "
                                   "ON CONFLICT (kind, symbol) DO UPDATE SET back_to = EXCLUDED.back_to",
                                   (kind, r["symbol"], back_to))
        except ApiError as e:
            failed.append(f"{r['symbol']} {e.code}")
            if len(failed) > 20 and len(failed) > n / 2:
                raise QualityError(f"절반 넘게 실패해 멈췄습니다: {failed[-1]}") from None
        if n % 100 == 0:
            log.info("%s %d/%d종목, %d행", FLOWS[kind].name, n, len(todo), saved)
    if failed:
        raise QualityError(f"{len(todo)}개 중 {len(failed)}개를 받지 못했습니다: {', '.join(failed[:5])}")
    return {"symbols": len(todo), "saved": saved, "odd": odd[:20]}


# ───────────── 4. A단계를 끝내도 되나 ─────────────
def missing(conn, today: date, days: int = 10) -> dict[str, dict]:
    """자료마다 최근 거래일 가운데 빠진 날. 종목 수가 평소의 90%가 안 되는 날도 빠진 것으로 본다."""
    opened = cal.open_days(conn, today - timedelta(days=days * 2 + 30), today)
    since = opened[0] if opened else today

    def count(sql: str) -> dict[date, int]:
        return {r["d"]: r["n"] for r in conn.execute(sql, {"since": since})}

    out = {f.name: _gaps(opened, count(f"SELECT trade_date AS d, count(DISTINCT symbol) AS n FROM flow_{k} "
                                       "WHERE trade_date >= %(since)s GROUP BY 1"), days) for k, f in FLOWS.items()}
    out["ETF 유통 주수"] = _gaps(opened, count(
        "SELECT trade_date AS d, count(*) AS n FROM etf_daily WHERE trade_date >= %(since)s GROUP BY 1"), days)
    out["추정 실적"] = _gaps(opened, count(
        "SELECT DISTINCT run_date AS d, 1 AS n FROM job_run WHERE job = 'estimate' AND status = 'OK' "
        "AND run_date >= %(since)s"), days)
    for name, like in (("국내 금리", "RATE_%"), ("예탁금과 펀드", "FUND_CUST%")):
        out[name] = _gaps(opened, count(
            f"SELECT obs_date AS d, count(DISTINCT series) AS n FROM macro_raw WHERE series LIKE '{like.replace('%', '%%')}' "
            "AND obs_date >= %(since)s GROUP BY 1"), days)
    # 해외는 쉬는 날이 우리와 달라, 계열마다 나흘 안의 값이 있으면 된 것으로 본다
    seen = {(r["series"], r["obs_date"]) for r in conn.execute(
        "SELECT DISTINCT series, obs_date FROM macro_raw WHERE obs_date >= %s", (since - timedelta(days=5),))}
    ids = [s.id for s in feeds.load_series()]
    out["환율·해외 지수·미국 금리"] = _gaps(opened, {
        d: 1 for d in opened if all(any((i, d - timedelta(days=k)) in seen for k in range(5)) for i in ids)}, days)
    titles = count("SELECT at::date AS d, 1 AS n FROM news_title WHERE at >= %(since)s GROUP BY 1")
    for r in conn.execute("SELECT detail -> 'gap' AS gap FROM job_run WHERE job = 'news' AND status = 'OK' "
                          "AND run_date >= %s AND jsonb_typeof(detail -> 'gap') = 'array'", (since,)):
        a, b = map(date.fromisoformat, r["gap"])
        titles = {d: n for d, n in titles.items() if not a <= d <= b}
    out["뉴스 제목"] = _gaps(opened, titles, days)
    return out


def _gaps(opened: list[date], n: dict[date, int], days: int) -> dict:
    """자료마다 올라오는 날이 달라, 마지막으로 올라온 날부터 거슬러 센다. 나흘 넘게 늦으면 멈춘 것이다."""
    have = [d for d in opened if d in n]
    if not have:
        return {"last": None, "missing": opened[-days:], "count": len(opened[-days:])}
    late = len([d for d in opened if d > have[-1]])
    window = [d for d in opened if d <= have[-1]][-days:] if late <= 4 else opened[-days:]
    usual = sorted(n[d] for d in window if d in n) or [0]
    low = usual[len(usual) // 2] * 0.9
    return {"last": have[-1], "missing": [d for d in window if n.get(d, 0) < max(low, 1)], "count": len(window)}


def verify(conn, today: date, days: int = 10, out=print) -> bool:
    """A단계가 끝났다는 증거: 빠진 날 0, 되받을 수 있는 첫날의 표"""
    out(f"[1] 최근 {days}거래일에 빠진 날")
    good = True
    for name, r in missing(conn, today, days).items():
        bad = r["missing"]
        fine = not bad and r["count"] >= days
        good &= fine
        out(f"  {'✓' if fine else '✗'} {name}: 마지막 {r['last'] or '없음'}, {r['count']}일 가운데 빠진 날 {len(bad)}"
            + (f" ({', '.join(f'{d:%m-%d}' for d in bad[:5])}{' …' if len(bad) > 5 else ''})" if bad else ""))
    row = conn.execute("SELECT * FROM history_check ORDER BY id DESC LIMIT 1").fetchone()
    out("\n[2] 되받을 수 있는 첫날")
    for r in row["detail"]["rows"] if row else []:
        out(f"  {r['kind']:10} {r['group']:8} {r['name']}: {r['first'] or r['error'] or '없음'}")
    out(f"  → 실험 {row['trials']}개" if row and row["trials"] else "  → `stockdash history`로 확인하세요")
    good &= bool(row and row["trials"])
    out("\nA단계를 끝내도 됩니다." if good else "\n아직 끝나지 않았습니다.")
    return good

