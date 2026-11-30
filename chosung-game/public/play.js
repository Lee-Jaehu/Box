// 참가자 화면
(function () {
  const { socket, emit, $, esc, toast, store, remaining, ranks, signed } = App;
  const code = decodeURIComponent(location.pathname.split('/').pop() || '').toUpperCase();
  const KEY = 'chosung:player:' + code;
  let me = store.get(KEY); // { token, id, name }
  let state = null;

  $('#joinCode').textContent = code;

  const views = ['join', 'lobby', 'round', 'review', 'reveal', 'final', 'kicked'];
  function show(v) {
    for (const x of views) $('#v-' + x).classList.toggle('hidden', x !== v);
  }

  // ---------- 입장 / 재접속 ----------
  async function join(name) {
    const r = await emit('player:join', { code, name, token: me?.token });
    if (r.error) {
      if (me?.token) {
        // 저장된 토큰이 이 방에 없으면(서버 재시작 등) 새로 입장
        me = null;
        store.del(KEY);
      }
      $('#joinErr').textContent = r.error;
      show('join');
      return false;
    }
    me = { token: r.token, id: r.id, name: r.name };
    store.set(KEY, me);
    if (r.rejoined) toast('다시 연결됐어요. 적은 단어는 그대로 있어요.');
    return true;
  }

  socket.on('connect', () => {
    if (me?.token) join();
    else show('join');
  });

  $('#nameForm').addEventListener('submit', (e) => {
    e.preventDefault();
    $('#joinErr').textContent = '';
    join($('#name').value);
  });

  socket.on('kicked', () => {
    store.del(KEY);
    me = null;
    show('kicked');
  });

  // ---------- 입력: 한글 조합(IME) 중 Enter 처리 ----------
  // 조합 중에 Enter를 누르면 브라우저마다 동작이 다르다.
  //  - Chrome: keydown(isComposing=true) → compositionend. 이때 바로 제출하면 마지막 글자가 빠진다.
  //  - Safari: compositionend → keydown(keyCode 229, isComposing=false).
  // 조합 중 Enter에 바로 제출하고 입력창을 비우면, 직후 IME가 확정한 마지막 글자('가')가
  // 빈 입력창에 다시 들어가 다음 Enter에 '가'가 따로 제출된다 (흔한 버그).
  // 그래서 조합 중 Enter는 '보류'했다가 조합이 끝난 직후 제출한다.
  // 조합 종료 신호는 compositionend 가 없을 때도 있어서(확정이 input 이벤트로만 오는 경우)
  // 조합이 아닌 input 이벤트도 종료로 보고, 그래도 안 오면 300ms 뒤 제출한다.
  // 두 번 제출되는 경우는 제출 즉시 입력창을 비워서 막는다 (빈 입력은 무시).
  const input = $('#word');
  let composing = false;
  let pendingEnter = false;
  let fallback;
  const flush = () => {
    clearTimeout(fallback);
    if (!pendingEnter) return;
    pendingEnter = false;
    setTimeout(submit, 0);
  };
  input.addEventListener('compositionstart', () => (composing = true));
  input.addEventListener('compositionend', () => {
    composing = false;
    flush();
  });
  input.addEventListener('input', (e) => {
    if (!e.isComposing && composing) {
      composing = false;
      flush();
    }
  });
  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    if (e.isComposing || composing) {
      pendingEnter = true;
      clearTimeout(fallback);
      fallback = setTimeout(() => {
        composing = false;
        flush();
      }, 300);
      return;
    }
    submit();
  });

  const MSG = {
    repeat: (r) => `<span class="warn">이미 적은 단어: ${esc(r.word)}</span>`,
    mismatch: (r) => `<span class="bad">초성이 달라요: ${esc(r.word)} (${esc(Hangul.chosung(r.word))})</span>`,
    jamo: (r) => `<span class="bad">완성되지 않은 글자가 있어요: ${esc(r.raw)}</span>`,
    empty: (r) => `<span class="bad">한글 단어만 적을 수 있어요: ${esc(r.raw)}</span>`,
    limit: () => `<span class="bad">더 이상 적을 수 없어요</span>`,
  };

  async function submit() {
    const text = input.value;
    if (!text.trim()) return;
    input.value = '';
    const r = await emit('player:submit', { text });
    if (r.error) {
      $('#feedback').innerHTML = `<span class="bad">${esc(r.error)}</span>`;
      if (!r.closed) input.value = text;
      return;
    }
    const msgs = r.results.filter((x) => x.status !== 'ok').map((x) => MSG[x.status](x));
    $('#feedback').innerHTML = msgs.join(' · ');
    renderMine(r.words);
  }

  function renderMine(words) {
    $('#myWords').innerHTML = (words || [])
      .slice()
      .reverse()
      .map(
        (w) =>
          `<span class="chip" title="${w.inDict ? '' : '사전에 없는 단어 — 사회자가 인정해야 점수'}">${esc(w.word)}${w.inDict ? '' : ' <span class="tag warn">사전 X</span>'}<button aria-label="${esc(w.word)} 지우기" data-del="${esc(w.word)}">×</button></span>`,
      )
      .join('');
    $('#myCount').textContent = `${(words || []).length}개 적음`;
  }

  $('#myWords').addEventListener('click', async (e) => {
    const w = e.target.closest('[data-del]')?.dataset.del;
    if (!w) return;
    const r = await emit('player:remove', { word: w });
    if (r.error) toast(r.error);
    else renderMine(r.words);
    input.focus();
  });

  // ---------- 베팅 ----------
  function renderBet() {
    const r = state.round;
    const mine = state.myBet;
    $('#betBtns').innerHTML = Array.from({ length: r.maxBet + 1 }, (_, i) => `<button class="btn ${mine === i ? 'sel' : ''}" data-bet="${i}" aria-pressed="${mine === i}">${i}</button>`).join('');
    const tag = $('#myBetTag');
    tag.classList.toggle('hidden', !r.betting);
    tag.textContent = `베팅 ${mine ?? 0}`;
  }
  $('#betBtns').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-bet]');
    if (!b) return;
    const r = await emit('player:bet', { amount: Number(b.dataset.bet) });
    if (r.error) toast(r.error);
  });

  // ---------- 타이머 ----------
  let tick;
  let lastStage;
  function runTimer() {
    clearInterval(tick);
    lastStage = null;
    const draw = () => {
      if (!state || state.phase !== 'round') return clearInterval(tick);
      const t = remaining(state.round);
      const open = t.stage === 'write' && t.left > 0;
      $('#pattern').textContent = t.stage === 'countdown' ? t.pre : state.round.pattern || '…';
      $('#timer').textContent = t.stage === 'countdown' ? '준비' : t.stage === 'bet' ? `베팅 ${Math.ceil(t.left / 1000)}초` : Math.ceil(t.left / 1000) + '초';
      $('#bar').firstElementChild.style.width = t.frac * 100 + '%';
      $('#bar').classList.toggle('low', t.left < 5000);
      $('#betBox').classList.toggle('hidden', t.stage !== 'bet');
      input.classList.toggle('hidden', t.stage === 'bet');
      input.disabled = !open;
      if (open && lastStage !== 'write') input.focus();
      lastStage = t.stage;
    };
    draw();
    tick = setInterval(draw, 200);
  }

  // ---------- 화면 그리기 ----------
  const statusTag = (row) =>
    row.accepted
      ? row.decision === true ? '<span class="tag good">사회자 인정</span>' : '<span class="tag good">사전 O</span>'
      : row.decision === false ? '<span class="tag bad">사회자 기각</span>' : '<span class="tag warn">사전 X</span>';

  function renderRank(el, rows, myId) {
    const pos = ranks(rows);
    el.innerHTML = rows
      .map(
        (r, i) =>
          `<div class="rank ${r.id === myId ? 'me' : ''}"><div class="pos">${pos[i]}</div><div><b>${esc(r.name)}</b></div><div class="score">${r.score}</div></div>`,
      )
      .join('');
  }

  socket.on('state', (s) => {
    const prevPhase = state?.phase;
    const prevRound = state?.round?.no;
    state = s;
    if (!me) return;
    const lobbyText = `${s.players.length}명 참가 중 · ${s.settings.rounds}라운드 · 라운드당 ${s.settings.roundSeconds}초`;

    switch (s.phase) {
      case 'lobby':
        show('lobby');
        $('#hello').textContent = `${me.name}님, 환영합니다`;
        $('#lobbyCount').textContent = lobbyText + (s.settings.betting ? ' · 예측 베팅 켜짐' : '');
        $('#ruleBet').classList.toggle('hidden', !s.settings.betting);
        break;
      case 'round':
        show('round');
        $('#roundLabel').textContent = `${s.round.no} / ${s.settings.rounds} 라운드`;
        if (prevPhase !== 'round' || prevRound !== s.round.no) {
          $('#feedback').innerHTML = '';
          input.value = '';
          runTimer();
        }
        renderMine(s.myWords);
        renderBet();
        break;
      case 'review': {
        show('review');
        const mine = new Set((s.myWords || []).map((w) => w.word));
        const flagged = new Set(s.myChallenges || []);
        $('#reviewTable').innerHTML =
          '<tr><th>단어</th><th>쓴 사람</th><th>판정</th><th></th></tr>' +
          s.review
            .map(
              (r) => `<tr>
                <td><b>${esc(r.word)}</b>${r.aliases.length ? ` <span class="small muted">= ${r.aliases.map(esc).join(', ')}</span>` : ''}${mine.has(r.word) ? ' <span class="tag good">내 단어</span>' : ''}</td>
                <td class="small">${r.players.map(esc).join(', ')}</td>
                <td>${statusTag(r)}</td>
                <td><button class="btn tiny ${flagged.has(r.word) ? 'on-bad' : ''}" data-flag="${esc(r.word)}">⚑ 이의${r.challenges.length ? ' ' + r.challenges.length : ''}</button></td>
              </tr>`,
            )
            .join('');
        break;
      }
      case 'reveal': {
        show('reveal');
        const res = s.result;
        const my = res.rows.find((r) => r.id === me.id);
        $('#revealTitle').textContent = `${s.round.no}라운드 · ${res.pattern}`;
        $('#myScore').textContent = my ? signed(my.score) : '';
        $('#myScore').classList.toggle('neg', !!my && my.score < 0);
        $('#myBetResult').innerHTML =
          my && res.betting
            ? `나만 쓴 단어 <b>${my.base}</b> · 베팅 <b>${my.bet}</b> ${my.bet === 0 ? '' : my.bonus > 0 ? `<span class="tag good">성공 ${signed(my.bonus)}</span>` : `<span class="tag bad">실패 ${signed(my.bonus)}</span>`}`
            : '';
        $('#myResult').innerHTML = my
          ? my.words.map((w) => `<span class="w ${w.status}">${esc(w.word)}${w.status === 'dup' ? `<sup>${res.byWord[w.canonical].length}</sup>` : ''}</span>`).join('') || '<span class="muted">적은 단어가 없어요</span>'
          : '<span class="muted">이번 라운드에는 참여하지 않았어요</span>';
        const totals = s.players.map((p) => ({ id: p.id, name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
        $('#revealRank').innerHTML = '<h2>누적 순위</h2>';
        const div = document.createElement('div');
        renderRank(div, totals, me.id);
        $('#revealRank').appendChild(div);
        $('#examples').textContent = res.examples.length ? `아무도 안 쓴 단어: ${res.examples.join(', ')}` : '';
        break;
      }
      case 'final': {
        show('final');
        const totals = s.players.map((p) => ({ id: p.id, name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
        renderRank($('#finalRank'), totals, me.id);
        break;
      }
    }
  });

  $('#reviewTable').addEventListener('click', async (e) => {
    const w = e.target.closest('[data-flag]')?.dataset.flag;
    if (!w) return;
    const r = await emit('player:challenge', { word: w });
    if (r.error) toast(r.error);
  });

  show(me?.token ? 'lobby' : 'join');
})();
