import { Fragment } from 'react'
import type { Forecast, Goal, Leaning } from './api'
import { ticks } from './charts'
import { factorLink, MarkTag } from './Factors'
import { md, mdk, won } from './format'
import { Basis, Card, Row, Sized, Table } from './ui'

const UP = '#C92A34', DOWN = '#1561C9', INK = '#2C2C3A', GRID = '#EDEDF3', BAND = '#DDD8F8', REF = '#3A3A66'
const p1 = (v: number) => `${(v * 100).toFixed(1)}%`
const pp = (v: number) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${(Math.abs(v) * 100).toFixed(1)}%p`

/** S7 5번: 확률을 평소보다 올리고 내린 정보 */
export function Reasons({ f }: { f: Forecast }) {
  const rows = [...f.reasons, { label: '나머지 정보', gain: f.rest!, mark: null, id: null }], lim = Math.max(0.001, ...rows.map(r => Math.abs(r.gain)))
  return <Card title="이렇게 예측한 이유" sub={`평소 ${p1(f.base!)}에서 ${p1(f.prob!)}로`} right={<Basis kind="est" />}>
    <div>{rows.map(r => <div className="inf why" key={r.label}><span>{r.id ? <a href={factorLink(r.id)}>{r.label}</a> : r.label}{r.mark && <MarkTag mark={r.mark} />}</span>
      <div className="trk"><i style={{ left: `${r.gain >= 0 ? 50 : 50 - Math.abs(r.gain) / lim * 50}%`, width: `${Math.abs(r.gain) / lim * 50}%`, background: r.gain >= 0 ? UP : DOWN }} /><u className="mid" /></div>
      <b>{pp(r.gain)}</b></div>)}</div>
    <p className="note">오른쪽은 확률을 올린 정보, 왼쪽은 내린 정보예요. 모두 더하면 평소와의 차이가 돼요. 주가가 움직인 원인이라는 뜻은 아니에요.{f.reasons.some(r => r.mark) && ' 이름 옆은 그 정보 하나만 따로 시험한 상태예요.'}</p>
  </Card>
}

/** 예측이 기대는 정보 가운데 확인된 것과 약해진 것의 몫 */
export function Lean({ x }: { x: Leaning | null }) {
  if (!x) return null
  const p = (v: number) => `${Math.round(v * 100)}%`
  const text = `예측 모델이 기대는 비중의 ${p(x.confirmed)}는 따로 시험해도 확인된 정보이고, ${p(x.unproven)}는 하나만으로는 근거가 부족해요.`
  return x.weak >= 0.1 ? <p className="warnbar">예측 모델이 기대는 비중의 {p(x.weak)}가 요즘 힘을 잃었어요: {x.weak_names.join(', ')}. <a href="#/factors">영향 요소 보기</a></p>
    : <p className="note">{text}{x.weak > 0 && ` 약해진 정보는 ${p(x.weak)}예요.`} <a href="#/factors">영향 요소 보기</a></p>
}

const COVER = {
  few: '채점이 20거래일 모이면 목표에 맞는지 알려드려요.', ok: '목표에 가까워요. 그래도 다섯 번에 한 번쯤은 벗어나요.',
  narrow: '목표보다 자주 벗어나요. 범위를 실제보다 좁게 잡고 있어요.', wide: '목표보다 많이 들어와요. 범위를 실제보다 넓게 잡고 있어요.',
}

/** S7 4번: 5거래일 전에 예측한 범위와 실제 종가 */
export function Past({ f }: { f: Forecast }) {
  const n = f.past.length, inside = f.past.filter(p => p.inside).length, c = f.cover, per = (v: number) => `${(v * 100).toFixed(1)}%`
  return <Card title="지난 예측과 실제" sub={n >= f.past_need ? `${n}번 중 ${inside}번 범위 안` : undefined}>
    {n < f.past_need ? <p className="empty">{f.past_need}건이 모이면 보여드려요. 지금은 {n}건 있어요.</p> : <>
      <div className="lg"><span><i className="box" style={{ background: BAND }} />5거래일 전에 예측한 범위</span><span><i className="dotk" />실제 종가</span><span><i className="ring" />범위를 벗어남</span></div>
      <PastChart rows={f.past} />
      <Table title="날짜별로 보기" head={['날짜', '예측 범위', '실제', '결과']} rows={f.past.slice().reverse().map(p => [md(p.d), `${won(p.low)}~${won(p.high)}`, won(p.real), p.inside ? '안' : '벗어남'])} />
    </>}
    {c && <><h3>범위에 실제로 들어온 비율 <span className="sub">목표 {per(c.goal)}</span></h3>
      <div>
        <Row label={c.days ? `최근 ${c.days}거래일, 전 종목 ${won(c.rows)}건` : '전 종목'}>{c.real === null ? '아직 채점 전' : <>{per(c.real)}{c.err !== null && <small> ±{(c.err * 100).toFixed(1)}%p</small>}</>}</Row>
        {c.exam !== null && <Row label="모델을 고를 때 쓴 검증 기간">{per(c.exam)}</Row>}
        {n > 0 && <Row label={`이 종목 ${n}건`}>{per(inside / n)}</Row>}
      </div>
      <p className="note">{COVER[c.state]}{n > 0 && n < 100 && ' 이 종목만의 비율은 건수가 적어 크게 흔들려요.'}</p></>}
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
  signals: { name: '쌓인 선정 종목', how: '그동안 모델이 고른 종목의 수예요', unit: '건' },
  saved: { name: '빠지지 않고 저장', how: '최근 40거래일에 하루라도 빠지면 그날이 지나갈 때까지 기다려요', unit: '일' },
  same: { name: '다시 계산해도 같은 결과', how: '다음 날 확정된 공식 시세로 다시 계산해서 모델이 고른 종목과 매수 상한이 같은지 봐요', unit: '일' },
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
