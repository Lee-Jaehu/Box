"""아침 요약의 문장. 저장해 둔 줄을 이어 적게만 하고, 줄 번호를 대지 않은 문장과 줄에 없는 숫자는 버린다.

무엇을 갖고 있는지는 보내지 않는다. 보유 종목과 관심종목에 거래가 많은 종목을 더해 늘 30개를 채우고, 순서를 섞고, 어느 쪽인지 적지 않는다.
미국 종목, 일정, 거래 제한, 종목마다의 민감도처럼 내 종목만 있는 줄은 아예 보내지 않는다.
"""

import json
import random
import re
from datetime import date

from pydantic import BaseModel

from .. import brief, filings, views
from ..jobs import Collector
from . import llm
from .agent import NUMBER, usable_text

VERSION = "brief-2"
MAX_TOKENS, TRIES, WAIT = 6_000, 2, 90        # WAIT: 답을 기다리는 초. 06:50을 넘기지 않게 한다
CAUSE = re.compile(r"때문|덕분|탓|영향|여파|힘입어|따라서|(?:올라|내려|늘어|줄어|떨어져)서")
FORESEE = re.compile(r"전망|예상|기대|우려|것 같|보일|오를|내릴|호재|악재|긍정|부정적")
UP, DOWN = re.compile(r"올랐|오르|올라|상승|높아"), re.compile(r"내렸|내리|내려|하락|낮아|떨어")

SYSTEM = """당신은 한국 투자자가 아침에 읽는 요약을 다듬습니다. 숫자와 사실은 코드가 이미 줄마다 적었습니다. 줄을 읽기 좋게 이어 적기만 하세요.

1. market: 밤사이 시장을 세 문장 이내로. lines의 M과 R 줄만 씁니다.
   - 한 문장에는 같은 쪽으로 움직인 것만 묶으세요. 오른 것과 내린 것은 문장을 나누세요.
   - 많이 움직인 것부터 고르세요. 모두 적을 필요는 없습니다.
2. stocks: 공시(F 줄)가 있는 종목마다 한 문장. 그 종목의 줄만 씁니다. 공시 이름을 처음 보는 사람도 알 수 있게 풀어 적으세요. 이름만으로 알 수 없는 것은 짐작하지 마세요.

지킬 것
- 문장마다 refs에 근거로 쓴 줄의 번호를 모두 적으세요. 번호가 없는 문장은 버려집니다.
- 숫자는 근거로 댄 줄에 있는 것만 그대로 쓰세요. 반올림하거나 새로 계산하지 마세요.
- 왜 움직였는지, 앞으로 어떻게 될지, 좋은지 나쁜지 적지 마세요. 사거나 팔라는 말도 쓰지 마세요.
- 증권사 시황처럼 간결하게 쓰세요. '나스닥 종합 1.20%, S&P500 0.80% 하락'처럼 명사로 끝내고, 문장이 꼭 필요하면 '~했습니다'로 맺으세요. '~해요'체는 쓰지 않습니다. 하나에 100자 안팎으로 쓰세요."""


class Sentence(BaseModel):
    text: str
    refs: list[str]


class StockNote(BaseModel):
    name: str
    text: str
    refs: list[str]


class Reply(BaseModel):
    market: list[Sentence]
    stocks: list[StockNote]


def after(c: Collector, day: date) -> bool:
    """모델을 정하지 않았으면 부르지 않는다. 실패해도 숫자 요약은 이미 저장돼 있다."""
    if not c.settings.llm_model:
        return True
    b = brief._latest(c.conn, day)
    if b is None or c.conn.execute("SELECT 1 FROM brief_note WHERE day = %s AND version = %s", (day, b["version"])).fetchone():
        return True
    n = c.conn.execute("SELECT count(*) AS n FROM agent_run WHERE kind = '요약' AND detail->>'day' = %s AND detail->>'version' = %s",
                       (str(day), str(b["version"]))).fetchone()["n"]
    return True if n >= TRIES else c.run("brief_ai", day, lambda: write(c.conn, c.settings, b))


