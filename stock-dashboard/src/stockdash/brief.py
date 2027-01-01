"""아침 요약. 06:40에 한 장을 만들고, 07:30에 들어온 것이 있으면 08:20에 새 판을 더한다. docs/06 4.1절

줄마다 원문 링크, 자료 기준일, 받은 시각이 있다. 하나라도 없으면 그 줄을 뺀다. 숫자와 줄의 글은 모두 여기서 만든다.
맨 위의 문장도 저장한 숫자를 코드가 이어 적은 것이다(sentences). AI(brain/writer.py)는 처음 보는 공시 이름의 뜻만 풀이하므로, 꺼져 있거나 멈춰도 요약은 나온다.
"""

import logging
import math
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

from psycopg.types.json import Jsonb

from . import account, cal, collect, feeds, filings, mail, pins, us, views
from .brain import catalog as cat
from .brain import view as factors
from .config import KST
from .http import LimitReached
from .jobs import Collector
from .views import num

log = logging.getLogger("stockdash")

PARTS = {"market": "해외 시장", "filing": "보유·관심종목 공시", "schedule": "예정 일정", "care": "주의 종목", "relation": "영향 요인 변경"}
READY = time(6, 50)                    # 이때까지는 첫 판이 있어야 한다
MOST = 30                              # 지켜보는 종목. 보유와 관심을 합쳐서
BACK = 10                              # 요약을 오래 쉬었어도 이보다 앞은 보지 않는다
AHEAD = 5                              # 일정을 보는 거래일
FELT = 0.003                           # 요소의 몫이 이보다 작으면 주의 종목에 넣지 않는다
CARES, CHANGES = 6, 8
SAID = (("SPX", "NASDAQ", "SOX"), ("US10Y", "USDKRW"), ("WTI", "GOLD"))      # 맨 위 문장에 함께 적는 값

KIND = "https://kind.krx.co.kr/"
WARNED = ("한국거래소 투자경고·위험", KIND + "investwarn/investattentwarnrisky.do?method=investattentwarnriskyMain")
RULES = {"거래정지": ("한국거래소 매매거래정지", KIND + "investwarn/tradinghaltissue.do?method=searchTradingHaltIssueMain"),
         "투자경고": WARNED, "투자위험": WARNED}
SEIBRO = ("예탁결제원 기업별 일정", "https://m.seibro.or.kr/cmuc/company/selectCompanySchedule.do")
DART = "금융감독원 전자공시"
# 예탁원 일정의 이름, 같은 일을 알린 공시를 찾는 말
EVENTS = {"RIGHTS": ("유상증자 권리락", "유상증자결정"), "BONUS": ("무상증자 권리락", "무상증자결정"), "STOCK_DIV": ("주식배당 배당락", "주식배당결정"),
          "SPLIT": ("액면을 바꾼 새 주식 상장", "주식(분할|병합)결정"), "CAP_REDUCTION": ("감자한 새 주식 상장", "감자결정"),
          "MERGER": ("합병·분할한 새 주식 상장", "회사(합병|분할|분할합병)결정")}
PAID = "현금.현물배당결정"


# ───────────── 만들기 ─────────────
def run(c: Collector, again: bool = False) -> bool:
    """밤사이 나온 것을 받고, 요약을 저장하고, 처음 보는 공시 이름을 풀이하고, 준비됐다고 알린다."""
    from .brain import writer  # AI 도구는 여기서만 부른다
    day = c.today
    try:
        if not cal.get(c.conn, day)["is_open"]:
            log.info("오늘은 휴장일이라 아침 요약을 만들지 않습니다")
            return True
    except cal.CalendarGap:
        pass                           # 아래 make에서 실패로 남는다
    got = {name: _get(c, job, work) for name, job, work in [
        ("해외 시장 값", "overseas", lambda: collect.macro(c, overseas=True)),
        ("공시", "disclosures", lambda: c.disclosures(day - timedelta(days=4), day))]}
    _get(c, "news", lambda: collect.news(c))
    made: dict = {}
    ok = c.run("brief", day, lambda: made.setdefault("r", make(c.conn, c.now(), [n for n, y in got.items() if not y], again)))
    if ok:
        writer.after(c, day)
        if c.settings.mail_ready and not c.done("brief_mail", day):
            c.run("brief_mail", day, lambda: {"sent": mail.send(c.settings, "아침 요약 작성 완료", "아침 요약이 작성됐습니다. 내용은 대시보드에서 확인하세요.\n")})
    return ok and all(got.values())


