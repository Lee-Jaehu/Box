"""검증 에이전트의 AI 부분. 시험이 끝난 뒤, 코드가 새로 찾은 관계의 뜻을 읽고 다음에 시험할 가설을 제안하게 한다.

새로 찾은 관계도, 달라진 상태도 없으면 부르지 않는다. 부를 때도 필요한 것만 시키고, 무엇이 달라졌는지의 요약은 코드(view.told)가 쓴다.
AI는 숫자를 만들지 않고, 상태를 바꾸지 않고, 예측에 손대지 않는다. 보내는 것은 시험 결과뿐이다.
보유 종목, 금액, 내 생각은 보내지 않는다. 받은 글은 아래 검사를 지난 것만 저장한다.
"""

import json
import re
from typing import Literal

from pydantic import BaseModel, create_model

from ..jobs import Collector
from . import catalog as cat
from . import gate, llm, run

VERSION = "factor-3"
THINK, PER_NOTE, PER_IDEA = 4_000, 350, 450            # 답의 한도: 생각에 쓸 몫, 관계 하나, 가설 하나의 토큰
MAX_NOTES, MAX_IDEAS, TRIES = 12, 5, 3
NEAR, REFUSED = 60, 20                                 # 겹치지 않게 함께 보내는 가설과 기각된 가설의 수
ADVICE = re.compile(r"사세요|파세요|매수하|매도하|사야|팔아야|추천|(?:매수|매도) ?(?:필요|유효|권고|권장|적기|기회|관점|의견)|비중 ?(?:확대|축소)")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")

SYSTEM = """당신은 한국 주식의 '영향 요인 검증'을 돕는 분석가입니다. 통계 시험은 코드가 이미 끝냈습니다. 결과를 읽고 아래를 적으세요.
"""
NOTES = """
notes: found에 있는 관계마다 하나씩, 빠짐없이.
   - why: 이 요인이 어떤 길로 주가에 닿는지 한 문장. 그럴듯한 길을 모르겠으면 빈 글자로 두세요. 억지로 만들지 마세요.
   - channel: 그 길이 수익성(이익), 성장성(앞으로의 이익), 위험(할인율), 기대(사람들의 생각), 자금(사고파는 돈) 가운데 어디인지.
   - other: 요인과 상관없이 같은 결과가 나올 수 있는 다른 설명 한 문장. 함께 움직이는 다른 값, 순서가 거꾸로인 경우, 우연을 먼저 의심하세요.
   - plausible: 길이 얼마나 그럴듯한지. 높음은 널리 알려진 사업 구조로 설명될 때만 쓰세요.
   - rejected_before가 있으면 앞의 답에서 빠졌거나 지킬 것을 어긴 관계입니다. 지킬 것을 다시 읽고 적으세요.
"""
IDEAS = """
proposals: 다음 달에 시험할 가설 최대 {most}개. 요인 하나만 쓰는 조합은 코드가 이미 모두 시험했으니, 두 가지만 낼 수 있습니다.
   - 시장 상황을 붙인 것: kind는 SENS, PRED, EVENT 가운데 하나, cond는 regimes의 코드.
   - 종목 정보 둘을 함께 쓰는 것: kind는 PAIR, driver는 "정보1*정보2", target은 "전체 종목", horizon은 5.
   driver, target, horizon, cond는 choices에 있는 것만 쓰세요. sign은 시험 전에 정하는 방향(1 또는 -1)이고, 모르면 null입니다.
   already에 있는 것은 다시 내지 마세요. refused는 이미 기각한 가설입니다. 기간만 바꿔 다시 내지 마세요.
   결과가 좋아 보이는 것을 고르지 말고, 왜 그런지 설명할 수 있는 것을 고르세요. 없으면 빈 목록이 맞습니다.
"""
RULES = """
지킬 것
- 숫자는 자료에 있는 것만 그대로 쓰고, 새로 계산하거나 어림하지 마세요.
- 함께 움직인다는 결과를 원인이라고 쓰지 마세요.
- 사거나 팔라는 말, 앞으로 오르거나 내린다는 말을 쓰지 마세요.
- 증권사 보고서의 요약처럼 간결하게 쓰세요. '수출 매출의 원화 환산액 증가'처럼 명사로 끝내고, 문장이 꼭 필요하면 '~했습니다'로 맺으세요. '~해요'체는 쓰지 않습니다. 하나에 80자 안팎으로 쓰세요."""


