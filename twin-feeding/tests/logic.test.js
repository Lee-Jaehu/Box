// node twin-feeding/tests/logic.test.js
// app/index.html 안의 LOGIC 블록만 떼어 내 검증한다 (DOM 없음).
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

process.env.TZ = 'Asia/Seoul';
const html = fs.readFileSync(path.join(__dirname, '..', 'app', 'index.html'), 'utf8');
const src = html.split('/* LOGIC START')[1].split('/* LOGIC END */')[0].replace(/^[^\n]*\n/, '');
const ctx = {};
vm.createContext(ctx);
vm.runInContext(src + '\n;Object.assign(this, {careSchedule, careStatus, careDue, cryEpisode, wfaAt, pctLabel, feedGuide, bookRow, feedPattern, HOUR, DAY, STALE, DEFAULT_CONFIG, mergeConfig, dayKey, dayOfLife, inWindow, stats24, nightGap, dailySeries, weightSlope, bagExpiry, inventory, pickBags, tasks, flags, feedPlan, nextFeed, lastFeed, isOpen, isStale, weighedAt, weightPoints});', ctx);
const L = ctx;
const H = L.HOUR, D = L.DAY;

let n = 0;
const test = (name, fn) => { fn(); n++; console.log('ok', name); };
const cfg = L.mergeConfig(null);
const at = (s) => new Date(s).getTime(); // 'YYYY-MM-DDTHH:MM' 로컬(KST)
const NOW = at('2026-11-17T12:00');

// 하루 8회 비우기 (3시간 간격, 밤 공백 4.75h) + 유축량
function day(base, mlEach) {
  const times = ['02:30', '05:30', '08:30', '11:30', '14:30', '17:00', '19:30', '21:45'];
  return times.map((t, i) => ({ id: base + i, type: 'session', kind: 'nurse+pump', baby: 'D', side: i % 2 ? 'R' : 'L', t: at(base + 'T' + t), end: at(base + 'T' + t) + 25 * 60e3, mlL: mlEach / 2, mlR: mlEach / 2, processed: true, by: 'mom' }));
}

test('mergeConfig keeps defaults and nested overrides, per-baby plan merged field by field', () => {
  const c = L.mergeConfig({ th: { wetMin: 5 }, plan: { S: { ml: 60 } } });
  assert.strictEqual(c.th.wetMin, 5);
  assert.strictEqual(c.th.feedsMin, 8);
  assert.strictEqual(c.birthG.D, 2630);
  assert.strictEqual(JSON.stringify(c.plan), JSON.stringify({ D: { ml: null, gapH: 3, note: '' }, S: { ml: 60, gapH: 3, note: '' } }));
});

test('day of life: born 11/6 → 11/17 is day 11', () => {
  assert.strictEqual(L.dayOfLife(NOW, cfg), 11);
});

test('inWindow handles windows crossing midnight', () => {
  assert.ok(L.inWindow(at('2026-11-17T23:00'), { start: '21:45', end: '02:30' }));
  assert.ok(L.inWindow(at('2026-11-17T01:00'), { start: '21:45', end: '02:30' }));
  assert.ok(!L.inWindow(at('2026-11-17T03:00'), { start: '21:45', end: '02:30' }));
});

test('stats24: removals, night removal, longest gap, pumped', () => {
  const ev = day('2026-11-16', 60).concat(day('2026-11-17', 60).filter(e => e.t <= NOW));
  const st = L.stats24(ev, NOW, cfg);
  assert.strictEqual(st.removals, 8); // 11/16 14:30 이후 4회 + 11/17 4회
  assert.ok(st.night);
  assert.strictEqual(Math.round(st.longestGap / 60e3), 4 * 60 + 45);
  assert.strictEqual(st.pumped, 480);
  assert.ok(st.full);
});

test('nightGap: gap ending in the morning of a given day', () => {
  const ev = day('2026-11-16', 60).concat(day('2026-11-17', 60));
  assert.strictEqual(Math.round(L.nightGap(ev, '2026-11-17') / 60e3), 285);
});

