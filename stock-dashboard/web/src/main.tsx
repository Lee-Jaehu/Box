import { StrictMode, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { usePoll, type Model, type Positions, type Scorecard, type State, type Summary } from './api'
import { BriefPage } from './Brief'
import { FactorsPage } from './Factors'
import { hm, md, won } from './format'
import { Holdings } from './Holdings'
import { Home } from './Home'
import { ModelPage } from './Model'
import { ScorecardPage } from './Scorecard'
import { useSaved } from './saved'
import { SignalsPage } from './Signals'
import { SourcesPage } from './Sources'
import { PERIODS, Stock } from './Stock'
import './style.css'
import { DICT, VoiceContext, type Voice } from './terms'
import { Tooltip } from './ui'

const MENU = [['', '종합 현황'], ['signals', '5거래일 예측'], ['holdings', '보유 종목'], ['stock', '종목·트렌드'], ['factors', '영향 요소'], ['model', '예측 모델'], ['scorecard', '성적표']] as const
const HIDDEN = [['sources', '데이터 상태'], ['brief', '아침 요약']] as const   // 메뉴에는 없다. 오른쪽 위 상태와 종합 현황의 카드에서 연다

// 국내는 #/stock/005930, 미국은 #/stock/us/AAPL. 종목 이름의 빗금은 %2F로 적는다
const read = () => {
  const [page = '', arg = '', sub = ''] = location.hash.replace(/^#\/?/, '').split('/')
  let hypo = null
  try { hypo = page === 'factors' && arg ? decodeURIComponent(arg).slice(0, 80) : null } catch { /* 잘린 주소 */ }
  return { page, hypo, arg: /^[0-9A-Z]{6}$/.test(arg) ? arg : null, us: arg === 'us' && /^(?:[0-9A-Z.-]|%2F){1,16}$/.test(sub) ? decodeURIComponent(sub) : null }
}

function App() {
  const [route, setRoute] = useState(read)
  const [voice, setVoice] = useSaved<Voice>('voice', 'plain', ['talk', 'plain'])
  const [days, setDays] = useSaved<number>('days', 60, PERIODS.map(p => p[0]))
  const [query, setQuery] = useState('')
  const terms = DICT.terms.filter(t => [t.talk, t.mean, t.plain].some(v => v.toLowerCase().includes(query.trim().toLowerCase())))
  const dict = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const change = () => { setRoute(read()); window.scrollTo(0, 0) }
    addEventListener('hashchange', change)
    return () => removeEventListener('hashchange', change)
  }, [])
  const page = [...MENU, ...HIDDEN].some(m => m[0] === route.page) ? route.page : ''
  const title = [...MENU, ...HIDDEN].find(m => m[0] === page)![1]
  useEffect(() => {
    document.title = `${title} | 내 주식 대시보드`
    document.querySelector('nav [aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [title])

  const state = usePoll<State>('/api/state', 5)
  const summary = usePoll<Summary>(page === '' ? '/api/summary' : null, 10)
  const positions = usePoll<Positions>(page === 'holdings' ? '/api/positions' : null, 10)
  const model = usePoll<Model>(page === 'model' ? '/api/model' : null, 60)
  const [version, setVersion] = useState<string | null>(null)
  const card = usePoll<Scorecard>(page === 'scorecard' ? `/api/scorecard${version ? `?version=${encodeURIComponent(version)}` : ''}` : null, 60)
  const s = state.data, main = { '': summary, holdings: positions, model, scorecard: card }[page as string] ?? null
  const error = state.error ?? main?.error

  return <VoiceContext value={voice}>
    {s?.demo && <div className="banner">예시 자료예요. 종목, 가격, 잔고, 모델 성적은 모두 가짜예요.</div>}
    <div className="app">
      <nav aria-label="주 메뉴">
        <div className="brand">내 주식 대시보드</div>
        <div className="menu">{MENU.map(([to, name]) => <a key={name} href={`#/${to}`} aria-current={to === page ? 'page' : undefined}>{name}{to === '' && !!s?.todo.length && <span className="badge" aria-label={`확인할 것 ${s.todo.length}건`}>{s.todo.length}</span>}</a>)}</div>
        <div className="ctl">
          <div><b id="v">말투</b><div className="seg two" role="group" aria-labelledby="v">
            {([['talk', '커뮤니티'], ['plain', '기본']] as const).map(([v, name]) => <button key={v} aria-pressed={voice === v} onClick={() => setVoice(v)}>{name}</button>)}</div></div>
          {page === 'stock' && <div><b id="p">조회 기간</b><div className="seg" role="group" aria-labelledby="p">
            {PERIODS.map(([n, name]) => <button key={n} aria-pressed={days === n} onClick={() => setDays(n)}>{name}</button>)}</div></div>}
          <button className="lk" onClick={() => dict.current!.showModal()}>용어 사전</button>
        </div>
        <ul className="legend" aria-label="표시 뜻">
          <li><i className="up">▲</i>상승, 이익</li><li><i className="down">▼</i>하락, 손실</li>{page !== 'brief' && <li><i className="dot" />{page === 'model' || page === 'factors' ? '기준 통과' : page === 'sources' ? '제때 받음' : '정상, 코스피를 이긴 주'}</li>}{page === 'model' && <li><i className="ref" />기준값</li>}
        </ul>
      </nav>
      <main>
        <header>
          <div className="ttl"><h1>{title}</h1><span className="bar" />{s && <span className="sub">{md(s.now)} {hm(s.now)}, {s.market}</span>}</div>
          {s && <Status s={s} error={state.error} />}
        </header>
        {error && <p className="warnbar" role="alert">{error}{(main?.data ?? s) ? '. 아래는 마지막으로 받은 자료예요.' : ''}</p>}
        {s && page === '' && summary.data && <Home data={summary.data} state={s} />}
        {s && page === 'holdings' && positions.data && <Holdings data={positions.data} state={s} />}
        {page === 'model' && model.data && <ModelPage data={model.data} />}
        {page === 'sources' && <SourcesPage />}
        {page === 'brief' && <BriefPage />}
        {page === 'factors' && <FactorsPage id={route.hypo} />}
        {s && page === 'signals' && <SignalsPage state={s} />}
        {page === 'scorecard' && card.data && <ScorecardPage data={card.data} pick={setVersion} />}
        {s && page === 'stock' && <Stock symbol={route.arg} us={route.us} days={days} state={s} />}
        {!error && (!s || (main && !main.data)) && <p className="empty">불러오는 중이에요.</p>}
      </main>
    </div>
    <Tooltip />
    <dialog ref={dict} aria-labelledby="dt" onClick={e => { if (e.target === e.currentTarget) e.currentTarget.close() }}><div>
      <div className="head"><h2 id="dt">용어 사전</h2><button className="lk" onClick={() => dict.current!.close()}>닫기</button></div>
      <div className="search"><label htmlFor="q">용어 찾기</label><input id="q" type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="예: 평단, 매입가" /></div>
      <p className="note" role="status">{terms.length ? `${terms.length}개` : '찾는 말이 없어요. 다른 말로 찾아보세요.'}</p>
      {terms.length > 0 && <div className="scroll"><table className="text"><thead><tr><th>말</th><th>뜻</th><th>'기본' 말투에서는</th></tr></thead>
        <tbody>{terms.map(t => <tr key={t.id}><th>{t.talk}</th><td>{t.mean}</td><td>{t.plain}</td></tr>)}</tbody></table></div>}
      <p className="note">{DICT.plain_only.map(t => t.replace(/ \(.*\)/, '')).join(', ')}에서는 말투와 상관없이 기본 말만 써요.</p>
    </div></dialog>
  </VoiceContext>
}

/** 지금 보는 숫자를 믿어도 되는지. 잔고와 종가는 따로 멈출 수 있어 따로 보인다. 연결이 끊기면 초록 표시를 없앤다 */
function Status({ s, error }: { s: State; error: string | null }) {
  const age = s.account_age === null ? null : s.session && s.account_age < 3600 ? s.account_age < 60 ? `${s.account_age}초 전` : `${Math.floor(s.account_age / 60)}분 전` : `${md(s.account_at!)} ${hm(s.account_at!)}`
  const parts: [string, boolean, string | null][] = error ? [['연결 끊김', false, null]] : [
    [s.stale ? '잔고 멈춤' : s.diff ? '잔고 확인' : !s.account_at ? '잔고 없음' : '잔고 정상', !s.stale && !s.diff && !!s.account_at, s.diff ? `합계 차이 ${won(s.diff)}원` : age],
    [!s.prices.day ? '종가 없음' : s.prices.late === false ? '종가 정상' : '종가 밀림', s.prices.late === false, s.prices.day && `${md(s.prices.day)}까지`]]
  return <div className="st"><a href="#/sources" title="데이터 상태 보기">{parts.map(([name, ok, when]) =>
    <span key={name}><strong className={ok ? '' : 'bad'}><i className={ok ? 'dot' : 'dot off'} />{name}</strong>{when}</span>)}</a><span className="tag">조회 전용</span></div>
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
