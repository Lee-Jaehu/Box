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
vm.runInContext(src + '\n;Object.assign(this, {careSchedule, careStatus, careDue, cryEpisode, growthZ, lmsZ, normCdf, normInv, curveG, birthPosition, ng75Need, growthCheck, velocity60, increments1m, weightTrack, measureZ, WHO_INC1M, birthTimeOf: birthTime, expBlocks, expSummary, expPre, expStops, babyHealthFlags, milestoneState, milestoneSet, MILESTONES, feedGuide, bookRow, feedPattern, HOUR, DAY, STALE, DEFAULT_CONFIG, mergeConfig, dayKey, dayOfLife, inWindow, stats24, nightGap, dailySeries, weightSlope, bagExpiry, inventory, pickBags, tasks, flags, feedPlan, nextFeed, lastFeed, isOpen, isStale, weighedAt, weightPoints});', ctx);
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

// 기대값은 앱과 다른 경로로 계산했다: WHO R 패키지 anthro의 일별 표(anthro 1.1.1 PyPI에 실린 사본)로
// Python에서 WHO 식(체중은 |z|>3 보정)을 직접 돌린 값. 앱은 rcpchgrowth의 사본을 쓴다(두 사본 차이 ≤ 0.00005).
test('WHO z-scores match an independent calculation (anthro day tables)', () => {
  const cases = [['wfa', 'D', 0, 2630, -1.3993, 8.087], ['wfa', 'S', 0, 2640, -1.5585, 5.956], ['wfa', 'D', 29, 3200, -1.8206, 3.433], ['wfa', 'S', 29, 3500, -1.6725, 4.721],
    ['wfa', 'S', 0, 5500, 3.7678, 99.992], ['wfa', 'D', 60, 2600, -4.6792, 0.000], ['lhfa', 'S', 30, 52.0, -1.3696, 8.541], ['lhfa', 'D', 100, 58.3, -1.0344, 15.048]];
  for (const [ind, b, d, v, z, pct] of cases) {
    const r = L.growthZ(ind, b, d, v);
    assert.ok(Math.abs(r.z - z) < 0.002, ind + b + d + ' z ' + r.z);
    assert.ok(Math.abs(r.pct - pct) < 0.01, ind + b + d + ' pct ' + r.pct);
  }
});
test('WHO published SD lines land on whole z (expanded daily tables) and head circumference median is z 0', () => {
  // WHO 확장표(일별) 여아 체중 28일: SD2neg 3.088kg, SD0 4.099, SD2 5.366 / 남아 키 45일: SD2neg 52.657cm, SD1 58.58
  assert.ok(Math.abs(L.growthZ('wfa', 'D', 28, 3088).z + 2) < 0.005);
  assert.ok(Math.abs(L.growthZ('wfa', 'D', 28, 4099).z) < 0.005);
  assert.ok(Math.abs(L.growthZ('wfa', 'D', 28, 5366).z - 2) < 0.005);
  assert.ok(Math.abs(L.growthZ('lhfa', 'S', 45, 52.657).z + 2) < 0.005);
  assert.ok(Math.abs(L.growthZ('lhfa', 'S', 45, 58.58).z - 1) < 0.005);
  // WHO 머리둘레 주별표(pygrowup 사본) 여아 0주 M = 33.8787
  assert.ok(Math.abs(L.growthZ('hcfa', 'D', 0, 33.8787).z) < 1e-6);
  assert.strictEqual(L.growthZ('wfa', 'D', 400, 9000), null);   // 표 밖(366일 이상)은 계산 안 함
  assert.ok(Math.abs(L.normInv(L.normCdf(-1.3)) + 1.3) < 1e-6);
});
test('WHO 1-month increment LMS reproduces the published percentile columns', () => {
  // ttt-weight-boys-1mon-p.xlsx: 0–4주 5th 460g, 50th 1023g / girls 4주–2개월 50th 1011g, 15th 734g
  const r = row => L.lmsZ(row.v + row.delta, row, false);
  const b0 = Object.assign({ v: 460 }, L.WHO_INC1M.S[0]), b1 = Object.assign({ v: 1023 }, L.WHO_INC1M.S[0]);
  const g1 = Object.assign({ v: 1011 }, L.WHO_INC1M.D[1]), g2 = Object.assign({ v: 734 }, L.WHO_INC1M.D[1]);
  assert.strictEqual(L.WHO_INC1M.S[0].iv, '0-4wks'); assert.strictEqual(L.WHO_INC1M.D[1].iv, '4wks-2mo');
  assert.ok(Math.abs(r(b0) + 1.6449) < 0.01, r(b0));
  assert.ok(Math.abs(r(b1)) < 0.01);
  assert.ok(Math.abs(r(g1)) < 0.01);
  assert.ok(Math.abs(r(g2) + 1.0364) < 0.01, r(g2));
});
test('birth position: INTERGROWTH 37+0 says mid, WHO day-0 says below 9th → NG75 uses 1 space until the pediatrician picks', () => {
  const bd = L.birthPosition(cfg, 'D'), bs = L.birthPosition(cfg, 'S');
  assert.strictEqual(bd.band, '25~50백분위'); assert.strictEqual(bs.band, '25~50백분위');
  assert.strictEqual(bd.catIg, 'mid'); assert.strictEqual(bd.catWho, 'lt9'); assert.strictEqual(bs.catWho, 'lt9');
  assert.strictEqual(L.ng75Need(cfg, 'D').spaces, 1);
  assert.strictEqual(L.ng75Need(L.mergeConfig({ th: { birthRef: 'ig' } }), 'D').spaces, 2);
  assert.strictEqual(L.ng75Need(L.mergeConfig({ th: { birthRef: 'who' } }), 'S').spaces, 1);
});
test('NG75 growth checks: >10% early loss, not regained by 3 weeks, centile-space fall, below 2nd', () => {
  const t = d => L.birthTimeOf(cfg) + d * D + 10 * H;
  const loss = [{ type: 'weight', baby: 'D', g: 2350, t: t(4) }];
  assert.ok(L.growthCheck(loss, cfg, 'D', t(5)).items.some(i => i.code === 'ng75-1.1.2'));
  const slow = [{ type: 'weight', baby: 'S', g: 2600, t: t(20) }];
  assert.ok(L.growthCheck(slow, cfg, 'S', t(22)).items.some(i => i.code === 'ng75-1.1.4'));
  assert.ok(!L.growthCheck(slow, cfg, 'S', t(20)).items.some(i => i.code === 'ng75-1.1.4'));
  // 아들 출생 z −1.5585. 40일에 z가 0.7 이상 떨어지면(1칸) 우려 — 기본(민감) 기준 1칸
  const z0 = L.growthZ('wfa', 'S', 0, 2640).z, g40 = L.curveG('S', 40, z0 - 0.75);
  const fall = [{ type: 'weight', baby: 'S', g: 2700, t: t(10) }, { type: 'weight', baby: 'S', g: g40, t: t(40) }];
  const it = L.growthCheck(fall, cfg, 'S', t(40)).items.map(i => i.code);
  assert.ok(it.includes('ng75-drop'), it);
  assert.ok(!L.growthCheck(fall, L.mergeConfig({ th: { birthRef: 'ig' } }), 'S', t(40)).items.some(i => i.code === 'ng75-drop'));
  // 같은 선을 따라가면(z 유지) 경고 없음
  const along = [{ type: 'weight', baby: 'S', g: L.curveG('S', 40, z0), t: t(40) }];
  assert.strictEqual(L.growthCheck(along, cfg, 'S', t(40)).items.length, 0);
  // 2백분위 미만
  const low = [{ type: 'weight', baby: 'D', g: L.curveG('D', 30, -2.2), t: t(30) }];
  assert.ok(L.growthCheck(low, cfg, 'D', t(30)).items.some(i => i.code === 'ng75-below2'));
  assert.ok(L.flags(low, cfg, t(30)).some(f => f.who === 'D' && /2백분위 미만/.test(f.text)));
});
test('WHO 0–60 day velocity by birth-weight group (2500–3000 g) and 1-month increment', () => {
  const t = d => L.birthTimeOf(cfg) + d * D + 10 * H;
  const ev = [{ type: 'weight', baby: 'D', g: 2600, t: t(7) }, { type: 'weight', baby: 'D', g: 2750, t: t(14) }, { type: 'weight', baby: 'D', g: 3350, t: t(28) }];
  const v = L.velocity60(ev, cfg, 'D');
  assert.strictEqual(v[0].group, '2500-3000');
  assert.strictEqual(Math.round(v[0].gpd), -4); assert.strictEqual(v[0].band, 'lt25');   // 여아 0–7일: p25 0, p10 −14
  assert.strictEqual(Math.round(v[2].gpd), 43); assert.strictEqual(v[2].ref.p50, 43); assert.strictEqual(v[2].band, 'lt50');   // 42.9 < 43
  assert.strictEqual(v[3].gpd, undefined);                                                 // 42일 측정 없음
  const slow = ev.concat([{ type: 'weight', baby: 'D', g: 3550, t: t(42) }]);             // 28–42일 14g/일 < 2500–3000g 여아 p5 21
  assert.strictEqual(L.velocity60(slow, cfg, 'D')[3].band, 'lt5');
  assert.ok(L.growthCheck(slow, cfg, 'D', t(42)).items.some(i => i.code === 'vel-28-42'));
  const inc = L.increments1m(ev, cfg, 'D');
  assert.strictEqual(inc[0].iv, '0-4wks'); assert.strictEqual(inc[0].inc, 720);           // 출생 2630 → 28일 3350
  assert.ok(inc[0].pct > 25 && inc[0].pct < 50, inc[0].pct);                              // 여아 0–4주 25th 697 < 720 < 50th 879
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
  const ev = [{ type: 'weight', baby: 'D', g: 3000, t: NOW - D, where: 'home' }, { type: 'weight', baby: 'S', g: 2900, t: NOW - 8 * D, src: 'nicu' }];
  const w = L.tasks(ev, {}, cfg, NOW).filter(t => t.kind === 'weigh');
  assert.strictEqual(w.map(t => t.baby).join(), 'S');
  assert.strictEqual(L.weighedAt(ev[0]), 'home'); assert.strictEqual(L.weighedAt(ev[1]), 'nicu');
  assert.strictEqual(L.weighedAt({ src: 'siri' }), null);
  assert.strictEqual(L.weightPoints(ev, 'S', cfg)[1].where, 'nicu');
});