def _get(c: Collector, job: str, work) -> bool:
    try:
        return c.run(job, c.today, work)
    except LimitReached:               # 하루 호출 수를 다 썼어도 이미 받은 것으로 요약을 만든다
        return False


def make(conn, now: datetime, failed: list[str], again: bool = False) -> dict:
    """요약 한 판을 저장한다. 지난 판과 내용이 같으면 새 판을 만들지 않는다."""
    now = now.astimezone(KST)
    lines, meta, since = gather(conn, now, failed)
    whole = [x for x in lines if x["url"] and x["as_of"] and x["got_at"]]
    if len(whole) < len(lines):
        log.warning("링크나 날짜가 없는 줄 %d개를 뺐습니다", len(lines) - len(whole))
    meta["dropped"] = len(lines) - len(whole)
    old = _latest(conn, now.date())
    if old and not again and _same(_lines(conn, old), old["meta"], whole, meta):
        return {"version": old["version"], "same": True, "lines": len(whole)}
    version = (old["version"] if old else 0) + 1
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("INSERT INTO brief (day, version, at, since, meta) VALUES (%s,%s,%s,%s,%s)", (now.date(), version, now, since, Jsonb(meta)))
        cur.executemany(
            "INSERT INTO brief_line (day, version, no, part, basis, symbol, us, as_of, got_at, url, place, text, body) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [(now.date(), version, i, x["part"], x["basis"], x["symbol"], x["us"], x["as_of"], x["got_at"], x["url"], x["place"], x["text"], Jsonb(x["body"]))
             for i, x in enumerate(whole, 1)])
    return {"version": version, "same": False, "lines": len(whole), "failed": failed, "missing": [m["name"] for m in meta["missing"]]}


def _latest(conn, day: date) -> dict | None:
    return conn.execute("SELECT * FROM brief WHERE day = %s ORDER BY version DESC LIMIT 1", (day,)).fetchone()


def _lines(conn, b: dict) -> list[dict]:
    return conn.execute("SELECT * FROM brief_line WHERE day = %s AND version = %s ORDER BY no", (b["day"], b["version"])).fetchall()


def _same(old: list[dict], was: dict, new: list[dict], meta: dict) -> bool:
    key = lambda rows: [(x["part"], x["symbol"], x["us"], str(x["as_of"]), x["url"], x["text"]) for x in rows]
    return key(old) == key(new) and all(was.get(k) == meta[k] for k in ("missing", "failed", "mine"))


def _line(part: str, text: str, body: dict, *, as_of: date, got_at: datetime, link: tuple[str, str], who: dict | None = None, basis: str = "fact") -> dict:
    return {"part": part, "basis": basis, "symbol": who["symbol"] if who else None, "us": bool(who and who["us"]), "as_of": as_of, "got_at": got_at,
            "place": link[0], "url": link[1], "text": text, "body": body}


# ───────────── 자료 모으기 ─────────────
def gather(conn, now: datetime, failed: list[str]) -> tuple[list[dict], dict, date]:
    day, before = now.date(), cal.prev_open(conn, now.date())
    last = conn.execute("SELECT day, at FROM brief WHERE day < %s ORDER BY day DESC, version DESC LIMIT 1", (day,)).fetchone()
    since = max(last["day"], day - timedelta(days=BACK)) if last else before
    start = last["at"] if last and last["day"] == since else datetime.combine(since, time(), KST)
    who = mine(conn)
    home = [w for w in who if not w["us"]]
    market, missing, fresh = overnight(conn, day, before, us.settled(now).date())
    abroad, late = us_moves(conn, [w for w in who if w["us"]], us.settled(now).date())
    new, minor = new_filings(conn, home, since, day)
    dates, window = schedule(conn, home, day)
    lines = [*market, *abroad, *new, *dates, *limits(conn, home, start), *exposures(conn, home, day, fresh), *relations(conn, home, since, day)]
    return lines, {"mine": who, "missing": missing + late, "failed": failed, "minor": minor, "account": account.load_now(conn) is not None, **window}, since


