// 쌍둥이 수유 보드 — 잠금화면 위젯 (Scriptable 앱용)
// 설치: Scriptable 앱 → + → 이 파일 내용 붙여넣기 → 이름 '수유 위젯'.
// 잠금화면 편집 → 위젯 추가 → Scriptable → 'Script: 수유 위젯', 'Parameter: 단축어에 넣는 기록 주소(…/exec?k=…)'.
// 화면을 켜면 진행 중 수유 시간이 초 단위로 올라가고(아이폰이 직접 셈), 상황 자체는 iOS가 허락하는 간격(보통 5~15분)마다 새로 읽는다.
// 설정의 이름·체중은 받지 않고 '딸'·'아들'로만 보인다: 잠금화면은 누구나 볼 수 있으니까.
// 위: 먼저 먹일 아기의 다음 수유 시각과 마지막 수유 후 지난 시간 · 아래: 다른 아기의 다음 수유 시각과 다음 직수 쪽.

const KEY = 'tf.base';
const CACHE = 'tf-widget-cache.json';
const fm = FileManager.local();
const cachePath = fm.joinPath(fm.cacheDirectory(), CACHE);

async function base() {
  const p = (args.widgetParameter || '').trim();
  if (p) return p;
  if (Keychain.contains(KEY)) return Keychain.get(KEY);
  if (config.runsInWidget) return null;
  const a = new Alert();
  a.title = '기록 주소';
  a.message = '단축어에 넣는 주소(…/exec?k=…)를 붙여 넣어 주세요.';
  a.addTextField('https://script.google.com/macros/s/…/exec?k=…');
  a.addAction('저장'); a.addCancelAction('취소');
  if ((await a.present()) < 0) return null;
  const v = a.textFieldValue(0).trim();
  if (v) Keychain.set(KEY, v);
  return v || null;
}

async function load(b) {
  try {
    const r = new Request(b + (b.includes('?') ? '&' : '?') + 'a=widget');
    r.timeoutInterval = 10;
    const d = await r.loadJSON();
    if (!d || typeof d.now !== 'number') throw new Error('bad');
    fm.writeString(cachePath, JSON.stringify(d));
    return { d, stale: false };
  } catch (e) {
    if (fm.fileExists(cachePath)) return { d: JSON.parse(fm.readString(cachePath)), stale: true };
    return { d: null, stale: true };
  }
}

// 위젯에 쓸 문장 만들기 (시험 가능하도록 따로 둠). 두 아기: 먼저 먹일 아기가 위, 다른 아기는 아랫줄
const dueText = x => x.dueHm ? (x.overdue ? x.dueHm + ' 지남' : '다음 ' + x.dueHm) : '기록 없음';
function lines(d) {
  if (!d) return { title: '수유 보드', main: null, sub: '주소를 확인해 주세요', inline: '수유 보드 · 주소 확인' };
  if (d.crying && d.crying.minutes >= 20) return { title: '울음 ' + d.crying.minutes + '분째', main: { t: d.crying.start, style: 'timer' }, sub: '흔들지 말고, 힘들면 침대에 눕히고 쉬기', inline: '울음 ' + d.crying.minutes + '분째', alert: true };
  const babies = d.babies || [];
  const run = d.running || [];
  if (run.length) {
    const r = run[0], long = run.some(x => x.long);
    const name = run.length === 1 ? r.label : run.map(x => x.label.split(' ')[0]).join('·') + ' 함께';
    const rest = babies.filter(x => !x.running && x.lastFeed);
    return { title: name + (long ? ' · 30분 넘음' : ''), main: { t: r.t, style: 'timer' },
      sub: long ? '졸리면 아기 먼저 침대에' : rest.length ? rest[0].label + ' ' + dueText(rest[0]) : '다음 ' + d.nextSide,
      inline: (run.length === 1 ? r.label : name) + ' 중', alert: long };
  }
  const f = babies.find(x => x.b === d.first) || babies[0];
  if (!f || !babies.some(x => x.lastFeed)) return { title: '수유 기록 없음', main: null, sub: d.forgot ? '끝 안 낸 기록 · 앱에서 확인' : '다음 ' + d.nextSide, inline: '수유 기록 없음' };
  const o = babies.find(x => x !== f);
  const late = babies.some(x => x.late);
  return {
    title: f.label + ' ' + dueText(f) + (f.late ? ' · 깨워서' : ''),
    main: f.lastFeed ? { t: f.lastFeed.t, style: 'relative' } : null,
    sub: d.forgot ? '끝 안 낸 기록 · 앱에서 확인' : (o ? o.label + ' ' + dueText(o) + ' · ' : '') + d.nextSide,
    inline: babies.map(x => x.label + ' ' + (x.dueHm || '—')).join(' · '),
    alert: late,
  };
}

