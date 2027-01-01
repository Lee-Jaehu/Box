import { Fragment, useRef, useState } from 'react'
import { usePoll, type SpotPage, type SpotRow, type SpotState, type SpotSum } from './api'
import { AXIS, BG, GRID, INK, ME, ticks } from './charts'
import { hm, mdk, pct, pp, tone, won } from './format'
import { Card, Fail, Help, Seg, Sized, Tag, Wait } from './ui'

const p1 = (v: number) => `${(v * 100).toFixed(1)}%`
const times = (v: number) => `${v < 10 ? v.toFixed(1) : Math.round(v)}배`
const STATE: Record<SpotState, { name: string; kind: '' | 'ok' | 'warn' }> = { none: { name: '판정 전', kind: '' }, few: { name: '표본 부족', kind: '' }, wait: { name: '기준 미달', kind: '' }, pass: { name: '기준 통과', kind: 'ok' }, stop: { name: '최근 부진', kind: 'warn' } }
const FIRST = 15

export function SpotPageView() {
  const got = usePoll<SpotPage>('/api/surge/spot', 30, 300), d = got.data
  if (!d) return <Wait got={got} what="장중 감지 자료" />
  return <><Fail got={got} what="장중 감지 자료" /><Today d={d} />{d.day && <Record d={d} />}<Basics d={d} /></>
}

function Today({ d }: { d: SpotPage }) {
  const [picked, pick] = useState<string | null>(null), [all, setAll] = useState(false), detail = useRef<HTMLDivElement>(null)
  const on = d.rows.find(r => r.symbol === picked) ?? d.rows[0], done = !!d.day && d.rows.some(r => r.hits.some(h => h.score)), told = d.rules.some(r => r.state === 'pass')
  const choose = (symbol: string) => {
    pick(symbol)
    requestAnimationFrame(() => { const at = detail.current; if (at && at.getBoundingClientRect().top > innerHeight - 160) at.scrollIntoView() })
  }
  const groups = ([['급등 전 징후', true], ['급등 진행', false]] as const).map(([name, early]) => ({ name, rows: d.rows.filter(r => r.early === early) }))
  return <Card className="bare" title="장중 감지" sub={d.day && `${mdk(d.day)}${d.at ? ` ${hm(d.at)} 기준` : ''} · ${won(d.targets)}종목 조회`}>
    {d.stopped && <p className="warnbar" role="alert">장중 조회 중단{d.today && d.at ? ` · 마지막 조회 ${hm(d.at)}` : ''}</p>}
    <p className="note">주문 신호 아님 · {told ? '알림은 기준을 통과한 조건의 건수만 발송' : '기준을 통과한 조건이 없어 알림 없이 기록만 저장'}</p>
    {!d.day ? <p className="empty">기록 없음 · 장중 1분마다 조회 후 저장</p> : !on ? <p className="empty">감지한 종목 없음</p> : <div className="pair">
      <div className="scroll"><table className="list"><thead><tr><th>종목</th><th>감지 시각</th><th data-tip="감지한 가격부터 마지막 조회 가격까지">감지 후</th><th className="w1" data-tip="전일 종가 대비">등락률</th>
        <th className="w1" data-tip="감지 직전 10분의 거래대금. 같은 시각 전 종목의 중앙값이 1배">10분 거래</th></tr></thead>
        {groups.filter(g => g.rows.length).map(g => <tbody key={g.name}><tr className="grp"><th colSpan={5} scope="rowgroup">{g.name} <small>{g.rows.length}종목</small></th></tr>
          {(all ? g.rows : g.rows.slice(0, FIRST)).map(r => <tr key={r.symbol} className={r === on ? 'on' : ''}><th><button aria-pressed={r === on} onClick={() => choose(r.symbol)}>{r.name}</button> <small>{r.hits.map(h => rule(d, h.rule).name).join(' → ')}</small></th>
            <td>{hm(r.hits[0]!.at)}</td><td className={tone(r.since)}><b>{pct(r.since)}</b></td><td className={`w1 ${tone(r.change)}`}>{pct(r.change)}</td><td className="w1">{times(r.hits[0]!.burst)}</td></tr>)}</tbody>)}</table>
        {!all && groups.some(g => g.rows.length > FIRST) && <button className="lk" onClick={() => setAll(true)}>{groups.reduce((n, g) => n + Math.max(0, g.rows.length - FIRST), 0)}종목 더 보기</button>}</div>
      <div ref={detail}><Detail r={on} d={d} done={done} /></div>
    </div>}
  </Card>
}

const rule = (d: SpotPage, id: string) => d.rules.find(r => r.id === id) ?? { name: id }