def mine(conn) -> list[dict]:
    """평가액이 큰 보유 종목부터, 그 뒤에 관심종목. 합쳐서 30개까지이고 보유 종목은 빼지 않는다."""
    now = account.load_now(conn)
    rows = [{"symbol": h["symbol"], "name": h["name"], "us": False, "held": True}
            for h in sorted(now["body"]["holdings"] if now else [], key=lambda h: -h["value"])]
    rows += [{"symbol": s, "name": h["name"], "us": True, "held": True} for s, h in us.held(conn).items()]
    seen = {(r["us"], r["symbol"]) for r in rows}
    held = len(rows)
    rows += [{**p, "held": False} for p in pins.load(conn) if (p["us"], p["symbol"]) not in seen]
    return rows[:max(MOST, held)]


def size(v: float, unit: str = "") -> str:
    return f"{v:,.2f}".replace("-", "−") + unit


def moved(change: float, diff: bool, than: str = "전 거래일 대비 ", same: str = "전 거래일과 동일") -> str:
    """'전 거래일 대비 0.53% 상승'. 금리는 %p 차이, 나머지는 비율이다."""
    t = f"{abs(change) if diff else abs(change) * 100:.2f}"
    return same if float(t) == 0 else f"{than}{t}{'%p' if diff else '%'} {'상승' if change > 0 else '하락'}"


def _change(new: float, old: float, diff: bool) -> float:
    return round(new - old, 6) if diff else round(new / old - 1, 8)


def overnight(conn, day: date, before: date, want: date) -> tuple[list[dict], list[dict], set[str]]:
    """해외 값마다 마지막 두 값. want(가장 최근에 끝난 뉴욕 거래일)보다 오래된 값은 줄로 내지 않고 이름만 적는다."""
    waits = {s: d.before for d in cat.DRIVERS for s in d.series}       # 뉴욕·런던 값은 다음 날 아침에 안다
    lines, missing, fresh = [], [], set()
    for s in feeds.load_series():
        if not s.page:
            continue
        rows = conn.execute("SELECT obs_date, value::float8 AS v, received_at FROM macro_latest WHERE series = %s AND obs_date BETWEEN %s AND %s "
                            "ORDER BY obs_date DESC", (s.id, want - timedelta(days=30), want)).fetchall()
        if len(rows) < 2 or rows[0]["obs_date"] < want:
            missing.append({"name": s.name, "last": rows[0]["obs_date"].isoformat() if rows else None})
            continue
        new, old, diff = rows[0], rows[1], s.unit == "%"
        if not diff and old["v"] <= 0:
            continue
        fresh.add(s.id)
        change = _change(new["v"], old["v"], diff)
        text = f"{s.name} {size(new['v'], s.unit)}, {moved(change, diff)}"
        body = {"id": s.id, "name": s.name, "unit": s.unit, "value": new["v"], "prev": old["v"], "prev_d": old["obs_date"].isoformat(), "change": change, "diff": diff, "since": None}
        # 국내 장이 쉰 사이에 해외가 이틀 넘게 열렸으면, 국내 장이 마지막으로 본 값에서 얼마나 움직였는지도 적는다
        seen = [r for r in rows if (r["obs_date"] < before if waits.get(s.id, True) else r["obs_date"] <= before)]
        if seen and rows.index(seen[0]) >= 2 and (diff or seen[0]["v"] > 0):
            total = _change(new["v"], seen[0]["v"], diff)
            body["since"] = {"d": seen[0]["obs_date"].isoformat(), "change": total, "base": seen[0]["v"]}
            text += f". 국내 휴장 기간 누적 {moved(total, diff, '', '변동 없음')}"
        lines.append(_line("market", text, body, as_of=new["obs_date"], got_at=max(new["received_at"], old["received_at"]),
                           link=(s.place, s.page.format(month=f"{new['obs_date']:%Y%m}"))))
    return lines, missing, fresh


