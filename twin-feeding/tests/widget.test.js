// Scriptable 위젯 스크립트를 가짜 Scriptable 환경에서 돌려 본다 (실제 아이폰 표시는 기기에서 확인)
const fs = require('fs'), path = require('path'), assert = require('assert');
const src = fs.readFileSync(path.join(__dirname, '..', 'stage1', 'widget', 'twin-widget.js'), 'utf8');

function env(family, json, opts = {}) {
  const texts = [], dates = [], files = {};
  let set = null;
  const node = () => ({
    addText(s) { const t = { text: s, centerAlignText() {} }; texts.push(s); return t; },
    addDate(d) { const x = { date: d, style: null, applyTimerStyle() { this.style = 'timer'; }, applyRelativeStyle() { this.style = 'relative'; }, centerAlignText() {} }; dates.push(x); return x; },
    addStack() { return node(); }, addSpacer() {},
  });
  class ListWidget { constructor() { Object.assign(this, node()); } presentSmall() { set = this; } }
  const g = {
    args: { widgetParameter: opts.param === undefined ? 'https://script.google.com/macros/s/X/exec?k=abc' : opts.param },
    config: { runsInWidget: true, widgetFamily: family },
    ListWidget, Font: new Proxy({}, { get: () => () => ({}) }), Color: function (h) { this.hex = h; },
    Keychain: { contains: () => false, get: () => null, set() {} },
    FileManager: { local: () => ({ joinPath: (a, b) => a + '/' + b, cacheDirectory: () => '/c', writeString: (p, s) => { files[p] = s; }, readString: p => files[p], fileExists: p => p in files }) },
    Request: function (url) { this.url = url; g.lastUrl = url; this.loadJSON = async () => { if (json instanceof Error) throw json; return json; }; },
    Script: { setWidget(w) { set = w; }, complete() {} },
    Alert: function () {},
    __TF_WIDGET_TEST__: {},
  };
  return { g, texts, dates, files, get set() { return set; } };
}
async function run(family, json, opts) {
  const e = env(family, json, opts);
  new Function(...Object.keys(e.g), 'globalThis', 'return (async () => {' + src + '})()')(...Object.values(e.g), e.g);
  await new Promise(r => setTimeout(r, 0));
  await e.g.__TF_WIDGET_TEST__.api.main();
  return e;
}

const NOW = Date.UTC(2026, 10, 22, 14, 0);
const baby = (b, label, o) => Object.assign({ b, label, running: false, lastFeed: null, due: null, dueHm: null, overdue: false, late: false, lastDiaper: null }, o);
const idle = { now: NOW, running: [], first: 'S', nextSide: '왼쪽', crying: null, forgot: 0, babies: [
  baby('D', '딸', { lastFeed: { t: NOW - 40 * 60e3, label: '왼쪽' }, dueHm: '15:20' }),
  baby('S', '아들', { lastFeed: { t: NOW - 95 * 60e3, label: '젖병' }, dueHm: '14:25' }),
] };
const running = Object.assign({}, idle, { first: 'S', running: [{ b: 'D', t: NOW - 12 * 60e3, label: '딸 왼쪽 직수', long: false }],
  babies: [Object.assign({}, idle.babies[0], { running: true }), idle.babies[1]] });
const tandem = Object.assign({}, idle, { first: null, running: [{ b: 'D', t: NOW - 5 * 60e3, label: '딸 왼쪽 직수' }, { b: 'S', t: NOW - 5 * 60e3, label: '아들 오른쪽 직수' }],
  babies: idle.babies.map(x => Object.assign({}, x, { running: true })) });
const longNight = Object.assign({}, idle, { running: [{ b: 'D', t: NOW - 34 * 60e3, label: '딸 왼쪽 직수', long: true }] });
const crying = Object.assign({}, idle, { crying: { start: NOW - 22 * 60e3, minutes: 22 } });
const late = Object.assign({}, idle, { babies: [idle.babies[0], Object.assign({}, idle.babies[1], { overdue: true, late: true, dueHm: '12:00' })] });
const empty = { now: NOW, running: [], first: 'D', nextSide: '왼쪽', crying: null, forgot: 0, babies: [baby('D', '딸'), baby('S', '아들')] };

