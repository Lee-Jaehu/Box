"""같은 사건을 전한 소식 묶기. AI에게 같은 말을 여러 번 보내지 않는다.

- 제목이 거의 같고 숫자가 어긋나지 않는 기사만 묶는다. 뜻이 비슷한 것까지 묶지는 않는다.
- 정정, 철회, 취소, 해지는 원래 소식과 다른 사건이다. 묶지 않는다.
- 움직임보다 먼저 나온 것과 뒤에 나온 것은 따로 묶는다. 이유와 뒤늦은 보도가 섞이면 안 된다.
"""

import re
from datetime import datetime

SAME = 0.6                             # 두 글자씩 끊은 조각이 이만큼 겹치면 같은 제목
UNDO = re.compile(r"정정|철회|취소|해지|해제|부인|무산")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _key(title: str) -> tuple[set[str], set[str], bool]:
    plain = re.sub(r"\[[^\]]*\]|[^0-9A-Za-z가-힣]", "", title)
    return {plain[i:i + 2] for i in range(len(plain) - 1)}, {n.replace(",", "") for n in NUMBER.findall(title)}, bool(UNDO.search(title))


def same(a: str, b: str) -> bool:
    (x, m, p), (y, n, q) = _key(a), _key(b)
    if p != q or not x or not y or (m and n and not (m <= n or n <= m)):
        return False
    return len(x & y) / len(x | y) >= SAME


def merge(found: list[dict], at: datetime) -> list[dict]:
    """시각 순서로 온 소식에서 같은 기사를 가장 먼저 나온 것 하나로 줄이고, 몇 건이었는지 적는다. 공시는 묶지 않는다."""
    out: list[dict] = []
    for f in found:
        twin = next((o for o in out if f["kind"] == o["kind"] == "뉴스" and (f["known_at"] <= at) == (o["known_at"] <= at) and same(o["text"], f["text"])), None)
        if twin:
            twin["body"] = {**twin["body"], "same_reports": twin["body"].get("same_reports", 1) + 1}
        else:
            out.append(dict(f))
    return out
