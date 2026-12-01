// 참가자 화면
(function () {
  const { socket, emit, $, $$, esc, icon, toast, store, remaining, ranks, avatar, setRoster, countUp } = App;
  const code = decodeURIComponent(location.pathname.split('/').pop() || '').toUpperCase();
  const KEY = 'chosung:player:' + code;
  let me = store.get(KEY); // { token, id, name }
  let state = null;

  $('#joinCode').textContent = code;

  const views = ['join', 'lobby', 'round', 'review', 'reveal', 'final', 'kicked'];
  function show(v) {
    for (const x of views) $('#v-' + x).classList.toggle('hidden', x !== v);
  }
  function renderWho() {
    $('#who').innerHTML = me ? `${avatar(me.name)}<span>${esc(me.name)}</span>` : '';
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
      renderWho();
      return false;
    }
    me = { token: r.token, id: r.id, name: r.name };
    store.set(KEY, me);
    renderWho();
    if (r.rejoined) toast('다시 연결됐어요. 쓴 단어는 그대로 있어요.');
    return true;
  }

  socket.on('connect', () => {
    if (me?.token) join();
    else {
      show('join');
      $('#name').focus();
    }
  });

  $('#nameForm').addEventListener('submit', (e) => {
    e.preventDefault();
    $('#joinErr').textContent = '';
    join($('#name').value);
  });

  socket.on('kicked', () => {
    store.del(KEY);
    me = null;
    renderWho();
    show('kicked');
  });

  // ---------- 입력: 한글 조합(IME) 중 Enter 처리 ----------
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
  // 키보드가 열려 보이는 높이가 줄었거나(visualViewport), 화면 자체가 낮으면(가로 모드) 접힌 배치로
  function fitCompact() {
    const vv = window.visualViewport;
    const h = Math.min(innerHeight, vv ? vv.height : innerHeight);
    const on = h < 560;
    if (on !== document.body.classList.contains('compact')) document.body.classList.toggle('compact', on);
    if (on && document.activeElement === input) requestAnimationFrame(() => scrollTo(0, 0));
  }
  window.visualViewport?.addEventListener('resize', fitCompact);
  addEventListener('resize', fitCompact);
  input.addEventListener('focus', () => setTimeout(fitCompact, 250));
  input.addEventListener('blur', () => setTimeout(fitCompact, 250));
  fitCompact();

  $('#addBtn').addEventListener('click', () => {
    submit();
    input.focus();
  });

  const MSG = {
    repeat: (r) => `<span class="warn">이미 쓴 단어예요: ${esc(r.word)}</span>`,
    mismatch: (r) => `<span class="bad">초성이 달라요: ${esc(r.word)} (${esc(Hangul.chosung(r.word))})</span>`,
    jamo: (r) => `<span class="bad">글자가 덜 완성됐어요: ${esc(r.raw)}</span>`,
    empty: (r) => `<span class="bad">한글 단어만 쓸 수 있어요: ${esc(r.raw)}</span>`,
    limit: () => `<span class="bad">더 이상 쓸 수 없어요</span>`,
  };

  let known = new Set(); // 새로 들어온 칩만 등장 연출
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
    const bad = r.results.filter((x) => x.status !== 'ok').map((x) => MSG[x.status](x));
    const ok = r.results.filter((x) => x.status === 'ok').map((x) => x.word);
    $('#feedback').innerHTML = bad.length ? bad.join(' · ') : ok.length ? `<span class="good">추가했어요: ${ok.map(esc).join(', ')}</span>` : '';
    renderMine(r.words);
  }

  function renderMine(words) {
    words = words || [];
    $('#myWords').innerHTML = words.length
      ? words
          .slice()
          .reverse()
          .map(
            (w) =>
              `<span class="mchip ${known.has(w.word) ? '' : 'enter'}" title="${w.inDict ? '' : '사전에 없는 단어예요. 사회자가 인정하면 점수가 돼요.'}">${esc(w.word)}${w.inDict ? '' : '<span class="nd">사전에 없음</span>'}<button type="button" aria-label="${esc(w.word)} 지우기" data-del="${esc(w.word)}">${icon('x')}</button></span>`,
          )
          .join('')
      : '<span class="mine-empty">아직 쓴 단어가 없어요. 위 입력칸에 쓰고 Enter를 누르세요.</span>';
    known = new Set(words.map((w) => w.word));
    $('#myCount').textContent = `${words.length}개`;
  }

  $('#myWords').addEventListener('click', async (e) => {
    const w = e.target.closest('[data-del]')?.dataset.del;
    if (!w) return;
    const r = await emit('player:remove', { word: w });
    if (r.error) toast(r.error);
    else renderMine(r.words);
    input.focus();
  });

  // ---------- 타이머 ----------
  let tick;
  let lastStage;
  let lastPre;
  function runTimer() {
    clearInterval(tick);
    lastStage = null;
    lastPre = null;
    const draw = () => {
      if (!state || state.phase !== 'round') return clearInterval(tick);
      const r = state.round;
      const t = remaining(r);
      const open = t.stage === 'write' && t.left > 0 && !t.paused && !!r.pattern;
      if (t.stage === 'countdown') {
        if (lastPre !== t.pre) $('#glyph').innerHTML = `<div class="p-count tick num">${t.pre}</div>`;
        lastPre = t.pre;
        $('#timer').textContent = '준비';
      } else {
        if (lastStage !== 'write' && r.pattern) $('#glyph').innerHTML = `<div class="p-glyph land">${esc(r.pattern)}</div>`;
        if (r.pattern) lastStage = 'write';
        $('#timer').textContent = `${Math.ceil(t.left / 1000)}초`;
      }
      $('#bar').firstElementChild.style.transform = `scaleX(${t.frac})`;
      const low = t.stage === 'write' && t.left < 10000;
      $('#bar').classList.toggle('low', low);
      $('#timer').classList.toggle('low', low);
      $('#pausedVeil').classList.toggle('hidden', !t.paused);
      const wasDisabled = input.disabled;
      input.disabled = !open;
      $('#addBtn').disabled = !open;
      $('#composerBar').classList.toggle('locked', !open);
      input.placeholder = open ? '여기에 단어 입력' : t.stage === 'countdown' ? '초성이 나오면 여기에 입력' : t.paused ? '잠깐 멈췄어요' : '시간이 끝났어요';
      if (open && wasDisabled) input.focus();
    };
    draw();
    tick = setInterval(draw, 200);
  }

  // ---------- 화면 그리기 ----------
  const statusTag = (row) =>
    row.accepted
      ? `<span class="tag ok">${row.decision === true ? '사회자 인정' : '인정'}</span>`
      : row.decision === false
        ? '<span class="tag no">사회자 기각</span>'
        : '<span class="tag miss">사전에 없음</span>';

  function rankHtml(rows, myId) {
    const pos = ranks(rows);
    return rows
      .map((r, i) => `<div class="r ${r.id === myId ? 'me' : ''}"><span class="rk">${pos[i]}</span>${avatar(r.name)}<span class="nm">${esc(r.name)}${r.id === myId ? ' (나)' : ''}</span><span class="pt">${r.score}</span></div>`)
      .join('');
  }

  socket.on('state', (s) => {
    const prevPhase = state?.phase;
    const prevRound = state?.round?.no;
    state = s;
    setRoster(s.players);
    renderWho();
    if (!me) return;

    switch (s.phase) {
      case 'lobby':
        show('lobby');
        $('#meAvatar').innerHTML = avatar(me.name, 'xl');
        $('#hello').textContent = s.roundNo > 0 ? `${s.roundNo + 1}라운드를 기다리는 중` : `${me.name}님, 입장했어요`;
        $('#lobbyCount').textContent = `${s.players.length}명 참가 중 · 라운드당 ${s.settings.roundSeconds}초 · ${s.settings.rounds}라운드`;
        break;
      case 'round':
        show('round');
        $('#roundLabel').textContent = `${s.round.no} / ${s.settings.rounds} 라운드`;
        if (prevPhase !== 'round' || prevRound !== s.round.no) {
          $('#feedback').innerHTML = '';
          input.value = '';
          known = new Set();
          runTimer();
        }
        renderMine(s.myWords);
        break;
      case 'review': {
        show('review');
        const mine = new Set((s.myWords || []).map((w) => w.word));
        const flagged = new Set(s.myChallenges || []);
        $('#reviewList').innerHTML = s.review
          .map(
            (r) => `<div class="p-item ${mine.has(r.word) ? 'mine-row' : ''}">
              <span class="w">${esc(r.word)}${r.aliases.length ? `<span style="color:var(--ink-3);font-size:14px">= ${r.aliases.map(esc).join(', ')}</span>` : ''} ${statusTag(r)} ${mine.has(r.word) ? '<span class="tag me">내 단어</span>' : ''}</span>
              <span class="by">${r.count}명 · ${r.players.map(esc).join(', ')}</span>
              <button type="button" class="btn btn-quiet btn-sm flagbtn ${flagged.has(r.word) ? 'on' : ''}" data-flag="${esc(r.word)}" aria-pressed="${flagged.has(r.word)}">${icon('flag')}이의${r.challenges.length ? ' ' + r.challenges.length : ''}</button>
            </div>`,
          )
          .join('');
        break;
      }
      case 'reveal': {
        show('reveal');
        const res = s.result;
        const my = res.rows.find((r) => r.id === me.id);
        $('#revealTitle').textContent = `${s.round.no}라운드 · ${res.pattern}`;
        const sc = $('#myScore');
        sc.classList.toggle('zero', !my || !my.score);
        if (prevPhase !== 'reveal') countUp(sc, my ? my.score : 0);
        else sc.textContent = my ? my.score : 0;
        $('#myResult').innerHTML = my
          ? my.words
              .map((w) => {
                if (w.status === 'dup') {
                  const others = res.byWord[w.canonical].filter((x) => x !== me.name);
                  const who = others.length > 2 ? `${others.slice(0, 2).map(esc).join(', ')} 외 ${others.length - 2}명` : others.map(esc).join(', ');
                  return `<span class="pws dup" title="${esc(others.join(', '))}도 씀"><span class="t">${esc(w.word)}</span><small>${who}도 씀</small></span>`;
                }
                return `<span class="pws ${w.status}"><span class="t">${esc(w.word)}</span></span>`;
              })
              .join('') || '<span style="color:var(--ink-3);font-weight:600">이번 라운드에 쓴 단어가 없어요</span>'
          : '<span style="color:var(--ink-3);font-weight:600">이번 라운드에는 참여하지 않았어요</span>';
        const totals = s.players.map((p) => ({ id: p.id, name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
        $('#revealRank').innerHTML = rankHtml(totals, me.id);
        break;
      }
      case 'final': {
        show('final');
        const totals = s.players.map((p) => ({ id: p.id, name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
        const pos = ranks(totals);
        const i = totals.findIndex((r) => r.id === me.id);
        $('#myPlace').textContent = i >= 0 ? `${pos[i]}등` : '';
        $('#myTotal').textContent = i >= 0 ? `총 ${totals[i].score}점 · ${totals.length}명 중` : '';
        $('#finalRank').innerHTML = rankHtml(totals, me.id);
        break;
      }
    }
  });

  $('#reviewList').addEventListener('click', async (e) => {
    const w = e.target.closest('[data-flag]')?.dataset.flag;
    if (!w) return;
    const r = await emit('player:challenge', { word: w });
    if (r.error) toast(r.error);
  });

  show(me?.token ? 'lobby' : 'join');
  renderWho();
})();
