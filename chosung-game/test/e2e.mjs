// 종단 테스트: 실제 서버 + 실제 브라우저(Chromium) 여러 개.
//
//  1부  브라우저 9개(사회자 1 + 참가자 8)로 한 라운드를 끝까지 진행하고
//       모든 화면의 점수가 손으로 계산한 기대값과 같은지 확인한다.
//       - 띄어쓰기·문장부호·NFD·쉼표 여러 개 입력
//       - 한글 조합 중 Enter (Chrome 순서, Safari 순서)
//       - 라운드 중 새로고침해도 단어 유지
//       - 이의 제기 → 사회자 인정/기각
//       - 사회자 일시정지/재개 (참가자 입력 잠김)
//  2부  소켓 봇 N명이 동시에 제출 — 서버 점수 = 기대값, 모든 봇이 같은 결과를 받음
//  3부  마감 후 제출 거부, 라운드 취소·지금 끝내기·점수 초기화
//
// 실행: npm run e2e   (BOTS=50 npm run e2e 로 봇 수 조절)
import { createRequire } from 'module';
import assert from 'node:assert/strict';
const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const { io: ioc } = require('socket.io-client');
const { createServer } = require('../src/server.js');
const dictionary = require('../src/dictionary.js');
const os = require('os');
const path = require('path');

const dict = dictionary.load();
const srv = createServer({ port: 0, dict, logDir: path.join(os.tmpdir(), 'chosung-e2e-logs'), publicUrl: undefined, quiet: true });
const port = await srv.listen();
const URL0 = `http://localhost:${port}`;
const log = (...a) => console.log('  ·', ...a);
let failures = 0;
async function step(name, fn) {
  try {
    await fn();
    console.log('✔', name);
  } catch (e) {
    failures++;
    console.log('✘', name, '\n   ', e.message.split('\n').slice(0, 30).join('\n    '));
  }
}

// 기대값이 기대는 사전 사실을 먼저 못박는다
for (const w of ['사과', '수건', '시계', '소금', '세균', '상가', '서기', '선거', '사극', '송곳']) assert.ok(dict.has(w), `사전에 ${w} 있어야 함`);
for (const w of ['사귐', '삼겹']) assert.ok(!dict.has(w), `사전에 ${w} 없어야 함`);
const H = require('../public/shared/hangul.js');
for (const w of ['사과', '수건', '시계', '소금', '세균', '상가', '서기', '선거', '사극', '송곳', '사귐', '삼겹']) assert.equal(H.chosung(w), 'ㅅㄱ', w);

const browser = await chromium.launch();

// ───────────── 1부 ─────────────
// 입력 → 기대 점수 (손으로 계산)
//   사과 P1 P2 P3 → 겹침 · 수건 P1 P6 → 겹침 · 시계 P1 P7 → 겹침
//   소금 P2 · 세균 P3 · 상가 P4 · 서기 P4 · 선거 P5 · 사극 P6 · 송곳 P7 → 각 1점
//   사귐 P5 (사전 X, 사회자 인정) → 1점 · 삼겹 P2 (사전 X, 그대로 기각) → 0점
//   바나나 P1 (초성 불일치) → 제출 안 됨
const PLAYERS = [
  { name: '하나', inputs: ['사과', '수건', '시계', '바나나'] },
  { name: '두리', inputs: ['사과, 소금, 삼겹'] },
  { name: '세찌', inputs: ['사 과!', 'NFD:세균'] },
  { name: '네찌', inputs: ['IME_CHROME:상가', 'IME_SAFARI:서기'] },
  { name: '다섯', inputs: ['선거', '사귐'] },
  { name: '여섯', inputs: ['수건', '사극'] },
  { name: '일곱', inputs: ['시계', 'RELOAD', '송곳'] },
  { name: '여덟', inputs: [] },
];
const EXPECTED = { 하나: 0, 두리: 1, 세찌: 1, 네찌: 2, 다섯: 2, 여섯: 1, 일곱: 1, 여덟: 0 };
const num = (t) => Number(t.trim());
const yes = (page) => page.click('dialog[open] [value="yes"]');

const hostCtx = await browser.newContext();
const host = await hostCtx.newPage();
const pageErrors = [];
host.on('pageerror', (e) => pageErrors.push('host: ' + e.message));
let code;
const players = [];

