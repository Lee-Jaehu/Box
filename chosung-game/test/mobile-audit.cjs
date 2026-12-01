// 휴대폰·태블릿·노트북 반응형 점검: 기기별로 참가자/사회자 화면의 모든 단계를 돌며
// 가로 넘침, 작은 터치 영역(<40px), 16px 미만 입력(iOS 확대), 키보드에 가리는 입력칸,
// 네트워크 끊김 후 재연결, 새로고침 후 단어 복원을 확인하고 스크린샷을 남긴다.
// 실행: npm run audit:mobile [스크린샷 폴더]
const { chromium, devices } = require('playwright');
const { createServer } = require(require('path').join(__dirname, '..', 'src', 'server.js'));
const OUT = process.argv[2] || require('fs').mkdtempSync(require('path').join(require('os').tmpdir(), 'chosung-mobile-'));
console.log('스크린샷:', OUT);
const PLAYER_DEVICES = [
  ['iphone-se', devices['iPhone SE']],
  ['iphone-14', devices['iPhone 14']],
  ['galaxy-s9', devices['Galaxy S9+']],
  ['pixel-7', devices['Pixel 7']],
  ['iphone-14-land', devices['iPhone 14 landscape']],
  ['ipad-mini', devices['iPad Mini']],
  ['laptop-1280', { viewport: { width: 1280, height: 720 } }],
  ['desktop-1920', { viewport: { width: 1920, height: 1080 } }],
];
const HOST_VIEWS = [
  ['host-1024', { viewport: { width: 1024, height: 768 } }],
  ['host-1366', { viewport: { width: 1366, height: 768 } }],
  ['host-1920', { viewport: { width: 1920, height: 1080 } }],
  ['host-ipad', devices['iPad (gen 7)']],
  ['host-phone', devices['iPhone 14']],
];
const findings = [];
const note = (dev, state, msg) => findings.push(`${dev} | ${state} | ${msg}`);

async function check(page, dev, state, { touch }) {
  const r = await page.evaluate((touch) => {
    const W = document.documentElement.clientWidth;
    const out = { overflowX: document.documentElement.scrollWidth - W, offRight: [], small: [], tinyInput: [] };
    const visible = (el) => { const s = getComputedStyle(el); const b = el.getBoundingClientRect(); return s.display !== 'none' && s.visibility !== 'hidden' && b.width > 0 && b.height > 0 && !el.closest('.hidden'); };
    for (const el of document.querySelectorAll('body *')) {
      if (!visible(el) || el.closest('#glyph') || el.closest('dialog:not([open])')) continue;
      const b = el.getBoundingClientRect();
      if (b.right > W + 1 && !el.closest('.menu')) out.offRight.push(`${el.tagName.toLowerCase()}.${String(el.className).split(' ')[0]} →${Math.round(b.right)}`);
    }
    if (touch) for (const el of document.querySelectorAll('button, a, input, select, label.choice, [data-del]')) {
      if (!visible(el)) continue;
      const b = el.getBoundingClientRect();
      if (Math.min(b.width, b.height) < 40) out.small.push(`${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}.${String(el.className).split(' ')[0]} ${Math.round(b.width)}×${Math.round(b.height)}`);
    }
    for (const el of document.querySelectorAll('input, select, textarea')) {
      if (!visible(el)) continue;
      const fs = parseFloat(getComputedStyle(el).fontSize);
      if (fs < 16) out.tinyInput.push(`${el.id || el.className} ${fs}px`);
    }
    return out;
  }, touch);
  if (r.overflowX > 0) note(dev, state, `가로 넘침 ${r.overflowX}px: ${r.offRight.slice(0, 4).join(', ')}`);
  else if (r.offRight.length) note(dev, state, `화면 밖 요소(스크롤은 없음): ${r.offRight.slice(0, 3).join(', ')}`);
  if (r.small.length) note(dev, state, `작은 터치 영역(<40px): ${[...new Set(r.small)].slice(0, 6).join(', ')}`);
  if (r.tinyInput.length) note(dev, state, `16px 미만 입력(iOS 확대 유발): ${r.tinyInput.join(', ')}`);
  await page.screenshot({ path: `${OUT}/${dev}__${state}.png` });
}

