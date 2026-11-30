// 사전 로딩과 출제 풀.
//  words.txt   표준국어대사전 표제어(+기초사전 명사) — 단어가 실제로 있는지 판정
//  common.txt  한국어기초사전 명사와 등급(1 초급, 2 중급, 3 고급, 4 없음) — 출제·예시 정답
const fs = require('fs');
const path = require('path');
const { chosung } = require('../public/shared/hangul');

const DATA = path.join(__dirname, '..', 'data');

// 난이도 = 그 초성으로 만들 수 있는 '쉬운 명사'(초급·중급) 개수.
// 너무 많으면(ㅇㅅ 77개) 아무도 안 겹쳐서 긴장감이 없고,
// 너무 적으면(ㅌㅂ 1개) 다들 같은 단어를 써서 전원 0점이 된다.
const DIFFICULTY = {
  easy: { len: 2, min: 35, max: Infinity, label: '쉬움' },
  normal: { len: 2, min: 15, max: 34, label: '보통' },
  hard: { len: 2, min: 7, max: 14, label: '어려움' },
  three: { len: 3, min: 6, max: Infinity, label: '세 글자' },
};

function load() {
  const words = new Set(fs.readFileSync(path.join(DATA, 'words.txt'), 'utf8').split('\n').filter(Boolean));
  const common = new Map(); // pattern -> [{word, level}]
  for (const line of fs.readFileSync(path.join(DATA, 'common.txt'), 'utf8').split('\n')) {
    if (!line) continue;
    const [word, lvl] = line.split('\t');
    const p = chosung(word);
    if (!common.has(p)) common.set(p, []);
    common.get(p).push({ word, level: Number(lvl) });
  }
  const easyCount = (p) => (common.get(p) || []).filter((w) => w.level <= 2).length;

  const pools = {};
  for (const [key, d] of Object.entries(DIFFICULTY)) {
    pools[key] = [...common.keys()].filter((p) => p.length === d.len && easyCount(p) >= d.min && easyCount(p) <= d.max);
  }

  return {
    has: (w) => words.has(w),
    size: words.size,
    pools,
    easyCount,
    // 라운드 뒤 '이런 단어도 있었어요' — 아무도 안 쓴 쉬운 단어
    examples(pattern, exclude, n = 8) {
      return (common.get(pattern) || [])
        .filter((w) => w.level <= 2 && !exclude.has(w.word))
        .sort((a, b) => a.level - b.level || a.word.localeCompare(b.word, 'ko'))
        .slice(0, n)
        .map((w) => w.word);
    },
  };
}

module.exports = { load, DIFFICULTY };