test('bag expiry at home: fridge 96h, freezer 180d, thawed 24h from thawing; sent/used bags have none', () => {
  const t = at('2026-11-17T08:00');
  assert.strictEqual(L.bagExpiry({ state: 'fridge', pumpedAt: t }, cfg), t + 96 * H);
  assert.strictEqual(L.bagExpiry({ state: 'freezer', pumpedAt: t }, cfg), t + 180 * D);
  assert.strictEqual(L.bagExpiry({ state: 'thawed', pumpedAt: t, stateAt: t + 10 * D }, cfg), t + 10 * D + 24 * H);
  assert.strictEqual(L.bagExpiry({ state: 'nicu', pumpedAt: t }, cfg), null);
});
test('pickBags: thawed first, then fridge, then freezer, earliest expiry first; shortfall reported', () => {
  const bags = {
    z: { id: 'z', code: 'z', ml: 100, pumpedAt: NOW - 20 * D, state: 'freezer' },
    f2: { id: 'f2', code: 'f2', ml: 50, pumpedAt: NOW - 2 * H, state: 'fridge' },
    f1: { id: 'f1', code: 'f1', ml: 30, pumpedAt: NOW - 30 * H, state: 'fridge' },
    t: { id: 't', code: 't', ml: 20, pumpedAt: NOW - 30 * D, stateAt: NOW - 5 * H, state: 'thawed' },
    x: { id: 'x', code: 'x', ml: 500, pumpedAt: NOW - 5 * D, state: 'fridge' },       // 냉장 96시간 지남 → 못 씀
  };
  const p = L.pickBags(bags, cfg, NOW, 120);
  assert.strictEqual(p.map(b => b.id + ':' + b.use).join(), 't:20,f1:30,f2:50,z:20');
  assert.strictEqual(p.short, 0);
  assert.strictEqual(L.pickBags(bags, cfg, NOW, 250).short, 50);
});

test('expired bags are excluded from inventory and surfaced as tasks', () => {
  const bags = { old: { id: 'old', code: 'o', ml: 80, pumpedAt: NOW - 100 * H, state: 'fridge' } };
  const inv = L.inventory(bags, cfg, NOW);
  assert.strictEqual(inv.total, 0);
  assert.ok(L.tasks([], bags, cfg, NOW).some(t => t.kind === 'expired'));
});

test('tasks: unprocessed pump session and parts washing', () => {
  const ev = [{ id: 's1', type: 'session', kind: 'pump', t: NOW - 2 * H, end: NOW - 100 * 60e3, by: 'mom' }];
  const tk = L.tasks(ev, {}, cfg, NOW);
  const p = tk.find(t => t.kind === 'process');
  assert.ok(p && !p.overdue);
  assert.ok(tk.some(t => t.kind === 'wash' && t.n === 1));
  const tk2 = L.tasks(ev.concat([{ type: 'wash', t: NOW - 60e3 }]), {}, cfg, NOW);
  assert.ok(!tk2.some(t => t.kind === 'wash'));
});

test('flags: low wet diapers only after a full day of logging', () => {
  const ev = day('2026-11-16', 70).concat(day('2026-11-17', 70).filter(e => e.t <= NOW));
  const f = L.flags(ev, cfg, NOW);
  assert.ok(f.some(x => x.level === 'today' && /소변/.test(x.text)));
  const f2 = L.flags(day('2026-11-17', 70).filter(e => e.t <= NOW), cfg, NOW);
  assert.ok(!f2.some(x => /소변/.test(x.text)));
});

test('flags: EPDS item 10 is immediate regardless of total', () => {
  const ev = [{ type: 'momcheck', t: NOW - H, epds: 4, epds10: 1 }];
  const f = L.flags(ev, cfg, NOW);
  assert.strictEqual(f[0].level, 'now');
});

test('weightSlope: ~30 g/day over 7 days', () => {
  const ev = [0, 2, 4, 6].map(i => ({ type: 'weight', baby: 'D', g: 2600 + 30 * i, t: NOW - (6 - i) * D }));
  assert.strictEqual(Math.round(L.weightSlope(ev, 'D', NOW, 7)), 30);
  assert.strictEqual(L.weightSlope(ev.slice(0, 1), 'D', NOW, 7), null);
});

