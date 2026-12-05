/* LOGIC START — 순수 계산 함수 (DOM 없음, tests/logic.test.js에서 검증) */
// 2026-12: 두 아이 모두 집에서 직수·모유 젖병·분유. 아이마다 체중이 달라 수유 계획(1회 양·간격)을 따로 둔다.
const HOUR = 3600e3, DAY = 24 * HOUR;
const BABIES = ['D', 'S'];
const STALE = 4 * HOUR;     // 이보다 오래 '진행 중'인 수유는 끝내는 걸 잊은 기록으로 본다 (서버와 같은 값)
const DEFAULT_CONFIG = {
  birthDate: '2026-11-06',
  names: { D: '딸', S: '아들' },
  birthG: { D: 2630, S: 2640 },
  // 아이별 수유 계획. ml이 비어 있으면 체중 기준(몸무게 × 120~150ml ÷ 하루 횟수)의 가운데 값
  plan: { D: { ml: null, gapH: 3, note: '' }, S: { ml: null, gapH: 3, note: '' } },
  defaultDest: 'freezer',
  roomH: 4, homeFridgeH: 96, freezerD: 180, thawedH: 24,
  momSleep: { start: '21:45', end: '02:30' },
  dadSleep: { start: '02:30', end: '09:00' },
  spareSets: 4,
  th: { confirmed: false, removalsMin: 8, maxGapH: 5, wetMin: 6, stoolMin: 1, feedsMin: 8, feedGapH: 4, momTemp: 38.5, epds: 10,
    // 성장 판정 (소아과 확인 전 기본값). birthRef: 출생 위치를 INTERGROWTH(재태주수) 'ig'로 볼지 WHO 0일 'who'로 볼지. null이면 더 민감한 쪽
    birthRef: null, ng75FromDay: 14, velPct: 5, weighDays: 7, feverC: 38.0, tempSite: null, confirmedAt: null, confirmedBy: '' },
  // 막수(꿈수유) 실험. 중단 기준은 실험 전에 가족·소아과가 숫자로 정한다 (기본값은 출발점일 뿐)
  dream: { bed: '21:00', wake: '07:00', okPed: { D: false, S: false }, okSurg: false, stopIntakePct: 10, stopPumpPct: 20, stopDays: 3, minBlock: 3, maxBlock: 7 },
  // 소아과 답변 (검진 질문지). null = 확인 필요
  clinic: { vitD: { D: null, S: null }, hip: { D: null, S: null }, corrected: null, sonPostop: '' },
};

