import { useEffect, useId, useState, type ReactNode } from 'react'
import { get, usePoll, type Found, type Market, type State, type StockChart, type UsChart } from './api'
import { LineChart, PriceChart, PriceLegend } from './charts'
import { eok, hm, josa, md, mdk, pct, signed, tone, USD, usd, won, WON, type Money } from './format'
import { Past, Reasons } from './forecast'
import { Mood } from './Home'
import { StockFactors } from './StockFactors'
import { Term } from './terms'
import { Card, Kpi, Table, Tag } from './ui'
import { kind, shares, usLink } from './Us'

export const PERIODS = [[20, '1개월'], [60, '3개월'], [250, '1년']] as const

export function Stock({ symbol, us, days, state }: { symbol: string | null; us: string | null; days: number; state: State }) {
  const first = usePoll<Found[]>(symbol || us ? null : '/api/symbols', 60)
  const pick = us ? { symbol: us, us: true } : symbol ? { symbol, us: false } : first.data?.[0]
  if (pick?.us) return <UsStock key={pick.symbol} symbol={pick.symbol} days={days} />
  return <>{first.error && <p role="alert">{first.error}</p>}<Domestic code={pick?.symbol ?? null} none={!pick && !!first.data} days={days} state={state} /></>
}

function Domestic({ code, none, days, state }: { code: string | null; none: boolean; days: number; state: State }) {
  const chart = usePoll<StockChart>(code && `/api/symbols/${code}/chart?days=${days}`, 10)
  const market = usePoll<Market>(`/api/market?days=${days}`, 300)
  const c = chart.data
  return <>
    <div className="pick"><Search name={c?.name ?? ''} /></div>
    <Pins chart={c} us={false} />
    {none && <section className="card"><p className="empty">위에서 종목을 찾아 주세요.</p></section>}
    {chart.error && !c && <section className="card"><p className="empty">{chart.error}</p></section>}
    {chart.error && c && <p className="warnbar" role="alert">{chart.error}. 아래는 마지막으로 받은 자료예요.</p>}
    {c && <Detail c={c} days={days} state={state} />}
    <div className="g2">
      {market.error && <p role="alert" className="warnbar">시장 자료 갱신 실패. {market.error}</p>}
      {market.data && <MarketCard m={market.data} />}
      {c && <Events c={c} days={days} />}
    </div>
    {c?.forecast.status === 'NONE' && <p className="note">예측 범위, 지난 예측과 실제, 예측한 이유는 예측 모델이 검증을 통과하면 여기에 나와요.</p>}
  </>
}

