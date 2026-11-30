#!/usr/bin/env python3
"""국립국어원 사전 XML(덤프) → 게임용 단어 목록.

원천: https://github.com/spellcheck-ko/korean-dict-nikl (국립국어원 배포본, CC BY-SA 2.0 KR)
  - stdict/*.xml  표준국어대사전  → data/words.txt   (유효 단어 판정용)
  - krdict/*.xml  한국어기초사전 → data/common.txt  (출제 풀 · 예시 정답용, 등급 포함)

사용법:  python3 scripts/build-dict.py <korean-dict-nikl 체크아웃 경로>
파일은 하나씩 읽고 바로 버리므로 전체 덤프를 메모리에 올리지 않는다.
"""
import os, re, sys, glob, collections

HANGUL = re.compile(r'^[가-힣]{2,8}$')
EXCLUDE_POS = {'조사', '어미', '접사', '품사 없음'}
EXCLUDE_SENSE = {'방언', '북한어', '옛말'}

def clean(word):
    # '가나다-순' '턱솔^이음' '가1' 같은 사전 표기를 실제 단어로
    return re.sub(r'[-^\d\s]', '', word)

def stdict(paths, stats):
    out = set()
    item_re = re.compile(r'<item>(.*?)</item>', re.S)
    for p in paths:
        with open(p, encoding='utf-8') as f:
            text = f.read()
        for m in item_re.finditer(text):
            it = m.group(1)
            stats['std_items'] += 1
            if '<word_unit>단어</word_unit>' not in it:
                continue
            w = re.search(r'<word><!\[CDATA\[(.*?)\]\]></word>', it)
            if not w:
                continue
            word = clean(w.group(1))
            if not HANGUL.match(word):
                continue
            pos = set(re.findall(r'<pos>(.*?)</pos>', it))
            if pos and pos <= EXCLUDE_POS:
                stats['std_skip_pos'] += 1
                continue
            senses = re.findall(r'<sense_info>\s*<sense_code>\d+</sense_code>\s*<type>(.*?)</type>', it)
            if senses and all(s in EXCLUDE_SENSE for s in senses):
                stats['std_skip_dialect'] += 1
                continue
            out.add(word)
        print(f'  {os.path.basename(p)}: {len(out)} words so far', file=sys.stderr)
    return out

LEVEL_RANK = {'초급': 1, '중급': 2, '고급': 3, '없음': 4}

def krdict(paths, stats):
    out = {}
    entry_re = re.compile(r'<LexicalEntry[^>]*>(.*?)</LexicalEntry>', re.S)
    for p in paths:
        with open(p, encoding='utf-8') as f:
            text = f.read()
        for m in entry_re.finditer(text):
            e = m.group(1)
            if 'att="lexicalUnit" val="단어"' not in e:
                continue
            w = re.search(r'att="writtenForm" val="([^"]*)"', e)
            pos = re.search(r'att="partOfSpeech" val="([^"]*)"', e)
            lvl = re.search(r'att="vocabularyLevel" val="([^"]*)"', e)
            if not (w and pos and pos.group(1) == '명사'):
                continue
            word = clean(w.group(1))
            if not HANGUL.match(word):
                continue
            rank = LEVEL_RANK.get(lvl.group(1) if lvl else '없음', 4)
            out[word] = min(rank, out.get(word, 9))
        print(f'  {os.path.basename(p)}: {len(out)} nouns so far', file=sys.stderr)
    return out

def main():
    root = sys.argv[1]
    here = os.path.dirname(os.path.abspath(__file__))
    data = os.path.join(here, '..', 'data')
    stats = collections.Counter()
    std = stdict(sorted(glob.glob(os.path.join(root, 'stdict', '*.xml'))), stats)
    kr = krdict(sorted(glob.glob(os.path.join(root, 'krdict', '*.xml'))), stats)
    # 기초사전 명사는 표준국어대사전에 없더라도(신어 등) 유효 단어로 인정
    valid = std | set(kr)
    with open(os.path.join(data, 'words.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(sorted(valid)) + '\n')
    with open(os.path.join(data, 'common.txt'), 'w', encoding='utf-8') as f:
        for w, r in sorted(kr.items()):
            f.write(f'{w}\t{r}\n')
    print(dict(stats), f'valid={len(valid)} std={len(std)} common={len(kr)}', file=sys.stderr)

if __name__ == '__main__':
    main()