class Note(BaseModel):
    id: str
    why: str
    channel: Literal["수익성", "성장성", "위험", "기대", "자금"]
    other: str
    plausible: Literal["높음", "보통", "낮음"]


class Idea(BaseModel):
    kind: Literal["SENS", "PRED", "EVENT", "PAIR"]
    driver: str
    target: str
    horizon: int
    cond: str | None
    sign: Literal[-1, 1] | None
    channel: Literal["수익성", "성장성", "위험", "기대", "자금"]
    why: str
    other: str


def after_exam(c: Collector) -> bool:
    """모델을 정하지 않았으면 부르지 않는다. 할 일이 없으면 그렇다고 적고 끝낸다. 실패하면 다음 날까지 세 번 해 본다."""
    if not c.settings.llm_model or (r := pending(c.conn)) is None:
        return True
    if not (todo := need(c.conn, r))["why"]:
        gate.note(c.conn, "검증", f"exam:{r}", "변화 없음", todo["skip"])
        return True
    return c.run("factor_agent", c.today, lambda: read(c.conn, c.settings, r))


def pending(conn) -> int | None:
    """AI가 볼 것이 남은 마지막 시험. 답에서 빠진 관계가 있으면 그것만 한 번 더 묻는다."""
    r = conn.execute("SELECT max(id) AS id FROM factor_run").fetchone()["id"]
    if r is None or conn.execute("SELECT 1 FROM agent_gate WHERE kind = '검증' AND about = %s AND choice = '변화 없음'", (f"exam:{r}",)).fetchone():
        return None
    rows = _tried(conn, r)
    done = sum(x["status"] == "끝" for x in rows)
    return None if len(rows) >= TRIES or done >= 2 or (done and not _found(conn, r)) else r


def _tried(conn, run_id: int) -> list[dict]:
    return conn.execute("SELECT status, detail FROM agent_run WHERE kind = '검증' AND (detail->>'run')::bigint = %s ORDER BY id", (run_id,)).fetchall()


# ───────────── 부를 까닭 ─────────────
def _found(conn, run_id: int) -> list[dict]:
    """코드가 찾았지만 아직 아무 설명이 없는 관계. AI가 '모르겠다'고 답한 것(other만 있는 것)은 다시 묻지 않는다."""
    return conn.execute("SELECT h.*, e.* FROM factor_hypo h JOIN factor_exam e ON e.hypo_id = h.id AND e.run_id = %s "
                        "WHERE h.origin = 'SCAN' AND h.status IN ('관찰','확인') AND h.why IS NULL AND h.other IS NULL ORDER BY abs(e.whole / e.whole_se) DESC LIMIT %s",
                        (run_id, MAX_NOTES)).fetchall()


def _moved(conn, run_id: int) -> list[dict]:
    return conn.execute("SELECT hypo_id, was, now, reason FROM factor_log WHERE as_of = (SELECT as_of FROM factor_run WHERE id = %s) "
                        "AND now IN ('확인','보류') ORDER BY id LIMIT 30", (run_id,)).fetchall()


def need(conn, run_id: int) -> dict:
    """무엇을 시켜야 하나. found: 설명할 관계, ideas: 받을 가설의 수, why: 부르는 까닭(없으면 부르지 않는다)"""
    found, moved, again = _found(conn, run_id), _moved(conn, run_id), any(x["status"] == "끝" for x in _tried(conn, run_id))
    waiting = conn.execute("SELECT count(*) AS n FROM factor_hypo WHERE origin = 'AI' AND status = '제안'").fetchone()["n"]
    ideas = 0 if again or not (found or moved) else min(MAX_IDEAS, max(gate.MAX_OPEN - waiting, 0))
    why = [f"설명 없는 관계 {len(found)}건" * bool(found), f"달라진 상태 {len(moved)}건" * bool(moved and ideas)]
    return {"found": found, "moved": moved, "ideas": ideas, "again": again, "why": ("빠진 답만 재요청 · " if again else "") + ", ".join(w for w in why if w) if any(why) else "",
            "skip": f"검토를 기다리는 AI 가설 {waiting}건" if moved and not found else "새 관계와 달라진 상태 없음"}


