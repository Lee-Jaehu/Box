import { useState, type ReactNode } from 'react'
import { useKept, usePoll, type Found, type Market, type State, type StockChart, type UsChart } from './api'
import { AXIS, INK, LineChart, ME, PriceChart, PriceLegend } from './charts'
import { eok, hm, md, mdk, amt, pct, pp, signed, tone, USD, usd, won, WON, type Money } from './format'
import { Past, Reasons } from './forecast'
import { Mood } from './Home'
import { WhyCard } from './Live'
import { StockHead } from './Pins'
import { useSaved } from './saved'
import { StockFactors } from './StockFactors'
import { Term } from './terms'
import { Mono } from './Phone'
import { Basis, Card, Delta, Fail, Fold, Help, Icon, Kpi, Seg, Table, Tag, usePhone, Wait } from './ui'
import { shares, usLink } from './Us'

export const PERIODS = [[20, '1개월'], [60, '3개월'], [250, '1년']] as const
type Span = { days: number; setDays: (v: number) => void }

export function Stock({ symbol, us, state, ...span }: { symbol: string | null; us: string | null; state: State } & Span) {
  const first = usePoll<Found[]>(symbol || us ? null : '/api/symbols', 60), phone = usePhone()
  if (phone && !symbol && !us) return <><StockHead stock={null} view="stock" />{first.data ? <Owned rows={first.data} /> : <Wait got={first} what="종목 목록" />}</>
  const pick = us ? { symbol: us, us: true } : symbol ? { symbol, us: false } : first.data?.[0]
  if (pick?.us) return <UsStock key={pick.symbol} symbol={pick.symbol} {...span} />
  if (!pick) return <><StockHead stock={null} view="stock" />{first.data ? <p className="empty">종목명 또는 코드를 검색하세요.</p> : <Wait got={first} what="종목 목록" />}</>
  return <Domestic key={pick.symbol} code={pick.symbol} state={state} {...span} />
}

/** 휴대폰의 찾기 화면. 검색과 관심종목 아래에 보유 종목을 둔다 */
const Owned = ({ rows }: { rows: Found[] }) => rows.length > 0 && <section className="rows"><h2>보유 종목</h2>{rows.map(f => <a className="move" key={f.symbol} href={f.us ? usLink(f.symbol) : `#/stock/${f.symbol}`}>
  <Mono name={f.name} /><span>{f.name}<small>{f.us && '미국 '}{f.symbol}</small></span><Icon name="next" /></a>)}</section>

function Domestic({ code, state, days, setDays }: { code: string; state: State } & Span) {
  const chart = usePoll<StockChart>(`/api/symbols/${code}/chart?days=${days}`, 10), market = usePoll<Market>(`/api/market?days=${days}`, 300)
  const c = useKept(chart.data), m = useKept(market.data)
  return <>
    <StockHead stock={c && { symbol: c.symbol, name: c.name, us: false }} view="stock" />
    {c ? <><Fail got={chart} what="시세" /><Detail c={c} state={state} days={days} setDays={setDays} /></> : <Wait got={chart} what="시세" />}
    {market.error && <Fail got={market} what="시장 자료" />}
    <div className="g2">{c && <Events c={c} days={days} />}{m && <MarketCard m={m} />}</div>
    {c && <Fold title="세부 분석" id="stock">
      {c.forecast.status !== 'NONE' && <div className="g2">{c.forecast.status === 'OK' && <Reasons f={c.forecast} />}<Past f={c.forecast} /></div>}
      <StockFactors symbol={c.symbol} />
    </Fold>}
  </>
}

const range52 = (r: { days: number }) => (r.days >= 240 ? '52주 범위' : `${r.days}거래일 범위`)

