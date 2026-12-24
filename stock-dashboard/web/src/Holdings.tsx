import type { Holding, Positions, State } from './api'
import { HoldingBars, LineChart, MiniChart } from './charts'
import { eok, md, mdk, pct, signed, tone, won } from './format'
import { dayWord } from './Home'
import { Term, useWord } from './terms'
import { Card, Kpi, Row, Table, Tag } from './ui'
import { UsStocks } from './Us'

const rate = (v: number) => `${+(v * 100).toFixed(3)}%`

export function Holdings({ data, state }: { data: Positions; state: State }) {
  const { account: a, performance: p, costs, expected, us } = data
  if (!a) return <><section className="card"><p className="empty">아직 받은 국내 잔고가 없어요. stockdash watch를 켜면 여기에 나와요.</p></section>{us && <UsStocks us={us} />}</>
  const day = dayWord(state, a.at)
  // 오늘 지금 값은 마감 기록에 아직 없으므로 끝에 붙인다
  const now = { d: a.at.slice(0, 10), v: a.total }
  const equity = [...p.equity.filter(e => e.d < now.d), now]
  const share = a.total ? a.stock / a.total * 100 : 0
  return <>
    <section className="card"><div className="kpi">
      <Kpi label="보유 평가금액" value={`${won(a.stock)}원`}><Tag>{a.rows.length}종목</Tag></Kpi>
      <Kpi label={`${day} 평가 변화`} value={a.today === null ? '−' : `${signed(a.today)}원`} tone={tone(a.today)}>
        {a.today === null ? <Tag>기준가를 아직 받지 못했어요</Tag> : a.stock > a.today && <Tag kind={a.today > 0 ? 'r' : a.today < 0 ? 'b' : ''}>{pct(a.today / (a.stock - a.today))}</Tag>}</Kpi>
      <Kpi label="예상 비용 뺀 평가손익" value={`${signed(a.net)}원`} tone={tone(a.net)}>
        {a.net_pct !== null && <Tag kind={a.net > 0 ? 'r' : a.net < 0 ? 'b' : ''}>{pct(a.net_pct)}</Tag>}</Kpi>
      <Kpi label="비용 빼기 전 손익" value={`${signed(a.rows.reduce((s, h) => s + h.pnl, 0))}원`}><Tag>증권사가 준 값</Tag></Kpi>
    </div></section>

    {a.rows.length ? <div className="g3">{a.rows.map(h => <HoldingCard key={h.symbol} h={h} day={day} exp={expected[h.symbol]} />)}</div>
      : <section className="card"><p className="empty">보유한 종목이 없어요.</p></section>}

    <div className="g2">
      {a.rows.length > 0 && <Card title="종목 비교" sub={<><Term id="avg" /> 대비 손익</>}>
        <HoldingBars account={a} />
        <p className="note">비용은 수수료 {rate(costs.fee)}(살 때와 팔 때), 세금 {rate(costs.tax)}, 불리하게 체결되는 몫 {rate(costs.slippage)}로 어림했어요.</p>
      </Card>}
      <Card title="국내 계좌 평가액" sub={p.seed !== null ? <>{mdk(equity[0]!.d)}부터, <Term id="seed" /> {won(p.seed)}원</> : undefined}>
        {equity.length > 1 ? <>
          <LineChart days={equity.map(e => e.d)} series={[{ name: '', color: '#5546D6', values: equity.map(e => e.v), bold: true }]} height={200}
            label="국내 계좌 평가액 추이" format={v => `${won(v / 1e4)}만`} refLine={p.seed !== null ? { v: p.seed, name: '원금' } : undefined} />
          <Table title="숫자로 보기" head={['날짜', '평가액']} rows={equity.slice(-20).reverse().map(e => [md(e.d), `${won(e.v)}원`])} />
        </> : <p className="empty">마감 기록이 모이면 추이를 보여드려요.</p>}
        <div className="lg"><span><i className="box" style={{ background: 'var(--me)' }} />주식 {share.toFixed(1)}%</span><span><i className="box" style={{ background: '#DCDCE8' }} />현금 {(100 - share).toFixed(1)}%</span></div>
        <div className="split" role="img" aria-label={`주식 ${eok(a.stock)}, 현금 ${eok(a.cash)}`}><i style={{ width: `${share}%` }} /></div>
      </Card>
    </div>
    {us && <UsStocks us={us} />}
  </>
}

function HoldingCard({ h, day, exp }: { h: Holding; day: string; exp: number | undefined }) {
  const word = useWord()
  const own = (id: string) => h.labels.includes(id)
  return <Card title={<a href={`#/stock/${h.symbol}`}>{h.name}</a>} sub={<>{won(h.qty)}주{h.days !== null && `, ${h.days}일째`}</>}>
    <div className="chips"><span className="big">{won(h.price)}원</span>
      {h.diff !== null && h.change !== null && <b className={tone(h.diff)}>{h.diff > 0 ? '▲' : h.diff < 0 ? '▼' : ''} {won(Math.abs(h.diff))}원 ({pct(h.change)})</b>}</div>
    <div className="chips">
      <Tag kind={h.net >= 0 ? 'r' : 'b'}><Term id={own('win') ? 'win' : 'stuck'} /></Tag>
      {h.floor && word('floor') === '층' && <Tag kind="b"><Term id="floor">{h.floor}</Term></Tag>}
      {own('rescue') && <Tag kind="r"><Term id="rescue" /></Tag>}
      {own('surge') && <Tag kind="r">{day} <Term id="surge" /></Tag>}
      {own('plunge') && <Tag kind="b">{day} <Term id="plunge" /></Tag>}
      {h.limits.map(l => <span className="tag warn" key={l}>{l}</span>)}
    </div>
    {h.bars.length > 1 ? <MiniChart h={h} /> : <p className="empty">이 종목의 일봉이 없어요. ETF는 일봉을 모으지 않아요.</p>}
    <div>
      <Row label="비용 뺀 손익"><span className={tone(h.net)}>{h.net_pct !== null && pct(h.net_pct)} {signed(h.net)}원</span></Row>
      <Row label="비용 빼기 전">{signed(h.pnl)}원</Row>
      <Row label={<Term id="even" />}>{h.even_pct === null ? '−' : h.even_pct > 0 ? `${pct(h.even_pct, 1)} 남음` : '이미 넘음'}</Row>
      {h.stop && <Row label={<><Term id="stop" />까지</>}>{pct(h.stop / h.price - 1, 1)}</Row>}
      <Row label={<Term id="avg" />}>{won(h.avg)}원</Row>
      {exp !== undefined && <Row label="앞으로 5일 기대수익률">{pct(exp)}</Row>}
    </div>
  </Card>
}
