"""급락으로 끝난 예측을 읽는 AI. 코드가 만든 비교표를 읽고, 모자라면 비교와 사례를 더 청해 보고, 여섯 질문에 답하고, 새 자료로 시험할 가설을 고른다.

- 숫자와 판정은 코드의 것이다. AI가 비교를 더 할수록 문턱이 높아지고, 등급은 마지막에 한 비교까지 모두 넣어 매긴다.
- 보내는 것은 이름을 뺀 사례와 비율뿐이다. 종목 이름과 코드, 예측한 날짜, 보유 종목, 금액은 보내지 않는다.
- 가설은 이미 본 자료에서 고른 것이라 증거가 아니다. 사람이 채택하면 그 뒤에 쌓인 자료로 한 번 시험한다.
"""

import json
import re
from typing import Literal

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError

from ..brain import gate, llm
from ..brain.agent import NUMBER
from ..brain.why import FORBID, SURE
from ..jobs import Collector
from . import cases, store
from .config import MODELS, BadPlan

VERSION = "sim-2"
BUDGET, ROUNDS, SECONDS, WAIT, MAX_TOKENS = 0.50, 10, 300, 180, 8_000
MORE = 20                      # AI가 더 해 볼 수 있는 비교의 수
MAX_IDEAS, MAX_NEEDS = 3, 3
LONG = 250
QUESTIONS = {"info": "놓친 정보", "industry": "실패가 반복된 업종", "filing": "공시 반영 시점", "foreign": "외국인 수급 과대평가", "market": "시장 상황 변화", "new": "추가로 필요한 정보"}
NONE = "자료 없음"
ENOUGH, SHORT = "지금 정보로 일부 구분", "지금 정보로 구분 불가"      # '추가로 필요한 정보'의 판정

SYSTEM = """당신은 한국 주식 예측 모델의 실패를 살피는 분석가입니다. 모델이 이익 확률을 높게 보아 고른 종목(시점마다 상위 10%) 가운데 크게 내린 것(급락)을 코드가 모았습니다. 왜 틀렸는지 여섯 질문에 답하고, 새 자료로 시험할 가설을 고르세요.

자료를 읽는 법
- comparisons의 한 줄은 조건에 드는 선정과 나머지 선정의 급락 비율입니다. grade는 코드의 판정입니다. '뚜렷함'은 함께 해 본 비교의 수까지 넣어도 우연으로 보기 어려운 것, '약한 징후'는 하나만 보면 달라 보이지만 여럿을 해 보면 우연히도 나오는 것, '근거 없음'은 차이가 확인되지 않은 것입니다.
- known_later가 true인 줄은 예측한 날에는 알 수 없던 일입니다. 가설로 쓸 수 없습니다.
- 도구로 조건을 더 견주거나 이름을 뺀 사례를 볼 수 있습니다. 비교를 할 때마다 모든 줄의 q가 커지므로 까닭을 설명할 수 있는 것만 해 보세요. 사례 몇 개는 증거가 아니라 다음에 견줄 것을 떠올리는 재료입니다.
- 많이 움직이는 종목은 급등도 급락도 잦습니다. 변동성이나 변동폭으로만 갈렸다면 놓친 정보라기보다 종목의 성격일 수 있습니다. 변동성이 비슷할 때도 차이가 남는지 조건을 더해 보세요.

답을 적는 법
- answers: 질문마다 하나씩, 여섯 개 모두.
  info: 예측한 날 이미 알 수 있던 정보 가운데 급락을 가르는 것이 있었는가
  industry: 특정 업종에서 급락이 되풀이됐는가
  filing: 공시가 늦게 반영됐는가. 예측 뒤에 나온 공시와, 예측 전에 이미 있던 공시를 나눠 보세요
  foreign: 외국인 순매수가 많은 종목을 지나치게 좋게 보았는가
  market: 시장 상황이 바뀌었거나 특정한 상황에 급락이 몰렸는가
  new: 지금 입력에 없는 정보가 필요한가
- nos: 답의 근거가 된 비교 번호. 그 질문에 맞는 줄이어야 합니다. text의 숫자는 그 줄에 있는 것만 그대로 옮기고 새로 계산하지 마세요. 사례의 숫자는 옮기지 마세요.
- grade가 '뚜렷함'이 아니면 뚜렷하다, 분명하다, 확인됐다고 쓰지 마세요. 근거가 없다고 적는 것은 좋은 답입니다.
- needs: 지금 입력에 없지만 급락을 가르는 데 도움이 될 자료 최대 3개. inputs에 있는 것은 쓰지 마세요. 없으면 빈 목록이 맞습니다.
- ideas: 새 자료로 시험할 가설 최대 3개. '이 조건이면 급락이 더 잦다'는 뜻입니다. no는 비교 번호이고, 급락이 더 잦으면서 grade가 '근거 없음'이 아닌 줄만 됩니다. why는 그럴듯한 까닭, other는 우연이나 다른 설명입니다. 까닭을 설명할 수 없으면 내지 마세요. 빈 목록도 좋은 답입니다. 많이 낼수록 하나하나의 문턱이 높아집니다.
- summary: 전체를 한두 문장으로.
- 함께 나타난 것을 '때문에', '원인'이라고 쓰지 마세요. 사거나 팔라는 말, 앞으로의 주가도 쓰지 마세요.
- 증권사 보고서의 요약처럼 명사로 끝내고, 문장이 꼭 필요하면 '~했습니다'로 맺으세요. 처음 보는 사람도 알 수 있는 말로, 하나에 120자 안팎으로 쓰세요."""