function mergeConfig(c) {
  const out = JSON.parse(JSON.stringify(DEFAULT_CONFIG));
  if (!c || typeof c !== 'object') return out;
  for (const k of Object.keys(c)) {
    if (k === 'plan' && c.plan && typeof c.plan === 'object') { for (const b of BABIES) if (c.plan[b]) Object.assign(out.plan[b], c.plan[b]); continue; }
    if ((k === 'dream' || k === 'clinic') && c[k] && typeof c[k] === 'object') { for (const kk of Object.keys(c[k])) { const v = c[k][kk]; if (v && typeof v === 'object' && !Array.isArray(v) && out[k][kk] && typeof out[k][kk] === 'object') Object.assign(out[k][kk], v); else if (v !== undefined) out[k][kk] = v; } continue; }
    if (c[k] && typeof c[k] === 'object' && !Array.isArray(c[k]) && out[k] && typeof out[k] === 'object') Object.assign(out[k], c[k]);
    else if (c[k] !== undefined && c[k] !== null) out[k] = c[k];
  }
  return out;
}
const pad = n => String(n).padStart(2, '0');
function dayKey(t) { const d = new Date(t); return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
function startOfDay(t) { const d = new Date(t); d.setHours(0, 0, 0, 0); return d.getTime(); }
function birthTime(cfg) { const [y, m, d] = cfg.birthDate.split('-').map(Number); return new Date(y, m - 1, d).getTime(); }
function dayOfLife(t, cfg) { return Math.round((startOfDay(t) - birthTime(cfg)) / DAY); }
function hmMin(s) { const [h, m] = String(s).split(':').map(Number); return (h || 0) * 60 + (m || 0); }
function inWindow(t, win) {
  const d = new Date(t), m = d.getHours() * 60 + d.getMinutes(), a = hmMin(win.start), b = hmMin(win.end);
  return a <= b ? (m >= a && m < b) : (m >= a || m < b);
}
const isRemoval = e => e.type === 'session';
const isPump = e => e.type === 'session' && e.kind !== 'nurse';
const isNurse = e => e.type === 'session' && e.kind !== 'pump';
const sessionMl = e => (Number(e.mlL) || 0) + (Number(e.mlR) || 0);
const removalTimes = events => events.filter(isRemoval).map(e => e.t).sort((a, b) => a - b);
// 진행 중(4시간 안) / 끝내는 걸 잊음(4시간 넘음)
const isOpen = (e, now) => e.type === 'session' && !e.end && now - e.t <= STALE;
const isStale = (e, now) => e.type === 'session' && !e.end && now - e.t > STALE;
// 이 아기의 수유: 이 아기 직수 또는 이 아기 젖병
const isFeedOf = (e, baby) => (isNurse(e) && e.baby === baby) || (e.type === 'bottle' && e.baby === baby);
// 체중 기록의 '잰 곳'. 예전 기록은 src에 들어 있음 (src는 이제 입력 경로만 뜻함)
const weighedAt = e => e.where || (['home', 'nicu', 'clinic'].includes(e.src) ? e.src : null);

function latestWeight(events, baby) {
  let best = null;
  for (const e of events) if (e.type === 'weight' && e.baby === baby && (!best || e.t > best.t)) best = e;
  return best;
}
function lastFeed(events, baby, now) {
  let best = null;
  for (const e of events) if (isFeedOf(e, baby) && e.t <= now && (!best || e.t > best.t)) best = e;
  return best;
}
// 수유 계획: 설정값이 있으면 그것, 없으면 지금 체중 기준
function feedPlan(events, cfg, baby) {
  const w = latestWeight(events, baby), g = w ? Number(w.g) : cfg.birthG[baby];
  const p = (cfg.plan && cfg.plan[baby]) || {}, gapH = Number(p.gapH) > 0 ? Number(p.gapH) : 3;
  const gd = feedGuide(g), perDay = Math.max(1, Math.round(24 / gapH));
  const auto = Math.round((gd.dayMin + gd.dayMax) / 2 / perDay / 5) * 5;
  return { ml: Number(p.ml) > 0 ? Number(p.ml) : auto, mlSet: Number(p.ml) > 0, auto, gapH, note: p.note || '', g, perDay, guide: gd };
}
// 다음 수유: 마지막 수유 시작 + 계획 간격. 최대 간격(연락 기준)도 함께
function nextFeed(events, cfg, baby, now) {
  const lf = lastFeed(events, baby, now), pl = feedPlan(events, cfg, baby);
  if (!lf) return { lf: null, due: null, overdue: false, late: false, plan: pl };
  const due = lf.t + pl.gapH * HOUR, max = lf.t + cfg.th.feedGapH * HOUR;
  return { lf, due, max, overdue: now >= due, late: now > max, plan: pl };
}
function hasFullDay(events, now) { return events.some(e => e.t <= now - DAY); }

// 한 아기의 구간 통계
function babyStats(win, baby) {
  const bottles = win.filter(e => e.type === 'bottle' && e.baby === baby);
  const nurse = win.filter(e => isNurse(e) && e.baby === baby);
  const dia = win.filter(e => e.type === 'diaper' && e.baby === baby);
  const sum = (a, m) => a.filter(b => b.milk === m).reduce((s, b) => s + (Number(b.ml) || 0), 0);
  return {
    feeds: nurse.length + bottles.length, nurse: nurse.length, bottles: bottles.length,
    ebm: sum(bottles, 'ebm'), formula: sum(bottles, 'formula'),
    wet: dia.filter(d => d.wet).length, stool: dia.filter(d => d.stool).length,
  };
}
function stats24(events, now, cfg) {
  const from = now - DAY;
  const win = events.filter(e => e.t > from && e.t <= now);
  const all = removalTimes(events).filter(t => t <= now);
  const inWin = all.filter(t => t > from);
  const firstIdx = all.findIndex(t => t > from);
  const seq = firstIdx < 0 ? [] : all.slice(Math.max(0, firstIdx - 1));
  let longestGap = 0;
  for (let i = 1; i < seq.length; i++) longestGap = Math.max(longestGap, seq[i] - seq[i - 1]);
  const b = {}; for (const x of BABIES) b[x] = babyStats(win, x);
  return {
    removals: inWin.length, longestGap, sinceLast: all.length ? now - all[all.length - 1] : null,
    night: inWin.some(t => { const h = new Date(t).getHours(); return h >= 1 && h < 5; }),
    pumped: win.filter(isPump).reduce((s, e) => s + sessionMl(e), 0),
    unmeasured: win.filter(e => isPump(e) && e.end && !e.processed).length,
    b, ebm: b.D.ebm + b.S.ebm, formula: b.D.formula + b.S.formula, full: hasFullDay(events, now),
  };
}

// 밤 공백: day 키의 전날 21시 ~ 당일 12시 사이에 끝나는 비우기 간격 중 최댓값 (엄마 최장 수면 추정)
function nightGap(events, key) {
  const [y, m, d] = key.split('-').map(Number);
  const s = new Date(y, m - 1, d).getTime();
  const lo = s - 3 * HOUR, hi = s + 12 * HOUR;
  const all = removalTimes(events);
  let best = 0;
  for (let i = 1; i < all.length; i++) if (all[i] >= lo && all[i] < hi) best = Math.max(best, all[i] - all[i - 1]);
  return best;
}

function dailySeries(events, cfg, now, n) {
  const out = [];
  const today = startOfDay(now);
  for (let i = n - 1; i >= 0; i--) {
    const s = new Date(today); s.setDate(s.getDate() - i); const start = s.getTime();
    const e2 = new Date(start); e2.setDate(e2.getDate() + 1); const end = e2.getTime();
    const key = dayKey(start);
    const ev = events.filter(e => e.t >= start && e.t < end);
    const taps = who => ev.filter(e => e.by === who).length + ev.filter(e => e.type === 'session' && e.endBy === who).length;
    const b = {}; for (const x of BABIES) b[x] = babyStats(ev, x);
    out.push({
      key, start, dol: dayOfLife(start, cfg), partial: start + DAY > now,
      removals: ev.filter(isRemoval).length,
      night: ev.filter(isRemoval).some(e => { const h = new Date(e.t).getHours(); return h >= 1 && h < 5; }),
      pumped: ev.filter(isPump).reduce((s, e) => s + sessionMl(e), 0),
      b, ebm: b.D.ebm + b.S.ebm, formula: b.D.formula + b.S.formula,
      nightGap: nightGap(events, key), momTaps: taps('mom'), dadTaps: taps('dad'), count: ev.length,
    });
  }
  return out;
}

function weightPoints(events, baby, cfg) {
  const pts = [{ t: birthTime(cfg), g: cfg.birthG[baby], birth: true }];
  for (const e of events) if (e.type === 'weight' && e.baby === baby) pts.push({ t: e.t, g: Number(e.g), where: weighedAt(e) });
  return pts.sort((a, b) => a.t - b.t);
}
// 최근 days일 측정값의 최소제곱 기울기 (g/일). 출생점은 제외.
function weightSlope(events, baby, now, days) {
  const pts = events.filter(e => e.type === 'weight' && e.baby === baby && e.t > now - days * DAY && e.t <= now).map(e => ({ x: e.t / DAY, y: Number(e.g) }));
  if (pts.length < 2) return null;
  const span = Math.max(...pts.map(p => p.x)) - Math.min(...pts.map(p => p.x));
  if (span < 2) return null;
  const mx = pts.reduce((s, p) => s + p.x, 0) / pts.length, my = pts.reduce((s, p) => s + p.y, 0) / pts.length;
  let num = 0, den = 0;
  for (const p of pts) { num += (p.x - mx) * (p.y - my); den += (p.x - mx) ** 2; }
  return den ? num / den : null;
}

/* ---------- 모유 보관: 두 아이 공용. 먼저 기한이 끝나는 것부터 ---------- */
function bagExpiry(bag, cfg) {
  if (bag.state === 'fridge') return bag.pumpedAt + cfg.homeFridgeH * HOUR;
  if (bag.state === 'freezer') return bag.pumpedAt + cfg.freezerD * DAY;
  if (bag.state === 'thawed') return (bag.stateAt || bag.pumpedAt) + cfg.thawedH * HOUR;
  return null;
}
const ACTIVE = ['fridge', 'freezer', 'thawed'];
function inventory(bags, cfg, now) {
  const list = Object.values(bags).filter(b => ACTIVE.includes(b.state));
  const avail = list.filter(b => bagExpiry(b, cfg) > now);
  const expired = list.filter(b => bagExpiry(b, cfg) <= now);
  return { avail, expired, total: avail.reduce((s, b) => s + (Number(b.ml) || 0), 0),
    byState: s => avail.filter(b => b.state === s).reduce((a, b) => a + (Number(b.ml) || 0), 0) };
}
// 젖병 ml를 어느 팩에서 뺄지: 해동 → 냉장 → 냉동, 같은 곳 안에서는 기한이 먼저 끝나는 것부터.
// 남는 양은 short (막 짠 모유를 바로 준 경우 등)
function pickBags(bags, cfg, now, ml) {
  const order = { thawed: 0, fridge: 1, freezer: 2 };
  const list = inventory(bags, cfg, now).avail.slice().sort((a, b) => (order[a.state] - order[b.state]) || (bagExpiry(a, cfg) - bagExpiry(b, cfg)));
  const out = []; let rest = ml;
  for (const b of list) {
    if (rest <= 0) break;
    const use = Math.min(Number(b.ml) || 0, rest); rest -= use;
    if (use > 0) out.push({ id: b.id, use, state: b.state, code: b.code });
  }
  out.short = Math.max(0, rest);
  return out;
}

function tasks(events, bags, cfg, now) {
  const out = [];
  for (const e of events) {
    if (e.type !== 'session') continue;
    if (isStale(e, now)) out.push({ kind: 'stale', pri: 0, e });
    else if (e.end && e.kind !== 'nurse' && !e.processed) {
      const due = e.end + cfg.roomH * HOUR;
      out.push({ kind: 'process', pri: due < now + HOUR ? 1 : 3, e, due, overdue: due < now });
    }
  }
  const lastWash = events.filter(e => e.type === 'wash').reduce((m, e) => Math.max(m, e.t), 0);
  const used = events.filter(e => isPump(e) && e.end && e.t > lastWash).length;
  if (used > 0) out.push({ kind: 'wash', pri: used >= cfg.spareSets - 1 ? 2 : 6, n: used, urgent: used >= cfg.spareSets - 1 });
  const inv = inventory(bags, cfg, now);
  for (const b of inv.expired) out.push({ kind: 'expired', pri: 2, bag: b });
  for (const b of inv.avail) { const x = bagExpiry(b, cfg); if (x - now < 12 * HOUR && b.state !== 'freezer') out.push({ kind: 'expiring', pri: 3, bag: b, at: x }); }
  for (const baby of BABIES) { const w = latestWeight(events, baby); if (!w || now - w.t > cfg.th.weighDays * DAY) out.push({ kind: 'weigh', pri: 7, baby, last: w }); }
  const ep = events.filter(e => e.type === 'momcheck' && e.epds !== undefined && e.epds !== null && e.epds !== '').reduce((m, e) => Math.max(m, e.t), 0);
  if (!ep || now - ep > 7 * DAY) out.push({ kind: 'epds', pri: 8 });
  return out.sort((a, b) => a.pri - b.pri);
}

// 연락 기준 (기본값은 소아과 확인 전). level: now(즉시) / today(당일 연락) / visit(진료 때 상의) / plan(공급 관리)
function flags(events, cfg, now) {
  const th = cfg.th, out = [];
  const st = stats24(events, now, cfg);
  const nm = b => cfg.names[b];
  const mc = events.filter(e => e.type === 'momcheck' && e.t > now - 2 * DAY).sort((a, b) => b.t - a.t)[0];
  if (mc) {
    if (Number(mc.epds10) >= 1) out.push({ level: 'now', who: 'mom', text: 'K-EPDS 10번 문항 응답 있음', act: '점수와 상관없이 바로 109(24시간) 또는 119' });
    const temp = Number(mc.temp);
    if (temp >= 39) out.push({ level: 'now', who: 'mom', text: '엄마 체온 ' + temp + '°C', act: '당일 진료/응급실' });
    else if (temp >= th.momTemp) out.push({ level: 'today', who: 'mom', text: '엄마 체온 ' + temp + '°C' + (mc.breast === 'red' ? ' + 유방 붉음·통증' : ''), act: '산과·모유수유 클리닉 당일 연락 (강한 마사지·과도한 유축 금지)' });
    else if (mc.breast === 'red') out.push({ level: 'today', who: 'mom', text: '유방 붉음·통증 기록', act: '24시간 넘게 지속되면 연락' });
    if (mc.epds !== undefined && mc.epds !== '' && Number(mc.epds) >= th.epds) out.push({ level: 'visit', who: 'mom', text: 'K-EPDS ' + mc.epds + '점 (기준 ' + th.epds + ')', act: '산과·정신건강의학과 상담 예약' });
    if (Number(mc.pain) >= 7) out.push({ level: 'visit', who: 'mom', text: '수유 통증 ' + mc.pain + '/10', act: 'IBCLC: 래치·깔때기 크기 점검' });
  }
  for (const b of BABIES) {
    const x = st.b[b];
    if (st.full) {
      if (x.wet < th.wetMin) out.push({ level: 'today', who: b, text: nm(b) + ' 최근 24시간 소변 ' + x.wet + '회 (기준 ' + th.wetMin + '회)', act: '소아과 당일 전화 (기록 누락이 아닌지 먼저 확인)' });
      if (x.stool < th.stoolMin) out.push({ level: 'today', who: b, text: nm(b) + ' 최근 24시간 대변 ' + x.stool + '회', act: '소아과 당일 전화' });
      if (x.feeds < th.feedsMin) out.push({ level: 'today', who: b, text: nm(b) + ' 최근 24시간 수유 ' + x.feeds + '회 (기준 ' + th.feedsMin + '회)', act: '소아과 당일 전화' });
    }
    const lf = lastFeed(events, b, now);
    if (lf && now - lf.t > th.feedGapH * HOUR) out.push({ level: 'today', who: b, text: nm(b) + ' 마지막 수유 ' + ((now - lf.t) / HOUR).toFixed(1) + '시간 전', act: '깨워서 수유 (소아과와 정한 최대 간격 ' + th.feedGapH + '시간)' });
    for (const it of growthCheck(events, cfg, b, now).items) out.push(Object.assign({ who: b }, it, { text: nm(b) + ' ' + it.text }));
  }
  if (st.full) {
    if (st.removals < th.removalsMin) out.push({ level: 'plan', who: 'mom', text: '젖 비우기 ' + st.removals + '회 (목표 ' + th.removalsMin + '회)', act: '공급 관리: 교대표 점검' });
    if (st.longestGap > th.maxGapH * HOUR) out.push({ level: 'plan', who: 'mom', text: '비우기 최장 공백 ' + (st.longestGap / HOUR).toFixed(1) + '시간 (목표 ≤' + th.maxGapH + ')', act: '공급 관리: 밤 교대 시각 점검' });
  }
  for (const f of babyHealthFlags(events, cfg, now)) out.push(f);
  const order = { now: 0, today: 1, visit: 2, plan: 3 };
  return out.sort((a, b) => order[a.level] - order[b.level]);
}

/* ---------- 성장: WHO 일별 LMS · WHO 성장속도 · NICE NG75 · INTERGROWTH-21st ----------
 * 한 번의 백분위가 아니라 '자기 선'을 본다: 출생 위치(재태주수 기준) → 지금 위치(z) → 그 사이 속도(g/일).
 * 데이터는 who-data.js (tools/make_who_data.py가 원표에서 생성). 한 아이는 자기 곡선과만 비교한다(쌍둥이끼리 비교 안 함). */
/*WHO_DATA*/
// 표준정규 누적분포 (Abramowitz–Stegun 26.2.17, 오차 < 7.5e-8)
function normCdf(z) {
  const t = 1 / (1 + 0.2316419 * Math.abs(z));
  const d = 0.3989422804014327 * Math.exp(-z * z / 2);
  const p = d * t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  return z > 0 ? 1 - p : p;
}
// 역함수 (Acklam, 상대오차 < 1.2e-9)
function normInv(p) {
  const a = [-39.69683028665376, 220.9460984245205, -275.9285104469687, 138.3577518672690, -30.66479806614716, 2.506628277459239];
  const b = [-54.47609879822406, 161.5858368580409, -155.6989798598866, 66.80131188771972, -13.28068155288572];
  const c = [-0.007784894002430293, -0.3223964580411365, -2.400758277161838, -2.549732539343734, 4.374664141464968, 2.938163982698783];
  const d = [0.007784695709041462, 0.3224671290700398, 2.445134137142996, 3.754408661907416];
  const pl = 0.02425;
  if (p < pl) { const q = Math.sqrt(-2 * Math.log(p)); return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1); }
  if (p > 1 - pl) { const q = Math.sqrt(-2 * Math.log(1 - p)); return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1); }
  const q = p - 0.5, r = q * q;
  return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
}
// ind: wfa(체중 kg) / lhfa(누운 키 cm) / hcfa(머리둘레 cm). 나이는 생후 일수(0~365, WHO anthro처럼 그날 행을 그대로)
function lmsAt(ind, baby, day) {
  const t = WHO_LMS[baby] && WHO_LMS[baby][ind], d = Math.round(day);
  if (!t || d < 0 || d >= t.M.length) return null;
  return { L: t.L ? t.L[d] : 1, M: t.M[d], S: t.S[d] };
}
// WHO 방식 z. 체중은 |z|>3에서 3~4 SD 사이 간격으로 잇는다 (WHO Child Growth Standards 2006 기술보고서 7장, anthro 패키지와 같은 방식)
function lmsZ(x, p, restricted) {
  const raw = p.L === 0 ? Math.log(x / p.M) / p.S : (Math.pow(x / p.M, p.L) - 1) / (p.L * p.S);
  if (!restricted || Math.abs(raw) <= 3) return raw;
  const at = z => p.M * Math.pow(1 + p.L * p.S * z, 1 / p.L);
  if (raw > 3) { const sd3 = at(3), sd23 = sd3 - at(2); return 3 + (x - sd3) / sd23; }
  const sd3 = at(-3), sd23 = at(-2) - sd3; return -3 + (x - sd3) / sd23;
}
function lmsValue(p, z) { return p.L === 0 ? p.M * Math.exp(p.S * z) : p.M * Math.pow(1 + p.L * p.S * z, 1 / p.L); }
// 값 → {z, pct}. 체중은 g으로 받는다
function growthZ(ind, baby, day, v) {
  const p = lmsAt(ind, baby, day);
  if (!p || !(v > 0)) return null;
  const z = lmsZ(ind === 'wfa' ? v / 1000 : v, p, ind === 'wfa');
  return { z, pct: normCdf(z) * 100 };
}
// 성장곡선 선: UK-WHO 차트의 9개 백분위선 (0.4·2·9·25·50·75·91·98·99.6 = 2/3 SD 간격, Cole 2012).
// NICE NG75 1.2.1의 'centile space'는 이 선 사이 칸. 1칸 = 2/3 SD
const CENTILE_LINES = [[-2.67, '0.4'], [-2, '2'], [-1.33, '9'], [-0.67, '25'], [0, '50'], [0.67, '75'], [1.33, '91'], [2, '98'], [2.67, '99.6']];
const SPACE_SD = 2 / 3;
function curveG(baby, day, z) { const p = lmsAt('wfa', baby, day); return p ? Math.round(lmsValue(p, z) * 1000) : null; }
function pctText(pct) { return pct < 0.1 ? '0.1백분위 미만' : pct > 99.9 ? '99.9백분위 초과' : (pct < 10 || pct > 90 ? pct.toFixed(1) : Math.round(pct)) + '백분위'; }
function zText(z) { return 'z ' + (z >= 0 ? '+' : '−') + Math.abs(z).toFixed(2); }

