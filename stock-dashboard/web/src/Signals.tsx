import { useState } from 'react'
import { usePoll, type Signal, type Signals, type State, type StockChart } from './api'
import { PriceChart, PriceLegend } from './charts'
import { eok, hm, mdk, pct, tone, won } from './format'
import { Lean, Reasons } from './forecast'
import { Term } from './terms'
import { Card, Row, Tag } from './ui'

const LIMIT = { symbol: '한 종목 한도', total: '전체 한도', volume: '거래대금의 1%' }
const p0 = (v: number) => `${(v * 100).toFixed(0)}%`

/** 지금 가격과 거래 제한으로 본 상태 */
export function nowTag(r: Signal, current: boolean) {
  if (r.status === 'out') return <Tag>{r.reason ?? '제외'}</Tag>
  if (!current) return <Tag>기록</Tag>
  if (r.status === 'over') return <Tag kind="b"><Term id="chase" /></Tag>
  return r.price === null ? <Tag>가격 기다리는 중</Tag> : <Tag kind="ok">상한 안쪽</Tag>
}

export function SignalsPage({ state }: { state: State }) {
  const [day, setDay] = useState<string | null>(null), [pick, setPick] = useState<string | null>(null)
  const got = usePoll<Signals>(`/api/signals${day ? `?date=${day}` : ''}`, 10), d = got.data
  if (!d) return <p className="empty" role={got.error ? 'alert' : undefined}>{got.error ?? '불러오는 중이에요.'}</p>
  if (!d.date) return <section className="card"><p className="empty">아직 저장한 예측이 없어요. 예측 모델이 검증을 통과하고 학습을 마치면 매일 21:00에 다음 거래일 예측을 저장해요.</p></section>
  const on = d.rows.find(r => r.symbol === pick) ?? d.rows[0], today = d.date === state.now.slice(0, 10)
  const cost = `${(d.cost * 100).toFixed(2)}%`, kospi = d.rows.find(r => r.kospi !== null)?.kospi
  const when = d.current ? (today ? '오늘' : mdk(d.date)) : mdk(d.date)
  return <>
    {got.error && <p className="warnbar" role="alert">{got.error}. 아래는 마지막으로 받은 자료예요.</p>}
    <section className="card">
      <div className="head"><div><h2>{when} 모델 선정 종목 {d.count}개</h2><span className="bar" /><span className="sub">{d.total.toLocaleString('ko-KR')}종목 중, {mdk(d.saved_at!.slice(0, 10))} {hm(d.saved_at!)}에 저장</span></div>
        <label className="date">날짜<select value={d.date} onChange={e => { setDay(e.target.value === d.dates[0] ? null : e.target.value); setPick(null) }}>
          {d.dates.map(x => <option key={x} value={x}>{mdk(x)}</option>)}</select></label></div>
      <p className="note">사라는 뜻이 아니라 모델의 계산 결과예요. 이 화면에는 주문 기능이 없어요. 수익 확률은 그날 시가에 사서 5거래일째 종가에 팔 때 비용 {cost}를 빼고도 남을 가능성이에요.{d.base !== null && ` 평소에는 ${p0(d.base)}예요.`}{d.stage === 'OBSERVE' && ' 지금은 맞는지 기록만 하는 관찰 단계예요.'}</p>
      {!d.current && d.date === d.dates[0] && <p className="warnbar">오늘 예측이 없어요. 마지막으로 저장한 예측이에요.</p>}
      {d.current && <Lean x={d.leaning} />}
      {d.no_buy && <p className="warnbar">새로 사지 않는 날이에요. 이유: {d.no_buy}</p>}
      {d.on_time === false && <p className="warnbar">07:50이 지나 저장해서 관찰 기록에 넣지 않아요.</p>}
      {d.rows.length ? <div className="scroll"><table className="list">
        <thead><tr><th>종목</th><th>{d.current ? '지금 가격' : '전날 종가'}</th><th className="wide">매수 상한</th><th>수익 확률</th><th className="wide">기대수익률</th><th>{d.current ? '상태' : '결과'}</th></tr></thead>
        <tbody>{d.rows.map(r => <tr key={r.symbol} className={r === on ? 'on' : r.candidate ? '' : 'dim'}>
          <th><button aria-pressed={r === on} onClick={() => setPick(r.symbol)}>{r.name}</button></th>
          <td>{d.current && r.price !== null ? <>{won(r.price)}원 <small className={tone(r.change)}>{r.change === null ? '등락률 모름' : pct(r.change)}</small>{r.late && <small className="old">늦은 값</small>}</> : r.close === null ? '−' : `${won(r.close)}원`}</td>
          <td className="wide">{r.cap === null ? '−' : `${won(r.cap)}원`}</td><td>{p0(r.prob)}</td><td className="wide">{pct(r.exp)}</td>
          <td>{d.current || !r.candidate ? nowTag(r, d.current) : r.net === null ? <span className="sub">아직</span> : <b className={tone(r.net)}>{pct(r.net)}</b>}</td></tr>)}</tbody>
      </table></div> : <p className="empty">비용을 넘길 만한 종목이 없어요. 하나도 고르지 않는 날도 있어요.</p>}
      {d.more > 0 && <p className="note">기대수익률이 0보다 크지만 빠진 종목이 {d.more}개 더 있어요.</p>}
      {!d.current && d.rows.some(r => r.net !== null) && <p className="note">결과는 비용 {cost}를 뺀 5거래일 수익이에요.{kospi != null && ` 같은 기간 코스피는 ${pct(kospi)}예요.`}</p>}
      {!d.current && d.count > 0 && d.rows.every(r => r.net === null) && <p className="note">5거래일째 공식 시세가 나온 다음 날 낮에 채점해요.</p>}
    </section>
    {on && d.current && <Detail key={on.symbol} r={on} stage={d.stage!} />}
  </>
}

