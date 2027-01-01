"""외부 AI 부르기. 한 번 묻는 ask와, 도구를 쓰며 여러 번 오가는 converse가 있다. 부르는 곳은 이 파일 하나다.

- 같은 질문(지시문, 보낸 자료, 답의 틀이 모두 같은 것)의 답은 다시 사지 않고 저장한 것을 돌려준다. 동시에 물으면 한쪽이 기다렸다가 그 답을 쓴다.
- 부르기 전에 가장 많이 나올 비용을 잡아 두고, 끝나면 실제 비용으로 바꾼다. 하루·한 달·기능마다의 한도는 DB가 막는다.
- 쉬운 일(simple)은 값싼 모델이 먼저 하고, 검사에서 버려진 답만 원래 모델이 한 번 더 한다. 값싼 모델을 정하지 않았으면 처음부터 원래 모델이 한다.
- 모델 이름과 단가는 설정에서만 읽는다. 저장소에는 적지 않는다.
"""

import hashlib
import json
import logging
import math
import time
from collections import Counter
from contextlib import contextmanager
from typing import NamedTuple

import psycopg
from psycopg.types.json import Jsonb

from ..config import ConfigError, Settings
from . import gate

log = logging.getLogger("stockdash")
SPARE, MOST = 1.1, 2.0                 # 미리 센 입력 토큰에 곱하는 여유. 실제로 더 나온 적이 있으면 그만큼, 많아도 두 배
CACHE_WRITE, CACHE_READ = 1.25, 0.1    # 입력 단가에 곱하는 값. 읽기 할인은 모델마다 다르고, 더 싼 모델에서는 실제보다 많이 적힌다
SHORT = 1500                           # 답에 쓸 토큰이 이보다 적게 남으면 더 묻지 않는다
WAITS, LONGEST = (2, 8), 30            # 붐비거나 고장 난 때(429, 5xx) 쉬었다가 다시 부르는 초. 거절된 요청에는 비용이 없다


class Model(NamedTuple):
    name: str
    price_in: float                    # 토큰 100만 개의 달러
    price_out: float
    tier: str


class Discarded(Exception):
    """답은 왔지만 쓸 수 없다. 비용은 나갔다."""

    def __init__(self, message: str, run: int | None = None):
        super().__init__(message)
        self.run = run


class OverBudget(RuntimeError):
    """쓸 수 있는 비용을 넘어 부르지 않았다. 어느 한도인지 글에 있다."""


def client(s: Settings):
    try:
        import anthropic
    except ImportError as e:
        raise ConfigError("AI 도구가 없습니다. `pip install -e .[agent]`를 실행하세요") from e
    # 다시 부르기는 여기서 정한다. 시간 초과 뒤 바로 다시 부르면 잡아 둔 비용보다 더 나갈 수 있다
    return anthropic.Anthropic(api_key=s.llm_key, max_retries=0)


def models(s: Settings, simple: bool) -> list[Model]:
    """이 일을 맡길 순서"""
    high = Model(s.llm_model, s.llm_price_in, s.llm_price_out, "분석")
    return [Model(s.llm_low_model, s.llm_low_price_in, s.llm_low_price_out, "간단"), high] if simple and s.llm_low_model else [high]


# ───────────── 한 번 묻기 ─────────────
def ask(conn, s: Settings, api, *, kind: str, version: str, system: str, text: str, reply, max_tokens: int, effort: str = "medium",
        detail: dict | None = None, about: str = "", why: str = "", simple: bool = False):
    """(실행 번호, 틀에 맞는 답). about은 무엇에 대한 것인지, why는 부르는 까닭이다. 둘은 agent_gate에 남는다."""
    form = _form(reply)
    key = _key(kind, version, system, text, form)
    with _alone(conn, key):
        if old := _old(conn, key):
            gate.note(conn, kind, about or version, "재사용", why or "같은 질문의 답 보관 중", old["id"])
            return old["id"], reply.model_validate(old["reply"])
        order = models(s, simple)
        for m in order:
            try:
                return _ask(conn, m, api, kind=kind, version=version, system=system, text=text, reply=reply, form=form, max_tokens=max_tokens, effort=effort,
                            detail=detail, key=key, about=about or version, why=why or "새 질문")
            except Discarded:
                if m is order[-1]:
                    raise
                why = "간단 모델의 답을 버려 분석 모델에 재요청"


