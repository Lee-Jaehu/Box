import { StrictMode, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { usePoll, type Model, type Positions, type Scorecard, type State, type Summary } from './api'
import { FactorsPage } from './Factors'
import { hm, md, won } from './format'
import { Holdings } from './Holdings'
import { Home } from './Home'
import { ModelPage } from './Model'
import { ScorecardPage } from './Scorecard'
import { SignalsPage } from './Signals'
import { PERIODS, Stock } from './Stock'
import './style.css'
import './mobile.css'
import { Dock, Pocket, More, FindStock } from './Mobile'
import { Radar } from './Radar'
const narrow = matchMedia('(max-width: 760px)')
const extra = { radar:'급등 관찰', more:'더보기', overview:'종합 현황' }
import { DICT, VoiceContext, type Voice } from './terms'
import { Tooltip } from './ui'

const MENU = [['', '내 자산'], ['holdings', '보유 종목'], ['stock', '종목 검색'], ['signals', '5거래일 예측'], ['factors', '영향 요인'], ['model', '모델 검증'], ['scorecard', '예측 성과']] as const

// 국내는 #/stock/005930, 미국은 #/stock/us/AAPL. 종목 이름의 빗금은 %2F로 적는다
const read = () => {
  const [page = '', arg = '', sub = ''] = location.hash.replace(/^#\/?/, '').split('/')
  let hypo = null
  try { hypo = page === 'factors' && arg ? decodeURIComponent(arg).slice(0, 80) : null } catch { /* 잘린 주소 */ }
  return { page, hypo, arg: /^[0-9A-Z]{6}$/.test(arg) ? arg : null, us: arg === 'us' && /^(?:[0-9A-Z.-]|%2F){1,16}$/.test(sub) ? decodeURIComponent(sub) : null }
}

function readKey(key: string) {
  try { return localStorage.getItem(key) } catch { return null }
}

function useSaved<T extends string | number>(key: string, first: T, allowed: readonly T[]): [T, (v: T) => void] {
  const [v, set] = useState<T>(() => allowed.find(a => String(a) === readKey(key)) ?? first)
  return [v, next => { try { localStorage.setItem(key, String(next)) } catch { /* 이번 화면에서만 적용 */ } set(next) }]
}

function App() {
  const [mobile,setMobile] = useState(narrow.matches)
  useEffect(()=>{
    const resize=()=>setMobile(narrow.matches)
    narrow.addEventListener('change',resize)
    return ()=>narrow.removeEventListener('change',resize)
  },[])
  const [route, setRoute] = useState(read)
  const [voice, setVoice] = useSaved<Voice>('voice', 'plain', ['talk', 'plain'])
  const [days, setDays] = useSaved<number>('days', 60, PERIODS.map(p => p[0]))
  const [query, setQuery] = useState('')
  const terms = DICT.terms.filter(t => [t.talk, t.mean, t.plain].some(v => v.toLowerCase().includes(query.trim().toLowerCase())))
  const dict = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const change = () => { dict.current?.close(); setRoute(read()); window.scrollTo(0, 0) }
    addEventListener('hashchange', change)
    return () => removeEventListener('hashchange', change)
  }, [])
  const page = MENU.some(m => m[0] === route.page) || Object.hasOwn(extra,route.page) ? route.page : ''
  const title = MENU.find(m => m[0] === page)?.[1] ?? extra[page as keyof typeof extra]
  useEffect(() => {
    document.title = `${title} | 내 주식 대시보드`
    if (location.hash) document.querySelector<HTMLElement>('main')?.focus({ preventScroll: true })
  }, [title])

  const state = usePoll<State>('/api/state', 5)
  const summary = usePoll<Summary>(page === '' || page === 'overview' ? '/api/summary' : null, 10)
  const positions = usePoll<Positions>(page === 'holdings' ? '/api/positions' : null, 10)
  const model = usePoll<Model>(page === 'model' ? '/api/model' : null, 60)
  const [version, setVersion] = useState<string | null>(null)
  const card = usePoll<Scorecard>(page === 'scorecard' ? `/api/scorecard${version ? `?version=${encodeURIComponent(version)}` : ''}` : null, 60)
  const s = state.data, main = { '': summary, overview: summary, holdings: positions, model, scorecard: card }[page as string] ?? null
  const error = state.error ?? main?.error

  return <VoiceContext value={voice}>
    {s?.demo && <div className="banner">데모 · 모의 시세 및 잔고</div>}
    <a className="skip" href="#content" onClick={e => { e.preventDefault(); document.getElementById("content")?.focus() }}>본문 바로가기</a>
    <div className={mobile?'app phone':'app'}>
      {mobile ? <Dock page={page}/> :
      <nav aria-label="주 메뉴">
        <a className="brand" href="#/">내 주식</a>
        <div className="menu">{MENU.map(([to, name]) => <a key={name} href={`#/${to}`} aria-current={to === page ? 'page' : undefined}>{name}{to === '' && !!s?.todo.length && <span className="badge" aria-label={`확인할 것 ${s.todo.length}건`}>{s.todo.length}</span>}</a>)}</div>
        <button className="gloss" onClick={() => dict.current!.showModal()}>용어 사전</button>
      </nav>}
      <main id="content" tabIndex={-1}>
        <header>
          <div className="ttl">{mobile && page==='' && <img width="32" height="32" src="/mark.svg" alt=""/>}<h1>{title}</h1><span className="bar" />{s && <span className="sub">{md(s.now)} {hm(s.now)}, {s.market}</span>}</div>
          {s && (!mobile || page==='' || s.stale || s.diff!==null && s.diff!==0 || error || !s.account_at) && <Status s={s} error={state.error} />}
        </header>
          {page === 'stock' && (!mobile || route.arg || route.us) && <div className="period"><b id="p">차트 기간</b><div className="seg" role="group" aria-labelledby="p">
            {PERIODS.map(([n, name]) => <button key={n} aria-pressed={days === n} onClick={() => setDays(n)}>{name}</button>)}</div></div>}

        {error && <p className="warnbar" role="alert">{error}{(main?.data ?? s) ? '. 아래는 마지막으로 받은 자료예요.' : ''}</p>}
        {page==='more' && <More open={()=>dict.current!.showModal()}/>}
        {page==='radar' && <Radar standalone/>}
        {s && (page === '' || page==='overview') && summary.data && (mobile && page==='' ? <><Pocket data={summary.data} state={s}/><Radar background/></> : <Home data={summary.data} state={s} />)}
        {s && page === 'holdings' && positions.data && <Holdings data={positions.data} state={s} />}
        {page === 'model' && model.data && <ModelPage data={model.data} />}
        {page === 'factors' && <FactorsPage id={route.hypo} />}
        {s && page === 'signals' && <SignalsPage state={s} />}
        {page === 'scorecard' && card.data && <ScorecardPage data={card.data} pick={setVersion} />}
        {s && page === 'stock' && (mobile && !route.arg && !route.us ? <FindStock/> : <Stock symbol={route.arg} us={route.us} days={days} state={s} />)}
        {!error && (!s || (main && !main.data)) && <p className="empty">불러오는 중…</p>}
      </main>
    </div>
    <Tooltip />
    <dialog ref={dict} aria-labelledby="dt" onClick={e => { if (e.target === e.currentTarget) e.currentTarget.close() }}><div>
      <div className="head"><h2 id="dt">용어 사전</h2><button className="lk" onClick={() => dict.current!.close()}>닫기</button></div>
          <div><b id="v">용어 표시</b><div className="seg two" role="group" aria-labelledby="v">
            {([['talk', '커뮤니티'], ['plain', '기본']] as const).map(([v, name]) => <button key={v} aria-pressed={voice === v} onClick={() => setVoice(v)}>{name}</button>)}</div></div>
      <label>용어 검색 <input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="예: 평단, 매입가" /></label>
      <p role="status">{terms.length ? terms.length + '개 용어' : '일치하는 용어가 없습니다.'}</p>
      <div className="scroll"><table className="text"><thead><tr><th>말</th><th>뜻</th><th>'기본' 말투에서는</th></tr></thead>
        <tbody>{terms.map(t => <tr key={t.id}><th>{t.talk}</th><td>{t.mean}</td><td>{t.plain}</td></tr>)}</tbody></table></div>
      <p className="note">{DICT.plain_only.map(t => t.replace(/ \(.*\)/, '')).join(', ')}에서는 기본 용어만 표시합니다.</p>
    </div></dialog>
  </VoiceContext>
}

/** 지금 보는 숫자를 믿어도 되는지. 연결이 끊기면 초록 표시를 없앤다 */
function Status({ s, error }: { s: State; error: string | null }) {
  const bad = error ? '연결 끊김' : s.stale ? '잔고 멈춤' : s.diff ? '잔고 확인' : !s.account_at ? '잔고 없음' : null
  const age = s.account_age === null ? null : s.session && s.account_age < 3600 ? s.account_age < 60 ? `${s.account_age}초 전` : `${Math.floor(s.account_age / 60)}분 전` : `${md(s.account_at!)} ${hm(s.account_at!)}`
  return <div className="st"><strong className={bad ? 'bad' : ''}><i className={bad ? 'dot off' : 'dot'} />{bad ?? '잔고'}</strong>
    {age && <span>{age}</span>}{s.diff !== null && s.diff !== 0 && <span>합계 차이 {won(s.diff)}원</span>}<span className="tag">조회 전용</span></div>
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