def us_moves(conn, who: list[dict], want: date) -> tuple[list[dict], list[dict]]:
    """내 미국 종목의 지난밤 종가. watch가 장이 끝난 뒤 다시 받은 일봉만 쓴다."""
    lines, missing = [], []
    for w in who:
        r = conn.execute("SELECT at, bars FROM us_bars WHERE symbol = %s", (w["symbol"],)).fetchone()
        bars = r["bars"] if r else []
        d = date.fromisoformat(bars[-1][0]) if bars else None
        if len(bars) < 2 or d < want or us.is_live(d, r["at"]) or not bars[-2][4] > 0:
            missing.append({"name": w["name"], "last": d.isoformat() if d else None})
            continue
        new, old = bars[-1][4], bars[-2][4]
        change = _change(new, old, False)
        lines.append(_line("market", f"{w['name']} {size(new, '달러')}, {moved(change, False)}",
                           {"name": w["name"], "unit": "달러", "value": new, "prev": old, "prev_d": bars[-2][0], "change": change, "diff": False, "since": None},
                           as_of=d, got_at=r["at"], who=w, link=("야후 파이낸스", f"https://finance.yahoo.com/quote/{quote(w['symbol'].replace('/', '-'))}/history/")))
    return lines, missing


def new_filings(conn, who: list[dict], since: date, day: date) -> tuple[list[dict], int]:
    """지난 요약 뒤에 접수된 공시. 이미 보인 것은 다시 넣지 않는다. 너무 잦은 지분 보고는 수만 센다."""
    order = {w["symbol"]: (i, w) for i, w in enumerate(who)}
    rows = conn.execute("SELECT * FROM disclosure WHERE symbol = ANY(%s) AND rcept_dt BETWEEN %s AND %s AND rcept_no NOT IN "
                        "(SELECT body->>'id' FROM brief_line WHERE part = 'filing' AND day < %s AND day >= %s)",
                        ([*order], since, day, day, since - timedelta(days=BACK))).fetchall()
    main = [r for r in rows if not any(m in r["report_nm"] for m in views.MINOR)]
    main.sort(key=lambda r: (order[r["symbol"]][0], -r["rcept_dt"].toordinal(), r["rcept_no"]))
    out = []
    for r in main:
        w, title = order[r["symbol"]][1], r["report_nm"].strip()
        out.append(_line("filing", f"{w['name']}: {title}", {"id": r["rcept_no"], "name": w["name"], "title": title, "plain": filings.explain(title)},
                         as_of=r["rcept_dt"], got_at=r["received_at"], who=w, link=(DART, filings.URL.format(r["rcept_no"]))))
    return out, len(rows) - len(main)


# ───────────── 일정 ─────────────
def schedule(conn, who: list[dict], day: date) -> tuple[list[dict], dict]:
    """오늘부터 다섯 거래일의 권리락, 배당, 그리고 작년 이맘때 실적을 낸 날"""
    open_ = cal.open_days(conn, day, day + timedelta(days=21))[:AHEAD]
    until = open_[-1] if open_ else day
    at, names, out = {w["symbol"]: w for w in who}, [*{w["symbol"] for w in who}], []

    def add(d: date, r: dict, text: str, link: tuple[str, str], **body):
        w = at[r["symbol"]]
        out.append((d, _line("schedule", f"{d.month}월 {d.day}일 {w['name']} {text}", {"d": d.isoformat(), "name": w["name"], "what": text, **body},
                             as_of=r["received_at"].astimezone(KST).date(), got_at=r["received_at"], who=w, link=link)))

    # 일정은 정정될 때마다 새 줄로 쌓이므로 기준일마다 마지막 줄만 본다
    for r in conn.execute("SELECT * FROM (SELECT DISTINCT ON (symbol, kind, payload->>'record_date') * FROM corp_schedule WHERE symbol = ANY(%s) "
                          "ORDER BY symbol, kind, payload->>'record_date', id DESC) x WHERE ex_date BETWEEN %s AND %s", (names, day, until)):
        add(r["ex_date"], r, EVENTS[r["kind"]][0], _source(conn, r["symbol"], EVENTS[r["kind"]][1], day), table="corp_schedule", id=r["id"])
    for r in conn.execute("SELECT * FROM (SELECT DISTINCT ON (symbol, record_date) * FROM cash_dividend WHERE symbol = ANY(%s) "
                          "ORDER BY symbol, record_date, id DESC) x WHERE ex_date BETWEEN %s AND %s OR pay_date BETWEEN %s AND %s",
                          (names, day, until, day, until)):
        won = f"주당 {num(r['amount']):,}원" if r["amount"] else "금액 미정"
        for d, what in ((r["ex_date"], "현금배당 배당락"), (r["pay_date"], "배당금 지급일")):
            if d and day <= d <= until:
                add(d, r, f"{what}, {won}", _source(conn, r["symbol"], PAID, day), table="cash_dividend", id=r["id"], amount=num(r["amount"]))
    out.sort(key=lambda x: (x[0], x[1]["text"]))
    lines = [x for _, x in out] + _last_year(conn, at, day, until)
    closed = [d.isoformat() for d in (day + timedelta(days=i) for i in range(1, (until - day).days)) if d.weekday() < 5 and d not in open_]
    hours = [{"d": r["trade_date"].isoformat(), "open": f"{r['open_at'].astimezone(KST):%H:%M}"} for r in conn.execute(
        "SELECT trade_date, open_at FROM trading_calendar WHERE is_open AND trade_date BETWEEN %s AND %s AND source LIKE '%%시각:%%' ORDER BY 1", (day, until))]
    return lines, {"until": until.isoformat(), "closed": closed, "hours": hours}