function Detail({ r, d, done }: { r: SpotRow; d: SpotPage; done: boolean }) {
  const h = r.hits[0]!, s = h.score
  return <section className="stack tight" aria-label={`${r.name} 상세`}>
    <div className="head"><h3>{r.name}<span className="sub">{r.symbol}</span></h3><a className="more" href={`#/stock/${r.symbol}`}>종목 화면</a></div>
    <DayPath r={r} d={d} />
    <ul className="moved">{r.hits.map(x => <li key={x.rule}><span>{hm(x.at)} {rule(d, x.rule).name}</span><small>{won(x.price)}원 · 등락률 <span className={tone(x.ret)}>{pct(x.ret)}</span></small></li>)}</ul>
    <dl className="vals"><div><dt data-tip="같은 시각 전 종목의 중앙값이 1배">10분 거래 배수</dt><dd>{times(h.burst)}</dd></div><div><dt data-tip="개장부터 감지까지. 같은 시각 전 종목의 중앙값이 1배">당일 거래 배수</dt><dd>{times(h.times)}</dd></div>
      <div><dt data-tip="시장 중앙값을 뺀 등락률 ÷ 이 종목의 평소 변동폭. 같은 시각 전 종목의 흩어진 정도가 1">가격 배수</dt><dd>{h.push.toFixed(1).replace('-', '−')}</dd></div><div><dt>시장 중앙값</dt><dd className={tone(h.market)}>{pct(h.market)}</dd></div></dl>
    {done && s && (s.net === undefined ? <p className="note">채점 제외 · {s.state}</p> : <dl className="vals"><div><dt data-tip="감지 후 첫 5분 시세에 매수, 종가 매도. 비용 차감">종가 매도 수익률</dt><dd className={tone(s.net)}>{pct(s.net)}</dd></div>
      <div><dt data-tip="같은 시각에 산 전 종목 평균과의 차이. 비용 차감">전 종목 대비</dt><dd className={tone(s.edge)}>{pp(s.edge!)}</dd></div><div><dt>최대 상승</dt><dd>{pct(s.high!, 1)}</dd></div><div><dt>최대 하락</dt><dd>{pct(s.low!, 1)}</dd></div></dl>)}
  </section>
}

/** 개장부터 마감까지의 자리에 5분마다의 등락률을 잇고, 감지한 순간에 점을 찍는다 */
function DayPath({ r, d }: { r: SpotRow; d: SpotPage }) {
  const H = 200, from = Date.parse(d.opened!), whole = Date.parse(d.closed!) - from
  const pts = r.path.flatMap((v, i) => v === null ? [] : [[(Date.parse(d.times[i]!) - from) / whole, v] as [number, number]])
  return <Sized height={H} label={`${r.name} 장중 등락률. ${r.hits.map(h => `${hm(h.at)} ${rule(d, h.rule).name}`).join(', ')}`}>{W => {
    const left = 54, right = 58, base = H - 26, vals = [0, ...pts.map(p => p[1]), ...r.hits.map(h => h.ret)], room = Math.max(0.004, (Math.max(...vals) - Math.min(...vals)) * 0.1)
    const hi = Math.max(...vals) + room, lo = Math.min(...vals) - room, x = (t: number) => left + Math.min(1, t) * (W - left - right), y = (v: number) => 10 + (hi - v) / (hi - lo) * (base - 14), end = pts.at(-1)
    const hours = Array.from({ length: Math.floor(whole / 5_400_000) + 1 }, (_, i) => i * 5_400_000 / whole)
    return <>
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left} x2={W - right} y1={y(v)} y2={y(v)} stroke={Math.abs(v) < 1e-9 ? AXIS : GRID} /><text x={0} y={y(v) + 4}>{pct(v, 1)}</text></Fragment>)}
      <path d={pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('')} fill="none" stroke={INK} strokeWidth={2} strokeLinejoin="round" />
      {r.hits.map(h => <circle key={h.rule} cx={x((Date.parse(h.at) - from) / whole)} cy={y(h.ret)} r={5} fill={ME} stroke={BG} strokeWidth={2} />)}
      {end && <text x={Math.min(x(end[0]) + 8, W - right + 8)} y={y(end[1]) + 4} className="k">{pct(end[1])}</text>}
      {hours.map(t => <text key={t} x={x(t)} y={H - 6} textAnchor="middle">{hm(new Date(from + t * whole + 9 * 3_600_000).toISOString())}</text>)}
      {pts.map((p, i) => { const near = r.hits.filter(h => Math.abs((Date.parse(h.at) - from) / whole - p[0]) < 150_000 / whole)
        return <rect key={i} x={x(p[0]) - 3} y={0} width={Math.max(4, (W - left - right) * 300_000 / whole)} height={base} fill="transparent" data-tip={[`${hm(d.times[r.path.findIndex((_, k) => (Date.parse(d.times[k]!) - from) / whole === p[0])]!)}  ${pct(p[1])}`, ...near.map(h => `${hm(h.at)} ${rule(d, h.rule).name}`)].join('\n')} /> })}
    </>
  }}</Sized>
}

