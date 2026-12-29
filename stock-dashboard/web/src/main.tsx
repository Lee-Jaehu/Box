import { StrictMode, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { usePoll, type Model, type Positions, type Scorecard, type State, type Summary } from './api'
import { AiUsage } from './Ai'
import { ApprovePage } from './Approve'
import { BriefPage } from './Brief'
import { refreshPush } from './Devices'
import { FactorsPage, FactorTests } from './Factors'
import { amt, cover, hm, md, mdk, won } from './format'
import { Holdings } from './Holdings'
import { Home } from './Home'
import { LabPage } from './Lab'
import { Gate, type Who } from './Login'
import { AnalysisPage } from './Live'
import { ModelPage } from './Model'
import { PaperPageView } from './Paper'
import { Pic, type Glyph } from './Phone'
import { RecordsPage, ScorecardPage } from './Scorecard'
import { ScenarioPage } from './Scenario'
import { ScreenerPage } from './Screener'
import { useSaved } from './saved'
import { Settings, THEMES, useHomeItems, type Theme } from './Settings'
import { SignalsPage } from './Signals'
import { SourcesPage } from './Sources'
import { PERIODS, Stock } from './Stock'
import { SurgePageView } from './Surge'
import { SurgeLabPage } from './SurgeLab'
import './style.css'
import { DICT, VoiceContext, type Voice } from './terms'
import { Fail, Icon, Tooltip, Wait } from './ui'

type Page = readonly [to: string, name: string]
// 앞은 투자 판단에 쓰는 화면, 뒤는 분석 엔진을 관리하는 화면이다. 둘을 섞지 않는다 (docs/06 6절)
const MENU: readonly Page[] = [['', '내 자산'], ['holdings', '보유 종목'], ['scenario', '시나리오'], ['paper', '모의투자'], ['approve', '주문 승인'], ['stock', '종목 검색'], ['screen', '조건 검색'], ['surge', '급등 관찰'], ['signals', '5거래일 예측'], ['scorecard', '예측 성과'], ['factors', '영향 요인']]
const ENGINE: readonly Page[] = [['model', '모델 검증'], ['tests', '요인 검증'], ['surge-study', '급등 연구'], ['lab', '시뮬레이션'], ['records', '예측 기록'], ['ai', 'AI 사용'], ['sources', '데이터 상태']]
const OTHER: readonly Page[] = [['analysis', '변동 원인'], ['brief', '아침 요약'], ['more', '설정']]
const PAGES = [...MENU, ...ENGINE, ...OTHER]
const OWN = MENU.slice(0, 5), STOCKS = MENU.slice(5, 7), FORECAST = MENU.slice(8)
// 휴대폰 아래 줄. 자주 보는 넷과 더보기. 나머지 화면은 묶음의 윗줄과 더보기에 있다 (docs/13)
const TABS: readonly (readonly [to: string, name: string, pic: Glyph, pages: readonly string[]])[] = [['', '홈', 'home', ['brief', ...OWN.map(p => p[0])]], ['stock', '종목', 'search', ['stock', 'analysis', 'screen']], ['surge', '급등', 'pulse', ['surge']],
  ['signals', '예측', 'trend', FORECAST.map(p => p[0])], ['more', '더보기', 'more', ['more', ...ENGINE.map(p => p[0])]]]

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
  const engine = ENGINE.some(p => p[0] === page), stock = page === 'stock' || page === 'analysis'
  const first = useRef(true)
  useEffect(() => {
    document.title = `${title} | 내 주식`
    if (first.current) first.current = false
    else body.current!.focus({ preventScroll: true })      // 화면이 바뀌면 읽기 프로그램과 탭 순서를 본문에서 시작한다
  }, [title])

  // 옆으로 미는 메뉴에서 지금 화면의 이름이 잘려 있지 않게 한다
  useEffect(() => { document.querySelectorAll('.sibs [aria-current]').forEach(a => { const bar = a.parentElement!; bar.scrollLeft = (a as HTMLElement).offsetLeft - (bar.clientWidth - a.clientWidth) / 2 }) }, [page])

  const state = usePoll<State>('/api/state', 5)
  const summary = usePoll<Summary>(page === '' ? '/api/summary' : null, 10)
  const positions = usePoll<Positions>(page === 'holdings' ? '/api/positions' : null, 10)
  const model = usePoll<Model>(page === 'model' || page === 'scorecard' ? '/api/model' : null, 60)
  const [version, setVersion] = useState<string | null>(null)
  const card = usePoll<Scorecard>(page === 'scorecard' || page === 'records' ? `/api/scorecard${version ? `?version=${encodeURIComponent(version)}` : ''}` : null, 60)
  const s = state.data, main = { '': summary, holdings: positions, model, scorecard: card, records: card }[page as string] ?? null

  const todo = !!s?.todo.length && <span className="badge" aria-label={`확인 필요 ${s.todo.length}건`}>{s.todo.length}</span>
  const link = ([to, name]: Page) => <a key={to} href={`#/${to}`} aria-current={to === page || (to === 'stock' && stock) ? 'page' : undefined}>{name}{to === '' && todo}</a>
  const words = () => dict.current!.showModal()

  return <VoiceContext value={voice}>
    <a className="skip" href="#content" onClick={e => { e.preventDefault(); body.current!.focus() }}>본문 바로가기</a>
    {s?.demo && <div className="banner">데모 · 모의 시세 및 잔고</div>}
    <nav className="top" aria-label="주 메뉴">
      <a className="brand" href="#/" aria-label="내 주식"><svg width="18" height="17" viewBox="0 0 18 17" aria-hidden="true"><path d="M0 10h4.6v7H0zM6.6 5h4.6v12H6.6zM13.2 0H18v17h-4.8z" /></svg><span>내 주식</span></a>
      <div className="menu">{MENU.map(link)}</div>
      <div className="menu engine"><a href="#/model" aria-current={engine ? 'page' : undefined}>분석 엔진</a></div>
      <div className="end"><button className="words" onClick={words}>용어 사전</button><a href="#/more" aria-current={page === 'more' ? 'page' : undefined}>설정</a></div>
    </nav>
    <main id="content" ref={body} tabIndex={-1}>
      <header>
        <h1 className={stock ? 'sr' : ''}>{page === 'more' ? <><span className="wide">설정</span><span className="thin">더보기</span></> : title}</h1>
        {s && <Status s={s} error={state.error} />}
      </header>
      {engine && <nav className="sibs" aria-label="분석 엔진">{ENGINE.map(link)}</nav>}
      {FORECAST.some(p => p[0] === page) && <nav className="sibs phone" aria-label="예측">{FORECAST.map(link)}</nav>}
      {(stock ? !route.arg && !route.us : STOCKS.some(p => p[0] === page)) && <nav className="sibs phone" aria-label="종목">{STOCKS.map(link)}</nav>}
      {OWN.some(p => p[0] === page) && <nav className="sibs phone" aria-label="내 자산">{OWN.map(link)}</nav>}
      <Fail got={state} what="서버 상태" />
      {main && !state.error && <Fail got={main} what="자료" />}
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
      {page === 'more' && <Settings {...{ theme, setTheme, voice, setVoice, items, setItems, setCover, words, who }} engine={ENGINE} />}
      {!state.error && !main?.error && (!s || (main && !main.data)) && <Wait got={state} what="서버 상태" />}
    </main>
    <footer>실계좌는 조회 전용 · 주문은 모의 계좌에만 전송</footer>
    <nav className="tabs" aria-label="주 메뉴">{TABS.map(([to, name, pic, pages]) => <a key={to} href={`#/${to}`} aria-current={pages.includes(page) ? 'page' : undefined}><Pic name={pic} />{name}{to === '' && todo}</a>)}</nav>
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

/** 지금 보는 숫자를 믿어도 되는지. 제때 받았으면 시각만 조용히 적고, 문제가 있을 때만 강조한다 */
function Status({ s, error }: { s: State; error: string | null }) {
  const ago = s.account_age === null || !s.account_at ? null : s.session && s.account_age < 3600 ? s.account_age < 60 ? `${s.account_age}초 전` : `${Math.floor(s.account_age / 60)}분 전` : `${md(s.account_at)} ${hm(s.account_at)}`
  const bad = error ? ['연결 끊김'] : [!s.account_at ? '잔고 미수신' : s.stale ? `잔고 수신 지연 · ${ago}` : s.diff ? `잔고 합계 차이 ${amt(`${won(s.diff)}원`)}` : null,
    !s.prices.day ? '종가 미수신' : s.prices.late !== false ? `종가 지연 · ${md(s.prices.day)}까지` : null].filter(v => v !== null)
  return <p className="st"><span>{mdk(s.now)} {hm(s.now)} · {s.market}</span>{!bad.length && ago && <span>잔고 {ago}</span>}
    {bad.map(text => <a key={text} className="bad" href="#/sources"><Icon name="warn" />{text}</a>)}</p>
}

createRoot(document.getElementById('root')!).render(<StrictMode><Gate>{who => <App who={who} />}</Gate></StrictMode>)