test('dailySeries counts per calendar day and taps per role', () => {
  const ev = day('2026-11-16', 60).map(e => Object.assign({}, e, { endBy: 'mom' }));
  const ser = L.dailySeries(ev, cfg, NOW, 3);
  const d16 = ser.find(x => x.key === '2026-11-16');
  assert.strictEqual(d16.removals, 8);
  assert.strictEqual(d16.pumped, 480);
  assert.strictEqual(d16.momTaps, 16);
});

test('nurse-only session: counts as removal and a feed for that baby, not pumped, no processing task', () => {
  const ev = [{ id: 'n1', type: 'session', kind: 'nurse', baby: 'D', side: 'L', t: NOW - H, end: NOW - 40 * 60e3, by: 'mom' }];
  const st = L.stats24(ev, NOW, cfg);
  assert.strictEqual(st.removals, 1);
  assert.strictEqual(st.b.D.feeds, 1); assert.strictEqual(st.b.S.feeds, 0);
  assert.strictEqual(st.pumped, 0);
  const tk = L.tasks(ev, {}, cfg, NOW);
  assert.ok(!tk.some(t => t.kind === 'process' || t.kind === 'wash'));
});

test('growth percentiles: book/WHO values at birth, interpolation, labels for our twins', () => {
  assert.strictEqual(L.wfaAt('D', 0).p50, 3200);
  assert.strictEqual(L.wfaAt('S', 0).p99, 4600);
  const m1 = L.wfaAt('D', 30.4375); assert.strictEqual(m1.p50, 4200);
  assert.strictEqual(L.pctLabel('D', 0, 2630), '1~25백분위');      // 출생: 2.3 < 2.63 < 2.9
  assert.strictEqual(L.pctLabel('D', 11, 2800), '1~25백분위');
  assert.strictEqual(L.pctLabel('S', 11, 2730), '1~25백분위');
});
test('weight-based feeding guide (몸무게 × 120~150ml, 1회 = ÷ 8~12회, 1,000ml 상한)', () => {
  assert.strictEqual(JSON.stringify(L.feedGuide(2800)), JSON.stringify({ dayMin: 336, dayMax: 420, perMin: 28, perMax: 53 }));
  assert.strictEqual(L.feedGuide(8000).dayMax, 1000);
  assert.strictEqual(L.bookRow(13).label, '2주');
  assert.strictEqual(L.bookRow(40).label, '6주');
});
test('feed pattern: start-to-start median, clusters under 30 min, per-side minutes, test weighing', () => {
  const T = (h, m) => at('2026-11-19T' + String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0'));
  const ev = [
    { type: 'session', kind: 'nurse', baby: 'D', side: 'L', t: T(3, 45), end: T(3, 53) },
    { type: 'session', kind: 'nurse', baby: 'D', side: 'L', t: T(3, 59), end: T(4, 7), preG: 2800, postG: 2834 },
    { type: 'session', kind: 'nurse', baby: 'D', side: 'L', t: T(6, 13), end: T(6, 21) },
    { type: 'session', kind: 'nurse', baby: 'D', side: 'L', segs: [{ side: 'L', t: T(7, 10) }, { side: 'R', t: T(7, 15) }], t: T(7, 10), end: T(7, 17) },
  ];
  const p = L.feedPattern(ev.concat({ type: 'bottle', baby: 'S', ml: 40, milk: 'formula', t: T(5, 0) }), T(8, 0), 'D');
  assert.strictEqual(p.count, 4);
  assert.strictEqual(p.clusters, 1);                       // 03:45 → 03:59 (14분)
  assert.strictEqual(Math.round(p.median / 60000), 57);     // 14, 134, 57분 → 중앙값 57
  assert.strictEqual(p.sideAvgMin.toFixed(1), '6.2');       // 8, 8, 8, 5, 2 → 31/5
  assert.strictEqual(JSON.stringify(p.weighed), '[34]');
  assert.strictEqual(p.bottleAvg, null);                    // 아들 젖병은 딸 패턴에 안 섞임
  assert.strictEqual(L.feedPattern(ev.concat({ type: 'bottle', baby: 'S', ml: 40, milk: 'formula', t: T(5, 0) }), T(8, 0), 'S').bottleAvg, 40);
});

test('care schedule dates for twins born 11/6 (KDCA/NHIS windows)', () => {
  const sc = Object.fromEntries(L.careSchedule(cfg).map(i => [i.id, i]));
  const d = t => { const x = new Date(t); return (x.getMonth() + 1) + '/' + x.getDate(); };
  assert.strictEqual(d(sc.chk1.fromT) + '~' + d(sc.chk1.toT), '11/20~12/11');   // 생후 14~35일
  assert.strictEqual(d(sc.bcg.toT), '12/10');                                     // 34일까지
  assert.strictEqual(d(sc.hepb2.fromT), '12/6');                                  // 1개월
  assert.strictEqual(d(sc.m2.fromT), '1/6');                                      // 2개월
  assert.strictEqual(d(sc.chk2.fromT) + '~' + d(sc.chk2.toT), '3/6~5/6');
});
test('care due: open items per baby until marked; NICU mark counts as handled', () => {
  const now = at('2026-11-21T10:00');
  const due = L.careDue([], cfg, now);
  assert.ok(due.some(x => x.baby === 'D' && x.item.id === 'chk1' && x.open));
  assert.ok(!due.some(x => x.item.id === 'm2'));                                  // 1/6은 아직 7일 밖
  const ev = [{ type: 'care', baby: 'S', item: 'chk1', status: 'nicu', t: now - 1000 }, { type: 'care', baby: 'D', item: 'bcg', status: 'done', t: now - 1000 }];
  const due2 = L.careDue(ev, cfg, now);
  assert.ok(!due2.some(x => x.baby === 'S' && x.item.id === 'chk1'));
  assert.ok(!due2.some(x => x.baby === 'D' && x.item.id === 'bcg'));
  const ev3 = ev.concat({ type: 'care', baby: 'D', item: 'bcg', status: 'undo', t: now });
  assert.ok(L.careDue(ev3, cfg, now).some(x => x.baby === 'D' && x.item.id === 'bcg'));
});
test('cry episode: continuous cries within 30 min form one episode until a calm', () => {
  const now = at('2026-11-21T03:30');
  const ev = [{ type: 'cry', t: now - 25 * 60e3 }, { type: 'cry', t: now - 12 * 60e3 }, { type: 'cry', t: now - 1 * 60e3 }];
  assert.strictEqual(L.cryEpisode(ev, now).minutes, 25);
  assert.strictEqual(L.cryEpisode(ev.concat({ type: 'calm', t: now - 30e3 }), now), null);
  assert.strictEqual(L.cryEpisode([{ type: 'cry', t: now - 50 * 60e3 }], now), null);
});

/* ---------- 두 아기 집에서: 아기마다 다른 계획 ---------- */
test('feed plan: weight-based until set; per-baby amount and interval', () => {
  const p = L.feedPlan([], cfg, 'D');                           // 2630g: 하루 316~394ml ÷ 8회(3시간) ≈ 44 → 45
  assert.strictEqual(JSON.stringify([p.ml, p.mlSet, p.gapH, p.perDay]), JSON.stringify([45, false, 3, 8]));
  const c2 = L.mergeConfig({ plan: { S: { ml: 70, gapH: 2.5, note: '분유 반' } } });
  const ev = [{ type: 'weight', baby: 'D', g: 3400, t: NOW - D }];
  assert.strictEqual(L.feedPlan(ev, c2, 'D').ml, 55);         // 3400g 체중 기준 자동
  const s = L.feedPlan(ev, c2, 'S');
  assert.strictEqual(JSON.stringify([s.ml, s.mlSet, s.gapH, s.perDay, s.note]), JSON.stringify([70, true, 2.5, 10, '분유 반']));
});
test('next feed per baby: from the last feed start (nursing or bottle), with overdue and late', () => {
  const c2 = L.mergeConfig({ plan: { D: { gapH: 3 }, S: { gapH: 2.5 } } });
  const ev = [
    { type: 'session', kind: 'nurse', baby: 'D', side: 'L', t: NOW - 2 * H, end: NOW - 100 * 60e3 },
    { type: 'bottle', baby: 'S', ml: 60, milk: 'formula', t: NOW - 3 * H },
    { type: 'session', kind: 'pump', baby: null, side: 'B', t: NOW - 30 * 60e3, end: NOW - 10 * 60e3 },
  ];
  const d = L.nextFeed(ev, c2, 'D', NOW), s = L.nextFeed(ev, c2, 'S', NOW);
  assert.strictEqual(d.due, NOW + H); assert.ok(!d.overdue);
  assert.strictEqual(s.due, NOW - 30 * 60e3); assert.ok(s.overdue && !s.late);
  assert.ok(L.nextFeed(ev, c2, 'S', NOW + 1.5 * H).late);    // 4시간 넘음
  assert.strictEqual(L.nextFeed([], c2, 'D', NOW).due, null);
  assert.strictEqual(L.lastFeed(ev, 'D', NOW).kind, 'nurse');  // 유축은 수유가 아님
});
test('stats and flags are per baby, with names', () => {
  const c2 = L.mergeConfig({ names: { D: '하나', S: '두리' } });
  const ev = [{ type: 'note', t: NOW - 30 * H }];
  for (let i = 0; i < 8; i++) {
    ev.push({ type: 'bottle', baby: 'D', ml: 50, milk: i % 2 ? 'formula' : 'ebm', t: NOW - (i * 3 + 1) * H + 60e3 });
    ev.push({ type: 'diaper', baby: 'D', wet: true, stool: i < 2, t: NOW - (i * 3 + 1) * H });
  }
  ev.push({ type: 'bottle', baby: 'S', ml: 60, milk: 'formula', t: NOW - 5 * H });
  const st = L.stats24(ev, NOW, c2);
  assert.strictEqual(JSON.stringify([st.b.D.feeds, st.b.D.ebm, st.b.D.formula, st.b.D.wet, st.b.D.stool]), JSON.stringify([8, 200, 200, 8, 2]));
  assert.strictEqual(JSON.stringify([st.b.S.feeds, st.ebm, st.formula]), JSON.stringify([1, 200, 260]));
  const f = L.flags(ev, c2, NOW);
  assert.ok(!f.some(x => x.who === 'D'), JSON.stringify(f));
  assert.ok(f.some(x => x.who === 'S' && /^두리 최근 24시간 소변 0회/.test(x.text)));
  assert.ok(f.some(x => x.who === 'S' && /^두리 마지막 수유 5\.0시간 전/.test(x.text)));
});
test('a session open for 4+ hours is forgotten: not running and becomes the first task (pick the end time)', () => {
  const ev = [{ id: 'o', type: 'session', kind: 'nurse', baby: 'S', side: 'L', t: NOW - 5 * H, end: null }, { id: 'r', type: 'session', kind: 'nurse', baby: 'D', side: 'R', t: NOW - 10 * 60e3, end: null }];
  assert.ok(L.isStale(ev[0], NOW) && !L.isOpen(ev[0], NOW));
  assert.ok(L.isOpen(ev[1], NOW) && !L.isStale(ev[1], NOW));
  assert.strictEqual(L.STALE, 4 * H);
  const tk = L.tasks(ev, {}, cfg, NOW);
  assert.strictEqual(tk[0].kind, 'stale'); assert.strictEqual(tk[0].e.id, 'o');
  assert.strictEqual(tk.filter(t => t.kind === 'stale').length, 1);
});
test('weigh task per baby; where a weight was taken (old "src" field still read)', () => {
  const ev = [{ type: 'weight', baby: 'D', g: 3000, t: NOW - D, where: 'home' }, { type: 'weight', baby: 'S', g: 2900, t: NOW - 5 * D, src: 'nicu' }];
  const w = L.tasks(ev, {}, cfg, NOW).filter(t => t.kind === 'weigh');
  assert.strictEqual(w.map(t => t.baby).join(), 'S');
  assert.strictEqual(L.weighedAt(ev[0]), 'home'); assert.strictEqual(L.weighedAt(ev[1]), 'nicu');
  assert.strictEqual(L.weighedAt({ src: 'siri' }), null);
  assert.strictEqual(L.weightPoints(ev, 'S', cfg)[1].where, 'nicu');
});

console.log('\n' + n + ' tests passed');
