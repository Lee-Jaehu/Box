// 방 하나의 상태 머신. 시간은 항상 인자(now)로 받아서 테스트에서 시계를 조작할 수 있다.
//
//   lobby ──start──▶ round ──(시간 종료)──▶ review ──reveal──▶ reveal ──next──▶ round …
//                     (3초 카운트다운 → 베팅 → 쓰기)   ▲            │
//                                                    └──reopen────┘        마지막 라운드 후 ▶ final
const crypto = require('crypto');
const Hangul = require('../public/shared/hangul');
const { score, resolve, settleBet } = require('./scoring');

const GRACE_MS = 700; // 마감 직후 네트워크 지연분은 받아준다
const COUNTDOWN_MS = 3000;
const MAX_WORDS = 200;
const MAX_RAW = 200;
const MAX_BET = 5;

const token = () => crypto.randomBytes(12).toString('base64url');

const DEFAULT_SETTINGS = {
  maxPlayers: 20,
  roundSeconds: 40,
  rounds: 5,
  difficulty: 'normal', // easy | normal | hard | three | custom
  customPatterns: [], // difficulty=custom 일 때 순서대로 출제
  betting: true, // 예측 베팅: 초성을 본 뒤 '안 겹치는 단어 수'를 0~5로 건다
  betSeconds: 10,
};

class Room {
  constructor({ code, dict, rng = Math.random, settings = {} }) {
    this.code = code;
    this.dict = dict;
    this.rng = rng;
    this.hostToken = token();
    this.settings = { ...DEFAULT_SETTINGS, ...settings };
    this.players = new Map(); // id -> player
    this.phase = 'lobby';
    this.roundNo = 0;
    this.results = []; // 확정된 라운드 결과
    this.used = new Set();
    this.round = null;
  }

  // ---------- 참가 ----------
  join({ name, playerToken }) {
    if (playerToken) {
      const p = [...this.players.values()].find((x) => x.token === playerToken);
      if (p) return { player: p, rejoined: true };
    }
    const clean = String(name || '').normalize('NFC').trim().slice(0, 12);
    if (!clean) return { error: '이름을 입력하세요.' };
    if ([...this.players.values()].some((p) => p.name === clean)) return { error: `'${clean}' 이름은 이미 사용 중입니다.` };
    if (this.players.size >= this.settings.maxPlayers) return { error: `정원(${this.settings.maxPlayers}명)이 찼습니다.` };
    const p = { id: 'p' + (this.players.size + 1) + '-' + token().slice(0, 4), token: token(), name: clean, connected: true, joinedRound: this.roundNo };
    this.players.set(p.id, p);
    return { player: p, rejoined: false };
  }

  kick(id) {
    this.players.delete(id);
  }

  updateSettings(s) {
    if (this.phase !== 'lobby' && this.phase !== 'final') return { error: '게임 중에는 설정을 바꿀 수 없습니다.' };
    const n = (v, lo, hi, d) => (Number.isFinite(+v) ? Math.min(hi, Math.max(lo, Math.round(+v))) : d);
    const next = { ...this.settings };
    if ('maxPlayers' in s) next.maxPlayers = n(s.maxPlayers, 2, 100, next.maxPlayers);
    if ('roundSeconds' in s) next.roundSeconds = n(s.roundSeconds, 10, 300, next.roundSeconds);
    if ('rounds' in s) next.rounds = n(s.rounds, 1, 30, next.rounds);
    if ('difficulty' in s && ['easy', 'normal', 'hard', 'three', 'custom'].includes(s.difficulty)) next.difficulty = s.difficulty;
    if ('betting' in s) next.betting = s.betting === true || s.betting === 'true';
    if ('betSeconds' in s) next.betSeconds = n(s.betSeconds, 3, 60, next.betSeconds);
    if ('customPatterns' in s) {
      next.customPatterns = String(s.customPatterns)
        .split(/[\s,]+/)
        .map((x) => x.normalize('NFC'))
        .filter((x) => x && [...x].every((c) => Hangul.CHO.includes(c)));
    }
    if (next.difficulty === 'custom' && !next.customPatterns.length) return { error: '직접 출제할 초성을 입력하세요. 예: ㅅㄱ ㄱㅊ' };
    if (next.maxPlayers < this.players.size) return { error: `이미 ${this.players.size}명이 들어와 있습니다.` };
    this.settings = next;
    return { ok: true };
  }

