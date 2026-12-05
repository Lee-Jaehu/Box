(() => {
'use strict';
/* ---------- 도우미 ---------- */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ls = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch { return false; } },
};
const DEVICE = (() => { let d = null; try { d = localStorage.getItem('tf.device'); if (!d) { d = 'dev-' + Math.random().toString(36).slice(2, 10); localStorage.setItem('tf.device', d); } } catch {} return d || 'dev-' + Math.random().toString(36).slice(2, 10); })();
const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
const fmtT = t => { const d = new Date(t); return pad(d.getHours()) + ':' + pad(d.getMinutes()); };
const fmtMD = t => { const d = new Date(t); return (d.getMonth() + 1) + '/' + d.getDate(); };
const fmtDur = ms => { if (ms === null || ms === undefined) return '—'; const m = Math.round(ms / 60000); return m < 60 ? m + '분' : Math.floor(m / 60) + '시간' + (m % 60 ? ' ' + (m % 60) + '분' : ''); };
const fmtAgo = t => { if (!t) return '기록 없음'; const ms = Date.now() - t; return ms < 90e3 ? '방금' : fmtDur(ms) + ' 전'; };
const fmtAgoShort = t => { if (!t) return '—'; const m = Math.round((Date.now() - t) / 60000); return m < 2 ? '방금' : m < 60 ? m + '분 전' : Math.floor(m / 60) + '시간 전'; };
const isNight = t => { const h = new Date(t).getHours(); return h >= 21 || h < 7; };
const n0 = v => Number(v || 0).toLocaleString('ko-KR');
const bagCode = t => { const d = new Date(t); return pad(d.getMonth() + 1) + pad(d.getDate()) + '-' + pad(d.getHours()) + pad(d.getMinutes()); };
const NAME = b => b === 'D' ? state.cfg.names.D : b === 'S' ? state.cfg.names.S : '';
const STATE_KO = { fridge: '냉장', freezer: '냉동', thawed: '해동', nicu: 'NICU 보냄', used: '먹임', discard: '버림' };
const SIDE_KO = { L: '왼쪽', R: '오른쪽', B: '양쪽' };
const OTHER = { L: 'R', R: 'L' };
const CALM_KO = { feed: '먹여서', diaper: '기저귀 갈아서', sleep: '재워서', hold: '안아줘서', other: '그 밖', unknown: '모름' };
const icon = (id, cls) => '<svg class="ic' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + id + '"/></svg>';
const bub = (id, tone) => '<span class="bub ' + (tone || '') + '">' + icon(id) + '</span>';
const face = b => '<svg class="face" viewBox="0 0 48 48" aria-hidden="true"><use href="#face-' + b + '"/></svg>';
const KIND = {
  nurse: { label: '직수만', ic: 'nurse', tone: 'girl' },
  'nurse+pump': { label: '직수 + 유축', ic: 'both', tone: 'blue' },
  pump: { label: '유축만', ic: 'pump', tone: 'violet' },
};
const kindDesc = (kind, side) => kind === 'pump' ? '양쪽 유축' : kind === 'nurse' ? SIDE_KO[side] + ' 직수' : SIDE_KO[side] + ' 직수 · ' + SIDE_KO[OTHER[side]] + ' 유축';

const TABS = {
  mom: [['feed', '수유', 'nurse'], ['kids', '아이들', 'babies'], ['log', '기록', 'clock']],
  dad: [['todo', '할 일', 'todo'], ['kids', '아이들', 'babies'], ['milk', '모유', 'milk'], ['log', '기록', 'clock']],
};

const state = {
  events: [], bags: {}, cfg: mergeConfig(null), cfgRaw: null,
  me: ls.get('tf.me', null), tab: ls.get('tf.tab2', null), night: ls.get('tf.night', false),
  mode: 'loading', standby: false, side: null, baby: ['D', 'S'].includes(ls.get('tf.baby', 'D')) ? ls.get('tf.baby', 'D') : 'D', seen: new Set(), booted: false, pending: false, logView: 'list',
};
function validTab() {
  const tabs = TABS[state.me] || [];
  if (!tabs.some(t => t[0] === state.tab)) state.tab = tabs.length ? tabs[0][0] : null;
}

/* ---------- 저장소: 공유 DB, 없으면 이 기기 저장 ---------- */
// 구글 Apps Script 서버(1단계): google.script.run 호출을 Promise로
const GAS = {
  on: () => window.TF_BACKEND === 'gas' && window.google && google.script && google.script.run,
  call(fn, ...args) {
    return new Promise((ok, no) => google.script.run.withSuccessHandler(ok).withFailureHandler(e => no({ code: /unauthorized/.test(String(e && e.message)) ? 'invalid_argument' : 'unavailable', message: String(e && e.message) }))[fn](window.TF_TOKEN, ...args));
  },
};
const Store = {
  db: null, local: null, gas: false, rev: -1,
  async init() {
    if (GAS.on()) { this.gas = true; state.mode = 'db-wait'; render(); await this.gasLoad(); setInterval(() => this.gasPoll(), 8000); return; }
    let db = null;
    try { db = window.claude && window.claude.use ? await window.claude.use('db') : null; } catch { db = null; }
    if (db) { this.db = db; state.mode = 'db-wait'; this.subscribe(); }
    else { state.mode = 'local'; this.local = ls.get('tf.data', { days: {}, bags: {}, config: null }); this.applyLocal(); }
    render();
  },
  subscribe() {
    const timer = setTimeout(() => { if (state.mode === 'db-wait') { state.mode = 'db-slow'; render(); } }, 10000);
    const ok = snap => { if (!snap.metadata.fromCache) { clearTimeout(timer); state.mode = 'db'; } };
    const fail = e => { clearTimeout(timer); state.mode = 'db-error'; state.err = e && e.code; render(); };
    this.db.collection('days').onSnapshot(snap => {
      const evs = [];
      for (const d of snap.docs) { const m = (d.data() || {}).events || {}; for (const id in m) { const e = m[id]; if (e && !e.deleted) evs.push(Object.assign({ id }, e)); } }
      ok(snap); setEvents(evs);
    }, fail);
    this.db.collection('bags').onSnapshot(snap => {
      const b = {}; for (const d of snap.docs) { const v = d.data(); if (v && !v.deleted) b[d.id] = Object.assign({ id: d.id }, v); }
      ok(snap); state.bags = b; render(); reconcileBottles();
    }, fail);
    this.db.doc('config/main').onSnapshot(snap => { ok(snap); state.cfgRaw = snap.exists ? snap.data() : null; state.cfg = mergeConfig(state.cfgRaw); render(); }, fail);
  },
  async gasLoad() {
    try {
      const d = await GAS.call('api_getAll');
      this.rev = d.rev; state.links = { sheet: d.sheetUrl, exec: d.execUrl, ntfy: d.ntfy || null };
      const b = {}; for (const id in d.bags) if (!d.bags[id].deleted) b[id] = Object.assign({ id }, d.bags[id]);
      state.bags = b; state.cfgRaw = d.config; state.cfg = mergeConfig(d.config); state.mode = 'db';
      setEvents(d.events.filter(e => !e.deleted));
    } catch (e) { state.mode = 'db-error'; state.err = e.code; render(); }
  },
  async gasPoll() {
    if (document.visibilityState === 'hidden') return;
    try { const r = await GAS.call('api_rev'); if (r !== this.rev) await this.gasLoad(); } catch {}
  },
  applyLocal() {
    const evs = [];
    for (const k in this.local.days) for (const id in this.local.days[k]) { const e = this.local.days[k][id]; if (!e.deleted) evs.push(Object.assign({ id }, e)); }
    state.bags = Object.fromEntries(Object.entries(this.local.bags).filter(([, b]) => !b.deleted).map(([id, b]) => [id, Object.assign({ id }, b)]));
    state.cfgRaw = this.local.config; state.cfg = mergeConfig(this.local.config);
    setEvents(evs);
  },
  saveLocal() {
    if (!ls.set('tf.data', this.local)) {
      // 저장 실패: 화면도 마지막으로 저장된 상태로 되돌림 (저장 안 된 변경이 화면에만 남지 않게)
      this.local = ls.get('tf.data', { days: {}, bags: {}, config: null }); this.applyLocal();
      throw { code: 'local_failed' };
    }
    this.applyLocal();
  },
  async addEvent(ev) {
    const id = ev.id || uid(); const body = Object.assign({}, ev); delete body.id;
    if (this.gas) { await GAS.call('api_addEvent', Object.assign({ id, src: 'web' }, body)); await this.gasLoad(); return id; }
    const key = dayKey(ev.t);
    if (!this.db) { (this.local.days[key] = this.local.days[key] || {})[id] = body; this.saveLocal(); return id; }
    const ref = this.db.doc('days/' + key);
    try { await ref.update({ events: { [id]: body } }); }
    catch (e) {
      if (e && e.code === 'invalid_argument') {
        const s = await ref.get();
        if (s.exists) await ref.update({ events: { [id]: body } });
        else await ref.set({ date: key, events: { [id]: body } });
      } else throw e;
    }
    return id;
  },
  async patchEvent(ev, patch) {
    if (this.gas) { await GAS.call('api_patchEvent', ev.id, patch); await this.gasLoad(); return; }
    const key = dayKey(ev.t);
    if (!this.db) { const d = this.local.days[key]; if (d && d[ev.id]) Object.assign(d[ev.id], patch); this.saveLocal(); return; }
    await this.db.doc('days/' + key).update({ events: { [ev.id]: patch } });
  },
  async setBag(bag) {
    const body = Object.assign({}, bag); delete body.id;
    if (this.gas) { await GAS.call('api_setBag', bag); await this.gasLoad(); return; }
    if (!this.db) { this.local.bags[bag.id] = body; this.saveLocal(); return; }
    await this.db.doc('bags/' + bag.id).set(body);
  },
  async patchBag(id, patch) {
    // 상태 바꾸기도 차감과 같은 잠금 경로로 (서로 덮어쓰지 않게)
    const r = await this.updateBagLocked(id, () => patch);
    if (r === 'busy') throw { code: 'busy' };
    if (r === 'missing') throw { code: 'invalid_argument' };
  },
  // 팩 하나를 '잠금 → 최신 값 읽기 → 고치기' 순서로 바꿈. 다른 폰과 동시에 같은 팩을 고쳐도 차감이 사라지지 않게
  queue: {},
  updateBagLocked(id, fn) {
    // 같은 기기 안에서는 팩별로 한 번에 하나씩 (잠금은 기기 단위라 기기 안 동시 실행은 못 막음)
    const run = (this.queue[id] || Promise.resolve()).then(() => this._updateBag(id, fn));
    this.queue[id] = run.catch(() => {});
    return run;
  },
  async _updateBag(id, fn) {
    if (this.gas) {
      // 최신 팩과 version을 읽어 계산 → 서버가 version이 같을 때만 반영 (다르면 다시 시도)
      for (let i = 0; i < 3; i++) {
        const g = await GAS.call('api_getBag', id);
        if (!g) return 'missing';
        const patch = fn(Object.assign({ id }, g.bag));
        if (!patch) return 'ok';
        const r = await GAS.call('api_updateBag', id, patch, g.version);
        if (r === 'ok') { await this.gasLoad(); return 'ok'; }
        if (r === 'missing') return 'missing';
      }
      return 'busy';
    }
    if (!this.db) { const b = this.local.bags[id]; if (!b) return 'missing'; const patch = fn(Object.assign({ id }, b)); if (patch) { Object.assign(b, patch); this.saveLocal(); } return 'ok'; }
    const ref = this.db.doc('bags/' + id);
    const lease = await ref.acquire({ holder: DEVICE, ttlMs: 8000 });
    if (!lease.acquired) return 'busy';
    const snap = await ref.get();
    if (!snap.exists) return 'missing';
    const patch = fn(Object.assign({ id }, snap.data()));
    if (patch) await ref.update(patch);
    return 'ok';
  },
  async setConfig(cfg) {
    if (this.gas) { await GAS.call('api_setConfig', cfg); await this.gasLoad(); return; }
    if (!this.db) { this.local.config = cfg; this.saveLocal(); return; }
    await this.db.doc('config/main').set(cfg);
  },
};
async function act(fn, okMsg) {
  try { await fn(); if (okMsg) toast(okMsg); return true; }
  catch (e) {
    const code = e && e.code;
    toast(code === 'invalid_argument' ? '저장 권한이 없어요. 공유 메뉴에서 편집 권한을 받아 주세요.' : code === 'quota_exceeded' ? '저장 공간이 다 찼어요.' : code === 'local_failed' ? '이 폰에 저장하지 못했어요. 새로고침하면 사라질 수 있어요.' : code === 'busy' ? '다른 폰에서 같은 모유를 고치는 중이에요. 잠시 후 다시 눌러 주세요.' : '저장하지 못했어요. 잠시 후 다시 눌러 주세요.', true);
    return false;
  }
}
function setEvents(evs) {
  evs.sort((a, b) => a.t - b.t);
  const prevBooted = state.booted;
  for (const e of evs) if (e.type === 'session' && !e.end && !state.seen.has(e.id)) {
    state.seen.add(e.id);
    // ntfy를 쓰면 알림은 서버가 보내므로 이 폰의 소리 알림은 끔 (같은 일로 두 번 울리지 않게)
    if (prevBooted && state.me === 'dad' && e.by !== 'dad' && state.standby && !(state.links && state.links.ntfy) && !inWindow(Date.now(), state.cfg.dadSleep)) alertDad(e);
  }
  state.events = evs; state.booted = true; render();
  if (Object.keys(state.bags).length) reconcileBottles();
}

/* ---------- 아빠 대기 모드 ---------- */
let wakeLock = null, audio = null;
async function lockScreen() { try { wakeLock = await navigator.wakeLock.request('screen'); } catch { wakeLock = null; } }
document.addEventListener('visibilitychange', () => { if (state.standby && document.visibilityState === 'visible') lockScreen(); });
function chime() {
  if (!audio) return;
  const t0 = audio.currentTime;
  [[660, 0], [880, .28], [660, .56]].forEach(([f, d]) => {
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = f; o.type = 'sine'; o.connect(g); g.connect(audio.destination);
    g.gain.setValueAtTime(0.0001, t0 + d); g.gain.exponentialRampToValueAtTime(0.35, t0 + d + .03); g.gain.exponentialRampToValueAtTime(0.0001, t0 + d + .25);
    o.start(t0 + d); o.stop(t0 + d + .27);
  });
}
function alertDad(e) {
  chime(); try { navigator.vibrate && navigator.vibrate([200, 100, 200]); } catch {}
  toast('엄마가 ' + (e.baby ? NAME(e.baby) + ' ' : '') + KIND[e.kind].label + '을 시작했어요. 물 한 컵 챙겨 주세요.', true, 12000);
}