// 막수 실험: 7일 기준선(21·00·03·06시 수유 → 밤 최장 3시간) 뒤 22:30 막수 단계(22:30 → 03:30 → 06:30 = 5시간)
function nightFeeds(baby, day0, nDays, times, extra) {
  const ev = [];
  for (let d = 0; d < nDays; d++) {
    const base = L.birthTimeOf(cfg) + (day0 + d) * D;
    for (const hm of times) { const [h, m] = hm.split(':').map(Number); ev.push({ type: 'bottle', baby, milk: 'ebm', ml: 60, t: base + (h < 12 ? 24 + h : h) * H + m * 60e3 }); }
    for (let k = 0; k < 7; k++) ev.push({ type: 'diaper', baby, wet: true, t: base + (8 + k * 2) * H });
    if (extra) extra(ev, base);
  }
  return ev;
}
test('dream-feed experiment: blocks vs 7-day baseline, nightly longest feed gap and intake', () => {
  const t0 = L.birthTimeOf(cfg) + 30 * D;
  const ev = nightFeeds('D', 30, 7, ['21:00', '00:00', '03:00', '06:00']).concat(nightFeeds('D', 37, 4, ['21:00', '22:30', '03:30', '06:30']));
  ev.push({ type: 'exp', baby: 'D', act: 'base', t: t0 + 9 * H }, { type: 'exp', baby: 'D', act: 'stage', change: { dim: 'time', value: '22:30' }, t: t0 + 7 * D + 9 * H });
  const now = t0 + 11 * D + 12 * H;
  const sm = L.expSummary(ev, cfg, 'D', now);
  assert.strictEqual(sm.blocks.length, 2); assert.strictEqual(sm.base.nights.length, 7); assert.strictEqual(sm.cur.nights.length, 3);   // 넷째 밤은 아직 안 끝남
  assert.strictEqual(sm.base.longestH, 3); assert.strictEqual(sm.cur.longestH, 5); assert.strictEqual(sm.delta.longestH, 2);
  assert.strictEqual(sm.base.bottle, 240); assert.strictEqual(sm.cur.wet, 7);
  assert.strictEqual(L.expStops(ev, cfg, 'D', now).length, 0);
  // 단계 블록에서 소변이 기준 미만인 날 → 중단
  const dry2 = ev.filter(e => !(e.type === 'diaper' && e.t >= t0 + 9 * D && e.t < t0 + 10 * D && e.t >= t0 + 9 * D + 12 * H));
  assert.ok(L.expStops(dry2, cfg, 'D', now).some(x => x.level === 'stop' && /소변/.test(x.text)));
  // 젖병 섭취가 3일 연속 10% 넘게 줄면 중단
  const less = ev.map(e => e.type === 'bottle' && e.t > t0 + 7 * D ? Object.assign({}, e, { ml: 50 }) : e);
  assert.ok(L.expStops(less, cfg, 'D', now).some(x => /섭취/.test(x.text)));
  // 중단 기록 뒤에는 경고 없음
  assert.strictEqual(L.expStops(less.concat([{ type: 'exp', baby: 'D', act: 'stop', t: now - H }]), cfg, 'D', now).length, 0);
  assert.strictEqual(L.expBlocks(ev, 'S'), null);
});
test('dream-feed preconditions: regained, recent velocity, pediatrician; son also needs the surgical team', () => {
  const now = L.birthTimeOf(cfg) + 30 * D;
  const z0 = L.growthZ('wfa', 'S', 0, 2640).z;   // 자기 선(출생 z)을 따라 크는 아들
  const w = [{ type: 'weight', baby: 'S', g: L.curveG('S', 20, z0), t: now - 10 * D }, { type: 'weight', baby: 'S', g: L.curveG('S', 29, z0), t: now - D }];
  assert.strictEqual(JSON.stringify(L.expPre(w, cfg, 'S', now).map(x => x.ok)), '[true,true,false,false]');
  const ok = L.mergeConfig({ dream: { okPed: { S: true }, okSurg: true } });
  assert.ok(L.expPre(w, ok, 'S', now).every(x => x.ok));
  assert.strictEqual(ok.dream.okPed.D, false);   // 한 아이 동의가 다른 아이로 번지지 않음
  assert.strictEqual(L.expPre([], ok, 'D', now).length, 3);
});
test('baby fever under 3 months is immediate; pale stool is same-day; milestones toggle', () => {
  const now = L.birthTimeOf(cfg) + 29 * D;
  const f = L.flags([{ type: 'temp', baby: 'S', c: 38.0, site: 'axilla', t: now - H }, { type: 'stoolcolor', baby: 'D', pale: true, t: now - H }], cfg, now);
  assert.strictEqual(f[0].level, 'now'); assert.ok(/아들 체온 38/.test(f[0].text));
  assert.ok(f.some(x => x.level === 'today' && /대변 색/.test(x.text)));
  assert.strictEqual(L.babyHealthFlags([{ type: 'temp', baby: 'S', c: 37.8, t: now - H }], cfg, now).length, 0);
  assert.strictEqual(L.MILESTONES['2m'].length, 11); assert.strictEqual(L.MILESTONES['4m'].length, 13);
  const m = L.milestoneState([{ type: 'mile', baby: 'D', set: '2m', idx: 3, on: true, t: 1 }, { type: 'mile', baby: 'D', set: '2m', idx: 4, on: true, t: 2 }, { type: 'mile', baby: 'D', set: '2m', idx: 3, on: false, t: 3 }], 'D', '2m');
  assert.strictEqual(m.done, 1); assert.ok(m.on.has(4));
  assert.strictEqual(L.milestoneSet(cfg, now), '2m');
});

console.log('\n' + n + ' tests passed');