function Record({ d }: { d: SpotPage }) {
  const [kind, setKind] = useState<'live' | 'past'>('live'), past = kind === 'past' && d.sums.past, sums = past || d.sums.live
  return <Card title="조건별 성적" sub={past ? `${mdk(d.past!.since)}~${mdk(d.past!.until)}, ${d.past!.n}거래일의 지난 분봉` : d.since ? `${mdk(d.since)}부터 ${d.days}거래일 기록 · 다음 판정까지 ${d.left}거래일` : '채점한 날 없음'}
    right={d.sums.past && <Seg label="기록 종류" items={[['live', '장중 기록'], ['past', '과거 재현']]} value={kind} pick={setKind} />}>
    <div className="scroll"><table className="list"><thead><tr><th>감지 조건</th><th>채점</th><th data-tip="감지 후 첫 5분 시세에 매수, 종가 매도. 비용 차감">평균 수익률</th><th data-tip="같은 시각에 산 전 종목 평균과의 차이. 비용 차감. ±는 95% 오차">전 종목 대비</th>
      <th className="w1" data-tip="매수 후 종가까지 5% 이상 오른 적이 있는 비율. 괄호는 같은 시각 전 종목">5% 상승</th><th className="w1" data-tip="매수 후 종가까지 5% 이상 내린 적이 있는 비율. 괄호는 같은 시각 전 종목">5% 하락</th>
      <th className="w1" data-tip="감지부터 5% 상승까지 걸린 시간의 중앙값">상승까지</th><th className="w1" data-tip="매수 후 가장 유리했던 가격까지의 평균 (MFE)">최대 상승</th><th className="w1" data-tip="매수 후 가장 불리했던 가격까지의 평균 (MAE)">최대 하락</th>{!past && <th>판정</th>}</tr></thead>
      <tbody>{d.rules.map(r => <tr key={r.id}><th>{r.name} <small>{r.early ? '급등 전 징후' : '급등 후'}</small></th><Sum s={sums[r.id]!} d={d} />{!past && <td><Tag kind={STATE[r.state].kind}>{STATE[r.state].name}</Tag></td>}</tr>)}</tbody></table></div>
    {past && <p className="note">과거 재현 성적은 판정에 미포함</p>}
  </Card>
}

function Sum({ s, d }: { s: SpotSum; d: SpotPage }) {
  if (s.net === undefined) return <><td>{s.n}건</td><td colSpan={2} className="faint">{d.least}건부터 집계</td>{Array.from({ length: 5 }, (_, i) => <td key={i} className="w1" />)}</>
  return <><td>{s.n}건</td><td className={tone(s.net)}>{pct(s.net)}</td><td><b className={tone(s.edge)}>{pp(s.edge!)}</b>{s.se != null && <small> ±{(s.se * 196).toFixed(2)}</small>}</td>
    <td className="w1">{p1(s.up!)} <small>({p1(s.up_usual!)})</small></td><td className="w1">{p1(s.down!)} <small>({p1(s.down_usual!)})</small></td><td className="w1">{s.lead == null ? '−' : `${Math.round(s.lead)}분`}</td>
    <td className="w1">{pct(s.high!, 1)}</td><td className="w1">{pct(s.low!, 1)}</td></>
}

const Basics = ({ d }: { d: SpotPage }) => <Help title="감지 조건과 판정 기준">
  {d.rules.map(r => <p key={r.id}>{r.name}: {r.how}.</p>)}
  <p>거래 배수: 거래대금을 그 종목의 20일 평균으로 나누고, 같은 시각 전 종목의 중앙값으로 다시 나눈 값. 가격 배수: 시장 중앙값을 뺀 등락률을 평소 변동폭과 같은 시각 전 종목의 흩어진 정도로 나눈 값.</p>
  <p>감지: 장중 1분마다 조회, 연속 두 번 조건 충족 시 기록. 개장 후 10분과 마감 전 60분 제외. 조건마다 종목당 하루 한 번. 기록 후 수정 불가.</p>
  <p>채점: 감지 1분 뒤부터의 첫 5분 시세에 매수, 당일 종가 매도. 비용 왕복 {(d.cost * 100).toFixed(2)}% 차감. 매수 시세가 가격제한폭 상단이거나 없으면 제외.</p>
  <p>판정: 장중 기록 {d.look}거래일마다 한 번. 비용 차감 후 전 종목 평균보다 높고 우연일 확률이 기준보다 낮으면 통과. 판정을 반복할수록 기준 강화. 통과 후 최근 60거래일 평균이 0 이하이면 알림 중단.</p>
  <p>과거 재현: 지난 거래일의 1분 시세에 같은 조건을 적용한 기록. 판정에는 미포함.</p>
</Help>
