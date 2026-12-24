import { Fragment } from 'react'
import type { Forecast, Goal } from './api'
import { ticks } from './charts'
import { md, mdk, won } from './format'
import { Card, Sized, Table } from './ui'

const UP = '#C92A34', DOWN = '#1561C9', INK = '#2C2C3A', GRID = '#EDEDF3', BAND = '#DDD8F8', REF = '#3A3A66'
const p1 = (v: number) => `${(v * 100).toFixed(1)}%`
const pp = (v: number) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${(Math.abs(v) * 100).toFixed(1)}%p`

/** S7 5번: 확률을 평소보다 올리고 내린 정보 */
export function Reasons({ f }: { f: Forecast }) {
  const rows = [...f.reasons, { label: '나머지 정보', gain: f.rest! }], lim = Math.max(0.001, ...rows.map(r => Math.abs(r.gain)))
  return <Card title="이렇게 예측한 이유" sub={`평소 ${p1(f.base!)}에서 ${p1(f.prob!)}로`}>
    <div>{rows.map(r => <div className="inf why" key={r.label}><span>{r.label}</span>
      <div className="trk"><i style={{ left: `${r.gain >= 0 ? 50 : 50 - Math.abs(r.gain) / lim * 50}%`, width: `${Math.abs(r.gain) / lim * 50}%`, background: r.gain >= 0 ? UP : DOWN }} /><u className="mid" /></div>
      <b>{pp(r.gain)}</b></div>)}</div>
    <p className="note">오른쪽은 확률을 올린 정보, 왼쪽은 내린 정보예요. 모두 더하면 평소와의 차이가 돼요. 주가가 움직인 원인이라는 뜻은 아니에요.</p>
  </Card>
}

/** S7 4번: 5거래일 전에 예측한 범위와 실제 종가 */
export function Past({ f }: { f: Forecast }) {
  const n = f.past.length, inside = f.past.filter(p => p.inside).length
  return <Card title="지난 예측과 실제" sub={n >= f.past_need ? `${n}번 중 ${inside}번 범위 안` : undefined}>
    {n < f.past_need ? <p className="empty">{f.past_need}건이 모이면 보여드려요. 지금은 {n}건 있어요.</p> : <>
      <div className="lg"><span><i className="box" style={{ background: BAND }} />5거래일 전에 예측한 범위</span><span><i className="dotk" />실제 종가</span><span><i className="ring" />범위를 벗어남</span></div>
      <PastChart rows={f.past} />
      <p className="note">잘 맞는 범위라면 10번 중 8번쯤 안에 들어와요.</p>
      <Table title="날짜별로 보기" head={['날짜', '예측 범위', '실제', '결과']} rows={f.past.slice().reverse().map(p => [md(p.d), `${won(p.low)}~${won(p.high)}`, won(p.real), p.inside ? '안' : '벗어남'])} />
    </>}
  </Card>
}

function PastChart({ rows }: { rows: Forecast['past'] }) {
  const H = 220, top = 10, bottom = 184, left = 58
  return <Sized height={H} label={`지난 예측 ${rows.length}건의 범위와 실제 종가`}>{W => {
    const all = rows.flatMap(r => [r.low, r.high, r.real]), lo0 = Math.min(...all), hi0 = Math.max(...all), pad = (hi0 - lo0) * 0.06 || 1
    const lo = lo0 - pad, hi = hi0 + pad, y = (v: number) => top + (hi - v) / (hi - lo) * (bottom - top), cw = (W - left) / rows.length, bw = Math.max(2, Math.min(14, cw - 2))
    const x = (i: number) => left + (i + 0.5) * cw, r = Math.min(4, Math.max(2.5, cw / 3))
    return <>
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{won(v)}</text></Fragment>)}
      {rows.map((p, i) => <Fragment key={p.d}>
        <rect x={x(i) - bw / 2} y={y(p.high)} width={bw} height={Math.max(1, y(p.low) - y(p.high))} fill={BAND} />
        {p.inside ? <circle cx={x(i)} cy={y(p.real)} r={r} fill={INK} /> : <circle cx={x(i)} cy={y(p.real)} r={r + 1.5} fill="#fff" stroke={REF} strokeWidth={2.2} />}
        <rect x={x(i) - cw / 2} y={0} width={cw} height={bottom} fill="transparent" data-tip={`${mdk(p.d)} 종가 ${won(p.real)}\n${mdk(p.from)}에 살 때의 예측 ${won(p.low)}~${won(p.high)}\n${p.inside ? '범위 안' : '범위를 벗어났어요'}`} />
      </Fragment>)}
      <text x={left} y={H - 10}>{md(rows[0]!.d)}</text><text x={W} y={H - 10} textAnchor="end">{md(rows[rows.length - 1]!.d)}</text>
    </>
  }}</Sized>
}

const GOAL: { [k in Goal['id']]: { name: string; how: string; unit: string } } = {
  days: { name: '예측을 저장한 날', how: '장 시작 전 07:50까지 저장한 거래일만 세요', unit: '일' },
  signals: { name: '쌓인 신호', how: '그동안 나온 살 후보의 수예요', unit: '건' },
  saved: { name: '빠지지 않고 저장', how: '최근 40거래일에 하루라도 빠지면 그날이 지나갈 때까지 기다려요', unit: '일' },
  same: { name: '다시 계산해도 같은 신호', how: '다음 날 확정된 공식 시세로 다시 계산해서 살 후보와 매수 상한이 같은지 봐요', unit: '일' },
}

/** S5 1번: 관찰에서 모의로 올라가는 조건 */
export function Goals({ checks }: { checks: Goal[] }) {
  return <div>{checks.map(c => {
    const g = GOAL[c.id], part = c.need ? Math.min(1, c.value / c.need) : 0
    return <div className="goal" key={c.id}><span data-tip={g.how} tabIndex={0}>{g.name}</span>
      <div className="trk" role="img" aria-label={`${c.need}${g.unit} 중 ${c.value}${g.unit}`}><i style={{ left: 0, width: `${part * 100}%`, background: 'var(--me)' }} /></div>
      <b>{c.need ? `${c.value}/${c.need}${g.unit}` : '아직'}</b><span className="res"><i className={c.ok ? 'dot' : 'dot no'} />{c.ok === null ? '아직' : c.ok ? '채움' : '모자람'}</span></div>
  })}</div>
}