function addWhen(stack, m, font) {
  const x = stack.addDate(new Date(m.t));
  if (m.style === 'timer') x.applyTimerStyle(); else x.applyRelativeStyle();
  x.font = font;
  return x;
}

function build(d, stale, family, b) {
  const L = lines(d);
  const w = new ListWidget();
  if (b) w.url = b;
  w.refreshAfterDate = new Date(Date.now() + 5 * 60e3);
  if (family === 'accessoryInline') {
    // 한 줄: 시간 앞에 붙는 글자는 iOS가 한 줄로 합쳐 보여 준다
    // 진행 중일 때만 시간을 붙임 (평소엔 두 아기의 다음 시각만)
    if (L.main && L.main.style === 'timer') { const s = w.addStack(); s.addText(L.inline + ' '); addWhen(s, L.main, Font.body()); }
    else w.addText(L.inline);
    return w;
  }
  if (family === 'accessoryCircular') {
    w.addAccessoryWidgetBackground = true;
    const t = w.addText(L.alert ? '!' : d && d.running && d.running.length ? '수유' : d && d.first ? ((d.babies || []).find(x => x.b === d.first) || { label: '?' }).label.slice(0, 1) : '?');
    t.font = Font.boldSystemFont(15); t.centerAlignText();
    if (L.main) { const x = addWhen(w, L.main, Font.systemFont(11)); x.centerAlignText(); }
    return w;
  }
  if (family === 'accessoryRectangular') {
    const t = w.addText(L.title); t.font = Font.boldSystemFont(13); t.lineLimit = 1;
    if (L.main) addWhen(w, L.main, Font.systemFont(15));
    const s = w.addStack();
    const st = s.addText(L.sub + (stale ? ' · 예전 정보' : '')); st.font = Font.systemFont(11); st.lineLimit = 1;
    return w;
  }
  // 홈 화면 작은 위젯
  w.backgroundColor = L.alert ? new Color('#FFF4E5') : new Color('#FFFFFF');
  const t = w.addText(L.title); t.font = Font.semiboldSystemFont(13); t.textColor = new Color('#4E5968');
  w.addSpacer(4);
  if (L.main) { const x = addWhen(w, L.main, Font.boldSystemFont(24)); x.textColor = new Color(L.alert ? '#D9480F' : '#191F28'); }
  w.addSpacer();
  const st = w.addText(L.sub); st.font = Font.systemFont(12); st.textColor = new Color('#8B95A1');
  if (stale) { const z = w.addText('예전 정보 · 연결 확인'); z.font = Font.systemFont(10); z.textColor = new Color('#F04452'); }
  return w;
}

async function main() {
  const b = await base();
  const { d, stale } = b ? await load(b) : { d: null, stale: true };
  const family = config.widgetFamily || 'small';
  const w = build(d, stale, family, b);
  if (config.runsInWidget) Script.setWidget(w);
  else if (family === 'small') await w.presentSmall();
  Script.complete();
  return w;
}

// Scriptable에도 module이 있으므로, 시험(node)에서만 켜는 표시로 구분
if (globalThis.__TF_WIDGET_TEST__) globalThis.__TF_WIDGET_TEST__.api = { lines, build, main };
else await main();
