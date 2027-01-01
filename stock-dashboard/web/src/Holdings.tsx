import { Fragment, useState, type ReactNode } from 'react'
import type { Account, Holding, Positions, State } from './api'
import { LineChart, ME, MiniChart, Spark } from './charts'
import { eok, isCovered, md, mdk, amt, pct, pp, signed, tone, won } from './format'
import { dayWord } from './Home'
import { load, keep } from './saved'
import { Term, useWord } from './terms'
import { Card, Help, Icon, Kpi, Row, Table, Tag } from './ui'
import { UsStocks } from './Us'

const rate = (v: number) => `${+(v * 100).toFixed(3)}%`

export function Holdings({ data, state }: { data: Positions; state: State }) {
  const { account: a, performance: p, costs, expected, us } = data
  if (!a) return <><p className="empty">국내 잔고 미수신 · <a href="#/sources">데이터 상태</a></p>{us && <UsStocks us={us} />}</>
  const day = dayWord(state, a.at), before = a.rows.reduce((s, h) => s + h.pnl, 0)
  // 오늘 지금 값은 마감 기록에 아직 없으므로 끝에 붙인다
  const now = { d: a.at.slice(0, 10), v: a.total }
  const equity = [...p.equity.filter(e => e.d < now.d), now]
  const hidden = isCovered(), base = p.seed ?? equity[0]!.v   // 숨기면 금액 대신 원금 대비 변동률로 그린다
  const share = a.total ? a.stock / a.total * 100 : 0
  return <>
    <section className="card bare"><div className="kpi">
      <Kpi label="주식 평가금액" value={amt(`${won(a.stock)}원`)}>{a.rows.length}종목 · 비중 {share.toFixed(1)}%</Kpi>
      <Kpi label={`${day} 변동`} value={a.today === null ? '−' : amt(`${signed(a.today)}원`)} tone={tone(a.today)}>{a.today === null ? '전일 기준가 미수신' : a.stock > a.today ? pct(a.today / (a.stock - a.today)) : null}</Kpi>
      <Kpi label="평가손익 · 비용 차감" value={amt(`${signed(a.net)}원`)} tone={tone(a.net)}>{a.net_pct !== null && pct(a.net_pct)}</Kpi>
      <Kpi label="평가손익 · 비용 차감 전" value={amt(`${signed(before)}원`)} tone={tone(before)}>증권사 제공</Kpi>
    </div></section>

    <section className="card">
      {a.rows.length ? <List a={a} day={day} expected={expected} /> : <p className="empty">보유 종목 없음</p>}
      <Help>비용은 매매 수수료 {rate(costs.fee)}(매수·매도 각각), 거래세 {rate(costs.tax)}, 체결 오차 {rate(costs.slippage)}로 추정. 비중은 국내 계좌 평가액 기준.</Help>
    </section>

    <Card title="국내 계좌 평가액" sub={p.seed !== null ? <>{mdk(equity[0]!.d)}~ · <Term id="seed" /> {amt(`${won(p.seed)}원`)}</> : undefined}>
      {equity.length > 1 ? <>
        <LineChart days={equity.map(e => e.d)} series={[{ name: '', color: ME, values: equity.map(e => (hidden ? e.v / base - 1 : e.v)), bold: true }]} height={220}
          label="국내 계좌 평가액 추이" format={v => (hidden ? pct(v, 1) : `${won(v / 1e4)}만`)} exact={v => (hidden ? pct(v) : `${won(v)}원`)} refLine={p.seed !== null ? { v: hidden ? 0 : p.seed, name: '원금' } : undefined} />
        <Table head={['날짜', '평가액']} rows={equity.slice(-20).reverse().map(e => [md(e.d), amt(`${won(e.v)}원`)])} />
      </> : <p className="empty">마감 기록 2일 필요</p>}
      <div className="split" role="img" aria-label={`주식 ${amt(eok(a.stock))}, 현금 ${amt(eok(a.cash))}`}><i style={{ width: `${share}%` }} /></div>
      <div className="lg"><span><i className="box" style={{ background: ME }} />주식 {share.toFixed(1)}%</span><span><i className="box" style={{ background: 'var(--band2)' }} />현금 {(100 - share).toFixed(1)}%</span></div>
    </Card>
    {us && <UsStocks us={us} />}
  </>
}

type Col = { id: string; name: string; by: (h: Holding) => number | null; cell: (h: Holding) => ReactNode; total?: (a: Account) => ReactNode; on?: string }
const SORT = 'stockdash.hold'