await step('사회자 방 만들기 + QR', async () => {
  await host.goto(URL0 + '/host');
  await host.waitForFunction(() => document.querySelectorAll('#codeKeys .key').length === 4);
  code = await host.$$eval('#codeKeys .key', (k) => k.map((x) => x.textContent).join(''));
  assert.match(code, /^[A-Z]{4}$/);
  assert.ok((await host.innerHTML('#qr')).includes('<svg'));
  assert.ok((await host.textContent('#joinUrl')).endsWith('/join/' + code));
  log('방 코드', code);
});

await step('참가자 8명 입장 (이름 중복 거부 포함)', async () => {
  for (const p of PLAYERS) {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    page.on('pageerror', (e) => pageErrors.push(p.name + ': ' + e.message));
    await page.goto(`${URL0}/join/${code}`);
    await page.fill('#name', p.name);
    await page.click('#nameForm button');
    await page.waitForSelector('#v-lobby:not(.hidden)');
    players.push({ ...p, page, ctx });
  }
  // 같은 이름으로 한 명 더
  const ctx = await browser.newContext();
  const dup = await ctx.newPage();
  await dup.goto(`${URL0}/join/${code}`);
  await dup.fill('#name', '하나');
  await dup.click('#nameForm button');
  await dup.waitForFunction(() => document.querySelector('#joinErr').textContent.includes('이미 사용'));
  await ctx.close();
  await host.waitForFunction(() => document.querySelector('#pcount').textContent.startsWith('8 /'));
});

await step('설정 서랍에서 저장 후 시작 → 카운트다운 → 초성 공개와 동시에 입력 열림', async () => {
  await host.click('#settingsLink');
  await host.waitForSelector('#settings[open]');
  await host.fill('#s-sec', '20');
  await host.fill('#s-rounds', '1');
  await host.click('input[name="diff"][value="custom"]');
  await host.fill('#s-custom', 'ㅅㄱ');
  await host.click('#saveSettings');
  await host.waitForSelector('#settings', { state: 'hidden' });
  assert.match(await host.textContent('#summary'), /직접 출제 · 20초 · 1라운드/);
  await host.click('#startBtn');
  await host.waitForSelector('#v-round:not(.hidden)');
  for (const p of players) await p.page.waitForSelector('#v-round:not(.hidden)');
  assert.equal(await players[0].page.isDisabled('#word'), true, '카운트다운 중 입력 잠김');
  assert.equal(await players[0].page.evaluate(() => document.querySelector('#glyph').textContent.includes('ㅅㄱ')), false, '카운트다운 중 초성 비공개');
  for (const p of players) await p.page.waitForFunction(() => !document.querySelector('#word').disabled, null, { timeout: 8000 });
  assert.equal((await players[0].page.textContent('#glyph')).trim(), 'ㅅㄱ');
  assert.equal((await host.textContent('#glyphWrap')).trim(), 'ㅅㄱ');
});

await step('사회자 일시정지 → 참가자 입력 잠김 → 재개', async () => {
  await host.click('#pauseBtn');
  await host.waitForSelector('#pausedVeil:not(.hidden)');
  await players[0].page.waitForSelector('#pausedVeil:not(.hidden)');
  assert.equal(await players[0].page.isDisabled('#word'), true);
  const r = await players[0].page.evaluate(() => App.emit('player:submit', { text: '사과' }));
  assert.ok(r.closed, '멈춘 동안 제출 거부');
  await host.click('#resumeBtn');
  await host.waitForSelector('#pausedVeil.hidden', { state: 'attached' });
  for (const p of players) await p.page.waitForFunction(() => !document.querySelector('#word').disabled, null, { timeout: 4000 });
});

// 한글 조합(IME) 이벤트 순서를 브라우저별로 재현
async function imeEnter(page, word, order) {
  await page.evaluate(
    ({ word, order }) => {
      const el = document.querySelector('#word');
      const key = (extra) => new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...extra });
      el.dispatchEvent(new CompositionEvent('compositionstart', { data: '' }));
      // 마지막 글자가 아직 '조합 중' — 화면에는 이미 보이지만 확정 전
      el.value = word;
      if (order === 'chrome') {
        el.dispatchEvent(key({ isComposing: true, keyCode: 229 }));
        el.dispatchEvent(new CompositionEvent('compositionend', { data: word.slice(-1) }));
        // 일부 Chrome/macOS 조합에서는 확정 후 Enter keydown이 한 번 더 온다
        el.dispatchEvent(key({ isComposing: false, keyCode: 13 }));
      } else {
        el.dispatchEvent(new CompositionEvent('compositionend', { data: word.slice(-1) }));
        el.dispatchEvent(key({ isComposing: false, keyCode: 229 }));
      }
    },
    { word, order },
  );
}