function Detail({ c, state, ...span }: { c: StockChart; state: State } & Span) {
  const p = c.price, today = p?.day === state.now.slice(0, 10), r = c.range52
  return <>
    <Quote label={p ? (today && c.quote_at ? `${hm(c.quote_at)} 현재` : `${mdk(p.day)} 종가`) : '시세 미수신'} value={p ? `${won(p.price)}원` : '−'} late={c.quote_late}
      change={p && <Delta v={p.diff}>{won(Math.abs(p.diff))}원 ({pct(p.change)})</Delta>}>
      <Item name="20거래일 수익률" sub={c.ret20 !== null && c.kospi20 !== null && `코스피 대비 ${pp(c.ret20 - c.kospi20, 1)}`}><span className={tone(c.ret20)}>{c.ret20 === null ? '−' : pct(c.ret20, 1)}</span></Item>
      {r && <Item name={range52(r)}>{won(r.low)}~{won(r.high)}{p && <Place at={(p.price - r.low) / (r.high - r.low || 1) * 100} />}</Item>}
      <Item name="일평균 거래대금" sub="20거래일">{c.value20 === null ? '−' : eok(c.value20)}</Item>
    </Quote>
    <Trend c={c} today={today} money={WON} {...span} note="액면분할·증자 반영 수정주가" />
    <Outlook c={c} />
    <WhyCard symbol={c.symbol} />
  </>
}

const Quote = ({ label, value, change, late, children }: { label: string; value: string; change: ReactNode; late: boolean; children: ReactNode }) =>
  <section className="quote" aria-label="시세"><div className="now"><div className="l">{label}{late && <> · <span className="old">시세 지연</span></>}</div><div className="v">{value}</div><div className="d">{change}</div></div><dl>{children}</dl></section>

const Item = ({ name, sub, children }: { name: ReactNode; sub?: ReactNode; children: ReactNode }) => <div><dt>{name}</dt><dd>{children}{sub && <small>{sub}</small>}</dd></div>

/** 전망과 그 신뢰도. 근거는 세부 분석에 있다 */
function Outlook({ c }: { c: StockChart }) {
  const f = c.forecast, end = f.path.at(-1), known = f.cover?.real != null && f.cover.state !== 'few'
  if (f.status !== 'OK') return <section className="strip"><b>5거래일 예측</b><span>{f.status === 'NONE' ? '검증 통과 모델 없음' : f.status === 'MISSING' ? `오늘 예측 없음 · 최근 ${mdk(f.date!)}` : `예측 제외 · ${f.why}`}</span>
    <a className="more" href="#/signals">예측 전체</a></section>
  return <Card title="5거래일 예측" sub={`${mdk(f.date!)} 기준`} right={<a className="more" href="#/scorecard">예측 성과</a>}>
    <div className="kpi">
      <Kpi label="수익 확률 · 비용 차감" value={`${(f.prob! * 100).toFixed(1)}%`}>평소 {(f.base! * 100).toFixed(1)}%</Kpi>
      <Kpi label="기대수익률" value={pct(f.exp!)} tone={tone(f.exp)}>{f.total!.toLocaleString('ko-KR')}종목 중 {f.rank!.toLocaleString('ko-KR')}위</Kpi>
      <Kpi label={end?.d ? `${mdk(end.d)} 종가 범위` : '5거래일째 종가 범위'} value={end ? `${won(end.q10)}~${won(end.q90)}` : '−'}>{f.range_kind === 'SIMPLE' ? '과거 변동폭 기준 80% 범위' : '80% 범위'}</Kpi>
      <Kpi label="범위 적중률" value={known ? `${(f.cover!.real! * 100).toFixed(0)}%` : '집계 중'}>{known ? '최근 예측 · 목표 80%' : '20거래일 필요'}</Kpi>
    </div>
  </Card>
}

const FEW = 15   // 이보다 적은 봉으로는 확대하지 않는다