def _ask(conn, m: Model, api, *, kind, version, system, text, reply, form, max_tokens, effort, detail, key, about, why):
    import anthropic

    base = {"model": m.name, "system": system, "messages": [{"role": "user", "content": text}], "output_config": {"effort": effort, "format": form}}
    counted = _patient(api.messages.count_tokens, **base).input_tokens
    most = (_size(conn, kind, counted) * m.price_in + max_tokens * m.price_out) / 1e6
    run = _open(conn, m, kind, version, most, detail, key=key, about=about, why=why)
    try:
        r = _patient(api.messages.create, **base, max_tokens=max_tokens)
    except anthropic.APIStatusError as e:
        _close(conn, run, "실패", 0, {"error": f"{e.status_code} {e.type or ''}".strip()})          # 거절된 요청에는 비용이 없다
        raise RuntimeError(f"AI 요청이 거절됐습니다: {e.status_code} {e.type or ''}") from None
    except Exception as e:  # noqa: BLE001
        _close(conn, run, "실패", most, {"error": type(e).__name__})                                # 답을 못 받았지만 비용은 나갔을 수 있다
        raise RuntimeError(f"AI의 답을 받지 못했습니다: {type(e).__name__}") from None
    u = r.usage
    cost = (u.input_tokens * m.price_in + u.output_tokens * m.price_out) / 1e6
    more = {"counted": counted, "tokens_in": u.input_tokens, "tokens_out": u.output_tokens}
    try:
        if r.stop_reason != "end_turn":
            raise ValueError(f"끝까지 답하지 않았습니다 ({r.stop_reason})")
        out = _read(reply, r)
    except (ValueError, IndexError) as e:
        _close(conn, run, "버림", cost, {"stop": r.stop_reason, "error": str(e).splitlines()[0][:300]}, **more)
        raise Discarded(f"답을 쓸 수 없습니다: {str(e).splitlines()[0]}", run) from None
    _close(conn, run, "끝", cost, {"stop": r.stop_reason}, reply=out, **more)
    return run, out


# ───────────── 도구를 쓰며 여러 번 오가기 ─────────────
def converse(conn, s: Settings, api, *, kind: str, version: str, system: str, text: str, reply, tools: list[dict], call, check, max_tokens: int,
             budget: float, rounds: int, seconds: float, effort: str = "medium", detail: dict | None = None, about: str = "", why: str = "",
             simple: bool = False, sample: bool = False):
    """도구를 쓰며 답하기. (실행 번호, 검사를 지난 답)을 돌려준다.

    call(이름, 입력)은 도구의 결과를 글로 준다. 잘못 부른 것이면 ValueError를 던진다. check(답)은 어긴 규칙의 목록이다.
    어겼으면 한 번만 다시 시킨다. budget(달러)을 먼저 잡고, 한 번 오갈 때마다 남은 돈 안에서만 부른다.
    저장한 답을 다시 쓸 때는 그때 쓴 도구를 우리 서버에서 다시 돌려 같은 근거를 만들고, 검사도 다시 한다.
    """
    form = _form(reply)
    key = _key(kind, version, system, text, [form, tools])
    with _alone(conn, key):
        if old := _old(conn, key):
            for name, given in old["detail"].get("calls", []):
                try:
                    call(name, given)
                except ValueError:
                    pass
            out = reply.model_validate(old["reply"])
            if not check(out):
                gate.note(conn, kind, about or version, "재사용", why or "같은 질문의 답 보관 중", old["id"])
                return old["id"], out
        order = models(s, simple)
        for m in order:
            try:
                return _converse(conn, m, api, kind=kind, version=version, system=system, text=text, reply=reply, form=form, tools=tools, call=call, check=check,
                                 max_tokens=max_tokens, budget=budget, rounds=rounds, seconds=seconds, effort=effort, detail=detail, key=key,
                                 about=about or version, why=why or "새 질문", sample=sample)
            except Discarded:
                if m is order[-1]:
                    raise
                why = "간단 모델의 답을 버려 분석 모델에 재요청"


def _converse(conn, m: Model, api, *, kind, version, system, text, reply, form, tools, call, check, max_tokens, budget, rounds, seconds, effort, detail, key, about, why, sample):
    import anthropic

    run, began = _open(conn, m, kind, version, budget, detail, key=key, about=about, why=why, sample=sample), time.monotonic()
    spent, worst, used, asked, wrong, answer = 0.0, 0.0, Counter(), [], [], None
    messages = [{"role": "user", "content": text}]
    base = {"model": m.name, "system": system, "tools": tools, "output_config": {"effort": effort, "format": form}}

    def close(status: str, cost: float, **more) -> None:
        _close(conn, run, status, round(cost, 6), {**{k: v for k, v in used.items() if k != "counted"}, "tools": [n for n, _ in asked], "calls": asked, "problems": wrong[:6], **more},
               counted=used["counted"], tokens_in=used["input"] + used["cache_write"] + used["cache_read"], tokens_out=used["output"], reply=answer)

    try:
        while True:
            counted = _patient(api.messages.count_tokens, **base, messages=messages).input_tokens
            ahead = _size(conn, kind, counted) * m.price_in * CACHE_WRITE / 1e6
            room = int((budget - spent - ahead) / m.price_out * 1e6)
            if room < SHORT:
                raise Discarded("이 실행에 잡아 둔 비용을 다 썼습니다", run)
            most = min(max_tokens, room)
            # 마지막에는 도구를 막아 답을 쓰게 한다
            last = used["rounds"] >= rounds or time.monotonic() - began > seconds or room < 2 * max_tokens
            worst = ahead + most * m.price_out / 1e6
            r = _patient(api.messages.create, **base, messages=messages, max_tokens=most, tool_choice={"type": "none" if last else "auto"}, cache_control={"type": "ephemeral"})
            worst = 0.0
            u = r.usage
            wrote, read = u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0
            spent += ((u.input_tokens + wrote * CACHE_WRITE + read * CACHE_READ) * m.price_in + u.output_tokens * m.price_out) / 1e6
            used.update(rounds=1, input=u.input_tokens, cache_write=wrote, cache_read=read, output=u.output_tokens, counted=counted)
            if r.stop_reason == "tool_use" and not last:
                results = []
                for b in (b for b in r.content if b.type == "tool_use"):
                    asked.append((b.name, b.input))
                    try:
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": call(b.name, b.input)})
                    except ValueError as e:
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": str(e).splitlines()[0][:300], "is_error": True})
                messages += [{"role": "assistant", "content": r.content}, {"role": "user", "content": results}]
                continue
            if r.stop_reason != "end_turn":
                raise Discarded(f"끝까지 답하지 않았습니다 ({r.stop_reason})", run)
            try:
                out = _read(reply, r)
                bad = check(out)
            except (ValueError, IndexError) as e:
                raise Discarded(f"답의 모양이 다릅니다: {str(e).splitlines()[0]}", run) from None
            if not bad:
                answer = out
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


