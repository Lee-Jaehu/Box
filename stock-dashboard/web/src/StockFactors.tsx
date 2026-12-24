import { usePoll, type StockFactors as Data } from './api'
import { factorLink, MarkTag, pct, step } from './Factors'
import { josa, mdk } from './format'
import { Card } from './ui'

const UP = '#C92A34', DOWN = '#1561C9'

/** S7 6번: 마지막 거래일의 움직임을 나누고, 확인된 요소가 이 종목을 얼마나 움직이는지 */
export function StockFactors({ symbol }: { symbol: string }) {
  const { data: d, error } = usePoll<Data>(`/api/symbols/${symbol}/factors`, 300)
  if (error) return <p className="warnbar" role="alert">요인 분석을 갱신하지 못했습니다. {error}</p>
  if (!d || d.status !== 'OK') return null
  return <div className="g2">{d.day && <Split d={d} day={d.day} />}<Sensitive d={d} /></div>
}

function Split({ d, day }: { d: Data; day: NonNullable<Data['day']> }) {
  const rows = [{ name: '시장', sub: `${day.market.name} ${pct(day.market.move)}`, v: day.market.effect },
    ...day.parts.map(p => ({ name: p.name, sub: p.diff ? `${p.move > 0 ? '+' : p.move < 0 ? '−' : ''}${Math.abs(p.move).toFixed(2)}%p` : pct(p.move), v: p.effect })),
    ...(day.group === null ? [] : [{ name: '같은 업종', sub: d.group!, v: day.group }]), { name: '모델이 설명하지 못한 부분', sub: day.group === null ? '업종 몫 포함' : '', v: day.rest }]
  const lim = Math.max(0.001, ...rows.map(r => Math.abs(r.v)))
  return <Card title={`${mdk(day.d)} 움직임 나누기`} sub={`모두 더하면 ${pct(day.ret)}`}>
    <div>{rows.map(r => <div className="inf why" key={r.name}><span>{r.name}{r.sub && <small>{r.sub}</small>}</span>
      <div className="trk"><i style={{ left: `${r.v >= 0 ? 50 : 50 - Math.abs(r.v) / lim * 50}%`, width: `${Math.abs(r.v) / lim * 50}%`, background: r.v >= 0 ? UP : DOWN }} /><u className="mid" /></div><b>{pct(r.v)}</b></div>)}</div>
    {day.odd && <p className="warnbar">모델이 설명하지 못한 부분이 평소의 두 배를 넘어요. 공시나 뉴스를 확인해 보세요.</p>}
    <p className="note">평소 모델이 설명하지 못한 부분은 하루 {(day.usual * 100).toFixed(1)}% 안팎이에요. 확인된 관계의 크기대로 나눈 값이고, 움직인 원인이라는 뜻은 아니에요.{day.missing.length > 0 && ` ${day.missing.join(', ')}${josa(day.missing[day.missing.length - 1]!, '은', '는')} 아직 발표 전이라 모델이 설명하지 못한 부분에 들어 있어요.`}</p>
  </Card>
}

function Sensitive({ d }: { d: Data }) {
  return <Card title="과거 데이터로 추정한 민감도" sub={d.group ? `${d.group} 업종, 최근 500거래일` : '업종을 몰라 시장만 봐요'} right={<a className="more" href="#/factors">모두 보기</a>}>
    <div className="scroll"><table className="list"><thead><tr><th>요소</th><th>요인 변화폭</th><th>추정 등락률</th><th>상태</th></tr></thead><tbody>
      <tr><th>시장</th><td>+1%</td><td><b>{pct(d.market!.beta / 100)}</b></td><td><span className="sub">지수</span></td></tr>
      {d.drivers.map(x => <tr key={x.id}><th>{x.hypo ? <a href={factorLink(x.hypo)}>{x.name}</a> : x.name}</th><td>{step(x)}</td>
        <td><b data-tip={`오차 ±${(x.err * 100).toFixed(2)}%p${x.via_market ? `\n시장을 거친 몫 ${pct(x.via_market)}` : ''}${x.own ? `\n이 종목의 몫 ${pct(x.own)}` : ''}`} tabIndex={0}>{pct(x.effect)}</b></td><td><MarkTag mark={x.mark} /></td></tr>)}</tbody></table></div>
    {!d.drivers.length && <p className="note">이 업종에서는 확인된 시장 요소가 아직 없어요.</p>}
    {d.events.length > 0 && <><h3>최근 공시와 같은 공시 뒤의 평균</h3><ul className="moved">{d.events.map((e, i) => <li key={i}><a href={factorLink(e.id)}>{mdk(e.d)} {e.name}</a>
      <small>다른 종목 {e.n.toLocaleString('ko-KR')}건은 {e.day !== null && `당일과 다음 날 시장보다 평균 ${pct(e.day, 1)}, `}그 뒤 20거래일에 {pct(e.after.b, 1)}.{!e.passed && ' 뒤의 값은 우연과 구별되지 않아요.'}</small></li>)}</ul></>}
    <p className="note">과거 통계적 관계이며 원인이나 미래 수익률을 뜻하지 않습니다. 종목 하나의 값은 오차가 커서 같은 업종의 평균 쪽으로 당겨 놓았어요.</p>
  </Card>
}
