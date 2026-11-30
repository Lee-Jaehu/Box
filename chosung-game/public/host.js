// 사회자(프로젝터) 화면
(function () {
  const { socket, emit, $, esc, toast, store, remaining, ranks, signed } = App;
  const KEY = 'chosung:host';
  let state = null;
  let revealed = 0; // 공개 단계에서 지금까지 보여준 사람 수 (사회자 화면에서만)
  let revealRound = 0;
  let settingsFilled = false;

  // 테마: 프로젝터 기본은 어둡게, 밝은 방이면 전환
  const theme = store.get('chosung:theme') || 'dark';
  document.documentElement.dataset.theme = theme;
  $('#themeBtn').textContent = theme === 'dark' ? '밝게' : '어둡게';
  $('#themeBtn').onclick = () => {
    const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = t;
    store.set('chosung:theme', t);
    $('#themeBtn').textContent = t === 'dark' ? '밝게' : '어둡게';
  };

  // ---------- 방 만들기 / 이어하기 ----------
  socket.on('connect', async () => {
    const saved = store.get(KEY);
    const fresh = new URLSearchParams(location.search).has('new');
    if (saved && !fresh) {
      const r = await emit('host:resume', saved);
      if (!r.error) return;
    }
    const r = await emit('host:create', null);
    store.set(KEY, { code: r.code, hostToken: r.hostToken });
    settingsFilled = false;
    if (fresh) history.replaceState(null, '', '/host');
  });

  async function cmd(ev, arg) {
    const r = await emit(ev, arg);
    if (r.error) toast(r.error);
    return r;
  }

  const views = ['lobby', 'round', 'review', 'reveal', 'final'];
  const show = (v) => views.forEach((x) => $('#v-' + x).classList.toggle('hidden', x !== v));
  const PHASE = { lobby: '대기실', round: '진행 중', review: '검토', reveal: '결과', final: '최종' };

  // ---------- 설정 ----------
  function fillSettings(s) {
    $('#s-max').value = s.maxPlayers;
    $('#s-sec').value = s.roundSeconds;
    $('#s-rounds').value = s.rounds;
    $('#s-diff').value = s.difficulty;
    $('#s-custom').value = s.customPatterns.join(' ');
    $('#s-bet').checked = s.betting;
    $('#s-betsec').value = s.betSeconds;
    $('#customBox').classList.toggle('hidden', s.difficulty !== 'custom');
  }
  $('#s-diff').addEventListener('change', () => $('#customBox').classList.toggle('hidden', $('#s-diff').value !== 'custom'));
  const readSettings = () => ({
    maxPlayers: $('#s-max').value,
    roundSeconds: $('#s-sec').value,
    rounds: $('#s-rounds').value,
    difficulty: $('#s-diff').value,
    customPatterns: $('#s-custom').value,
    betting: $('#s-bet').checked,
    betSeconds: $('#s-betsec').value,
  });
  $('#settings').addEventListener('submit', async (e) => {
    e.preventDefault();
    const r = await cmd('host:settings', readSettings());
    $('#settingsMsg').textContent = r.error ? '' : '적용됨';
    setTimeout(() => ($('#settingsMsg').textContent = ''), 2000);
  });
  $('#startBtn').onclick = async () => {
    // 저장 안 한 설정도 시작 전에 적용
    const r = await cmd('host:settings', readSettings());
    if (!r.error) cmd('host:start');
  };

  // ---------- 라운드 ----------
  $('#closeBtn').onclick = () => confirm('지금 라운드를 마감할까요?') && cmd('host:close');
  let tick;
  let lastStage;
  function renderRoundPlayers() {
    const betting = remaining(state.round).stage === 'bet';
    // 베팅 중에는 금액 대신 '걸었는지'만 보여준다
    $('#roundPlayers').innerHTML = state.players
      .map((p) => `<span class="chip ${p.connected ? '' : 'off'}">${esc(p.name)} <span class="n">${betting ? (p.betPlaced ? '✓' : '…') : p.count}</span></span>`)
      .join('');
    $('#roundHint').textContent = betting
      ? `베팅 중 — 각자 이 초성으로 '나만 쓸 단어'를 몇 개 쓸지 겁니다 (${state.players.filter((p) => p.betPlaced).length}/${state.players.length}명). 금액은 결과 공개 때 공개됩니다.`
      : '참가자가 쓴 단어는 마감 후 검토 단계에서 공개됩니다.';
  }
  function runTimer() {
    clearInterval(tick);
    lastStage = null;
    const draw = () => {
      if (!state || state.phase !== 'round') return clearInterval(tick);
      const t = remaining(state.round);
      if (t.stage === 'countdown') {
        $('#pattern').innerHTML = `<span class="countdown">${t.pre}</span>`;
        $('#timer').textContent = '';
      } else {
        $('#pattern').textContent = state.round.pattern || '…';
        $('#timer').textContent = (t.stage === 'bet' ? '베팅 ' : '') + Math.ceil(t.left / 1000) + '초';
      }
      $('#bar').firstElementChild.style.width = t.frac * 100 + '%';
      $('#bar').classList.toggle('low', t.left < 5000);
      if (t.stage !== lastStage) renderRoundPlayers();
      lastStage = t.stage;
    };
    draw();
    tick = setInterval(draw, 200);
  }

  // ---------- 검토 ----------
  $('#onlyIssues').addEventListener('change', () => renderReview(state));
  const needsLook = (r) => !r.inDict || r.challenges.length || r.decision !== null || r.aliases.length;

  function renderReview(s) {
    // 묶기 드롭다운을 고르는 도중이면 다시 그리지 않는다
    if (document.activeElement && document.activeElement.matches('#reviewTable select')) return;
    const all = s.review;
    const rows = $('#onlyIssues').checked ? all.filter(needsLook) : all;
    $('#reviewTitle').textContent = `${s.round.no}라운드 · ${s.round.pattern} — 단어 ${all.length}개`;
    $('#reviewCount').textContent = `${rows.length}개 표시 · 사전 X ${all.filter((r) => !r.inDict).length} · 이의 ${all.filter((r) => r.challenges.length).length}`;
    const words = all.map((r) => r.word);
    const btn = (r, v, label, cls) =>
      `<button class="btn tiny ${r.decision === v ? cls : ''}" data-decide="${esc(r.word)}" data-v="${v}">${label}</button>`;
    $('#reviewTable').innerHTML = rows.length
      ? '<tr><th>단어</th><th>쓴 사람</th><th>사전</th><th>이의</th><th>판정</th><th>같은 단어로 묶기</th></tr>' +
        rows
          .map(
            (r) => `<tr>
          <td><b style="font-size:20px">${esc(r.word)}</b> ${r.accepted ? '<span class="tag good">인정</span>' : '<span class="tag bad">기각</span>'}
            ${r.aliases.map((a) => `<div class="small muted">= ${esc(a)} <button class="btn tiny" data-unmerge="${esc(a)}" title="묶음 풀기">풀기</button></div>`).join('')}</td>
          <td class="small"><b>${r.count}명</b> ${r.players.map(esc).join(', ')}</td>
          <td>${r.inDict ? '<span class="tag good">O</span>' : '<span class="tag warn">X</span>'}</td>
          <td>${r.challenges.length ? `<span class="tag bad" title="${r.challenges.map(esc).join(', ')}">⚑ ${r.challenges.length}</span>` : ''}</td>
          <td><div class="row" style="gap:4px;flex-wrap:nowrap">${btn(r, true, '인정', 'on-good')}${btn(r, false, '기각', 'on-bad')}${r.decision !== null ? `<button class="btn tiny" data-decide="${esc(r.word)}" data-v="null">사전대로</button>` : ''}</div></td>
          <td><select data-merge="${esc(r.word)}" aria-label="${esc(r.word)}을(를) 묶을 대표 단어"><option value="">—</option>${words
            .filter((w) => w !== r.word)
            .map((w) => `<option>${esc(w)}</option>`)
            .join('')}</select></td>
        </tr>`,
          )
          .join('')
      : '<tr><td class="muted">확인이 필요한 단어가 없습니다. 바로 결과를 공개해도 됩니다.</td></tr>';
  }

  $('#reviewTable').addEventListener('click', (e) => {
    const d = e.target.closest('[data-decide]');
    if (d) return cmd('host:decide', { word: d.dataset.decide, value: JSON.parse(d.dataset.v) });
    const u = e.target.closest('[data-unmerge]');
    if (u) return cmd('host:unmerge', { alias: u.dataset.unmerge });
  });
  $('#reviewTable').addEventListener('change', async (e) => {
    const sel = e.target.closest('[data-merge]');
    if (!sel || !sel.value) return;
    const alias = sel.dataset.merge;
    const canonical = sel.value;
    sel.blur();
    await cmd('host:merge', { alias, canonical });
    renderReview(state);
  });
  $('#revealBtn').onclick = () => cmd('host:reveal');

  // ---------- 공개 ----------
  function renderReveal(s) {
    const res = s.result;
    if (revealRound !== s.round.no) {
      revealRound = s.round.no;
      revealed = 0;
    }
    const n = res.rows.length;
    const pos = ranks(res.rows);
    $('#revealTitle').textContent = `${s.round.no}라운드 결과 · ${res.pattern}`;
    // 낮은 점수부터 한 명씩 공개 → 1등이 마지막
    $('#revealRows').innerHTML = res.rows
      .map((r, i) => {
        const hidden = i < n - revealed;
        const words = r.words
          .map((w) => `<span class="w ${w.status}">${esc(w.word)}${w.status === 'dup' ? `<sup>×${res.byWord[w.canonical].length}</sup>` : ''}</span>`)
          .join('');
        const bet = !res.betting
          ? ''
          : r.bet === 0
            ? '<span class="tag">베팅 0</span>'
            : `<span class="tag ${r.bonus > 0 ? 'good' : 'bad'}">베팅 ${r.bet} ${r.bonus > 0 ? '성공' : '실패'} ${signed(r.bonus)}</span>`;
        return `<div class="rank ${hidden ? 'hidden' : ''}"><div class="pos">${pos[i]}</div><div><b>${esc(r.name)}</b> ${bet}<div>${words || '<span class="muted small">단어 없음</span>'}</div></div><div class="score ${r.score < 0 ? 'neg' : ''}">${signed(r.score)}</div></div>`;
      })
      .join('') || '<p class="muted">이번 라운드에 제출된 단어가 없습니다.</p>';
    $('#stepBtn').disabled = $('#allBtn').disabled = revealed >= n;
    $('#examples').textContent = res.examples.length ? `아무도 안 쓴 단어: ${res.examples.join(', ')}` : '';
    $('#nextBtn').textContent = s.lastRound ? '최종 결과 →' : `${s.round.no + 1}라운드 시작 →`;
  }
  $('#stepBtn').onclick = () => {
    revealed++;
    renderReveal(state);
  };
  $('#allBtn').onclick = () => {
    revealed = state.result.rows.length;
    renderReveal(state);
  };
  $('#reopenBtn').onclick = () => cmd('host:reopen');
  $('#nextBtn').onclick = () => cmd(state.lastRound ? 'host:finish' : 'host:start');
  $('#resetBtn').onclick = () => cmd('host:reset');

  // ---------- 상태 수신 ----------
  socket.on('state', async (s) => {
    const prev = state;
    state = s;
    $('#phaseLabel').textContent = PHASE[s.phase] + (s.round && s.phase !== 'lobby' ? ` · ${s.round.no}/${s.settings.rounds}라운드` : '');
    $('#dictInfo').textContent = `사전 ${s.dictSize.toLocaleString()}단어`;
    if (!settingsFilled || s.phase === 'final') {
      fillSettings(s.settings);
      settingsFilled = true;
    }
    for (const k of ['easy', 'normal', 'hard', 'three']) {
      const o = $(`#s-diff option[value="${k}"]`);
      o.textContent = o.textContent.replace(/ · 초성 \d+개$/, '') + ` · 초성 ${s.poolSizes[k]}개`;
    }

    switch (s.phase) {
      case 'lobby': {
        show('lobby');
        if (!prev || prev.code !== s.code) {
          const info = await fetch('/api/info').then((r) => r.json());
          $('#joinUrl').textContent = `${info.baseUrl}/join/${s.code}`;
          $('#otherUrls').textContent = info.lanUrls.length > 1 ? '다른 주소: ' + info.lanUrls.slice(1).map((u) => `${u}/join/${s.code}`).join(' · ') : '';
          $('#qr').innerHTML = await fetch('/api/qr/' + s.code).then((r) => r.text());
          $('#roomCode').textContent = s.code;
        }
        $('#pcount').textContent = `${s.players.length} / ${s.settings.maxPlayers}`;
        $('#lobbyPlayers').innerHTML =
          s.players.map((p) => `<span class="chip ${p.connected ? '' : 'off'}">${esc(p.name)}<button data-kick="${p.id}" aria-label="${esc(p.name)} 내보내기">×</button></span>`).join('') ||
          '<span class="muted">아직 아무도 없어요</span>';
        break;
      }
      case 'round':
        show('round');
        $('#roundLabel').textContent = `${s.round.no} / ${s.settings.rounds} 라운드 · 참가 코드 ${s.code}`;
        if (prev?.phase !== 'round' || prev?.round?.no !== s.round.no) runTimer();
        renderRoundPlayers();
        break;
      case 'review':
        show('review');
        renderReview(s);
        break;
      case 'reveal':
        show('reveal');
        renderReveal(s);
        break;
      case 'final': {
        show('final');
        const rows = s.players.map((p) => ({ name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
        const pos = ranks(rows);
        $('#finalRank').innerHTML = rows
          .map((r, i) => `<div class="rank"><div class="pos">${pos[i]}</div><div><b style="font-size:22px">${esc(r.name)}</b></div><div class="score">${r.score}</div></div>`)
          .join('');
        break;
      }
    }
  });

  $('#lobbyPlayers').addEventListener('click', (e) => {
    const id = e.target.closest('[data-kick]')?.dataset.kick;
    if (id && confirm('이 참가자를 내보낼까요?')) cmd('host:kick', { id });
  });
})();
