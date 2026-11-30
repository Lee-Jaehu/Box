// 방 상태 머신 테스트 — 시계를 직접 넣어서 마감·지연 제출을 검증한다.
const test = require('node:test');
const assert = require('node:assert/strict');
const { Room, GRACE_MS, COUNTDOWN_MS } = require('../src/game');
const dictionary = require('../src/dictionary');

const dict = dictionary.load();

function room(settings = {}) {
  return new Room({ code: 'TEST', dict, rng: () => 0, settings: { roundSeconds: 30, ...settings } });
}

test('실제 사전: 흔한 단어는 있고, 비표준 표기는 없다', () => {
  for (const w of ['사과', '컴퓨터', '김치찌개', '워크숍', '스마트폰']) assert.ok(dict.has(w), w);
  for (const w of ['워크샵', '카톡']) assert.ok(!dict.has(w), w);
});

test('출제 풀: 난이도마다 초성이 충분하고, 쉬운 단어 수 구간을 지킨다', () => {
  for (const k of ['easy', 'normal', 'hard', 'three']) assert.ok(dict.pools[k].length >= 10, k);
  for (const p of dict.pools.normal) {
    const n = dict.easyCount(p);
    assert.ok(n >= 15 && n <= 34, `${p} ${n}`);
  }
});

test('정원·이름 중복·재접속', () => {
  const r = room({ maxPlayers: 2 });
  const a = r.join({ name: '민수' });
  assert.ok(a.player);
  assert.match(r.join({ name: '민수' }).error, /이미 사용/);
  const b = r.join({ name: '지영' });
  assert.ok(b.player);
  assert.match(r.join({ name: '철수' }).error, /정원/);
  // 같은 토큰이면 정원이 차도 다시 들어온다
  const again = r.join({ name: '', playerToken: a.player.token });
  assert.equal(again.player.id, a.player.id);
  assert.equal(again.rejoined, true);
});

test('카운트다운 전·마감 후 제출 거부, 유예 시간 안은 허용', () => {
  const r = room();
  const { player } = r.join({ name: 'A' });
  const t0 = 1_000_000;
  r.start(t0, 'ㅅㄱ');
  assert.ok(r.submit(player.id, '사과', t0 + 100).closed, '카운트다운 중');
  assert.equal(r.submit(player.id, '사과', t0 + COUNTDOWN_MS).results[0].status, 'ok');
  const end = r.round.endsAt;
  assert.equal(r.submit(player.id, '수건', end + GRACE_MS - 1).results[0].status, 'ok', '유예 시간 안');
  assert.ok(r.submit(player.id, '시계', end + GRACE_MS + 1).closed, '유예 시간 후');
  assert.equal(r.close(end), false, '유예 전에는 닫지 않음');
  assert.equal(r.close(end + GRACE_MS), true);
  assert.equal(r.phase, 'review');
  assert.deepEqual(r.round.entries.get(player.id).map((x) => x.word), ['사과', '수건']);
});

test('제출 결과 상태: repeat / mismatch / jamo', () => {
  const r = room();
  const { player } = r.join({ name: 'A' });
  r.start(0, 'ㅅㄱ');
  const res = r.submit(player.id, '사과, 사 과, 바나나, 사ㄱ', COUNTDOWN_MS).results.map((x) => x.status);
  assert.deepEqual(res, ['ok', 'repeat', 'mismatch', 'jamo']);
  assert.equal(r.round.raw.length, 4, '원본 입력은 전부 로그에 남는다');
});

test('전체 흐름: 검토 → 판정·묶기 → 공개 → 다시 검토 → 누적 점수', () => {
  const r = room({ rounds: 2 });
  const A = r.join({ name: 'A' }).player.id;
  const B = r.join({ name: 'B' }).player.id;
  const C = r.join({ name: 'C' }).player.id;
  r.start(0, 'ㅇㅋㅅ');
  const t = COUNTDOWN_MS + 1000;
  r.submit(A, '워크숍', t);
  r.submit(B, '워크샵', t);
  r.submit(C, '아카시아'.slice(0, 3), t); // '아카시' — 사전에 없음
  r.close(r.round.endsAt + GRACE_MS);

  // 사전대로라면: A 1점(워크숍), B 0(워크샵 사전 X), C 0
  assert.deepEqual(r.tally().perPlayer[A].score, 1);
  const list = r.reviewList();
  assert.equal(list.find((x) => x.word === '워크샵').inDict, false);

  // 사회자: 워크샵을 워크숍으로 묶는다 → A·B 겹침 0점
  assert.ok(r.merge('워크샵', '워크숍').ok);
  assert.match(r.merge('워크숍', '워크샵').error, /순환/);
  // 사회자: 아카시 인정 → C 1점
  r.decide('아카시', true);
  r.challenge(A, '아카시');
  assert.deepEqual(r.reviewList().find((x) => x.word === '아카시').challenges, ['A']);

  r.reveal();
  assert.deepEqual(r.totals(), { [A]: 0, [B]: 0, [C]: 1 });
  const log = r.logRecord();
  assert.equal(log.raw.length, 3);
  assert.deepEqual(log.merges, { 워크샵: '워크숍' });

  // 다시 검토하면 점수가 빠지고, 판정을 바꿔 다시 공개할 수 있다
  r.reopen();
  assert.deepEqual(r.totals(), { [A]: 0, [B]: 0, [C]: 0 });
  r.unmerge('워크샵');
  r.reveal();
  assert.deepEqual(r.totals(), { [A]: 1, [B]: 0, [C]: 1 });

  // 2라운드
  assert.ok(r.start(100000).ok);
  assert.equal(r.round.no, 2);
  r.forceClose(100000);
  r.reveal();
  assert.equal(r.lastRound ?? r.roundNo >= r.settings.rounds, true);
  assert.match(r.start(200000).error, /마지막/);
  assert.ok(r.finish().ok);
});

test('설정 검증', () => {
  const r = room();
  r.join({ name: 'A' });
  r.join({ name: 'B' });
  r.join({ name: 'C' });
  assert.match(r.updateSettings({ maxPlayers: 2 }).error, /이미 3명/);
  assert.match(r.updateSettings({ difficulty: 'custom', customPatterns: '' }).error, /초성/);
  assert.ok(r.updateSettings({ difficulty: 'custom', customPatterns: 'ㅅㄱ, ㄱㅊ 가나 ㅎ' }).ok);
  assert.deepEqual(r.settings.customPatterns, ['ㅅㄱ', 'ㄱㅊ', 'ㅎ']);
  assert.equal(r.updateSettings({ roundSeconds: 99999 }).ok, true);
  assert.equal(r.settings.roundSeconds, 300);
});

test('라운드 중 사회자 스냅샷에 단어가 새지 않는다', () => {
  const r = room();
  const A = r.join({ name: 'A' }).player.id;
  r.start(0, 'ㅅㄱ');
  r.submit(A, '사과', COUNTDOWN_MS);
  const hostView = JSON.stringify(r.publicState(COUNTDOWN_MS, 'host'));
  assert.ok(!hostView.includes('사과'));
  assert.equal(r.publicState(COUNTDOWN_MS, 'host').players[0].count, 1);
  assert.deepEqual(r.publicState(COUNTDOWN_MS, A).myWords, [{ word: '사과', inDict: true }]);
});