(async () => {
  const srv = createServer({ port: 0, quiet: true, logDir: OUT + '/logs' });
  const port = await srv.listen();
  const B = 'http://localhost:' + port;
  const b = await chromium.launch();
  const errs = [];

  const host = await (await b.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  host.on('pageerror', (e) => errs.push('host ' + e.message));
  await host.goto(B + '/host');
  await host.waitForFunction(() => document.querySelectorAll('#codeKeys .key').length === 4);
  const code = await host.$$eval('#codeKeys .key', (k) => k.map((x) => x.textContent).join(''));
  // 설정: 직접 출제 ㅅㄱ, 60초
  await host.click('#settingsLink');
  await host.click('input[value="custom"]');
  await host.fill('#s-custom', 'ㅅㄱ ㄱㅊ');
  await host.fill('#s-sec', '60');
  await host.click('#saveSettings');
  await host.waitForSelector('#settings', { state: 'hidden' });

  // 참가자 화면: 기기마다 한 명 (긴 이름 하나 포함)
  const names = ['김민수', '이지영', '박현우', '최서연', '정도윤길동이름긴사람', '강하은', '윤준호', '임유나'];
  const players = [];
  for (let i = 0; i < PLAYER_DEVICES.length; i++) {
    const [dev, opt] = PLAYER_DEVICES[i];
    const ctx = await b.newContext({ ...opt });
    const page = await ctx.newPage();
    page.on('pageerror', (e) => errs.push(dev + ' ' + e.message));
    const touch = !!opt.hasTouch;
    await page.goto(`${B}/join/${code}`);
    await page.waitForSelector('#v-join:not(.hidden)');
    await check(page, dev, '1-join', { touch });
    await page.fill('#name', names[i]);
    await page.click('#nameForm button');
    await page.waitForSelector('#v-lobby:not(.hidden)');
    players.push({ dev, page, ctx, touch, opt });
  }
  // 랜딩
  for (const [dev, opt] of [['iphone-se', devices['iPhone SE']], ['laptop-1280', { viewport: { width: 1280, height: 720 } }]]) {
    const p = await (await b.newContext({ ...opt })).newPage();
    await p.goto(B + '/');
    await check(p, dev, '0-landing', { touch: !!opt.hasTouch });
  }
  for (const p of players) await check(p.page, p.dev, '2-lobby', p);

  await host.click('#startBtn');
  await players[0].page.waitForTimeout(700);
  for (const p of players) await check(p.page, p.dev, '3-countdown', p);
  for (const p of players) await p.page.waitForFunction(() => !document.querySelector('#word').disabled, null, { timeout: 8000 });

  // 각자 단어 10개 정도 입력 (모바일은 탭으로 '추가' 버튼도 사용)
  const pool = ['사과', '수건', '시계', '소금', '세균', '상가', '서기', '선거', '사극', '송곳', '성공', '수강', '시간', '사고', '생각'];
  for (const [i, p] of players.entries()) {
    for (let k = 0; k < 10; k++) {
      const w = pool[(i * 3 + k) % pool.length];
      await p.page.fill('#word', w);
      if (p.touch && k % 2) await p.page.tap('#addBtn');
      else await p.page.press('#word', 'Enter');
      await p.page.waitForTimeout(40);
    }
    await p.page.fill('#word', '바나나');
    await p.page.press('#word', 'Enter');
  }
  await players[0].page.waitForTimeout(400);
  for (const p of players) await check(p.page, p.dev, '4-round', p);

  // 가상 키보드: 휴대폰 높이를 키보드만큼 줄였을 때 입력칸이 보이는가
  for (const p of players.filter((x) => x.touch)) {
    const vp = p.page.viewportSize();
    const kb = vp.height > vp.width ? Math.round(vp.height * 0.45) : Math.round(vp.height * 0.6);
    await p.page.setViewportSize({ width: vp.width, height: vp.height - kb });
    await p.page.focus('#word');
    await p.page.waitForTimeout(150);
    const vis = await p.page.evaluate(() => {
      const r = document.querySelector('#composerBar').getBoundingClientRect();
      const g = document.querySelector('#glyph').getBoundingClientRect();
      return { inputBottom: Math.round(r.bottom), glyphTop: Math.round(g.top), glyphBottom: Math.round(g.bottom), h: innerHeight, scrollY: scrollY };
    });
    if (vis.inputBottom > vis.h) note(p.dev, '5-keyboard', `키보드가 열리면 입력칸이 가려짐 (입력칸 아래 ${vis.inputBottom} > 보이는 높이 ${vis.h})`);
    if (vis.glyphBottom < 0) note(p.dev, '5-keyboard', `키보드가 열리면 초성이 화면 위로 밀려 안 보임 (초성 아래끝 ${vis.glyphBottom})`);
    await p.page.screenshot({ path: `${OUT}/${p.dev}__5-keyboard.png` });
    await p.page.setViewportSize(vp);
    await p.page.evaluate(() => scrollTo(0, 0));
  }

  // 일시정지
  await host.click('#pauseBtn');
  await players[0].page.waitForSelector('#pausedVeil:not(.hidden)');
  for (const p of players) await check(p.page, p.dev, '6-paused', p);
  await host.click('#resumeBtn');

  // 휴대폰 잠금/네트워크 끊김 → 복귀
  const ph = players[1];
  await ph.ctx.setOffline(true);
  await ph.page.waitForTimeout(2500);
  await ph.page.screenshot({ path: `${OUT}/${ph.dev}__7-offline.png` });
  const offlineBanner = await ph.page.isVisible('#conn');
  await ph.ctx.setOffline(false);
  await ph.page.waitForFunction(() => document.querySelector('#conn')?.classList.contains('hidden') && !document.querySelector('#word').disabled, null, { timeout: 15000 }).catch(() => note(ph.dev, '7-reconnect', '네트워크 복구 후 15초 안에 다시 연결되지 않음'));
  const kept = await ph.page.$$eval('#myWords .mchip', (x) => x.length);
  if (!offlineBanner) note(ph.dev, '7-offline', '연결 끊김 표시가 안 보임');
  if (kept < 5) note(ph.dev, '7-reconnect', `재연결 후 단어 ${kept}개만 남음`);
  // 새로고침(앱 전환 후 돌아옴)
  await players[3].page.reload();
  await players[3].page.waitForFunction(() => document.querySelectorAll('#myWords .mchip').length > 0, null, { timeout: 8000 }).catch(() => note(players[3].dev, '7-reload', '새로고침 후 단어 목록이 복원되지 않음'));

  // 검토
  await host.click('#closeBtn');
  await host.click('dialog[open] [value="yes"]');
  await players[0].page.waitForSelector('#v-review:not(.hidden)');
  for (const p of players) {
    await p.page.waitForSelector('#v-review:not(.hidden)');
    await check(p.page, p.dev, '8-review', p);
    await p.page.screenshot({ path: `${OUT}/${p.dev}__8-review-full.png`, fullPage: true });
  }
  // 모바일에서 이의 버튼 탭
  await players[0].page.tap('.flagbtn');
  // 사회자 화면들 (검토)
  const hostViews = [];
  for (const [dev, opt] of HOST_VIEWS) {
    const ctx = await b.newContext({ ...opt });
    const hp = await ctx.newPage();
    hp.on('pageerror', (e) => errs.push(dev + ' ' + e.message));
    // 같은 사회자 토큰으로 이어보기
    const tok = await host.evaluate(() => localStorage.getItem('chosung:host'));
    await hp.addInitScript((t) => localStorage.setItem('chosung:host', t), tok);
    await hp.goto(B + '/host');
    await hp.waitForSelector('#v-review:not(.hidden)');
    await check(hp, dev, 'h-review', { touch: !!opt.hasTouch });
    hostViews.push([dev, hp, opt]);
  }
  await host.click('#revealBtn');
  await host.click('#allBtn');
  for (const [dev, hp, opt] of hostViews) {
    await hp.waitForSelector('#v-reveal:not(.hidden)');
    await hp.click('#allBtn').catch(() => {});
    await hp.waitForTimeout(400);
    await check(hp, dev, 'h-reveal', { touch: !!opt.hasTouch });
  }
  for (const p of players) {
    await p.page.waitForSelector('#v-reveal:not(.hidden)');
    await p.page.waitForTimeout(800);
    await check(p.page, p.dev, '9-reveal', p);
    await p.page.screenshot({ path: `${OUT}/${p.dev}__9-reveal-full.png`, fullPage: true });
  }
  // 다음 라운드 → 사회자 진행 화면들
  await host.click('#nextBtn');
  for (const [dev, hp, opt] of hostViews) {
    await hp.waitForFunction(() => document.querySelector('.glyph'), null, { timeout: 8000 });
    await hp.waitForTimeout(700);
    await check(hp, dev, 'h-round', { touch: !!opt.hasTouch });
  }
  // 메뉴 (휴대폰 사회자)
  const [, hphone] = hostViews.find((x) => x[0] === 'host-phone');
  await hphone.tap('#menuBtn');
  await hphone.waitForTimeout(250);
  await check(hphone, 'host-phone', 'h-menu', { touch: true });
  await hphone.keyboard.press('Escape');
  // 최종
  await host.click('#menuBtn');
  await host.click('[data-act="end"]');
  await host.click('dialog[open] [value="yes"]');
  for (const [dev, hp, opt] of hostViews) {
    await hp.waitForSelector('#v-final:not(.hidden)');
    await hp.waitForTimeout(4300);
    await check(hp, dev, 'h-final', { touch: !!opt.hasTouch });
  }
  for (const p of players) {
    await p.page.waitForSelector('#v-final:not(.hidden)');
    await check(p.page, p.dev, '10-final', p);
  }
  // 사회자 대기실·설정 서랍 (점수 초기화 후)
  await host.click('#againBtn');
  for (const [dev, hp, opt] of hostViews) {
    await hp.waitForSelector('#v-lobby:not(.hidden)');
    await hp.waitForTimeout(300);
    await check(hp, dev, 'h-lobby', { touch: !!opt.hasTouch });
  }
  await hphone.tap('#settingsLink');
  await hphone.waitForTimeout(400);
  await check(hphone, 'host-phone', 'h-settings', { touch: true });

  console.log(findings.length ? findings.join('\n') : '발견 없음');
  console.log('page errors:', JSON.stringify(errs));
  await b.close();
  await srv.close();
})().catch((e) => { console.error('AUDIT CRASH', e); process.exit(1); });