/* ---------- 토스트·시트 ---------- */
let toastTimer;
function toast(msg, alert, ms, undo) {
  const el = $('#toast'); el.textContent = msg; el.className = alert ? 'alert-t' : ''; el.hidden = false;
  if (undo) { const b = document.createElement('button'); b.className = 'undo'; b.textContent = '되돌리기'; b.addEventListener('click', () => { el.hidden = true; undo(); }); el.appendChild(b); }
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.hidden = true; }, ms || 2400);
}
function openSheet(html, bind) {
  $('#toast').hidden = true;
  $('#panel').innerHTML = html; $('#sheet').hidden = false; $('#panel').scrollTop = 0;
  if (bind) bind($('#panel'));
}
function closeSheet() { $('#sheet').hidden = true; $('#panel').innerHTML = ''; render(); }
$('#sheet').addEventListener('click', e => { if (e.target.closest('[data-close]')) closeSheet(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#sheet').hidden) closeSheet(); });
function sheetHead(title, sub) { return '<header><div><h3>' + title + '</h3>' + (sub ? '<p>' + sub + '</p>' : '') + '</div><button class="x" data-close="1" aria-label="닫기">' + icon('x') + '</button></header>'; }
function chips(name, opts, val) {
  return '<div class="chips" data-chips="' + name + '">' + opts.map(([v, l]) => '<button type="button" data-v="' + esc(v) + '" aria-pressed="' + (String(v) === String(val)) + '">' + esc(l) + '</button>').join('') + '</div>';
}
function bindChips(root, name, onPick) {
  root.querySelectorAll('[data-chips="' + name + '"] button').forEach(b => b.addEventListener('click', () => {
    root.querySelectorAll('[data-chips="' + name + '"] button').forEach(x => x.setAttribute('aria-pressed', x === b));
    onPick(b.dataset.v);
  }));
}

/* ---------- 기록 동작 ---------- */
const by = () => state.me || 'dad';
// 진행 중인 수유: 4시간 안에 시작해 아직 안 끝난 것 (둘이 같이 직수하면 두 개)
const openSessions = () => { const now = Date.now(); return state.events.filter(e => isOpen(e, now)).sort((a, b) => b.t - a.t); };
const staleSessions = () => { const now = Date.now(); return state.events.filter(e => isStale(e, now)).sort((a, b) => b.t - a.t); };
// 쪽 구간: segs=[{side,t}] (수유 중 반대쪽으로 바꾸면 하나씩 늘어남). 예전 기록은 side 하나
const segsOf = e => (e.segs && e.segs.length ? e.segs : [{ side: e.side, t: e.t }]);
const curSide = e => segsOf(e)[segsOf(e).length - 1].side;
function sideTimes(e) {
  if (e.kind === 'pump') return [];
  const s = segsOf(e), end = e.end || Date.now();
  return s.map((x, i) => ({ side: x.side, ms: Math.max(0, (i + 1 < s.length ? s[i + 1].t : end) - x.t) }));
}
function splitText(e) {
  const st = sideTimes(e).filter(x => x.ms >= 30e3);
  if (st.length < 2) return '';
  return st.map(x => (x.side === 'L' ? '왼' : '오') + ' ' + Math.max(1, Math.round(x.ms / 60000))).join(' → ');
}
// 다음 쪽: 엄마 가슴 기준 (어느 아기든) 지난 직수에서 덜 먹인 쪽
function suggestSide() {
  const last = state.events.filter(e => isNurse(e) && e.side && e.side !== 'B').sort((a, b) => b.t - a.t)[0];
  if (!last) return 'L';
  const tot = { L: 0, R: 0 };
  for (const x of sideTimes(last)) if (x.side === 'L' || x.side === 'R') tot[x.side] += x.ms;
  if (tot.L === tot.R) return OTHER[curSide(last)] || 'L';
  return tot.L < tot.R ? 'L' : 'R';
}
function switchSide(e) {
  const now = Date.now(), to = OTHER[curSide(e)] || 'L';
  return act(() => Store.patchEvent(e, { segs: segsOf(e).concat({ side: to, t: now }) }), SIDE_KO[to] + '으로 바꿨어요');
}
const feedDesc = e => e.type === 'bottle' ? '젖병 ' + (e.milk === 'ebm' ? '모유 ' : '분유 ') + e.ml + 'ml' : (splitText(e) ? '양쪽 직수 (' + splitText(e) + ')' : kindDesc(e.kind, curSide(e)));
// 먼저 먹일 아기: 다음 수유 시각이 더 이른 쪽 (기록이 없으면 null)
function dueFirst(now) {
  const d = BABIES.map(b => ({ b, n: nextFeed(state.events, state.cfg, b, now) })).filter(x => x.n.due);
  return d.length ? d.sort((a, b) => a.n.due - b.n.due)[0].b : null;
}
function startSession(kind, baby) {
  const t = Date.now(), side = state.side || suggestSide(), who = state.me || 'mom';
  state.side = null;
  if (kind === 'pump') return act(() => Store.addEvent({ type: 'session', kind, baby: null, side: 'B', t, end: null, by: who }));
  if (baby === 'both') {
    // 둘이 같이 직수: 아기마다 한쪽씩, 기록도 아기마다 하나씩
    return act(async () => {
      await Store.addEvent({ type: 'session', kind: 'nurse', baby: 'D', side, t, end: null, by: who, tandem: true });
      await Store.addEvent({ type: 'session', kind: 'nurse', baby: 'S', side: OTHER[side], t, end: null, by: who, tandem: true });
    }, '둘이 같이 직수를 시작했어요');
  }
  return act(() => Store.addEvent({ type: 'session', kind, baby, side, t, end: null, by: who }));
}
function endSession(e) {
  const handoff = e.kind === 'nurse' ? '' : state.mode === 'db' ? ' 유축분 처리는 아빠 할 일로 넘겼어요.' : '';
  const night = isNight(Date.now()) && e.kind !== 'pump' ? ' 등 대고, 아기 침대로.' : '';
  return act(() => Store.patchEvent(e, { end: Date.now(), endBy: state.me || 'mom' }), (e.kind === 'pump' ? '양쪽 유축' : NAME(e.baby) + ' ' + feedDesc(e)) + ' 기록했어요.' + night + handoff);
}
function offerUndo(label, fn) { state.undos = (state.undos || []).concat({ label, fn, until: Date.now() + 30000 }); render(); setTimeout(render, 30100); }
async function cancelSession(e) {
  if (await act(() => Store.patchEvent(e, { deleted: true }))) offerUndo('기록을 취소했어요', () => Store.patchEvent(e, { deleted: false }));
}
function undoBar() {
  state.undos = (state.undos || []).filter(x => Date.now() < x.until);
  const u = state.undos[state.undos.length - 1];
  if (!u) return '';
  const more = state.undos.length - 1;
  return '<div class="alert info">' + icon('swap') + '<div style="flex:1"><b>' + esc(u.label) + '</b>' + (more ? '<span>되돌릴 수 있는 기록이 ' + more + '개 더 있어요</span>' : '') + '</div><button class="sbtn" id="undo">되돌리기</button></div>';
}
function quickDiaper(wet, stool) { const b = state.baby; return act(() => Store.addEvent({ type: 'diaper', baby: b, wet, stool, t: Date.now(), by: by() }), NAME(b) + ' 기저귀(' + (wet && stool ? '소변+대변' : wet ? '소변' : '대변') + ')를 기록했어요'); }
function washDone(n) { return act(() => Store.addEvent({ type: 'wash', sets: n, t: Date.now(), by: by() }), '세척을 기록했어요'); }
// 아기 고르기 (빠른 기록·젖병의 기본 아기). 폰마다 기억
function babySeg(cls) {
  return '<div class="seg babyseg ' + (cls || '') + '" role="group" aria-label="어느 아기">' + BABIES.map(b => '<button data-pickbaby="' + b + '" aria-pressed="' + (state.baby === b) + '">' + face(b) + esc(NAME(b)) + '</button>').join('') + '</div>';
}
function setBaby(b) { if (BABIES.includes(b)) { state.baby = b; ls.set('tf.baby', b); } }
/* ---------- 시트: 유축분 처리 ---------- */
function processSheet(e) {
  let L = Number(e.mlL) || 0, R = Number(e.mlR) || 0, dest = state.cfg.defaultDest === 'fridge' ? 'fridge' : 'freezer';
  const ob = e.bagId && state.bags[e.bagId];
  let destTouched = false;
  if (ob) dest = (ob.state === 'fridge' || ob.state === 'freezer') ? ob.state : '';  // 해동·먹임·버림은 아무것도 고르지 않음
  const html = sheetHead('유축한 양을 적어 주세요', fmtT(e.t) + ' ' + KIND[e.kind].label + ' · ' + fmtDur((e.end || Date.now()) - e.t) + ' · 젖병 눈금을 보고 입력해요') +
    '<div class="grid2">' +
    '<div class="plain"><p class="lab">왼쪽 ml</p><div class="stepper"><button data-s="L-" aria-label="왼쪽 10ml 빼기">−</button><output id="oL">' + L + '</output><button data-s="L+" aria-label="왼쪽 10ml 더하기">+</button></div></div>' +
    '<div class="plain"><p class="lab">오른쪽 ml</p><div class="stepper"><button data-s="R-" aria-label="오른쪽 10ml 빼기">−</button><output id="oR">' + R + '</output><button data-s="R+" aria-label="오른쪽 10ml 더하기">+</button></div></div></div>' +
    '<p>합계 <b id="oT">' + (L + R) + 'ml</b> · 봉투에 적을 코드 <span class="code">' + bagCode(e.end || e.t) + '</span></p>' +
    '<p class="lab">어디에 둘까요?</p>' + chips('dest', [['fridge', '냉장 · 4일 안에 먹일 것'], ['freezer', '냉동 · 모아 둘 것']], dest) +
    '<p class="xs muted">봉투에 코드·ml를 적어요. 냉동은 납작하게 눕혀 얼리면 해동이 빨라요. 두 아이가 같이 먹는 모유예요.</p>' +
    '<button class="btn" id="save">저장하기</button>';
  openSheet(html, root => {
    const upd = () => { root.querySelector('#oL').textContent = L; root.querySelector('#oR').textContent = R; root.querySelector('#oT').textContent = (L + R) + 'ml'; };
    root.querySelectorAll('[data-s]').forEach(b => b.addEventListener('click', () => {
      const s = b.dataset.s, d = s[1] === '+' ? 10 : -10;
      if (s[0] === 'L') L = Math.max(0, L + d); else R = Math.max(0, R + d); upd();
    }));
    bindChips(root, 'dest', v => { dest = v; destTouched = true; });
    const old = e.bagId ? state.bags[e.bagId] : null;      // 다시 고치는 경우: 같은 팩을 갱신
    const prevTotal = sessionMl(e);
    const newBagId = uid();                                  // 재시도해도 같은 id → 중복 없음
    root.querySelector('#save').addEventListener('click', async () => {
      const total = L + R, now = Date.now();
      if (!old && total > 0 && !dest) { toast('어디에 둘지 골라 주세요', true); return; }
      const ok = await act(async () => {
        const bagId = old ? old.id : (total > 0 ? newBagId : null);
        if (old) {
          // 팩의 현재 양에 '고친 만큼'만 더하고 뺌 (일부 쓴 팩의 남은 양을 원래 양으로 덮어쓰지 않음)
          const diff = total - prevTotal;
          const r = await Store.updateBagLocked(old.id, cur => {
            const patch = { ml: Math.max(0, (Number(cur.ml) || 0) + diff) };
            if (destTouched && (cur.state === 'fridge' || cur.state === 'freezer') && dest) { patch.state = dest; patch.stateAt = now; }
            if (patch.ml === 0 && ACTIVE.includes(cur.state)) { patch.state = 'discard'; patch.stateAt = now; }
            return patch;
          });
          if (r === 'busy') throw { code: 'busy' };
        } else if (bagId) {
          await Store.setBag({ id: bagId, code: bagCode(e.end || e.t), ml: total, pumpedAt: e.end || e.t, state: dest, stateAt: now, sessionId: e.id, by: by() });
        }
        await Store.patchEvent(e, { mlL: L, mlR: R, processed: true, procBy: by(), bagId });
      }, total + 'ml를 저장했어요');
      if (ok) closeSheet();
    });
  });
}
/* ---------- 시트: 젖병·수유 계획·잊은 기록·체중 ---------- */
/* ---------- 시트: 젖병 (아기·종류·양을 직접 골라야 저장. 미리 고른 값 없음) ---------- */
function bottleSheet() {
  let baby = state.baby, ml = null, milk = null;
  const evId = uid();
  const draw = root => {
    const pl = feedPlan(state.events, state.cfg, baby), inv = inventory(state.bags, state.cfg, Date.now());
    root.querySelector('#plan').innerHTML = bub('bottle', baby === 'S' ? 'boy' : 'girl') + '<div><b>' + esc(NAME(baby)) + ' 1회 ' + (pl.mlSet ? '계획' : '참고') + ' ' + pl.ml + 'ml</b><span>' + (pl.mlSet ? '설정한 계획' : '체중 ' + n0(pl.g) + 'g 기준 (하루 ' + pl.guide.dayMin + '~' + pl.guide.dayMax + 'ml ÷ ' + pl.perDay + '회)') + (pl.note ? ' · ' + esc(pl.note) : '') + '</span></div>';
    const pk = milk === 'ebm' && ml > 0 ? pickBags(state.bags, state.cfg, Date.now(), ml) : null;
    root.querySelector('#stock').textContent = inv.total ? '보관 모유 ' + n0(inv.total) + 'ml' + (pk && pk.length ? ' · ' + pk.map(p => STATE_KO[p.state] + ' ' + p.code + '에서 ' + p.use + 'ml').join(', ') : '') : '보관 모유 없음';
    root.querySelector('#short').hidden = !(pk && pk.short);
    if (pk && pk.short) root.querySelector('#short b').textContent = '보관분이 ' + pk.short + 'ml 모자라요';
    const btn = root.querySelector('#save');
    btn.disabled = !(ml > 0 && milk);
    btn.textContent = ml > 0 && milk ? NAME(baby) + ' ' + (milk === 'ebm' ? '모유 ' : '분유 ') + ml + 'ml 기록하기' : !milk ? '준 것을 골라 주세요' : '준 양을 골라 주세요';
  };
  const html = sheetHead('젖병을 줘요', '세워 안고, 젖병은 수평에 가깝게, 중간중간 쉬어 가며 (페이스드 피딩)') +
    '<p class="lab">누구에게</p>' + chips('baby', BABIES.map(b => [b, NAME(b)]), baby) +
    '<div id="plan" class="verdict ebm"></div>' +
    '<p class="lab">실제로 준 것</p>' + chips('milk', [['ebm', '모유'], ['formula', '분유']], '') +
    '<p class="lab">실제로 준 양 (ml)</p>' + chips('ml', [20, 30, 40, 50, 60, 70, 80, 90, 100, 120].map(v => [v, v]), '') +
    '<label class="f">목록에 없으면 직접 적기<input id="mlx" inputmode="numeric" pattern="[0-9]*" placeholder="예: 75"></label>' +
    '<p class="xs muted" id="stock"></p>' +
    '<div class="alert info" id="short" hidden>' + icon('alert') + '<div><b></b><span>막 짠 모유를 바로 줬다면 그대로 기록하세요. 보관분에서는 있는 만큼만 빼요.</span></div></div>' +
    '<p class="xs muted">배부름 신호(입을 떼고 손이 풀림)가 보이면 남겨도 괜찮아요. 남긴 모유는 다음 수유에 다시 쓰지 않아요.</p>' +
    '<button class="btn" id="save" disabled>준 것을 골라 주세요</button>';
  openSheet(html, root => {
    draw(root);
    bindChips(root, 'baby', v => { baby = v; draw(root); });
    bindChips(root, 'ml', v => { ml = Number(v); root.querySelector('#mlx').value = ''; draw(root); });
    bindChips(root, 'milk', v => { milk = v; draw(root); });
    root.querySelector('#mlx').addEventListener('input', ev => {
      const x = Number(ev.target.value); ml = x > 0 && x < 400 ? x : null;
      root.querySelectorAll('[data-chips="ml"] button').forEach(c => c.setAttribute('aria-pressed', 'false')); draw(root);
    });
    let plan = null, busy = false;
    root.querySelector('#save').addEventListener('click', async () => {
      if (!(ml > 0 && milk) || busy) return;
      // 첫 클릭에서 '어느 팩에서 얼마나'를 정해 두고, 재시도해도 같은 계획을 씀 (두 번 차감 방지)
      if (!plan || plan.ml !== ml || plan.milk !== milk || plan.baby !== baby) plan = { ml, milk, baby, t: Date.now(), patches: milk === 'ebm' ? pickBags(state.bags, state.cfg, Date.now(), ml) : [] };
      busy = true; let deferred = false; const btn = root.querySelector('#save'); btn.disabled = true;
      const ok = await act(async () => {
        const ev = { id: evId, type: 'bottle', baby, ml, milk, bagIds: plan.patches.map(p => p.id), t: plan.t, by: by() };
        if (plan.patches.length) { ev.plan = plan.patches.map(p => ({ id: p.id, use: p.use })); ev.applied = false; }
        reconciled.add(evId);   // 지금 이 시트가 직접 반영하는 중: 자동 반영과 겹치지 않게
        await Store.addEvent(ev);
        deferred = !(await applyBottlePlan(ev));
      }, null);
      if (ok) { setBaby(baby); toast(NAME(baby) + ' ' + (milk === 'ebm' ? '모유' : '분유') + ' ' + ml + 'ml를 기록했어요' + (deferred ? '. 팩 차감은 잠시 뒤 자동으로 반영돼요' : plan.patches.short ? ' (보관분에서 ' + (ml - plan.patches.short) + 'ml만 뺐어요)' : '')); }
      if (ok && deferred) reconciled.delete(evId);
      busy = false;
      if (ok) closeSheet(); else { reconciled.delete(evId); draw(root); }
    });
  });
}
async function applyBottlePlan(ev) {
  if (!ev.plan || ev.applied) return true;
  const now = Date.now();
  for (const p of ev.plan) {
    // 잠금 안에서 최신 팩 값을 읽고, 이 젖병 표시가 없을 때만 지금 남은 양에서 뺌
    const r = await Store.updateBagLocked(p.id, b => {
      if (b.used && b.used[ev.id]) return null;                       // 이미 이 젖병만큼 뺐음
      const used = Object.assign({}, b.used, { [ev.id]: p.use });
      if (!ACTIVE.includes(b.state)) return { used };                  // 그사이 다 쓰거나 버린 팩은 표시만
      const left = (Number(b.ml) || 0) - p.use;
      return left > 0
        ? { used, ml: left, state: b.state === 'freezer' ? 'thawed' : b.state, stateAt: b.state === 'freezer' ? now : (b.stateAt || now) }
        : { used, state: 'used', stateAt: now, usedFor: ev.baby };
    });
    if (r !== 'ok') return false;                                     // 다른 폰이 고치는 중이거나 팩이 아직 없음 → 나중에 다시
  }
  await Store.patchEvent(ev, { applied: true });
  return true;
}
const reconciled = new Set();
function planShortcutBottles() {
  if (state.me !== 'dad') return;                       // 한 기기에서만 계획 (두 폰이 서로 다른 팩을 고르지 않게)
  for (const e of state.events) if (e.type === 'bottle' && e.milk === 'ebm' && !e.plan && e.applied === false && e.src && e.src !== 'web' && !reconciled.has('p' + e.id)) {
    reconciled.add('p' + e.id);
    const pl = pickBags(state.bags, state.cfg, e.t, e.ml).map(p => ({ id: p.id, use: p.use }));
    Store.patchEvent(e, pl.length ? { plan: pl } : { applied: true, short: e.ml }).catch(() => reconciled.delete('p' + e.id));
  }
}
function reconcileBottles() {
  planShortcutBottles();
  // 기록은 됐는데 팩 차감이 중간에 실패한 젖병(7일 이내)을 다시 반영. 팩마다 이 젖병 표시(used)를 보므로 여러 번 해도 한 번만 빠짐
  for (const e of state.events) if (e.type === 'bottle' && e.plan && e.applied === false && Date.now() - e.t < 7 * DAY && !reconciled.has(e.id)) {
    reconciled.add(e.id); applyBottlePlan(e).then(done => { if (!done) { reconciled.delete(e.id); setTimeout(reconcileBottles, 30000); } }, () => reconciled.delete(e.id));
  }
}

/* ---------- 시트: 아이별 수유 계획 ---------- */
function planSheet(baby) {
  const pl = feedPlan(state.events, state.cfg, baby);
  let ml = pl.ml, gap = pl.gapH, mlTouched = pl.mlSet;
  openSheet(sheetHead(NAME(baby) + ' 수유 계획', '소아과·퇴원 때 들은 양과 간격을 적어요. 비워 두면 체중 기준으로 계산해요') +
    '<p class="lab">한 번에 (젖병 기준 ml)</p><div class="stepper"><button data-s="-" aria-label="5ml 빼기">−</button><output id="pm">' + ml + '</output><button data-s="+" aria-label="5ml 더하기">+</button></div>' +
    '<p class="xs muted">체중 ' + n0(pl.g) + 'g 기준 참고: 1회 ' + pl.guide.perMin + '~' + pl.guide.perMax + 'ml, 하루 ' + pl.guide.dayMin + '~' + pl.guide.dayMax + 'ml (책·몸무게 × 120~150ml)</p>' +
    '<p class="lab">몇 시간마다 (시작 → 다음 시작)</p>' + chips('gap', [2, 2.5, 3, 3.5, 4].map(v => [v, v + '시간']), gap) +
    '<label class="f">메모 (분유 종류, 의사 말)<input id="pnote" value="' + esc(pl.note) + '" placeholder="예: 퇴원 시 1회 60ml, 3시간"></label>' +
    '<div class="row2"><button class="btn gray" id="auto">체중 기준으로 되돌리기</button><button class="btn" id="save">저장하기</button></div>', root => {
    const upd = () => { root.querySelector('#pm').textContent = ml; };
    root.querySelectorAll('[data-s]').forEach(b => b.addEventListener('click', () => { ml = Math.max(5, ml + (b.dataset.s === '+' ? 5 : -5)); mlTouched = true; upd(); }));
    bindChips(root, 'gap', v => { gap = Number(v); });
    const save = async auto => {
      const plan = Object.assign({}, state.cfg.plan);
      plan[baby] = { ml: auto ? null : (mlTouched ? ml : null), gapH: gap, note: root.querySelector('#pnote').value.trim() };
      const cfg = Object.assign({}, state.cfgRaw || {}, { plan });
      if (await act(() => Store.setConfig(cfg), NAME(baby) + ' 계획을 저장했어요')) closeSheet();
    };
    root.querySelector('#save').addEventListener('click', () => save(false));
    root.querySelector('#auto').addEventListener('click', () => save(true));
  });
}

/* ---------- 시트: 끝내는 걸 잊은 수유 (4시간 넘게 진행 중) ----------
 * 끝난 시각은 짐작하지 않고 고르게 한다. 모르면 지우기. */
function staleSheet(e) {
  const opts = [10, 15, 20, 30, 45].map(m => [m, m + '분']);
  let mins = null;
  openSheet(sheetHead('끝내는 걸 잊은 기록', fmtMD(e.t) + ' ' + fmtT(e.t) + ' ' + (e.kind === 'pump' ? '양쪽 유축' : NAME(e.baby) + ' ' + kindDesc(e.kind, curSide(e))) + ' · 끝난 시각을 몰라 수유 시간이 비어 있어요') +
    '<p class="lab">얼마나 했나요?</p>' + chips('mins', opts, '') +
    '<button class="btn" id="save" disabled>시간을 골라 주세요</button><button class="btn gray" id="del">모르겠어요 · 기록 지우기</button>', root => {
    bindChips(root, 'mins', v => { mins = Number(v); const b = root.querySelector('#save'); b.disabled = false; b.textContent = mins + '분으로 기록하기 (' + fmtT(e.t + mins * 60e3) + '에 끝)'; });
    root.querySelector('#save').addEventListener('click', async () => { if (mins && await act(() => Store.patchEvent(e, { end: e.t + mins * 60e3, endBy: by(), endGuess: true }), '끝난 시각을 기록했어요')) closeSheet(); });
    root.querySelector('#del').addEventListener('click', async () => { if (await act(() => Store.patchEvent(e, { deleted: true }))) { closeSheet(); offerUndo('기록을 지웠어요', () => Store.patchEvent(e, { deleted: false })); } });
  });
}

/* ---------- 시트: 체중·엄마 상태·메모 ---------- */
function weightSheet(baby) {
  let where = 'home';
  const wid = uid();
  openSheet(sheetHead(NAME(baby) + ' 체중을 적어 주세요', '같은 체중계로, 수유 전·기저귀 벗고 재면 추세가 정확해요') +
    '<label class="f">체중 (g)<input id="g" inputmode="numeric" pattern="[0-9]*" placeholder="예: 3200"></label>' +
    '<p class="lab">어디서 쟀나요?</p>' + chips('where', [['home', '집'], ['clinic', '소아과'], ['nicu', '병원']], where) +
    '<div class="grid2"><label class="f">키 cm (검진 때만)<input id="len" inputmode="decimal" placeholder="선택"></label><label class="f">머리둘레 cm (검진 때만)<input id="hc" inputmode="decimal" placeholder="선택"></label></div>' +
    '<button class="btn" id="save">기록하기</button>', root => {
    bindChips(root, 'where', v => { where = v; });
    root.querySelector('#g').focus();
    root.querySelector('#save').addEventListener('click', async () => {
      const g = Number(root.querySelector('#g').value);
      if (!(g > 1000 && g < 10000)) { toast('그램 단위로 적어 주세요 (예: 3200)', true); return; }
      const len = Number(root.querySelector('#len').value), hc = Number(root.querySelector('#hc').value);
      const ev = { id: wid, type: 'weight', baby, g, where, t: Date.now(), by: by() };
      if (len > 30 && len < 90) ev.lengthCm = len;
      if (hc > 25 && hc < 50) ev.hcCm = hc;
      if (await act(() => Store.addEvent(ev), NAME(baby) + ' ' + n0(g) + 'g을 기록했어요')) closeSheet();
    });
  });
}
/* ---------- 시트: 엄마 상태·메모 ---------- */
function momSheet() {
  let pain = '', breast = 'ok', e10 = '';
  const mid = uid();
  openSheet(sheetHead('엄마 몸 상태를 적어요', '아는 칸만 채워도 돼요. K-EPDS는 보건소·국가정신건강정보포털의 공식 문항으로 하고 점수만 적어요') +
    '<p class="lab">수유할 때 통증 (0–10)</p>' + chips('pain', [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(v => [v, v]), pain) +
    '<div class="grid2"><label class="f">체온 °C<input id="temp" inputmode="decimal" placeholder="36.8"></label><label class="f">K-EPDS 총점<input id="epds" inputmode="numeric" placeholder="0–30"></label></div>' +
    '<p class="lab">가슴 상태</p>' + chips('breast', [['ok', '괜찮아요'], ['firm', '뭉쳤어요'], ['red', '붉고 아파요']], breast) +
    '<p class="lab">K-EPDS 10번 문항(자해 생각) 점수</p>' + chips('e10', [[0, '0'], [1, '1'], [2, '2'], [3, '3']], e10) +
    '<div class="alert now" id="e10w" hidden>' + icon('alert') + '<div><b>오늘 바로 연락하세요: 109 (24시간)</b><span>위급하면 119. 10번 문항이 1점 이상이면 총점과 상관없이 바로 도움을 받아요.</span></div></div>' +
    '<button class="btn" id="save">기록하기</button>', root => {
    bindChips(root, 'pain', v => { pain = Number(v); });
    bindChips(root, 'breast', v => { breast = v; });
    bindChips(root, 'e10', v => { e10 = Number(v); root.querySelector('#e10w').hidden = !(e10 >= 1); });
    root.querySelector('#save').addEventListener('click', async () => {
      const temp = root.querySelector('#temp').value.trim(), epds = root.querySelector('#epds').value.trim();
      const ev = { id: mid, type: 'momcheck', t: Date.now(), by: by(), breast };
      if (pain !== '') ev.pain = pain;
      if (temp) ev.temp = Number(temp);
      if (epds) ev.epds = Number(epds);
      if (e10 !== '') ev.epds10 = e10;
      if (await act(() => Store.addEvent(ev), '엄마 상태를 기록했어요')) closeSheet();
    });
  });
}
function noteSheet() {
  const nid = uid();
  openSheet(sheetHead('메모를 남겨요', '소아과에서 들은 말, 바뀐 점, 아내가 한 말 등') + '<textarea id="txt" rows="4"></textarea><button class="btn" id="save">저장하기</button>', root => {
    root.querySelector('#txt').focus();
    root.querySelector('#save').addEventListener('click', async () => {
      const text = root.querySelector('#txt').value.trim(); if (!text) return closeSheet();
      if (await act(() => Store.addEvent({ id: nid, type: 'note', text, t: Date.now(), by: by() }), '메모를 저장했어요')) closeSheet();
    });
  });
}
function addSheet() {
  const item = (q, ic, tone, t, d) => '<button class="li" data-add="' + q + '">' + bub(ic, tone) + '<span class="tx"><span class="t">' + t + '</span><span class="d">' + d + '</span></span>' + icon('chev', 'chev') + '</button>';
  openSheet(sheetHead('무엇을 기록할까요?') + '<div>' +
    item('weightD', 'scale', 'girl', NAME('D') + ' 체중', '집·소아과에서 잰 체중') +
    item('weightS', 'scale', 'boy', NAME('S') + ' 체중', '집·소아과에서 잰 체중') +
    item('planD', 'clip', 'girl', NAME('D') + ' 수유 계획', '1회 양·간격') +
    item('planS', 'clip', 'boy', NAME('S') + ' 수유 계획', '1회 양·간격') +
    item('mom', 'heart', 'red', '엄마 몸 상태', '통증·체온·가슴·K-EPDS') +
    item('note', 'note', '', '메모', '의사 말, 바뀐 점') +
    item('startD', 'nurse', 'girl', '엄마 대신 시작: ' + NAME('D') + ' 직수', '엄마가 부탁할 때') +
    item('startS', 'nurse', 'boy', '엄마 대신 시작: ' + NAME('S') + ' 직수', '') +
    item('startP', 'pump', 'violet', '엄마 대신 시작: 유축만', '') +
    '</div>', root => {
    root.querySelectorAll('[data-add]').forEach(b => b.addEventListener('click', () => {
      const a = b.dataset.add;
      if (a === 'weightD' || a === 'weightS') weightSheet(a.slice(-1)); else if (a === 'planD' || a === 'planS') planSheet(a.slice(-1));
      else if (a === 'mom') momSheet(); else if (a === 'note') noteSheet();
      else { closeSheet(); startSession(a === 'startP' ? 'pump' : 'nurse', a === 'startP' ? null : a.slice(-1)); }
    }));
  });
}
function bagSheet(b) {
  const x = bagExpiry(b, state.cfg);
  const opts = [];
  if (b.state === 'fridge') opts.push(['freezer', '냉동하기', 'snow', 'blue']);
  if (b.state === 'freezer') opts.push(['thawed', '냉장 해동 시작', 'fridge', 'blue']);
  for (const k of BABIES) opts.push(['used' + k, NAME(k) + '에게 먹였어요', 'bottle', k === 'S' ? 'boy' : 'girl']);
  opts.push(['discard', '버렸어요', 'alert', 'red']);
  openSheet(sheetHead('<span class="code">' + esc(b.code) + '</span> ' + b.ml + 'ml', STATE_KO[b.state] + (x ? ' · ' + fmtMD(x) + ' ' + fmtT(x) + '까지' : '')) +
    '<div>' + opts.map(([v, l, ic, tone]) => '<button class="li" data-to="' + v + '">' + bub(ic, tone) + '<span class="tx"><span class="t">' + esc(l) + '</span></span>' + icon('chev', 'chev') + '</button>').join('') + '</div>', root => {
    root.querySelectorAll('[data-to]').forEach(btn => btn.addEventListener('click', async () => {
      const v = btn.dataset.to, now = Date.now(), to = v.startsWith('used') ? 'used' : v, baby = v.startsWith('used') ? v.slice(-1) : null;
      if (await act(async () => {
        await Store.patchBag(b.id, baby ? { state: 'used', stateAt: now, usedFor: baby } : { state: to, stateAt: now });
        if (baby) await Store.addEvent({ type: 'bottle', baby, ml: b.ml, milk: 'ebm', bagIds: [b.id], t: now, by: by() });
      }, baby ? NAME(baby) + ' 모유 ' + b.ml + 'ml를 기록했어요' : STATE_KO[to] + '(으)로 바꿨어요')) closeSheet();
    }));
  });
}
function eventSheet(e) {
  const now = Date.now();
  const vol = e.type === 'session' && e.end && e.kind !== 'nurse';
  const swap = BABIES.includes(e.baby) && ['session', 'bottle', 'diaper', 'sleep', 'cry', 'calm'].includes(e.type) && !(e.type === 'session' && e.kind === 'pump');
  const other = e.baby === 'D' ? 'S' : 'D';
  const row = (id, ic, tone, t, d) => '<button class="li" id="' + id + '">' + bub(ic, tone) + '<span class="tx"><span class="t">' + t + '</span>' + (d ? '<span class="d">' + d + '</span>' : '') + '</span>' + icon('chev', 'chev') + '</button>';
  openSheet(sheetHead(esc(describe(e)), fmtMD(e.t) + ' ' + fmtT(e.t) + ' · ' + (e.by === 'mom' ? '엄마' : e.by === 'dad' ? '아빠' : esc(e.by)) + '가 기록' + (e.endGuess ? ' · 끝난 시각은 나중에 고름' : '')) +
    '<div>' + (isStale(e, now) ? row('stale', 'clock', 'amber', '끝난 시각 고르기', '4시간 넘게 진행 중으로 남아 있어요') : '') +
    (swap ? row('swapb', 'swap', '', NAME(other) + ' 기록으로 바꾸기', '아기를 잘못 골랐을 때') : '') +
    (e.type === 'session' && e.kind !== 'pump' && e.end ? row('tw', 'scale', e.baby === 'S' ? 'boy' : 'girl', '수유 전후 체중 ' + (e.preG ? '고치기 (약 ' + (e.postG - e.preG) + 'ml)' : '적기'), '신생아 체중계로 잰 값. 1g ≈ 1ml') : '') +
    (vol ? row('vol', 'pump', 'violet', '유축한 양 ' + (e.processed ? '고치기' : '적기'), '') : '') +
    row('del', 'alert', 'red', '이 기록 지우기', '') + '</div>', root => {
    const on = (id, fn) => { const el = root.querySelector('#' + id); if (el) el.addEventListener('click', fn); };
    on('stale', () => staleSheet(e));
    on('swapb', async () => { if (await act(() => Store.patchEvent(e, { baby: other }), NAME(other) + ' 기록으로 바꿨어요')) closeSheet(); });
    on('vol', () => processSheet(e));
    on('tw', () => testWeighSheet(e));
    on('del', async () => { if (await act(() => Store.patchEvent(e, { deleted: true }))) { closeSheet(); offerUndo('기록을 지웠어요', () => Store.patchEvent(e, { deleted: false })); } });
  });
}
function testWeighSheet(e) {
  openSheet(sheetHead('수유 전후 체중', fmtT(e.t) + ' ' + feedDesc(e) + ' · 같은 체중계로, 같은 옷·기저귀 그대로 재요') +
    '<div class="grid2"><label class="f">수유 전 (g)<input id="pre" inputmode="numeric" value="' + (e.preG || '') + '" placeholder="2800"></label><label class="f">수유 후 (g)<input id="post" inputmode="numeric" value="' + (e.postG || '') + '" placeholder="2836"></label></div>' +
    '<p id="tws" class="small"></p>' +
    '<p class="xs muted">아기를 안고 어른 체중계로 재는 방법은 오차가 커서(보통 100g 단위) 신생아에게는 맞지 않아요. 2~10g 단위 신생아 체중계를 쓰세요.</p>' +
    '<button class="btn" id="save">저장하기</button>', root => {
    const upd = () => { const a = Number(root.querySelector('#pre').value), b = Number(root.querySelector('#post').value); root.querySelector('#tws').textContent = a > 1000 && b > 1000 ? '먹은 양 약 ' + (b - a) + 'ml' : ''; };
    root.querySelectorAll('input').forEach(i => i.addEventListener('input', upd)); upd();
    root.querySelector('#save').addEventListener('click', async () => {
      const a = Number(root.querySelector('#pre').value), b = Number(root.querySelector('#post').value);
      if (!(a > 1000 && b > 1000 && b - a > -50 && b - a < 300)) { toast('그램 단위로 두 값을 적어 주세요', true); return; }
      if (await act(() => Store.patchEvent(e, { preG: a, postG: b }), '먹은 양 약 ' + (b - a) + 'ml를 기록했어요')) closeSheet();
    });
  });
}
/* ---------- 아기가 울 때: 확인 순서 + 잠시 쉬기 + 연락 기준 ----------
 * 출처: CDC 흔들린 아이(학대성 머리 손상) 예방 안내(안전한 곳에 눕히고 5~10분마다 확인),
 * PURPLE 울음 교육(생후 2주쯤 늘어 2개월 무렵 가장 많음), AAP 발열 영아 지침(3개월 미만 38.0℃),
 * 기존 위험 신호 기준표. 앱은 순서만 보여주고 판단은 부모·의료진이 한다. */
function crySheet(baby) {
  const now = Date.now(); baby = BABIES.includes(baby) ? baby : state.baby;
  const lastOf = pred => state.events.filter(pred).sort((a, b) => b.t - a.t)[0] || null;
  const lf = lastFeed(state.events, baby, now), ld = lastOf(e => e.type === 'diaper' && e.baby === baby);
  const sl = lastOf(e => e.type === 'sleep' && e.end && e.baby === baby);
  const ep = cryEpisode(state.events, now);
  const step = (no, t, d) => '<div class="step"><span class="no">' + no + '</span><div><b>' + t + '</b><span>' + d + '</span></div></div>';
  const calm = [['feed', '먹여서'], ['diaper', '기저귀'], ['sleep', '재워서'], ['hold', '안아줘서'], ['unknown', '모름']];
  openSheet(sheetHead('아기가 울 때', (ep ? ep.minutes + '분째 울고 있어요 · ' : '') + '위에서부터 하나씩 확인해요') +
    chips('cb', BABIES.map(b => [b, NAME(b)]), baby) +
    '<div class="steps">' +
    step(1, '배고픈가요?', '입을 찾거나 손을 빨면 먹이기. ' + esc(NAME(baby)) + ' 마지막 수유 ' + (lf ? fmtAgo(lf.end || lf.t) : '기록 없음')) +
    step(2, '기저귀', '마지막 교체 ' + (ld ? fmtAgo(ld.t) : '기록 없음')) +
    step(3, '체온 재기', '<b style="display:inline;color:var(--crit)">38.0℃ 이상이면 바로 응급실</b> (생후 3개월 미만)') +
    step(4, '덥거나 춥지 않나요?', '목 뒤를 만져 땀이 나면 한 겹 벗기기. 모자·두꺼운 이불은 빼기') +
    step(5, '트림', '세워 안고 등을 쓸어 주기') +
    step(6, '졸린가요?', (sl ? '깬 지 ' + fmtAgo(sl.end).replace(' 전', '') + '. ' : '') + '어둡고 조용하게, 안아서 천천히 토닥이기. 흔들지 않기') +
    '</div>' +
    '<div class="alert info">' + icon('heart') + '<div><b>그래도 안 그치고 내가 지치면</b><span>아기를 등 대고 아기 침대에 눕히고 방을 나와 5~10분 쉬어도 괜찮아요. 우는 건 아기를 다치게 하지 않지만, <b style="display:inline">흔들면 크게 다칠 수 있어요.</b> 쉬는 동안 배우자를 깨우거나 누군가에게 전화하세요.</span></div></div>' +
    '<button class="btn weak" id="brk">' + icon('clock') + '10분 쉬기 시작</button><p id="brkt" class="small" style="text-align:center"></p>' +
    '<div class="alert now">' + icon('alert') + '<div><b>이럴 땐 바로 119·응급실</b><span>38.0℃ 이상 · 축 처지고 깨워도 잘 안 깸 · 숨쉬기 힘들거나 입술이 파래짐 · 초록색 구토 · 날카로운 울음이 계속되고 먹지 않음' + (baby === 'S' ? ' · (수술한 ' + esc(NAME('S')) + ') 배가 불러 오르고 딱딱함 · 피 섞인 변' : '') + '</span></div></div>' +
    '<p class="lab">그쳤어요</p><div class="chips" data-chips="calm">' + calm.map(([v, l]) => '<button type="button" data-v="' + v + '">' + l + '</button>').join('') + '</div>' +
    '<p class="xs muted">울음은 생후 2주쯤부터 늘어 2개월 무렵 가장 많고 3~5개월에 줄어요. 두 아이가 같이 울면 한 명을 먼저 안전하게 눕히고 한 명씩 달래요.</p>', root => {
    bindChips(root, 'cb', v => { setBaby(v); crySheet(v); });
    root.querySelectorAll('[data-chips="calm"] button').forEach(b => b.addEventListener('click', async () => {
      if (await act(() => Store.addEvent({ type: 'calm', baby, how: b.dataset.v, t: Date.now(), by: by() }), NAME(baby) + ' 그친 걸 기록했어요')) closeSheet();
    }));
    root.querySelector('#brk').addEventListener('click', async () => {
      await act(() => Store.addEvent({ type: 'break', t: Date.now(), by: by() }));
      const end = Date.now() + 10 * 60e3, out = root.querySelector('#brkt');
      const iv = setInterval(() => {
        if (!document.body.contains(out)) return clearInterval(iv);
        const left = Math.max(0, end - Date.now());
        out.textContent = left ? '쉬는 중 ' + pad(Math.floor(left / 60000)) + ':' + pad(Math.floor(left / 1000) % 60) + ' · 아기는 안전한 침대에 있어요' : '10분 지났어요. 아기를 보러 가요.';
        if (!left) { clearInterval(iv); try { navigator.vibrate && navigator.vibrate([300, 150, 300]); } catch {} }
      }, 1000);
    });
  });
}

/* ---------- 안전한 잠자리 점검 (AAP 2022) ---------- */
const SAFE_SLEEP = [
  ['sep', '두 아이는 각자 자기 잠자리에', '쌍둥이도 한 침대에 같이 눕히지 않아요'],
  ['back', '잘 때는 항상 등을 대고', 'NICU에서 엎드려 있었던 아이도 집에서는 등으로'],
  ['flat', '단단하고 평평한 매트', '기울어진 바운서·흔들침대에서 재우지 않기'],
  ['bare', '잠자리엔 아기만', '베개·이불·범퍼·인형·수유쿠션 없이'],
  ['room', '부모와 같은 방, 다른 잠자리', '어른 침대에서 같이 자지 않기'],
  ['sofa', '소파·안락의자에서 졸리면 먼저 아기를 눕히기', '안고 잠들었다면 깨자마자 아기 자리로'],
  ['warm', '덥지 않게', '모자 벗기고, 이불 대신 얇은 겉싸개'],
];
function safeSleepSheet() {
  const ss = state.cfg.safeSleep || {}, items = Object.assign({}, ss.items || {});
  openSheet(sheetHead('안전한 잠자리 점검', '미국소아과학회 2022 권고. 지금 집 잠자리를 보면서 하나씩 확인해요') +
    '<div>' + SAFE_SLEEP.map(([k, t, d]) => '<button class="checkrow pick" data-ss="' + k + '" aria-pressed="' + !!items[k] + '"><span class="ck">' + icon('check') + '</span><span class="tx"><span class="t" style="font-weight:700">' + t + '</span><br><span class="xs muted">' + d + '</span></span></button>').join('') + '</div>' +
    '<button class="btn" id="save">확인했어요</button>', root => {
    root.querySelectorAll('[data-ss]').forEach(b => b.addEventListener('click', () => { const k = b.dataset.ss; items[k] = !items[k]; b.setAttribute('aria-pressed', items[k]); }));
    root.querySelector('#save').addEventListener('click', async () => {
      const all = SAFE_SLEEP.every(([k]) => items[k]);
      const cfg = Object.assign({}, state.cfgRaw || {}, { safeSleep: { items, checkedAt: all ? Date.now() : null } });
      if (await act(() => Store.setConfig(cfg), all ? '잠자리 점검을 마쳤어요' : '저장했어요. 안 된 항목이 남아 있어요')) closeSheet();
    });
  });
}

/* ---------- 검진·접종 기록 ---------- */
function careSheet(baby, id) {
  const it = careSchedule(state.cfg).find(x => x.id === id), cur = careStatus(state.events, baby, id);
  const opts = [['done', it.kind === '검사' ? '검사 받았어요' : it.kind === '검진' ? '검진 받았어요' : '맞았어요', 'check', 'green']];
  if (it.kind === '검사') opts.push(['ok', '결과 정상 확인했어요', 'check', 'green']);
  if (baby === 'S') opts.push(['nicu', 'NICU에서 했어요', 'clip', 'boy']);
  if (cur) opts.push(['undo', '아직 안 했어요로 되돌리기', 'swap', '']);
  openSheet(sheetHead(NAME(baby) + ' · ' + it.name, fmtMD(it.fromT) + ' ~ ' + fmtMD(it.toT) + ' · ' + it.note) +
    '<div>' + opts.map(([v, l, ic, tone]) => '<button class="li" data-care="' + v + '">' + bub(ic, tone) + '<span class="tx"><span class="t">' + l + '</span></span>' + icon('chev', 'chev') + '</button>').join('') + '</div>' +
    '<p class="xs muted">날짜는 질병관리청 예방접종도우미·모자보건수첩과 한 번 맞춰 보세요.</p>', root => {
    root.querySelectorAll('[data-care]').forEach(b => b.addEventListener('click', async () => {
      if (await act(() => Store.addEvent({ type: 'care', baby, item: id, status: b.dataset.care, t: Date.now(), by: by() }), '기록했어요')) closeSheet();
    }));
  });
}
function careCard(now) {
  const sc = careSchedule(state.cfg).filter(it => it.fromT <= now + 45 * DAY);
  const cell = (baby, it) => {
    const st = careStatus(state.events, baby, it.id);
    const cls = st ? 'done' : it.hospital && now >= it.fromT ? 'todo' : now > it.toT + DAY ? 'late' : now >= it.fromT ? 'todo' : 'wait';
    const txt = st ? (st.status === 'nicu' ? 'NICU' : st.status === 'ok' ? '정상' : '완료') : it.hospital && now >= it.fromT ? '확인' : now > it.toT + DAY ? '지남' : now >= it.fromT ? '할 때' : fmtMD(it.fromT);
    return '<button class="carecell ' + cls + '" data-carebaby="' + baby + '" data-careitem="' + it.id + '">' + NAME(baby) + ' ' + txt + '</button>';
  };
  return '<div class="card"><h2>' + bub('clip', 'blue') + '검진·접종</h2>' +
    sc.map(it => '<div class="carerow"><div><div class="nm">' + it.name + '</div><div class="when">' + fmtMD(it.fromT) + ' ~ ' + fmtMD(it.toT) + '</div></div>' + cell('D', it) + cell('S', it) + '</div>').join('') +
    '<p class="xs muted">' + NAME('S') + '는 NICU에서 맞은 접종·검사를 \'NICU\'로 표시해요. 날짜는 예방접종도우미·모자보건수첩과 맞춰 보세요.</p></div>';
}
function describe(e) {
  switch (e.type) {
    case 'session': return e.kind !== 'pump' ? (e.baby ? NAME(e.baby) + ' ' : '') + (splitText(e) ? '양쪽 직수' + (e.kind === 'nurse+pump' ? '+유축' : '') + ' (' + splitText(e) + ')' : kindDesc(e.kind, curSide(e))) + (e.end ? ' ' + fmtDur(e.end - e.t) : ' 중') + (e.tandem ? ' (같이)' : '') + (e.processed ? ' · ' + sessionMl(e) + 'ml' : '') : '양쪽 유축' + (e.end ? ' ' + fmtDur(e.end - e.t) : ' 중') + (e.processed ? ' · ' + sessionMl(e) + 'ml' : '');
    case 'bottle': return NAME(e.baby) + ' 젖병 ' + (e.milk === 'ebm' ? '모유 ' : '분유 ') + e.ml + 'ml';
    case 'diaper': return NAME(e.baby) + ' 기저귀 ' + (e.wet && e.stool ? '소변+대변' : e.wet ? '소변' : '대변');
    case 'temp': return NAME(e.baby) + ' 체온 ' + e.c + '°C';
    case 'stoolcolor': return NAME(e.baby) + ' 대변 색 ' + (e.pale ? '옅음' : '정상');
    case 'mile': return NAME(e.baby) + ' 이정표 ' + (e.on ? '✓ ' : '취소 ') + (MILESTONES[e.set] ? MILESTONES[e.set][e.idx] : '');
    case 'exp': return NAME(e.baby) + ' 막수 실험 ' + ({ base: '기준선 시작', stage: '단계: ' + (e.change ? DIM_KO[e.change.dim] + ' ' + e.change.value : ''), stop: '끝냄' + (e.note ? ' (' + e.note + ')' : '') }[e.act] || '');
    case 'weight': return NAME(e.baby) + ' 체중 ' + n0(e.g) + 'g' + ({ home: ' (집)', clinic: ' (소아과)', nicu: ' (병원)' }[weighedAt(e)] || '');
    case 'nicu': return 'NICU에 모유 ' + e.ml + 'ml 보냄';
    case 'wash': return '유축 부품 세척';
    case 'momcheck': return '엄마 상태' + (e.temp ? ' ' + e.temp + '°C' : '') + (e.pain !== undefined ? ' · 통증 ' + e.pain : '') + (e.epds !== undefined ? ' · EPDS ' + e.epds : '');
    case 'note': return e.text;
    case 'break': return '울음 중 잠시 쉬기';
    case 'care': { const it = CARE_ITEMS.find(x => x.id === e.item); return NAME(e.baby) + ' ' + (it ? it.name : e.item) + ' · ' + ({ done: '완료', ok: '정상 확인', nicu: 'NICU에서', undo: '되돌림' }[e.status] || ''); }
    case 'cry': return NAME(e.baby) + ' 울음' + (e.rank && e.rank[0] ? ' · 1순위 ' + e.rank[0].why : '');
    case 'calm': return NAME(e.baby) + ' 울음 그침 · ' + (CALM_KO[e.how] || e.how);
    case 'sleep': return NAME(e.baby) + ' 잠' + (e.end ? ' ' + fmtDur(e.end - e.t) : ' 자는 중');
    case 'order': return NAME('S') + ' 처방 ' + (e.perFeed ? e.perFeed + 'ml×' + e.times + '번 = ' : '') + e.ml + 'ml/일' + (e.note ? ' · ' + e.note : '');
    default: return e.type;
  }
}

/* ---------- 설정 ---------- */
const planText = b => { const p = feedPlan(state.events, state.cfg, b); return '1회 ' + p.ml + 'ml · ' + p.gapH + '시간마다' + (p.mlSet ? '' : ' (체중 기준)'); };
function settingsSheet() {
  const c = state.cfg;
  const f = (id, label, val, mode, hint) => '<label class="f">' + label + '<input id="' + id + '" value="' + esc(val) + '"' + (mode ? ' inputmode="' + mode + '"' : '') + '>' + (hint ? '<span class="xs muted">' + hint + '</span>' : '') + '</label>';
  const grp = (ic, tone, title, body, open) => '<details class="grp"' + (open ? ' open' : '') + '><summary>' + bub(ic, tone) + title + icon('chev', 'chev') + '</summary><div class="body">' + body + '<button class="btn weak" data-savecfg="1">저장하기</button></div></details>';
  const modeTxt = { db: '공유 중이에요. 이 링크를 연 가족 모두 같은 기록을 봐요.', 'db-wait': '공유 저장소에 연결하는 중이에요.', 'db-slow': '공유 저장소 응답이 늦어요. 연결되면 반영돼요.', 'db-error': '공유 저장소에 문제가 있어요 (' + esc(state.err || '') + ').', local: '이 폰에만 저장 중이에요. 상대 폰에는 보이지 않아요.', loading: '불러오는 중이에요.' }[state.mode];
  openSheet(sheetHead('설정') +
    '<div class="li">' + bub('phone', 'blue') + '<span class="tx"><span class="t">이 폰은 누가 쓰나요?</span><span class="d">폰마다 따로 기억해요</span></span></div>' +
    '<div class="row2"><button class="btn ' + (state.me === 'mom' ? '' : 'gray') + '" data-role="mom">엄마</button><button class="btn ' + (state.me === 'dad' ? '' : 'gray') + '" data-role="dad">아빠</button></div>' +
    '<div>' +
    '<button class="li" data-plan="D">' + bub('clip', 'girl') + '<span class="tx"><span class="t">' + esc(NAME('D')) + ' 수유 계획</span><span class="d">' + planText('D') + '</span></span>' + icon('chev', 'chev') + '</button>' +
    '<button class="li" data-plan="S">' + bub('clip', 'boy') + '<span class="tx"><span class="t">' + esc(NAME('S')) + ' 수유 계획</span><span class="d">' + planText('S') + '</span></span>' + icon('chev', 'chev') + '</button>' +
    grp('snow', 'blue', '모유 보관',
      '<label class="f">유축분 기본 보관<select id="defaultDest"><option value="freezer"' + (c.defaultDest !== 'fridge' ? ' selected' : '') + '>냉동</option><option value="fridge"' + (c.defaultDest === 'fridge' ? ' selected' : '') + '>냉장</option></select></label>' +
      '<div class="grid2">' + f('homeFridgeH', '냉장 (시간)', c.homeFridgeH, 'numeric', 'CDC·ABM 96시간') +
      f('freezerD', '냉동 (일)', c.freezerD, 'numeric', '권장 180일') + f('thawedH', '해동 후 (시간)', c.thawedH, 'numeric') +
      f('roomH', '실온 처리 기한 (시간)', c.roomH, 'numeric') + f('spareSets', '유축 부품 세트 수', c.spareSets, 'numeric') + '</div>') +
    grp('moon', 'violet', '밤 교대 시간',
      '<div class="grid2">' + f('momStart', '엄마 푹 자는 시작', c.momSleep.start) + f('momEnd', '엄마 푹 자는 끝', c.momSleep.end) +
      f('dadStart', '아빠 자는 시작 (알림 무음)', c.dadSleep.start) + f('dadEnd', '아빠 자는 끝', c.dadSleep.end) + '</div>') +
    grp('alert', 'amber', '연락 기준값',
      '<p class="xs muted">두 아이에게 같이 써요. 소아과·산과에서 숫자를 확인받은 뒤 고치고 아래 스위치를 켜 주세요.</p><div class="grid2">' +
      f('wetMin', '아기 소변 최소 (24시간)', c.th.wetMin, 'numeric') + f('stoolMin', '아기 대변 최소', c.th.stoolMin, 'numeric') +
      f('feedsMin', '아기 수유 최소 횟수', c.th.feedsMin, 'numeric') + f('feedGapH', '최대 수유 간격 (시간)', c.th.feedGapH, 'decimal', '넘으면 깨워 먹이기 알림') +
      f('momTemp', '엄마 체온 기준 °C', c.th.momTemp, 'decimal') +
      f('removalsMin', '젖 비우기 목표 (회)', c.th.removalsMin, 'numeric') + f('maxGapH', '가장 긴 공백 목표 (시간)', c.th.maxGapH, 'decimal') +
      f('epdsTh', 'K-EPDS 기준 점수', c.th.epds, 'numeric') + '</div>' +
      '<button class="li" data-q="clinic">' + bub('clip', 'green') + '<span class="tx"><span class="t">소아과 질문지</span><span class="d">출생 기준·체온·성장·막수 동의·비타민 D·고관절</span></span>' + icon('chev', 'chev') + '</button>' +
      '<div class="li"><span class="tx"><span class="t">소아과 확인 완료</span></span><button class="switch" id="confirmed" role="switch" aria-checked="' + !!c.th.confirmed + '" aria-label="소아과 확인 완료"></button></div>') +
    '<button class="li" data-safesleep="1">' + bub('moon', 'violet') + '<span class="tx"><span class="t">안전한 잠자리 점검</span><span class="d">' + (c.safeSleep && c.safeSleep.checkedAt ? fmtMD(c.safeSleep.checkedAt) + ' 확인함' : '아직 안 함') + '</span></span>' + icon('chev', 'chev') + '</button>' +
    grp('babies', 'girl', '아기 정보',
      '<div class="grid2">' + f('nameD', '첫째 이름', c.names.D) + f('nameS', '둘째 이름', c.names.S) + f('birthD', '첫째 출생체중 g', c.birthG.D, 'numeric') + f('birthS', '둘째 출생체중 g', c.birthG.S, 'numeric') + '</div>') +
    '</div>' +
    '<div class="li">' + bub(state.mode === 'db' ? 'check' : 'alert', state.mode === 'db' ? 'green' : 'amber') + '<span class="tx"><span class="t">저장 상태</span><span class="d">' + modeTxt + '</span></span></div>' +
    (state.links && state.links.exec ? '<label class="f">단축어에 넣을 주소<input id="execUrl" readonly value="' + esc(state.links.exec + '?k=' + window.TF_TOKEN) + '"></label><button class="btn gray" id="copyUrl">주소 복사</button><p class="xs muted">이 주소를 아는 사람은 기록을 보고 쓸 수 있어요. 가족에게만 주세요. 잠금화면 위젯(Scriptable)의 Parameter에도 이 주소를 넣어요.</p>' +
        (state.links.ntfy ? '<label class="f">이 폰이 ntfy 앱에서 구독할 채널<input id="ntfyTopic" readonly value="' + esc(state.links.ntfy[state.me === 'dad' ? 'dad' : 'mom']) + '"></label><button class="btn gray" id="copyTopic">채널 이름 복사</button><p class="xs muted">' + (state.me === 'dad' ? '엄마' : '아빠') + '가 수유를 시작하거나 도움을 요청하면 이 폰 잠금화면에 알림이 와요. 서버: ' + esc(state.links.ntfy.server) + '. 자는 시간엔 급한 알림만 와요.</p>' : '')
      : '<p class="xs muted">아내도 같은 기록을 쓰려면 이 페이지를 공유하고 편집 권한을 주세요.</p>'), root => {
    const cu = root.querySelector('#copyUrl'); if (cu) cu.addEventListener('click', () => { const i = root.querySelector('#execUrl'); try { navigator.clipboard.writeText(i.value).then(() => toast('주소를 복사했어요'), () => { i.select(); }); } catch { i.select(); } });
    const ct = root.querySelector('#copyTopic'); if (ct) ct.addEventListener('click', () => { const i = root.querySelector('#ntfyTopic'); try { navigator.clipboard.writeText(i.value).then(() => toast('채널 이름을 복사했어요'), () => { i.select(); }); } catch { i.select(); } });
    root.querySelectorAll('[data-role]').forEach(b => b.addEventListener('click', () => { state.me = b.dataset.role; ls.set('tf.me', state.me); state.tab = null; validTab(); closeSheet(); }));
    const sw = root.querySelector('#confirmed'); sw.addEventListener('click', () => sw.setAttribute('aria-checked', sw.getAttribute('aria-checked') !== 'true'));
    root.querySelectorAll('[data-savecfg]').forEach(b => b.addEventListener('click', () => saveSettings(root)));
    const ssb = root.querySelector('[data-safesleep]'); if (ssb) ssb.addEventListener('click', () => safeSleepSheet());
    root.querySelectorAll('[data-plan]').forEach(b => b.addEventListener('click', () => planSheet(b.dataset.plan)));
    root.querySelectorAll('[data-q="clinic"]').forEach(b => b.addEventListener('click', () => clinicSheet()));
  });
}
function saveSettings(root) {
  const v = id => { const el = root.querySelector('#' + id); return el ? el.value.trim() : ''; };
  const n = (id, d) => { const x = Number(v(id)); return v(id) !== '' && Number.isFinite(x) ? x : d; };
  const hm = (id, d) => /^\d{1,2}:\d{2}$/.test(v(id)) ? v(id).padStart(5, '0') : d;
  const c = state.cfg;
  const cfg = Object.assign({}, state.cfgRaw || {}, {
    birthDate: c.birthDate, names: { D: v('nameD') || c.names.D, S: v('nameS') || c.names.S },
    birthG: { D: n('birthD', c.birthG.D), S: n('birthS', c.birthG.S) },
    plan: c.plan, defaultDest: v('defaultDest') || c.defaultDest,
    roomH: n('roomH', c.roomH), homeFridgeH: n('homeFridgeH', c.homeFridgeH), freezerD: n('freezerD', c.freezerD), thawedH: n('thawedH', c.thawedH),
    momSleep: { start: hm('momStart', c.momSleep.start), end: hm('momEnd', c.momSleep.end) }, dadSleep: { start: hm('dadStart', c.dadSleep.start), end: hm('dadEnd', c.dadSleep.end) },
    spareSets: n('spareSets', c.spareSets),
    th: Object.assign({}, c.th, { confirmed: root.querySelector('#confirmed').getAttribute('aria-checked') === 'true', removalsMin: n('removalsMin', c.th.removalsMin), maxGapH: n('maxGapH', c.th.maxGapH), wetMin: n('wetMin', c.th.wetMin), stoolMin: n('stoolMin', c.th.stoolMin), feedsMin: n('feedsMin', c.th.feedsMin), feedGapH: n('feedGapH', c.th.feedGapH), momTemp: n('momTemp', c.th.momTemp), epds: n('epdsTh', c.th.epds) }),
  });
  act(() => Store.setConfig(cfg), '설정을 저장했어요');
}

/* ---------- 공통 조각 ---------- */
function syncBanner() {
  if (state.mode === 'db' || state.mode === 'db-wait' || state.mode === 'loading') return '';
  const msg = state.mode === 'local' ? '이 폰에만 저장돼요. 상대 폰에는 보이지 않아요.' : state.mode === 'db-slow' ? '공유 저장소 응답이 늦어요. 연결되면 반영돼요.' : '공유 저장소에 문제가 있어요. 설정에서 상태를 확인해 주세요.';
  return '<div class="alert info">' + icon('phone') + '<div><b>' + msg + '</b></div></div>';
}
function flagsBlock(list) {
  if (!list.length) return '';
  const now = list.filter(f => f.level === 'now' || f.level === 'today');
  const rest = list.filter(f => f.level !== 'now' && f.level !== 'today');
  const lv = { now: '지금 연락', today: '오늘 연락', visit: '진료 때 상의', plan: '공급 관리' };
  let h = now.map(f => '<div class="alert ' + (f.level === 'now' ? 'now' : 'info') + '">' + icon('alert') + '<div><b>' + lv[f.level] + ' · ' + esc(f.text) + '</b><span>' + esc(f.act) + '</span></div></div>').join('');
  if (now.length && !state.cfg.th.confirmed && !rest.length) h += '<p class="foot">기준값은 소아과 확인 전 기본값이에요.</p>';
  if (rest.length) h += '<details class="fold"><summary>' + icon('alert') + '확인할 것 ' + rest.length + '개' + icon('chev', 'chev') + '</summary><div class="items">' +
    rest.map(f => '<div><b>' + lv[f.level] + ' · ' + esc(f.text) + '</b>' + esc(f.act) + '</div>').join('') +
    (state.cfg.th.confirmed ? '' : '<div class="xs muted">기준값은 소아과 확인 전 기본값이에요.</div>') + '</div></details>';
  return h;
}
function title(h1, p) { return '<div class="title"><h1>' + h1 + '</h1>' + (p ? '<p>' + p + '</p>' : '') + '</div>'; }

/* ---------- 화면: 역할 고르기 ---------- */
function viewRole() {
  return title('이 폰은 누가 쓰나요?', '엄마 폰은 수유와 기저귀를 빠르게 기록하고, 아빠 폰은 할 일이 먼저 보여요. 설정에서 언제든 바꿀 수 있어요.') +
    '<div class="role"><button class="act" data-role="mom">' + bub('nurse', 'girl') + '<span class="tx"><b>엄마예요</b><span class="d">수유 시작·끝과 기저귀만 누르면 돼요</span></span></button>' +
    '<button class="act" data-role="dad">' + bub('todo', 'blue') + '<span class="tx"><b>아빠예요</b><span class="d">유축분 처리·젖병·기저귀를 맡아요</span></span></button></div>';
}
/* ---------- 화면 조각: 아기별 다음 수유 ---------- */
// 다음 수유 한 줄: '15:30 · 40분 뒤' / '지금 · 20분 지남'
function dueText(n, now) {
  if (!n.due) return '기록 없음';
  const d = n.due - now;
  return d > 0 ? fmtT(n.due) + ' · ' + fmtDur(d) + ' 뒤' : '지금 · ' + (d > -90e3 ? '방금' : fmtDur(-d) + ' 지남');
}
// 두 아기 타일 (엄마 수유 화면·아빠 할 일 화면 위). 누르면 그 아기를 고름
function babyTiles(now) {
  const first = dueFirst(now);
  return '<div class="tiles">' + BABIES.map(b => {
    const n = nextFeed(state.events, state.cfg, b, now), r = openSessions().find(e => e.baby === b);
    const tone = r ? 'run' : n.late ? 'late' : n.overdue ? 'due' : '';
    return '<button class="tile ' + tone + '" data-pickbaby="' + b + '" aria-pressed="' + (state.baby === b) + '">' +
      '<span class="th">' + face(b) + '<b>' + esc(NAME(b)) + '</b>' + (first === b && !r ? '<span class="pill flat">먼저</span>' : '') + '</span>' +
      '<span class="tv">' + (r ? '먹는 중 <span data-clock="' + r.id + '">00:00</span>' : n.lf ? fmtAgoShort(n.lf.t) + ' 시작' : '수유 기록 없음') + '</span>' +
      '<span class="td">' + (r ? kindDesc(r.kind, curSide(r)) : '다음 ' + dueText(n, now)) + '</span>' +
      '<span class="td">1회 ' + n.plan.ml + 'ml · ' + n.plan.gapH + '시간마다</span></button>';
  }).join('') + '</div>';
}
function staleBanner() {
  const s = staleSessions();
  if (!s.length) return '';
  return '<div class="alert info">' + icon('clock') + '<div style="flex:1"><b>끝내는 걸 잊은 기록이 ' + s.length + '개 있어요</b><span>' + fmtMD(s[0].t) + ' ' + fmtT(s[0].t) + ' ' + (s[0].kind === 'pump' ? '유축' : NAME(s[0].baby) + ' 직수') + ' · 끝난 시각을 골라 주세요</span></div><button class="sbtn" data-stale="' + s[0].id + '">고르기</button></div>';
}

/* ---------- 화면: 엄마 수유 ---------- */
function viewFeed() {
  const now = Date.now(), open = openSessions(), st = stats24(state.events, now, state.cfg);
  let h = '<div class="feed">';
  const first = dueFirst(now);
  h += title(open.length ? open.map(r => r.kind === 'pump' ? '유축' : NAME(r.baby)).join('·') + ' 중이에요' : first ? NAME(first) + '부터 먹일 차례예요' : '수유를 기록해요',
    '24시간 젖 비우기 ' + st.removals + ' / ' + state.cfg.th.removalsMin + '회');
  h += syncBanner() + staleBanner() + babyTiles(now);
  for (const r of open) {
    const long = isNight(now) && r.kind !== 'pump' && now - r.t > 25 * 60e3;
    h += '<div class="card">' + '<div class="li" style="min-height:auto">' + (r.baby ? face(r.baby) : bub(KIND[r.kind].ic, KIND[r.kind].tone)) + '<span class="tx"><span class="t">' + (r.kind === 'pump' ? '양쪽 유축' : esc(NAME(r.baby)) + ' · ' + kindDesc(r.kind, curSide(r))) + '</span><span class="d">' + fmtT(r.t) + '에 시작' + (splitText(r) ? ' · ' + splitText(r) : '') + '</span></span></div>' +
      (long ? '<div class="alert info">' + icon('moon') + '<div><b>졸리면 먼저 아기를 아기 침대에</b><span>소파·의자에서 아기를 안고 잠드는 게 가장 위험해요. 잠들었다 깨면 바로 아기 자리로.</span></div></div>' : '') +
      '<div class="timer" data-clock="' + r.id + '">00:00</div>' +
      (r.kind !== 'pump' && !r.tandem ? '<button class="btn weak" data-switch="' + r.id + '">' + icon('swap') + SIDE_KO[OTHER[curSide(r)]] + '으로 바꾸기</button>' : '') +
      '<button class="btn" data-end="' + r.id + '">' + (open.length > 1 ? esc(r.kind === 'pump' ? '유축' : NAME(r.baby)) + ' ' : '') + '끝내기</button>' +
      '<button class="btn gray" data-cancel="' + r.id + '">잘못 눌렀어요 · 기록 취소</button></div>';
  }
  const busy = new Set(open.map(r => r.baby));
  if (!busy.has(state.baby) && !open.some(r => r.tandem)) {
    const sug = state.side || suggestSide();
    h += '<div class="card"><p class="lab">' + esc(NAME(state.baby)) + ' 직수할 쪽</p><div class="sides">' +
      ['L', 'R'].map(s => '<button class="side" data-side="' + s + '" aria-pressed="' + (sug === s) + '">' + (sug === s ? icon('check') : '') + SIDE_KO[s] + '</button>').join('') + '</div>' +
      '<button class="act" data-start="nurse">' + bub('nurse', state.baby === 'S' ? 'boy' : 'girl') + '<span class="tx"><b>' + esc(NAME(state.baby)) + ' 직수</b><span class="d">' + kindDesc('nurse', sug) + '</span></span></button>' +
      '<button class="act" data-start="nurse+pump">' + bub('both', 'blue') + '<span class="tx"><b>' + esc(NAME(state.baby)) + ' 직수 + 유축</b><span class="d">' + kindDesc('nurse+pump', sug) + '</span></span></button>' +
      (open.length ? '' : '<button class="act" data-start="nurse" data-tandem="1">' + bub('babies', 'blue') + '<span class="tx"><b>둘이 같이 직수</b><span class="d">' + NAME('D') + ' ' + SIDE_KO[sug] + ' · ' + NAME('S') + ' ' + SIDE_KO[OTHER[sug]] + '</span></span></button>') +
      (open.some(r => r.kind !== 'nurse') ? '' : '<button class="act" data-start="pump">' + bub('pump', 'violet') + '<span class="tx"><b>유축만</b><span class="d">양쪽 유축</span></span></button>') + '</div>';
  }
  h += '<p class="lab" style="margin:4px 4px 0">' + esc(NAME(state.baby)) + ' 기저귀</p><div class="quick">' + qk('wet', 'pee', 'pee', '소변') + qk('stool', 'poop', 'poop', '대변') + qk('both', 'both', 'diaper', '둘 다') + '</div>';
  return h + '</div>';
}
function qk(q, cls, ic, label) { return '<button class="qk ' + cls + '" data-q="' + q + '">' + icon(ic) + label + '</button>'; }

/* ---------- 화면: 아빠 할 일 ---------- */
function viewTodo() {
  const now = Date.now(), open = openSessions();
  const tk = tasks(state.events, state.bags, state.cfg, now).filter(t => t.kind !== 'stale');
  const fl = flags(state.events, state.cfg, now);
  const extra = extraTasks(now);
  const nTask = tk.length + extra.length + staleSessions().length;
  let h = title(nTask ? '할 일이 ' + nTask + '개 있어요' : '지금은 할 일이 없어요', nTask ? '위에서부터 처리하면 돼요' : '엄마가 유축을 끝내면 여기에 처리할 일이 생겨요');
  h += syncBanner() + flagsBlock(fl) + staleBanner();
  for (const r of open) {
    const long = isNight(now) && r.kind !== 'pump' && now - r.t > 30 * 60e3;
    h += '<div class="alert ' + (long ? 'now' : 'info') + '">' + icon(long ? 'moon' : KIND[r.kind].ic) + '<div><b>' + (r.kind === 'pump' ? '엄마가 유축' : '엄마가 ' + esc(NAME(r.baby)) + ' ' + kindDesc(r.kind, curSide(r))) + ' 중이에요 · <span data-clock="' + r.id + '">00:00</span></b><span>' + (long ? '30분이 넘었어요. 아기를 안고 잠들지 않았는지 확인하고, 잠들었으면 아기를 자기 침대로.' : '물 한 컵 챙겨 주세요.') + '</span></div></div>';
  }
  h += babyTiles(now);
  if (tk.length || extra.length) h += '<div class="card tight">' + extra.join('') + tk.map(taskRow).join('') + '</div>';
  const ntfy = state.links && state.links.ntfy;
  h += '<div class="card tight"><div class="li">' + bub('phone', 'blue') + '<span class="tx"><span class="t">' + (ntfy ? '알림' : '대기 모드') + '</span><span class="d">' +
    (ntfy ? '엄마가 수유를 시작하면 ntfy 앱으로 이 폰 잠금화면에 알림이 와요 (설정에서 채널 확인)' : state.standby ? '화면을 켜 두면 엄마가 시작할 때 소리로 알려요. ' + state.cfg.dadSleep.start + '–' + state.cfg.dadSleep.end + '엔 무음' : '엄마가 수유를 시작하면 소리로 알려요') + '</span></span>' +
    (ntfy ? '' : '<button class="switch" id="standby" role="switch" aria-checked="' + state.standby + '" aria-label="대기 모드"></button>') + '</div></div>';
  return h;
}
function extraTasks(now) {
  const out = [];
  const row = (ic, tone, tt, d, btn) => '<div class="li">' + bub(ic, tone) + '<span class="tx"><span class="t">' + tt + '</span><span class="d">' + d + '</span></span>' + (btn || '') + '</div>';
  if (!(state.cfg.safeSleep && state.cfg.safeSleep.checkedAt)) out.push(row('moon', 'violet', '안전한 잠자리 7가지 확인', '두 아이 따로·등 대고·잠자리엔 아기만 등', '<button class="sbtn" data-safesleep="1">확인하기</button>'));
  // 검진·접종: 할 일엔 한 줄만 (가장 급한 1건 + 나머지 개수). 병원에서 했을 항목은 '퇴원요약지로 확인'
  const due = careDue(state.events, state.cfg, now);
  const todo = due.filter(x => !x.confirm), conf = due.filter(x => x.confirm);
  if (todo.length || conf.length) {
    const top = todo[0];
    const items = new Set(due.map(x => x.item.id)).size;
    const tt = top ? top.item.name + ' (' + fmtMD(top.item.toT) + '까지)' : '병원에서 한 검사·접종 확인';
    const d = (top && top.overdue ? '기간 지남 · ' : '') + (items > 1 ? '외 ' + (items - 1) + '건 · ' : '') + (conf.length ? '출생 때 한 것은 퇴원요약지로 확인' : '모자보건수첩과 맞춰 보기');
    out.push(row('clip', top && top.overdue ? 'red' : 'blue', tt, d, '<button class="sbtn" data-go="kids">보기</button>'));
  }
  return out;
}
function taskRow(t) {
  const now = Date.now();
  const row = (ic, tone, tt, d, btn) => '<div class="li">' + bub(ic, tone) + '<span class="tx"><span class="t">' + tt + '</span><span class="d">' + d + '</span></span>' + (btn || '') + '</div>';
  switch (t.kind) {
    case 'process': return row('pump', t.overdue ? 'red' : 'violet', '유축한 양 적고 냉동하기', t.overdue ? '실온 ' + state.cfg.roomH + '시간이 지났어요. 상태를 확인해 주세요' : fmtT(t.due) + '까지 · ' + fmtT(t.e.t) + ' 유축분', '<button class="sbtn" data-proc="' + t.e.id + '">유축량 적기</button>');
    case 'wash': return row('wash', t.urgent ? 'amber' : 'blue', '유축 부품 씻기', '안 씻은 세트 ' + Math.min(t.n, 99) + '개 · 보유 ' + state.cfg.spareSets + '세트', '<button class="sbtn gray" data-wash="' + t.n + '">다 씻었어요</button>');
    case 'expired': return row('alert', 'red', '기한 지난 모유 <span class="code">' + esc(t.bag.code) + '</span>', STATE_KO[t.bag.state] + ' ' + t.bag.ml + 'ml', '<button class="sbtn" data-bag="' + t.bag.id + '">처리</button>');
    case 'expiring': return row('fridge', 'amber', '곧 기한이 끝나요 <span class="code">' + esc(t.bag.code) + '</span>', STATE_KO[t.bag.state] + ' ' + t.bag.ml + 'ml · ' + fmtDur(t.at - now) + ' 남음', '<button class="sbtn" data-bag="' + t.bag.id + '">처리</button>');
    case 'weigh': return row('scale', t.baby === 'S' ? 'boy' : 'girl', esc(NAME(t.baby)) + ' 체중 재기', t.last ? '마지막 ' + fmtMD(t.last.t) + ' ' + n0(t.last.g) + 'g' : '집에서 잰 기록이 없어요', '<button class="sbtn" data-q="weight' + t.baby + '">체중 적기</button>');
    case 'epds': return row('heart', 'red', '엄마 주간 마음 체크', 'K-EPDS 점수만 적으면 돼요', '<button class="sbtn" data-q="mom">점수 적기</button>');
    default: return '';
  }
}

/* ---------- 화면: 아이들 ---------- */
// 장회전이상 수술 뒤 집에서 바로 병원에 가야 하는 신호 (장폐색·장염전 재발 가능성). 퇴원 안내문이 우선
const SON_POSTOP = '초록색(담즙) 구토 · 배가 불러 오르고 딱딱함 · 피 섞인 변 · 계속 보채며 먹지 않음 → 바로 수술한 병원 응급실';
function kidCard(baby, now) {
  const cfg = state.cfg, st = stats24(state.events, now, cfg).b[baby], n = nextFeed(state.events, cfg, baby, now);
  const w = latestWeight(state.events, baby), g = w ? w.g : cfg.birthG[baby], sl = weightSlope(state.events, baby, now, 7), d = g - cfg.birthG[baby];
  const fl = flags(state.events, cfg, now).filter(f => f.who === baby);
  return '<div class="card"><div class="kid-head">' + face(baby) + '<div><div class="nm">' + esc(NAME(baby)) + '</div><div class="where">' + growthWhere(baby, now) + '</div></div><button class="sbtn gray" data-q="weight' + baby + '">체중 적기</button></div>' +
    '<div><div class="big">' + n0(g) + '<small>g' + (w ? '' : ' (출생)') + '</small></div><div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px">' + (w ? '<span class="pill ' + (d > 0 ? 'up' : d < 0 ? 'down' : 'flat') + '">출생보다 ' + (d >= 0 ? '+' : '') + n0(d) + 'g</span>' : '') + (sl !== null ? '<span class="pill flat">7일 ' + (sl >= 0 ? '+' : '') + Math.round(sl) + 'g/일</span>' : '') + (w ? '<span class="pill flat">' + fmtMD(w.t) + ' 측정</span>' : '') + '</div></div>' +
    '<button class="li" data-plan="' + baby + '" style="border-top:1px solid var(--line)">' + bub('clip', baby === 'S' ? 'boy' : 'girl') + '<span class="tx"><span class="t">1회 ' + n.plan.ml + 'ml · ' + n.plan.gapH + '시간마다' + (n.plan.mlSet ? '' : ' (체중 기준)') + '</span><span class="d">다음 ' + dueText(n, now) + (n.plan.note ? ' · ' + esc(n.plan.note) : '') + '</span></span>' + icon('chev', 'chev') + '</button>' +
    '<div class="stats3">' +
    '<div class="stat"><span class="k">24시간 수유</span><span class="vv">' + st.feeds + '<small>회</small></span></div>' +
    '<div class="stat"><span class="k">젖병 모유·분유</span><span class="vv">' + st.ebm + '<small>·</small>' + st.formula + '<small>ml</small></span></div>' +
    '<div class="stat"><span class="k">기저귀</span><span class="vv">' + st.wet + '<small>소</small> ' + st.stool + '<small>대</small></span></div></div>' +
    fl.map(f => '<div class="alert ' + (f.level === 'now' ? 'now' : 'info') + '">' + icon('alert') + '<div><b>' + esc(f.text) + '</b><span>' + esc(f.act) + '</span></div></div>').join('') +
    (baby === 'S' ? '<div class="alert info">' + icon('alert') + '<div><b>수술 뒤 바로 병원 가야 하는 신호</b><span>' + SON_POSTOP + '. 퇴원 안내문에 적힌 기준이 우선이에요.</span></div></div>' : '') +
    '</div>';
}
function viewKids() {
  const now = Date.now(), cfg = state.cfg;
  let h = title('두 아이의 오늘이에요', '생후 ' + dayOfLife(now, cfg) + '일 · ' + fmtMD(now));
  h += syncBanner() + kidCard('D', now) + kidCard('S', now) + healthCard(now) + careCard(now) + growthCard('D', now) + growthCard('S', now) + dreamCard(now) + guideCard(now);
  h += '<button class="btn gray" data-q="clinic">' + icon('clip') + '소아과 질문지' + (state.cfg.th.confirmed ? ' (확인 완료)' : '') + '</button>';
  h += '<p class="foot">성장: WHO 성장기준(2006) 일별 LMS로 z·백분위를 계산하고, 선은 UK-WHO 차트의 9개 백분위선(2/3 SD 간격)이에요. 한 번의 숫자보다 자기 선을 따라 크는지가 중요해요.</p>';
  return h;
}
function guideCard(now) {
  const cfg = state.cfg, baby = state.baby, age = dayOfLife(now, cfg), br = bookRow(age), fp = feedPattern(state.events, now, baby);
  const w = latestWeight(state.events, baby), g = w ? w.g : cfg.birthG[baby], fg = feedGuide(g), sl = weightSlope(state.events, baby, now, 7);
  const row = (ic, tone, t, v, d) => '<div class="li">' + bub(ic, tone) + '<span class="tx"><span class="t">' + t + '</span><span class="d">' + d + '</span></span><span class="v">' + v + '</span></div>';
  const wAvg = fp.weighed.length ? Math.round(fp.weighed.reduce((a, b) => a + b, 0) / fp.weighed.length) : null;
  return '<div class="card tight"><div class="li">' + bub('nurse', baby === 'S' ? 'boy' : 'girl') + '<span class="tx"><span class="t" style="font-weight:700">수유 가이드</span><span class="d">책 기준과 실제 값 · 생후 ' + age + '일 · ' + (g / 1000).toFixed(2) + 'kg</span></span></div>' +
    '<div style="padding:0 16px 8px">' + babySeg() + '</div>' +
    row('milk', 'blue', '하루 먹는 양 기준', fg.dayMin + '~' + fg.dayMax + '<small>ml</small>', '몸무게 × 120~150ml (책). 직수는 양이 안 보여서 기저귀·체중으로 확인해요') +
    row('bottle', baby === 'S' ? 'boy' : 'girl', '젖병 1회', (fp.bottleAvg !== null ? fp.bottleAvg + '<small>ml 평균</small>' : '—'), '참고 ' + fg.perMin + '~' + fg.perMax + 'ml (하루 양 ÷ 8~12회). 책의 ' + br.label + ' 표(~' + br.perFeed + 'ml)는 평균 ' + br.avgKg[baby] + 'kg 아기 기준이에요') +
    row('clock', 'blue', '수유텀 (시작→시작)', fp.median ? fmtDur(fp.median) : '—', '계획 ' + feedPlan(state.events, cfg, baby).gapH + '시간 · 책: ' + br.gap + ' · 최근 24시간 ' + fp.count + '회' + (fp.clusters ? ', 30분 안에 이어진 수유 ' + fp.clusters + '번' : '')) +
    row('swap', baby === 'S' ? 'boy' : 'girl', '한쪽 평균 직수 시간', fp.sideAvgMin ? Math.round(fp.sideAvgMin) + '<small>분</small>' : '—', '책: 보통 한쪽 10~15분 (아기마다 달라요)' + (fp.sideAvgMin && fp.sideAvgMin < 8 ? '. 짧게 자주 먹는 편이라면 IBCLC에 직수 효율을 물어보세요' : '')) +
    row('scale', baby === 'S' ? 'boy' : 'girl', '직수로 먹은 양 (수유 전후 체중)', wAvg !== null ? '약 ' + wAvg + '<small>ml</small>' : '—', wAvg !== null ? '최근 24시간 ' + fp.weighed.length + '회 평균' : '신생아 체중계로 수유 전후를 재면 기록 탭에서 적을 수 있어요 (1g ≈ 1ml)') +
    row('report', 'green', '체중 증가', sl !== null ? (sl >= 0 ? '+' : '') + Math.round(sl) + '<small>g/일</small>' : '—', '7일 기울기. 판단은 아래 성장 카드의 WHO 속도표(같은 출생체중 아기들)와 NICE NG75로') +
    '<details class="grp" style="padding:0 0 4px"><summary>' + bub('babies', '') + '쌍둥이라 책과 다르게 한 점' + icon('chev', 'chev') + '</summary><div class="body small">' +
    '<p>· 두 아이 모두 책의 평균 아기보다 작게 태어났고 지금 체중도 서로 달라서, 월령표 대신 <b>아이마다 지금 체중</b>으로 양을 계산하고 계획을 따로 둬요.</p>' +
    '<p>· 다음 수유 시각도 아이마다 마지막 수유 시작부터 따로 세요. 한 명이 깨면 다른 한 명도 깨워 같이 먹이는 집도 많아요. 맞출지는 소아과와 정해요.</p>' +
    '<p>· 37주에 태어나 성장도표는 실제 나이로 봐요. 교정 나이는 보통 37주 전에 태어난 아기에게 써요 (소아과 확인).</p>' +
    '<p>· 원더윅스 표는 넣지 않았어요. 근거가 약하고, 정한다면 출산예정일 기준으로 세야 해서 실제 판단에 쓰기 어려워요.</p>' +
    '</div></details></div>';
}

/* ---------- 성장 (WHO 일별 LMS · NG75 · WHO 속도 · INTERGROWTH) ---------- */
const BAND_KO = { lt5: '5백분위 미만', lt10: '5~10백분위', lt25: '10~25백분위', lt50: '25~50백분위', ge50: '50백분위 이상' };
function growthWhere(baby, now) {
  const tr = weightTrack(state.events, state.cfg, baby), last = tr.filter(p => !p.birth).pop();
  if (!last || last.z === null) return '체중을 적으면 WHO 곡선 위치가 보여요';
  return 'WHO ' + pctText(last.pct) + ' · 출생 대비 ' + (last.spaces >= 0 ? '−' : '+') + Math.abs(last.spaces).toFixed(1) + '칸';
}
function growthCard(baby, now) {
  const cfg = state.cfg, gc = growthCheck(state.events, cfg, baby, now), need = gc.need, bp = need.bp, last = gc.last;
  const tone = baby === 'S' ? 'boy' : 'girl';
  const refTxt = { ig: 'INTERGROWTH 기준(소아과 확인)', who: 'WHO 0일 기준(소아과 확인)', same: '두 기준이 같음', min: '두 기준이 달라 더 민감한 쪽 (소아과 확인 전)' }[need.ref];
  const row = (k, v, d) => '<div class="li"><span class="tx"><span class="t">' + k + '</span>' + (d ? '<span class="d">' + d + '</span>' : '') + '</span><span class="v">' + v + '</span></div>';
  let h = '<div class="card tight"><div class="li">' + bub('scale', tone) + '<span class="tx"><span class="t" style="font-weight:700">' + esc(NAME(baby)) + ' 성장 — 자기 선을 따라가는지</span><span class="d">다른 아이와 비교하지 않아요. 출생 위치 → 지금 위치 → 그 사이 속도</span></span></div>';
  h += '<div style="padding:0 12px">' + growthChart(baby, now) + '</div>' + growthLegend();
  h += row('출생 위치 (재태 37+0주)', bp.band, 'INTERGROWTH-21st 신생아 표준 · WHO 0일로 보면 ' + pctText(bp.whoPct) + ' (' + zText(bp.whoZ) + '). 37주 아기는 WHO 출생 곡선(만삭 평균)에서 낮게 나와요');
  h += row('NICE NG75 하락 기준', need.spaces + '칸', refTxt + '. 1칸 = UK-WHO 차트 선 사이(2/3 SD)');
  h += row('지금', last && last.z !== null ? n0(last.g) + 'g · ' + pctText(last.pct) : '—', last && last.z !== null ? '생후 ' + last.day + '일 ' + zText(last.z) + ' · 출생 대비 ' + (last.spaces >= 0 ? '−' : '+') + Math.abs(last.spaces).toFixed(2) + '칸' : '체중을 적어 주세요 (기본 ' + cfg.th.weighDays + '일마다)');
  const v = velocity60(state.events, cfg, baby).filter(x => x.to <= 60);
  h += '<div style="padding:4px 16px 8px"><p class="lab" style="margin:6px 0">WHO 체중 속도 (출생~60일, 출생체중 ' + (v[0].group || '—') + 'g 아기들, g/일)</p><div class="tablewrap"><table><thead><tr><th>구간(일)</th><th>우리</th><th>50th</th><th>25th</th><th>10th</th><th>5th</th></tr></thead><tbody>' +
    v.map(x => '<tr><td>' + x.iv + '</td>' + (x.gpd !== undefined ? '<td' + (x.band === 'lt5' ? ' class="bad"' : '') + '>' + Math.round(x.gpd) + '</td>' : '<td class="muted">—</td>') + (x.ref ? ['p50', 'p25', 'p10', 'p5'].map(k => '<td>' + (x.ref[k] === null ? '·' : x.ref[k]) + '</td>').join('') : '<td colspan="4">—</td>') + '</tr>').join('') +
    '</tbody></table></div><p class="xs muted">구간 끝 날짜(7·14·28·42·60일)에 가깝게 잰 두 값이 있어야 계산해요 (7·14일 ±1일, 그 뒤 ±3일). WHO 표는 경험적 백분위라 진단 기준이 아니에요.</p></div>';
  const inc = increments1m(state.events, cfg, baby);
  if (inc.length) h += row('WHO 1개월 증가량', inc.map(x => x.iv.replace('wks', '주').replace('mo', '개월') + ' ' + x.inc + 'g').join(' · '), inc.map(x => pctText(x.pct)).join(' · '));
  const mz = measureZ(state.events, cfg, baby).pop();
  if (mz) h += row('키 · 머리둘레 (' + fmtMD(mz.t) + ')', (mz.len ? mz.len.v + 'cm' : '—') + ' · ' + (mz.hc ? mz.hc.v + 'cm' : '—'), (mz.len ? '키 ' + pctText(mz.len.pct) : '') + (mz.len && mz.hc ? ' · ' : '') + (mz.hc ? '머리 ' + pctText(mz.hc.pct) : ''));
  h += gc.items.map(f => '<div class="alert info" style="margin:8px 16px">' + icon('alert') + '<div><b>' + esc(f.text) + '</b><span>' + esc(f.act) + '</span></div></div>').join('');
  return h + '</div>';
}

/* ---------- 건강 점검표: 결정이 바뀌는 항목만 ---------- */
function healthCard(now) {
  const cfg = state.cfg, baby = state.baby, tone = baby === 'S' ? 'boy' : 'girl', age = dayOfLife(now, cfg);
  const lastOf = type => state.events.filter(e => e.type === type && e.baby === baby).sort((a, b) => b.t - a.t)[0];
  const lt = lastOf('temp'), ls = lastOf('stoolcolor'), set = milestoneSet(cfg, now), ms = milestoneState(state.events, baby, set);
  const cl = cfg.clinic, q = v => v === null || v === undefined || v === '' ? '<span class="muted">확인 필요</span>' : esc(v);
  const row = (ic, tn, t, v, d, btn) => '<div class="li">' + bub(ic, tn) + '<span class="tx"><span class="t">' + t + '</span><span class="d">' + d + '</span></span>' + (btn || '<span class="v">' + v + '</span>') + '</div>';
  const site = { axilla: '겨드랑이(전자)', rectal: '항문(전자)', ear: '귀(적외선)', forehead: '이마' }[cfg.th.tempSite];
  let h = '<div class="card tight"><div class="li">' + bub('heart', 'red') + '<span class="tx"><span class="t" style="font-weight:700">건강 점검</span><span class="d">매일 재는 게 아니라, 이럴 때 이렇게 — 소아과 답이 들어가면 숫자가 바뀌어요</span></span></div>' +
    '<div style="padding:0 16px 8px">' + babySeg() + '</div>';
  h += row('alert', 'red', '열 날 때만 재기', lt ? lt.c + '°C' : '', (age < 90 ? '생후 3개월 미만: ' + cfg.th.feverC.toFixed(1) + '°C 이상이면 바로 소아과/응급실' : '3개월 이상: 소아과 기준대로') + ' · 측정: ' + (site || '<span class="muted">부위 확인 필요</span>') + (lt ? ' · 마지막 ' + fmtMD(lt.t) + ' ' + fmtT(lt.t) : ''), '<button class="sbtn" data-q="temp">재기</button>');
  h += row('poop', 'amber', '대변 색 (담도폐쇄증 선별)', '', '회백·크림·연노랑이면 오늘 소아과. 모자보건수첩 대변 색 카드와 비교' + (ls ? ' · 마지막 ' + fmtMD(ls.t) + (ls.pale ? ' 옅음' : ' 정상') : ' · 주 1회 확인'), '<button class="sbtn" data-q="stoolc">확인</button>');
  if (baby === 'S') h += row('alert', 'red', '수술 뒤 바로 병원 신호', '', esc(cl.sonPostop || SON_POSTOP) + (cl.sonPostop ? ' (수술 병원 안내)' : ' — 수술 병원 퇴원 안내문으로 바꿔 넣어 주세요'));
  h += row('milk', 'blue', '비타민 D', q(cl.vitD[baby] ? cl.vitD[baby] + ' IU/일' : null), '모유를 먹는 아기는 보충을 권해요. 용량·시작일은 소아과 답으로');
  h += row('babies', tone, '고관절', q({ no: '추가 검사 없음', us: '초음파 예정' }[cl.hip[baby]]), '둔위(거꾸로)였는지에 따라 초음파 여부가 달라져요 — 분만 기록 필요');
  h += row('check', 'green', '발달 (CDC ' + (set === '2m' ? '2' : '4') + '개월 이정표)', ms.done + '/' + ms.total, (age < (set === '2m' ? 61 : 122) ? '생후 ' + (set === '2m' ? '2' : '4') + '개월에 봐요. 미리 보기만' : '하나라도 안 되면 소아과에 말하기') + ' · 선별검사(K-DST)는 영유아검진에서', '<button class="sbtn gray" data-q="mile">보기</button>');
  h += '<p class="xs muted" style="padding:0 16px 12px">근거와 빠진 항목은 docs/health-review.md. 체온을 매일 적는 건 넣지 않았어요 (판단이 바뀌지 않음).</p>';
  return h + '</div>';
}
function tempSheet(baby) {
  let site = state.cfg.th.tempSite || 'axilla';
  const age = dayOfLife(Date.now(), state.cfg);
  openSheet(sheetHead(NAME(baby) + ' 체온', age < 90 ? '생후 3개월 미만은 ' + state.cfg.th.feverC.toFixed(1) + '°C 이상이면 바로 병원이에요' : '') +
    '<label class="f">체온 °C<input id="c" inputmode="decimal" placeholder="37.2"></label>' +
    '<p class="lab">어디서 쟀나요?</p>' + chips('site', [['axilla', '겨드랑이'], ['rectal', '항문'], ['ear', '귀'], ['forehead', '이마']], site) +
    '<p class="xs muted">NICE(영국)는 4주 미만 전자 체온계로 겨드랑이, AAP(미국)는 3개월 미만 항문이 가장 정확하다고 해요. 어느 쪽으로 잴지는 소아과 답을 따라요.</p>' +
    '<div class="alert now" id="fw" hidden>' + icon('alert') + '<div><b>바로 소아과·응급실로</b><span>생후 3개월 미만 ' + state.cfg.th.feverC.toFixed(1) + '°C 이상은 고위험이에요 (NICE NG143 1.2.12). 해열제로 열을 먼저 내리려 하지 마세요.</span></div></div>' +
    '<button class="btn" id="save">기록하기</button>', root => {
    bindChips(root, 'site', v => { site = v; });
    const inp = root.querySelector('#c'); inp.focus();
    inp.addEventListener('input', () => { root.querySelector('#fw').hidden = !(Number(inp.value) >= state.cfg.th.feverC && age < 90); });
    root.querySelector('#save').addEventListener('click', async () => {
      const c = Number(inp.value);
      if (!(c > 33 && c < 43)) { toast('°C로 적어 주세요 (예: 37.2)', true); return; }
      if (await act(() => Store.addEvent({ type: 'temp', baby, c, site, t: Date.now(), by: by() }), NAME(baby) + ' ' + c + '°C를 기록했어요')) closeSheet();
    });
  });
}
function stoolColorSheet(baby) {
  openSheet(sheetHead(NAME(baby) + ' 대변 색', '모자보건수첩 대변 색 카드와 밝은 곳에서 비교해요') +
    '<div class="row2"><button class="btn" data-pale="0">정상 (노랑·초록·갈색)</button><button class="btn gray" data-pale="1">옅음 (회백·크림·연노랑)</button></div>' +
    '<p class="xs muted">옅은 색이 나오면 기저귀 사진을 찍어 오늘 소아과에 가요. 담도폐쇄증은 빨리 찾을수록 수술 결과가 좋아요.</p>', root => {
    root.querySelectorAll('[data-pale]').forEach(b => b.addEventListener('click', async () => {
      const pale = b.dataset.pale === '1';
      if (await act(() => Store.addEvent({ type: 'stoolcolor', baby, pale, t: Date.now(), by: by() }), pale ? '옅은 색으로 기록했어요. 오늘 소아과에 연락해 주세요' : '정상으로 기록했어요')) closeSheet();
    }));
  });
}
function mileSheet(baby) {
  const set = milestoneSet(state.cfg, Date.now()), ms = milestoneState(state.events, baby, set);
  openSheet(sheetHead(NAME(baby) + ' · CDC ' + (set === '2m' ? '2' : '4') + '개월 이정표', '대부분의 아기(75% 이상)가 이 나이까지 하는 것 (CDC 2022). 하나라도 안 되면 소아과에 말해요') +
    MILESTONES[set].map((t, i) => '<button class="li" data-mi="' + i + '"><span class="tx"><span class="t">' + esc(t) + '</span></span><span class="v">' + (ms.on.has(i) ? icon('check') : '') + '</span></button>').join('') +
    '<p class="xs muted">이정표는 선별검사를 대신하지 않아요. 37+0주 출생이라 교정 나이는 보통 쓰지 않아요 (소아과 확인).</p>', root => {
    root.querySelectorAll('[data-mi]').forEach(b => b.addEventListener('click', async () => {
      const idx = Number(b.dataset.mi), on = !milestoneState(state.events, baby, set).on.has(idx);
      if (await act(() => Store.addEvent({ type: 'mile', baby, set, idx, on, t: Date.now(), by: by() }))) mileSheet(baby);
    }));
  });
}

/* ---------- 막수(꿈수유) 실험 ---------- */
const DIM_KO = { time: '막수 시각', ml: '막수 양', who: '먹이는 사람·방법' };
function dreamCard(now) {
  const cfg = state.cfg, baby = state.baby, tone = baby === 'S' ? 'boy' : 'girl', sm = expSummary(state.events, cfg, baby, now);
  const pre = expPre(state.events, cfg, baby, now), preOk = pre.every(p => p.ok), stops = expStops(state.events, cfg, baby, now);
  const running = sm && !sm.ex.stopped;
  let h = '<div class="card tight"><div class="li">' + bub('moon', 'violet') + '<span class="tx"><span class="t" style="font-weight:700">막수 실험 — ' + esc(NAME(baby)) + '</span><span class="d">기준선 7일 → 한 번에 하나만 바꾸고 3~7일씩 비교. 아이마다 따로</span></span></div>' +
    '<div style="padding:0 16px 8px">' + babySeg() + '</div>';
  h += stops.map(s => '<div class="alert ' + (s.level === 'stop' ? 'now' : 'info') + '" style="margin:0 16px 8px">' + icon('alert') + '<div><b>' + (s.level === 'stop' ? '중단: ' : '주의: ') + esc(s.text) + '</b><span>' + esc(s.act) + '</span></div></div>').join('');
  h += '<details class="grp"' + (running ? '' : ' open') + '><summary>' + bub('check', preOk ? 'green' : 'amber') + '바꾸기 전 조건 ' + pre.filter(p => p.ok).length + '/' + pre.length + icon('chev', 'chev') + '</summary><div class="body">' +
    pre.map(p => '<p class="small">' + (p.ok ? '✓ ' : '☐ ') + esc(p.t) + '</p>').join('') + '<p class="xs muted">동의 체크는 설정 → 소아과 질문지에서 해요.</p></div></details>';
  if (sm) {
    const f = (v, d) => v === null || v === undefined ? '—' : v.toFixed(d);
    const dl = (v, d, unit) => v === null ? '' : ' <small>(' + (v >= 0 ? '+' : '') + v.toFixed(d) + unit + ')</small>';
    h += '<div style="padding:0 16px 8px">' + expChart(sm) + '<div class="tablewrap"><table><thead><tr><th>블록</th><th>밤</th><th>최장 간격h</th><th>젖병ml</th><th>직수</th><th>소변</th><th>엄마 밤 유축</th></tr></thead><tbody>' +
      sm.blocks.map(b => '<tr><td>' + (b.kind === 'base' ? '기준선' : b.i + '. ' + DIM_KO[b.change.dim] + ' ' + esc(b.change.value)) + '</td><td>' + b.nights.length + '</td><td>' + f(b.longestH, 1) + (b !== sm.base ? dl(b.longestH !== null && sm.base.longestH !== null ? b.longestH - sm.base.longestH : null, 1, '') : '') + '</td><td>' + f(b.bottle, 0) + '</td><td>' + f(b.nurse, 1) + '</td><td>' + f(b.wet, 1) + '</td><td>' + f(b.nightPump, 0) + '</td></tr>').join('') +
      '</tbody></table></div><p class="xs muted">최장 간격 = 잠자리(' + cfg.dream.bed + ')~기상(' + cfg.dream.wake + ') 사이 수유 시작 간격 중 가장 긴 것. 다른 칸은 그날 잠자리부터 24시간. 끝난 밤만 셈.</p></div>';
  }
  h += '<div class="row2" style="padding:0 16px 14px">' +
    (!running ? '<button class="btn" data-q="expbase">기준선 7일 시작</button>' :
      '<button class="btn' + (preOk && !stops.some(s => s.level === 'stop') && sm.cur.nights.length >= (sm.cur === sm.base ? 7 : cfg.dream.minBlock) ? '' : ' gray') + '" data-q="expstage">다음 단계</button><button class="btn gray" data-q="expstop">끝내기·되돌리기</button>') + '</div>';
  h += '<p class="xs muted" style="padding:0 16px 12px">근거가 약해요: Pinilla & Birch 1993(소규모 연구) 하나뿐이라 효과를 가정하지 않고 우리 기록으로 확인해요. 엄마 공급을 지키려고 밤 유축 1회는 유지해요. 잠은 늘 등을 대고, 따로 된 아기 침대에서 (AAP: 쌍둥이도 같이 재우지 않기).</p>';
  return h + '</div>';
}
function expChart(sm) {
  const nights = []; sm.blocks.forEach(b => b.nights.forEach(n => nights.push({ v: n.longestH, base: b.kind === 'base', key: n.key })));
  if (!nights.length) return '<p class="xs muted">첫 밤이 끝나면 그래프가 보여요.</p>';
  const W = 340, Hh = 120, L = 28, B = 18, T = 8, R = 8, mx = Math.max(6, ...nights.map(n => n.v || 0));
  const x = i => L + (W - L - R) * (i + 0.5) / nights.length, y = v => T + (Hh - T - B) * (1 - v / mx), bw = Math.max(3, (W - L - R) / nights.length - 3);
  let s = '<svg class="chart" viewBox="0 0 ' + W + ' ' + Hh + '" role="img" aria-label="밤마다 가장 긴 수유 간격">';
  for (let v = 0; v <= mx; v += 2) s += '<line class="grid" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '"/><text x="' + (L - 4) + '" y="' + (y(v) + 3) + '" text-anchor="end">' + v + 'h</text>';
  nights.forEach((n, i) => { if (n.v !== null) s += '<rect class="' + (n.base ? 'bar-p low' : 'bar-p') + '" x="' + (x(i) - bw / 2).toFixed(1) + '" y="' + y(n.v).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + (y(0) - y(n.v)).toFixed(1) + '" rx="2"/>'; });
  if (sm.base.longestH !== null) s += '<line class="p50" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(sm.base.longestH) + '" y2="' + y(sm.base.longestH) + '"/><text x="' + (L + 3) + '" y="' + (y(sm.base.longestH) - 3) + '">기준선 평균</text>';
  return s + '</svg>';
}
function expSheet(baby, act0) {
  const cfg = state.cfg, d = cfg.dream;
  if (act0 === 'base') {
    openSheet(sheetHead(NAME(baby) + ' 기준선 7일', '지금 하던 대로 7일 기록만 해요. 아무것도 바꾸지 않아요') +
      '<p class="small">미리 숫자로 정한 중단 기준 (설정에서 바꿀 수 있어요):</p>' +
      '<p class="small">· 하루 소변 ' + cfg.th.wetMin + '회 미만인 날 → 즉시 중단<br>· 성장 경고(NG75·WHO 속도) → 즉시 중단<br>· 젖병 섭취가 ' + d.stopDays + '일 연속 기준선보다 ' + d.stopIntakePct + '% 넘게 적음 → 중단<br>· 엄마 밤 유축량이 ' + d.stopDays + '일 연속 ' + d.stopPumpPct + '% 넘게 적음 → 다음 단계 멈춤<br>· 한 블록 최소 ' + d.minBlock + '일, 최대 ' + d.maxBlock + '일</p>' +
      '<p class="xs muted">이 숫자들은 가족이 정하는 출발점이에요. 실험 전에 소아과와 확인하세요.</p><button class="btn" id="go">기준선 시작</button>', root => {
      root.querySelector('#go').addEventListener('click', async () => { if (await act(() => Store.addEvent({ type: 'exp', baby, act: 'base', t: Date.now(), by: by() }), '기준선을 시작했어요')) closeSheet(); });
    });
    return;
  }
  if (act0 === 'stop') {
    openSheet(sheetHead(NAME(baby) + ' 실험 끝내기', '원래 수유로 돌아가요. 기록은 그대로 남아요') +
      '<label class="f">이유 (선택)<input id="why" placeholder="예: 소변 줄어듦 / 효과 없음 / 목표 달성"></label><button class="btn" id="go">끝내기</button>', root => {
      root.querySelector('#go').addEventListener('click', async () => { if (await act(() => Store.addEvent({ type: 'exp', baby, act: 'stop', note: root.querySelector('#why').value.trim(), t: Date.now(), by: by() }), '실험을 끝냈어요')) closeSheet(); });
    });
    return;
  }
  let dim = 'time';
  const pre = expPre(state.events, cfg, baby, Date.now());
  openSheet(sheetHead(NAME(baby) + ' 다음 단계', '딱 하나만 바꿔요. 나머지는 그대로') +
    (pre.every(p => p.ok) ? '' : '<div class="alert info">' + icon('alert') + '<div><b>아직 조건이 다 맞지 않아요</b><span>' + pre.filter(p => !p.ok).map(p => esc(p.t)).join(' · ') + '</span></div></div>') +
    '<p class="lab">무엇을 바꾸나요?</p>' + chips('dim', [['time', '막수 시각'], ['ml', '막수 양'], ['who', '먹이는 사람·방법']], dim) +
    '<label class="f">바꾼 값<input id="val" placeholder="예: 22:30 / 90ml / 아빠가 젖병"></label>' +
    '<p class="xs muted">시각은 30분씩, 양은 조금씩. 바꾼 뒤 최소 ' + d.minBlock + '일은 그대로 두고 비교해요.</p><button class="btn" id="go">이 단계 시작</button>', root => {
    bindChips(root, 'dim', v => { dim = v; });
    root.querySelector('#go').addEventListener('click', async () => {
      const value = root.querySelector('#val').value.trim();
      if (!value) { toast('바꾼 값을 적어 주세요', true); return; }
      if (await act(() => Store.addEvent({ type: 'exp', baby, act: 'stage', change: { dim, value }, t: Date.now(), by: by() }), '새 단계를 시작했어요')) closeSheet();
    });
  });
}

/* ---------- 소아과 질문지: 답이 설정(기준값)을 바꾸고 '소아과 확인 완료'를 켠다 ---------- */
function clinicSheet() {
  const c = state.cfg, th = c.th, cl = c.clinic, dr = c.dream;
  const opt = (id, cur, list) => '<select id="' + id + '">' + list.map(([v, l]) => '<option value="' + esc(v) + '"' + (String(cur ?? '') === String(v) ? ' selected' : '') + '>' + esc(l) + '</option>').join('') + '</select>';
  const yn = (id, cur) => opt(id, cur ? '1' : '', [['', '아직'], ['1', '예']]);
  const f = (id, label, val, mode) => '<label class="f">' + label + '<input id="' + id + '" value="' + esc(val ?? '') + '"' + (mode ? ' inputmode="' + mode + '"' : '') + '></label>';
  openSheet(sheetHead('소아과 질문지', '1차 영유아검진(12/11까지) 때 물어보고 답을 적으면 앱 기준이 바뀌어요') +
    '<p class="lab">1. 출생 위치는 어느 기준으로 볼까요? (37+0주)</p>' + opt('q_birthRef', th.birthRef, [['', '아직 (민감한 쪽 사용)'], ['ig', 'INTERGROWTH (재태주수 반영)'], ['who', 'WHO 0일']]) +
    '<p class="lab">2. 체온은 어디서, 몇 도부터 연락할까요?</p><div class="grid2">' + opt('q_site', th.tempSite, [['', '아직'], ['axilla', '겨드랑이'], ['rectal', '항문'], ['ear', '귀'], ['forehead', '이마']]) + f('q_fever', '연락 기준 °C', th.feverC, 'decimal') + '</div>' +
    '<p class="lab">3. 성장 경고 기준</p><div class="grid2">' + f('q_vel', 'WHO 속도 경고 백분위 (5 또는 10)', th.velPct, 'numeric') + f('q_weigh', '체중 재는 간격 (일)', th.weighDays, 'numeric') + '</div>' +
    '<p class="lab">4. 수유 기준 (두 아이 공통)</p><div class="grid2">' + f('q_gap', '최대 수유 간격 (시간)', th.feedGapH, 'decimal') + f('q_feeds', '하루 수유 최소 (회)', th.feedsMin, 'numeric') + f('q_wet', '하루 소변 최소 (회)', th.wetMin, 'numeric') + f('q_stool', '하루 대변 최소 (회)', th.stoolMin, 'numeric') + '</div>' +
    '<p class="lab">5. 막수 조정 동의</p><div class="grid2"><label class="f">' + esc(NAME('D')) + ' (소아과)' + yn('q_okD', dr.okPed.D) + '</label><label class="f">' + esc(NAME('S')) + ' (소아과)' + yn('q_okS', dr.okPed.S) + '</label><label class="f">' + esc(NAME('S')) + ' (수술한 병원)' + yn('q_okSurg', dr.okSurg) + '</label></div>' +
    '<p class="lab">6. 비타민 D (IU/일, 모르면 비워 두기)</p><div class="grid2">' + f('q_vitD', esc(NAME('D')), cl.vitD.D, 'numeric') + f('q_vitS', esc(NAME('S')), cl.vitD.S, 'numeric') + '</div>' +
    '<p class="lab">7. 고관절 초음파가 필요한가요? (둔위였는지)</p><div class="grid2">' + opt('q_hipD', cl.hip.D, [['', '확인 필요'], ['no', esc(NAME('D')) + ': 필요 없음'], ['us', esc(NAME('D')) + ': 초음파']]) + opt('q_hipS', cl.hip.S, [['', '확인 필요'], ['no', esc(NAME('S')) + ': 필요 없음'], ['us', esc(NAME('S')) + ': 초음파']]) + '</div>' +
    '<p class="lab">8. ' + esc(NAME('S')) + ' 수술 뒤 바로 병원에 가야 하는 신호 (수술 병원 안내문 그대로)</p><label class="f"><input id="q_postop" value="' + esc(cl.sonPostop) + '" placeholder="' + esc(SON_POSTOP) + '"></label>' +
    '<p class="lab">9. 확인해 준 곳</p>' + f('q_by', '병원·의사 (선택)', th.confirmedBy) +
    '<div class="li"><span class="tx"><span class="t">소아과 확인 완료</span><span class="d">' + (th.confirmed && th.confirmedAt ? fmtMD(th.confirmedAt) + ' 확인' : '켜면 보고서와 경고에 \'소아과 확인 기준\'으로 표시돼요') + '</span></span><button class="switch" id="q_done" role="switch" aria-checked="' + !!th.confirmed + '" aria-label="소아과 확인 완료"></button></div>' +
    '<button class="btn" id="save">답 저장하기</button>', root => {
    const sw = root.querySelector('#q_done'); sw.addEventListener('click', () => sw.setAttribute('aria-checked', sw.getAttribute('aria-checked') !== 'true'));
    root.querySelector('#save').addEventListener('click', () => {
      const v = id => root.querySelector('#' + id).value.trim();
      const n = (id, d) => { const x = Number(v(id)); return v(id) !== '' && Number.isFinite(x) ? x : d; };
      const done = sw.getAttribute('aria-checked') === 'true';
      const raw = state.cfgRaw || {};
      const cfg = Object.assign({}, raw, {
        th: Object.assign({}, c.th, { birthRef: v('q_birthRef') || null, tempSite: v('q_site') || null, feverC: n('q_fever', th.feverC), velPct: n('q_vel', th.velPct) === 10 ? 10 : 5, weighDays: n('q_weigh', th.weighDays),
          feedGapH: n('q_gap', th.feedGapH), feedsMin: n('q_feeds', th.feedsMin), wetMin: n('q_wet', th.wetMin), stoolMin: n('q_stool', th.stoolMin), confirmed: done, confirmedAt: done ? (th.confirmedAt || Date.now()) : null, confirmedBy: v('q_by') }),
        dream: Object.assign({}, c.dream, { okPed: { D: !!v('q_okD'), S: !!v('q_okS') }, okSurg: !!v('q_okSurg') }),
        clinic: Object.assign({}, c.clinic, { vitD: { D: v('q_vitD') ? n('q_vitD', null) : null, S: v('q_vitS') ? n('q_vitS', null) : null }, hip: { D: v('q_hipD') || null, S: v('q_hipS') || null }, sonPostop: v('q_postop') }),
      });
      act(() => Store.setConfig(cfg), '소아과 답을 저장했어요').then(ok => { if (ok) closeSheet(); });
    });
  });
}

/* ---------- 화면: 모유 ---------- */
function viewMilk() {
  const now = Date.now(), cfg = state.cfg, st = stats24(state.events, now, cfg);
  const inv = inventory(state.bags, cfg, now);
  let h = title('모유 ' + n0(inv.total) + 'ml를 보관 중이에요', inv.total ? '냉동 ' + n0(inv.byState('freezer')) + 'ml · 냉장 ' + n0(inv.byState('fridge')) + 'ml' + (inv.byState('thawed') ? ' · 해동 ' + n0(inv.byState('thawed')) + 'ml' : '') : '유축한 양을 적으면 여기에 쌓여요');
  h += syncBanner();
  const groups = [['thawed', '해동 중 (먼저 쓰기)', 'fridge', 'amber'], ['fridge', '냉장', 'fridge', 'blue'], ['freezer', '냉동', 'snow', 'blue']];
  const list = inv.avail.concat(inv.expired);
  h += '<div class="card tight">' + groups.map(([s, label, ic, tone]) => {
    const bs = list.filter(b => b.state === s).sort((x, y) => bagExpiry(x, cfg) - bagExpiry(y, cfg));
    if (!bs.length && s === 'thawed') return '';
    return '<details class="grp" style="border-top:0"><summary>' + bub(ic, tone) + '<span class="tx" style="flex:1"><span class="t" style="font-weight:500">' + label + '</span></span><span class="v">' + bs.length + '팩 · ' + n0(bs.reduce((x, b) => x + (Number(b.ml) || 0), 0)) + 'ml</span>' + icon('chev', 'chev') + '</summary><div>' +
      (bs.length ? bs.map(b => { const x = bagExpiry(b, cfg), left = x - now; return '<button class="li" data-bag="' + b.id + '"><span class="tx"><span class="t"><span class="code">' + esc(b.code) + '</span> ' + b.ml + 'ml</span><span class="d">' + (left <= 0 ? '기한 지남' : fmtMD(x) + ' ' + fmtT(x) + '까지') + '</span></span>' + icon('chev', 'chev') + '</button>'; }).join('') : '<p class="xs muted" style="padding-bottom:12px">없어요</p>') +
      '</div></details>';
  }).join('') + '</div>';
  h += '<button class="btn" data-q="bottle">' + icon('bottle') + '젖병 기록하기</button>';
  const fed = st.ebm + st.formula;
  h += '<div class="card"><div class="card-head"><h2>' + bub('pump', 'violet') + '24시간</h2></div>' +
    '<div class="stats3">' +
    '<div class="stat"><span class="k">유축</span><span class="vv">' + n0(st.pumped) + '<small>ml</small></span></div>' +
    '<div class="stat"><span class="k">젖병 모유</span><span class="vv">' + n0(st.ebm) + '<small>ml</small></span></div>' +
    '<div class="stat"><span class="k">젖병 분유</span><span class="vv">' + n0(st.formula) + '<small>ml</small></span></div></div>' +
    (fed ? '<div class="bar"><i style="width:' + Math.round(st.ebm / fed * 100) + '%"></i></div><p class="xs muted">젖병 중 모유 ' + Math.round(st.ebm / fed * 100) + '% · ' + BABIES.map(b => esc(NAME(b)) + ' 모유 ' + st.b[b].ebm + ' / 분유 ' + st.b[b].formula + 'ml · 직수 ' + st.b[b].nurse + '회').join(' · ') + '</p>' : '<p class="xs muted">젖병을 기록하면 모유·분유 비율이 보여요. 직수는 양이 안 보여서 횟수로 세요.</p>') +
    (st.unmeasured ? '<p class="xs muted">아직 안 적은 유축 ' + st.unmeasured + '회.</p>' : '') +
    '<p class="xs muted">젖 양을 지키는 건 ml보다 하루 비우기 횟수(' + state.cfg.th.removalsMin + '회 이상)와 밤에 너무 길게 비지 않는 것이에요. 분유를 늘리고 줄이는 건 소아과·IBCLC와 정해요.</p></div>';
  const ser = dailySeries(state.events, cfg, now, 14);
  h += '<div class="card"><h2>' + bub('report', '') + '하루 유축량과 분유 · 14일</h2>' + pumpChart(ser) +
    '<div class="legend"><span><i style="background:var(--primary)"></i>유축량</span><span><i style="background:var(--warn)"></i>두 아이 분유 합</span></div></div>';
  return h;
}
function pumpChart(ser) {
  const W = 340, Hh = 170, L = 36, B = 22, T = 10, R = 6;
  const max = Math.max(100, ...ser.map(d => d.pumped), ...ser.map(d => d.formula));
  const top = Math.ceil(max * 1.1 / 100) * 100;
  const y = v => T + (Hh - T - B) * (1 - v / top);
  const bw = (W - L - R) / ser.length;
  let s = '<svg class="chart" viewBox="0 0 ' + W + ' ' + Hh + '" role="img" aria-label="최근 14일 하루 유축량과 분유량">';
  const step = top <= 400 ? 100 : top <= 1000 ? 200 : 400;
  for (let v = 0; v <= top; v += step) s += '<line class="grid" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '"/><text x="' + (L - 4) + '" y="' + (y(v) + 3) + '" text-anchor="end">' + v + '</text>';
  ser.forEach((d, i) => {
    const x = L + i * bw + 3, h = (Hh - T - B) * d.pumped / top;
    s += '<rect class="bar-p" x="' + x + '" y="' + (y(0) - h) + '" width="' + (bw - 6) + '" height="' + Math.max(0, h) + '" rx="3" opacity="' + (d.partial ? .55 : 1) + '"/>';
    if (i % 2 === (ser.length - 1) % 2) s += '<text x="' + (x + (bw - 6) / 2) + '" y="' + (Hh - 6) + '" text-anchor="middle">' + Number(d.key.slice(8)) + '</text>';
  });
  if (ser.some(d => d.formula > 0)) s += '<polyline class="fml" points="' + ser.map((d, i) => (L + i * bw + bw / 2).toFixed(1) + ',' + y(d.formula).toFixed(1)).join(' ') + '"/>';
  return s + '</svg>';
}

/* ---------- 화면: 기록 (타임라인) ---------- */
const TL_FILTERS = [['all', '전체'], ['feed', '수유'], ['sleep', '잠'], ['diaper', '기저귀']];
const TL_BABY = [['all', '둘 다'], ['D', null], ['S', null]];
function tlMatch(e, f, fb) {
  if (fb !== 'all' && e.baby && e.baby !== fb) return false;
  if (fb !== 'all' && !e.baby && e.type !== 'session') return f === 'all';
  if (f === 'feed') return e.type === 'session' || e.type === 'bottle';
  if (f === 'sleep') return e.type === 'sleep';
  if (f === 'diaper') return e.type === 'diaper';
  return true;
}
function tlItem(e) {
  const dur = e.end ? fmtDur(e.end - e.t) + (e.endGuess ? ' (나중에 고름)' : '') : isStale(e, Date.now()) ? '끝난 시각 모름 · 눌러서 고르기' : '진행 중 ' + fmtDur(Date.now() - e.t);
  const who = e.baby ? NAME(e.baby) + ' ' : '';
  const tone = e.baby === 'S' ? 'boy' : 'girl';
  switch (e.type) {
    case 'session': {
      const sp = splitText(e);
      if (e.kind === 'pump') return { tone: 'violet', t: '유축', d: dur + (e.processed ? ' · ' + sessionMl(e) + 'ml' : '') };
      const name = sp ? '양쪽 직수' : SIDE_KO[curSide(e)] + ' 직수';
      return { tone, t: who + name + (e.kind === 'nurse+pump' ? ' + 유축' : '') + (e.tandem ? ' (같이)' : ''), d: dur + (sp ? ' (' + sp + ')' : '') + (e.preG && e.postG ? ' · 먹은 양 약 ' + (e.postG - e.preG) + 'ml' : '') + (e.processed ? ' · 유축 ' + sessionMl(e) + 'ml' : '') };
    }
    case 'bottle': return { tone, t: who + '젖병 ' + (e.milk === 'ebm' ? '모유' : '분유'), d: e.ml + 'ml' };
    case 'sleep': return { tone: 'violet', t: who + (e.end ? '잠' : '자는 중'), d: e.end ? fmtDur(e.end - e.t) : fmtDur(Date.now() - e.t) + '째' };
    case 'diaper': return { tone: e.stool ? 'amber' : 'blue', t: who + '기저귀', d: e.wet && e.stool ? '소변 + 대변' : e.wet ? '소변' : '대변' };
    case 'cry': return { tone: 'amber', t: who + '울음', d: e.rank && e.rank[0] ? '1순위 ' + e.rank[0].why : '' };
    case 'calm': return { tone: 'green', t: who + '울음 그침', d: CALM_KO[e.how] || '' };
    default: return { tone: 'gray', t: describe(e), d: '' };
  }
}
function viewLog() {
  const now = Date.now();
  const f = state.tlFilter || ls.get('tf.tlf', 'all'), fb = state.tlBaby || ls.get('tf.tlb', 'all');
  let h = title('기록', BABIES.map(b => { const lf = lastFeed(state.events, b, now); return NAME(b) + ' ' + (lf ? fmtAgoShort(lf.t) + ' 수유' : '수유 기록 없음'); }).join(' · ') + ' · 다음 직수는 ' + SIDE_KO[suggestSide()]);
  h += syncBanner() + staleBanner();
  h += '<div class="seg" role="group" aria-label="보기"><button data-logview="list" aria-pressed="' + (state.logView === 'list') + '">타임라인</button><button data-logview="report" aria-pressed="' + (state.logView === 'report') + '">진료용 7일</button></div>';
  if (state.logView === 'report') return h + viewReport();
  h += '<div class="tlbar"><div class="chips" role="group" aria-label="아기">' + TL_BABY.map(([v, l]) => '<button data-tlb="' + v + '" aria-pressed="' + (fb === v) + '">' + esc(l || NAME(v)) + '</button>').join('') + '</div><button class="sbtn gray" data-add="1">+ 기록</button></div>';
  h += '<div class="tlbar"><div class="chips" role="group" aria-label="종류">' + TL_FILTERS.map(([v, l]) => '<button data-tlf="' + v + '" aria-pressed="' + (f === v) + '">' + l + '</button>').join('') + '</div></div>';
  const evs = state.events.filter(e => e.t > now - 3 * DAY && tlMatch(e, f, fb)).sort((a, b) => b.t - a.t);
  if (!evs.length) return h + '<div class="card"><div class="empty">' + bub('clock', '') + '<b>기록이 아직 없어요</b><span class="xs">수유를 시작하면 여기에 쌓여요</span></div></div>';
  // 수유 사이 간격 (시작 → 다음 시작). 아기마다 따로
  const gapAfter = {};
  for (const b of BABIES) {
    const feeds = state.events.filter(e => isFeedOf(e, b)).sort((x, y) => y.t - x.t);
    for (let i = 0; i + 1 < feeds.length; i++) gapAfter[feeds[i].id] = feeds[i].t - feeds[i + 1].t;
  }
  let cur = '', body = '';
  for (const e of evs) {
    const k = dayKey(e.t);
    if (k !== cur) { cur = k; body += '<div class="tday"><span>' + (k === dayKey(now) ? '오늘' : k === dayKey(now - DAY) ? '어제' : '') + ' ' + fmtMD(e.t) + '</span></div>'; }
    const it = tlItem(e);
    const endT = e.end ? '~' + fmtT(e.end) : (e.type === 'session' || e.type === 'sleep') ? (isStale(e, now) ? '~?' : '~지금') : '';
    body += '<button class="trow" data-ev="' + e.id + '"><span class="tgapcol"></span><span class="ttime">' + fmtT(e.t) + (endT ? '<small>' + endT + '</small>' : '') + '</span><span class="tdot ' + it.tone + (endT === '~지금' ? ' live' : '') + '"></span><span class="tbody"><b class="' + it.tone + '">' + esc(it.t) + '</b>' + (it.d ? '<span>' + esc(it.d) + '</span>' : '') + '</span></button>';
    if (gapAfter[e.id] !== undefined && (f === 'all' || f === 'feed')) body += '<div class="tgap"><span class="gappill ' + (e.baby === 'S' ? 'boy' : 'girl') + '">' + (fb === 'all' ? esc(NAME(e.baby)) + ' ' : '') + fmtDur(gapAfter[e.id]) + '</span></div>';
  }
  h += '<div class="card tl2">' + body + '</div>';
  return h + '<p class="foot">3일 전까지 보여요. 왼쪽 숫자는 그 아기의 수유 시작부터 다음 수유 시작까지의 간격이에요. 기록을 누르면 아기를 바꾸거나 지울 수 있어요.</p>';
}
function reportData() {
  const now = Date.now(), cfg = state.cfg;
  return { now, cfg, ser: dailySeries(state.events, cfg, now, 7), st: stats24(state.events, now, cfg), fl: flags(state.events, cfg, now),
    mc: state.events.filter(e => e.type === 'momcheck').slice(-3).reverse(), notes: state.events.filter(e => e.type === 'note' && e.t > now - 7 * DAY).reverse() };
}
function viewReport() {
  const d = reportData(), cfg = d.cfg, th = cfg.th;
  const gap = ms => ms ? (ms / HOUR).toFixed(1) : '—';
  const babyLine = b => {
    const lw = latestWeight(state.events, b), sl = weightSlope(state.events, b, d.now, 7), pl = feedPlan(state.events, cfg, b), fp = feedPattern(state.events, d.now, b);
    return '<p class="small"><b class="' + (b === 'S' ? 'boy-c' : 'girl-c') + '">' + esc(NAME(b)) + '</b> ' + (lw ? n0(lw.g) + 'g (' + fmtMD(lw.t) + ')' : '측정 없음') + ' · 출생 ' + n0(cfg.birthG[b]) + 'g' + (lw ? ' (' + (lw.g - cfg.birthG[b] >= 0 ? '+' : '') + (lw.g - cfg.birthG[b]) + 'g)' : '') + ' · 7일 ' + (sl === null ? '—' : (sl >= 0 ? '+' : '') + Math.round(sl) + 'g/일') +
      ' · 계획 1회 ' + pl.ml + 'ml ' + pl.gapH + '시간마다' + (pl.mlSet ? '' : '(체중 기준)') + ' · 실제 수유텀 ' + (fp.median ? fmtDur(fp.median) : '—') + (fp.bottleAvg !== null ? ', 젖병 평균 ' + fp.bottleAvg + 'ml' : '') + '</p>';
  };
  const cell = (v, bad) => '<td' + (bad ? ' class="bad"' : '') + '>' + v + '</td>';
  const rows = d.ser.map(x => '<tr><td>' + fmtMD(x.start) + (x.partial ? '*' : '') + '</td>' +
    cell(x.removals, !x.partial && x.removals < th.removalsMin) + '<td>' + gap(x.nightGap) + '</td><td>' + x.pumped + '</td>' +
    BABIES.map(b => { const y = x.b[b]; return cell(y.feeds, !x.partial && y.feeds < th.feedsMin) + '<td>' + y.ebm + '/' + y.formula + '</td>' + cell(y.wet, !x.partial && y.wet < th.wetMin) + cell(y.stool, !x.partial && y.stool < th.stoolMin); }).join('') + '</tr>').join('');
  let h = '<div class="card" id="report"><h2>' + bub('report', 'blue') + '진료용 요약</h2>' +
    '<p class="small">쌍둥이 ' + esc(cfg.birthDate) + ' 출생, 재태 37+0주 · 생후 ' + dayOfLife(d.now, cfg) + '일 · 두 아이 모두 집에서 직수·모유 젖병·분유</p>' +
    babyLine('D') + babyLine('S') +
    '<p class="small">' + esc(NAME('S')) + ': 장회전이상 수술 후 NICU 치료, 퇴원해 집에서 수유 중</p>' +
    '<p class="small">엄마 유축: 24시간 ' + d.st.pumped + 'ml · 7일 평균 ' + avg(d.ser.filter(x => !x.partial).map(x => x.pumped)) + 'ml · 젖 비우기 24시간 ' + d.st.removals + '회</p>' +
    '<div class="tablewrap"><table><thead><tr><th rowspan="2">날짜</th><th rowspan="2">비우기</th><th rowspan="2">밤공백h</th><th rowspan="2">유축ml</th><th colspan="4">' + esc(NAME('D')) + '</th><th colspan="4">' + esc(NAME('S')) + '</th></tr><tr>' + '<th>수유</th><th>모유/분유</th><th>소변</th><th>대변</th>'.repeat(2) + '</tr></thead><tbody>' + rows + '</tbody></table></div>' +
    '<p class="xs muted">* 오늘(진행 중). 빨간 숫자는 기준 미달' + (th.confirmed ? ' (소아과 확인 기준)' : ' (소아과 확인 전 기본값)') + '. 밤공백은 엄마가 가장 길게 잔 시간 추정. 수유 횟수는 직수+젖병.</p>';
  if (d.fl.length) h += d.fl.map(f => '<p class="small"><b>' + { now: '즉시', today: '당일 연락', visit: '진료 때 상의', plan: '공급 관리' }[f.level] + '</b> · ' + esc(f.text) + '</p>').join('');
  if (d.mc.length) h += '<p class="small"><b>엄마</b> ' + d.mc.map(m => fmtMD(m.t) + ' ' + esc(describe(m).replace('엄마 상태', ''))).join(' · ') + '</p>';
  if (d.notes.length) h += '<p class="small"><b>메모</b> ' + d.notes.map(n => fmtMD(n.t) + ' ' + esc(n.text)).join(' · ') + '</p>';
  h += '</div>' + (state.links && state.links.sheet ? '<a class="btn gray" href="' + esc(state.links.sheet) + '" target="_blank" rel="noopener">구글 시트에서 전체 기록 보기</a>' : '<div class="row2"><button class="btn gray" id="dl-html">리포트 파일</button><button class="btn gray" id="dl-csv">전체 기록 CSV</button></div>');
  h += '<button class="btn" data-q="checkup">' + icon('report') + '검진용 1장 (질문지 포함) 저장</button>';
  return h;
}
function growthLegend() { return '<div class="legend"><span><i style="background:var(--primary-weak);height:8px"></i>25~75백분위</span><span><i style="background:var(--fill);height:8px;border:1px solid var(--line)"></i>2~25 · 75~98</span><span><i style="background:var(--muted)"></i>50백분위</span></div>'; }
function growthChart(baby, now) {
  const cfg = state.cfg, tr = weightTrack(state.events, cfg, baby);
  const W = 340, Hh = 190, L = 40, B = 22, T = 10, R = 30;
  const dolNow = dayOfLife(now, cfg), xmax = Math.min(365, Math.max(42, Math.ceil((dolNow + 10) / 7) * 7));
  const days = []; for (let d = 0; d <= xmax; d += 2) days.push(d); if (days[days.length - 1] !== xmax) days.push(xmax);
  const lines = CENTILE_LINES.filter(([z]) => Math.abs(z) <= 2.01);
  const val = (d, z) => curveG(baby, d, z);
  const ws = tr.map(p => p.g);
  const lo = Math.floor((Math.min(val(0, -2), ...ws) - 100) / 250) * 250, hi = Math.ceil((Math.max(val(xmax, 0.67), ...ws) + 150) / 250) * 250;
  const x = d => L + (W - L - R) * d / xmax;
  const y = g => T + (Hh - T - B) * (1 - (Math.max(lo, Math.min(hi, g)) - lo) / (hi - lo));
  const line = z => days.map(d => x(d).toFixed(1) + ',' + y(val(d, z)).toFixed(1)).join(' ');
  const area = (z1, z2) => line(z1) + ' ' + days.slice().reverse().map(d => x(d).toFixed(1) + ',' + y(val(d, z2)).toFixed(1)).join(' ');
  let s = '<svg class="chart" viewBox="0 0 ' + W + ' ' + Hh + '" role="img" aria-label="' + esc(NAME(baby)) + ' 체중과 WHO 성장곡선">';
  for (let g = lo; g <= hi; g += 250) if (g % 500 === 0) s += '<line class="grid" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(g) + '" y2="' + y(g) + '"/><text x="' + (L - 4) + '" y="' + (y(g) + 3) + '" text-anchor="end">' + (g / 1000).toFixed(1) + 'kg</text>';
  s += '<polygon class="band1" points="' + area(-2, -0.67) + '"/><polygon class="band2" points="' + area(-0.67, 0.67) + '"/><polygon class="band1" points="' + area(0.67, 2) + '"/>';
  for (const [z, lab] of lines) { const v = val(xmax, z); s += '<polyline class="' + (z === 0 ? 'p50' : 'grid') + '" fill="none" points="' + line(z) + '"/>'; if (v >= lo && v <= hi) s += '<text x="' + (W - R + 3) + '" y="' + (y(v) + 3) + '">' + lab + '</text>'; }
  for (let d = 0; d <= xmax; d += (xmax > 120 ? 30 : 14)) s += '<text x="' + x(d) + '" y="' + (Hh - 6) + '" text-anchor="middle">' + (d ? d + '일' : '출생') + '</text>';
  s += '<polyline class="l' + baby + '" points="' + tr.map(p => x(p.day).toFixed(1) + ',' + y(p.g).toFixed(1)).join(' ') + '"/>';
  tr.forEach((p, i) => { s += '<circle class="p' + baby + '" cx="' + x(p.day).toFixed(1) + '" cy="' + y(p.g).toFixed(1) + '" r="' + (i === tr.length - 1 ? 4.5 : 3) + '"/>'; });
  s += '<line class="grid" x1="' + x(dolNow) + '" x2="' + x(dolNow) + '" y1="' + T + '" y2="' + (Hh - B) + '" stroke-dasharray="2 3"/>';
  return s + '</svg>';
}
const avg = a => { const v = a.filter(x => x > 0); return v.length ? Math.round(v.reduce((s, x) => s + x, 0) / v.length) : 0; };
// 검진용 1장: 숫자 요약 + 질문지(빈칸). 원자료가 없는 칸은 '확인 필요'
function checkupHtml() {
  const now = Date.now(), cfg = state.cfg, ser = dailySeries(state.events, cfg, now, 7).filter(x => !x.partial), fl = flags(state.events, cfg, now);
  const td = v => '<td>' + v + '</td>', need = '<span class="need">확인 필요</span>';
  const col = b => {
    const gc = growthCheck(state.events, cfg, b, now), bp = gc.need.bp, last = gc.last, sl = weightSlope(state.events, b, now, 7);
    const v60 = velocity60(state.events, cfg, b).filter(x => x.gpd !== undefined), mz = measureZ(state.events, cfg, b).pop(), ex = expSummary(state.events, cfg, b, now);
    const a = k => avg(ser.map(x => x.b[b][k]));
    return {
      birth: n0(cfg.birthG[b]) + 'g · INTERGROWTH 37+0 ' + bp.band + ' · WHO 0일 ' + pctText(bp.whoPct) + ' (' + zText(bp.whoZ) + ')',
      birthLen: need,
      last: last && last.z !== null ? fmtMD(last.t) + ' ' + n0(last.g) + 'g (' + ({ home: '집', clinic: '소아과', nicu: '병원' }[last.where] || '') + ') · WHO ' + pctText(last.pct) + ' ' + zText(last.z) + ' · 출생 대비 ' + (last.spaces >= 0 ? '−' : '+') + Math.abs(last.spaces).toFixed(2) + '칸' : '측정 없음',
      vel: (sl === null ? '7일 —' : '7일 ' + (sl >= 0 ? '+' : '') + Math.round(sl) + 'g/일') + (v60.length ? ' · WHO ' + v60.map(x => x.iv + '일 ' + Math.round(x.gpd) + '(' + BAND_KO[x.band] + ')').join(', ') : ''),
      lenhc: mz ? (mz.len ? '키 ' + mz.len.v + 'cm ' + pctText(mz.len.pct) : '') + (mz.hc ? ' · 머리 ' + mz.hc.v + 'cm ' + pctText(mz.hc.pct) : '') : '이번 검진에서 측정',
      feed: '수유 ' + a('feeds') + '회 · 젖병 모유 ' + a('ebm') + '/분유 ' + a('formula') + 'ml · 소변 ' + a('wet') + ' · 대변 ' + a('stool') + ' (7일 평균)',
      plan: (() => { const pl = feedPlan(state.events, cfg, b); return '1회 ' + pl.ml + 'ml · ' + pl.gapH + '시간마다' + (pl.mlSet ? '' : ' (체중 기준)'); })(),
      exp: ex ? (ex.ex.stopped ? '끝남' : ex.blocks.length === 1 ? '기준선 ' + ex.base.nights.length + '밤째' : '단계 ' + (ex.blocks.length - 1) + ' · 최장 간격 ' + (ex.cur.longestH === null ? '—' : ex.cur.longestH.toFixed(1)) + 'h (기준선 ' + (ex.base.longestH === null ? '—' : ex.base.longestH.toFixed(1)) + 'h)') : '시작 안 함',
    };
  };
  const D = col('D'), S = col('S');
  const rows = [['출생', 'birth'], ['출생 키·머리둘레', 'birthLen'], ['최근 체중', 'last'], ['체중 속도', 'vel'], ['키·머리둘레', 'lenhc'], ['먹는 양', 'feed'], ['수유 계획', 'plan'], ['막수 실험', 'exp']];
  const Q = [
    '출생 위치를 INTERGROWTH(37+0주)로 볼까요, WHO 0일로 볼까요? (NICE NG75 하락 기준이 1칸↔2칸으로 바뀜)',
    '체온은 어디서(겨드랑이/항문) 재고, 몇 °C부터 연락할까요? (NICE는 겨드랑이, AAP는 항문을 권함)',
    '체중 속도 경고를 WHO 5백분위로 둘까요, 10백분위로 둘까요? 체중은 며칠마다 잴까요?',
    '최대 수유 간격·하루 수유/소변/대변 최소 횟수는요? (지금 ' + cfg.th.feedGapH + '시간 · ' + cfg.th.feedsMin + '회 · ' + cfg.th.wetMin + '회 · ' + cfg.th.stoolMin + '회)',
    '막수 조정을 시작해도 될까요? ' + esc(NAME('D')) + ' / ' + esc(NAME('S')) + ' 각각 (' + esc(NAME('S')) + ': 수술한 병원 의견도)',
    '비타민 D 보충 용량과 시작 시점은요? (두 아이 각각)',
    '고관절 초음파가 필요한가요? (분만 때 둔위였는지 — 분만 기록 확인)',
    '37+0주 출생 — 성장·발달을 실제 나이로 봐도 될까요?',
    esc(NAME('S')) + ': 수술 뒤 바로 병원에 와야 하는 신호와 다음 외래 일정은요?',
    '황달이 남아 있나요? 대변 색 카드는 어떻게 쓰면 될까요?',
  ];
  return '<!doctype html><meta charset="utf-8"><title>쌍둥이 1차 영유아검진 메모</title><style>@page{size:A4;margin:12mm}body{font-family:system-ui,"Malgun Gothic",sans-serif;font-size:11.5px;color:#191F28;max-width:780px;margin:16px auto;padding:0 12px}h1{font-size:16px;margin:0 0 2px}p{margin:3px 0}table{border-collapse:collapse;width:100%;margin:6px 0}th,td{border:1px solid #cfd4da;padding:4px 6px;vertical-align:top;text-align:left}th{background:#f2f4f6;width:16%}.need{color:#c2410c;font-weight:700}ol{margin:4px 0;padding-left:18px}li{margin:0 0 9px}li .ans{display:block;border-bottom:1px solid #999;height:14px;margin-top:2px}.xs{font-size:9.5px;color:#6b7684}</style>' +
    '<h1>쌍둥이 1차 영유아건강검진 메모 — ' + dayKey(now) + '</h1><p>' + esc(cfg.birthDate) + ' 출생 · 재태 37+0주 · 생후 ' + dayOfLife(now, cfg) + '일 · ' + esc(NAME('D')) + '(여) · ' + esc(NAME('S')) + '(남, 장회전이상 수술 후 퇴원) · 두 아이 모두 직수·모유 젖병·분유</p>' +
    '<table><tr><th></th><th>' + esc(NAME('D')) + '</th><th>' + esc(NAME('S')) + '</th></tr>' + rows.map(([k, f]) => '<tr><th>' + k + '</th>' + td(D[f]) + td(S[f]) + '</tr>').join('') + '</table>' +
    (fl.length ? '<p><b>앱 경고</b> ' + fl.map(f => esc(f.text)).join(' · ') + '</p>' : '<p><b>앱 경고</b> 없음</p>') +
    '<p><b>질문</b> (답을 앱 → 설정 → 소아과 질문지에 적으면 기준이 바뀌어요)</p><ol>' + Q.map(q => '<li>' + q + '<span class="ans"></span></li>').join('') + '</ol>' +
    '<p class="xs">계산: WHO Child Growth Standards 2006 일별 LMS(z·백분위), WHO Growth Velocity Standards 2009(출생~60일 g/일 · 1개월 증가량), NICE NG75 1.1.2·1.1.4·1.2.1, INTERGROWTH-21st Newborn Size(Villar 2014, 원표 대조 확인 필요). 1칸 = 2/3 SD. 기준값 ' + (cfg.th.confirmed ? '소아과 확인됨' + (cfg.th.confirmedAt ? ' ' + fmtMD(cfg.th.confirmedAt) : '') : '소아과 확인 전 기본값') + '. 앱은 진단하지 않아요.</p>';
}
async function download(kind) {
  const dl = window.claude && window.claude.use ? await window.claude.use('downloads') : null;
  if (!dl && kind === 'checkup') { const w = window.open('', '_blank'); if (w) { w.document.write(checkupHtml()); w.document.close(); } else toast('팝업이 막혔어요. 기록 탭 → 진료용 7일 화면을 캡처해 주세요.', true); return; }
  if (!dl) { toast('여기서는 파일 저장을 쓸 수 없어요. 화면 캡처를 써 주세요.', true); return; }
  const stamp = dayKey(Date.now());
  let filename, data;
  if (kind === 'csv') {
    const q = v => '"' + String(v ?? '').replace(/"/g, '""') + '"';
    const lines = [['시각', '종류', '아기', '기록자', '내용', 'ml', '원본'].map(q).join(',')];
    for (const e of state.events) lines.push([new Date(e.t).toLocaleString('ko-KR'), e.type, NAME(e.baby), e.by, describe(e), e.type === 'session' ? sessionMl(e) : (e.ml ?? ''), JSON.stringify(e)].map(q).join(','));
    filename = 'twin-feeding-' + stamp + '.csv'; data = '﻿' + lines.join('\n');
  } else if (kind === 'checkup') {
    filename = 'twin-checkup-' + stamp + '.html';
    data = checkupHtml();
  } else {
    filename = 'twin-feeding-report-' + stamp + '.html';
    data = '<!doctype html><meta charset="utf-8"><title>쌍둥이 수유 리포트 ' + stamp + '</title><style>body{font-family:system-ui,"Malgun Gothic",sans-serif;max-width:760px;margin:24px auto;padding:0 16px;color:#191F28}table{border-collapse:collapse;width:100%;font-size:13px}th,td{border-bottom:1px solid #ccc;padding:6px;text-align:right}th:first-child,td:first-child{text-align:left}.bad{color:#EF4452;font-weight:700}.xs,.muted{color:#8B95A1;font-size:12px}svg{display:none}h2{font-size:17px}</style>' + $('#report').innerHTML;
  }
  try { await dl.save({ filename, data }); } catch (e) { if (e && e.code !== 'declined') toast('저장하지 못했어요 (' + (e.code || '오류') + ')', true); }
}
/* ---------- 렌더 ---------- */
function render() {
  const ae = document.activeElement;
  if (ae && $('#main').contains(ae) && /INPUT|TEXTAREA|SELECT/.test(ae.tagName)) { state.pending = true; return; }
  if (!$('#sheet').hidden) { state.pending = true; return; }
  state.pending = false;
  validTab();
  document.documentElement.dataset.night = state.night ? '1' : '0';
  $('#night').setAttribute('aria-pressed', state.night);
  $('#dol').textContent = '생후 ' + dayOfLife(Date.now(), state.cfg) + '일';
  const sy = $('#sync'); sy.className = 'sync ' + (state.mode === 'db' ? 'ok' : state.mode === 'db-wait' || state.mode === 'loading' ? '' : 'warn');
  sy.title = state.mode === 'db' ? '공유 중' : '공유 안 됨';
  const views = { feed: viewFeed, todo: viewTodo, kids: viewKids, milk: viewMilk, log: viewLog };
  $('#main').innerHTML = (state.me ? undoBar() : '') + (state.me ? (views[state.tab] || viewFeed)() : viewRole());
  // 아빠 할 일 화면의 하단 고정 빠른 기록 (고른 아기에게)
  const dock = state.me === 'dad' && state.tab === 'todo';
  $('#dock').hidden = !dock;
  $('#mainEl').classList.toggle('with-dock', dock);
  if (dock) $('#dockIn').innerHTML = babySeg('dockseg') + '<div class="quick four">' + qk('wet', 'pee', 'pee', '소변') + qk('stool', 'poop', 'poop', '대변') + qk('both', 'both', 'diaper', '둘 다') + qk('bottle', 'bottle', 'bottle', '젖병') + '</div>';
  const tabs = TABS[state.me] || [];
  const urgent = state.me === 'dad' ? tasks(state.events, state.bags, state.cfg, Date.now()).filter(t => t.kind === 'stale' || t.kind === 'process' || t.kind === 'expired' || (t.kind === 'wash' && t.urgent)).length : 0;
  $('#tabs').innerHTML = tabs.map(([id, label, ic]) => '<button data-tab="' + id + '" aria-current="' + (id === state.tab ? 'page' : 'false') + '">' + icon(ic) + label + (id === 'todo' && urgent ? '<span class="badge">' + urgent + '</span>' : '') + '</button>').join('');
  $('nav.tabs').hidden = !state.me;
  tick();
}
const longWarned = new Set();
const clockText = t => { const s = Math.max(0, Math.floor((Date.now() - t) / 1000)); return (s >= 3600 ? Math.floor(s / 3600) + ':' : '') + pad(Math.floor(s / 60) % 60) + ':' + pad(s % 60); };
function tick() {
  const now = Date.now(), open = openSessions();
  // ntfy를 쓰면 30분 경고는 서버가 보내므로 이 폰에서는 울리지 않음
  const ntfy = state.links && state.links.ntfy;
  for (const r of open) if (!ntfy && state.me === 'dad' && state.standby && r.kind !== 'pump' && isNight(now) && now - r.t > 30 * 60e3 && !longWarned.has(r.id) && !inWindow(now, state.cfg.dadSleep)) {
    longWarned.add(r.id); chime(); try { navigator.vibrate && navigator.vibrate([300, 150, 300]); } catch {}
    toast('엄마 수유가 30분 넘었어요. 아기를 안고 잠들지 않았는지 봐 주세요.', true, 15000);
  }
  document.querySelectorAll('[data-clock]').forEach(el => { const r = open.find(x => x.id === el.dataset.clock); if (r) el.textContent = clockText(r.t); });
}
setInterval(tick, 1000);
setInterval(() => { if ($('#sheet').hidden) render(); reconcileBottles(); }, 30000);
document.addEventListener('focusout', () => setTimeout(() => { if (state.pending && $('#sheet').hidden) render(); }, 0));

/* ---------- 이벤트 위임 ---------- */
document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.closest('#panel')) return;
  const d = b.dataset;
  if (d.tab || d.go) { state.tab = d.tab || d.go; ls.set('tf.tab2', state.tab); render(); window.scrollTo(0, 0); return; }
  if (d.role) { state.me = d.role; ls.set('tf.me', state.me); state.tab = null; render(); return; }
  if (d.pickbaby) { setBaby(d.pickbaby); state.side = null; render(); return; }
  if (b.id === 'night') { state.night = !state.night; ls.set('tf.night', state.night); render(); return; }
  if (b.id === 'gear') return settingsSheet();
  if (b.id === 'cryhelp') return crySheet();
  if (d.safesleep) return safeSleepSheet();
  if (d.careitem) return careSheet(d.carebaby, d.careitem);
  if (d.start) return startSession(d.start, d.start === 'pump' ? null : d.tandem ? 'both' : state.baby);
  if (d.end) { const r = state.events.find(x => x.id === d.end); if (r) endSession(r); return; }
  if (d.cancel) { const r = state.events.find(x => x.id === d.cancel); if (r) cancelSession(r); return; }
  if (d.switch) { const r = state.events.find(x => x.id === d.switch); if (r) switchSide(r); return; }
  if (d.stale) { const r = state.events.find(x => x.id === d.stale); if (r) staleSheet(r); return; }
  if (d.plan) return planSheet(d.plan);
  if (d.tlf) { state.tlFilter = d.tlf; ls.set('tf.tlf', d.tlf); render(); return; }
  if (d.tlb) { state.tlBaby = d.tlb; ls.set('tf.tlb', d.tlb); render(); return; }
  if (d.side) { state.side = d.side; render(); return; }
  if (d.proc) { const r = state.events.find(x => x.id === d.proc); if (r) processSheet(r); return; }
  if (d.wash) return washDone(Number(d.wash));
  if (d.bag) { const bg = state.bags[d.bag]; if (bg) bagSheet(bg); return; }
  if (d.ev) { const r = state.events.find(x => x.id === d.ev); if (r) eventSheet(r); return; }
  if (d.add) return addSheet();
  if (d.logview) { state.logView = d.logview; render(); return; }
  if (b.id === 'standby') {
    state.standby = !state.standby;
    if (state.standby) { try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); await audio.resume(); chime(); } catch {} lockScreen(); }
    else if (wakeLock) { try { wakeLock.release(); } catch {} wakeLock = null; }
    render(); return;
  }
  if (b.id === 'undo' && state.undos && state.undos.length) { const u = state.undos[state.undos.length - 1]; if (await act(u.fn, '되돌렸어요')) { state.undos = state.undos.filter(x => x !== u); render(); } return; }
  if (b.id === 'dl-html') return download('html');
  if (b.id === 'dl-csv') return download('csv');
  switch (d.q) {
    case 'wet': return quickDiaper(true, false);
    case 'stool': return quickDiaper(false, true);
    case 'both': return quickDiaper(true, true);
    case 'bottle': return bottleSheet();
    case 'weightD': return weightSheet('D');
    case 'weightS': return weightSheet('S');
    case 'mom': return momSheet();
    case 'note': return noteSheet();
    case 'temp': return tempSheet(state.baby);
    case 'stoolc': return stoolColorSheet(state.baby);
    case 'mile': return mileSheet(state.baby);
    case 'expbase': return expSheet(state.baby, 'base');
    case 'expstage': return expSheet(state.baby, 'stage');
    case 'expstop': return expSheet(state.baby, 'stop');
    case 'clinic': return clinicSheet();
    case 'checkup': return download('checkup');
  }
});

render();
Store.init();
})();
