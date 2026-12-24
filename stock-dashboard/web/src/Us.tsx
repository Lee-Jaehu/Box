import type { Us } from './api'
import { LineChart } from './charts'
import { hm, md, mdk, pct, signed, tone, usd, won } from './format'
import { Term } from './terms'
import { Card, Kpi, Table, Tag } from './ui'

const KIND = { MINI: '미니스탁', STOCK: '일반 계좌' } as const
export const usLink = (symbol: string) => `#/stock/us/${encodeURIComponent(symbol)}`
export const shares = (v: number) => `${v.toLocaleString('ko-KR', { maximumFractionDigits: 6 })}주`
export const kind = (v: number | null) => (!v ? '' : v > 0 ? 'r' : 'b')

/** S1: 미국 주식 한 줄 */
export function UsLine({ us, total }: { us: Us; total: number | null }) {
  return <section className="card slim"><b><Term id="mijang" /></b><b>{won(us.value_krw)}원</b>
    {us.pct_krw !== null && <Tag kind={kind(us.pct_krw)}>{pct(us.pct_krw)}</Tag>}
    {total !== null && <span className="sub">국내와 합치면 {won(total + us.value_krw)}원</span>}
    <a className="more" href="#/holdings">자세히</a></section>
}

/** S4: 미국 주식 목록과 추이 */
export function UsStocks({ us }: { us: Us }) {
  // 더 살 때마다 평가금액이 뛰므로 산 금액을 뺀 손익을 그린다
  const pnl = us.days.map(d => (d.cost === null ? null : d.value - d.cost)), known = pnl.filter(v => v !== null)
  const big = Math.max(0, ...known.map(Math.abs)) >= 1e6
  return <Card title={<Term id="mijang" />} sub={`${mdk(us.at)} ${hm(us.at)} 기준, 위의 국내 금액과 따로 계산해요`}>
    <div className="kpi">
      <Kpi label="평가금액" value={`${won(us.value_krw)}원`}><Tag>{usd(us.value)}</Tag></Kpi>
      <Kpi label="손익, 환율까지 계산" value={us.pnl_krw === null ? '−' : `${signed(us.pnl_krw)}원`} tone={tone(us.pnl_krw)}>
        {us.pct_krw === null ? <Tag>원화로 산 금액을 받지 못했어요</Tag> : <Tag kind={kind(us.pct_krw)}>{pct(us.pct_krw)}</Tag>}</Kpi>
      <Kpi label="달러로만 본 수익률" value={us.pct === null ? '−' : pct(us.pct)} tone={tone(us.pct)}><Tag>환율 변화 뺌</Tag></Kpi>
      <Kpi label="1달러" value={us.rate === null ? '−' : `${us.rate.toLocaleString('ko-KR', { maximumFractionDigits: 2 })}원`}><Tag>증권사가 준 환율</Tag></Kpi>
    </div>
    {us.rows.length ? <div className="scroll"><table className="list">
      <thead><tr><th>종목</th><th className="wide">수량</th><th>지금 가격</th><th className="wide">달러 수익률</th><th className="wide">평가금액</th><th>손익</th></tr></thead>
      <tbody>{us.rows.map(r => <tr key={r.kind + r.symbol}>
        <th><a href={usLink(r.symbol)}>{r.name}</a> <small>{r.symbol}, {KIND[r.kind]}</small></th>
        <td className="wide">{shares(r.qty)}</td><td>{usd(r.price)}</td>
        <td className="wide"><span className={tone(r.pct)}>{r.pct === null ? '−' : pct(r.pct)}</span></td><td className="wide">{won(r.value_krw)}원</td>
        <td>{r.pnl_krw === null ? '−' : <b className={tone(r.pnl_krw)}>{signed(r.pnl_krw)}원</b>}</td></tr>)}</tbody>
    </table></div> : <p className="empty">보유한 미국 주식이 없어요.</p>}
    {known.length > 1 && <>
      <h3>손익 추이<span className="sub">환율까지 계산한 원화, 뉴욕 날짜</span></h3>
      <LineChart days={us.days.map(d => d.d)} height={200} label="미국 주식 손익 추이" format={v => (big ? `${signed(v / 1e4)}만` : signed(v))}
        series={[{ name: '', color: '#5546D6', values: pnl, bold: true }]} refLine={{ v: 0, name: '본전' }} />
      <Table title="숫자로 보기" head={['뉴욕 날짜', '손익', '평가금액', '산 금액']}
        rows={us.days.map((d, i) => [md(d.d), pnl[i] === null ? '−' : `${signed(pnl[i]!)}원`, `${won(d.value)}원`, d.cost === null ? '−' : `${won(d.cost)}원`]).slice(-20).reverse()} />
    </>}
    <p className="note">세금과 수수료는 빼지 않았고, 이미 판 종목의 손익은 들어가지 않아요. 10분마다 새로 받고 국내 장이 열린 동안에는 쉬어요. 간밤에 사고판 것은 아침 8시 45분쯤 확정돼요.</p>
  </Card>
}
