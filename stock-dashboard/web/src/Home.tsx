import { type ReactNode } from 'react'
import type { Market, State, Summary } from './api'
import { BriefCard } from './BriefCard'
import { HoldingBars, LineChart, ME, Spark, WeeklyChart } from './charts'
import { amt, hush, isCovered, md, mdk, pct, pp, signed, tone, won } from './format'
import { nowTag } from './marks'
import { MoversCard } from './Movers'
import { Eye, Mono } from './Phone'
import { useSaved } from './saved'
import type { HomeItem, Item } from './Settings'
import { Term } from './terms'
import { Card, Delta, Help, Kpi, Seg, Table, Tag } from './ui'
import { UsLine } from './Us'

const MOOD = { bull: 'r', bear: 'b', flat: '' } as const
const SPANS = [[20, '1개월'], [60, '3개월'], [0, '전체']] as const

export function Mood({ m }: { m: Market }) {
  return m.mood ? <Tag kind={MOOD[m.mood as keyof typeof MOOD]}><Term id={m.mood} /></Tag> : null
}

export const dayWord = (state: State, at: string) => (state.now.slice(0, 10) === at.slice(0, 10) ? '오늘' : mdk(at))

/** 순서대로 답한다: 자산이 얼마나 변했나, 어느 종목 때문인가, 오늘 볼 일이 있나, 전망은, 얼마나 믿을 수 있나 (docs/06 6절) */
export function Home({ data, state, items, setCover }: { data: Summary; state: State; items: HomeItem[]; setCover: (on: boolean) => void }) {
  const parts: Record<Item, ReactNode> = {
    brief: <BriefCard key="brief" />, movers: <MoversCard key="movers" />, forecast: data.signals && <Forecast key="forecast" b={data.signals} />,
    market: <MarketLine key="market" m={data.market} />, us: data.us && <UsLine key="us" us={data.us} total={data.account?.total ?? null} />,
    weekly: <Weekly key="weekly" p={data.performance} />, holdings: !!data.account?.rows.length && <Card key="holdings" title="보유 종목 손익" sub={<><Term id="avg" /> 기준</>}><HoldingBars account={data.account} /></Card>,
  }
  return <>
    {state.todo.length > 0 && <section className="warnbar" role="status" aria-label="확인 필요">{state.todo.map((t, i) => <div key={i}><b>{hush(t.title)}</b> {hush(t.text)}{t.to && <a className="more" href={`#/${t.to}`}>확인</a>}</div>)}</section>}
    <Portfolio data={data} state={state} setCover={setCover} />
    <div className="home">{items.filter(v => v.on).map(v => parts[v.id])}</div>
  </>
}

function Portfolio({ data, state, setCover }: { data: Summary; state: State; setCover: (on: boolean) => void }) {
  const { account: a, performance: p } = data, [span, setSpan] = useSaved<number>('stockdash.span', 60, SPANS.map(s => s[0]))
  if (!a) return <p className="empty">국내 잔고 미수신 · <a href="#/sources">데이터 상태</a></p>
  const last = p.equity.at(-1), points = p.equity.slice(-span), gap = p.cum !== null && p.kospi !== null ? p.cum - p.kospi : null
  const held = [...a.rows].sort((x, y) => Math.abs(y.today ?? 0) - Math.abs(x.today ?? 0)), day = dayWord(state, a.at), hidden = isCovered(), base = points[0]?.v ?? 1
  return <section className="portfolio">
    <div>
      <div className="total"><div className="l">국내 계좌 평가액<Eye set={setCover} /></div><div className="v">{amt(`${won(a.total)}원`)}</div>
        <div className="d">{a.today === null ? <span className="faint">전일 기준가 미수신</span> : <>{day} 보유분 <Delta v={a.today}>{amt(`${won(Math.abs(a.today))}원`)}{a.stock > a.today && ` (${pct(a.today / (a.stock - a.today))})`}</Delta></>}</div></div>
      {points.length > 1 ? <>
        <div className="history"><span className="sub">{hidden ? '첫날 대비' : '일별 마감'} · {mdk(points[0]!.d)}~{mdk(last!.d)}</span><Seg label="평가액 조회 기간" items={SPANS} value={span} pick={setSpan} /></div>
        <LineChart days={points.map(e => e.d)} height={200} label="국내 계좌 마감 평가액" format={v => (hidden ? pct(v, 1) : `${won(v / 1e4)}만`)} exact={v => (hidden ? pct(v) : `${won(v)}원`)} area series={[{ name: '', color: ME, values: points.map(e => (hidden ? e.v / base - 1 : e.v)), bold: true }]} />
      </> : <p className="empty">자산 추이 · 마감 기록 2일 필요</p>}
      <div className="metrics">
        <Kpi label="평가손익 · 비용 차감" value={amt(`${signed(a.net)}원`)} tone={tone(a.net)}>{a.net_pct !== null && pct(a.net_pct)}</Kpi>
        <Kpi label="누적 수익률" value={p.cum === null ? '−' : pct(p.cum)} tone={tone(p.cum)}>{p.cum === null ? (p.unexplained.length ? '입출금 확인 필요' : '마감 기록 2일 필요') : gap !== null ? `코스피 대비 ${pp(gap)}` : `${mdk(last!.d)} 종가 기준`}</Kpi>
        <Kpi label="현금" value={amt(`${won(a.cash)}원`)}>{a.total ? `비중 ${(a.cash / a.total * 100).toFixed(1)}%` : null}</Kpi>
      </div>
    </div>
    <div className="movers">
      <div className="head"><div><h2>보유 종목</h2><span className="sub">{day} 변동액 순</span></div><a className="more" href="#/holdings">{held.length > 5 ? `전체 ${held.length}종목` : '전체 보기'}</a></div>
      {held.slice(0, 5).map(r => <a className="move" key={r.symbol} href={`#/stock/${r.symbol}`}><Mono name={r.name} /><span>{r.name}<small>{won(r.price)}원 <em className={tone(r.change)}>{r.change === null ? '' : pct(r.change)}</em></small></span>
        <Spark bars={r.bars} /><b className={tone(r.today)}>{r.today === null ? '−' : amt(`${signed(r.today)}원`)}<small className={tone(r.net)}>{r.net_pct === null ? '' : `손익 ${pct(r.net_pct)}`}</small></b></a>)}
      {!held.length && <p className="empty">보유 종목 없음</p>}
      <Help>변동액은 현재 보유 수량 × (현재가 − 전일 기준가). 전량 당일 매수 종목은 평균 매입가 기준, 실현손익 제외. 손익은 평균 매입가 대비, 비용 차감. 작은 선은 최근 21거래일 종가.{a.rows.some(r => r.today === null) && ' 기준가 미수신 종목 제외.'}</Help>
    </div>
  </section>
}

