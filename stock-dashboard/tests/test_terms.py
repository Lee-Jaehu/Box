"""화면 파일의 용어가 terms.json과 같고, 쓰지 않기로 한 말이 화면에 없는지 본다."""

import json
import re

from stockdash.config import ROOT

TERMS = json.loads((ROOT / "screens" / "terms.json").read_text(encoding="utf-8"))
HTML = (ROOT / "screens" / "대시보드_화면.html").read_text(encoding="utf-8")
EMBEDDED = re.compile(r'<script type="application/json" id="terms">(.*?)</script>', re.DOTALL)


def test_screen_uses_the_same_terms():
    assert json.loads(EMBEDDED.search(HTML).group(1)) == TERMS


def test_every_term_is_explained_once():
    ids = [t["id"] for t in TERMS["terms"]]
    assert len(set(ids)) == len(ids)
    for t in TERMS["terms"]:
        assert t["plain"] and t["talk"] and t["when"] and t["mean"].endswith(".") and t["source"] in ("기사", "용어집", "일반")
    used = set(re.findall(r"""(?:data-w="|\b[wW]\(')(\w+)""", HTML))
    assert used <= set(ids)


def test_words_we_never_use():
    screen = EMBEDDED.sub("", HTML)
    for n in TERMS["never"]:
        for word in re.sub(r"\(.*?\)", "", n["words"]).split(","):
            assert word.strip() not in screen, word


def test_buttons_have_no_slang():
    slang = [t["talk"] for t in TERMS["terms"]]
    for label in re.findall(r'<button class="go[^>]*>([^<]*)<', HTML):
        assert not [w for w in slang if w in label], label


def test_document_lists_every_term():
    doc = (ROOT / "docs" / "03_화면용어.md").read_text(encoding="utf-8")
    for t in TERMS["terms"]:
        assert f"| **{t['talk']}** | {t['plain']} | {t['when']} | {t['screens']} |" in doc