let n = 0;
const test = async (name, fn) => { await fn(); n++; console.log('ok', name); };
(async () => {
  await test('asks the server for the widget summary using the parameter address', async () => {
    const e = await run('accessoryRectangular', idle);
    assert.strictEqual(e.g.lastUrl, 'https://script.google.com/macros/s/X/exec?k=abc&a=widget');
    assert.ok(e.set, 'widget set');
  });
  await test('rectangular, idle: the baby due first on top with time since her/his last feed; the other below', async () => {
    const e = await run('accessoryRectangular', idle);
    assert.deepStrictEqual(e.texts.slice(0, 2), ['아들 다음 14:25', '딸 다음 15:20 · 왼쪽']);
    assert.strictEqual(e.dates[0].style, 'relative'); assert.strictEqual(+e.dates[0].date, idle.babies[1].lastFeed.t);
  });
  await test('rectangular, running: a live timer; the other baby\'s next time below; tandem shows both', async () => {
    let e = await run('accessoryRectangular', running);
    assert.strictEqual(e.texts[0], '딸 왼쪽 직수'); assert.strictEqual(e.texts[1], '아들 다음 14:25');
    assert.strictEqual(e.dates[0].style, 'timer'); assert.strictEqual(+e.dates[0].date, running.running[0].t);
    e = await run('accessoryRectangular', tandem);
    assert.strictEqual(e.texts[0], '딸·아들 함께'); assert.strictEqual(e.texts[1], '다음 왼쪽');
  });
  await test('night feed over 30 minutes, long crying and a late baby are flagged', async () => {
    let e = await run('accessoryRectangular', longNight);
    assert.strictEqual(e.texts[0], '딸 왼쪽 직수 · 30분 넘음'); assert.ok(/침대/.test(e.texts[1]));
    e = await run('accessoryRectangular', crying);
    assert.strictEqual(e.texts[0], '울음 22분째'); assert.ok(/흔들지/.test(e.texts[1]));
    e = await run('accessoryCircular', crying); assert.strictEqual(e.texts[0], '!');
    e = await run('accessoryRectangular', late); assert.strictEqual(e.texts[0], '아들 12:00 지남 · 깨워서');
    e = await run('accessoryCircular', late); assert.strictEqual(e.texts[0], '!');
  });
  await test('inline and circular fit their size; no records yet says so', async () => {
    let e = await run('accessoryInline', running); assert.strictEqual(e.texts[0], '딸 왼쪽 직수 중 '); assert.strictEqual(e.dates[0].style, 'timer');
    e = await run('accessoryInline', idle); assert.strictEqual(e.texts[0], '딸 15:20 · 아들 14:25');
    e = await run('accessoryCircular', idle); assert.strictEqual(e.texts[0], '아');
    e = await run('small', idle); assert.ok(e.texts.includes('아들 다음 14:25'));
    e = await run('accessoryRectangular', empty); assert.strictEqual(e.texts[0], '수유 기록 없음');
    e = await run('accessoryRectangular', Object.assign({}, idle, { forgot: 1 })); assert.ok(e.texts.some(t => /끝 안 낸 기록/.test(t)));
  });
  await test('offline: shows the last saved summary marked as old; nothing saved → asks to check address', async () => {
    const e1 = env('accessoryRectangular', new Error('offline'));
    e1.files['/c/tf-widget-cache.json'] = JSON.stringify(idle);
    new Function(...Object.keys(e1.g), 'globalThis', 'return (async () => {' + src + '})()')(...Object.values(e1.g), e1.g);
    await e1.g.__TF_WIDGET_TEST__.api.main();
    assert.ok(e1.texts.some(t => /예전 정보/.test(t)), e1.texts.join('|'));
    const e2 = await run('accessoryRectangular', new Error('offline'));
    assert.ok(e2.texts.some(t => /주소를 확인/.test(t)));
    const e3 = await run('accessoryRectangular', idle, { param: '' });
    assert.ok(e3.texts.some(t => /주소를 확인/.test(t)) && !e3.g.lastUrl);
  });
  console.log('\n' + n + ' tests passed');
})().catch(e => { console.error(e); process.exit(1); });