function MarketLine({ m }: { m: Market }) {
  if (!m.as_of) return <section className="strip"><b>시장 지표</b><span className="faint">지수 60거래일 필요</span></section>
  return <section className="strip" aria-label="시장 지표"><b>코스피</b><Mood m={m} /><span><Term id={m.align!} /></span>
    {m.above !== null && <span>20일 평균 상회 {m.above}%</span>}
    {m.surge !== null && <span><Term id="surge" /> <b className="up">{m.surge}</b></span>}
    {m.plunge !== null && <span><Term id="plunge" /> <b className="down">{m.plunge}</b></span>}
    <span className="faint">{mdk(m.as_of)} 종가</span></section>
}

function Weekly({ p }: { p: Summary['performance'] }) {
  return <Card title="주간 수익률" sub="막대 내 계좌 · 선 코스피">
    {p.weekly.length ? <><WeeklyChart weeks={p.weekly} />
      <Table head={['주', '내 계좌', '코스피']} rows={p.weekly.map(w => [`${md(w.from)}~${md(w.to)}`, w.mine === null ? '확인 필요' : pct(w.mine), w.kospi === null ? '−' : pct(w.kospi)])} />
    </> : <p className="empty">마감 기록 {p.days}일 · 최소 2일 필요</p>}
  </Card>
}

/** 전망과 그 신뢰도를 한자리에서 본다 */
function Forecast({ b }: { b: Summary['signals'] & {} }) {
  const day = b.checks.find(c => c.id === 'days')!, r = b.record
  return <Card className="wide" title="5거래일 예측" sub={b.current ? `${mdk(b.date)} · 모델 선정 ${b.count}종목` : undefined} right={<a className="more" href="#/signals">전체 보기</a>}>
    {!b.current ? <p className="empty">오늘 예측 없음 · 최근 {mdk(b.date)}</p>
      : b.no_buy ? <p className="empty">신규 매수 제외일 · {b.no_buy}</p>
      : b.rows.length ? <div className="scroll"><table className="list"><thead><tr><th>종목</th><th>수익 확률</th><th className="w1">기대수익률</th><th>매수 상한</th><th>현재 상태</th></tr></thead>
        <tbody>{b.rows.map(x => <tr key={x.symbol}><th><a href={`#/stock/${x.symbol}`}>{x.name}</a></th><td><b>{(x.prob * 100).toFixed(0)}%</b> <small>평소 {(b.base! * 100).toFixed(0)}%</small></td>
          <td className="w1">{pct(x.exp)}</td><td>{won(x.cap!)}원</td><td>{nowTag(x, true)}</td></tr>)}</tbody></table></div>
      : <p className="empty">비용을 넘는 기대수익률의 종목 없음</p>}
    <p className="note">{r && r.n > 0 ? <>과거 선정 {r.n}건 중 수익 {(r.hits / r.n * 100).toFixed(0)}% (평소 {(r.base! * 100).toFixed(0)}%{r.hit_err !== null && `, 오차 ±${(r.hit_err * 100).toFixed(0)}%p`})</> : '과거 성과 집계 전'}
      {b.stage === 'OBSERVE' && ` · 검증 ${day.value}거래일째`} · <a href="#/scorecard">예측 성과</a></p>
  </Card>
}
