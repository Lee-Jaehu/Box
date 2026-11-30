// 채점 고정 테스트. 기대 점수는 모두 사람이 규칙을 보고 손으로 계산했다.
// 입력은 '원본 문자열' → 정규화·초성 검사 → 채점의 전체 경로를 탄다.
const test = require('node:test');
const assert = require('node:assert/strict');
const H = require('../public/shared/hangul');
const { score } = require('../src/scoring');

// 테스트용 작은 사전 (실제 사전과 무관하게 규칙만 본다)
const DICT = new Set(['사과', '수건', '시계', '사극', '소금', '상가', '세균', '서기', '선거', '김치', '고추', '가치', '감초', '기차', '워크숍', '연기', '얼굴']);

function play(pattern, raw, { decisions = {}, merges = {} } = {}) {
  const entries = {};
  for (const [pid, list] of Object.entries(raw)) {
    entries[pid] = list
      .flatMap(H.splitEntries)
      .map((x) => H.check(x, pattern))
      .filter((c) => c.status === 'ok')
      .map((c) => c.word);
  }
  const verdict = (w) => (w in decisions ? decisions[w] : DICT.has(w));
  const r = score(entries, verdict, merges);
  return Object.fromEntries(Object.entries(r.perPlayer).map(([k, v]) => [k, v.score]));
}

