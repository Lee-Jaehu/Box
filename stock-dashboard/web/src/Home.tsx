import type { Market, State, Summary } from './api'
import { BriefCard } from './Brief'
import { HoldingBars, WeeklyChart } from './charts'
import { MoversCard } from './Live'
import { md, mdk, pct, signed, tone, won } from './format'
import { nowTag } from './Signals'
import { Term } from './terms'
import { Card, Kpi, Table, Tag } from './ui'
import { UsLine } from './Us'

const MOOD = { bull: 'r', bear: 'b', flat: '' } as const

export function Mood({ m }: { m: Market }) {
  return m.mood ? <Tag kind={MOOD[m.mood as keyof typeof MOOD]}><Term id={m.mood} /></Tag> : null
}

/** 평가액 옆의 오늘 변화 */
export function Today({ v, day }: { v: number | null; day: string }) {
  if (v === null) return <Tag>기준가를 아직 받지 못했어요</Tag>
  return <Tag kind={v > 0 ? 'r' : v < 0 ? 'b' : ''}>{v > 0 ? '▲ ' : v < 0 ? '▼ ' : ''}{day} {won(Math.abs(v))}원</Tag>
}

export const dayWord = (state: State, at: string) => (state.now.slice(0, 10) === at.slice(0, 10) ? '오늘' : mdk(at))

export function Home({ data, state }: { data: Summary; state: State }) {
  const { market: m, account: a, performance: p } = data
  const gap = p.cum !== null && p.kospi !== null ? p.cum - p.kospi : null
  const movers = (a?.rows ?? []).filter(r => r.today).sort((x, y) => Math.abs(y.today!) - Math.abs(x.today!)).slice(0, 3)
  const last = p.equity.at(-1)
  return <>
    <BriefCard />
    <MoversCard />
    <section className="card"><div className="chips">
      <b><Term id="kook" /> 분위기</b>
      {m.as_of ? <>
        <Mood m={m} />
        <Tag>코스피 <Term id={m.align!} /></Tag>
        {m.above !== null && <Tag>20일 평균 위 {m.above}%</Tag>}
        {m.surge !== null && <Tag kind="r"><Term id="surge" /> {m.surge}개</Tag>}
        {m.plunge !== null && <Tag kind="b"><Term id="plunge" /> {m.plunge}개</Tag>}
        <span className="sub">{mdk(m.as_of)} 종가 기준이에요</span>
      </> : <span className="sub">지수가 60거래일 모이면 보여드려요</span>}
    </div></section>

    {a && <section className="card"><div className="kpi">
      <Kpi label="국내 계좌 평가액" value={`${won(a.total)}원`}><Today v={a.today} day={`${dayWord(state, a.at)} 보유분`} /></Kpi>
      <Kpi label={last ? `누적 수익률, ${mdk(last.d)} 종가까지` : '누적 수익률'} value={p.cum === null ? '−' : pct(p.cum)} tone={tone(p.cum)}>
        {p.cum === null ? <Tag>{p.unexplained.length ? '입출금을 확인하면 계산해요' : '마감 기록이 이틀 모이면 나와요'}</Tag>
          : gap !== null && <Tag kind={gap >= 0 ? 'r' : 'b'}>코스피보다 {pct(gap).replace('%', '%p')}</Tag>}
      </Kpi>
      <Kpi label="예상 비용 뺀 평가손익" value={`${signed(a.net)}원`} tone={tone(a.net)}>
        {a.net_pct !== null && <Tag kind={a.net > 0 ? 'r' : a.net < 0 ? 'b' : ''}>{pct(a.net_pct)}</Tag>}</Kpi>
      <Kpi label="현금" value={`${won(a.cash)}원`}><Tag>전체의 {a.total ? (a.cash / a.total * 100).toFixed(1) : 0}%</Tag></Kpi>
    </div>
      {movers.length > 0 && <div className="chips">
        <b>{dayWord(state, a.at)} 많이 움직인 보유 종목</b>
        {movers.map(r => <a key={r.symbol} href={`#/stock/${r.symbol}`}>{r.name} <strong className={tone(r.today)}>{signed(r.today!)}원</strong></a>)}
      </div>}
      {a.rows.length > 0 && <p className="note">변동은 지금 가진 수량을 전날 기준가와 견준 값이에요. 오늘 모두 새로 산 종목은 <Term id="avg" />와 견주고, 판 수량의 손익은 들어 있지 않아요.{a.rows.some(r => r.today === null) && ' 기준가를 받지 못한 종목은 뺐어요.'}</p>}
    </section>}

    {data.us && <UsLine us={data.us} total={a?.total ?? null} />}

    {state.todo.length > 0 ? <Card title={`확인할 것 ${state.todo.length}건`}>
      <ul className="todo">{state.todo.map((t, i) => <li key={i}><b>{t.title}</b><span>{t.text}</span></li>)}</ul>
    </Card> : <section className="card slim"><i className="dot" /><b>확인할 것이 없어요</b><span className="sub">자료 받기, 잔고 합계, 거래 제한이 모두 정상이에요</span></section>}

    {data.signals && <Brief b={data.signals} />}

    <div className="g2">
      <Card title="주별 수익" sub="나 vs 코스피" right={<span className="sub">세로 막대는 나, 가로선은 코스피</span>}>
        {p.weekly.length ? <>
          <WeeklyChart weeks={p.weekly} />
          <Table title="숫자로 보기" head={['주', '나', '코스피']} rows={p.weekly.map(w => [`${md(w.from)}~${md(w.to)}`, w.mine === null ? '확인 필요' : pct(w.mine), w.kospi === null ? '−' : pct(w.kospi)])} />
        </> : <p className="empty">마감 기록이 이틀 모이면 보여드려요. 지금은 {p.days}일 있어요.</p>}
      </Card>
      <Card title="보유 종목" sub={<><Term id="avg" /> 대비 손익</>} right={<a className="more" href="#/holdings">자세히</a>}>
        {a?.rows.length ? <HoldingBars account={a} /> : <p className="empty">{a ? '보유한 종목이 없어요.' : '잔고를 받으면 보여드려요.'}</p>}
      </Card>
    </div>
    {!data.signals && <p className="note">5거래일 예측은 모델이 검증을 통과하면 여기에 나와요. <a href="#/model">검증이 어디까지 왔는지 보기</a></p>}
  </>
}

function Brief({ b }: { b: Summary['signals'] & {} }) {
  const day = b.checks.find(c => c.id === 'days')!
  return <Card title={b.current ? `${mdk(b.date)} 모델 선정 종목 ${b.count}개` : '모델 선정 종목'} sub={b.stage === 'OBSERVE' ? `관찰 ${day.value}거래일째, 주문하지 않아요` : undefined}
    right={<a className="more" href="#/signals">자세히</a>}>
    {!b.current ? <p className="empty">오늘 예측이 없어요. 마지막 예측은 {mdk(b.date)}이에요.</p>
      : b.no_buy ? <p className="empty">새로 사지 않는 날이에요. 이유: {b.no_buy}</p>
      : b.rows.length ? <ul className="sig">{b.rows.map(r => <li key={r.symbol}><a href={`#/stock/${r.symbol}`}>{r.name}</a>
        <span>수익 확률 <b>{(r.prob * 100).toFixed(0)}%</b> (평소 {(b.base! * 100).toFixed(0)}%)</span><span>매수 상한 <b>{won(r.cap!)}원</b></span>{nowTag(r, true)}</li>)}</ul>
      : <p className="empty">비용을 넘길 만한 종목이 없어요.</p>}
  </Card>
}
