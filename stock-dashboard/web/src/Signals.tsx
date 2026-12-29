import { useState } from 'react'
import { usePoll, type Signal, type Signals, type State, type StockChart } from './api'
import { PriceChart, PriceLegend } from './charts'
import { eok, hm, mdk, pct, tone, won } from './format'
import { Lean, Reasons } from './forecast'
import { Term } from './terms'
import { Card, Fail, Help, Row, Tag, Wait } from './ui'

const LIMIT = { symbol: '종목당 한도', total: '전체 한도', volume: '거래대금 1%' }
const p0 = (v: number) => `${(v * 100).toFixed(0)}%`

/** 지금 가격과 거래 제한으로 본 상태 */
export function nowTag(r: Signal, current: boolean) {
  if (r.status === 'out') return <span className="faint">{r.reason ?? '제외'}</span>
  if (!current) return <span className="faint">지난 기록</span>
  if (r.status === 'over') return <b className="old"><Term id="chase" /></b>
  return r.price === null ? <span className="faint">시세 대기</span> : '상한 이내'
}

export function SignalsPage({ state }: { state: State }) {
  const [day, setDay] = useState<string | null>(null), [pick, setPick] = useState<string | null>(null)
  const got = usePoll<Signals>(`/api/signals${day ? `?date=${day}` : ''}`, 10), d = got.data
  if (!d) return <Wait got={got} what="예측" />
  if (!d.date) return <p className="empty">저장된 예측 없음 · 모델 검증 통과 후 매일 21:00 저장</p>
  const on = d.rows.find(r => r.symbol === pick) ?? d.rows[0], today = d.date === state.now.slice(0, 10)
  const cost = `${(d.cost * 100).toFixed(2)}%`, kospi = d.rows.find(r => r.kospi !== null)?.kospi, old = !d.current && d.date === d.dates[0]
  return <>
    <Fail got={got} what="예측" />
    <section className="card bare">
      <div className="head"><div><h2>{d.current && today ? '오늘' : mdk(d.date)} 모델 선정 {d.count}종목</h2><span className="sub">{d.total.toLocaleString('ko-KR')}종목 중 · {mdk(d.saved_at!.slice(0, 10))} {hm(d.saved_at!)} 저장{d.stage === 'OBSERVE' && ' · 성과 검증 중'}</span></div>
        <label className="date">조회 날짜<select value={d.date} onChange={e => { setDay(e.target.value === d.dates[0] ? null : e.target.value); setPick(null) }}>
          {d.dates.map(x => <option key={x} value={x}>{mdk(x)}</option>)}</select></label></div>
      {old && <p className="warnbar">오늘 예측 없음 · 이전 기록 표시 중</p>}
      {d.no_buy && <p className="warnbar">신규 매수 제외일 · {d.no_buy}</p>}
      {d.on_time === false && <p className="warnbar">07:50 이후 저장 · 성과 집계 제외</p>}
      {d.current && <Lean x={d.leaning} />}
      {d.rows.length ? <div className="scroll"><table className="list">
        <thead><tr><th>종목</th><th>{d.current ? '현재가' : '전일 종가'}</th><th className="w1">매수 상한</th><th>수익 확률</th><th className="w1">기대수익률</th><th>{d.current ? '상태' : '5거래일 수익률'}</th></tr></thead>
        <tbody>{d.rows.map(r => <tr key={r.symbol} className={r === on ? 'on' : r.candidate ? '' : 'dim'}>
          <th><button aria-pressed={r === on} onClick={() => setPick(r.symbol)}>{r.name}</button></th>
          <td>{d.current && r.price !== null ? <>{won(r.price)} <small className={tone(r.change)}>{r.change === null ? '−' : pct(r.change)}</small>{r.late && <> <small className="old">지연</small></>}</> : r.close === null ? '−' : won(r.close)}</td>
          <td className="w1">{r.cap === null ? '−' : won(r.cap)}</td><td>{p0(r.prob)}</td><td className="w1">{pct(r.exp)}</td>
          <td>{d.current || !r.candidate ? nowTag(r, d.current) : r.net === null ? <span className="faint">집계 전</span> : <b className={tone(r.net)}>{pct(r.net)}</b>}</td></tr>)}</tbody>
      </table></div> : <p className="empty">비용을 넘는 기대수익률의 종목 없음</p>}
      <p className="note">{[d.base !== null && `평소 수익 확률 ${p0(d.base)}`, `비용 ${cost} 차감`, !d.current && kospi != null && `같은 기간 코스피 ${pct(kospi)}`, d.more > 0 && `기대수익률 양수인 제외 종목 ${d.more}개`].filter(Boolean).join(' · ')}{d.current && d.count > 0 && <> · <a href="#/approve">주문 승인</a></>}</p>
      <Help>수익 확률은 당일 시가에 매수해 5거래일째 종가에 매도할 때 비용을 뺀 수익이 0보다 클 가능성입니다. 매수 권유가 아닌 모델의 계산 결과입니다. 5거래일째 공식 시세가 나온 다음 날 결과를 집계합니다.</Help>
    </section>
    {on && d.current && <Detail key={on.symbol} r={on} stage={d.stage!} />}
  </>
}

function Detail({ r, stage }: { r: Signal; stage: string }) {
  const chart = usePoll<StockChart>(`/api/symbols/${r.symbol}/chart?days=60`, 10), c = chart.data
  return <>
    <Card title={r.name} sub="최근 3개월과 5거래일 예측" right={<a className="more" href={`#/stock/${r.symbol}`}>종목 상세</a>}>
      {(r.news.length > 0 || r.ex_dates.length > 0) && <div className="chips">
        {r.ex_dates.map(x => <Tag kind="warn" key={x}>{mdk(x)} 권리락 예정</Tag>)}
        {r.news.map((x, i) => <Tag kind="warn" key={i}>신규 공시: {x}</Tag>)}</div>}
      {c ? <><PriceLegend f={c.forecast} /><PriceChart data={c} cap={r.cap} /></> : <Wait got={chart} what="시세" />}
      {r.cap !== null && <p className="note">시가가 매수 상한을 넘으면 기대수익률이 비용보다 작아져 매수 대상에서 제외</p>}
    </Card>
    <div className="g2">
      {c?.forecast.status === 'OK' && <Reasons f={c.forecast} />}
      {r.size && <Card title="최대 매수 수량" sub={stage === 'SMALL' ? '소액 실전 한도' : '모의투자 한도'}>
        <div>{r.size.rows.map(x => <Row key={x.id} label={<>{LIMIT[x.id]} {eok(x.amount)}</>}>{x.id === r.size!.binding ? <Tag kind="me">적용</Tag> : null} {won(x.qty)}주</Row>)}</div>
        <p className="note">매수 상한 {won(r.size.price)}원 기준 최대 {won(r.size.qty)}주 · 기존 보유분과 현금 잔액 미반영</p>
      </Card>}
    </div>
  </>
}