/** 증권사 잔고처럼 한 줄에 한 종목. 제목을 누르면 정렬하고, 화살표를 누르면 나머지 값과 차트가 열린다 */
function List({ a, day, expected }: { a: Account; day: string; expected: Positions['expected'] }) {
  const [[by, down], setSort] = useState<[string, boolean]>(() => { const [id = 'value', way] = (load(SORT) ?? 'value,down').split(','); return [id, way !== 'up'] })
  const [open, setOpen] = useState<string | null>(null)
  const part = (h: Holding) => a.total ? h.value / a.total : 0
  const cols: Col[] = [
    { id: 'change', name: '현재가', by: h => h.change, cell: h => <>{won(h.price)}<small className={tone(h.change)}>{h.change === null ? '−' : pct(h.change)}</small></> },
    { id: 'bars', name: '추이', by: h => (h.bars.length > 1 ? h.price / h.bars[0]!.c : null), cell: h => <Spark bars={h.bars} />, on: 'w2' },
    { id: 'today', name: `${day} 변동`, by: h => h.today, cell: h => <span className={tone(h.today)}>{h.today === null ? '−' : amt(signed(h.today))}</span>, total: x => <span className={tone(x.today)}>{x.today === null ? '−' : amt(signed(x.today))}</span>, on: 'w1' },
    { id: 'qty', name: '수량', by: h => h.qty, cell: h => amt(won(h.qty)), on: 'w1' },
    { id: 'avg', name: '평균 매입가', by: h => h.avg, cell: h => won(h.avg), on: 'w1' },
    { id: 'value', name: '평가금액', by: h => h.value, cell: h => <>{amt(won(h.value))}<small>{(part(h) * 100).toFixed(1)}%</small></>, total: x => amt(won(x.stock)), on: 'w1' },
    { id: 'exp', name: '5일 기대', by: h => expected[h.symbol] ?? null, cell: h => (expected[h.symbol] === undefined ? '−' : pct(expected[h.symbol]!)), on: 'w2' },
    { id: 'net', name: '평가손익', by: h => h.net_pct, cell: h => <b className={tone(h.net)}>{amt(signed(h.net))}<small className={tone(h.net)}>{h.net_pct === null ? '−' : pct(h.net_pct)}</small></b>, total: x => <span className={tone(x.net)}>{amt(signed(x.net))}</span> },
  ]
  const col = cols.find(c => c.id === by) ?? cols[5]!, last = down ? -Infinity : Infinity
  const rows = [...a.rows].sort((x, y) => { const p = col.by(x) ?? last, q = col.by(y) ?? last; return p === q ? 0 : (down ? q - p : p - q) || 0 })
  const sort = (id: string) => { const way = id === col.id ? !down : true; keep(SORT, `${id},${way ? 'down' : 'up'}`); setSort([id, way]) }
  return <div className="scroll"><table className="list hold">
    <thead><tr><th>종목</th>{cols.map(c => <th key={c.id} className={c.on} aria-sort={c === col ? (down ? 'descending' : 'ascending') : undefined}>
      <button onClick={() => sort(c.id)}>{c.name}{c === col && <Icon name={down ? 'down' : 'up'} />}</button></th>)}</tr></thead>
    <tbody>{rows.map(h => <Fragment key={h.symbol}>
      <tr><th><div><button className="icon" aria-label={`${h.name} 상세`} aria-expanded={open === h.symbol} onClick={() => setOpen(open === h.symbol ? null : h.symbol)}><Icon name="next" /></button>
        <span><a href={`#/stock/${h.symbol}`}>{h.name}</a> <Labels h={h} /></span></div></th>{cols.map(c => <td key={c.id} className={c.on}>{c.cell(h)}</td>)}</tr>
      {open === h.symbol && <tr className="open"><td colSpan={cols.length + 1}><More h={h} exp={expected[h.symbol]} day={day} part={part(h)} /></td></tr>}
    </Fragment>)}</tbody>
    {rows.length > 1 && <tfoot><tr><th>합계</th>{cols.map(c => <td key={c.id} className={c.on}>{c.total?.(a)}</td>)}</tr></tfoot>}
  </table></div>
}

/** 표에서는 그냥 지나치면 안 되는 것만 붙인다 */
function Labels({ h }: { h: Holding }) {
  return <>{h.labels.includes('surge') && <Tag kind="r"><Term id="surge" /></Tag>}{h.labels.includes('plunge') && <Tag kind="b"><Term id="plunge" /></Tag>}{h.limits.map(l => <Tag kind="warn" key={l}>{l}</Tag>)}</>
}

function More({ h, exp, day, part }: { h: Holding; exp: number | undefined; day: string; part: number }) {
  const word = useWord()
  return <div className="pair half">
    {h.bars.length > 1 ? <MiniChart h={h} /> : <p className="empty">일봉 없음 · ETF는 일봉 미수집</p>}
    <div>
      <div className="chips">{h.labels.includes('rescue') && <Tag kind="r"><Term id="rescue" /></Tag>}{h.floor && word('floor') === '층' && <Tag kind="b"><Term id="floor">{h.floor}</Term></Tag>}</div>
      <Row label="보유 수량">{amt(`${won(h.qty)}주`)}{h.days !== null && ` · ${h.days}거래일째`}</Row>
      <Row label={<Term id="avg" />}>{won(h.avg)}원</Row>
      <Row label="비중">{(part * 100).toFixed(1)}%</Row>
      <Row label={`${day} 변동`}><span className={tone(h.today)}>{h.today === null ? '전일 기준가 미수신' : amt(`${signed(h.today)}원`)}</span></Row>
      <Row label="평가손익 · 비용 차감 전">{amt(`${signed(h.pnl)}원`)}</Row>
      <Row label={<Term id="even" />}>{h.even_pct === null ? '−' : h.even_pct > 0 ? pct(h.even_pct, 1) : '도달'}</Row>
      {h.stop && <Row label={<><Term id="stop" /> {won(h.stop)}원</>}>{pp(h.stop / h.price - 1, 1).replace('%p', '%')}</Row>}
      {exp !== undefined && <Row label="5거래일 기대수익률">{pct(exp)}</Row>}
    </div>
  </div>
}