class Reason(BaseModel):
    question: Literal["info", "industry", "filing", "foreign", "market", "new"]
    text: str
    nos: list[int]


class Need(BaseModel):
    name: str
    why: str


class Guess(BaseModel):
    no: int
    why: str
    other: str


class Reply(BaseModel):
    summary: str
    answers: list[Reason]
    needs: list[Need]
    ideas: list[Guess]


class Condition(BaseModel):
    field: str = Field(description="comparisons의 conditions에 나온 field 그대로")
    side: str = Field(description="comparisons에 나온 것과 같은 말. 숫자 정보는 높음이나 낮음, 공시와 신호는 최근이나 없음, 그 밖은 해당이나 아님, 업종·규모·시장 상황은 그 이름")


class Compare(BaseModel):
    """조건 한 개에서 세 개를 함께 만족하는 선정과 나머지의 급락 비율을 견줍니다. 시장 상황을 다른 조건과 함께 쓰면 그런 날만 남겨 견줍니다."""
    conditions: list[Condition] = Field(min_length=1, max_length=3)


class Cases(BaseModel):
    """이름을 뺀 사례를 시기에 고르게 뽑아 보여 줍니다. 급락과 이익을 번갈아 보면 무엇이 다른지 떠올리기 쉽습니다."""
    kind: Literal["급락", "이익"]
    conditions: list[Condition] = Field(max_length=2)
    count: int = Field(ge=1, le=10)


TOOLS = {"compare": Compare, "cases": Cases}


def tool_specs() -> list[dict]:
    return [{"name": k, "description": t.__doc__, "input_schema": t.model_json_schema()} for k, t in TOOLS.items()]


