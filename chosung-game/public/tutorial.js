// 사회자(프로젝터) 화면의 '게임 방법' 애니메이션.
// 7장면을 순서대로 보여 준다. 장면마다 한 가지 순간에 모션을 집중한다:
//   초성이란(자음 ↔ 글자) · 정답 후보 · 쓰는 법(실제 한글 조합 순서로 타이핑) ·
//   채점(같은 단어가 부딪혀 0점, 나만 쓴 단어 +1) · 판정 · 전략 · 준비
// 움직임 줄이기 설정이면 모든 장면이 곧바로 최종 상태로 보인다.
(function () {
  const { $, esc, icon } = App;
  const EASE = 'cubic-bezier(0.23, 1, 0.32, 1)';
  const reduce = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  class Cancel extends Error {}

  // ---------- 작은 타임라인 도구 (장면을 넘기면 진행 중인 모든 움직임을 멈춘다) ----------
  const newCtx = () => ({ dead: false, anims: [], timers: [] });
  function wait(c, ms) {
    return new Promise((res, rej) => {
      if (c.dead) return rej(new Cancel());
      c.timers.push(setTimeout(() => (c.dead ? rej(new Cancel()) : res()), reduce() ? 0 : ms));
    });
  }
  function run(c, el, kf, o = {}) {
    if (c.dead) return Promise.reject(new Cancel());
    const a = el.animate(kf, { duration: 520, easing: EASE, fill: 'both', ...o, ...(reduce() ? { duration: 1, delay: 0 } : {}) });
    c.anims.push(a);
    return a.finished.catch(() => {
      throw new Cancel();
    });
  }
  const all = (ps) => Promise.all(ps);
  const $$ = (sel, el) => [...el.querySelectorAll(sel)];
  const rise = { opacity: [0, 1], transform: ['translateY(3vh)', 'none'] };
  const pop = [{ opacity: 0, transform: 'scale(0.7)' }, { opacity: 1, transform: 'scale(1.06)', offset: 0.6 }, { opacity: 1, transform: 'none' }];
  const HUE = { 민수: '#ff8a5b', 지영: '#4fd1a5', 현우: '#5ec8ff', 서연: '#b892ff', 도윤: '#ff7eb6', 하은: '#a8e05f' };
  const av = (name) => `<span class="av" style="--h:${HUE[name] || '#5ec8ff'}" aria-hidden="true">${esc(name[0])}</span>`;
  const chip = (w, extra = '') => `<span class="tw" data-w="${esc(w)}"${extra}><span class="t">${esc(w)}</span></span>`;

  // ---------- 장면 ----------
  const SCENES = [
    {
      key: 'intro',
      label: '초성이란?',
      caption: '화면에 뜬 초성으로 단어를 떠올리는 게임이에요',
      dur: 6500,
      html: () => `<div class="tu-center">
          <div class="tu-pair" aria-label="초성">
            <span class="tu-cell"><span class="j">ㅊ</span><span class="s">초</span></span>
            <span class="tu-cell"><span class="j">ㅅ</span><span class="s">성</span></span>
          </div>
          <p class="tu-sub">초성 = 글자의 <b>첫 자음</b></p>
        </div>`,
      async play(r, c) {
        const cells = $$('.tu-cell', r);
        await all(cells.map((el, i) => run(c, el, { opacity: [0, 1], transform: ['translateY(-6vh) scale(1.3)', 'none'], filter: ['blur(16px)', 'blur(0)'] }, { duration: 760, delay: i * 140 })));
        await wait(c, 450);
        // 자음이 글자로 피어났다가(초·성) 다시 자음으로 접힌다
        await all(cells.flatMap((el, i) => [
          run(c, el.querySelector('.j'), { opacity: [1, 0], transform: ['none', 'translateY(-2vh)'] }, { duration: 420, delay: i * 120 }),
          run(c, el.querySelector('.s'), { opacity: [0, 1], clipPath: ['inset(100% 0 0 0)', 'inset(0 0 0 0)'] }, { duration: 560, delay: i * 120 }),
        ]));
        await run(c, $('.tu-sub', r), rise, { duration: 600 });
        await wait(c, 1300);
        await all(cells.flatMap((el, i) => [
          run(c, el.querySelector('.s'), { opacity: [1, 0], transform: ['none', 'translateY(2vh)'] }, { duration: 420, delay: i * 120 }),
          run(c, el.querySelector('.j'), { opacity: [0, 1], transform: ['translateY(-2vh)', 'none'] }, { duration: 520, delay: i * 120 }),
        ]));
      },
    },
    {
      key: 'words',
      label: '정답 후보',
      caption: '초성이 똑같은 단어면 무엇이든 정답 후보예요',
      dur: 7500,
      html: () => `<div class="tu-col">
          <div class="tu-glyph-sm">ㅅㄱ</div>
          <div class="tu-words">
            ${['사과', '수건', '시계'].map((w) => `<div class="tu-word"><span class="w">${w}</span><span class="ch"><i>ㅅ</i><i>ㄱ</i></span></div>`).join('')}
            <div class="tu-word bad"><span class="w">사과를<span class="strike"></span></span><span class="why">글자 수가 달라요</span></div>
          </div>
        </div>`,
      async play(r, c) {
        await run(c, $('.tu-glyph-sm', r), { opacity: [0, 1], transform: ['scale(1.35)', 'none'], filter: ['blur(12px)', 'blur(0)'] }, { duration: 680 });
        const good = $$('.tu-word:not(.bad)', r);
        $$('.tu-word', r).forEach((el) => (el.style.opacity = 0));
        await all(good.map((el, i) => run(c, el, rise, { duration: 560, delay: 300 + i * 160 })));
        // 각 단어 아래에 그 단어의 초성이 하나씩 떠오른다
        await all(good.flatMap((el, i) => $$('.ch i', el).map((j, k) => run(c, j, pop, { duration: 420, delay: i * 200 + k * 110 }))));
        await wait(c, 600);
        const bad = $('.tu-word.bad', r);
        await run(c, bad, rise, { duration: 520 });
        await run(c, $('.strike', bad), { transform: ['scaleX(0)', 'scaleX(1)'] }, { duration: 380, easing: 'cubic-bezier(0.77, 0, 0.175, 1)' });
        await run(c, $('.why', bad), { opacity: [0, 1] }, { duration: 300 });
      },
    },
    {
      key: 'write',
      label: '쓰는 법',
      caption: '각자 노트북 입력칸에 쓰고 Enter — 시간 안에 몇 개든',
      sub: '다른 사람이 쓴 단어는 마감 전까지 아무에게도 안 보여요',
      dur: 10000,
      html: () => `<div class="tu-laptop">
          <div class="tu-screen">
            <div class="tu-mini-head"><span class="g">ㅅㄱ</span><span class="t"><span class="sec">38</span>초</span></div>
            <div class="tu-mini-band"><i></i></div>
            <div class="tu-input"><span class="txt"></span><span class="caret"></span><span class="add">${icon('plus')}추가</span></div>
            <div class="tu-chips"></div>
          </div>
          <span class="tu-enter">Enter</span>
        </div>`,
      async play(r, c) {
        await run(c, $('.tu-screen', r), { opacity: [0, 1], transform: ['translateY(5vh) scale(0.96)', 'none'] }, { duration: 700 });
        run(c, $('.tu-mini-band i', r), { transform: ['scaleX(0.95)', 'scaleX(0.6)'] }, { duration: 9000, easing: 'linear' }).catch(() => {});
        (async () => {
          for (let s = 37; s >= 30; s--) {
            await wait(c, 1100);
            $('.sec', r).textContent = s;
          }
        })().catch(() => {});
        const txt = $('.txt', r);
        // 실제 한글 입력기가 조합하는 순서 그대로
        const WORDS = [
          ['ㅅ', '수', '숙', '수거', '수건'],
          ['ㅅ', '시', '식', '시계'],
          ['ㅅ', '소', '송', '송ㄱ', '송고', '송곳'],
        ];
        for (const steps of WORDS) {
          for (const s of steps) {
            txt.textContent = s;
            await wait(c, 150);
          }
          await wait(c, 260);
          await all([
            run(c, $('.tu-enter', r), [{ transform: 'none' }, { transform: 'translateY(0.6vh) scale(0.95)', background: '#e3e7ff', offset: 0.35 }, { transform: 'none' }], { duration: 300 }),
            run(c, $('.add', r), [{ transform: 'none' }, { transform: 'scale(0.94)', offset: 0.35 }, { transform: 'none' }], { duration: 300 }),
          ]);
          const word = steps[steps.length - 1];
          txt.textContent = '';
          const el = document.createElement('span');
          el.className = 'tu-chip';
          el.textContent = word;
          $('.tu-chips', r).prepend(el);
          await run(c, el, pop, { duration: 420 });
          await wait(c, 380);
        }
      },
    },
    {
      key: 'score',
      label: '채점',
      caption: '나만 쓴 단어만 1점, 겹치면 쓴 사람 모두 0점',
      dur: 11500,
      html: () => {
        const P = [
          ['민수', ['사과', '소금', '상가']],
          ['지영', ['사과', '수건', '세균']],
          ['현우', ['수건', '사과', '송곳']],
        ];
        return `<div class="tu-board">${P.map(
          ([n, ws]) => `<div class="tu-p">${av(n)}<span class="nm">${n}</span>
            <div class="tu-p-words">${ws.map((w) => chip(w)).join('')}</div>
            <div class="tu-p-score"><b>0</b>점</div></div>`,
        ).join('')}</div>`;
      },
      async play(r, c) {
        const cols = $$('.tu-p', r);
        const chips = $$('.tw', r);
        chips.forEach((el) => (el.style.opacity = 0));
        await all(cols.map((el, i) => run(c, el, rise, { duration: 600, delay: i * 120 })));
        await all(chips.map((el, i) => run(c, el, pop, { duration: 420, delay: (i % 3) * 140 + Math.floor(i / 3) * 60 })));
        await wait(c, 600);
        // 같은 단어끼리 함께 커졌다가 부딪혀 회색이 된다
        for (const w of ['사과', '수건']) {
          const same = $$(`.tw[data-w="${w}"]`, r);
          await all(same.map((el) => run(c, el, [
            { transform: 'none', boxShadow: '0 0 0 0 rgba(255,255,255,0)' },
            { transform: 'scale(1.18)', boxShadow: '0 0 0 1vh rgba(255,255,255,0.35)', offset: 0.45 },
            { transform: 'translateX(-0.6vh) scale(1)', offset: 0.7 },
            { transform: 'translateX(0.6vh)', offset: 0.85 },
            { transform: 'none', boxShadow: '0 0 0 0 rgba(255,255,255,0)' },
          ], { duration: 820 })));
          same.forEach((el) => {
            el.classList.add('dup');
            el.insertAdjacentHTML('beforeend', `<span class="x">×${same.length}</span>`);
          });
          await wait(c, 650);
        }
        // 남은 단어는 금색으로, +1이 떠오르고 점수가 오른다
        for (const el of chips.filter((x) => !x.classList.contains('dup'))) {
          el.classList.add('uniq');
          const plus = document.createElement('span');
          plus.className = 'tu-plus';
          plus.textContent = '+1';
          el.appendChild(plus);
          const b = el.closest('.tu-p').querySelector('.tu-p-score b');
          b.textContent = Number(b.textContent) + 1;
          await all([
            run(c, el, [{ transform: 'none' }, { transform: 'scale(1.12)', offset: 0.4 }, { transform: 'none' }], { duration: 420 }),
            run(c, plus, { opacity: [0, 1, 0], transform: ['translateY(0)', 'translateY(-3vh)', 'translateY(-5vh)'] }, { duration: 900, easing: 'ease-out' }),
            run(c, b, [{ transform: 'none' }, { transform: 'scale(1.3)', offset: 0.4 }, { transform: 'none' }], { duration: 420 }),
          ]);
          await wait(c, 120);
        }
      },
    },
    {
      key: 'judge',
      label: '애매한 단어',
      caption: '애매한 단어는 사회자가 정리해요',
      dur: 8500,
      html: () => `<div class="tu-rules">
          <div class="tu-rule"><div class="demo"><span class="tu-raw"><span>사</span><span class="sp"> </span><span>과</span><span class="bang">!</span></span><span class="tu-arrow">${icon('arrow-right')}</span>${chip('사과')}</div><p class="desc">띄어쓰기·문장부호는 무시해요</p></div>
          <div class="tu-rule"><div class="demo">${chip('카톡')}<span class="tu-tag">사전에 없음</span><span class="tu-seg"><span class="knob"></span><i>인정</i><i>기각</i></span></div><p class="desc">사전에 없는 말은 사회자가 판정해요</p></div>
          <div class="tu-rule"><div class="demo">${chip('삼겹')}<span class="tu-flag">${icon('flag')}이의</span></div><p class="desc">이상한 단어엔 누구든 이의를 걸 수 있어요</p></div>
        </div>`,
      async play(r, c) {
        const rows = $$('.tu-rule', r);
        rows.forEach((el) => (el.style.opacity = 0));
        // 1) 띄어쓰기와 느낌표가 빠지며 글자가 붙는다
        await run(c, rows[0], rise, { duration: 520 });
        const [sp, bang] = [$('.sp', r), $('.bang', r)];
        await all([
          run(c, sp, { maxWidth: ['1.2em', '0em'] }, { duration: 520, delay: 300 }),
          run(c, bang, { opacity: [1, 0], maxWidth: ['1em', '0em'] }, { duration: 520, delay: 300 }),
        ]);
        await run(c, $('.tu-arrow', rows[0]), { opacity: [0, 1], transform: ['translateX(-2vh)', 'none'] }, { duration: 360 });
        await run(c, $('.tw', rows[0]), pop, { duration: 420 });
        // 2) 기각 → 인정으로 스위치가 넘어간다
        await run(c, rows[1], rise, { duration: 520 });
        const [ok, no] = $$('.tu-seg i', rows[1]);
        const knob = $('.knob', rows[1]);
        const place = (el) => ({ left: el.offsetLeft + 'px', width: el.offsetWidth + 'px' });
        Object.assign(knob.style, place(no));
        await wait(c, 500);
        await run(c, knob, [{ ...place(no), background: '#ff6b5e' }, { ...place(ok), background: '#3fd6a4' }], { duration: 480 });
        ok.style.color = '#062a1e';
        // 3) 이의 깃발이 흔들린다
        await run(c, rows[2], rise, { duration: 520 });
        await run(c, $('.tu-flag', rows[2]), [{ transform: 'none' }, { transform: 'rotate(-6deg) scale(1.08)' }, { transform: 'rotate(5deg) scale(1.08)' }, { transform: 'rotate(-3deg)' }, { transform: 'none' }], { duration: 700 });
      },
    },
    {
      key: 'strategy',
      label: '전략',
      caption: '다들 떠올릴 단어는 피하고, 나만 떠올릴 단어를 노리세요',
      dur: 8000,
      html: () => `<div class="tu-vs">
          <div class="tu-side">${chip('사과')}<div class="tu-crowd">${['민수', '지영', '현우', '서연', '도윤', '하은'].map(av).join('')}</div><span class="lab">6명이 같이 씀</span><span class="tu-result zero">0점</span></div>
          <div class="tu-side">${chip('송곳')}<div class="tu-crowd">${av('현우')}</div><span class="lab">나만 씀</span><span class="tu-result win">+1</span></div>
        </div>`,
      async play(r, c) {
        const [L, R] = $$('.tu-side', r);
        $$('.tu-crowd .av, .lab, .tu-result', r).forEach((el) => (el.style.opacity = 0));
        await all([run(c, L, rise, { duration: 560 }), run(c, R, rise, { duration: 560, delay: 120 })]);
        await all($$('.tu-crowd .av', L).map((el, i) => run(c, el, { opacity: [0, 1], transform: ['translateY(-4vh)', 'none'] }, { duration: 380, delay: i * 140 })));
        await run(c, $('.lab', L), { opacity: [0, 1] }, { duration: 300 });
        $('.tw', L).classList.add('dup');
        await run(c, $('.tu-result', L), pop, { duration: 460 });
        await wait(c, 500);
        await run(c, $('.tu-crowd .av', R), { opacity: [0, 1], transform: ['translateY(-4vh)', 'none'] }, { duration: 420 });
        await run(c, $('.lab', R), { opacity: [0, 1] }, { duration: 300 });
        $('.tw', R).classList.add('uniq');
        await run(c, $('.tu-result', R), [{ opacity: 0, transform: 'scale(0.5)' }, { opacity: 1, transform: 'scale(1.25)', offset: 0.55 }, { opacity: 1, transform: 'none' }], { duration: 620 });
        await run(c, R, [{ boxShadow: '0 0 0 0 rgba(255,200,61,0)' }, { boxShadow: '0 0 0 1.2vh rgba(255,200,61,0.35)' }, { boxShadow: '0 0 0 0 rgba(255,200,61,0)' }], { duration: 1100 });
      },
    },
    {
      key: 'ready',
      label: '준비',
      caption: 'QR이나 주소로 접속한 뒤 시작해요',
      dur: Infinity,
      html: (o) => `<div class="tu-ready">
          <h2>준비됐나요?</h2>
          ${o.code ? `<div class="keys">${[...o.code].map((ch) => `<span class="key">${esc(ch)}</span>`).join('')}</div>` : ''}
          ${o.url ? `<p class="url">${esc(o.url)}</p>` : ''}
          <div class="acts">
            ${o.canStart ? `<button class="btn btn-primary btn-xl" type="button" data-tu="start">${icon('play')}게임 시작</button>` : ''}
            <button class="btn btn-ghost btn-xl" type="button" data-tu="close">설명 닫기</button>
          </div>
        </div>`,
      async play(r, c) {
        await run(c, $('h2', r), { opacity: [0, 1], transform: ['scale(1.2)', 'none'], filter: ['blur(10px)', 'blur(0)'] }, { duration: 640 });
        await all($$('.key', r).map((el, i) => run(c, el, pop, { duration: 420, delay: i * 90 })));
        const rest = $$('.url, .acts', r);
        await all(rest.map((el, i) => run(c, el, rise, { duration: 480, delay: i * 120 })));
      },
    },
  ];

  // ---------- 진행 ----------
  let box, idx = 0, ctx = null, timer = null, auto = true, opts = {}, lastFocus = null;

  function build() {
    box = document.createElement('div');
    box.className = 'tutorial';
    box.id = 'tutorial';
    box.hidden = true;
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', '게임 방법');
    box.innerHTML = `
      <div class="tu-top">
        <div class="tu-progress">${SCENES.map(() => '<i></i>').join('')}</div>
        <div class="tu-meta"><span class="tu-step" aria-live="polite"></span>
          <button class="btn btn-ghost btn-sm" type="button" data-tu="auto" aria-pressed="true">${icon('timer')}<span>자동 넘김</span></button>
          <button class="btn btn-ghost btn-sm" type="button" data-tu="close" aria-label="설명 닫기">${icon('x')}</button></div>
      </div>
      <div class="tu-stage"></div>
      <div class="tu-foot">
        <p class="tu-caption" aria-live="polite"></p>
        <div class="tu-ctl">
          <button class="btn btn-ghost btn-lg" type="button" data-tu="prev">${icon('chevron-left')}이전</button>
          <button class="btn btn-primary btn-lg" type="button" data-tu="next">다음${icon('arrow-right')}</button>
        </div>
      </div>`;
    document.body.appendChild(box);
    box.addEventListener('click', (e) => {
      const a = e.target.closest('[data-tu]')?.dataset.tu;
      if (a === 'next') go(idx + 1);
      if (a === 'prev') go(idx - 1);
      if (a === 'close') close();
      if (a === 'auto') setAuto(!auto);
      if (a === 'start') {
        close();
        opts.onStart?.();
      }
    });
  }

  function kill() {
    if (ctx) {
      ctx.dead = true;
      ctx.anims.forEach((a) => a.cancel());
      ctx.timers.forEach(clearTimeout);
    }
    clearTimeout(timer);
  }

  function schedule() {
    clearTimeout(timer);
    const s = SCENES[idx];
    if (auto && Number.isFinite(s.dur)) timer = setTimeout(() => go(idx + 1), s.dur);
  }

  function renderProgress() {
    const s = SCENES[idx];
    $$('.tu-progress i', box).forEach((el, i) => {
      el.className = i < idx ? 'done' : i === idx ? 'cur' : '';
      if (i === idx) {
        el.style.setProperty('--d', Number.isFinite(s.dur) ? s.dur + 'ms' : '1ms');
        // 같은 장면을 다시 보여 줄 때도 채움 애니메이션이 처음부터 돌도록
        el.classList.remove('cur');
        void el.offsetWidth;
        el.classList.add('cur');
      }
    });
    box.classList.toggle('manual', !auto);
    $('.tu-step', box).textContent = `${idx + 1} / ${SCENES.length} · ${s.label}`;
    $('[data-tu="prev"]', box).disabled = idx === 0;
    $('[data-tu="next"]', box).classList.toggle('hidden', idx === SCENES.length - 1);
  }

  function go(i) {
    if (i < 0 || i >= SCENES.length) return;
    kill();
    idx = i;
    const s = SCENES[idx];
    const stage = $('.tu-stage', box);
    stage.innerHTML = `<div class="tu-scene tu-${s.key}">${s.html(opts)}</div>`;
    $('.tu-caption', box).innerHTML = esc(s.caption) + (s.sub ? `<small>${esc(s.sub)}</small>` : '');
    renderProgress();
    ctx = newCtx();
    s.play($('.tu-scene', stage), ctx).catch((e) => {
      if (!(e instanceof Cancel)) console.error(e);
    });
    schedule();
  }

  function setAuto(on) {
    auto = on;
    const b = $('[data-tu="auto"]', box);
    b.setAttribute('aria-pressed', String(on));
    b.querySelector('span').textContent = on ? '자동 넘김' : '직접 넘김';
    renderProgress();
    schedule();
  }

  function onKey(e) {
    if (!box || box.hidden) return;
    if (e.target.closest('input, select, textarea')) return;
    const k = e.key;
    if (k === 'ArrowRight' || k === ' ' || k === 'PageDown') go(idx + 1);
    else if (k === 'ArrowLeft' || k === 'PageUp') go(idx - 1);
    else if (k === 'Escape') close();
    else return;
    e.preventDefault();
    e.stopImmediatePropagation(); // 결과 공개 화면의 Space 단축키와 겹치지 않게
  }
  document.addEventListener('keydown', onKey, true);

  function open(o = {}) {
    if (!box) build();
    opts = o;
    lastFocus = document.activeElement;
    box.hidden = false;
    document.documentElement.style.overflow = 'hidden';
    setAuto(true);
    go(o.start || 0);
    $('[data-tu="next"]', box).focus();
  }

  function close() {
    if (!box || box.hidden) return;
    kill();
    box.hidden = true;
    document.documentElement.style.overflow = '';
    lastFocus?.focus?.();
  }

  window.Tutorial = { open, close, get isOpen() { return !!box && !box.hidden; }, SCENES };
})();