  pickPattern() {
    const s = this.settings;
    if (s.difficulty === 'custom') return s.customPatterns[this.roundNo % s.customPatterns.length];
    const pool = this.dict.pools[s.difficulty] || this.dict.pools.normal;
    let fresh = pool.filter((p) => !this.used.has(p));
    if (!fresh.length) fresh = pool;
    return fresh[Math.floor(this.rng() * fresh.length)];
  }

  // ---------- 라운드 ----------
  start(now, pattern) {
    if (!['lobby', 'reveal'].includes(this.phase)) return { error: '지금은 라운드를 시작할 수 없습니다.' };
    if (this.phase === 'reveal' && this.roundNo >= this.settings.rounds) return { error: '마지막 라운드가 끝났습니다.' };
    const p = pattern || this.pickPattern();
    this.used.add(p);
    this.roundNo += 1;
    this.phase = 'round';
    const betStartsAt = now + COUNTDOWN_MS;
    const startsAt = betStartsAt + (this.settings.betting ? this.settings.betSeconds * 1000 : 0);
    this.round = {
      no: this.roundNo,
      pattern: p,
      betting: this.settings.betting,
      betStartsAt, // 초성 공개 + 베팅 시작
      startsAt, // 쓰기 시작
      endsAt: startsAt + this.settings.roundSeconds * 1000,
      bets: new Map(), // playerId -> 0..MAX_BET (안 고르면 0)
      entries: new Map(), // playerId -> [{word, at}]
      rejected: [], // {pid, raw, word, status, at} — 로그용 원본
      raw: [], // 모든 원본 입력 (정규화 규칙 조정용)
      decisions: new Map(), // word -> true/false (사회자 판정)
      merges: {}, // alias -> canonical
      challenges: new Map(), // word -> Set(playerId)
      result: null,
    };
    return { ok: true };
  }

  isOpen(now) {
    return this.phase === 'round' && now >= this.round.startsAt && now <= this.round.endsAt + GRACE_MS;
  }

  submit(pid, raw, now) {
    if (!this.players.has(pid)) return { error: '참가자가 아닙니다.' };
    if (!this.isOpen(now)) return { error: this.phase === 'round' && now < this.round.startsAt ? '아직 시작 전입니다.' : '제출 시간이 끝났습니다.', closed: true };
    const r = this.round;
    if (!r.entries.has(pid)) r.entries.set(pid, []);
    const mine = r.entries.get(pid);
    const out = [];
    for (const piece of Hangul.splitEntries(String(raw).slice(0, MAX_RAW))) {
      const c = Hangul.check(piece, r.pattern);
      r.raw.push({ pid, raw: piece, word: c.word, status: c.status, at: now - r.startsAt });
      let status = c.status;
      if (status === 'ok' && mine.some((m) => m.word === c.word)) status = 'repeat';
      if (status === 'ok' && mine.length >= MAX_WORDS) status = 'limit';
      if (status === 'ok') mine.push({ word: c.word, at: now - r.startsAt });
      out.push({ raw: piece, word: c.word, status });
    }
    return { results: out, words: this.myList(pid) };
  }

  // 베팅: 초성이 공개된 뒤부터 쓰기 시작 직전(+유예)까지, 몇 번이든 바꿀 수 있다
  placeBet(pid, amount, now) {
    if (!this.players.has(pid)) return { error: '참가자가 아닙니다.' };
    const r = this.round;
    if (this.phase !== 'round' || !r.betting) return { error: '지금은 베팅할 수 없습니다.' };
    if (now < r.betStartsAt || now > r.startsAt + GRACE_MS) return { error: '베팅 시간이 아닙니다.', closed: true };
    // null·''·true 같은 값이 Number()로 0/1이 되지 않도록 정수나 숫자 문자열만 받는다
    const v = typeof amount === 'number' || (typeof amount === 'string' && /^\d+$/.test(amount)) ? Number(amount) : NaN;
    if (!Number.isInteger(v) || v < 0 || v > MAX_BET) return { error: `0~${MAX_BET} 사이로 걸 수 있습니다.` };
    r.bets.set(pid, v);
    return { ok: true, bet: v };
  }

  myList(pid) {
    return (this.round?.entries.get(pid) || []).map((m) => ({ word: m.word, inDict: this.inDict(m.word) }));
  }

  removeWord(pid, word, now) {
    if (!this.isOpen(now)) return { error: '제출 시간이 끝났습니다.' };
    const mine = this.round.entries.get(pid) || [];
    const i = mine.findIndex((m) => m.word === word);
    if (i >= 0) mine.splice(i, 1);
    return { words: this.myList(pid) };
  }

