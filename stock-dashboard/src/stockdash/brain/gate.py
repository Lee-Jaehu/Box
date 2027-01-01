"""AI를 부르기 전의 판단. 부를 까닭이 있는지는 코드가 정하고, 부르지 않은 것까지 agent_gate에 남긴다.

여기에는 기능마다의 규칙이 모여 있다. 규칙이 놓치는 것이 얼마나 되는지는 거른 것의 일부를 표본으로 AI에게 물어서 잰다.
"""

import hashlib
import re

SAMPLE = 10                            # 규칙으로 거른 것 열 가운데 하나는 AI에게도 묻는다
LATE_SHARE = 0.8                       # 소식보다 먼저 이만큼 움직였으면 그 소식은 이유가 아니다
TOGETHER, HALF = 2, 0.5                # 같은 업종의 두 종목이 절반 넘게 같은 쪽으로 움직였으면 업종의 소식을 찾아볼 만하다
MAX_OPEN = 5                           # 사람이 정하지 않은 AI의 가설이 이만큼 쌓였으면 더 받지 않는다
# 움직였다는 것만 전하는 제목. 이유가 될 수 없다
ECHO = re.compile(r"특징주|신고가|신저가|상한가|하한가|\[(?:장중|마감|개장|오전|오후)|시황|(?:주가|장중)[^가-힣]{0,3}(?:급등|급락)")


def note(conn, kind: str, about: str, choice: str, why: str, run: int | None = None) -> None:
    conn.execute("INSERT INTO agent_gate (kind, about, choice, why, run_id) VALUES (%s,%s,%s,%s,%s)", (kind, about, choice, why[:200], run))


def sampled(about: str) -> bool:
    """거른 것 가운데 AI에게도 물어볼 것. 결과를 보고 고르지 못하게 이름만으로 정한다."""
    return int(hashlib.sha256(about.encode()).hexdigest(), 16) % SAMPLE == 0


def leads(facts: list[dict], rest: float, moved) -> tuple[list[dict], str]:
    """(이유일 수 있는 것, 판단의 근거). moved(소식)은 그 소식이 알려지기 전까지 쌓인 미설명 변동(%)이다."""
    out = []
    for f in facts:
        if f["kind"] not in ("공시", "뉴스") or not f["before"] or (f["kind"] == "뉴스" and ECHO.search(f["text"])):
            continue
        done = moved(f)
        if done is None or done * rest <= 0 or abs(done / 100) < LATE_SHARE * abs(rest):
            out.append(f)
    if out:
        return out, f"변동 전에 알려진 소식 {len(out)}건"
    near = [f for f in facts if f["kind"] == "종목" and f["body"].get("rest", 0) * rest > 0 and abs(f["body"]["rest"]) >= HALF * abs(rest)]
    if len(near) >= TOGETHER:
        return near, f"같은 업종 {len(near)}종목 동반 변동"
    return [], "변동 전에 알려진 공시·기사와 업종 동반 변동 없음"