// 실제 Chromium IME 경로(CDP): 앞 글자 확정 → 마지막 글자 조합 중 → Enter → 조합 확정.
// 단순 처리(keydown에서 바로 제출하고 비우기)라면 확정된 '가'가 빈 칸에 다시 들어와 남는다.
async function realIme(page, word) {
  const cdp = await page.context().newCDPSession(page);
  await page.focus('#word');
  const head = word.slice(0, -1);
  const last = word.slice(-1);
  if (head) await cdp.send('Input.insertText', { text: head });
  await cdp.send('Input.imeSetComposition', { text: last, selectionStart: 1, selectionEnd: 1 });
  await page.keyboard.press('Enter');
  await cdp.send('Input.insertText', { text: last });
  await cdp.detach();
  await page.waitForTimeout(500); // 보류 제출(최대 300ms)이 끝난 뒤
  return page.inputValue('#word'); // 남은 글자
}
const imeLeftover = {};

await step('참가자 동시 입력 (IME·NFD·새로고침 포함)', async () => {
  await Promise.all(
    players.map(async (p) => {
      for (const raw of p.inputs) {
        if (raw === 'RELOAD') {
          await p.page.reload();
          await p.page.waitForFunction(() => !document.querySelector('#word').disabled && document.querySelectorAll('#myWords .mchip').length > 0, null, { timeout: 6000 });
          continue;
        }
        const before = await p.page.$$eval('#myWords .mchip', (x) => x.length);
        if (raw.startsWith('IME_CHROME:')) imeLeftover[p.name] = await realIme(p.page, raw.slice(11));
        else if (raw.startsWith('IME_SAFARI:')) await imeEnter(p.page, raw.slice(11), 'safari');
        else if (raw.startsWith('NFD:')) {
          await p.page.fill('#word', raw.slice(4).normalize('NFD'));
          await p.page.press('#word', 'Enter');
        } else {
          await p.page.type('#word', raw, { delay: 5 });
          await p.page.press('#word', 'Enter');
        }
        // 서버 응답(목록 갱신 또는 피드백)을 기다린다
        await p.page.waitForFunction(
          (n) => document.querySelectorAll('#myWords .mchip').length > n || document.querySelector('#feedback').textContent,
          before,
          { timeout: 4000 },
        );
      }
    }),
  );
  const words = async (i) => (await players[i].page.$$eval('#myWords .mchip', (x) => x.map((c) => c.firstChild.textContent.trim()))).sort();
  assert.deepEqual(await words(0), ['사과', '수건', '시계']);
  assert.match(await players[0].page.textContent('#feedback'), /초성이 달라요: 바나나/);
  assert.deepEqual(await words(1), ['사과', '삼겹', '소금']);
  assert.deepEqual(await words(2), ['사과', '세균']);
  assert.deepEqual(await words(3), ['상가', '서기'], 'IME 조합 중 Enter: 마지막 글자 유지, 한 번만 제출');
  assert.equal(imeLeftover['네찌'], '', 'IME 확정 직후 입력창에 남은 글자 없음');
  assert.deepEqual(await words(6), ['송곳', '시계'], '새로고침 전 단어 유지');
  assert.ok((await players[4].page.textContent('#myWords')).includes('사전에 없음'), '사전에 없는 단어 표시');
  // 사회자 화면(프로젝터)에는 단어 수만, 단어는 안 보인다
  const hostText = await host.textContent('#v-round');
  assert.ok(!hostText.includes('사과') && !hostText.includes('송곳'));
  const counts = Object.fromEntries(await host.$$eval('#activity .act', (x) => x.map((a) => [a.querySelector('span:not(.av):not(.n)').textContent, Number(a.querySelector('.n').textContent)])));
  assert.deepEqual(counts, { 하나: 3, 두리: 3, 세찌: 2, 네찌: 2, 다섯: 2, 여섯: 2, 일곱: 2, 여덟: 0 }, '사회자 화면 실시간 개수');
});

