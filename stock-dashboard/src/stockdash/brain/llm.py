"""외부 AI를 한 번 부르기. 부르기 전에 가장 많이 나올 비용을 잡아 두고, 끝나면 실제 비용으로 바꾼다.

하루 한도는 DB(agent_budget)가 막는다. 모델 이름과 단가는 설정에서만 읽는다. 저장소에는 적지 않는다.
"""

import logging

import psycopg
from psycopg.types.json import Jsonb

from ..config import ConfigError, Settings

log = logging.getLogger("stockdash")
MARGIN = 3000                          # 답의 틀(스키마)이 더하는 입력 토큰을 넉넉히 잡은 수


class Discarded(Exception):
    """답은 왔지만 쓸 수 없다. 비용은 나갔다."""


def client(s: Settings):
    try:
        import anthropic
    except ImportError as e:
        raise ConfigError("AI 도구가 없습니다. `pip install -e .[agent]`를 실행하세요") from e
    # 다시 부르기는 다음 날 밤에 한다. 시간 초과 뒤 바로 다시 부르면 잡아 둔 비용보다 더 나갈 수 있다
    return anthropic.Anthropic(api_key=s.llm_key, max_retries=0)


def ask(conn, s: Settings, api, *, kind: str, version: str, system: str, text: str, reply, max_tokens: int,
        effort: str = "medium", detail: dict | None = None):
    """(실행 번호, 틀에 맞는 답). 비용과 결과는 agent_run에 남는다."""
    import anthropic

    messages = [{"role": "user", "content": text}]
    size = api.messages.count_tokens(model=s.llm_model, system=system, messages=messages).input_tokens + MARGIN
    most = (size * s.llm_price_in + max_tokens * s.llm_price_out) / 1e6
    note = {"model": s.llm_model, **(detail or {})}
    try:
        run = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd, detail) VALUES (%s,'분석',%s,%s,%s) RETURNING id",
                           (kind, version, most, Jsonb(note))).fetchone()["id"]
    except psycopg.errors.RaiseException as e:
        raise RuntimeError(str(e).splitlines()[0]) from None

    def close(status: str, cost: float, **more) -> None:
        conn.execute("UPDATE agent_run SET status = %s, cost_usd = %s, ended_at = now(), detail = detail || %s WHERE id = %s",
                     (status, cost, Jsonb(more), run))

    try:
        r = api.messages.create(
            model=s.llm_model, max_tokens=max_tokens, system=system, messages=messages,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": anthropic.transform_schema(reply)}})
    except anthropic.APIStatusError as e:
        close("실패", 0, error=f"{e.status_code} {e.type or ''}".strip())          # 거절된 요청에는 비용이 없다
        raise RuntimeError(f"AI 요청이 거절됐습니다: {e.status_code} {e.type or ''}") from None
    except Exception as e:  # noqa: BLE001
        close("실패", most, error=type(e).__name__)                                # 답을 못 받았지만 비용은 나갔을 수 있다
        raise RuntimeError(f"AI의 답을 받지 못했습니다: {type(e).__name__}") from None
    cost = (r.usage.input_tokens * s.llm_price_in + r.usage.output_tokens * s.llm_price_out) / 1e6
    used = {"input": r.usage.input_tokens, "output": r.usage.output_tokens, "stop": r.stop_reason}
    try:
        if r.stop_reason != "end_turn":
            raise ValueError(f"끝까지 답하지 않았습니다 ({r.stop_reason})")
        out = reply.model_validate_json([b.text for b in r.content if b.type == "text"][-1])
    except (ValueError, IndexError) as e:
        close("버림", cost, **used)
        raise Discarded(f"답을 쓸 수 없습니다: {str(e).splitlines()[0]}") from None
    close("끝", cost, **used)
    return run, out
