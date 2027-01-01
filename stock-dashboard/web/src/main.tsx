import { Component, lazy, StrictMode, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { setCalm, usePoll, type Model, type Positions, type Scorecard, type State, type Summary } from './api'
import { refreshPush } from './Devices'
import { amt, cover, hm, md, mdk, PERIODS, won } from './format'
import { Home } from './Home'
import { Gate, type Who } from './Login'
import { Pic, type Glyph } from './Phone'
import { useSaved } from './saved'
import { Settings, THEMES, useHomeItems, type Theme } from './Settings'
import './style.css'
import { DICT, VoiceContext, type Voice } from './terms'
import { Fail, Icon, Tooltip, Wait } from './ui'

// 처음에는 홈만 받고, 나머지 화면은 열 때 받는다
const AiUsage = lazy(() => import('./Ai').then(m => ({ default: m.AiUsage })))
const ApprovePage = lazy(() => import('./Approve').then(m => ({ default: m.ApprovePage })))
const BriefPage = lazy(() => import('./Brief').then(m => ({ default: m.BriefPage })))
const FactorsPage = lazy(() => import('./Factors').then(m => ({ default: m.FactorsPage })))
const FactorTests = lazy(() => import('./Factors').then(m => ({ default: m.FactorTests })))
const Holdings = lazy(() => import('./Holdings').then(m => ({ default: m.Holdings })))
const LabPage = lazy(() => import('./Lab').then(m => ({ default: m.LabPage })))
const AnalysisPage = lazy(() => import('./Live').then(m => ({ default: m.AnalysisPage })))
const ModelPage = lazy(() => import('./Model').then(m => ({ default: m.ModelPage })))
const PaperPageView = lazy(() => import('./Paper').then(m => ({ default: m.PaperPageView })))
const ScenarioPage = lazy(() => import('./Scenario').then(m => ({ default: m.ScenarioPage })))
const RecordsPage = lazy(() => import('./Scorecard').then(m => ({ default: m.RecordsPage })))
const ScorecardPage = lazy(() => import('./Scorecard').then(m => ({ default: m.ScorecardPage })))
const ScreenerPage = lazy(() => import('./Screener').then(m => ({ default: m.ScreenerPage })))
const SignalsPage = lazy(() => import('./Signals').then(m => ({ default: m.SignalsPage })))
const SourcesPage = lazy(() => import('./Sources').then(m => ({ default: m.SourcesPage })))
const Stock = lazy(() => import('./Stock').then(m => ({ default: m.Stock })))
const SurgePageView = lazy(() => import('./Surge').then(m => ({ default: m.SurgePageView })))
const SurgeLabPage = lazy(() => import('./SurgeLab').then(m => ({ default: m.SurgeLabPage })))

type Page = readonly [to: string, name: string]
type Group = { name: string; pages: readonly Page[] }
// 위쪽 메뉴의 묶음. 이름을 누르면 첫 화면으로 간다. 앞은 투자 판단에 쓰는 화면, 뒤의 둘은 분석 엔진을 연구하고 관리하는 화면이다 (docs/06 6절)
const ASSETS: Group = { name: '내 자산', pages: [['', '내 자산'], ['holdings', '보유 종목'], ['scenario', '시나리오']] }
const FIND: Group = { name: '종목 찾기', pages: [['stock', '종목 검색'], ['screen', '조건 검색']] }
const MARKET: Group = { name: '시장 탐색', pages: [['surge', '급등 관찰']] }
const FORECAST: Group = { name: '예측', pages: [['signals', '5거래일 예측'], ['scorecard', '예측 성과'], ['records', '예측 기록']] }
const CAUSES: Group = { name: '종목 분석', pages: [['factors', '영향 요인'], ['analysis', '변동 원인']] }
const INVEST: Group = { name: '투자 관리', pages: [['paper', '모의투자'], ['approve', '주문 승인']] }
const LAB: Group = { name: '연구실', pages: [['lab', '시뮬레이션'], ['surge-study', '급등 연구'], ['model', '모델 검증'], ['tests', '요인 검증']] }
const ADMIN: Group = { name: '관리', pages: [['sources', '데이터 상태'], ['ai', 'AI 사용']] }
const MENU = [ASSETS, FIND, MARKET, FORECAST, CAUSES, INVEST], ENGINE = [LAB, ADMIN], GROUPS = [...MENU, ...ENGINE]
const OTHER: readonly Page[] = [['brief', '아침 요약'], ['more', '설정']]
const PAGES = [...GROUPS.flatMap(g => g.pages), ...OTHER]
// 휴대폰 아래 줄. 자주 보는 넷과 더보기. 한 칸이 위의 묶음을 하나나 둘씩 맡는다 (docs/13)
const TABS: readonly (readonly [to: string, name: string, pic: Glyph, groups: readonly Group[], also: readonly string[]])[] = [['', '홈', 'home', [ASSETS, INVEST], ['brief']], ['stock', '종목', 'search', [FIND, CAUSES], []], ['surge', '급등', 'pulse', [MARKET], []],
  ['signals', '예측', 'trend', [FORECAST], []], ['more', '더보기', 'more', ENGINE, ['more']]]

// 국내는 #/stock/005930, 미국은 #/stock/us/AAPL. 종목 이름의 빗금은 %2F로 적는다
const read = () => {
  const [page = '', arg = '', sub = ''] = location.hash.replace(/^#\/?/, '').split('/')
  let hypo = null
  try { hypo = page === 'factors' && arg ? decodeURIComponent(arg).slice(0, 80) : null } catch { /* 잘린 주소 */ }
  return { page, hypo, spot: page === 'surge' && arg === 'spot', lab: { run: /^\d{1,9}$/.test(arg) ? +arg : null, view: arg === 'new' ? arg : sub }, arg: /^[0-9A-Z]{6}$/.test(arg) ? arg : null, us: arg === 'us' && /^(?:[0-9A-Z.-]|%2F){1,16}$/.test(sub) ? decodeURIComponent(sub) : null }
}

function App({ who }: { who: Who | null }) {
  const [route, setRoute] = useState(read)
  const [voice, setVoice] = useSaved<Voice>('voice', 'plain', ['talk', 'plain'])
  const [theme, setTheme] = useSaved<Theme>('theme', 'system', THEMES.map(t => t[0]))
  const [days, setDays] = useSaved<number>('days', 60, PERIODS.map(p => p[0]))
  const [items, setItems] = useHomeItems()
  const [hide, setHide] = useSaved<'on' | 'off'>('stockdash.cover', 'off', ['on', 'off']), setCover = (on: boolean) => setHide(on ? 'on' : 'off')
  cover(hide === 'on')
  useEffect(() => { void refreshPush() }, [])
  const [query, setQuery] = useState('')
  const terms = DICT.terms.filter(t => [t.talk, t.mean, t.plain].some(v => v.toLowerCase().includes(query.trim().toLowerCase())))
  const dict = useRef<HTMLDialogElement>(null), body = useRef<HTMLElement>(null)
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    // 휴대폰의 상태 표시줄 색. 화면 모드를 직접 고르면 두 줄을 같은 색으로 맞춘다
    document.querySelectorAll<HTMLMetaElement>('meta[name=theme-color]').forEach(m => { m.content = (theme === 'system' ? m.media.includes('dark') : theme === 'dark') ? '#0F1817' : '#FFFFFF' })
  }, [theme])
  useEffect(() => {
    const change = () => { dict.current?.close(); setRoute(read()); window.scrollTo(0, 0) }
    addEventListener('hashchange', change)
    return () => removeEventListener('hashchange', change)
  }, [])
  const page = PAGES.some(m => m[0] === route.page) ? route.page : ''
  const title = PAGES.find(m => m[0] === page)![1]
  const inside = (g: Group) => g.pages.some(p => p[0] === page), group = GROUPS.find(inside), tab = TABS.find(t => t[3].some(inside) || t[4].includes(page))!
  const stock = page === 'stock' || page === 'analysis'
  const first = useRef(true)
  useEffect(() => {
    document.title = `${title} | 내 주식`
    if (first.current) first.current = false
    else body.current!.focus({ preventScroll: true })      // 화면이 바뀌면 읽기 프로그램과 탭 순서를 본문에서 시작한다
  }, [title])

  // 옆으로 미는 메뉴에서 지금 화면의 이름이 잘려 있지 않게 한다
  useEffect(() => { document.querySelectorAll('.sibs [aria-current]').forEach(a => { const bar = a.parentElement!; bar.scrollLeft = (a as HTMLElement).offsetLeft - (bar.clientWidth - a.clientWidth) / 2 }) }, [page])

  const state = usePoll<State>('/api/state', 10, 60)
  const summary = usePoll<Summary>(page === '' ? '/api/summary' : null, 10, 60)
  const positions = usePoll<Positions>(page === 'holdings' ? '/api/positions' : null, 10, 60)
  const model = usePoll<Model>(page === 'model' || page === 'scorecard' ? '/api/model' : null, 600)
  const [version, setVersion] = useState<string | null>(null)
  const card = usePoll<Scorecard>(page === 'scorecard' || page === 'records' ? `/api/scorecard${version ? `?version=${encodeURIComponent(version)}` : ''}` : null, 600)
  const session = state.data?.session
  useEffect(() => { if (session !== undefined) setCalm(!session) }, [session])
  const s = state.data, main = { '': summary, holdings: positions, model, scorecard: card, records: card }[page as string] ?? null

  const todo = !!s?.todo.length && <span className="badge" aria-label={`확인 필요 ${s.todo.length}건`}>{s.todo.length}</span>
  const top = (g: Group) => <a key={g.name} href={`#/${g.pages[0]![0]}`} aria-current={g === group || (g === ASSETS && page === 'brief') ? 'page' : undefined}>{g.name}{g === ASSETS && todo}</a>
  // 묶음 안의 화면들. 휴대폰에서는 아래 줄의 한 칸이 맡는 묶음을 모두 잇는다
  const sibs = group && group !== MARKET && !(stock && (route.arg || route.us)) && <nav className="sibs" aria-label={group.name}>{tab[3].flatMap(g => g.pages.map(([to, name]) =>
    <a key={to} className={g === group ? undefined : 'only'} href={`#/${to}`} aria-current={to === page ? 'page' : undefined}>{name}</a>))}</nav>
  const words = () => dict.current!.showModal()

  return <VoiceContext value={voice}>
    <a className="skip" href="#content" onClick={e => { e.preventDefault(); body.current!.focus() }}>본문 바로가기</a>
    {s?.demo && <div className="banner">데모 · 모의 시세 및 잔고</div>}
    <nav className="top" aria-label="주 메뉴">
      <a className="brand" href="#/" aria-label="내 주식"><svg width="18" height="17" viewBox="0 0 18 17" aria-hidden="true"><path d="M0 10h4.6v7H0zM6.6 5h4.6v12H6.6zM13.2 0H18v17h-4.8z" /></svg><span>내 주식</span></a>
      <div className="menu">{MENU.map(top)}</div>
      <div className="menu engine">{ENGINE.map(top)}</div>
      <div className="end"><button className="words" onClick={words}>용어 사전</button><a href="#/more" aria-current={page === 'more' ? 'page' : undefined}>설정</a></div>
    </nav>
    <main id="content" ref={body} tabIndex={-1}>
      <header>
        <h1 className={stock ? 'sr' : ''}>{page === 'more' ? <><span className="wide">설정</span><span className="thin">더보기</span></> : title}</h1>
        {s && <Status s={s} error={state.error} />}
      </header>
      {sibs}
      <Fail got={state} what="서버 상태" />
      {main && !state.error && <Fail got={main} what="자료" />}
      <Shelf key={page}><Suspense fallback={<p className="empty" role="status">화면 불러오는 중</p>}>
      {s && page === '' && summary.data && <Home data={summary.data} state={s} items={items} setCover={setCover} />}
      {s && page === 'holdings' && positions.data && <Holdings data={positions.data} state={s} />}
      {page === 'scenario' && <ScenarioPage />}
      {page === 'paper' && <PaperPageView />}
      {page === 'approve' && <ApprovePage />}
      {page === 'model' && model.data && <ModelPage data={model.data} />}
      {page === 'sources' && <SourcesPage />}
      {page === 'ai' && <AiUsage />}
      {page === 'brief' && <BriefPage />}
      {page === 'analysis' && <AnalysisPage symbol={route.arg} />}
      {page === 'factors' && <FactorsPage id={route.hypo} />}
      {page === 'tests' && <FactorTests />}
      {page === 'screen' && <ScreenerPage />}
      {page === 'surge' && <SurgePageView spot={route.spot} />}
      {page === 'surge-study' && <SurgeLabPage />}
      {page === 'lab' && <LabPage {...route.lab} />}
      {s && page === 'signals' && <SignalsPage state={s} />}
      {page === 'scorecard' && card.data && <ScorecardPage data={card.data} model={model.data} pick={setVersion} />}
      {page === 'records' && card.data && <RecordsPage data={card.data} pick={setVersion} />}
      {s && page === 'stock' && <Stock symbol={route.arg} us={route.us} days={days} setDays={setDays} state={s} />}
      {page === 'more' && <Settings {...{ theme, setTheme, voice, setVoice, items, setItems, setCover, words, who }} engine={ENGINE.flatMap(g => g.pages)} />}
      </Suspense></Shelf>
      {!state.error && !main?.error && (!s || (main && !main.data)) && <Wait got={state} what="서버 상태" />}
    </main>
    <footer>실계좌는 조회 전용 · 주문은 모의 계좌에만 전송</footer>
    <nav className="tabs" aria-label="주 메뉴">{TABS.map(t => { const [to, name, pic] = t; return <a key={to} href={`#/${to}`} aria-current={t === tab ? 'page' : undefined}><Pic name={pic} />{name}{to === '' && todo}</a> })}</nav>
    <Tooltip />
    <dialog ref={dict} aria-labelledby="dt" onClick={e => { if (e.target === e.currentTarget) e.currentTarget.close() }}><div>
      <div className="head"><h2 id="dt">용어 사전</h2><button className="icon" aria-label="닫기" onClick={() => dict.current!.close()}><Icon name="close" /></button></div>
      <input type="search" aria-label="용어 검색" value={query} onChange={e => setQuery(e.target.value)} placeholder="평단, 매입가" />
      <p className="note" role="status">{terms.length ? `${terms.length}개` : '일치하는 용어 없음'}</p>
      {terms.length > 0 && <div className="scroll"><table className="text"><thead><tr><th>커뮤니티 용어</th><th>뜻</th><th>기본 용어</th></tr></thead>
        <tbody>{terms.map(t => <tr key={t.id}><th>{t.talk}</th><td>{t.mean}</td><td>{t.plain}</td></tr>)}</tbody></table></div>}
    </div></dialog>
  </VoiceContext>
}