class Case:
    """실험 하나를 읽는 동안의 비교표와 AI에게 보인 것"""

    def __init__(self, conn, run_id: int):
        r = conn.execute("SELECT summary, before FROM sim_run WHERE id = %s", (run_id,)).fetchone()
        f = conn.execute("SELECT body FROM sim_result WHERE run_id = %s AND part = 'failures'", (run_id,)).fetchone()["body"]
        self.model, self.h = f["model"], f["h"]
        self.board = cases.Board({f"case:{k}": store.array(conn, run_id, f"case:{k}") for k in cases.KEYS}, self.h, r["before"])
        self.board.start()
        self.board.judge()
        self.first = len(self.board.rows)
        self.head = {"points": r["summary"]["points"], "model": MODELS[self.model][0], "days_ahead": self.h, "crash_means": f"{self.h}거래일 수익률 {cases.BIG:.0%} 이하", **self.board.total()}

    def show(self, r: dict) -> dict:
        out = {"no": r["no"], "what": r["label"], "picked": r["n"], "crashed_percent": None if r["rate"] is None else cases._pct(r["rate"]),
               "others_percent": None if r["rest"] is None else cases._pct(r["rest"]), "q": None if r["p"] is None else round(r["q"], 3), "grade": r["grade"]}
        return out | ({"known_later": True} if r["after"] else {"conditions": [{"field": c["field"], "side": c["side"]} for c in r["conds"]]})

    def payload(self) -> dict:
        return {"experiment": self.head, "comparisons": [self.show(r) for r in self.board.rows], "grades": {QUESTIONS[q]: self.grade(q) for q in QUESTIONS},
                "inputs": [cases.dataset.label(n) for n in self.board.names]}

    # ───────────── 도구 ─────────────
    def call(self, name: str, given: dict) -> str:
        if name not in TOOLS:
            raise ValueError(f"없는 도구입니다: {name}")
        try:
            x = TOOLS[name].model_validate(given)
        except ValidationError as e:
            raise ValueError(f"입력이 맞지 않습니다: {e.errors()[0]['msg']}") from None
        conds = [self.board.cond(c.field, c.side) for c in x.conditions]
        if len({c["field"] for c in conds}) < len(conds):
            raise ValueError("같은 정보를 두 번 쓸 수 없습니다")
        if isinstance(x, Cases):
            return json.dumps(self.board.cases(x.kind, conds, x.count), ensure_ascii=False)
        before = len(self.board.rows)
        if before - self.first >= MORE:
            raise ValueError(f"비교는 {MORE}번까지입니다. 지금까지의 결과로 답하세요")
        r = self.board.add(conds)
        self.board.judge()
        return json.dumps({**self.show(r), "compared_so_far": len(self.board.rows), "note": "이미 있는 비교" if len(self.board.rows) == before else "함께 해 본 비교가 늘어 앞의 q도 커짐"}, ensure_ascii=False)

    # ───────────── 판정과 검사 ─────────────
    def about(self, q: str, r: dict) -> bool:
        """그 질문의 근거로 댈 수 있는 줄"""
        on = {c["field"] for c in r["conds"]}
        if q == "info":
            return bool(on) and any(f not in ("업종", cases.PHASE) for f in on)
        if q == "industry":
            return "업종" in on
        if q == "filing":
            return r["after"] == "late" or any(f.startswith("ev_") for f in on)
        if q == "foreign":
            return any(f.startswith("frgn_") for f in on)
        return q == "new" or r["after"] == "shift" or cases.PHASE in on

    def grade(self, q: str) -> str:
        """질문의 판정. 급락이 더 잦은 쪽만 세고, 외국인 수급은 많이 산 쪽에서 더 잦아야 과대평가다."""
        if q == "new":
            return ENOUGH if any(r["grade"] == cases.GRADES[2] and r["b"] > 0 and not r["after"] for r in self.board.rows) else SHORT
        rows = [r for r in self.board.rows if self.about(q, r) and r["p"] is not None]
        if not rows:
            return NONE
        good = [r for r in rows if r["b"] > 0 and (q != "foreign" or any(c["field"].startswith("frgn_") and c["side"] == "높음" for c in r["conds"]))
                and (q != "filing" or r["after"] or any(c["field"].startswith("ev_") and c["side"] == "최근" for c in r["conds"]))]
        return max((r["grade"] for r in good), key=cases.GRADES.index, default=cases.GRADES[0])

    def check(self, out: Reply) -> list[str]:
        """어긴 규칙. 비어 있으면 저장한다."""
        self.board.judge()
        row, bad = {r["no"]: r for r in self.board.rows}, []
        if sorted(a.question for a in out.answers) != sorted(QUESTIONS):
            bad.append("answers에는 여섯 질문이 하나씩 있어야 합니다")
        for a in out.answers:
            name, grade = QUESTIONS[a.question], self.grade(a.question)
            if wrong := [n for n in a.nos if n not in row or not self.about(a.question, row[n])]:
                bad.append(f"{name}: 이 질문의 근거로 쓸 수 없는 번호 {wrong}")
                continue
            if not a.nos and any(self.about(a.question, r) for r in row.values()):
                bad.append(f"{name}: 근거가 된 비교 번호가 없습니다")
            sure = grade == cases.GRADES[2] if a.question != "new" else any(row[n]["grade"] == cases.GRADES[2] for n in a.nos)
            bad += self._text(name, a.text, [row[n] for n in a.nos], sure, f" (코드의 판정은 '{grade}')")
        everything = [*row.values()]
        bad += self._text("summary", out.summary, everything, any(r["grade"] == cases.GRADES[2] for r in everything))
        if len(out.needs) > MAX_NEEDS or len(out.ideas) > MAX_IDEAS:
            bad.append(f"needs와 ideas는 {MAX_NEEDS}개까지입니다")
        for x in out.needs:
            bad += self._text(f"needs {x.name}", f"{x.name} {x.why}", everything, True)
            if not 0 < len(x.name.strip()) <= 40:
                bad.append("needs의 name은 40자까지입니다")
        for x in out.ideas:
            r = row.get(x.no)
            if r is None or r["after"] or r["p"] is None or r["b"] <= 0 or r["grade"] == cases.GRADES[0]:
                bad.append(f"ideas {x.no}번: 급락이 더 잦고 예측한 날 알 수 있으며 근거가 있는 비교만 가설로 쓸 수 있습니다")
                continue
            bad += self._text(f"ideas {x.no}번 why", x.why, [r], r["grade"] == cases.GRADES[2]) + self._text(f"ideas {x.no}번 other", x.other, [r], True)
        if len({x.no for x in out.ideas}) < len(out.ideas):
            bad.append("같은 비교를 두 번 가설로 냈습니다")
        return bad

    def _text(self, where: str, text: str, rows: list[dict], sure: bool, more: str = "") -> list[str]:
        said = json.dumps([self.head, *({**self.show(r), "conditions": None} for r in rows)], ensure_ascii=False)
        known, bad = set(NUMBER.findall(said)), []
        if not 0 < len(text.strip()) <= LONG:
            bad.append(f"{where}: 1~{LONG}자로 적어야 합니다")
        if wrong := [n for n in NUMBER.findall(text) if n not in known]:
            bad.append(f"{where}: 근거로 댄 비교에 없는 숫자 {', '.join(wrong[:3])}")
        plain = RATE.sub("비율", text)                 # "상황에 따른 급락 비율"은 원인을 말한 것이 아니다
        if m := FORBID.search(plain) or SURE.search(plain):
            bad.append(f"{where}: 쓸 수 없는 말 '{m[0]}'")
        if not sure and (m := CLAIM.search(text)):
            bad.append(f"{where}: 뚜렷한 근거가 없는데 '{m[0]}'이라고 적었습니다{more}")
        return bad

    def body(self, out: Reply) -> dict:
        """화면에 보일 것. 판정은 코드가, 글은 AI가 쓴 것이다."""
        used = {n for a in out.answers for n in a.nos}
        text = {a.question: a for a in out.answers}
        return {"version": VERSION, "model": self.model, "h": self.h, "limit": cases.BIG, "total": self.board.total(), "tested": len(self.board.rows), "asked": len(self.board.rows) - self.first,
                "summary": out.summary.strip(), "answers": [{"id": q, "name": name, "grade": self.grade(q), "text": text[q].text.strip(), "nos": text[q].nos} for q, name in QUESTIONS.items()],
                "rows": [{k: r[k] for k in ("no", "label", "n", "rate", "rest", "q", "grade")} | {"later": bool(r["after"])} for r in self.board.rows if r["no"] in used],
                "needs": [{"name": x.name.strip(), "why": x.why.strip()} for x in out.needs]}


