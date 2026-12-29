"""화면 문구가 docs/03 5절의 기준을 지키는지 본다. API가 주는 문구는 test_screens.py의 예시 자료 시험에서 같은 규칙으로 본다."""

import json
import re

import pytest

from stockdash.config import ROOT
from stockdash.screen.fields import FIELDS

# '필요', '주요'처럼 '요'로 끝나는 낱말은 걸리지 않게 어미만 고른다
TALK = re.compile(r"[가-힣](?:어|아|해|여|예|에|돼|려|져|줘|와|워|봐|켜|써|네|게|까|죠)요(?![가-힣])|죠(?![가-힣])")
AVOID = re.compile(r"보여\s?드|알아두면|쉽게 설명|아래에서 확인|AI가 분석|안심하고|준비 중|예정입니다|기 때문|할 수 있습니다|모두 정상|확인할 것이? 없")
SCREEN = [*sorted((ROOT / "web" / "src").glob("*.ts*")), ROOT / "web" / "index.html", ROOT / "screens" / "terms.json"]
ADMIN = {"Factors.tsx", "Model.tsx", "SurgeLab.tsx", "Lab.tsx", "Ai.tsx"}          # 명령은 분석 엔진 화면에서만 적는다. 데이터 상태의 명령은 서버가 준다


def words(value):
    """JSON 안의 모든 글"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict | list):
        for v in value.values() if isinstance(value, dict) else value:
            yield from words(v)


def bad(text: str) -> str | None:
    found = TALK.search(text) or AVOID.search(text)
    return found and f"{found[0]!r} in {text[max(0, found.start() - 30):found.end() + 10]!r}"


@pytest.mark.parametrize("path", SCREEN, ids=lambda p: p.name)
def test_screens_use_short_financial_wording(path):
    text = path.read_text(encoding="utf-8")
    assert not bad(text)
    if path.name not in ADMIN and path.suffix == ".tsx":
        assert "stockdash " not in re.sub(r"^\s*(?://|/?\*).*$", "", text, flags=re.MULTILINE), "명령은 분석 엔진 화면에만 적는다"


def test_condition_names_use_plain_words():
    """조건 검색에는 말투 바꾸기가 없으므로 정보 이름에 기본 말만 쓴다."""
    talk = [t["talk"] for t in json.loads((ROOT / "screens" / "terms.json").read_text(encoding="utf-8"))["terms"] if t["talk"] != t["plain"]]
    for f in FIELDS:
        assert not bad(f"{f.name} {f.how}") and not [w for w in talk if len(w) > 1 and w in f"{f.name} {f.how}"], f.name


def test_the_rule_itself():
    for ok in ("최소 2일 필요", "주요 변동 종목", "1~2분 소요", "중요 공시", "수요 증가", "아침 요약", "영향 요인", "종목명을 입력하세요", "검증 중"):
        assert not bad(ok), ok
    for no in ("아직 실험 전이에요", "기록이 쌓이면 여기에 보여 드려요", "확인할 것이 없어요", "모두 정상이에요", "평단을 넘었죠", "다시 시도해요", "안심하고 사용"):
        assert bad(no), no
    assert [*words(json.loads('{"a": ["ㄱ", {"b": "ㄴ"}], "c": 1}'))] == ["ㄱ", "ㄴ"]
