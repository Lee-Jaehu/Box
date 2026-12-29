import type { Us } from './api'
import { LineChart, ME } from './charts'
import { hm, isCovered, md, mdk, amt, pct, signed, tone, usd, won } from './format'
import { Term } from './terms'
import { Card, Help, Kpi, Table } from './ui'

const KIND = { MINI: '미니스탁', STOCK: '일반 계좌' } as const
export const usLink = (symbol: string) => `#/stock/us/${encodeURIComponent(symbol)}`
export const shares = (v: number) => amt(`${v.toLocaleString('ko-KR', { maximumFractionDigits: 6 })}주`)

/** S1: 미국 주식 한 줄 */
export function UsLine({ us, total }: { us: Us; total: number | null }) {
  return <section className="strip" aria-label="미국 주식"><b><Term id="mijang" /></b><b>{amt(`${won(us.value_krw)}원`)}</b>
    {us.pct_krw !== null && <b className={tone(us.pct_krw)}>{pct(us.pct_krw)}</b>}
    {total !== null && <span>국내 합산 {amt(`${won(total + us.value_krw)}원`)}</span>}
    <a className="more" href="#/holdings">상세</a></section>
}

/** S4: 미국 주식 목록과 추이 */
export function UsStocks({ us }: { us: Us }) {
  // 더 살 때마다 평가금액이 뛰므로 산 금액을 뺀 손익을 그린다
  const pnl = us.days.map(d => (d.cost === null ? null : d.value - d.cost)), known = pnl.filter(v => v !== null), hidden = isCovered()
  const big = Math.max(0, ...known.map(Math.abs)) >= 1e6
  return <Card title={<Term id="mijang" />} sub={`${mdk(us.at)} ${hm(us.at)} 기준 · 국내 계좌 별도`}>
    <div className="kpi">
      <Kpi label="평가금액" value={amt(`${won(us.value_krw)}원`)}>{amt(usd(us.value))}</Kpi>
      <Kpi label="평가손익 · 환율 반영" value={us.pnl_krw === null ? '−' : amt(`${signed(us.pnl_krw)}원`)} tone={tone(us.pnl_krw)}>{us.pct_krw === null ? '원화 매입금액 미수신' : pct(us.pct_krw)}</Kpi>
      <Kpi label="달러 기준 수익률" value={us.pct === null ? '−' : pct(us.pct)} tone={tone(us.pct)}>환율 변동 제외</Kpi>
      <Kpi label="적용 환율" value={us.rate === null ? '−' : `${us.rate.toLocaleString('ko-KR', { maximumFractionDigits: 2 })}원`}>1달러 · 증권사 제공</Kpi>
    </div>
    {us.rows.length ? <div className="scroll"><table className="list">
      <thead><tr><th>종목</th><th className="w1">수량</th><th>현재가</th><th className="w1">달러 수익률</th><th className="w1">평가금액</th><th>평가손익</th></tr></thead>
      <tbody>{us.rows.map(r => <tr key={r.kind + r.symbol}>
        <th><a href={usLink(r.symbol)}>{r.name}</a> <small>{r.symbol} · {KIND[r.kind]}</small></th>
        <td className="w1">{shares(r.qty)}</td><td>{usd(r.price)}</td>
        <td className={`w1 ${tone(r.pct)}`}>{r.pct === null ? '−' : pct(r.pct)}</td><td className="w1">{amt(`${won(r.value_krw)}원`)}</td>
        <td>{r.pnl_krw === null ? '−' : <b className={tone(r.pnl_krw)}>{amt(`${signed(r.pnl_krw)}원`)}<small className={tone(r.pnl_krw)}>{r.pct_krw === null ? '' : ` ${pct(r.pct_krw)}`}</small></b>}</td></tr>)}</tbody>
    </table></div> : <p className="empty">보유 종목 없음</p>}
    {known.length > 1 && <>
      <h3>평가손익 추이<span className="sub">{hidden ? '매입금액 대비' : '환율 반영 원화'} · 뉴욕 날짜</span></h3>
      <LineChart days={us.days.map(d => d.d)} height={200} label="미국 주식 평가손익 추이" format={v => (hidden ? pct(v, 1) : big ? `${signed(v / 1e4)}만` : signed(v))}
        series={[{ name: '', color: ME, values: hidden ? us.days.map((d, i) => (d.cost ? pnl[i]! / d.cost : null)) : pnl, bold: true }]} refLine={{ v: 0, name: '손익 0' }} />
      <Table head={['뉴욕 날짜', '평가손익', '평가금액', '매입금액']}
        rows={us.days.map((d, i) => [md(d.d), pnl[i] === null ? '−' : amt(`${signed(pnl[i]!)}원`), amt(`${won(d.value)}원`), d.cost === null ? '−' : amt(`${won(d.cost)}원`)]).slice(-20).reverse()} />
    </>}
    <p className="note">세금·수수료 차감 전 · 실현손익 제외</p>
    <Help title="수신 기준">10분 간격 수신, 국내 장중 중단. 간밤 체결분은 오전 8시 45분경 확정.</Help>
  </Card>
}