/** 일봉 차트와 용어. 국내와 미국이 함께 쓴다. 고른 설정은 다음에도 그대로다 */
function Trend({ c, days, setDays, today, money, avg, note, empty = '일봉 없음' }:
  { c: StockChart; today: boolean; money: Money; avg?: number | null; empty?: string; note: string } & Span) {
  const [ma, setMA] = useSaved<string>('stockdash.ma', 'on', ['on', 'off']), [tall, setTall] = useSaved<string>('stockdash.tall', 'off', ['on', 'off'])
  const [zoom, setZoom] = useState({ n: Infinity, back: 0 })           // 보이는 봉의 수와 오른쪽에 남은 봉의 수
  const all = c.bars.length, n = Math.min(zoom.n, all), back = Math.min(zoom.back, all - n), from = all - n - back
  const bars = c.bars.slice(from, from + n), shown = { ...c, bars: ma === 'on' ? bars : bars.map(b => ({ ...b, ma20: null, ma60: null })), crosses: ma === 'on' ? c.crosses : [] }
  const scale = (closer: boolean) => setZoom(z => { const now = Math.min(z.n, all), to = Math.max(Math.min(FEW, all), Math.min(all, Math.round(closer ? now / 1.5 : now * 1.5))); return { n: to >= all ? Infinity : to, back: Math.min(z.back, all - to) } })
  const pan = (to: number) => setZoom(z => ({ ...z, back: Math.max(0, Math.min(all - n, to)) }))
  const p = c.price, has = (id: string) => c.labels.includes(id), day = today ? '오늘' : p && mdk(p.day)
  return <section className="card" aria-label="가격 추세">
    <div className="tools">
      <Seg label="조회 기간" items={PERIODS} value={days} pick={v => { setZoom({ n: Infinity, back: 0 }); setDays(v) }} />
      <label className="check"><input type="checkbox" checked={ma === 'on'} onChange={e => setMA(e.target.checked ? 'on' : 'off')} />평균선</label>
      {all > 1 && <div className="end"><button className="icon" aria-label="축소" disabled={n >= all} onClick={() => scale(false)}><Icon name="minus" /></button><button className="icon" aria-label="확대" disabled={n <= FEW} onClick={() => scale(true)}><Icon name="plus" /></button>
        <button className="icon" aria-label="차트 크게" aria-pressed={tall === 'on'} onClick={() => setTall(tall === 'on' ? 'off' : 'on')}><Icon name="tall" /></button></div>}
    </div>
    <div className="chips">
      {(has('up') || has('down')) && <Tag kind={has('up') ? 'r' : 'b'}><Term id={has('up') ? 'up' : 'down'} /></Tag>}
      {has('dip') && <Tag><Term id="dip" /></Tag>}
      {has('surge') && <Tag kind="r">{day} <Term id="surge" /></Tag>}
      {has('plunge') && <Tag kind="b">{day} <Term id="plunge" /></Tag>}
      {c.bursts20 > 0 && <span className="sub"><Term id="vol" /> {c.bursts20}회 · 20거래일</span>}
      {c.limits.map(l => <Tag kind="warn" key={l}>{l}</Tag>)}
      {all > 1 && c.ma20 !== null && <span className="sub">20일 평균 {money.full(c.ma20)}{c.ma60 !== null && ` · 60일 평균 ${money.full(c.ma60)}`}</span>}
    </div>
    {all > 1 ? <>
      <PriceLegend showMA={ma === 'on'} f={back ? { ...c.forecast, path: [] } : c.forecast} bars={bars} avg={avg} money={money} />
      <PriceChart data={back ? { ...shown, forecast: { ...c.forecast, path: [] } } : shown} avg={avg} money={money} height={tall === 'on' ? Math.max(480, innerHeight - 200) : 420} move={n < all ? k => pan(back + k) : undefined} zoom={scale} />
      {n < all && <label className="pan"><span>{md(bars[0]!.d)}~{md(bars.at(-1)!.d)}</span><input type="range" min={0} max={all - n} value={from} aria-label="표시 구간" aria-valuetext={`${mdk(bars[0]!.d)}부터 ${mdk(bars.at(-1)!.d)}까지`} onChange={e => pan(all - n - +e.target.value)} /></label>}
      <p className="note">{note} · {mdk(c.as_of!)} 종가까지</p>
      <Table title="최근 20거래일 시세" head={['날짜', '시가', '고가', '저가', '종가', '거래량']} rows={c.bars.slice(-20).reverse().map(b =>
        [md(b.d) + (b.live ? ' 장중' : ''), ...[b.o, b.h, b.l].map(v => v === null ? '−' : money.axis(v)), money.axis(b.c), won(b.v)])} />
    </> : <p className="empty">{empty}</p>}
  </section>
}

