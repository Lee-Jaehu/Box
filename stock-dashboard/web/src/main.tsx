import { StrictMode, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { usePoll, type Model, type Positions, type Scorecard, type State, type Summary } from './api'
import { BriefPage } from './Brief'
import { FactorsPage } from './Factors'
import { hm, md, won } from './format'
import { Holdings } from './Holdings'
import { Home } from './Home'
import { AnalysisPage } from './Live'
import { ModelPage } from './Model'
import { ScorecardPage } from './Scorecard'
import { useSaved } from './saved'
import { SignalsPage } from './Signals'
import { SourcesPage } from './Sources'
import { PERIODS, Stock } from './Stock'
import './style.css'
import { DICT, VoiceContext, type Voice } from './terms'
import { Card, Tooltip } from './ui'

// 여섯 묶음 가운데 '시장'은 따로 볼 화면이 생길 때 넣는다. 빈 묶음은 만들지 않는다 (docs/06 6절)
const GROUPS = [
  { name: '홈', pages: [['', '종합 현황']] }, { name: '내 자산', pages: [['holdings', '보유 종목']] }, { name: '종목', pages: [['stock', '종목·트렌드']] },
  { name: '분석', pages: [['analysis', '종목 분석'], ['signals', '5거래일 예측']] },
  { name: '검증', pages: [['scorecard', '성적표'], ['model', '예측 모델'], ['factors', '영향 요소'], ['sources', '데이터 상태']] }]
const HIDDEN = [['brief', '아침 요약'], ['more', '더보기']]   // 메뉴에는 없다. 아침 요약은 종합 현황의 카드에서, 더보기는 휴대폰 아래 줄에서 연다
const PAGES = [...GROUPS.flatMap(g => g.pages), ...HIDDEN]
const TABS = GROUPS.slice(0, 4)      // 휴대폰 아래 줄. 나머지는 더보기에 있다

const ABOUT: Record<string, string> = { scorecard: '저장한 예측이 실제와 얼마나 맞았는지', model: '모델이 어떤 시험을 지났는지', factors: '무엇이 주가와 함께 움직이는지', sources: '자료를 제때 받고 있는지' }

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
  const page = PAGES.some(m => m[0] === route.page) ? route.page : ''
  const title = PAGES.find(m => m[0] === page)![1]!
  const group = GROUPS.find(g => g.pages.some(p => p[0] === page || (page === 'brief' && p[0] === '')))
  useEffect(() => { document.title = `${title} | 내 주식 대시보드` }, [title])

  const state = usePoll<State>('/api/state', 5)
  const summary = usePoll<Summary>(page === '' ? '/api/summary' : null, 10)
  const positions = usePoll<Positions>(page === 'holdings' ? '/api/positions' : null, 10)
  const model = usePoll<Model>(page === 'model' ? '/api/model' : null, 60)
  const [version, setVersion] = useState<string | null>(null)
  const card = usePoll<Scorecard>(page === 'scorecard' ? `/api/scorecard${version ? `?version=${encodeURIComponent(version)}` : ''}` : null, 60)
  const s = state.data, main = { '': summary, holdings: positions, model, scorecard: card }[page as string] ?? null
  const error = state.error ?? main?.error

  const todo = !!s?.todo.length && <span className="badge" aria-label={`확인할 것 ${s.todo.length}건`}>{s.todo.length}</span>
  const talk = <div className="talk"><b id={page === 'more' ? 'vm' : 'v'}>말투</b><div className="seg two" role="group" aria-labelledby={page === 'more' ? 'vm' : 'v'}>
    {([['talk', '커뮤니티'], ['plain', '기본']] as const).map(([v, name]) => <button key={v} aria-pressed={voice === v} onClick={() => setVoice(v)}>{name}</button>)}</div></div>
  const words = <button className="lk" onClick={() => dict.current!.showModal()}>용어 사전</button>

  return <VoiceContext value={voice}>
    {s?.demo && <div className="banner">예시 자료예요. 종목, 가격, 잔고, 모델 성적은 모두 가짜예요.</div>}
    <div className="app">
      <nav className="side" aria-label="주 메뉴">
        <div className="brand">내 주식 대시보드</div>
        <div className="menu">{GROUPS.map(g => <section key={g.name} aria-label={g.name}><b>{g.name}</b>{g.pages.map(([to, name]) => <a key={to} href={`#/${to}`} aria-current={to === page ? 'page' : undefined}>{name}{to === '' && todo}</a>)}</section>)}</div>
        <div className="ctl">{talk}
          {page === 'stock' && <div className="period"><b id="p">조회 기간</b><div className="seg" role="group" aria-labelledby="p">
            {PERIODS.map(([n, name]) => <button key={n} aria-pressed={days === n} onClick={() => setDays(n)}>{name}</button>)}</div></div>}
          {words}
        </div>
        <ul className="legend" aria-label="표시 뜻">
          <li><i className="up">▲</i>상승, 이익</li><li><i className="down">▼</i>하락, 손실</li>{page !== 'brief' && page !== 'analysis' && page !== 'more' && <li><i className="dot" />{page === 'model' || page === 'factors' ? '기준 통과' : page === 'sources' ? '제때 받음' : '정상, 코스피를 이긴 주'}</li>}{page === 'model' && <li><i className="ref" />기준값</li>}
        </ul>
      </nav>
      <main>
        <header>
          <div className="ttl"><h1>{title}</h1><span className="bar" />{s && <span className="sub">{md(s.now)} {hm(s.now)}, {s.market}</span>}</div>
          {s && <Status s={s} error={state.error} />}
        </header>
        {group && group.pages.length > 1 && <nav className="sibs" aria-label={`${group.name} 화면`}>{group.pages.map(([to, name]) => <a key={to} href={`#/${to}`} aria-current={to === page ? 'page' : undefined}>{name}</a>)}</nav>}
        {error && <p className="warnbar" role="alert">{error}{(main?.data ?? s) ? '. 아래는 마지막으로 받은 자료예요.' : ''}</p>}
        {s && page === '' && summary.data && <Home data={summary.data} state={s} />}
        {s && page === 'holdings' && positions.data && <Holdings data={positions.data} state={s} />}
        {page === 'model' && model.data && <ModelPage data={model.data} />}
        {page === 'sources' && <SourcesPage />}
        {page === 'brief' && <BriefPage />}
        {page === 'analysis' && <AnalysisPage symbol={route.arg} />}
        {page === 'more' && <><Card title="검증" sub="예측과 자료를 믿어도 되는지"><ul className="todo links">{GROUPS[4]!.pages.map(([to, name]) => <li key={to}><a href={`#/${to}`}>{name}</a><span>{ABOUT[to!]}</span></li>)}</ul></Card>
          <Card title="설정"><div className="set">{talk}{words}</div></Card></>}
        {page === 'factors' && <FactorsPage id={route.hypo} />}
        {s && page === 'signals' && <SignalsPage state={s} />}
        {page === 'scorecard' && card.data && <ScorecardPage data={card.data} pick={setVersion} />}
        {s && page === 'stock' && <Stock symbol={route.arg} us={route.us} days={days} state={s} />}
        {!error && (!s || (main && !main.data)) && <p className="empty">불러오는 중이에요.</p>}
      </main>
    </div>
    <nav className="tabs" aria-label="주 메뉴">{TABS.map(g => <a key={g.name} href={`#/${g.pages[0]![0]}`} aria-current={g === group ? 'page' : undefined}>{g.name}{g.name === '홈' && todo}</a>)}
      <a href="#/more" aria-current={page === 'more' || (group && !TABS.includes(group)) ? 'page' : undefined}>더보기</a></nav>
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