RATE = re.compile(r"급락 ?(?:비율|건수|사례|빈도|차이)")
# 아니라는 말은 괜찮다: 뚜렷하지 않음, 확인되지 않음
CLAIM = re.compile(r"(?:뚜렷|분명|확실|명확)(?![^.,]{0,20}(?:않|못|없))|(?:확인|입증|증명)(?:됐|됨|되었|했|된 )")


def refuse(conn, run_id: int) -> str | None:
    """읽을 수 없는 까닭"""
    r = conn.execute("SELECT kind, status FROM sim_run WHERE id = %s", (run_id,)).fetchone()
    if r is None or r["kind"] != "RESEARCH" or r["status"] != "DONE":
        return "끝난 연구 실험이 아님"
    if store.note(conn, run_id):
        return "분석은 실험마다 한 번. 다시 하면 우연히 맞는 비교를 고르게 됨"
    if not conn.execute("SELECT 1 FROM sim_pred WHERE run_id = %s AND part = 'case:t'", (run_id,)).fetchone():
        return f"사례 자료 없음. 고른 예측이 모자라거나 최근 {store.KEEP}개 실험이 아님"
    return None


def after(c: Collector, run_id: int, auto: bool = False) -> str | None:
    """작업으로 돌리고 실패한 까닭을 돌려준다. auto는 실험이 끝나 저절로 부르는 것이다. 그때는 읽을 만한 차이가 있을 때만 부른다."""
    if not c.settings.llm_model:
        return "AI 설정 없음 (LLM_MODEL)"
    if no := refuse(c.conn, run_id):
        return no
    said, why = {}, "화면이나 명령으로 요청"
    if auto:
        rows = Case(c.conn, run_id).board.rows
        if not (n := sum(r["grade"] != cases.GRADES[0] for r in rows)):
            gate.note(c.conn, "실험", f"sim:{run_id}", "규칙", f"비교 {len(rows)}가지에서 차이 미확인")
            return f"비교 {len(rows)}가지에서 급락을 가르는 차이 미확인. 필요하면 직접 요청"
        why = f"차이가 보이는 비교 {n}가지"

    def work() -> dict:
        try:
            return read(c.conn, c.settings, run_id, why=why)
        except llm.OverBudget as e:
            said["why"] = f"AI 비용 한도 도달. {e}"
            raise
        except llm.Discarded:
            said["why"] = "AI의 답이 검사를 통과하지 못해 버림"
            raise

    return None if c.run("sim_agent", c.today, work) else said.get("why", "AI 요청 실패. 작업 기록 확인 필요")