# ───────────── 보내는 것 ─────────────
def _short(v: float) -> float:
    return float(f"{v:.3g}")


def _row(r: dict) -> dict:
    """시험 하나를 AI가 읽을 만큼 줄인 것. 크기는 화면과 같은 단위로 적는다."""
    d = r["detail"]
    out = {"id": r["id"], "relation": cat.label(r["id"]), "kind": cat.KINDS[r["kind"]], "status": cat.SHOW[r["status"]], "effect": _short(r["whole"]),
           "error": _short(r["whole_se"]), "unit": unit(r["kind"], r["driver"]), "last_250_days": _short(r["later"]), "observations": r["n"],
           "same_direction_years": f"{sum(y['b'] * r['direction'] > 0 for y in d.get('years', []))}/{len(d.get('years', []))}"}
    if r["covered"] and r["covered"] in cat.DRIVER:
        out["overlaps_with"] = cat.DRIVER[r["covered"]].name
    for key, name in (("partial", "without_other_factors"), ("before", "five_days_before"), ("within", "inside_same_industry")):
        if d.get(key):
            out[name] = _short(d[key]["b"])
    if (on := [x for x in d.get("regimes", []) if x["n"] >= 100]):
        out["by_market"] = {cat.REGIMES[x["id"]]: _short(x["b"]) for x in on}
    return out


def unit(kind: str, driver: str) -> str:
    if kind == "SENS":
        return "요소가 1%p 오를 때 수익률" if cat.DRIVER[driver].diff else "요소가 1만큼(100%) 오를 때 수익률"
    return {"PRED": "순위상관(IC)", "PAIR": "두 순위의 곱에 붙는 추가 계수", "EVENT": "시장보다 더 움직인 수익률"}[kind]


def payload(conn, run_id: int, todo: dict) -> dict:
    """설명할 관계와 고를 수 있는 이름만 보낸다. 가설을 받지 않을 때는 이름 목록도 보내지 않는다."""
    r = conn.execute("SELECT * FROM factor_run WHERE id = %s", (run_id,)).fetchone()
    out = {"exam": {"last_day": str(r["as_of"]), "tested": r["tested"], "passed": r["passed"], "expected_by_luck_at_5_percent": r["info"]["by_chance"]},
           "found": [_row(x) for x in todo["found"]]}
    if todo["again"]:
        out["rejected_before"] = True
    if not todo["ideas"]:
        return out
    missing = set(r["info"]["missing"])
    targets = [x["target"] for x in conn.execute("SELECT DISTINCT target FROM factor_hypo h JOIN factor_exam e ON e.hypo_id = h.id "
                                                 "WHERE e.run_id = %s AND kind = 'SENS' ORDER BY 1", (run_id,))]
    return out | {
        "changed": [{"relation": cat.label(x["hypo_id"]), "from": cat.SHOW[x["was"]], "to": cat.SHOW[x["now"]], "reason": x["reason"]} for x in todo["moved"]],
        "already": _near(conn, todo), "refused": [x["id"] for x in _refused(conn)[:REFUSED]],
        "choices": {
            "SENS": {"driver": {d.id: d.name for d in cat.DRIVERS if d.id not in missing}, "target": targets, "horizon": cat.SENS_H},
            "PRED": {"driver": {k: v for k, v in cat.PRED_LABEL.items() if k not in missing}, "target": [cat.STOCKS], "horizon": cat.PRED_H},
            "EVENT": {"driver": {k: v[0] for k, v in cat.EVENTS.items()}, "target": [cat.STOCKS], "horizon": cat.EVENT_H},
            "regimes": cat.REGIMES}}