await step('사회자 지금 마감 → 검토, 참가자 이의, 사회자 인정', async () => {
  await host.click('#closeBtn');
  await yes(host);
  await host.waitForSelector('#v-review:not(.hidden)');
  await players[1].page.waitForSelector('#v-review:not(.hidden)');
  // 두리가 사귐에 이의 → 사회자 화면에 ⚑ 1
  await players[1].page.click('[data-flag="사귐"]');
  await host.waitForFunction(() => [...document.querySelectorAll('#issues .issue')].some((el) => el.textContent.includes('사귐') && el.textContent.includes('이의 1')));
  // 확인이 필요한 단어 = 사전에 없는 사귐·삼겹 두 개
  const shown = await host.$$eval('#issues .issue .w', (x) => x.map((b) => b.textContent).sort());
  assert.deepEqual(shown, ['사귐', '삼겹']);
  // 모든 단어 구름: 사과는 3명이 씀
  assert.ok((await host.textContent('#cloud [data-pin="사과"]')).includes('3'));
  await host.click('[data-decide="사귐"][data-v="true"]');
  await host.waitForFunction(() => document.querySelector('[data-decide="사귐"][data-v="true"]')?.classList.contains('on-ok'));
});

await step('결과 공개: 모든 화면의 점수 = 손으로 계산한 기대값', async () => {
  await host.click('#revealBtn');
  await host.waitForSelector('#v-reveal:not(.hidden)');
  await host.click('#allBtn');
  const hostScores = Object.fromEntries(
    (await host.$$eval('#rows .rrow', (rows) => rows.map((r) => [r.querySelector('.who b').textContent, r.querySelector('.pts').textContent]))).map(([n, t]) => [n, num(t)]),
  );
  assert.deepEqual(hostScores, EXPECTED, '사회자 화면');
  for (const p of players) {
    await p.page.waitForSelector('#v-reveal:not(.hidden)');
    await p.page.waitForFunction((v) => document.querySelector('#myScore').textContent === String(v), EXPECTED[p.name], { timeout: 3000 }).catch(() => {});
    const mine = num(await p.page.textContent('#myScore'));
    assert.equal(mine, EXPECTED[p.name], p.name + ' 화면');
    const ranks = Object.fromEntries(
      await p.page.$$eval('#revealRank .r', (rows) => rows.map((r) => [r.querySelector('.nm').textContent.replace(' (나)', ''), Number(r.querySelector('.pt').textContent)])),
    );
    assert.deepEqual(ranks, EXPECTED, p.name + ' 화면의 누적 순위');
  }
  const p1 = await players[0].page.$$eval('#myResult .pws', (x) => x.map((w) => w.className + ':' + w.querySelector('.t').textContent));
  assert.deepEqual(p1.sort(), ['pws dup:사과', 'pws dup:수건', 'pws dup:시계']);
  assert.match(await players[0].page.textContent('#myResult'), /두리, 세찌도 씀/, '누구와 겹쳤는지 보인다');
  const p2 = await players[1].page.$$eval('#myResult .pws', (x) => x.map((w) => w.className + ':' + w.querySelector('.t').textContent));
  assert.ok(p2.includes('pws rejected:삼겹') && p2.includes('pws unique:소금'), p2.join(','));
  log('점수', JSON.stringify(hostScores));
});

await step('최종 결과', async () => {
  assert.match(await host.textContent('#nextBtn'), /최종 순위/);
  await host.click('#nextBtn');
  await host.waitForSelector('#v-final:not(.hidden)');
  await players[3].page.waitForSelector('#v-final:not(.hidden)');
  assert.deepEqual(await host.$$eval('#podium .r1 .pt', (x) => x.map((e) => e.textContent)), ['2점', '2점'], '네찌·다섯 2점 공동 1등 → 같은 높이의 1등 단상 두 개');
  assert.equal(await players[3].page.textContent('#myPlace'), '1등');
});

await step('브라우저 콘솔 에러 0', async () => assert.deepEqual(pageErrors, []));
await browser.close();