def _source(conn, symbol: str, pattern: str, day: date) -> tuple[str, str]:
    """같은 일을 알린 회사의 공시가 있으면 그 원문, 없으면 예탁결제원의 조회 화면"""
    r = conn.execute("SELECT rcept_no FROM disclosure WHERE symbol = %s AND report_nm ~ %s AND report_nm !~ '철회|취소' AND rcept_dt BETWEEN %s AND %s "
                     "ORDER BY rcept_no DESC LIMIT 1", (symbol, pattern, day - timedelta(days=150), day)).fetchone()
    return (DART, filings.URL.format(r["rcept_no"])) if r else SEIBRO


def _last_year(conn, at: dict[str, dict], day: date, until: date) -> list[dict]:
    """실적 발표일은 미리 알려 주는 곳이 없어 작년 날짜로 짐작한다. 올해 이미 냈으면 적지 않는다."""
    year = timedelta(days=364)         # 요일이 같은 날
    rows = conn.execute("SELECT DISTINCT ON (symbol) * FROM disclosure d WHERE symbol = ANY(%s) AND report_nm ~ %s AND report_nm !~ '정정' AND rcept_dt BETWEEN %s AND %s "
                        "AND NOT EXISTS (SELECT 1 FROM disclosure n WHERE n.symbol = d.symbol AND n.report_nm ~ %s AND n.report_nm !~ '정정' AND n.rcept_dt > %s) "
                        "ORDER BY symbol, rcept_dt", ([*at], cat.EVENTS["EARNINGS"][1], day - year, until - year, cat.EVENTS["EARNINGS"][1], day - timedelta(days=28))).fetchall()
    return [_line("schedule", f"{at[r['symbol']]['name']} 잠정실적, 전년 발표일 {r['rcept_dt'].month}월 {r['rcept_dt'].day}일. 올해 일정 미정",
                  {"d": None, "name": at[r["symbol"]]["name"], "last": r["rcept_dt"].isoformat(), "what": "잠정실적", "id": r["rcept_no"]},
                  as_of=r["rcept_dt"], got_at=r["received_at"], who=at[r["symbol"]], basis="est", link=(DART, filings.URL.format(r["rcept_no"])))
            for r in sorted(rows, key=lambda r: r["rcept_dt"])]


# ───────────── 주의 종목 ─────────────
def limits(conn, who: list[dict], start: datetime) -> list[dict]:
    """지난 요약 뒤에 새로 걸리거나 풀린 거래 제한"""
    out = []
    for w in who:
        r = conn.execute("SELECT * FROM restriction WHERE symbol = %s ORDER BY id DESC LIMIT 1", (w["symbol"],)).fetchone()
        if r is None or r["checked_at"] < start:
            continue
        link = next((RULES[x] for x in r["reasons"] if x in RULES), ("한국거래소 공시채널", KIND))
        what = f"거래 제한: {', '.join(r['reasons'])}" if r["blocked"] else "거래 제한 해제"
        out.append(_line("care", f"{w['name']}: {what}", {"name": w["name"], "what": what, "reasons": r["reasons"], "on": r["blocked"], "id": r["id"]},
                         as_of=r["checked_at"].astimezone(KST).date(), got_at=r["checked_at"], who=w, link=link))
    return out