/** 화면을 받지 못했을 때. 새 버전을 올리면 열어 둔 화면이 알던 파일 이름이 없어진다. 한 번은 스스로 새로 고친다 */
class Shelf extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? <p className="empty">화면을 불러오지 못함 <button className="lk" onClick={() => location.reload()}>새로 고침</button></p> : this.props.children }
}
addEventListener('vite:preloadError', () => {
  const last = Number(sessionStorage.getItem('stockdash.reload') ?? 0)
  if (Date.now() - last > 60_000) { sessionStorage.setItem('stockdash.reload', String(Date.now())); location.reload() }
})

/** 지금 보는 숫자를 믿어도 되는지. 제때 받았으면 시각만 조용히 적고, 문제가 있을 때만 강조한다 */
function Status({ s, error }: { s: State; error: string | null }) {
  const ago = s.account_age === null || !s.account_at ? null : s.session && s.account_age < 3600 ? s.account_age < 60 ? `${s.account_age}초 전` : `${Math.floor(s.account_age / 60)}분 전` : `${md(s.account_at)} ${hm(s.account_at)}`
  const bad = error ? ['연결 끊김'] : [!s.account_at ? '잔고 미수신' : s.stale ? `잔고 수신 지연 · ${ago}` : s.diff ? `잔고 합계 차이 ${amt(`${won(s.diff)}원`)}` : null,
    !s.prices.day ? '종가 미수신' : s.prices.late !== false ? `종가 지연 · ${md(s.prices.day)}까지` : null].filter(v => v !== null)
  return <p className="st"><span>{mdk(s.now)} {hm(s.now)} · {s.market}</span>{!bad.length && ago && <span>잔고 {ago}</span>}
    {bad.map(text => <a key={text} className="bad" href="#/sources"><Icon name="warn" />{text}</a>)}</p>
}

createRoot(document.getElementById('root')!).render(<StrictMode><Gate>{who => <App who={who} />}</Gate></StrictMode>)