def _near(conn, todo: dict) -> list[str]:
    """이미 있는 조건부 가설 가운데 이번 결과와 요인이나 대상이 겹치는 것. 나머지는 받은 뒤에 코드가 거른다."""
    ids = [x["hypo_id"] for x in (*todo["found"], *todo["moved"])]
    about = conn.execute("SELECT driver, target FROM factor_hypo WHERE id = ANY(%s)", (ids,)).fetchall()
    drivers, targets = {d for x in about for d in x["driver"].split("*")}, {x["target"] for x in about} - {cat.STOCKS}
    rows = conn.execute("SELECT id, driver, target FROM factor_hypo WHERE status <> '기각' AND (cond IS NOT NULL OR (kind = 'PAIR' AND status <> '후보')) ORDER BY id")
    return [x["id"] for x in rows if drivers & {*x["driver"].split("*")} or x["target"] in targets][:NEAR]


def _refused(conn) -> list[dict]:
    return conn.execute("SELECT id, kind, driver, target, cond FROM factor_hypo WHERE status = '기각' ORDER BY created_at DESC, id").fetchall()


# ───────────── 받은 것 검사 ─────────────
def usable_text(text: str, known: set[str], most: int = 200) -> bool:
    """자료에 없는 숫자, 사고팔라는 말, 너무 긴 글은 쓰지 않는다."""
    return 0 < len(text.strip()) <= most and not ADVICE.search(text) and all(n in known for n in NUMBER.findall(text))


def read(conn, settings, run_id: int, api=None) -> dict:
    todo = need(conn, run_id)
    sent = payload(conn, run_id, todo)
    text = json.dumps(sent, ensure_ascii=False)
    n, k = len(todo["found"]), todo["ideas"]
    # 시키는 것만 답의 틀에 넣는다. 앞의 답이 한도에서 잘렸으면 이번에는 두 배를 준다
    reply = create_model("Reply", **({"notes": (list[Note], ...)} if n else {}), **({"proposals": (list[Idea], ...)} if k else {}))
    cut = any(x["detail"].get("stop") == "max_tokens" for x in _tried(conn, run_id))
    who, out = llm.ask(conn, settings, api or llm.client(settings), kind="검증", version=VERSION, system=SYSTEM + NOTES * bool(n) + IDEAS.format(most=k) * bool(k) + RULES, text=text,
                       reply=reply, max_tokens=(THINK + PER_NOTE * n + PER_IDEA * k) * (2 if cut else 1), detail={"run": run_id}, about=f"exam:{run_id}", why=todo["why"])
    known, asked = set(NUMBER.findall(text)), {x["id"] for x in sent["found"]}
    notes, ideas, dropped = 0, [], []
    for x in getattr(out, "notes", []):
        if x.id not in asked or not usable_text(x.other, known) or (x.why.strip() and not usable_text(x.why, known)):
            dropped.append(x.id[:80])
            continue
        why = x.why.strip()
        conn.execute("UPDATE factor_hypo SET why = %s, channel = %s, other = %s, plausible = %s WHERE id = %s AND why IS NULL",
                     (why or None, x.channel if why else None, x.other.strip(), x.plausible if why else "낮음", x.id))
        asked.discard(x.id)
        notes += 1
    refused = {(x["kind"], frozenset(x["driver"].split("*")), x["target"], x["cond"]) for x in _refused(conn)}
    for p in getattr(out, "proposals", [])[:k]:
        try:
            if p.kind != "PAIR" and not p.cond:
                raise ValueError("조건이 없는 조합은 코드가 이미 시험합니다")
            if (p.kind, frozenset(p.driver.split("*")), p.target, p.cond) in refused:
                raise ValueError("기각한 가설입니다")
            if not usable_text(p.why, known) or not usable_text(p.other, known):
                raise ValueError("설명에 쓸 수 없는 말이 있습니다")
            ideas.append(run.add(conn, p.kind, p.driver, p.target, p.horizon, p.cond, p.sign, p.why, "AI", p.channel, p.other.strip()))
        except ValueError as e:
            dropped.append(f"{p.kind}:{p.driver}"[:80] + f" ({e})")
    if ideas:
        from .. import db
        db.alert(conn, "INFO", f"검증 에이전트가 가설 {len(ideas)}개를 제안했습니다. `stockdash factors list`에서 보고 정하세요")
    return {"notes": notes, "proposals": len(ideas), "dropped": dropped, "left": len(asked), "agent_run": who}