def exposures(conn, who: list[dict], day: date, fresh: set[str]) -> list[dict]:
    """밤사이 움직인 요소 가운데 종목마다 가장 크게 닿는 것 하나. 닮은 요소를 더하면 두 번 세므로 더하지 않는다."""
    rows = conn.execute("SELECT s.*, r.as_of, r.at AS tested FROM factor_stock s JOIN factor_run r ON r.id = s.run_id "
                        "WHERE run_id = (SELECT max(id) FROM factor_run) AND symbol = ANY(%s)", ([w["symbol"] for w in who],)).fetchall()
    if not rows:
        return []
    x, at, out = factors.moves(conn, day), {w["symbol"]: w for w in who}, []
    for r in rows:
        found = []
        for d in factors.sensitivity(conn, r):
            drv = cat.DRIVER[d["id"]]
            if d["mark"] != "확인" or not d["hypo"] or not drv.before or not set(drv.series) & fresh or x.get(d["id"]) is None:
                continue
            k = x[d["id"]] / factors.size_of(drv)
            found.append((d["effect"] * k, abs(d["err"] * k), d, x[d["id"]] if drv.diff else math.expm1(x[d["id"]])))
        if not found:
            continue
        effect, err, d, move = max(found, key=lambda f: abs(f[0]))
        if abs(effect) < FELT or abs(effect) <= err:
            continue
        w = at[r["symbol"]]
        shown = f"{'+' if move > 0 else '−'}{abs(move):.2f}%p" if d["diff"] else factors.pct(move)
        out.append((abs(effect), _line(
            "care", f"{w['name']}: 밤사이 {d['name']} {shown}. 과거 같은 변동 시 평균 {factors.pct(effect)} (오차 ±{err * 100:.2f}%p)",
            {"name": w["name"], "driver": d["name"], "move": num(move, 6), "diff": d["diff"], "effect": num(effect, 6), "err": num(err, 6), "hypo": d["hypo"]},
            as_of=r["as_of"], got_at=r["tested"], who=w, basis="est", link=("영향 요인 검증", f"#/factors/{quote(d['hypo'], safe='')}"))))
    return [x for _, x in sorted(out, key=lambda o: -o[0])[:CARES]]


# ───────────── 바뀐 영향 관계 ─────────────
def relations(conn, who: list[dict], since: date, day: date) -> list[dict]:
    group = {r["symbol"]: r["grp"] for r in conn.execute("SELECT symbol, grp FROM factor_stock WHERE run_id = (SELECT max(id) FROM factor_run)")}
    out = []
    for x in factors.changes(conn, 60) if conn.execute("SELECT 1 FROM factor_run LIMIT 1").fetchone() else []:
        if x["as_of"] < since or x["now"] == x["was"]:
            continue
        # '약해짐'은 매일 점검에서 날마다 다시 나온다. 이미 알린 상태면 넣지 않는다
        old = conn.execute("SELECT body->>'now' AS now FROM brief_line WHERE part = 'relation' AND body->>'id' = %s AND day < %s ORDER BY day DESC, version DESC LIMIT 1",
                           (x["id"], day)).fetchone()
        if old and old["now"] == x["now"]:
            continue
        near = [w["name"] for w in who if group.get(w["symbol"]) and group[w["symbol"]] == x["target"]]
        out.append(_line("relation", f"{x['name']}: {cat.SHOWN[x['was']]} → {cat.SHOWN[x['now']]}. {x['reason']}",
                         {"id": x["id"], "name": x["name"], "was": x["was"], "now": x["now"], "reason": x["reason"], "near": near},
                         as_of=x["as_of"], got_at=x["at"], basis="est", link=("영향 요인 검증", f"#/factors/{quote(x['id'], safe='')}")))
    out.sort(key=lambda x: not x["body"]["near"])       # 내 종목의 업종과 이어진 것부터
    return out[:CHANGES]


# ───────────── 화면 ─────────────
def sentences(lines: list[dict]) -> list[dict]:
    """해외 시장을 한두 줄로. 같은 쪽으로 움직인 것끼리 묶고, 까닭은 적지 않는다."""
    at = {x["body"].get("id"): x for x in lines if x["part"] == "market" and x["body"].get("id")}
    out = []
    for ids in SAID:
        ways: dict[str, list[dict]] = {}
        for x in (at[i] for i in ids if i in at):
            ways.setdefault(moved(x["body"]["change"], x["body"]["diff"], "", "보합").split()[-1], []).append(x)
        said = [", ".join(f"{x['body']['name']} {moved(x['body']['change'], x['body']['diff'], '').rsplit(' ', 1)[0]}" if way != "보합" else x["body"]["name"] for x in rows) + f" {way}"
                for way, rows in ways.items()]
        if said:
            out.append({"text": ". ".join(said), "nos": [x["no"] for rows in ways.values() for x in rows]})
    return out


