"""검증 에이전트의 AI 부분. 시험이 끝난 뒤 한 번 불러, 코드가 찾은 관계의 뜻을 읽고 다음에 시험할 가설을 제안하게 한다.

AI는 숫자를 만들지 않고, 상태를 바꾸지 않고, 예측에 손대지 않는다. 보내는 것은 시험 결과뿐이다.
보유 종목, 금액, 내 생각은 보내지 않는다. 받은 글은 아래 검사를 지난 것만 저장한다.
"""

import json
import re
from typing import Literal

from pydantic import BaseModel

from ..jobs import Collector
from . import catalog as cat
from . import llm, run

VERSION = "factor-2"
MAX_TOKENS = 12_000
MAX_NOTES, MAX_IDEAS, TRIES = 12, 5, 3
ADVICE = re.compile(r"사세요|파세요|매수하|매도하|사야|팔아야|추천|(?:매수|매도) ?(?:필요|유효|권고|권장|적기|기회|관점|의견)|비중 ?(?:확대|축소)")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")

SYSTEM = """당신은 한국 주식의 '영향 요인 검증'을 돕는 분석가입니다. 통계 시험은 코드가 이미 끝냈습니다. 결과를 읽고 세 가지를 적으세요.

1. notes: found에 있는 관계마다 하나씩.
   - why: 이 요인이 어떤 길로 주가에 닿는지 한 문장. 그럴듯한 길을 모르겠으면 빈 글자로 두세요. 억지로 만들지 마세요.
   - channel: 그 길이 수익성(이익), 성장성(앞으로의 이익), 위험(할인율), 기대(사람들의 생각), 자금(사고파는 돈) 가운데 어디인지.
   - other: 요인과 상관없이 같은 결과가 나올 수 있는 다른 설명 한 문장. 함께 움직이는 다른 값, 순서가 거꾸로인 경우, 우연을 먼저 의심하세요.
   - plausible: 길이 얼마나 그럴듯한지. 높음은 널리 알려진 사업 구조로 설명될 때만 쓰세요.
2. proposals: 다음 달에 시험할 가설 최대 5개. 요인 하나만 쓰는 조합은 코드가 이미 모두 시험했으니, 두 가지만 낼 수 있습니다.
   - 시장 상황을 붙인 것: kind는 SENS, PRED, EVENT 가운데 하나, cond는 regimes의 코드.
   - 종목 정보 둘을 함께 쓰는 것: kind는 PAIR, driver는 "정보1*정보2", target은 "전체 종목", horizon은 5.
   driver, target, horizon, cond는 choices에 있는 것만 쓰세요. sign은 시험 전에 정하는 방향(1 또는 -1)이고, 모르면 null입니다.
   already에 있는 것은 다시 내지 마세요. 결과가 좋아 보이는 것을 고르지 말고, 왜 그런지 설명할 수 있는 것을 고르세요. 없으면 빈 목록이 맞습니다.
3. summary: 이번 시험에서 무엇이 달라졌는지 세 문장 이내.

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


class Reply(BaseModel):
    notes: list[Note]
    proposals: list[Idea]
    summary: list[str]


def after_exam(c: Collector) -> bool:
    """모델을 정하지 않았으면 부르지 않는다. 같은 시험에는 한 번만 답을 받고, 실패하면 다음 날까지 세 번 해 본다."""
    if not c.settings.llm_model:
        return True
    r = pending(c.conn)
    return True if r is None else c.run("factor_agent", c.today, lambda: read(c.conn, c.settings, r))


def pending(conn) -> int | None:
    r = conn.execute("SELECT max(id) AS id FROM factor_run").fetchone()["id"]
    if r is None:
        return None
    n = conn.execute("SELECT count(*) AS n, coalesce(bool_or(status = '끝'), false) AS done FROM agent_run "
                     "WHERE kind = '검증' AND (detail->>'run')::bigint = %s", (r,)).fetchone()
    return None if n["done"] or n["n"] >= TRIES else r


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


def payload(conn, run_id: int) -> dict:
    rows = conn.execute("SELECT h.*, e.* FROM factor_hypo h JOIN factor_exam e ON e.hypo_id = h.id AND e.run_id = %s "
                        "WHERE h.origin = 'SCAN' AND h.status IN ('관찰','확인') AND h.why IS NULL ORDER BY abs(e.whole / e.whole_se) DESC LIMIT %s",
                        (run_id, MAX_NOTES)).fetchall()
    moved = conn.execute("SELECT hypo_id, was, now, reason FROM factor_log WHERE as_of = (SELECT as_of FROM factor_run WHERE id = %s) "
                         "AND now IN ('확인','보류') ORDER BY id LIMIT 30", (run_id,)).fetchall()
    r = conn.execute("SELECT * FROM factor_run WHERE id = %s", (run_id,)).fetchone()
    missing = set(r["info"]["missing"])
    already = [x["id"] for x in conn.execute("SELECT id FROM factor_hypo WHERE cond IS NOT NULL OR (kind = 'PAIR' AND status <> '후보') ORDER BY id")]
    targets = [x["target"] for x in conn.execute("SELECT DISTINCT target FROM factor_hypo h JOIN factor_exam e ON e.hypo_id = h.id "
                                                 "WHERE e.run_id = %s AND kind = 'SENS' ORDER BY 1", (run_id,))]
    return {
        "exam": {"last_day": str(r["as_of"]), "tested": r["tested"], "passed": r["passed"], "expected_by_luck_at_5_percent": r["info"]["by_chance"]},
        "found": [_row(x) for x in rows],
        "changed": [{"relation": cat.label(x["hypo_id"]), "from": cat.SHOW[x["was"]], "to": cat.SHOW[x["now"]], "reason": x["reason"]} for x in moved],
        "already": already,
        "choices": {
            "SENS": {"driver": {d.id: d.name for d in cat.DRIVERS if d.id not in missing}, "target": targets, "horizon": cat.SENS_H},
            "PRED": {"driver": {k: v for k, v in cat.PRED_LABEL.items() if k not in missing}, "target": [cat.STOCKS], "horizon": cat.PRED_H},
            "EVENT": {"driver": {k: v[0] for k, v in cat.EVENTS.items()}, "target": [cat.STOCKS], "horizon": cat.EVENT_H},
            "regimes": cat.REGIMES}}


# ───────────── 받은 것 검사 ─────────────
def usable_text(text: str, known: set[str], most: int = 200) -> bool:
    """자료에 없는 숫자, 사고팔라는 말, 너무 긴 글은 쓰지 않는다."""
    return 0 < len(text.strip()) <= most and not ADVICE.search(text) and all(n in known for n in NUMBER.findall(text))


def read(conn, settings, run_id: int, api=None) -> dict:
    sent = payload(conn, run_id)
    text = json.dumps(sent, ensure_ascii=False)
    who, out = llm.ask(conn, settings, api or llm.client(settings), kind="검증", version=VERSION, system=SYSTEM, text=text, reply=Reply,
                       max_tokens=MAX_TOKENS, detail={"run": run_id})
    known, asked = set(NUMBER.findall(text)), {x["id"] for x in sent["found"]}
    notes, ideas, dropped = 0, [], []
    for n in out.notes:
        if n.id not in asked or not usable_text(n.other, known) or (n.why.strip() and not usable_text(n.why, known)):
            dropped.append(n.id[:80])
            continue
        why = n.why.strip()
        conn.execute("UPDATE factor_hypo SET why = %s, channel = %s, other = %s, plausible = %s WHERE id = %s AND why IS NULL",
                     (why or None, n.channel if why else None, n.other.strip(), n.plausible if why else "낮음", n.id))
        notes += 1
    for p in out.proposals[:MAX_IDEAS]:
        try:
            if p.kind != "PAIR" and not p.cond:
                raise ValueError("조건이 없는 조합은 코드가 이미 시험합니다")
            if not usable_text(p.why, known) or not usable_text(p.other, known):
                raise ValueError("설명에 쓸 수 없는 말이 있습니다")
            ideas.append(run.add(conn, p.kind, p.driver, p.target, p.horizon, p.cond, p.sign, p.why, "AI", p.channel, p.other.strip()))
        except ValueError as e:
            dropped.append(f"{p.kind}:{p.driver}"[:80] + f" ({e})")
    lines = [x.strip() for x in out.summary[:3] if usable_text(x, known)]
    if lines:
        conn.execute("INSERT INTO factor_note (run_id, body, agent_run_id) VALUES (%s, %s, %s)", (run_id, " ".join(lines), who))
    if ideas:
        from .. import db
        db.alert(conn, "INFO", f"검증 에이전트가 가설 {len(ideas)}개를 제안했습니다. `stockdash factors list`에서 보고 정하세요")
    return {"notes": notes, "proposals": len(ideas), "dropped": dropped, "agent_run": who}