  // 서버 타이머가 부른다. 이미 끝났으면 아무것도 안 함.
  close(now) {
    if (this.phase !== 'round' || now < this.round.endsAt + GRACE_MS) return false;
    this.phase = 'review';
    return true;
  }

  forceClose(now) {
    if (this.phase !== 'round') return false;
    this.round.endsAt = Math.min(this.round.endsAt, now);
    this.phase = 'review';
    return true;
  }

  // ---------- 검토 ----------
  inDict(word) {
    return this.dict.has(word);
  }

  verdict(word) {
    const d = this.round.decisions.get(word);
    return d === undefined ? this.inDict(word) : d;
  }

  decide(word, value) {
    if (this.phase !== 'review') return { error: '검토 단계가 아닙니다.' };
    if (value === null) this.round.decisions.delete(word);
    else this.round.decisions.set(word, !!value);
    return { ok: true };
  }

  merge(alias, canonical) {
    if (this.phase !== 'review') return { error: '검토 단계가 아닙니다.' };
    if (alias === canonical) return { error: '같은 단어입니다.' };
    if (Hangul.chosung(alias) !== Hangul.chosung(canonical)) return { error: '초성이 다른 단어는 묶을 수 없습니다.' };
    if (resolve(canonical, this.round.merges) === alias) return { error: '순환 묶음입니다.' };
    this.round.merges[alias] = canonical;
    return { ok: true };
  }

  unmerge(alias) {
    if (this.phase !== 'review') return { error: '검토 단계가 아닙니다.' };
    delete this.round.merges[alias];
    return { ok: true };
  }

  challenge(pid, word) {
    if (this.phase !== 'review' || !this.players.has(pid)) return { error: '지금은 이의를 걸 수 없습니다.' };
    const c = this.round.challenges;
    if (!c.has(word)) c.set(word, new Set());
    const s = c.get(word);
    s.has(pid) ? s.delete(pid) : s.add(pid);
    return { ok: true };
  }

  entriesObject() {
    // 아무것도 안 쓴 사람도 결과에 0점으로 나오도록 전원을 넣는다
    const o = {};
    for (const pid of this.players.keys()) o[pid] = (this.round.entries.get(pid) || []).map((m) => m.word);
    return o;
  }

  tally() {
    return score(this.entriesObject(), (w) => this.verdict(w), this.round.merges);
  }

  // ---------- 공개 ----------
  reveal() {
    if (this.phase !== 'review') return { error: '검토 단계가 아닙니다.' };
    const t = this.tally();
    const written = new Set(Object.keys(t.byWord));
    for (const a of Object.keys(this.round.merges)) written.add(a);
    // 라운드 점수 = 나만 쓴 단어 수(base) + 베팅 정산(bonus)
    const detail = {};
    for (const [pid, v] of Object.entries(t.perPlayer)) {
      const bet = this.round.betting ? this.round.bets.get(pid) || 0 : 0;
      const bonus = settleBet(v.score, bet);
      detail[pid] = { base: v.score, bet, bonus, score: v.score + bonus };
    }
    this.round.result = {
      no: this.round.no,
      pattern: this.round.pattern,
      betting: this.round.betting,
      detail,
      scores: Object.fromEntries(Object.entries(detail).map(([pid, d]) => [pid, d.score])),
      tally: t,
      examples: this.dict.examples(this.round.pattern, written),
    };
    this.results.push(this.round.result);
    this.phase = 'reveal';
    return { ok: true };
  }

  reopen() {
    if (this.phase !== 'reveal') return { error: '공개 단계가 아닙니다.' };
    this.results.pop();
    this.round.result = null;
    this.phase = 'review';
    return { ok: true };
  }

  finish() {
    if (this.phase !== 'reveal' && this.phase !== 'lobby') return { error: '지금은 끝낼 수 없습니다.' };
    this.phase = 'final';
    return { ok: true };
  }

  resetGame() {
    this.phase = 'lobby';
    this.roundNo = 0;
    this.results = [];
    this.used.clear();
    this.round = null;
    return { ok: true };
  }

  totals() {
    const t = {};
    for (const p of this.players.values()) t[p.id] = 0;
    for (const r of this.results) for (const [pid, s] of Object.entries(r.scores)) if (pid in t) t[pid] += s;
    return t;
  }

