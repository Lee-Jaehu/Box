import { Radar } from './Radar'
import type { Market, State, Summary } from './api'
import { useState } from 'react'
import { LineChart, HoldingBars, WeeklyChart } from './charts'
import { md, mdk, pct, signed, tone, won } from './format'
import { nowTag } from './Signals'
import { Term } from './terms'
import { Card, Kpi, Table, Tag } from './ui'
import { UsLine } from './Us'

const MOOD = { bull: 'r', bear: 'b', flat: '' } as const

export function Mood({ m }: { m: Market }) {
  return m.mood ? <Tag kind={MOOD[m.mood as keyof typeof MOOD]}><Term id={m.mood} /></Tag> : null
}

/** 총평가금액 옆의 오늘 변화 */
export function Today({ v, day }: { v: number | null; day: string }) {
  if (v === null) return <Tag>기준가 미수신</Tag>
  return <Tag kind={v > 0 ? 'r' : v < 0 ? 'b' : ''}>{v > 0 ? '▲ ' : v < 0 ? '▼ ' : ''}{day} {won(Math.abs(v))}원</Tag>
}

export const dayWord = (state: State, at: string) => (state.now.slice(0, 10) === at.slice(0, 10) ? '오늘' : mdk(at))

export function Home({ data, state }: { data: Summary; state: State }) {
  const { market: m, account: a, performance: p } = data
  const gap = p.cum != null && p.kospi != null ? p.cum - p.kospi : null
  const movers = (a?.rows ?? []).filter(r => r.today != null && r.today !== 0)
    .sort((x, y) => Math.abs(y.today!) - Math.abs(x.today!)).slice(0, 3)
  const last = p.equity.at(-1)
  const [period, setPeriod] = useState(60)
  const points = p.equity.slice(-period)
  return <>
    {state.todo.length > 0 && <section className="warnbar" role="status">
      {state.todo.map((t, i) => <div key={i}><b>{t.title}</b> {t.text}</div>)}
    </section>}
    {a ? <section className="portfolio">
      <div className="balance">
        <Kpi label="국내 계좌 평가액" value={`${won(a.total)}원`}>
          <Today v={a.today} day={dayWord(state, a.at) + ' 보유분'} />
        </Kpi>
        {p.equity.length > 1 && <>
          <div className="history"><span>마감 평가액 · {mdk(points[0]!.d)} – {mdk(last!.d)}</span>
            <div className="seg" role="group" aria-label="평가액 조회 기간">
              {[[20, '1개월'], [60, '3개월'], [0, '전체']].map(([n, label]) =>
                <button key={n} aria-pressed={period === n} onClick={() => setPeriod(Number(n))}>{label}</button>)}
            </div>
          </div>
          <LineChart days={points.map(e => e.d)} series={[{name: '', color: '#007865', values: points.map(e => e.v), bold: true}]}
            height={184} label="국내 계좌 마감 평가액" format={v => v >= 100000 ? won(v / 10000) + '만' : won(v)} />
        </>}
        <div className="metrics">
          <Kpi label="평가손익 · 비용 차감 예상" value={signed(a.net) + '원'} tone={tone(a.net)}>
            {a.net_pct !== null && <span>{pct(a.net_pct)}</span>}</Kpi>
          <Kpi label={last ? mdk(last.d) + '까지 누적 수익률' : '누적 수익률'} value={p.cum === null ? '—' : pct(p.cum)} tone={tone(p.cum)}>
            {p.unexplained.length > 0 && p.cum === null && <span>입출금 확인 필요</span>}
            {gap !== null && <span>코스피 대비 {pct(gap).replace('%', '%p')}</span>}</Kpi>
          <Kpi label="현금" value={won(a.cash) + '원'} />
        </div>
      </div>
      <div className="movers">
        <div className="head"><h2>보유분 변동</h2><a className="more" href="#/holdings">전체 보기</a></div>
        {movers.map(r => <a className="move" key={r.symbol} href={'#/stock/' + r.symbol}>
          <span>{r.name}<small>{r.symbol}</small></span><b className={tone(r.today)}>{signed(r.today!)}원</b></a>)}
        {!movers.length && <p className="empty">{!a.rows.length ? '보유 종목 없음' : a.today === null ? '기준가 미수신' : '변동 없음'}</p>}
        {a.rows.some(r => r.today === null) && <span className="note">기준가 미수신 종목 제외</span>}
        <details><summary>변동액 계산 기준</summary>
          <p className="note">현재 보유 수량 × (현재가 − 전일 기준가). 전량 당일 매수한 종목은 평균 매입가 기준입니다. 실현손익은 제외하며 변동액이 큰 순서로 최대 3개를 표시합니다.</p>
        </details>
      </div>
    </section> : <p className="empty">국내 잔고 미수신</p>}

    {m.as_of && <div className="marketline"><b>코스피</b><Mood m={m} />
      {m.align && <Term id={m.align} />}
      {m.above !== null && <span>20일선 위 {m.above}%</span>}
      {m.surge !== null && <span className="up"><Term id="surge" /> {m.surge}</span>}
      {m.plunge !== null && <span className="down"><Term id="plunge" /> {m.plunge}</span>}
      <small>{mdk(m.as_of)} 종가</small></div>}
    {data.us && <UsLine us={data.us} total={a?.total ?? null} />}

    {!state.demo && <Radar />}
    {data.signals && <Brief b={data.signals} />}

    <div className="g2">
      <Card title="주간 수익률" sub="코스피 비교" right={<span className="sub">막대 내 계좌 · 선 코스피</span>}>
        {p.weekly.length ? <>
          <WeeklyChart weeks={p.weekly} />
          <Table title="숫자로 보기" head={['주', '나', '코스피']} rows={p.weekly.map(w => [`${md(w.from)}~${md(w.to)}`, w.mine === null ? '확인 필요' : pct(w.mine), w.kospi === null ? '−' : pct(w.kospi)])} />
        </> : <p className="empty">마감 기록 {p.days}일 · 최소 2일 필요</p>}
      </Card>
      <Card title="보유 종목" sub={<><Term id="avg" /> 대비 손익</>} right={<a className="more" href="#/holdings">자세히</a>}>
        {a?.rows.length ? <HoldingBars account={a} /> : <p className="empty">{a ? '보유한 종목이 없어요.' : '잔고를 받으면 보여드려요.'}</p>}
      </Card>
    </div>

  </>
}

function Brief({ b }: { b: Summary['signals'] & {} }) {
  const day = b.checks.find(c => c.id === 'days')!
  return <Card title={b.current ? `${mdk(b.date)} 신호 ${b.count}개` : '5거래일 예측'} sub={b.stage === 'OBSERVE' ? `관찰 ${day.value}거래일째, 주문하지 않아요` : undefined}
    right={<a className="more" href="#/signals">자세히</a>}>
    {!b.current ? <p className="empty">오늘 예측 없음 · 최근 {mdk(b.date)}</p>
      : b.no_buy ? <p className="empty">새로 사지 않는 날이에요. 이유: {b.no_buy}</p>
      : b.rows.length ? <ul className="sig">{b.rows.map(r => <li key={r.symbol}><a href={`#/stock/${r.symbol}`}>{r.name}</a>
        <span>확률 <b>{(r.prob * 100).toFixed(0)}%</b> (평소 {(b.base! * 100).toFixed(0)}%)</span><span>매수 상한 <b>{won(r.cap!)}원</b></span>{nowTag(r, true)}</li>)}</ul>
      : <p className="empty">비용을 넘길 만한 종목이 없어요.</p>}
  </Card>
}