# ───────────── 보내는 것 ─────────────
def payload(conn, b: dict, pick=None) -> tuple[dict, dict[str, dict]]:
    """(보내는 자료, 줄 번호 → 우리 쪽 정보). 두 번째 것은 보내지 않는다."""
    pick = pick or random.SystemRandom()
    known, lines = {}, []
    # 저장한 순서와 번호에는 내 업종이 먼저 오고 내 종목 수만큼 건너뛴 자국이 있다. 글 순서로 다시 늘어놓고 번호를 새로 매긴다
    shared = sorted((x for x in brief._lines(conn, b) if x["part"] in ("market", "relation") and not x["symbol"]), key=lambda x: (x["part"], x["text"]))
    for i, x in enumerate(shared, 1):
        ref = f"{'M' if x['part'] == 'market' else 'R'}{i}"
        lines.append({"ref": ref, "text": x["text"]})
        known[ref] = {"no": x["no"], "text": x["text"], "symbol": None, "change": x["body"].get("change")}
    own = {w["symbol"]: w["name"] for w in b["meta"]["mine"] if not w["us"]}
    names = dict([*own.items()][:brief.MOST])
    for r in _busy(conn, b["day"], [*own], brief.MOST - len(names)):
        names[r["symbol"]] = r["name"]
    order = [*names.items()]
    pick.shuffle(order)
    # 내 종목의 공시는 요약에 실린 줄 그대로, 나머지는 같은 기간의 공시를 같은 모양으로 붙인다
    found = {x["body"]["id"]: x["no"] for x in brief._lines(conn, b) if x["part"] == "filing"}
    rows: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT rcept_no, symbol, report_nm FROM disclosure WHERE symbol = ANY(%s) AND rcept_dt BETWEEN %s AND %s ORDER BY rcept_no",
                          ([*names], b["since"], b["day"])):
        if (r["symbol"] in own and r["rcept_no"] in found) or (r["symbol"] not in own and not any(m in r["report_nm"] for m in views.MINOR)):
            rows.setdefault(r["symbol"], []).append(r)
    stocks, n = [], 0
    for s, name in order:
        mine = []
        for r in rows.get(s, []):
            n += 1
            title, plain = r["report_nm"].strip(), filings.explain(r["report_nm"])
            mine.append({"ref": f"F{n}", "title": title, **({"plain": plain} if plain else {})})
            known[f"F{n}"] = {"no": found.get(r["rcept_no"]), "text": f"{name} {title} {plain or ''}", "symbol": s, "change": None}
        stocks.append({"name": name, "filings": mine})
    return {"day": str(b["day"]), "lines": lines, "stocks": stocks}, known


def _busy(conn, day: date, skip: list[str], most: int) -> list[dict]:
    """마지막 거래일에 거래대금이 큰 종목. 내 목록을 가리는 데 쓴다."""
    return conn.execute(
        "SELECT symbol, name FROM (SELECT DISTINCT ON (symbol) symbol, name, value FROM price_raw WHERE trade_date = "
        "(SELECT max(trade_date) FROM price_raw WHERE trade_date < %s) AND name IS NOT NULL AND NOT symbol = ANY(%s) ORDER BY symbol, source, revision DESC) x "
        "ORDER BY value DESC NULLS LAST, symbol LIMIT %s", (day, skip, max(most, 0))).fetchall()


# ───────────── 받은 것 검사 ─────────────
def usable(text: str, refs: list[str], known: dict[str, dict]) -> bool:
    if not refs or any(r not in known for r in refs):
        return False
    said = " ".join(known[r]["text"] for r in refs)
    if not usable_text(text, set(NUMBER.findall(said)), 180) or CAUSE.search(text) or FORESEE.search(text):
        return False
    moves = [known[r]["change"] for r in refs if known[r]["change"] is not None]
    up, down = any(m > 0 for m in moves), any(m < 0 for m in moves)
    if up and down:                    # 무엇이 오르고 무엇이 내렸는지 코드로 확인할 수 없다
        return False
    return not moves or not ((UP.search(text) and not up) or (DOWN.search(text) and not down))


def write(conn, settings, b: dict, api=None) -> dict:
    sent, known = payload(conn, b)
    api = (api or llm.client(settings)).with_options(timeout=WAIT)
    who, out = llm.ask(conn, settings, api, kind="요약", version=VERSION, system=SYSTEM, text=json.dumps(sent, ensure_ascii=False), reply=Reply,
                       max_tokens=MAX_TOKENS, effort="low", detail={"day": str(b["day"]), "version": b["version"]})
    market = [x for x in out.market if all(r[:1] in "MR" for r in x.refs) and usable(x.text, x.refs, known)][:3]
    stocks, asked = [], {x["name"]: {f["ref"] for f in x["filings"]} for x in sent["stocks"]}
    for x in out.stocks:
        if set(x.refs) <= asked.get(x.name, set()) and usable(x.text, x.refs, known):
            stocks.append(x)
    own = {w["symbol"] for w in b["meta"]["mine"]}
    kept = [{"symbol": known[x.refs[0]]["symbol"], "text": x.text.strip().rstrip("."), "nos": [known[r]["no"] for r in x.refs]}
            for x in stocks if known[x.refs[0]]["symbol"] in own]
    body = {"market": [{"text": x.text.strip().rstrip("."), "nos": [known[r]["no"] for r in x.refs]} for x in market], "stocks": kept}
    if market or kept:
        conn.execute("INSERT INTO brief_note (day, version, agent_run_id, body) VALUES (%s,%s,%s,%s)",
                     (b["day"], b["version"], who, brief.Jsonb(body)))
    return {"market": len(market), "stocks": len(kept), "dropped": len(out.market) + len(out.stocks) - len(market) - len(stocks)}