  // ---------- 화면용 스냅샷 ----------
  reviewList() {
    const r = this.round;
    const t = this.tally();
    const name = (id) => this.players.get(id)?.name || '?';
    const aliasesOf = {};
    for (const a of Object.keys(r.merges)) (aliasesOf[resolve(a, r.merges)] ||= []).push(a);
    return Object.entries(t.byWord)
      .map(([word, info]) => ({
        word,
        aliases: aliasesOf[word] || [],
        players: info.players.map(name),
        count: info.players.length,
        inDict: this.inDict(word),
        decision: r.decisions.has(word) ? r.decisions.get(word) : null,
        accepted: info.accepted,
        challenges: [...(r.challenges.get(word) || [])].map(name),
      }))
      .sort((a, b) => Number(a.accepted) - Number(b.accepted) || b.challenges.length - a.challenges.length || a.word.localeCompare(b.word, 'ko'));
  }

  publicState(now, viewer /* 'host' | playerId */) {
    const r = this.round;
    const isHost = viewer === 'host';
    const totals = this.totals();
    const players = [...this.players.values()].map((p) => ({
      id: p.id,
      name: p.name,
      connected: p.connected,
      total: totals[p.id] || 0,
      // 라운드 중엔 단어 수만 공개 (사회자 화면은 프로젝터에 비치므로 단어를 보여주지 않는다)
      count: r && r.entries.get(p.id) ? r.entries.get(p.id).length : 0,
      // 베팅 금액은 공개 전까지 비밀. 걸었는지 여부만 보인다.
      betPlaced: !!(r && r.bets.has(p.id)),
    }));
    const s = {
      code: this.code,
      phase: this.phase,
      settings: this.settings,
      roundNo: this.roundNo,
      players,
      serverNow: now,
      dictSize: this.dict.size,
      poolSizes: Object.fromEntries(Object.entries(this.dict.pools).map(([k, v]) => [k, v.length])),
    };
    if (r) {
      s.round = { no: r.no, pattern: r.pattern, betting: r.betting, betStartsAt: r.betStartsAt, startsAt: r.startsAt, endsAt: r.endsAt, maxBet: MAX_BET };
      // 카운트다운 중에는 초성도 숨긴다 (베팅 시작과 동시에 공개)
      if (now < r.betStartsAt && this.phase === 'round') s.round.pattern = null;
      if (!isHost) {
        s.myWords = this.myList(viewer);
        s.myBet = r.bets.has(viewer) ? r.bets.get(viewer) : null;
      }
      if (this.phase === 'review') {
        s.review = this.reviewList();
        if (!isHost) s.myChallenges = [...r.challenges].filter(([, set]) => set.has(viewer)).map(([w]) => w);
      }
      if (r.result) {
        const name = (id) => this.players.get(id)?.name || '?';
        s.result = {
          pattern: r.result.pattern,
          betting: r.result.betting,
          examples: r.result.examples,
          rows: Object.entries(r.result.tally.perPlayer)
            .map(([pid, v]) => ({ id: pid, name: name(pid), ...r.result.detail[pid], words: v.words }))
            .sort((a, b) => b.score - a.score || a.name.localeCompare(b.name, 'ko')),
          byWord: Object.fromEntries(Object.entries(r.result.tally.byWord).map(([w, i]) => [w, i.players.map(name)])),
        };
      }
    }
    s.lastRound = this.roundNo >= this.settings.rounds;
    return s;
  }

  // 시범 게임 데이터: 원본 입력을 그대로 남겨 정규화 규칙을 다듬는 데 쓴다.
  logRecord() {
    const r = this.round;
    if (!r || !r.result) return null;
    const name = (id) => this.players.get(id)?.name || id;
    return {
      room: this.code,
      round: r.no,
      pattern: r.pattern,
      seconds: this.settings.roundSeconds,
      raw: r.raw.map((x) => ({ ...x, pid: name(x.pid) })),
      decisions: Object.fromEntries(r.decisions),
      merges: r.merges,
      challenges: Object.fromEntries([...r.challenges].map(([w, s]) => [w, [...s].map(name)])),
      bets: r.betting ? Object.fromEntries([...this.players.keys()].map((pid) => [name(pid), r.result.detail[pid]])) : null,
      scores: Object.fromEntries(Object.entries(r.result.scores).map(([pid, v]) => [name(pid), v])),
    };
  }
}

module.exports = { Room, GRACE_MS, COUNTDOWN_MS, MAX_BET, DEFAULT_SETTINGS };