function Detail({ c, days, state }: { c: StockChart; days: number; state: State }) {
  const p = c.price, diff20 = c.ret20 !== null && c.kospi20 !== null ? c.ret20 - c.kospi20 : null
  const today = p?.day === state.now.slice(0, 10)
  const f = c.forecast, end = f.path.at(-1), ok = f.status === 'OK'
  const place = c.range52 && p ? (p.price - c.range52.low) / (c.range52.high - c.range52.low || 1) * 100 : null
  return <>
    <section className="card"><div className="kpi">
      <Kpi label={p ? (today && c.quote_at ? `최근 시세, ${hm(c.quote_at)}` : `${mdk(p.day)} 종가`) : '가격'} value={p ? `${won(p.price)}원` : '−'}>
        {p && <Tag kind={p.diff > 0 ? 'r' : p.diff < 0 ? 'b' : ''}>{p.diff > 0 ? '▲ ' : p.diff < 0 ? '▼ ' : ''}{won(Math.abs(p.diff))}원 ({pct(p.change)})</Tag>}</Kpi>
      <Kpi label="최근 20거래일" value={c.ret20 === null ? '−' : pct(c.ret20, 1)} tone={tone(c.ret20)}>
        <Tag>{diff20 === null ? '견줄 코스피 자료가 없어요' : `코스피보다 ${pct(diff20, 1).replace('%', '%p')}`}</Tag></Kpi>
      {ok && <>
        <Kpi label={end?.d ? `${mdk(end.d)} 종가 예측 범위` : '5거래일째 예측 범위'} value={end ? `${won(end.q10)}~${won(end.q90)}원` : '−'}><Tag>{f.range_kind === 'SIMPLE' ? '과거 변동폭으로 그린 범위' : '모델이 예상한 가운데 80% 범위 · 실제 결과는 벗어날 수 있어요'}</Tag></Kpi>
        <Kpi label="비용을 넘길 확률" value={`${(f.prob! * 100).toFixed(1)}%`}><Tag>평소 {(f.base! * 100).toFixed(1)}%, {f.total!.toLocaleString('ko-KR')}종목 중 {f.rank!.toLocaleString('ko-KR')}번째</Tag></Kpi>
      </>}
      {!ok && <><Kpi label={c.range52 && c.range52.days >= 240 ? '1년 가격 범위' : `${c.range52?.days ?? 0}거래일 가격 범위`} value={c.range52 ? `${won(c.range52.low)}~${won(c.range52.high)}원` : '−'}>
        {place !== null && <Place at={place} />}</Kpi>
      <Kpi label="하루 평균 거래대금" value={c.value20 === null ? '−' : eok(c.value20)}><Tag>최근 20거래일</Tag></Kpi></>}
    </div>
      {f.status === 'MISSING' && <p className="note">오늘 예측이 없어요. 마지막 예측은 {mdk(f.date!)}이에요.</p>}
      {f.status === 'OUT' && <p className="note">예측 범위가 없는 종목이에요: {f.why}</p>}
      {ok && <p className="note">{c.range52 && `${c.range52.days >= 240 ? '1년' : `${c.range52.days}거래일`} 가격 범위 ${won(c.range52.low)}~${won(c.range52.high)}원. `}{c.value20 !== null && `하루 평균 거래대금 ${eok(c.value20)} (최근 20거래일).`}</p>}
    </section>

    <Trend c={c} days={days} today={today} money={WON}>액면분할과 증자가 있으면 앞의 가격을 지금 기준으로 맞춰서 그려요. 그래서 그때 보던 가격과 다를 수 있어요.</Trend>
    {f.status !== 'NONE' && <div className="g2"><Past f={f} />{ok && <Reasons f={f} />}</div>}
    <StockFactors symbol={c.symbol} />
  </>
}

/** 일봉 차트와 용어. 국내와 미국이 함께 쓴다 */
function Trend({ c, days, today, money, avg, empty = '이 종목의 일봉이 없어요.', children }:
  { c: StockChart; days: number; today: boolean; money: Money; avg?: number | null; empty?: string; children: ReactNode }) {
  const [showMA, setMA] = useState(() => {
    try { return localStorage.getItem('stockdash.ma') !== 'off' } catch { return true }
  })
  const display = showMA ? c : { ...c, crosses: [], bars: c.bars.map(b => ({ ...b, ma20: null, ma60: null })) }
  const f = c.forecast, p = c.price, has = (id: string) => c.labels.includes(id)
  return (
    <Card title="가격 추세" sub={`최근 ${PERIODS.find(([n]) => n === days)?.[1]}`}>
      <div className="chips">
        {(has('up') || has('down')) && <Tag kind={has('up') ? 'r' : 'b'}><Term id={has('up') ? 'up' : 'down'} /></Tag>}
        {has('dip') && <Tag><Term id="dip" /></Tag>}
        {has('surge') && <Tag kind="r">{today ? '오늘' : mdk(p!.day)} <Term id="surge" /></Tag>}
        {has('plunge') && <Tag kind="b">{today ? '오늘' : mdk(p!.day)} <Term id="plunge" /></Tag>}
        {c.bursts20 > 0 && <Tag>최근 20일에 <Term id="vol" /> {c.bursts20}번</Tag>}
        {c.limits.map(l => <span className="tag warn" key={l}>{l}</span>)}
        {c.bars.length > 1 && <span className="sub">{c.ma20 === null ? '20거래일이 모이면 평균을 보여드려요' : `20일 평균 ${money.full(c.ma20)}${c.ma60 === null ? '' : `, 60일 평균 ${money.full(c.ma60)}`}. ${mdk(c.as_of!)} 종가 기준이에요`}</span>}
      </div>
      {c.bars.length > 1 ? <>
        <label><input type="checkbox" checked={showMA} onChange={e => {
          setMA(e.target.checked)
          try { localStorage.setItem('stockdash.ma', e.target.checked ? 'on' : 'off') } catch { /* 현재 화면만 */ }
        }} /> 20일·60일 이동평균선 표시</label>
        <PriceLegend showMA={showMA} f={f} bars={c.bars} avg={avg} money={money} />
        <PriceChart data={display} avg={avg} money={money} />
        <p className="note">{children}</p>
        <Table title="최근 20일 숫자로 보기" head={['날짜', '시가', '고가', '저가', '종가', '거래량']} rows={c.bars.slice(-20).reverse().map(b =>
          [md(b.d) + (b.live ? ' 지금' : ''), ...[b.o, b.h, b.l].map(v => v === null ? '−' : money.axis(v)), money.axis(b.c), won(b.v)])} />
      </> : <p className="empty">{empty}</p>}
    </Card>
  )
}