/** 보유한 미국 주식. 가격은 달러, 날짜는 뉴욕 */
function UsStock({ symbol, ...span }: { symbol: string } & Span) {
  const got = usePoll<UsChart>(`/api/us/chart?symbol=${encodeURIComponent(symbol)}&days=${span.days}`, 60), c = useKept(got.data)
  const p = c?.price, own = c?.own, r = c?.range52
  return <>
    <StockHead stock={c && { symbol, name: c.name, us: true }} sub="미국" view="stock" />
    {!c ? <Wait got={got} what="시세" /> : <><Fail got={got} what="시세" />
      {c.at && (c.late || !own) && <p className="warnbar" role="status">{own ? '일봉 수신 지연' : '미보유 종목 · 수신 중단'} · {mdk(c.at)} {hm(c.at)} 자료</p>}
      <Quote label={!p ? '시세 미수신' : c.quote_at ? `${mdk(c.quote_at)} ${hm(c.quote_at)} 기준` : `뉴욕 ${mdk(p.day)} 종가`} value={p ? usd(p.price) : '−'} late={false}
        change={p && <Delta v={p.diff}>{usd(Math.abs(p.diff))} ({pct(p.change)})</Delta>}>
        {own && <Item name="평가손익 · 환율 반영" sub={own.pct_krw === null ? '원화 매입금액 미수신' : pct(own.pct_krw)}><span className={tone(own.pnl_krw)}>{own.pnl_krw === null ? '−' : amt(`${signed(own.pnl_krw)}원`)}</span></Item>}
        {own && <Item name={<Term id="avg" />} sub={`${shares(own.qty)}${own.pct === null ? '' : ` · 달러 기준 ${pct(own.pct)}`}`}>{usd(own.avg)}</Item>}
        <Item name="20거래일 수익률" sub="달러 기준"><span className={tone(c.ret20)}>{c.ret20 === null ? '−' : pct(c.ret20, 1)}</span></Item>
        {r && <Item name={range52(r)}>{usd(r.low)}~{usd(r.high)}{p && <Place at={(p.price - r.low) / (r.high - r.low || 1) * 100} />}</Item>}
      </Quote>
      <Trend c={c} today={false} money={USD} avg={own?.avg} empty="일봉 미수신 · 국내 장 마감 후 수신" note="뉴욕 날짜 · 액면분할 반영 · 예측 제외" {...span} />
    </>}
  </>
}

const Place = ({ at }: { at: number }) =>
  <span className="range" role="img" aria-label={`범위의 ${Math.round(at)}% 위치`}><i style={{ left: `${Math.max(0, Math.min(100, at))}%` }} /></span>

function MarketCard({ m }: { m: Market }) {
  const days = m.rows.map(r => r.d)
  return <Card title={<><Term id="kook" /> 추세</>} sub="코스피와 20일 평균" right={<Mood m={m} />}>
    {m.rows.length > 1 ? <>
      <LineChart days={days} height={170} label="코스피와 20일 평균" format={v => won(v)} series={[
        { name: '코스피', color: INK, values: m.rows.map(r => r.c), bold: true }, { name: '20일 평균', color: AXIS, values: m.rows.map(r => r.ma20) }]} />
      <h3>20일 평균 상회 종목 {m.above !== null && <b>{m.above}%</b>}</h3>
      {m.rows.some(r => r.above !== null) ? <LineChart days={days} height={120} range={[0, 100]} label="20일 평균 상회 종목의 비율" format={v => `${v}%`}
        refLine={{ v: 50, name: '50%' }} series={[{ name: '', color: ME, values: m.rows.map(r => r.above), bold: true }]} /> : <p className="empty">전 종목 종가 미수신</p>}
    </> : <p className="empty">지수 미수신</p>}
  </Card>
}

function Events({ c, days }: { c: StockChart; days: number }) {
  const [all, setAll] = useState(false)
  const list = all ? c.events : c.events.slice(0, 7)
  return <Card title="공시·권리 일정" sub={`최근 ${days}거래일`} right={<Basis kind="fact" />}>
    {list.length ? <dl className="ev">{list.map((e, i) => <div key={i}><dt>{md(e.d)}</dt><dd>{e.text} <span className="faint">{e.kind}</span></dd>
      <dd>{e.url && <a href={e.url} target="_blank" rel="noreferrer">원문</a>}</dd></div>)}</dl> : <p className="empty">조회 내역 없음</p>}
    {c.events.length > 7 && <button className="lk" onClick={() => setAll(!all)}>{all ? '접기' : `${c.events.length - 7}건 더 보기`}</button>}
    <Help title="조회 기준">임원·대주주 지분 보고 제외</Help>
  </Card>
}
