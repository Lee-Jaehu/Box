"""분석엔진 설계 자료(영향 항목, 첫 관계, 화면 그림)가 서로 맞는지 본다."""

import csv
import json
import re

from stockdash.config import ROOT

FACTORS = list(csv.DictReader((ROOT / "config" / "factors.csv").open(encoding="utf-8")))
EDGES = list(csv.DictReader((ROOT / "config" / "edges_seed.csv").open(encoding="utf-8")))
DOC = (ROOT / "docs" / "04_분석엔진_설계서.md").read_text(encoding="utf-8")


def test_factor_list_is_complete():
    assert len({f["id"] for f in FACTORS}) == len(FACTORS) == 505
    assert {int(f["area"]) for f in FACTORS} == set(range(21))
    assert {int(f["top20"]) for f in FACTORS if f["top20"]} == set(range(1, 21))
    for f in FACTORS:
        assert f["grade"] in "ABCDEX" and f["past"] in ("있음", "수정값", "확인", "없음"), f
        assert f["grade"] != "X" or (f["note"] and not f["first"]), f  # 안 모으는 것에는 이유가 있다


def test_every_edge_says_why_and_when():
    names = {f["id"]: f["name"] for f in FACTORS}
    pairs = {(e["src"], e["dst"]) for e in EDGES}
    assert len(pairs) == len(EDGES)
    for e in EDGES:
        assert len(e["why"]) >= 5 and (e["sign"] == "?") == bool(e["condition"]), e
        for side in ("src", "dst"):
            assert (e[f"{side}_kind"] == "요인") == bool(e[f"{side}_factor"]), e
            assert not e[f"{side}_factor"] or names[e[f"{side}_factor"]] == e[side], e
    assert len({e["dst"] for e in EDGES if e["dst_kind"] == "업종"}) == 24


def test_document_counts_match_the_files():
    for area in range(1, 21):
        rows = [f for f in FACTORS if int(f["area"]) == area]
        n = [sum(f["grade"] == g for f in rows) for g in "ABCDEX"]
        cells = " | ".join(str(x) for x in [len(rows), *n, sum(f["first"] == "1" for f in rows)])
        assert f"| {area}. {rows[0]['area_name']} | {cells} |" in DOC, area
    assert {int(n) for n in re.findall(r"관계 (\d+)개[\],]", DOC)} == {len(EDGES)}


def test_screen_never_uses_forbidden_words():
    html = (ROOT / "screens" / "분석_화면.html").read_text(encoding="utf-8")
    terms = json.loads((ROOT / "screens" / "terms.json").read_text(encoding="utf-8"))
    for n in terms["never"]:
        for word in re.sub(r"\(.*?\)", "", n["words"]).split(","):
            assert word.strip() not in html, word
    assert "모두 가상이에요" in html and "매수 승인" not in html and "매도 승인" not in html
