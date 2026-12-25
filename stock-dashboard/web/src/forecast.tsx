import { Fragment } from 'react'
import type { Forecast, Goal, Leaning } from './api'
import { BAND, BG, DOWN, GRID, INK, ME, REF, ticks, UP } from './charts'
import { factorLink, MarkTag } from './Factors'
import { md, mdk, pp, won } from './format'
import { Basis, Card, Help, Result, Row, Sized, Table } from './ui'

const p1 = (v: number) => `${(v * 100).toFixed(1)}%`

/** S7 5번: 확률을 평소보다 올리고 내린 정보 */
export function Reasons({ f }: { f: Forecast }) {
  const rows = [...f.reasons, { label: '기타', gain: f.rest!, mark: null, id: null }], lim = Math.max(0.001, ...rows.map(r => Math.abs(r.gain)))
  return <Card title="예측 근거" sub={`평소 ${p1(f.base!)} → ${p1(f.prob!)}`} right={<Basis kind="est" />}>
    <div>{rows.map(r => <div className="inf why" key={r.label}><span>{r.id ? <a href={factorLink(r.id)}>{r.label}</a> : r.label}{r.mark && <MarkTag mark={r.mark} />}</span>
      <div className="trk"><i style={{ left: `${r.gain >= 0 ? 50 : 50 - Math.abs(r.gain) / lim * 50}%`, width: `${Math.abs(r.gain) / lim * 50}%`, background: r.gain >= 0 ? UP : DOWN }} /><u className="mid" /></div>
      <b>{pp(r.gain, 1)}</b></div>)}</div>
    <Help>정보마다 평소 확률을 올리거나 내린 크기이며 합계가 평소와의 차이입니다. 주가 변동의 원인을 뜻하지 않습니다.{f.reasons.some(r => r.mark) && ' 이름 옆은 그 정보만 따로 검증한 결과입니다.'}</Help>
  </Card>
}

/** 예측이 기대는 정보 가운데 확인된 것과 약해진 것의 몫 */
export function Lean({ x }: { x: Leaning | null }) {
  if (!x) return null
  const p = (v: number) => `${Math.round(v * 100)}%`
  return x.weak >= 0.1 ? <p className="warnbar">예측 비중의 {p(x.weak)}가 최근 약해진 정보 · {x.weak_names.join(', ')} <a href="#/factors">영향 요인</a></p>
    : <p className="note">예측에 쓴 정보 중 단독 검증 통과 {p(x.confirmed)} · 근거 부족 {p(x.unproven)}{x.weak > 0 && ` · 약해짐 ${p(x.weak)}`}</p>
}

const COVER = { few: '표본 부족 · 채점 20거래일 필요', ok: '목표 수준', narrow: '목표 미달 · 범위가 실제보다 좁음', wide: '목표 초과 · 범위가 실제보다 넓음' }

/** S7 4번: 5거래일 전에 예측한 범위와 실제 종가 */
export function Past({ f }: { f: Forecast }) {
  const n = f.past.length, inside = f.past.filter(p => p.inside).length, c = f.cover, per = (v: number) => `${(v * 100).toFixed(1)}%`
  return <Card title="과거 예측과 실제" sub={n >= f.past_need ? `${n}건 중 ${inside}건 범위 적중` : undefined}>
    {n < f.past_need ? <p className="empty">기록 {n}건 · 최소 {f.past_need}건 필요</p> : <>
      <div className="lg"><span><i className="box" style={{ background: BAND }} />5거래일 전 예측 범위</span><span><i className="dotk" />실제 종가</span><span><i className="ring" />범위 이탈</span></div>
      <PastChart rows={f.past} />
      <Table title="날짜별 기록" head={['날짜', '예측 범위', '실제', '결과']} rows={f.past.slice().reverse().map(p => [md(p.d), `${won(p.low)}~${won(p.high)}`, won(p.real), p.inside ? '적중' : '이탈'])} />
    </>}
    {c && <><h3>범위 적중률 <span className="sub">목표 {per(c.goal)}</span></h3>
      <div>
        <Row label={c.days ? `전 종목 · 최근 ${c.days}거래일 ${won(c.rows)}건` : '전 종목'}>{c.real === null ? '집계 전' : <>{per(c.real)}{c.err !== null && <small> ±{(c.err * 100).toFixed(1)}%p</small>}</>}</Row>
        {c.exam !== null && <Row label="모델 검증 기간">{per(c.exam)}</Row>}
        {n > 0 && <Row label={`이 종목 ${n}건`}>{per(inside / n)}</Row>}
      </div>
      <p className="note">{COVER[c.state]}{n > 0 && n < 100 && ' · 이 종목의 비율은 표본이 적어 오차가 큼'}</p></>}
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
        {p.inside ? <circle cx={x(i)} cy={y(p.real)} r={r} fill={INK} /> : <circle cx={x(i)} cy={y(p.real)} r={r + 1.5} fill={BG} stroke={REF} strokeWidth={2.2} />}
        <rect x={x(i) - cw / 2} y={0} width={cw} height={bottom} fill="transparent" data-tip={`${mdk(p.d)} 종가 ${won(p.real)}\n${mdk(p.from)} 예측 ${won(p.low)}~${won(p.high)}\n${p.inside ? '범위 적중' : '범위 이탈'}`} />
      </Fragment>)}
      <text x={left} y={H - 10}>{md(rows[0]!.d)}</text><text x={W} y={H - 10} textAnchor="end">{md(rows[rows.length - 1]!.d)}</text>
    </>
  }}</Sized>
}

const GOAL: { [k in Goal['id']]: { name: string; how: string; unit: string } } = {
  days: { name: '예측 저장일', how: '장 시작 전 07:50까지 저장한 거래일', unit: '일' },
  signals: { name: '누적 선정 종목', how: '모델이 고른 종목의 누적 건수', unit: '건' },
  saved: { name: '누락 없이 저장', how: '최근 40거래일. 하루라도 빠지면 그날이 기간에서 벗어날 때까지 미달', unit: '일' },
  same: { name: '재계산 일치', how: '다음 날 확정 시세로 다시 계산한 선정 종목과 매수 상한이 같은 날', unit: '일' },
}

/** S5 1번: 관찰에서 모의로 올라가는 조건 */
export function Goals({ checks }: { checks: Goal[] }) {
  return <div>{checks.map(c => {
    const g = GOAL[c.id], part = c.need ? Math.min(1, c.value / c.need) : 0
    return <div className="goal" key={c.id}><span data-tip={g.how} tabIndex={0}>{g.name}</span>
      <div className="trk" role="img" aria-label={`${c.need}${g.unit} 중 ${c.value}${g.unit}`}><i style={{ left: 0, width: `${part * 100}%`, background: ME }} /></div>
      <b>{c.need ? `${c.value}/${c.need}${g.unit}` : '대기'}</b><Result ok={c.ok} words={['충족', '미달', '대기']} /></div>
  })}</div>
}