// 출생 위치: INTERGROWTH-21st (재태 37+0주 기준) 백분위 구간 + WHO 0일 z
function birthPosition(cfg, baby) {
  const g = Number(cfg.birthG[baby]), C = IG_BIRTH.cents, row = IG_BIRTH.wfa[baby];
  let i = 0; while (i < row.length && g >= row[i]) i++;
  const band = i === 0 ? C[0] + '백분위 미만' : i === row.length ? C[C.length - 1] + '백분위 이상' : C[i - 1] + '~' + C[i] + '백분위';
  const ig9 = row[C.indexOf(9)], ig91 = row[C.indexOf(91)];
  const catIg = g < ig9 ? 'lt9' : g > ig91 ? 'gt91' : 'mid';
  const who = growthZ('wfa', baby, 0, g);
  const catWho = who.pct < 9 ? 'lt9' : who.pct > 91 ? 'gt91' : 'mid';
  return { g, band, catIg, catWho, whoZ: who.z, whoPct: who.pct };
}
// NICE NG75 1.2.1: 출생체중 구간별로 몇 칸 떨어지면 우려인지 (lt9 → 1칸, mid → 2칸, gt91 → 3칸)
const NG75_SPACES = { lt9: 1, mid: 2, gt91: 3 };
// 어느 출생 기준을 쓸지: th.birthRef = 'ig' | 'who' (소아과 확인). 정하기 전에는 둘 중 더 민감한(칸 수가 적은) 쪽
function ng75Need(cfg, baby) {
  const bp = birthPosition(cfg, baby), ref = cfg.th.birthRef;
  if (ref === 'ig') return { spaces: NG75_SPACES[bp.catIg], ref: 'ig', bp };
  if (ref === 'who') return { spaces: NG75_SPACES[bp.catWho], ref: 'who', bp };
  const a = NG75_SPACES[bp.catIg], b = NG75_SPACES[bp.catWho];
  return { spaces: Math.min(a, b), ref: a === b ? 'same' : 'min', bp };
}
// 한 아이의 체중 궤적: 측정마다 z와 출생 대비 칸 수
function weightTrack(events, cfg, baby) {
  const z0 = growthZ('wfa', baby, 0, cfg.birthG[baby]).z;
  return weightPoints(events, baby, cfg).map(p => {
    const day = Math.round((startOfDay(p.t) - birthTime(cfg)) / DAY), r = growthZ('wfa', baby, day, p.g);
    return Object.assign({}, p, { day, z: r ? r.z : null, pct: r ? r.pct : null, spaces: r ? (z0 - r.z) / SPACE_SD : null });
  });
}
// 출생~60일 WHO 체중 속도 (g/일, 출생체중 구간별 경험적 백분위). 측정 두 개가 구간 끝 날짜에 가까울 때만 계산
// 허용 오차(앱 규칙, 확인 필요): 7·14일 ±1일, 28·42·60일 ±3일
const VEL60_IV = [[0, 7, 0, 1], [7, 14, 1, 1], [14, 28, 1, 3], [28, 42, 3, 3], [42, 60, 3, 3]];
function bwGroup(g) { return g < 2000 ? null : g < 2500 ? '2000-2500' : g < 3000 ? '2500-3000' : g < 3500 ? '3000-3500' : g < 4000 ? '3500-4000' : '4000+'; }
function nearest(track, day, tol) {
  let best = null;
  for (const p of track) if (Math.abs(p.day - day) <= tol && (!best || Math.abs(p.day - day) < Math.abs(best.day - day))) best = p;
  return best;
}
function velocity60(events, cfg, baby) {
  const tr = weightTrack(events, cfg, baby), grp = bwGroup(cfg.birthG[baby]);
  return VEL60_IV.map(([a, b, ta, tb]) => {
    const ref = grp && WHO_VEL60[baby][grp] ? WHO_VEL60[baby][grp][a + '-' + b] : null;
    const p = a === 0 ? tr[0] : nearest(tr, a, ta), q = nearest(tr, b, tb);
    const out = { iv: a + '-' + b, from: a, to: b, group: grp, ref };
    if (!p || !q || q.day <= p.day) return out;
    out.gpd = (q.g - p.g) / (q.day - p.day);
    out.days = [p.day, q.day];
    if (ref) out.band = ref.p5 !== null && out.gpd < ref.p5 ? 'lt5' : ref.p10 !== null && out.gpd < ref.p10 ? 'lt10' : ref.p25 !== null && out.gpd < ref.p25 ? 'lt25' : out.gpd < ref.p50 ? 'lt50' : 'ge50';
    return out;
  });
}
// WHO 1개월 체중 증가량 z (값+Delta에 LMS). 구간 끝 ±3일 허용(앱 규칙, 확인 필요)
function inc1Bounds(iv) { const m = { '0-4wks': [0, 28], '4wks-2mo': [28, 61] }[iv]; if (m) return m; const x = iv.match(/^(\d+)-(\d+)mo$/); return x ? [Math.round(x[1] * 30.4375), Math.round(x[2] * 30.4375)] : null; }
function increments1m(events, cfg, baby) {
  const tr = weightTrack(events, cfg, baby), out = [];
  for (const r of WHO_INC1M[baby]) {
    const bd = inc1Bounds(r.iv); if (!bd) continue;
    const p = bd[0] === 0 ? tr[0] : nearest(tr, bd[0], 3), q = nearest(tr, bd[1], 3);
    if (!p || !q || q.day <= p.day) continue;
    const inc = (q.g - p.g) * (bd[1] - bd[0]) / (q.day - p.day);   // 실제 간격을 구간 길이로 맞춤
    const z = lmsZ(inc + r.delta, r, false);
    out.push({ iv: r.iv, inc: Math.round(inc), z, pct: normCdf(z) * 100, median: r.p50 });
  }
  return out;
}
// 성장 판정 한 번에: NG75 초기 체중 감소(1.1.2·1.1.4), 1.2.1 칸 하락·2백분위 미만, WHO 속도
function growthCheck(events, cfg, baby, now) {
  const tr = weightTrack(events, cfg, baby), bg = cfg.birthG[baby], need = ng75Need(cfg, baby);
  const dol = dayOfLife(now, cfg), meas = tr.filter(p => !p.birth), last = meas[meas.length - 1] || null;
  const out = { track: tr, last, need, items: [] };
  const minEarly = meas.filter(p => p.day <= 14).reduce((m, p) => Math.min(m, p.g), Infinity);
  if (minEarly < bg * 0.9) out.items.push({ level: 'today', code: 'ng75-1.1.2', text: '출생체중의 ' + Math.round((1 - minEarly / bg) * 100) + '% 감소 (10% 넘음)', act: '소아과 진찰(탈수·질환 확인)과 수유 지원. NICE NG75 1.1.2' });
  const regained = meas.some(p => p.g >= bg);
  if (dol >= 21 && meas.length && !regained) out.items.push({ level: 'visit', code: 'ng75-1.1.4', text: '생후 3주가 지나도 출생체중 미회복', act: '소아과 진료. NICE NG75 1.1.4' });
  if (last && last.z !== null && last.day >= cfg.th.ng75FromDay) {
    if (last.pct < 2) out.items.push({ level: 'visit', code: 'ng75-below2', text: '체중 ' + pctText(last.pct) + ' (2백분위 미만)', act: '소아과 진료. NICE NG75 1.2.1' });
    if (last.spaces >= need.spaces) out.items.push({ level: 'visit', code: 'ng75-drop', text: '출생 대비 ' + last.spaces.toFixed(1) + '칸 하락 (기준 ' + need.spaces + '칸)', act: '소아과 진료. NICE NG75 1.2.1' });
  }
  const v = velocity60(events, cfg, baby).filter(x => x.gpd !== undefined && x.band === 'lt' + cfg.th.velPct);
  for (const x of v) out.items.push({ level: 'visit', code: 'vel-' + x.iv, text: x.iv + '일 체중 속도 ' + Math.round(x.gpd) + 'g/일 (WHO 같은 출생체중 ' + x.ref.p5 + 'g/일 = 5백분위 미만)', act: '소아과 상의 (5백분위 기준은 앱 기본값, 소아과 확인 필요)' });
  return out;
}
// 키·머리둘레 z (검진 때 잰 값)
function measureZ(events, cfg, baby) {
  const m = events.filter(e => e.type === 'weight' && e.baby === baby && (e.lengthCm || e.hcCm)).sort((a, b) => a.t - b.t);
  return m.map(e => { const day = Math.round((startOfDay(e.t) - birthTime(cfg)) / DAY); return { t: e.t, day, len: e.lengthCm ? Object.assign({ v: Number(e.lengthCm) }, growthZ('lhfa', baby, day, Number(e.lengthCm))) : null, hc: e.hcCm ? Object.assign({ v: Number(e.hcCm) }, growthZ('hcfa', baby, day, Number(e.hcCm))) : null }; });
}
// 체중 기반 수유량 (책 63쪽: 몸무게 × 120~150ml/일, 1회 = 하루량 ÷ 횟수(8~12회), 하루 1,000ml 넘지 않게)
function feedGuide(g) {
  const kg = g / 1000;
  const dayMin = Math.round(kg * 120), dayMax = Math.min(1000, Math.round(kg * 150));
  return { dayMin, dayMax, perMin: Math.round(dayMin / 12), perMax: Math.round(dayMax / 8) };
}
// 책 65쪽 월령표 (단태아 평균 체중 기준) — 비교용
const BOOK_AGE = [
  { upto: 28, label: '2주', avgKg: { S: 3.8, D: 3.6 }, perFeed: 80, gap: '2시간~2시간 30분', times: '8~12회' },
  { upto: 56, label: '6주', avgKg: { S: 4.9, D: 4.6 }, perFeed: 120, gap: '2시간 30분', times: '7~9회' },
  { upto: 75, label: '2개월', avgKg: { S: 5.6, D: 5.1 }, perFeed: 160, gap: '2시간 30분~3시간', times: '6~8회' },
  { upto: 120, label: '3개월', avgKg: { S: 6.2, D: 5.7 }, perFeed: 180, gap: '3~4시간', times: '5~7회' },
  { upto: 9999, label: '5개월', avgKg: { S: 7.5, D: 6.9 }, perFeed: 200, gap: '4시간', times: '4~6회' },
];
function bookRow(ageDays) { return BOOK_AGE.find(r => ageDays <= r.upto) || BOOK_AGE[BOOK_AGE.length - 1]; }
// 한 아기의 최근 24시간 패턴: 수유텀(시작→시작) 중앙값, 쪽별 평균 분, 30분 안에 이어진 수유(묶음) 수, 젖병 평균 ml
function feedPattern(events, now, baby) {
  const feeds = events.filter(e => isFeedOf(e, baby) && e.t > now - DAY && e.t <= now).sort((a, b) => a.t - b.t);
  const gaps = []; for (let i = 1; i < feeds.length; i++) gaps.push(feeds[i].t - feeds[i - 1].t);
  const sorted = gaps.slice().sort((a, b) => a - b);
  const median = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
  const clusters = gaps.filter(g => g < 30 * 60e3).length;
  let sideMs = 0, sideN = 0;
  for (const e of feeds) if (e.type === 'session' && e.end) {
    const segs = e.segs && e.segs.length ? e.segs : [{ side: e.side, t: e.t }];
    segs.forEach((s, i) => { const ms = (i + 1 < segs.length ? segs[i + 1].t : e.end) - s.t; if (ms >= 60e3) { sideMs += ms; sideN++; } });
  }
  const weighed = feeds.filter(e => e.preG > 0 && e.postG > 0).map(e => e.postG - e.preG);
  const bt = feeds.filter(e => e.type === 'bottle');
  const bottleAvg = bt.length ? Math.round(bt.reduce((s, e) => s + (Number(e.ml) || 0), 0) / bt.length) : null;
  return { count: feeds.length, median, clusters, sideAvgMin: sideN ? sideMs / sideN / 60000 : null, weighed, bottleAvg };
}

