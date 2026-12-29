"""실패 사례를 읽는 AI. 코드가 낸 표를 읽고 무엇이 되풀이됐는지 적고, 다음에 시험할 가설을 제안한다.

보내는 것은 실험의 요약뿐이다. 종목 이름, 보유 종목, 금액은 보내지 않는다. 제안은 영향 요소 검증의 '제안' 칸에 들어가고, 사람이 받아들여야 시험한다.
"""

import json

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from ..brain import catalog as cat
from ..brain import llm, run
from ..brain.agent import NUMBER, Idea, usable_text
from ..jobs import Collector

VERSION = "sim-1"
MAX_TOKENS, MAX_IDEAS = 8_000, 5

SYSTEM = """당신은 한국 주식 예측 모델의 실패를 살피는 분석가입니다. 계산은 코드가 이미 끝냈습니다. 표를 읽고 세 가지를 적으세요.

1. findings: 손실로 끝난 예측에서 되풀이된 것 최대 5개. title은 15자 안팎의 명사, text는 근거가 된 숫자와 함께 한두 문장.
   함께 살필 것: 놓친 정보, 되풀이되는 산업, 예측 뒤에 나온 공시, 수급 정보에 지나치게 기댄 것, 시장 상황의 변화.
   q가 0.05보다 크면 우연일 수 있다고 적으세요.
2. missing: 지금 입력에 없지만 있었으면 도움이 됐을 자료 최대 3개. 왜 그런지 표의 어떤 값에서 보이는지 함께 적으세요. 근거가 없으면 빈 목록이 맞습니다.
3. proposals: 새 자료로 시험할 가설 최대 5개. kind는 SENS, PRED, EVENT, PAIR 가운데 하나이고 driver, target, horizon, cond는 choices에 있는 것만 쓰세요.
   PAIR는 driver가 "정보1*정보2", target이 "전체 종목", horizon이 5입니다. 나머지는 cond에 시장 상황 코드가 꼭 있어야 합니다.
   sign은 시험 전에 정하는 방향(1 또는 -1)이고 모르면 null입니다. 같은 자료에서 좋아 보인 것을 고르지 말고, 왜 그런지 설명할 수 있는 것을 고르세요. 없으면 빈 목록이 맞습니다.

지킬 것
- 숫자는 표에 있는 것만 그대로 쓰고, 새로 계산하거나 어림하지 마세요.
- 함께 나타난 것을 원인이라고 쓰지 마세요.
- 사거나 팔라는 말, 앞으로 오르거나 내린다는 말을 쓰지 마세요.
- 증권사 보고서의 요약처럼 명사로 끝내고, 문장이 꼭 필요하면 '~했습니다'로 맺으세요."""


class Finding(BaseModel):
    title: str
    text: str


class Reply(BaseModel):
    findings: list[Finding]
    missing: list[str]
    proposals: list[Idea]


def after(c: Collector, run_id: int) -> bool:
    return c.run("sim_agent", c.today, lambda: read(c.conn, c.settings, run_id))


def _pct(x: float | None) -> float | None:
    return None if x is None else float(f"{x * 100:.3g}")


def payload(conn, run_id: int) -> dict:
    """비율은 화면과 같은 %로 바꿔 보낸다. 종목은 이름 없이 수만 보낸다."""
    r = conn.execute("SELECT plan, summary FROM sim_run WHERE id = %s", (run_id,)).fetchone()
    part = {x["part"]: x["body"] for x in conn.execute("SELECT part, body FROM sim_result WHERE run_id = %s AND part IN ('failures','models','steps','phases','surge')", (run_id,))}
    f, s = part["failures"], r["summary"]
    keep = lambda rows, *names: [{k: (_pct(x[k]) if k in ("rate", "share", "won_share", "loss", "high", "low", "top", "base", "gain") else x[k]) for k in names if x.get(k) is not None} for x in rows]
    groups = [x["target"] for x in conn.execute("SELECT DISTINCT target FROM factor_hypo WHERE kind = 'SENS' ORDER BY 1")]
    return {"experiment": {"first_day": s["first"], "last_day": s["last"], "points": s["points"], "model": s["main"], "days_ahead": f.get("h")},
            "losses": {"picked": f.get("picks"), "lost": f.get("lost"), "lost_percent": _pct(f.get("rate")), "causes_percent": keep(f.get("causes", []), "name", "how", "n", "share", "won_share", "loss"),
                       "known_before": keep(f.get("signs", []), "id", "name", "high", "low", "q"), "where": keep(f.get("where", []), "kind", "name", "n", "rate", "q"),
                       "rises_missed": {k: v if k == "n" else _pct(v) for k, v in f.get("missed", {}).items()}},
            "models": keep(part.get("models", []), "model", "h", "ic", "t", "q", "top", "base", "gain", "verdict"), "added_information": keep(part.get("steps", []), "code", "name", "ic", "diff", "q"),
            "already": [x["id"] for x in conn.execute("SELECT id FROM factor_hypo WHERE cond IS NOT NULL OR kind = 'PAIR' ORDER BY id LIMIT 300")],
            "choices": {"SENS": {"driver": {d.id: d.name for d in cat.DRIVERS}, "target": groups, "horizon": cat.SENS_H},
                        "PRED": {"driver": cat.PRED_LABEL, "target": [cat.STOCKS], "horizon": cat.PRED_H},
                        "EVENT": {"driver": {k: v[0] for k, v in cat.EVENTS.items()}, "target": [cat.STOCKS], "horizon": cat.EVENT_H}, "regimes": cat.REGIMES}}


def read(conn, settings, run_id: int, api=None) -> dict:
    sent = payload(conn, run_id)
    if not sent["losses"]["picked"]:
        return {"skipped": "살필 실패 사례가 모자람"}
    text = json.dumps(sent, ensure_ascii=False)
    who, out = llm.ask(conn, settings, api or llm.client(settings), kind="실험", version=VERSION, system=SYSTEM, text=text, reply=Reply, max_tokens=MAX_TOKENS, detail={"sim": run_id})
    known = set(NUMBER.findall(text))
    findings = [{"title": x.title.strip()[:40], "text": x.text.strip()} for x in out.findings[:5] if usable_text(x.title, known, 40) and usable_text(x.text, known, 300)]
    missing = [x.strip() for x in out.missing[:3] if usable_text(x, known, 300)]
    ideas, dropped = [], []
    for p in out.proposals[:MAX_IDEAS]:
        try:
            if p.kind != "PAIR" and not p.cond:
                raise ValueError("조건이 없는 조합은 코드가 이미 시험합니다")
            if not usable_text(p.why, known) or not usable_text(p.other, known):
                raise ValueError("설명에 쓸 수 없는 말이 있습니다")
            ideas.append(run.add(conn, p.kind, p.driver, p.target, p.horizon, p.cond, p.sign, p.why, "AI", p.channel, p.other.strip()))
        except ValueError as e:
            dropped.append(f"{p.kind}:{p.driver}"[:80] + f" ({e})")
    conn.execute("INSERT INTO sim_note (run_id, agent_run_id, body) VALUES (%s, %s, %s)", (run_id, who, Jsonb({"findings": findings, "missing": missing, "proposals": ideas})))
    return {"findings": len(findings), "proposals": len(ideas), "dropped": dropped, "agent_run": who}
