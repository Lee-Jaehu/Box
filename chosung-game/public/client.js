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
  const emit = (ev, arg) => new Promise((res) => socket.timeout(8000).emit(ev, arg, (err, v) => res(err ? { error: '서버 응답이 없습니다. 연결을 확인하세요.' } : v)));

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const icon = (name, cls = '') => `<svg class="ic ${cls}" aria-hidden="true"><use href="/icons.svg#i-${name}"/></svg>`;

  let toastTimer;
  function toast(msg) {
    let el = $('#toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'toast';
      el.setAttribute('role', 'status');
      document.body.appendChild(el);
    }
    el.className = 'toast';
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 2800);
  }

  // 연결 상태 표시
  function connBadge() {
    let el = $('#conn');
    if (!el) {
      el = document.createElement('div');
      el.id = 'conn';
      el.className = 'conn hidden';
      el.setAttribute('role', 'status');
      el.textContent = '연결이 끊겼어요. 다시 연결하는 중…';
      document.body.appendChild(el);
    }
    return el;
  }
  socket.on('disconnect', () => connBadge().classList.remove('hidden'));
  // 브라우저가 오프라인을 알면 서버 응답을 기다리지 않고 바로 표시
  addEventListener('offline', () => {
    const el = connBadge();
    el.textContent = '인터넷 연결이 끊겼어요. 연결되면 자동으로 이어집니다.';
    el.classList.remove('hidden');
  });
  const wake = () => {
    if (!socket.connected) return socket.connect();
    // 소켓이 끊기지 않은 채 네트워크만 잠깐 끊겼다 돌아온 경우: 표시만 거두고 시계를 다시 맞춘다
    connBadge().classList.add('hidden');
    syncClock();
  };
  addEventListener('online', () => {
    connBadge().textContent = '다시 연결하는 중…';
    wake();
  });
  // 휴대폰 화면이 꺼졌다 켜지거나 다른 앱에서 돌아오면 즉시 재연결 시도 + 시계 다시 맞춤
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') wake();
  });
  socket.on('connect', () => {
    connBadge().classList.add('hidden');
    syncClock();
  });

  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
    del(k) { try { localStorage.removeItem(k); } catch {} },
  };

  // 라운드 단계: countdown(3·2·1) → write. 일시정지 중에는 멈춘 시각 기준으로 계산해 화면이 멈춘다.
  function remaining(round) {
    const t = round.pausedAt != null ? round.pausedAt : now();
    if (t < round.startsAt) return { stage: 'countdown', pre: Math.ceil((round.startsAt - t) / 1000), left: round.endsAt - round.startsAt, frac: 1, paused: round.pausedAt != null };
    const left = Math.max(0, round.endsAt - t);
    return { stage: 'write', pre: 0, left, frac: left / (round.endsAt - round.startsAt), paused: round.pausedAt != null };
  }

  // 공동 순위 (점수가 같으면 같은 등수: 1, 2, 2, 2, 5)
  function ranks(rows) {
    return rows.map((r, i) => (i > 0 && rows[i - 1].score === r.score ? null : i + 1)).reduce((acc, v, i) => (acc.push(v ?? acc[i - 1]), acc), []);
  }

  // 이름 → 아바타 색(6색 중 하나)과 첫 글자. 같은 이름은 어느 화면에서나 같은 색.
  // 들어온 순서대로 여섯 색을 돌려 쓴다 → 여섯 명까지는 모두 다른 색. 금색은 점수 전용이라 쓰지 않는다.
  const HUES = ['#ff8a5b', '#4fd1a5', '#5ec8ff', '#b892ff', '#ff7eb6', '#a8e05f'];
  const order = new Map();
  function setRoster(players) {
    players.forEach((p, i) => order.set(p.name, i));
  }
  function avatar(name, size = '') {
    let i = order.get(name);
    if (i == null) {
      i = 0;
      for (const ch of String(name)) i = (i * 31 + ch.codePointAt(0)) >>> 0;
    }
    const first = [...String(name).trim()][0] || '?';
    return `<span class="av ${size}" style="--h:${HUES[i % HUES.length]}" aria-hidden="true">${esc(first)}</span>`;
  }

  // 확인 대화상자. 되돌릴 수 없는 동작 앞에서만 쓴다.
  function confirmBox({ title, body, ok, danger }) {
    return new Promise((resolve) => {
      const d = document.createElement('dialog');
      d.innerHTML = `<form method="dialog" class="sheet">
        <h2>${esc(title)}</h2><p>${esc(body)}</p>
        <div class="acts"><button class="btn btn-quiet" value="no">취소</button><button class="btn ${danger ? 'btn-danger' : 'btn-go'}" value="yes">${esc(ok)}</button></div>
      </form>`;
      document.body.appendChild(d);
      d.addEventListener('close', () => {
        resolve(d.returnValue === 'yes');
        d.remove();
      });
      d.showModal();
      d.querySelector('[value="yes"]').focus();
    });
  }

  // 숫자 올라가기 (결과 공개 때만)
  function countUp(el, to, ms = 700) {
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduce || to === 0) {
      el.textContent = to;
      return;
    }
    const t0 = performance.now();
    const step = (t) => {
      const p = Math.min(1, (t - t0) / ms);
      el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3)));
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  window.App = { socket, now, emit, $, $$, esc, icon, toast, store, remaining, syncClock, ranks, avatar, setRoster, confirmBox, countUp };
})();
