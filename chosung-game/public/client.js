// 사회자·참가자 화면 공용: 소켓 연결, 서버 시계 맞추기, 작은 DOM 도우미.
(function () {
  const socket = io({ transports: ['websocket', 'polling'] });
  let offset = 0; // serverNow - clientNow

  // 서버 시계 맞추기: 여러 번 재서 왕복 시간이 가장 짧은 측정값을 쓴다
  async function syncClock() {
    let best = null;
    for (let i = 0; i < 5; i++) {
      const t0 = Date.now();
      const server = await new Promise((res) => socket.timeout(3000).emit('time', null, (err, v) => res(err ? null : v)));
      const t1 = Date.now();
      if (server == null) continue;
      const rtt = t1 - t0;
      if (!best || rtt < best.rtt) best = { rtt, offset: server + rtt / 2 - t1 };
    }
    if (best) offset = best.offset;
  }

  const now = () => Date.now() + offset;
  const emit = (ev, arg) => new Promise((res) => socket.timeout(8000).emit(ev, arg, (err, v) => res(err ? { error: '서버 응답이 없습니다.' } : v)));

  const $ = (sel, el = document) => el.querySelector(sel);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

  let toastTimer;
  function toast(msg) {
    let el = $('#toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'toast';
      el.className = 'toast';
      el.setAttribute('role', 'status');
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 2600);
  }

  // 연결 상태 표시
  function connBadge() {
    let el = $('#conn');
    if (!el) {
      el = document.createElement('div');
      el.id = 'conn';
      el.className = 'status hidden';
      el.textContent = '연결 끊김 · 다시 연결하는 중…';
      document.body.appendChild(el);
    }
    return el;
  }
  socket.on('disconnect', () => connBadge().classList.remove('hidden'));
  socket.on('connect', () => {
    connBadge().classList.add('hidden');
    syncClock();
  });

  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
    del(k) { try { localStorage.removeItem(k); } catch {} },
  };

  // 라운드 안의 단계: countdown(3·2·1) → bet(초성 공개, 베팅) → write(단어 쓰기)
  function remaining(round) {
    const t = now();
    if (t < round.betStartsAt) return { stage: 'countdown', pre: Math.ceil((round.betStartsAt - t) / 1000), left: round.endsAt - round.startsAt, frac: 1 };
    if (t < round.startsAt) {
      const left = round.startsAt - t;
      return { stage: 'bet', pre: 0, left, frac: left / (round.startsAt - round.betStartsAt) };
    }
    const left = Math.max(0, round.endsAt - t);
    return { stage: 'write', pre: 0, left, frac: left / (round.endsAt - round.startsAt) };
  }

  const signed = (n) => (n > 0 ? '+' + n : n < 0 ? '−' + Math.abs(n) : '0');

  // 공동 순위 (점수가 같으면 같은 등수: 1, 2, 2, 2, 5)
  function ranks(rows) {
    return rows.map((r, i) => (i > 0 && rows[i - 1].score === r.score ? null : i + 1)).reduce((acc, v, i) => (acc.push(v ?? acc[i - 1]), acc), []);
  }

  window.App = { socket, now, emit, $, esc, toast, store, remaining, syncClock, ranks, signed };
})();