function Detail({ r, stage }: { r: Signal; stage: string }) {
  const chart = usePoll<StockChart>(`/api/symbols/${r.symbol}/chart?days=60`, 10), c = chart.data
  return <>
    <Card title={<a href={`#/stock/${r.symbol}`}>{r.name}</a>} sub="최근 3개월과 앞으로 5거래일">
      {(r.news.length > 0 || r.ex_dates.length > 0) && <div className="chips">
        {r.ex_dates.map(x => <span className="tag warn" key={x}>{mdk(x)} 권리락 예정</span>)}
        {r.news.map((x, i) => <span className="tag warn" key={i}>새 공시: {x}</span>)}</div>}
      {c ? <><PriceLegend f={c.forecast} /><PriceChart data={c} cap={r.cap} /></> : <p className="empty">{chart.error ?? '불러오는 중이에요.'}</p>}
      {r.cap !== null && <p className="note">시가가 매수 상한보다 높으면 그날은 사지 않아요. 비싸게 사는 만큼 남는 게 없어지기 때문이에요.</p>}
    </Card>
    <div className="g2">
      {r.size && <Card title="산다면 몇 주까지" sub={stage === 'SMALL' ? '소액 실전 한도' : '모의투자 한도로 계산'}>
        <div>{r.size.rows.map(x => <Row key={x.id} label={<>{LIMIT[x.id]} {eok(x.amount)}</>}>{x.id === r.size!.binding ? <Tag kind="me">가장 작음</Tag> : null} {won(x.qty)}주</Row>)}</div>
        <p className="note">매수 상한 {won(r.size.price)}원에 산다고 보고 최대 {won(r.size.qty)}주예요. 이미 산 종목과 남은 현금은 빼지 않은 값이에요.</p>
      </Card>}
      {c?.forecast.status === 'OK' && <Reasons f={c.forecast} />}
    </div>
  </>
}