// ───────────── 2부: 소켓 봇 동시 접속 ─────────────
const BOTS = Number(process.env.BOTS) || 30;
await step(`봇 ${BOTS}명 동시 제출 + 진행 제어(취소·일시정지·끝내기·초기화)`, async () => {
  const emit = (s, ev, arg) => new Promise((res) => s.emit(ev, arg, res));
  const connect = () => new Promise((res) => {
    const s = ioc(URL0, { transports: ['websocket'], forceNew: true });
    s.on('connect', () => res(s));
  });
  const hostS = await connect();
  const { code } = await emit(hostS, 'host:create', { maxPlayers: BOTS, roundSeconds: 10, rounds: 5, difficulty: 'custom', customPatterns: 'ㅅㄱ' });
  // 공통 단어 3개(모두 겹침) + 봇마다 고유 단어 1개 (사전에 있는 ㅅㄱ 단어에서 뽑음)
  const pool = dict.pools ? [...require('fs').readFileSync(path.join(path.dirname(require.resolve('../src/dictionary.js')), '..', 'data', 'words.txt'), 'utf8').split('\n')].filter((w) => w.length === 2 && require('../public/shared/hangul.js').chosung(w) === 'ㅅㄱ' && !['사과', '수건', '시계'].includes(w)) : [];
  assert.ok(pool.length >= BOTS, '고유 단어 후보');
  const bots = await Promise.all(Array.from({ length: BOTS }, () => connect()));
  const states = new Map();
  bots.forEach((b, i) => b.on('state', (s) => states.set(i, s)));
  const joined = await Promise.all(bots.map((b, i) => emit(b, 'player:join', { code, name: 'bot' + i })));
  assert.ok(joined.every((j) => j.id), JSON.stringify(joined.find((j) => j.error)));
  const over = await emit(await connect(), 'player:join', { code, name: 'overflow' });
  assert.match(over.error, /정원/, '정원 초과 거부');
  await emit(hostS, 'host:start', {});
  await new Promise((r) => setTimeout(r, 3100));
  // 모두 같은 순간에 쏟아 붓는다
  const t0 = Date.now();
  const res = await Promise.all(bots.map((b, i) => emit(b, 'player:submit', { text: ['사과', '수건', '시계', pool[i]].join(',') })));
  log(`${BOTS * 4}개 단어 제출 응답 ${Date.now() - t0}ms`);
  assert.ok(res.every((r) => r.words && r.words.length === 4));
  await emit(hostS, 'host:close', {});
  await emit(hostS, 'host:reveal', {});
  await new Promise((r) => setTimeout(r, 300));
  const room = srv.rooms.get(code);
  const totals = room.totals();
  assert.equal(Object.keys(totals).length, BOTS);
  joined.forEach((j, i) => assert.equal(totals[j.id], 1, `bot${i}: 고유 단어 1점, 공통 단어 0점`));
  const views = [...states.values()].map((s) => JSON.stringify(s.result.rows.map((r) => [r.name, r.score])));
  assert.equal(states.size, BOTS);
  assert.equal(new Set(views).size, 1, '모든 봇이 같은 결과');

  // ───────────── 3부 ─────────────
  await emit(hostS, 'host:start', {});
  await new Promise((r) => setTimeout(r, 3100));
  await emit(hostS, 'host:close', {});
  const late = await emit(bots[0], 'player:submit', { text: '사과' });
  assert.ok(late.closed, '마감 후 제출 거부');

  // 검토 중 라운드 취소 → 대기실, 점수 그대로, 다음 시작은 다시 2라운드
  assert.ok((await emit(hostS, 'host:cancel', {})).ok);
  assert.equal(room.phase, 'lobby');
  assert.equal(room.roundNo, 1);
  assert.ok(Object.values(room.totals()).every((t) => t === 1));
  await emit(hostS, 'host:start', {});
  assert.equal(room.round.no, 2);
  // 일시정지 중 마감 타이머가 돌지 않는다: 10초 라운드를 멈추고 12초 기다려도 진행 중
  await new Promise((r) => setTimeout(r, 3200));
  assert.ok((await emit(hostS, 'host:pause', {})).ok);
  assert.ok((await emit(bots[0], 'player:submit', { text: '사과' })).closed, '멈춘 동안 제출 거부');
  await new Promise((r) => setTimeout(r, 11500));
  assert.equal(room.phase, 'round', '멈춘 동안 마감되지 않음');
  assert.ok((await emit(hostS, 'host:unpause', {})).ok);
  assert.equal((await emit(bots[0], 'player:submit', { text: '사과' })).results[0].status, 'ok');
  // 지금 끝내기 → 진행 중 라운드는 버리고 최종
  assert.ok((await emit(hostS, 'host:finish', {})).ok);
  assert.equal(room.phase, 'final');
  assert.ok(Object.values(room.totals()).every((t) => t === 1));
  // 점수 초기화 → 참가자 유지, 점수 0
  assert.ok((await emit(hostS, 'host:reset', {})).ok);
  assert.equal(room.players.size, BOTS);
  assert.ok(Object.values(room.totals()).every((t) => t === 0));
  // 잘못된 메시지(null)를 보내도 서버가 죽지 않는다
  const bad = await emit(hostS, 'host:resume', null);
  assert.ok(bad.error);
  [...bots, hostS].forEach((b) => b.close());
});

await srv.close();
console.log(failures ? `\n${failures}개 실패` : '\n전부 통과');
process.exit(failures ? 1 : 0);
