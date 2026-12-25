"""외부 AI 부르기. 한 번 묻는 ask와, 도구를 쓰며 여러 번 오가는 converse가 있다. 부르기 전에 가장 많이 나올 비용을 잡아 두고, 끝나면 실제 비용으로 바꾼다.

하루 한도는 DB(agent_budget)가 막는다. 모델 이름과 단가는 설정에서만 읽는다. 저장소에는 적지 않는다.
"""

import logging
import time
from collections import Counter

import psycopg
from psycopg.types.json import Jsonb

from ..config import ConfigError, Settings

log = logging.getLogger("stockdash")
MARGIN = 3000                          # 답의 틀(스키마)이 더하는 입력 토큰을 넉넉히 잡은 수


CACHE_WRITE, CACHE_READ = 1.25, 0.1     # 입력 단가에 곱하는 값. 읽기 할인은 모델마다 다르고, 더 싼 모델에서는 실제보다 많이 적힌다
SHORT = 1500                           # 답에 쓸 토큰이 이보다 적게 남으면 더 묻지 않는다


class Discarded(Exception):
    """답은 왔지만 쓸 수 없다. 비용은 나갔다."""

    def __init__(self, message: str, run: int | None = None):
        super().__init__(message)
        self.run = run


class OverBudget(RuntimeError):
    """오늘 쓸 수 있는 비용을 넘어 부르지 않았다."""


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
    run = _open(conn, s, kind, version, most, detail)

    def close(status: str, cost: float, **more) -> None:
        _close(conn, run, status, cost, more)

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
        raise Discarded(f"답을 쓸 수 없습니다: {str(e).splitlines()[0]}", run) from None
    close("끝", cost, **used)
    return run, out


def _open(conn, s: Settings, kind: str, version: str, most: float, detail: dict | None) -> int:
    """비용을 잡고 실행 번호를 받는다. 하루 한도를 넘으면 DB가 막는다."""
    try:
        return conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd, detail) VALUES (%s,'분석',%s,%s,%s) RETURNING id",
                            (kind, version, most, Jsonb({"model": s.llm_model, **(detail or {})}))).fetchone()["id"]
    except psycopg.errors.RaiseException as e:
        raise OverBudget(str(e).splitlines()[0]) from None


def _close(conn, run: int, status: str, cost: float, more: dict) -> None:
    conn.execute("UPDATE agent_run SET status = %s, cost_usd = %s, ended_at = now(), detail = detail || %s WHERE id = %s", (status, cost, Jsonb(more), run))


def converse(conn, s: Settings, api, *, kind: str, version: str, system: str, text: str, reply, tools: list[dict], call, check, max_tokens: int,
             budget: float, rounds: int, seconds: float, effort: str = "medium", detail: dict | None = None):
    """도구를 쓰며 답하기. (실행 번호, 검사를 지난 답)을 돌려준다.

    call(이름, 입력)은 도구의 결과를 글로 준다. 잘못 부른 것이면 ValueError를 던진다. check(답)은 어긴 규칙의 목록이다.
    어겼으면 한 번만 다시 시킨다. budget(달러)을 먼저 잡고, 한 번 오갈 때마다 남은 돈 안에서만 부른다.
    """
    import anthropic

    run, began = _open(conn, s, kind, version, budget, detail), time.monotonic()
    spent, worst, used, asked, wrong = 0.0, 0.0, Counter(), [], []
    messages = [{"role": "user", "content": text}]
    ask = {"model": s.llm_model, "system": system, "tools": tools}

    def close(status: str, cost: float, **more) -> None:
        _close(conn, run, status, round(cost, 6), {**used, "tools": asked, "problems": wrong[:6], **more})

    try:
        while True:
            size = api.messages.count_tokens(**ask, messages=messages).input_tokens + MARGIN
            ahead = size * s.llm_price_in * CACHE_WRITE / 1e6
            room = int((budget - spent - ahead) / s.llm_price_out * 1e6)
            if room < SHORT:
                raise Discarded("이 실행에 잡아 둔 비용을 다 썼습니다", run)
            most = min(max_tokens, room)
            # 마지막에는 도구를 막아 답을 쓰게 한다
            last = used["rounds"] >= rounds or time.monotonic() - began > seconds or room < 2 * max_tokens
            worst = ahead + most * s.llm_price_out / 1e6
            r = api.messages.create(
                **ask, messages=messages, max_tokens=most, tool_choice={"type": "none" if last else "auto"}, cache_control={"type": "ephemeral"},
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": anthropic.transform_schema(reply)}})
            worst = 0.0
            u = r.usage
            wrote, read = u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0
            spent += ((u.input_tokens + wrote * CACHE_WRITE + read * CACHE_READ) * s.llm_price_in + u.output_tokens * s.llm_price_out) / 1e6
            used.update(rounds=1, input=u.input_tokens, cache_write=wrote, cache_read=read, output=u.output_tokens)
            if r.stop_reason == "tool_use" and not last:
                results = []
                for b in (b for b in r.content if b.type == "tool_use"):
                    asked.append(b.name)
                    try:
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": call(b.name, b.input)})
                    except ValueError as e:
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": str(e).splitlines()[0][:300], "is_error": True})
                messages += [{"role": "assistant", "content": r.content}, {"role": "user", "content": results}]
                continue
            if r.stop_reason != "end_turn":
                raise Discarded(f"끝까지 답하지 않았습니다 ({r.stop_reason})", run)
            try:
                out = reply.model_validate_json([b.text for b in r.content if b.type == "text"][-1])
                bad = check(out)
            except (ValueError, IndexError) as e:
                raise Discarded(f"답의 모양이 다릅니다: {str(e).splitlines()[0]}", run) from None
            if not bad:
                close("끝", spent)
                return run, out
            if wrong:
                wrong += bad
                raise Discarded(f"고쳐 쓴 답도 규칙을 어겼습니다: {bad[0]}", run)
            wrong += bad
            messages += [{"role": "assistant", "content": r.content},
                         {"role": "user", "content": "코드가 답을 검사했고 아래를 어겼습니다. 고쳐서 전체 답을 다시 적으세요. 고칠 수 없는 문장은 빼세요.\n- " + "\n- ".join(bad)}]
    except Discarded as e:
        close("버림", spent, error=str(e)[:300])
        raise
    except anthropic.APIStatusError as e:
        close("실패", spent, error=f"{e.status_code} {e.type or ''}".strip())
        raise RuntimeError(f"AI 요청이 거절됐습니다: {e.status_code} {e.type or ''}") from None
    except Exception as e:  # noqa: BLE001
        close("실패", min(spent + worst, budget), error=type(e).__name__)   # 답을 못 받았지만 비용은 나갔을 수 있다
        raise RuntimeError(f"AI의 답을 받지 못했습니다: {type(e).__name__}") from None