/** 보유한 미국 주식. 가격은 달러, 날짜는 뉴욕 */
function UsStock({ symbol, days }: { symbol: string; days: number }) {
  const { data: c, error } = usePoll<UsChart>(`/api/us/chart?symbol=${encodeURIComponent(symbol)}&days=${days}`, 60)
  const p = c?.price, own = c?.own, r = c?.range52
  return <>
    <div className="pick"><Search name={c?.name ?? ''} /></div>
    <Pins chart={c} us />
    {error && !c && <section className="card"><p className="empty">{error}</p></section>}
    {error && c && <p className="warnbar" role="alert">{error}. 아래는 마지막으로 받은 자료예요.</p>}
    {c && c.at && (c.late || !own) && <p className="warnbar" role="status">{own ? '일봉을 새로 받지 못하고 있어요' : '지금은 보유하지 않아 새로 받지 않아요'}. 아래는 {mdk(c.at)} {hm(c.at)}에 받은 자료예요.</p>}
    {c && <>
      <section className="card"><div className="kpi">
        <Kpi label={!p ? '가격' : c.quote_at ? `${mdk(c.quote_at)} ${hm(c.quote_at)} 가격` : `뉴욕 ${mdk(p.day)} 종가`} value={p ? usd(p.price) : '−'}>
          {p && <Tag kind={kind(p.diff)}>{p.diff > 0 ? '▲ ' : p.diff < 0 ? '▼ ' : ''}{usd(Math.abs(p.diff))} ({pct(p.change)})</Tag>}</Kpi>
        <Kpi label="내 손익, 환율까지 계산" value={!own || own.pnl_krw === null ? '−' : `${signed(own.pnl_krw)}원`} tone={tone(own?.pnl_krw)}>
          {!own ? <Tag>보유하지 않아요</Tag> : own.pct_krw !== null ? <Tag kind={kind(own.pct_krw)}>{pct(own.pct_krw)}</Tag> : <Tag>원화로 산 금액을 받지 못했어요</Tag>}</Kpi>
        <Kpi label="최근 20거래일" value={c.ret20 === null ? '−' : pct(c.ret20, 1)} tone={tone(c.ret20)}><Tag>달러 기준</Tag></Kpi>
        <Kpi label={`${!r ? '' : r.days >= 240 ? '1년 ' : `${r.days}거래일 `}가격 범위`} value={r ? `${usd(r.low)}~${usd(r.high)}` : '−'}>
          {r && p && <Place at={(p.price - r.low) / (r.high - r.low || 1) * 100} />}</Kpi>
      </div>
        {own && <p className="note">{shares(own.qty)}를 <Term id="avg" /> {usd(own.avg)}에 샀어요.{own.pct !== null && ` 환율을 빼고 달러로만 보면 ${pct(own.pct)}예요.`}{p && ` 지금 1주는 약 ${won(p.price * own.rate)}원이에요.`}</p>}
      </section>
      <Trend c={c} days={days} today={false} money={USD} avg={own?.avg} empty="아직 일봉을 받지 못했어요. 국내 장이 닫혀 있을 때 10분마다 받아요.">
        날짜는 뉴욕 기준이에요. 액면분할이 있으면 앞의 가격을 지금 기준으로 맞춰서 그려요. 미국 주식은 예측하지 않아요.</Trend>
    </>}
  </>
}

