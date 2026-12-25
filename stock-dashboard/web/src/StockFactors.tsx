import { usePoll, type StockFactors as Data } from './api'
import { DOWN, UP } from './charts'
import { factorLink, MarkTag, step } from './Factors'
import { mdk, pct, pp } from './format'
import { Basis, Card, Fail, Help } from './ui'

/** 요인이 움직인 폭. 금리는 %p로 적는다 */
export const moved = (p: { move: number; diff: boolean }) => (p.diff ? pp(p.move / 100) : pct(p.move))

/** S7 6번: 마지막 거래일의 변동을 나눈 값과, 확인된 요인이 이 종목을 얼마나 움직이는지 */
export function StockFactors({ symbol }: { symbol: string }) {
  const got = usePoll<Data>(`/api/symbols/${symbol}/factors`, 300), d = got.data
  if (!d || d.status !== 'OK') return <Fail got={got} what="요인 분석" />
  return <><Fail got={got} what="요인 분석" /><div className="g2">{d.day && <Split d={d} day={d.day} />}<Sensitive d={d} /></div></>
}

/** 더하면 실제 변동이 되는 값들. 가운데가 0이다 */
export function Parts({ rows, total }: { rows: { name: string; sub: string; v: number }[]; total?: number }) {
  const lim = Math.max(0.001, ...rows.map(r => Math.abs(r.v)))
  return <div>{rows.map(r => <div className="inf why" key={r.name}><span>{r.name}{r.sub && <small>{r.sub}</small>}</span>
    <div className="trk"><i style={{ left: `${r.v >= 0 ? 50 : 50 - Math.abs(r.v) / lim * 50}%`, width: `${Math.abs(r.v) / lim * 50}%`, background: r.v >= 0 ? UP : DOWN }} /><u className="mid" /></div><b>{pct(r.v)}</b></div>)}
    {total !== undefined && <div className="inf why all"><b>합계</b><span /><b>{pct(total)}</b></div>}</div>
}

function Split({ d, day }: { d: Data; day: NonNullable<Data['day']> }) {
  const rows = [{ name: '시장', sub: `${day.market.name} ${pct(day.market.move)}`, v: day.market.effect },
    ...day.parts.map(p => ({ name: p.name, sub: moved(p), v: p.effect })),
    ...(day.group === null ? [] : [{ name: '업종', sub: d.group!, v: day.group }]), { name: '미설명 변동', sub: day.group === null ? '업종 포함' : '', v: day.rest }]
  return <Card title="변동 요인 분해" sub={mdk(day.d)} right={<Basis kind="est" />}>
    <Parts rows={rows} total={day.ret} />
    {day.odd && <p className="warnbar">미설명 변동이 평소의 2배 초과 · 공시와 뉴스 확인 필요</p>}
    {day.missing.length > 0 && <p className="note">{day.missing.join(', ')} 미발표 · 미설명 변동에 포함</p>}
    <Help>확인된 관계의 크기로 나눈 값이며 변동의 원인을 뜻하지 않습니다. 미설명 변동의 평소 크기는 하루 {(day.usual * 100).toFixed(1)}%.</Help>
  </Card>
}

function Sensitive({ d }: { d: Data }) {
  return <Card title="요인 민감도" sub={d.group ? `${d.group} · 최근 500거래일` : '업종 정보 없음 · 시장만 계산'} right={<Basis kind="est" />}>
    <div className="scroll"><table className="list"><thead><tr><th>요인</th><th>변화폭</th><th>추정 등락률</th><th>검증</th></tr></thead><tbody>
      <tr><th>시장</th><td>+1%</td><td><b>{pct(d.market!.beta / 100)}</b></td><td><span className="sub">지수</span></td></tr>
      {d.drivers.map(x => <tr key={x.id}><th>{x.hypo ? <a href={factorLink(x.hypo)}>{x.name}</a> : x.name}</th><td>{step(x)}</td>
        <td><b data-tip={`오차 ±${(x.err * 100).toFixed(2)}%p${x.via_market ? `\n시장 경유 ${pct(x.via_market)}` : ''}${x.own ? `\n종목 고유 ${pct(x.own)}` : ''}`} tabIndex={0}>{pct(x.effect)}</b></td><td><MarkTag mark={x.mark} /></td></tr>)}</tbody></table></div>
    {!d.drivers.length && <p className="note">이 업종에서 확인된 요인 없음</p>}
    {d.events.length > 0 && <><h3>유사 공시 이후 평균</h3><ul className="moved">{d.events.map((e, i) => <li key={i}><a href={factorLink(e.id)}>{mdk(e.d)} {e.name}</a><span>{e.n.toLocaleString('ko-KR')}건</span>
      <small>{e.day !== null && `당일~익일 시장 대비 ${pct(e.day, 1)} · `}이후 20거래일 {pct(e.after.b, 1)}{!e.passed && ' (유의하지 않음)'}</small></li>)}</ul></>}
    <Help>과거에 함께 움직인 정도이며 원인이나 앞으로의 수익률을 뜻하지 않습니다. 종목별 값은 오차가 커서 업종 평균 쪽으로 보정합니다. <a href="#/factors">영향 요인</a></Help>
  </Card>
}