# ───────────── 재사용 ─────────────
def _form(reply) -> dict:
    import anthropic
    return {"type": "json_schema", "schema": anthropic.transform_schema(reply)}


def _key(*parts) -> str:
    """질문의 지문. 모델은 넣지 않는다: 이미 검사를 지난 답을 모델을 바꿨다고 다시 사지 않는다."""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _old(conn, key: str) -> dict | None:
    return conn.execute("SELECT id, reply, detail FROM agent_run WHERE input_hash = %s AND status = '끝' AND reply IS NOT NULL AND forgotten_at IS NULL "
                        "ORDER BY id DESC LIMIT 1", (key,)).fetchone()


@contextmanager
def _alone(conn, key: str):
    """같은 질문은 한 번에 하나만. 뒤에 온 쪽은 앞의 답이 나올 때까지 기다렸다가 그것을 쓴다."""
    conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (key,))
    try:
        yield
    finally:
        if not conn.closed:
            conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (key,))


# ───────────── 비용과 기록 ─────────────
def _size(conn, kind: str, counted: int) -> int:
    """잡아 둘 입력 토큰. 미리 센 것과 실제로 쓴 것의 차이를 최근 20번에서 배운다."""
    r = conn.execute("SELECT max(tokens_in::float8 / counted) AS x FROM (SELECT tokens_in, counted FROM agent_run WHERE kind = %s AND counted > 0 AND tokens_in > 0 "
                     "ORDER BY id DESC LIMIT 20) a", (kind,)).fetchone()["x"]
    return math.ceil(counted * min(max(r or 0, SPARE), MOST))


def _patient(work, **given):
    """붐비거나 고장 난 때만 쉬었다가 두 번까지 다시 부른다. 잘못된 요청과 시간 초과는 다시 부르지 않는다."""
    import anthropic
    for wait in (*WAITS, None):
        try:
            return work(**given)
        except anthropic.APIStatusError as e:
            if wait is None or not (e.status_code == 429 or e.status_code >= 500):
                raise
            try:
                wait = min(float(e.response.headers.get("retry-after", wait)), LONGEST)
            except ValueError:
                pass
            time.sleep(wait)


def _read(reply, r):
    return reply.model_validate_json([b.text for b in r.content if b.type == "text"][-1])


def _open(conn, m: Model, kind: str, version: str, most: float, detail: dict | None, *, key: str | None = None, about: str = "", why: str = "새 질문", sample: bool = False) -> int:
    """비용을 잡고 실행 번호를 받는다. 한도를 넘으면 DB가 막는다."""
    try:
        run = conn.execute("INSERT INTO agent_run (kind, tier, prompt_version, reserved_usd, detail, input_hash) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                           (kind, m.tier, version, most, Jsonb({"model": m.name, **(detail or {}), **({"sample": True} if sample else {})}), key)).fetchone()["id"]
    except psycopg.errors.RaiseException as e:
        text = str(e).splitlines()[0]
        gate.note(conn, kind, about or version, "한도", text)
        raise OverBudget(text) from None
    gate.note(conn, kind, about or version, "표본" if sample else "호출", why, run)
    return run


def _close(conn, run: int, status: str, cost: float, detail: dict, *, counted: int | None = None, tokens_in: int | None = None, tokens_out: int | None = None, reply=None) -> None:
    conn.execute("UPDATE agent_run SET status = %s, cost_usd = %s, ended_at = now(), detail = detail || %s, counted = %s, tokens_in = %s, tokens_out = %s, reply = %s WHERE id = %s",
                 (status, cost, Jsonb(detail), counted, tokens_in, tokens_out, Jsonb(reply.model_dump()) if reply else None, run))