const Place = ({ at }: { at: number }) =>
  <span className="range" role="img" aria-label={`범위의 ${Math.round(at)}% 자리`}><i style={{ left: `${Math.max(0, Math.min(100, at))}%` }} /></span>

function MarketCard({ m }: { m: Market }) {
  const days = m.rows.map(r => r.d)
  return <Card title={<><Term id="kook" /> 추세</>} sub="코스피 vs 20일 평균" right={<Mood m={m} />}>
    {m.rows.length > 1 ? <>
      <LineChart days={days} height={170} label="코스피와 20일 평균" format={v => won(v)} series={[
        { name: '코스피', color: '#2C2C3A', values: m.rows.map(r => r.c), bold: true }, { name: '20일 평균', color: '#8E8FA6', values: m.rows.map(r => r.ma20) }]} />
      <h3>20일 평균 위에 있는 종목 {m.above !== null && <b>{m.above}%</b>} <span className="sub">절반보다 많으면 넓게 오르는 시장</span></h3>
      {m.rows.some(r => r.above !== null) ? <LineChart days={days} height={120} range={[0, 100]} label="20일 평균 위에 있는 종목의 비율" format={v => `${v}%`}
        refLine={{ v: 50, name: '절반' }} series={[{ name: '', color: '#5546D6', values: m.rows.map(r => r.above), bold: true }]} />
        : <p className="empty">저녁 자료를 받으면 보여드려요.</p>}
    </> : <p className="empty">지수 자료가 아직 없어요.</p>}
  </Card>
}

function Events({ c, days }: { c: StockChart; days: number }) {
  const [all, setAll] = useState(false)
  const list = all ? c.events : c.events.slice(0, 7)
  return <Card title="종목 이벤트" sub={`최근 ${days}거래일`}>
    {list.length ? <dl className="ev">{list.map((e, i) => <div key={i}><dt>{md(e.d)}</dt><dd>{e.text} ({e.kind})</dd>
      <dd>{e.url && <a href={e.url} target="_blank" rel="noreferrer">원문</a>}</dd></div>)}</dl>
      : <p className="empty">이 기간에 공시, 권리 변동, 거래 제한이 없어요.</p>}
    {c.events.length > 7 && <button className="lk" onClick={() => setAll(!all)}>{all ? '접기' : `${c.events.length - 7}건 더 보기`}</button>}
    <p className="note">임원과 대주주의 지분 보고는 너무 잦아서 뺐어요.</p>
  </Card>
}