/* ---------- 막수(꿈수유) 실험: 아이마다, 한 번에 하나만 바꾸고, 3~7일 블록을 기준선 7일과 비교 ----------
 * 근거 수준: Pinilla & Birch 1993 (Pediatrics 91:436-444, PMID 8424024) — 소규모 연구. 표본·설계 세부는 원문 확인 필요.
 * 그래서 '효과가 있다'를 전제로 하지 않고, 우리 아이에게 해가 없는지·도움이 되는지를 기록으로 확인한다.
 * 기록: {type:'exp', baby, act:'base'|'stage'|'stop', change:{dim:'time'|'ml'|'who', value}, note} */
function expBlocks(events, baby) {
  const ex = events.filter(e => e.type === 'exp' && e.baby === baby).sort((a, b) => a.t - b.t);
  let lastBase = -1; ex.forEach((e, i) => { if (e.act === 'base') lastBase = i; });
  if (lastBase < 0) return null;
  const run = ex.slice(lastBase), blocks = [];
  for (let i = 0; i < run.length; i++) {
    const e = run[i]; if (e.act === 'stop') break;
    const next = run[i + 1];
    blocks.push({ i: blocks.length, kind: e.act === 'base' ? 'base' : 'stage', change: e.change || null, from: startOfDay(e.t), to: next ? startOfDay(next.t) : null, note: e.note || '' });
  }
  const stop = run.find(e => e.act === 'stop');
  return { start: run[0].t, blocks, stopped: stop || null };
}
// 밤 하나(그날 bed ~ 다음날 wake)의 지표. key = 밤이 시작한 날
function nightOf(events, cfg, baby, dayStart) {
  const bed = dayStart + hmMin(cfg.dream.bed) * 60e3, wakeM = hmMin(cfg.dream.wake), wake = dayStart + DAY + wakeM * 60e3;
  const feeds = events.filter(e => isFeedOf(e, baby) && e.t >= bed - 4 * HOUR && e.t <= wake + 4 * HOUR).map(e => e.t).sort((a, b) => a - b);
  let longest = null;
  for (let i = 1; i < feeds.length; i++) { const a = feeds[i - 1], b = feeds[i]; if (a >= bed - 4 * HOUR && a < wake && b > bed) longest = Math.max(longest || 0, b - a); }
  const nightPump = events.filter(e => isPump(e) && e.t >= bed && e.t < wake).reduce((s, e) => s + sessionMl(e), 0);
  const nightRemovals = events.filter(e => isRemoval(e) && e.t >= bed && e.t < wake).length;
  return { key: dayKey(dayStart), start: dayStart, longestH: longest === null ? null : longest / HOUR, nightPump, nightRemovals };
}
// 밤 하나에 딸린 24시간(그날 잠자리 시각부터 다음날 잠자리 시각 전까지) 지표: 젖병 ml(모유+분유), 직수 횟수, 소변
function dayOf(events, cfg, baby, dayStart) {
  const from = dayStart + hmMin(cfg.dream.bed) * 60e3, w = events.filter(e => e.t >= from && e.t < from + DAY);
  const bottle = w.filter(e => e.type === 'bottle' && e.baby === baby).reduce((s, e) => s + (Number(e.ml) || 0), 0);
  const nurse = w.filter(e => isNurse(e) && e.baby === baby).length;
  const wet = w.filter(e => e.type === 'diaper' && e.baby === baby && e.wet).length;
  return { bottle, nurse, wet };
}
const meanOf = a => { const v = a.filter(x => x !== null && x !== undefined && !Number.isNaN(x)); return v.length ? v.reduce((s, x) => s + x, 0) / v.length : null; };
// 블록별 평균과 기준선 대비 변화. 진행 중 블록은 어제 밤까지(오늘 밤은 아직 안 끝남).
// 아직 끝나지 않은 24시간(어젯밤 잠자리 → 오늘 밤 잠자리)도 평균에 넣지 않는다
function expSummary(events, cfg, baby, now) {
  const ex = expBlocks(events, baby); if (!ex) return null;
  const today = startOfDay(now);
  const blocks = ex.blocks.map(b => {
    const end = Math.min(b.to || today, today), nights = [];
    for (let d = b.from; d < end && d + hmMin(cfg.dream.bed) * 60e3 + DAY <= now; d += DAY) { const n = nightOf(events, cfg, baby, d), y = dayOf(events, cfg, baby, d); nights.push(Object.assign(n, y)); }
    const days = Math.round(((b.to || today) - b.from) / DAY);
    return Object.assign({}, b, { nights, days, longestH: meanOf(nights.map(n => n.longestH)), bottle: meanOf(nights.map(n => n.bottle)), nurse: meanOf(nights.map(n => n.nurse)), wet: meanOf(nights.map(n => n.wet)), nightPump: meanOf(nights.map(n => n.nightPump)),
      slope: weightSlope(events, baby, Math.min(b.to || now, now), Math.max(7, days)) });
  });
  const base = blocks[0], cur = blocks[blocks.length - 1];
  const delta = k => base[k] !== null && cur[k] !== null && cur !== base ? cur[k] - base[k] : null;
  return { ex, blocks, base, cur, delta: { longestH: delta('longestH'), bottle: delta('bottle'), wet: delta('wet'), nightPump: delta('nightPump') } };
}
// 실험 전 조건 (모두 참이어야 '바꾸기' 단계로 갈 수 있음)
function expPre(events, cfg, baby, now) {
  const meas = events.filter(e => e.type === 'weight' && e.baby === baby);
  const gc = growthCheck(events, cfg, baby, now);
  const out = [
    { k: 'regain', ok: meas.some(e => Number(e.g) >= cfg.birthG[baby]), t: '출생체중 회복 (집·검진 측정값으로)' },
    { k: 'vel', ok: weightSlope(events, baby, now, 14) !== null && !gc.items.length, t: '최근 2주 체중 측정 2번 이상 · 성장 경고 없음' },
    { k: 'ped', ok: !!cfg.dream.okPed[baby], t: '소아과가 이 아이의 막수 조정에 동의' },
  ];
  if (baby === 'S') out.push({ k: 'surg', ok: !!cfg.dream.okSurg, t: '수술한 병원 지시 확인 (수유 간격·양 제한이 있는지)' });
  return out;
}
// 중단 규칙 (숫자는 cfg.dream / cfg.th 에서): stop = 즉시 원래대로, warn = 다음 단계로 가지 말고 소아과 상의
function expStops(events, cfg, baby, now) {
  const sm = expSummary(events, cfg, baby, now); if (!sm || sm.ex.stopped || sm.cur === sm.base) return [];
  const out = [], dr = cfg.dream, recent = sm.cur.nights.slice(-dr.stopDays);
  for (const n of sm.cur.nights) if (n.wet < cfg.th.wetMin) { out.push({ level: 'stop', text: n.key + ' 소변 ' + n.wet + '회 (기준 ' + cfg.th.wetMin + '회)', act: '실험 중단, 원래 수유로. 소아과 당일 전화' }); break; }
  for (const it of growthCheck(events, cfg, baby, now).items) out.push({ level: 'stop', text: it.text, act: '실험 중단. ' + it.act });
  if (sm.base.bottle > 0 && recent.length >= dr.stopDays && recent.every(n => n.bottle < sm.base.bottle * (1 - dr.stopIntakePct / 100)))
    out.push({ level: 'stop', text: '젖병 섭취가 ' + dr.stopDays + '일 연속 기준선보다 ' + dr.stopIntakePct + '% 넘게 적음', act: '실험 중단, 원래 수유로' });
  if (sm.base.nightPump > 0 && recent.length >= dr.stopDays && recent.every(n => n.nightPump < sm.base.nightPump * (1 - dr.stopPumpPct / 100)))
    out.push({ level: 'warn', text: '엄마 밤 유축량이 ' + dr.stopDays + '일 연속 기준선보다 ' + dr.stopPumpPct + '% 넘게 적음', act: '밤 유축 1회 유지 (공급 보호). 다음 단계로 가지 말기' });
  if (sm.cur.days > dr.maxBlock) out.push({ level: 'warn', text: '이번 블록 ' + sm.cur.days + '일째 (최대 ' + dr.maxBlock + '일)', act: '평가하고 유지·되돌리기·다음 단계 중 고르기' });
  return out;
}