const CASES = [
  // [이름, 초성, 입력, 기대 점수, 옵션]
  ['아무도 안 겹침', 'ㅅㄱ', { A: ['사과', '수건'], B: ['시계'], C: ['소금'] }, { A: 2, B: 1, C: 1 }],
  ['둘이 겹치면 둘 다 0점', 'ㅅㄱ', { A: ['사과', '수건'], B: ['사과'] }, { A: 1, B: 0 }],
  ['셋이 겹쳐도 0점', 'ㅅㄱ', { A: ['사과'], B: ['사과'], C: ['사과', '시계'] }, { A: 0, B: 0, C: 1 }],
  ['혼자 같은 단어 두 번은 한 번', 'ㅅㄱ', { A: ['사과', '사과', '사과'] }, { A: 1 }],
  ['혼자 두 번 써도 남과 겹치면 0', 'ㅅㄱ', { A: ['사과', '사과'], B: ['사과'] }, { A: 0, B: 0 }],
  ['띄어쓰기 무시 → 겹침', 'ㅅㄱ', { A: ['사 과'], B: ['사과'] }, { A: 0, B: 0 }],
  ['문장부호·이모지 무시', 'ㅅㄱ', { A: ['사과!!'], B: ['🍎사과.'] }, { A: 0, B: 0 }],
  ['NFD(자모 분리형) 입력도 같은 단어', 'ㅅㄱ', { A: ['사과'.normalize('NFD')], B: ['사과'] }, { A: 0, B: 0 }],
  ['초성 불일치는 제외', 'ㅅㄱ', { A: ['사과', '바나나', '김치'] }, { A: 1 }],
  ['조사가 붙으면 글자 수가 달라 제외', 'ㅅㄱ', { A: ['사과를', '사과'] }, { A: 1 }],
  ['조합 중 낱자 섞이면 제외', 'ㅅㄱ', { A: ['사ㄱ', '수건'] }, { A: 1 }],
  ['영문·숫자만은 제외', 'ㅅㄱ', { A: ['apple', '123', '수건'] }, { A: 1 }],
  ['쉼표로 여러 개 한 번에', 'ㅅㄱ', { A: ['사과, 수건, 시계'], B: ['수건'] }, { A: 2, B: 0 }],
  ['줄바꿈으로 여러 개 붙여넣기', 'ㅅㄱ', { A: ['사과\n수건\n\n시계'] }, { A: 3 }],
  ['사전에 없는 단어는 0점', 'ㅅㄱ', { A: ['사기꾼'.slice(0, 2), '수건'] }, { A: 1 }], // '사기'는 테스트 사전에 없음
  ['사전에 없는 단어는 겹침 계산에서도 빠짐', 'ㅅㄱ', { A: ['사기', '수건'], B: ['사기'] }, { A: 1, B: 0 }],
  ['사회자 인정 → 점수', 'ㅅㄱ', { A: ['사기'], B: ['수건'] }, { A: 1, B: 1 }, { decisions: { 사기: true } }],
  ['사회자 인정했지만 둘이 겹침', 'ㅅㄱ', { A: ['사기'], B: ['사기'] }, { A: 0, B: 0 }, { decisions: { 사기: true } }],
  ['사회자 기각 → 사전에 있어도 0점', 'ㅅㄱ', { A: ['사과', '수건'] }, { A: 1 }, { decisions: { 사과: false } }],
  ['기각된 단어는 겹침도 없음', 'ㅅㄱ', { A: ['사과'], B: ['사과', '수건'] }, { A: 0, B: 1 }, { decisions: { 사과: false } }],
  ['같은 단어로 묶으면 겹침', 'ㅇㅋㅅ', { A: ['워크숍'], B: ['워크샵'] }, { A: 0, B: 0 }, { merges: { 워크샵: '워크숍' } }],
  ['묶지 않으면 비표준 표기는 기각', 'ㅇㅋㅅ', { A: ['워크숍'], B: ['워크샵'] }, { A: 1, B: 0 }],
  ['한 사람이 별칭과 대표를 다 써도 1개', 'ㅇㅋㅅ', { A: ['워크숍', '워크샵'] }, { A: 1 }, { merges: { 워크샵: '워크숍' } }],
  ['묶음 사슬 A→B→C', 'ㄱㅊ', { A: ['김치'], B: ['감초'], C: ['고추'] }, { A: 0, B: 0, C: 0 }, { merges: { 김치: '감초', 감초: '고추' } }],
  ['순환 묶음이어도 멈춤', 'ㄱㅊ', { A: ['김치'], B: ['감초'] }, { A: 0, B: 0 }, { merges: { 김치: '감초', 감초: '김치' } }],
  ['아무것도 안 쓴 사람은 0점', 'ㄱㅊ', { A: [], B: ['기차'] }, { A: 0, B: 1 }],
  ['많은 인원: 10명 중 한 명만 쓴 단어', 'ㄱㅊ', Object.fromEntries([...'ABCDEFGHIJ'].map((p, i) => [p, i === 0 ? ['김치', '기차'] : ['김치']])), Object.fromEntries([...'ABCDEFGHIJ'].map((p, i) => [p, i === 0 ? 1 : 0]))],
  ['3글자 초성', 'ㅇㄱ', { A: ['연기', '얼굴'], B: ['얼 굴'] }, { A: 1, B: 0 }],
];

for (const [name, pattern, raw, expected, opts] of CASES) {
  test(name, () => assert.deepEqual(play(pattern, raw, opts), expected));
}

test('고정 케이스는 20개 이상', () => assert.ok(CASES.length >= 20));

test('초성 공식', () => {
  assert.equal(H.chosung('사과'), 'ㅅㄱ');
  assert.equal(H.chosung('까치'), 'ㄲㅊ');
  assert.equal(H.chosung('힣'), 'ㅎ');
  assert.equal(H.chosung('가'), 'ㄱ');
  assert.equal(H.chosung('쀍'), 'ㅃ');
});

test('정규화', () => {
  assert.deepEqual(H.normalize('  김치 찌개! '), { word: '김치찌개', stray: false });
  assert.deepEqual(H.normalize('사ㄱ'), { word: '사', stray: true });
  assert.equal(H.normalize('사과').word, '사과'); // 조합형 자모 → NFC
  assert.equal(H.check('사과', 'ㅅㄱ').status, 'ok');
  assert.equal(H.check('', 'ㅅㄱ').status, 'empty');
  assert.equal(H.check('사과를', 'ㅅㄱ').status, 'mismatch');
});
