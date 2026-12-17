// 사회자(프로젝터) 화면
(function () {
  const { socket, emit, $, $$, esc, icon, toast, store, remaining, ranks, avatar, setRoster, confirmBox, countUp } = App;
  const KEY = 'chosung:host';
  let state = null;
  let revealed = 0; // 공개 단계에서 지금까지 보여준 사람 수 (사회자 화면에서만)
  let revealRound = 0;
  const pinned = new Set(); // 검토 단계에서 사회자가 직접 골라 판정 목록에 올린 단어
  const DIFF = { easy: '쉬움', normal: '보통', hard: '어려움', three: '세 글자', custom: '직접 출제' };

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
    if (fresh) history.replaceState(null, '', '/host');
  });

  async function cmd(ev, arg) {
    const r = await emit(ev, arg);
    if (r.error) toast(r.error);
    return r;
  }

  const views = ['lobby', 'round', 'review', 'reveal', 'final'];
  const show = (v) => views.forEach((x) => $('#v-' + x).classList.toggle('hidden', x !== v));

  // ---------- 진행 관리 메뉴 ----------
  const ACTIONS = {
    pause: { label: '일시정지', icon: 'pause', run: () => cmd('host:pause') },
    resume: { label: '이어서 하기', icon: 'play', run: () => cmd('host:unpause') },
    close: { label: '지금 마감하고 검토로', icon: 'fast-forward', run: () => cmd('host:close') },
    cancel: {
      label: '이 라운드 취소', icon: 'undo-2', danger: true,
      run: async () => (await confirmBox({ title: '이 라운드를 취소할까요?', body: '이번 라운드에 쓴 단어는 모두 버려지고 점수에 들어가지 않아요. 대기실로 돌아가 같은 라운드를 다시 시작할 수 있어요.', ok: '라운드 취소', danger: true })) && cmd('host:cancel'),
    },
    end: {
      label: '지금 게임 끝내기', icon: 'trophy',
      run: async () => (await confirmBox({ title: '게임을 지금 끝낼까요?', body: '진행 중인 라운드는 버리고, 지금까지 공개된 점수로 최종 순위를 보여줘요.', ok: '최종 순위 보기' })) && cmd('host:finish'),
    },
    reset: {
      label: '점수 초기화하고 처음부터', icon: 'rotate-ccw', danger: true,
      run: async () => (await confirmBox({ title: '점수를 모두 지울까요?', body: '참가자는 그대로 두고 모든 라운드와 점수를 지운 뒤 대기실로 돌아가요. 되돌릴 수 없어요.', ok: '초기화', danger: true })) && cmd('host:reset'),
    },
    newroom: {
      label: '새 방 만들기', icon: 'door-open', danger: true,
      run: async () => {
        if (!(await confirmBox({ title: '새 방을 만들까요?', body: '새 방 코드가 생기고, 참가자는 새 QR로 다시 접속해야 해요. 지금 방의 점수는 사라져요.', ok: '새 방 만들기', danger: true }))) return;
        store.del(KEY);
        location.href = '/host?new';
      },
    },
    settings: { label: '게임 설정', icon: 'settings-2', run: () => openSettings() },
    howto: { label: '게임 방법 보여주기', icon: 'circle-help', run: () => openHowto() },
  };

  function menuItems(s) {
    const p = s.phase;
    const paused = p === 'round' && s.round.pausedAt != null;
    const main = [];
    if (p === 'round') main.push(paused ? 'resume' : 'pause', 'close', 'cancel');
    if (p === 'review') main.push('cancel');
    if (p === 'lobby' || p === 'final') main.push('settings');
    if (['lobby', 'reveal', 'final'].includes(p)) main.push('howto');
    const game = [];
    if (p !== 'final' && (p !== 'lobby' || s.roundNo > 0)) game.push('end');
    if (s.roundNo > 0 || p === 'final') game.push('reset');
    game.push('newroom');
    return { main, game };
  }

  function renderMenu() {
    const { main, game } = menuItems(state);
    const btn = (k) => `<button role="menuitem" type="button" data-act="${k}" class="${ACTIONS[k].danger ? 'danger' : ''}">${icon(ACTIONS[k].icon)}${ACTIONS[k].label}</button>`;
    $('#menu').innerHTML =
      (main.length ? `<div class="hint">이번 라운드</div>${main.map(btn).join('')}<hr />` : '') + `<div class="hint">게임 전체</div>${game.map(btn).join('')}`;
  }
  function setMenu(open) {
    $('#menu').classList.toggle('hidden', !open);
    $('#menuBtn').setAttribute('aria-expanded', String(open));
    if (open) {
      renderMenu();
      $('#menu button')?.focus();
    }
  }
  $('#menuBtn').onclick = (e) => {
    e.stopPropagation();
    setMenu($('#menu').classList.contains('hidden'));
  };
  $('#menu').addEventListener('click', (e) => {
    const k = e.target.closest('[data-act]')?.dataset.act;
    if (!k) return;
    setMenu(false);
    ACTIONS[k].run();
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.menu-wrap')) setMenu(false);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') setMenu(false);
  });

  // ---------- 설정 ----------
  const dlg = $('#settings');
  function fillSettings(s) {
    $('#s-max').value = s.maxPlayers;
    $('#s-sec').value = s.roundSeconds;
    $('#s-rounds').value = s.rounds;
    $$('input[name="diff"]').forEach((r) => (r.checked = r.value === s.difficulty));
    $('#s-custom').value = s.customPatterns.join(' ');
    $('#customBox').classList.toggle('hidden', s.difficulty !== 'custom');
    for (const [k, n] of Object.entries(state.poolSizes)) {
      const el = $(`[data-pool="${k}"]`);
      if (el) el.textContent = `초성 ${n}개`;
    }
    $('#settingsErr').textContent = '';
  }
  function openSettings() {
    if (!['lobby', 'final'].includes(state.phase)) return toast('설정은 대기실에서 바꿀 수 있어요.');
    fillSettings(state.settings);
    dlg.showModal();
  }
  $('#settingsLink').onclick = openSettings;
  $('#diffChoices').addEventListener('change', () => $('#customBox').classList.toggle('hidden', $('input[name="diff"]:checked')?.value !== 'custom'));
  dlg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-step]');
    if (b) {
      const [id, d] = b.dataset.step.split(':');
      $('#' + id).value = (Number($('#' + id).value) || 0) + Number(d);
    }
    if (e.target === dlg) dlg.close();
  });
  const readSettings = () => ({
    maxPlayers: $('#s-max').value,
    roundSeconds: $('#s-sec').value,
    rounds: $('#s-rounds').value,
    difficulty: $('input[name="diff"]:checked')?.value,
    customPatterns: $('#s-custom').value,
  });
  $('#saveSettings').onclick = async () => {
    const r = await emit('host:settings', readSettings());
    if (r.error) return ($('#settingsErr').textContent = r.error);
    dlg.close();
    toast('설정을 저장했어요.');
  };

  $('#startBtn').onclick = () => cmd('host:start');

  // ---------- 게임 방법 (애니메이션 설명) ----------
  function openHowto() {
    const canStart = state.phase === 'lobby' && state.players.length > 0;
    Tutorial.open({
      code: state.code,
      url: $('#joinUrl').textContent,
      canStart,
      onStart: () => canStart && cmd('host:start'),
    });
  }
  $('#howBtn').onclick = openHowto;

  // ---------- 대기실 ----------
  let lastCode = null;
  const seenPlayers = new Set();
  async function renderLobby(s) {
    if (lastCode !== s.code) {
      lastCode = s.code;
      const info = await fetch('/api/info').then((r) => r.json());
      $('#joinUrl').innerHTML = `${esc(info.baseUrl)}<wbr>/join/${esc(s.code)}`; // 줄바꿈은 /join/ 앞에서만
      $('#otherUrls').textContent = info.lanUrls.length > 1 ? '접속이 안 되면: ' + info.lanUrls.slice(1).map((u) => `${u}/join/${s.code}`).join(' · ') : '';
      $('#qr').innerHTML = await fetch('/api/qr/' + s.code).then((r) => r.text());
      $('#codeKeys').innerHTML = [...s.code].map((c) => `<span class="key">${esc(c)}</span>`).join('');
    }
    const s2 = s.settings;
    $('#summary').textContent = `${DIFF[s2.difficulty]} · ${s2.roundSeconds}초 · ${s2.rounds}라운드 · 최대 ${s2.maxPlayers}명`;
    const mid = s.roundNo > 0;
    $('#startBtn span').textContent = mid ? `${s.roundNo + 1}라운드 시작` : '게임 시작';
    $('#startBtn').disabled = s.players.length === 0;
    if (mid) {
      // 라운드를 취소하고 돌아온 중간 대기실: 지금까지 순위
      $('#rosterTitle').textContent = `중간 순위 · ${s.roundNo}/${s.settings.rounds}라운드`;
      $('#pcount').textContent = `${s.players.length}명`;
      $('#rosterBox').innerHTML = standingsHtml(s.players);
      return;
    }
    $('#rosterTitle').textContent = '참가자';
    $('#pcount').textContent = `${s.players.length} / ${s.settings.maxPlayers}`;
    if (!s.players.length) {
      $('#rosterBox').innerHTML = '<div class="roster-empty">첫 참가자를 기다리는 중이에요</div>';
      return;
    }
    $('#rosterBox').innerHTML =
      '<div class="roster">' +
      s.players
        .map((p) => {
          const isNew = !seenPlayers.has(p.id);
          seenPlayers.add(p.id);
          return `<div class="player-tile ${p.connected ? '' : 'off'} ${isNew ? 'enter' : ''}">${avatar(p.name)}<span class="name">${esc(p.name)}</span><button class="kick" type="button" data-kick="${p.id}" aria-label="${esc(p.name)} 내보내기">${icon('x')}</button></div>`;
        })
        .join('') +
      '</div>';
  }
  $('#rosterBox').addEventListener('click', async (e) => {
    const id = e.target.closest('[data-kick]')?.dataset.kick;
    if (!id) return;
    const p = state.players.find((x) => x.id === id);
    if (await confirmBox({ title: `${p?.name || ''}님을 내보낼까요?`, body: '내보낸 사람은 다시 이름을 입력해 들어올 수 있어요.', ok: '내보내기', danger: true })) cmd('host:kick', { id });
  });

  function standingsHtml(players) {
    const rows = players.map((p) => ({ name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
    const pos = ranks(rows);
    return `<div class="standings">${rows
      .map((r, i) => `<div class="stand-row ${pos[i] === 1 && r.score > 0 ? 'top' : ''}"><span class="rk num">${pos[i]}</span>${avatar(r.name)}<span class="nm">${esc(r.name)}</span><span class="pt">${r.score}</span></div>`)
      .join('')}</div>`;
  }

  // ---------- 라운드 ----------
  let tick;
  let lastStage = null;
  let lastPre = null;
  const lastCounts = new Map();
  function runTimer() {
    clearInterval(tick);
    lastStage = null;
    lastPre = null;
    const draw = () => {
      if (!state || state.phase !== 'round') return clearInterval(tick);
      const r = state.round;
      const t = remaining(r);
      if (t.stage === 'countdown') {
        if (lastPre !== t.pre) {
          $('#glyphWrap').innerHTML = `<div><div class="count-num tick">${t.pre}</div><div class="count-cap">곧 초성이 나와요</div></div>`;
          lastPre = t.pre;
        }
        $('#secs').textContent = Math.ceil(t.left / 1000);
      } else {
        if (lastStage !== 'write' && r.pattern) {
          $('#glyphWrap').innerHTML = `<div class="glyph land" aria-live="polite">${esc(r.pattern)}</div>`;
        } else if (!r.pattern) {
          $('#glyphWrap').innerHTML = '';
        }
        $('#secs').textContent = Math.ceil(t.left / 1000);
      }
      if (r.pattern || t.stage === 'countdown') lastStage = t.stage;
      $('#band').firstElementChild.style.transform = `scaleX(${t.frac})`;
      const low = t.stage === 'write' && t.left < 10000;
      $('#band').classList.toggle('low', low);
      $('#clock').classList.toggle('low', low);
      $('#pausedVeil').classList.toggle('hidden', !t.paused);
      $('#pauseBtn').innerHTML = t.paused ? `${icon('play')}이어서 하기` : `${icon('pause')}일시정지`;
    };
    draw();
    tick = setInterval(draw, 200);
  }
  $('#pauseBtn').onclick = () => cmd(state.round.pausedAt != null ? 'host:unpause' : 'host:pause');
  $('#resumeBtn').onclick = () => cmd('host:unpause');
  $('#cancelFromPause').onclick = () => ACTIONS.cancel.run();
  $('#closeBtn').onclick = async () => {
    if (await confirmBox({ title: '지금 마감할까요?', body: '남은 시간과 상관없이 입력을 닫고 검토로 넘어가요.', ok: '지금 마감' })) cmd('host:close');
  };

  // 단어 수가 늘어난 사람만 살짝 튀어오르고 +1이 떠오른다. 단어 내용은 보여주지 않는다.
  function renderActivity(s) {
    const box = $('#activity');
    const existing = new Map($$('.act', box).map((el) => [el.dataset.id, el]));
    for (const p of s.players) {
      let el = existing.get(p.id);
      if (!el) {
        el = document.createElement('div');
        el.className = 'act';
        el.dataset.id = p.id;
        el.innerHTML = `${avatar(p.name)}<span>${esc(p.name)}</span><span class="n num"></span>`;
        box.appendChild(el);
      }
      existing.delete(p.id);
      el.classList.toggle('off', !p.connected);
      el.querySelector('.n').textContent = p.count;
      const prev = lastCounts.get(p.id) ?? p.count;
      if (p.count > prev) {
        el.classList.remove('bump');
        void el.offsetWidth;
        el.classList.add('bump');
        const plus = document.createElement('span');
        plus.className = 'plus1';
        plus.textContent = `+${p.count - prev}`;
        el.appendChild(plus);
        setTimeout(() => plus.remove(), 950);
      }
      lastCounts.set(p.id, p.count);
    }
    for (const el of existing.values()) el.remove();
  }

  // ---------- 검토 ----------
  const needsLook = (r) => !r.inDict || r.challenges.length || r.decision !== null || r.aliases.length || pinned.has(r.word);

  function renderReview(s) {
    if (document.activeElement && document.activeElement.matches('#issues select')) return; // 고르는 중엔 다시 그리지 않음
    const all = s.review;
    const issues = all.filter(needsLook);
    $('#reviewTitle').innerHTML = `${s.round.no}라운드 검토 <span class="g">${esc(s.round.pattern)}</span>`;
    $('#issueCount').textContent = issues.length;
    $('#allCount').textContent = all.length;
    const words = all.map((r) => r.word);
    $('#issues').innerHTML = issues.length
      ? `<div class="issue-list">${issues
          .map((r) => {
            const seg = `<div class="seg" role="group" aria-label="${esc(r.word)} 판정">
              <button type="button" data-decide="${esc(r.word)}" data-v="true" class="${r.accepted ? 'on-ok' : ''}" aria-pressed="${r.accepted}">${icon('check')}인정</button>
              <button type="button" data-decide="${esc(r.word)}" data-v="false" class="${!r.accepted ? 'on-no' : ''}" aria-pressed="${!r.accepted}">${icon('ban')}기각</button></div>`;
            const merge = `<select class="merge-sel" data-merge="${esc(r.word)}" aria-label="${esc(r.word)}를 같은 단어로 묶기"><option value="">같은 단어로 묶기</option>${words
              .filter((w) => w !== r.word)
              .map((w) => `<option>${esc(w)}</option>`)
              .join('')}</select>`;
            const tags = [
              !r.inDict ? `<span class="tag miss">사전에 없음</span>` : '',
              r.challenges.length ? `<span class="tag flag" title="${esc(r.challenges.join(', '))}">${icon('flag')}이의 ${r.challenges.length}</span>` : '',
              r.decision !== null ? `<span class="tag ${r.decision ? 'ok' : 'no'}">사회자 ${r.decision ? '인정' : '기각'}</span> <button class="btn btn-ghost btn-sm" type="button" data-decide="${esc(r.word)}" data-v="null">사전대로</button>` : '',
            ].join('');
            const aliases = r.aliases.map((a) => `<span class="tag ok">= ${esc(a)} <button type="button" class="btn-sm" style="border:0;background:none;color:inherit;padding:0" data-unmerge="${esc(a)}" aria-label="${esc(a)} 묶음 풀기">${icon('x')}</button></span>`).join('');
            return `<div class="issue"><span class="w">${esc(r.word)}</span><div class="acts">${seg}${merge}</div>
              <div class="meta">${tags}${aliases}<span>${r.count}명: ${r.players.map(esc).join(', ')}</span></div></div>`;
          })
          .join('')}</div>`
      : `<div class="empty-note">${icon('circle-check')}모든 단어가 사전에 있고 이의도 없어요. 바로 결과를 공개해도 됩니다.</div>`;
    $('#cloud').innerHTML = all
      .slice()
      .sort((a, b) => b.count - a.count || a.word.localeCompare(b.word, 'ko'))
      .map((r) => `<button type="button" class="wchip ${r.accepted ? '' : 'rej'} ${pinned.has(r.word) ? 'pinned' : ''}" data-pin="${esc(r.word)}" aria-pressed="${pinned.has(r.word)}">${esc(r.word)}${r.count > 1 ? `<span class="x">${r.count}</span>` : ''}</button>`)
      .join('');
  }
  $('#issues').addEventListener('click', (e) => {
    const d = e.target.closest('[data-decide]');
    if (d) return cmd('host:decide', { word: d.dataset.decide, value: JSON.parse(d.dataset.v) });
    const u = e.target.closest('[data-unmerge]');
    if (u) return cmd('host:unmerge', { alias: u.dataset.unmerge });
  });
  $('#issues').addEventListener('change', async (e) => {
    const sel = e.target.closest('[data-merge]');
    if (!sel || !sel.value) return;
    const alias = sel.dataset.merge;
    const canonical = sel.value;
    sel.blur();
    await cmd('host:merge', { alias, canonical });
    renderReview(state);
  });
  $('#cloud').addEventListener('click', (e) => {
    const w = e.target.closest('[data-pin]')?.dataset.pin;
    if (!w) return;
    pinned.has(w) ? pinned.delete(w) : pinned.add(w);
    renderReview(state);
  });
  $('#revealBtn').onclick = () => cmd('host:reveal');

  // ---------- 공개 ----------
  function renderReveal(s, animateFrom = Infinity) {
    const res = s.result;
    if (revealRound !== s.round.no) {
      revealRound = s.round.no;
      revealed = 0;
      animateFrom = 0;
    }
    const n = res.rows.length;
    const pos = ranks(res.rows);
    const totals = Object.fromEntries(s.players.map((p) => [p.id, p.total]));
    $('#revealTitle').innerHTML = `${s.round.no}라운드 결과 <span class="g">${esc(res.pattern)}</span>`;
    $('#rows').classList.toggle('two', n > 8);
    const allShown = revealed >= n;
    // 점수가 낮은 사람부터 한 명씩 → 1등이 마지막
    if (allShown && animateFrom !== Infinity) scrollTo({ top: 0, behavior: 'smooth' });
    $('#rows').innerHTML =
      res.rows
        .map((r, i) => {
          const shown = i >= n - revealed;
          const words = r.words
            .map((w) => {
              if (w.status === 'dup') {
                const others = res.byWord[w.canonical].filter((x) => x !== r.name);
                return `<span class="sw dup" title="${esc(others.join(', '))}도 씀"><span class="t">${esc(w.word)}</span><span class="with">${others.slice(0, 4).map((o) => avatar(o, 'sm')).join('')}</span></span>`;
              }
              return `<span class="sw ${w.status}"><span class="t">${esc(w.word)}</span></span>`;
            })
            .join('');
          const fresh = shown && i === n - revealed && animateFrom !== Infinity;
          return `<div class="rrow ${shown ? 'shown' : 'veiled'} ${allShown && pos[i] === 1 && r.score > 0 ? 'first' : ''}" ${fresh ? 'data-fresh' : ''} style="${shown && !fresh ? 'animation:none' : ''}">
            <span class="rk">${pos[i]}</span>${avatar(r.name, 'lg')}
            <div><div class="who"><b>${esc(r.name)}</b><span>누적 ${totals[r.id] ?? 0}점</span></div><div class="words">${words || '<span style="color:var(--fg-3);font-weight:600">적은 단어가 없어요</span>'}</div></div>
            <span class="pts ${r.score ? '' : 'zero'}" data-score="${r.score}">${fresh ? 0 : r.score}</span></div>`;
        })
        .join('') || '<div class="empty-note">이번 라운드에 제출된 단어가 없어요.</div>';
    const fresh = $('[data-fresh] .pts');
    if (fresh) {
      countUp(fresh, Number(fresh.dataset.score));
      // 아래쪽(낮은 순위)부터 공개되므로 방금 공개한 줄이 화면 안에 오게 한다
      $('[data-fresh]').scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }
    $('#stepBtn').classList.toggle('hidden', allShown);
    $('#allBtn').classList.toggle('hidden', allShown);
    $('#nextBtn').classList.toggle('hidden', !allShown);
    $('#nextBtn').innerHTML = s.lastRound ? `${icon('trophy')}최종 순위 보기` : `${icon('play')}${s.round.no + 1}라운드 시작`;
    $('#missed').innerHTML = allShown && res.examples.length ? `아무도 안 쓴 단어: <b>${res.examples.map(esc).join(', ')}</b>` : '';
  }
  function step() {
    if (!state?.result || revealed >= state.result.rows.length) return;
    revealed++;
    renderReveal(state, revealed);
  }
  $('#stepBtn').onclick = step;
  $('#allBtn').onclick = () => {
    revealed = state.result.rows.length;
    renderReveal(state);
    scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); // 1등부터 보이게
  };
  $('#reopenBtn').onclick = () => cmd('host:reopen');
  $('#nextBtn').onclick = () => cmd(state.lastRound ? 'host:finish' : 'host:start');
  document.addEventListener('keydown', (e) => {
    if (state?.phase !== 'reveal' || e.target.closest('input, select, textarea, dialog')) return;
    if (e.key === ' ' || e.key === 'ArrowRight') {
      e.preventDefault();
      if (revealed < state.result.rows.length) step();
    }
  });

  // ---------- 최종 ----------
  let confettiDone = false;
  function renderFinal(s) {
    const rows = s.players.map((p) => ({ name: p.name, score: p.total })).sort((a, b) => b.score - a.score);
    const pos = ranks(rows);
    const top = rows.slice(0, 3);
    const order = [1, 0, 2].filter((i) => top[i]);
    $('#podium').innerHTML = order
      .map((i) => `<div class="pod r${pos[i]}">${avatar(top[i].name, 'xl')}<div class="nm">${esc(top[i].name)}</div><div class="pt">${top[i].score}점</div><div class="block">${pos[i]}</div></div>`)
      .join('');
    $('#rest').innerHTML = rows
      .slice(3)
      .map((r, j) => `<div class="stand-row"><span class="rk num">${pos[j + 3]}</span>${avatar(r.name)}<span class="nm">${esc(r.name)}</span><span class="pt">${r.score}</span></div>`)
      .join('');
    if (!confettiDone && rows.length) {
      confettiDone = true;
      confetti();
    }
  }
  $('#againBtn').onclick = () => cmd('host:reset');

  // 최종 순위 때 한 번만 터지는 색종이 (드문 순간에만 쓰는 연출)
  function confetti() {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const c = $('#confetti');
    c.classList.remove('hidden');
    const ctx = c.getContext('2d');
    const dpr = Math.min(2, devicePixelRatio || 1);
    c.width = innerWidth * dpr;
    c.height = innerHeight * dpr;
    ctx.scale(dpr, dpr);
    const colors = ['#ffc83d', '#ffffff', '#3fd6a4', '#9aa6ff', '#5ec8ff'];
    const parts = Array.from({ length: 160 }, () => ({
      x: innerWidth / 2 + (Math.random() - 0.5) * 200,
      y: innerHeight * 0.35,
      vx: (Math.random() - 0.5) * 16,
      vy: -Math.random() * 16 - 6,
      r: Math.random() * Math.PI,
      vr: (Math.random() - 0.5) * 0.3,
      w: 8 + Math.random() * 8,
      h: 4 + Math.random() * 6,
      c: colors[(Math.random() * colors.length) | 0],
    }));
    const t0 = performance.now();
    const frame = (t) => {
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      for (const p of parts) {
        p.vy += 0.35;
        p.vx *= 0.99;
        p.x += p.vx;
        p.y += p.vy;
        p.r += p.vr;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.r);
        ctx.fillStyle = p.c;
        ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
        ctx.restore();
      }
      if (t - t0 < 4000) requestAnimationFrame(frame);
      else c.classList.add('hidden');
    };
    requestAnimationFrame(frame);
  }

  // ---------- 상태 수신 ----------
  socket.on('state', (s) => {
    const prev = state;
    state = s;
    setRoster(s.players);
    const p = s.phase;
    $('#codePill').classList.remove('hidden');
    $('#codePill').innerHTML = `${icon('users')}<b>${s.players.length}</b>명 · 코드 <b>${esc(s.code)}</b>`;
    const inGame = s.round && ['round', 'review', 'reveal'].includes(p);
    $('#roundPill').classList.toggle('hidden', !inGame);
    if (inGame) $('#roundPill').innerHTML = `라운드 <b class="num">${s.round.no} / ${s.settings.rounds}</b>`;
    if (!$('#menu').classList.contains('hidden')) renderMenu();
    if (p !== 'round') $('#pausedVeil').classList.add('hidden');
    if (p === 'round' && window.Tutorial?.isOpen) Tutorial.close(); // 라운드가 시작되면 설명은 닫는다
    if (p !== 'final') confettiDone = false;
    if (p !== 'review') pinned.clear();

    switch (p) {
      case 'lobby':
        show('lobby');
        renderLobby(s);
        break;
      case 'round':
        show('round');
        if (prev?.phase !== 'round' || prev?.round?.no !== s.round.no) {
          lastCounts.clear();
          $('#activity').innerHTML = '';
          runTimer();
        } else if (!prev.round.pattern && s.round.pattern) {
          lastStage = null; // 초성이 막 도착했으면 등장 연출
        }
        renderActivity(s);
        break;
      case 'review':
        show('review');
        renderReview(s);
        break;
      case 'reveal':
        show('reveal');
        renderReveal(s);
        break;
      case 'final':
        show('final');
        renderFinal(s);
        break;
    }
  });
})();