def read(conn, settings, run_id: int, api=None, why: str = "직접 요청") -> dict:
    if no := refuse(conn, run_id):
        raise BadPlan(no)
    x = Case(conn, run_id)
    who, out = llm.converse(conn, settings, api or llm.client(settings).with_options(timeout=WAIT), kind="실험", version=VERSION, system=SYSTEM, text=json.dumps(x.payload(), ensure_ascii=False),
                            reply=Reply, tools=tool_specs(), call=x.call, check=x.check, max_tokens=MAX_TOKENS, budget=BUDGET, rounds=ROUNDS, seconds=SECONDS, detail={"sim": run_id},
                            about=f"sim:{run_id}", why=why)
    return keep(conn, run_id, who, x, out)


def keep(conn, run_id: int, who: int, x: Case, out: Reply) -> dict:
    row = {r["no"]: r for r in x.board.rows}
    with conn.transaction():
        conn.execute("INSERT INTO sim_note (run_id, agent_run_id, body) VALUES (%s, %s, %s)", (run_id, who, Jsonb(x.body(out))))
        for g in out.ideas:
            r = row[g.no]
            conn.execute("INSERT INTO sim_idea (run_id, agent_run_id, conds, label, why, other, found) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                         (run_id, who, Jsonb(sorted(r["conds"], key=lambda c: (c["field"], c["side"]))), r["label"], g.why.strip(), g.other.strip(), Jsonb({k: r[k] for k in ("n", "rate", "rest", "b", "p", "q", "grade")})))
    return {"tested": len(x.board.rows), "ideas": len(out.ideas), "agent_run": who}