def view(conn, now: datetime, day: date | None = None) -> dict:
    now = now.astimezone(KST)
    days = [r["day"] for r in conn.execute("SELECT DISTINCT day FROM brief WHERE day <= %s ORDER BY 1 DESC LIMIT 20", (now.date(),))]
    try:
        due = cal.get(conn, now.date())["is_open"] and now.time() >= READY
    except cal.CalendarGap:
        due = False
    out = {"days": days, "late": due and now.date() not in days, "brief": None}
    b = _latest(conn, day or (days[0] if days else now.date()))
    if b is None:
        return out
    held = {(w["us"], w["symbol"]) for w in b["meta"]["mine"] if w["held"]}
    lines = [{k: x[k] for k in ("no", "part", "basis", "symbol", "us", "as_of", "url", "place", "body")} | {
        "got_at": x["got_at"].astimezone(KST), "held": (x["us"], x["symbol"]) in held} for x in _lines(conn, b)]
    said = filings.words(conn, [filings.name_key(x["body"]["title"]) for x in lines if x["part"] == "filing"])
    for x in lines:                    # 정해 둔 말이 없는 이름에만 AI의 풀이를 붙인다
        if x["part"] == "filing" and not filings.known(x["body"]["title"]) and (word := said.get(filings.name_key(x["body"]["title"]))):
            x["body"] = x["body"] | {"plain": f"{x['body']['plain']}. {word}" if x["body"]["plain"] else word, "by_ai": True}
    names = {w["symbol"]: w["name"] for w in b["meta"]["mine"] if not w["us"]}
    news = conn.execute("SELECT at, title, provider, symbols FROM news_title WHERE symbols && %s AND at >= %s AND at <= %s ORDER BY at DESC LIMIT 60",
                        ([*names], datetime.combine(b["since"], time(), KST), b["at"])).fetchall()
    return out | {"brief": {
        "day": b["day"], "version": b["version"], "at": b["at"].astimezone(KST), "since": b["since"], "today": b["day"] == now.date(),
        "watching": len(b["meta"]["mine"]), **{k: b["meta"][k] for k in ("missing", "failed", "minor", "account", "until", "closed", "hours")},
        "parts": [{"id": k, "name": name, "lines": [x for x in lines if x["part"] == k]} for k, name in PARTS.items()],
        "note": sentences(lines),
        "news": [{"at": n["at"].astimezone(KST), "title": n["title"], "from": n["provider"], "names": [names[s] for s in n["symbols"] if s in names][:3]} for n in news]}}


def show(conn, day: date) -> bool:
    """명령줄에서 읽는 요약"""
    b = _latest(conn, day)
    if b is None:
        print("오늘은 아침 요약이 없습니다")
        return False
    lines = _lines(conn, b)
    print(f"{b['day']} 아침 요약 {b['version']}판, {b['at'].astimezone(KST):%H:%M}. {b['since']}부터 새로 나온 것")
    for k, name in PARTS.items():
        rows = [x for x in lines if x["part"] == k]
        print(f"\n[{name}]" + ("" if rows else " 없음"))
        for x in rows:
            print(f"  {x['text']}\n    {x['place']}, {x['as_of']} 기준: {x['url']}")
    for title, rows in (("아직 나오지 않은 값", [m["name"] for m in b["meta"]["missing"]]), ("받지 못한 것", b["meta"]["failed"])):
        if rows:
            print(f"\n{title}: {', '.join(rows)}")
    return True