/* ---------- 건강 점검: 체온(걱정될 때만), 대변 색, 발달 이정표 ----------
 * 체온: NICE NG143 1.2.12 / AAP — 3개월 미만 38.0°C 이상은 고위험. 측정 부위는 두 지침이 다르다(소아과 확인).
 * 기록: {type:'temp', baby, c, site} · {type:'stoolcolor', baby, pale} · {type:'mile', baby, set:'2m'|'4m', idx, on} */
function babyHealthFlags(events, cfg, now) {
  const out = [], age = dayOfLife(now, cfg);
  for (const b of BABIES) {
    const t = events.filter(e => e.type === 'temp' && e.baby === b && e.t > now - 6 * HOUR).sort((x, y) => y.t - x.t)[0];
    if (t && Number(t.c) >= cfg.th.feverC && age < 90) out.push({ level: 'now', who: b, text: cfg.names[b] + ' 체온 ' + t.c + '°C (생후 3개월 미만)', act: '해열제 먼저 주지 말고 바로 소아과/응급실. NICE NG143 1.2.12 · AAP' });
    const sc = events.filter(e => e.type === 'stoolcolor' && e.baby === b).sort((x, y) => y.t - x.t)[0];
    if (sc && sc.pale && now - sc.t < 3 * DAY) out.push({ level: 'today', who: b, text: cfg.names[b] + ' 대변 색이 옅음(회백·크림·연노랑)', act: '오늘 소아과. 기저귀 사진을 가져가기 (담도폐쇄증 선별)' });
  }
  return out;
}
const MILESTONES = {
  // CDC Learn the Signs. Act Early. (2022 개정, Zubler 2022) 원문 순서 그대로. 번역은 앱.
  '2m': ['말을 걸거나 안아 주면 진정한다', '보호자 얼굴을 본다', '다가가면 반가워하는 것 같다', '말을 걸거나 웃어 주면 웃는다', '울음 말고 다른 소리를 낸다', '큰 소리에 반응한다', '움직이는 사람을 눈으로 따라본다', '장난감을 몇 초 동안 본다', '엎드려 있을 때 고개를 든다', '양팔과 양다리를 움직인다', '잠깐씩 손을 편다'],
  '4m': ['관심을 끌려고 스스로 웃는다', '웃기려 하면 소리 내어 킥킥댄다(아직 큰 웃음은 아님)', '관심을 끌거나 유지하려고 보고, 움직이고, 소리를 낸다', '"우~", "아~" 같은 소리를 낸다(옹알이)', '말을 걸면 소리로 대답한다', '보호자 목소리 쪽으로 고개를 돌린다', '배고프면 젖이나 젖병을 보고 입을 벌린다', '자기 손을 흥미롭게 본다', '안고 있을 때 받쳐 주지 않아도 고개를 가눈다', '손에 쥐여 주면 장난감을 잡는다', '장난감 쪽으로 팔을 휘두른다', '손을 입으로 가져간다', '엎드려서 팔꿈치·팔뚝으로 몸을 민다'],
};
function milestoneState(events, baby, set) {
  const on = new Set();
  for (const e of events.filter(x => x.type === 'mile' && x.baby === baby && x.set === set).sort((a, b) => a.t - b.t)) { if (e.on) on.add(e.idx); else on.delete(e.idx); }
  return { set, total: MILESTONES[set].length, done: on.size, on };
}
// 지금 볼 이정표 묶음: 생후 2개월(약 61일)부터 2m, 4개월(약 122일)부터 4m. 그 전에는 다음 묶음을 미리 보기
function milestoneSet(cfg, now) { const a = dayOfLife(now, cfg); return a < 122 ? '2m' : '4m'; }