/** 이름, 코드, 줄임말(삼전)로 종목 찾기 */
function Search({ name }: { name: string }) {
  const id = useId()
  const [text, setText] = useState(''), [open, setOpen] = useState(false), [found, setFound] = useState<Found[]>([]), [at, setAt] = useState(0)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!open) return
    const stop = new AbortController()
    const t = window.setTimeout(() => {
      get<Found[]>(`/api/symbols?q=${encodeURIComponent(text)}`, stop.signal)
        .then(r => { setFound(r); setAt(0); setFailed(false) })
        .catch(() => { if (!stop.signal.aborted) { setFound([]); setFailed(true) } })
    }, 150)
    return () => { stop.abort(); window.clearTimeout(t) }
  }, [text, open])
  const go = (f: Found | undefined) => { if (f) { location.hash = f.us ? usLink(f.symbol) : `#/stock/${f.symbol}`; setFound([]); setText(''); setOpen(false); (document.activeElement as HTMLElement | null)?.blur() } }
  return <div className="search">
    <label htmlFor={id}>종목 찾기</label>
    <input id={id} role="combobox" aria-expanded={open} aria-controls={`${id}l`} aria-activedescendant={open && found[at] ? `${id}${at}` : undefined}
      autoComplete="off" value={text} placeholder={name ? `${name} 보는 중` : '이름, 코드, 줄임말'} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
      onChange={e => { setFound([]); setFailed(false); setAt(0); setText(e.target.value); setOpen(true) }} onKeyDown={e => {
        if (e.nativeEvent.isComposing) return
        if (e.key === 'ArrowDown') { e.preventDefault(); setAt(Math.max(0, Math.min(found.length - 1, at + 1))) }
        else if (e.key === 'ArrowUp') { e.preventDefault(); setAt(Math.max(0, at - 1)) }
        else if (e.key === 'Enter') go(found[at])
        else if (e.key === 'Escape') setOpen(false)
      }} />
    {open && <ul id={`${id}l`} role="listbox">
      {found.map((f, i) => <li key={`${f.us}${f.symbol}`} id={`${id}${i}`} role="option" aria-selected={i === at} onPointerDown={e => { e.preventDefault(); go(f) }}>
        <span>{f.name}</span><small>{f.held ? '보유, ' : ''}{f.us ? '미국 ' : ''}{f.symbol}</small></li>)}
      {!found.length && <li className="none">{failed ? '종목을 찾지 못했어요. 서버를 확인해 주세요' : text ? `'${text}'${josa(text, '과', '와')} 맞는 종목이 없어요` : '이름을 적어 주세요. 삼전, 하닉 같은 줄임말도 돼요'}</li>}
    </ul>}
  </div>
}

type Pin = { name: string; symbol: string; us: boolean }
const pinKey = 'stockdash.pins.1'
const href = (p: Pin) => p.us ? usLink(p.symbol) : '#/stock/' + p.symbol

function readPins(): Pin[] {
  try {
    const rows = JSON.parse(localStorage.getItem(pinKey) ?? '[]')
    return Array.isArray(rows) ? rows.filter(p => typeof p?.us === 'boolean' &&
      typeof p.name === 'string' && typeof p.symbol === 'string' &&
      (p.us ? /^[A-Z0-9./-]{1,16}$/ : /^[A-Z0-9]{6}$/).test(p.symbol)) : []
  } catch { return [] }
}

function Pins({ chart, us }: { chart: StockChart | null; us: boolean }) {
  const [pins, setPins] = useState(readPins)
  const [failed, setFailed] = useState(false)
  const current = chart && { name: chart.name, symbol: chart.symbol, us }
  const active = current && pins.some(p => href(p) === href(current))
  function save(rows: Pin[]) {
    try {
      localStorage.setItem(pinKey, JSON.stringify(rows))
      setPins(rows)
      setFailed(false)
    } catch { setFailed(true) }
  }
  return <section className="card" aria-label="관심종목">
    <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
      <b>관심종목</b>
      {current && <button className="lk" aria-pressed={!!active}
        onClick={() => save(active ? pins.filter(p => href(p) !== href(current)) : [current, ...pins])}>
        {active ? '★' : '☆'} {current.name} {active ? '해제' : '추가'}</button>}
      <small>이 브라우저에만 저장</small>
    </div>
    {failed && <p role="alert">저장하지 못했습니다. 브라우저 저장 설정을 확인하세요.</p>}
    {!!pins.length && <div style={{ display: 'flex', gap: 16, overflowX: 'auto' }}>
      {pins.map((p, i) => <span key={href(p)} style={{ whiteSpace: 'nowrap', lineHeight: '44px' }}>
        <a href={href(p)} aria-current={current && href(p) === href(current) ? 'page' : undefined}>
          {p.name} ({p.us ? '미국' : '국내'} {p.symbol})</a>
        {i > 0 && <button className="lk" aria-label={p.name + ' 맨 앞으로'} onClick={() =>
          save([p, ...pins.filter(x => x !== p)])}> ↑ </button>}
        <button className="lk" aria-label={p.name + ' 삭제'} onClick={() =>
          save(pins.filter(x => x !== p))}> 삭제</button>
      </span>)}
    </div>}
  </section>
}