# ───────────── 끝내도 되는지 ─────────────
def verify(conn, now: datetime, days: int = 20) -> bool:
    """통과 기준: 20거래일 동안 틀린 숫자 0건, 링크 없는 줄 0건, 06:50까지 완성"""
    now = now.astimezone(KST)
    last = now.date() if now.time() >= READY else now.date() - timedelta(days=1)
    want = cal.open_days(conn, last - timedelta(days=days * 2 + 20), last)[-days:]
    good = wrong = bare = fixed = 0
    for d in want:
        rows = conn.execute("SELECT * FROM brief WHERE day = %s ORDER BY version", (d,)).fetchall()
        lines = [x for b in rows for x in _lines(conn, b)]
        states = [_check(conn, x) for x in lines]
        n = {"wrong": states.count("틀림"), "fixed": states.count("고쳐짐"), "bare": sum(not (x["url"] and x["as_of"] and x["got_at"]) for x in lines)}
        first = rows[0]["at"].astimezone(KST) if rows else None
        ready = first is not None and first <= datetime.combine(d, READY, KST)
        good, wrong, bare, fixed = good + ready, wrong + n["wrong"], bare + n["bare"], fixed + n["fixed"]
        print(f"  {d} {f'{first:%H:%M}' if first else '없음 '} {'제때' if ready else '늦음'}, {len(lines)}줄, 원본과 다른 줄 {n['wrong']}개" +
              (f", 뒤에 원본이 고쳐진 줄 {n['fixed']}개" if n["fixed"] else ""))
    print(f"  → 제때 {good}/{days}거래일, 원본과 다른 줄 {wrong}개, 링크 없는 줄 {bare}개")
    b = conn.execute("SELECT * FROM brief ORDER BY day DESC, version DESC LIMIT 1").fetchone()
    if b:
        print("\n받은 값 자체가 맞는지는 눈으로 확인합니다. 마지막 요약에서 고른 세 줄:")
        for x in [x for x in _lines(conn, b) if x["part"] in ("market", "schedule")][:: 4][:3]:
            print(f"  {x['text']} ({x['as_of']})\n    {x['url']}")
    done = good >= days and not wrong and not bare
    print("\n② 아침 요약을 끝내도 됩니다." if done else "\n아직 끝나지 않았습니다.")
    return done


def _check(conn, x: dict) -> str:
    """저장한 줄을 원본에서 다시 읽는다. 저장할 때의 원본과 다르면 '틀림', 그 뒤에 원본이 정정됐으면 '고쳐짐'"""
    b = x["body"]
    if x["part"] == "market" and not x["us"]:
        want = {x["as_of"]: b["value"], date.fromisoformat(b["prev_d"]): b["prev"]}
        rows = conn.execute("SELECT obs_date, value::float8 AS v, received_at <= %s AS then FROM macro_raw WHERE series = %s AND obs_date = ANY(%s) ORDER BY revision",
                            (x["got_at"], b["id"], [*want])).fetchall()
        then, now = {r["obs_date"]: r["v"] for r in rows if r["then"]}, {r["obs_date"]: r["v"] for r in rows}
        same = then == want and math.isclose(_change(b["value"], b["prev"], b["diff"]), b["change"], abs_tol=1e-9)
        return "틀림" if not same else "맞음" if now == want else "고쳐짐"
    if x["part"] == "market":              # 미국 일봉은 덮어쓰므로 그때의 원본이 없다. 액면분할이면 지난 값이 모두 바뀐다
        r = conn.execute("SELECT bars FROM us_bars WHERE symbol = %s", (x["symbol"],)).fetchone()
        now = {k[0]: k[4] for k in r["bars"]} if r else {}
        return "맞음" if now.get(x["as_of"].isoformat()) == b["value"] and now.get(b["prev_d"]) == b["prev"] else "고쳐짐"
    if x["part"] == "filing" or b.get("what") == "잠정실적":
        r = conn.execute("SELECT * FROM disclosure WHERE rcept_no = %s AND symbol = %s", (b["id"], x["symbol"])).fetchone()
        return "맞음" if r and r["rcept_dt"] == x["as_of"] and b.get("title", r["report_nm"].strip()) == r["report_nm"].strip() else "틀림"
    if x["part"] == "schedule":
        r = conn.execute(f"SELECT * FROM {'cash_dividend' if b['table'] == 'cash_dividend' else 'corp_schedule'} WHERE id = %s", (b["id"],)).fetchone()
        dates = {str(r["ex_date"]), str(r.get("pay_date"))} if r else set()
        return "맞음" if b["d"] in dates and num(r.get("amount")) == b.get("amount") else "틀림"
    return "맞음"