/* ---------- 검진·접종 일정 (두 아이 각각) ----------
 * 출처: 질병관리청 국가예방접종(BCG 생후 4주 이내·34일까지, B형간염 0·1·6개월),
 * 국민건강보험공단 영유아건강검진(1차 생후 14~35일, 2차 4~6개월), 신생아 선별검사 안내.
 * 접종 백신 종류·간격의 최종 확인은 예방접종도우미(nip.kdca.go.kr)와 모자보건수첩으로. */
const CARE_ITEMS = [
  { id: 'hepb1', kind: '접종', name: 'B형간염 1차', from: { d: 0 }, to: { d: 1 }, hospital: true, note: '출생 시 병원에서. 퇴원요약지에서 날짜 확인' },
  { id: 'nbs', kind: '검사', name: '선천성대사이상검사 결과', from: { d: 2 }, to: { d: 14 }, hospital: true, note: '생후 48시간~7일에 병원에서 채혈. 결과가 정상인지 확인' },
  { id: 'hear', kind: '검사', name: '신생아 청각선별검사', from: { d: 0 }, to: { m: 1 }, hospital: true, note: '보통 출산 병원에서 퇴원 전. 생후 1개월 안. 재검이 나오면 3개월 안 정밀검사' },
  { id: 'chk1', kind: '검진', name: '영유아건강검진 1차', from: { d: 14 }, to: { d: 35 }, note: '키·몸무게·머리둘레 측정. 기간 안에 받으면 본인부담 없음' },
  { id: 'hepb2', kind: '접종', name: 'B형간염 2차', from: { m: 1 }, to: { m: 1, d: 14 }, note: '생후 1개월. BCG와 같은 날 맞기를 권장' },
  { id: 'bcg', kind: '접종', name: 'BCG(결핵, 피내용)', from: { d: 0 }, to: { d: 34 }, note: '생후 4주 이내(34일까지). 국가 지원은 피내용' },
  { id: 'm2', kind: '접종', name: '2개월 접종 (DTaP·폴리오·Hib·폐렴구균·로타 1차)', from: { m: 2 }, to: { m: 2, d: 14 }, note: '백신 종류와 간격은 예방접종도우미에서 확인' },
  { id: 'chk2', kind: '검진', name: '영유아건강검진 2차', from: { m: 4 }, to: { m: 6 }, note: '생후 4~6개월' },
];
function addAge(cfg, a) {
  const [y, mo, d] = cfg.birthDate.split('-').map(Number);
  return new Date(y, mo - 1 + (a.m || 0), d + (a.d || 0)).getTime();
}
function careSchedule(cfg) { return CARE_ITEMS.map(it => Object.assign({}, it, { fromT: addAge(cfg, it.from), toT: addAge(cfg, it.to) })); }
// 최근 'care' 기록: {type:'care', baby, item, status:'done'|'nicu'|'ok'|'undo', date}
function careStatus(events, baby, id) {
  let best = null;
  for (const e of events) if (e.type === 'care' && e.baby === baby && e.item === id && (!best || e.t > best.t)) best = e;
  return best && best.status !== 'undo' ? best : null;
}
// 해야 할 일: 기간이 열렸거나 7일 안에 열리는데 아직 안 한 것 (아이별)
function careDue(events, cfg, now) {
  const out = [];
  for (const it of careSchedule(cfg)) for (const baby of ['D', 'S']) {
    if (careStatus(events, baby, it.id)) continue;
    if (it.fromT > now + 7 * DAY) continue;
    out.push({ baby, item: it, overdue: !it.hospital && now > it.toT + DAY, open: now >= it.fromT, confirm: !!it.hospital });
  }
  return out.sort((a, b) => a.item.toT - b.item.toT);
}
// 울음 묶음: 30분 안에 이어진 울음을 하나로 보고, 그 사이 '그침'이 없으면 계속 우는 중
function cryEpisode(events, now) {
  const evs = events.filter(e => (e.type === 'cry' || e.type === 'calm') && e.t <= now && e.t > now - 3 * HOUR).sort((a, b) => b.t - a.t);
  if (!evs.length || evs[0].type === 'calm') return null;
  let start = evs[0].t;
  for (const e of evs) { if (e.type === 'calm') break; if (start - e.t > 30 * 60e3) break; start = e.t; }
  if (now - evs[0].t > 30 * 60e3) return null;
  return { start, minutes: Math.round((now - start) / 60000) };
}
/* LOGIC END */
