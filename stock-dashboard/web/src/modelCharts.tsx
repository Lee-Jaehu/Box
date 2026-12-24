import { Fragment } from 'react'
import type { Model, Shown } from './api'
import { ticks } from './charts'
import { half, ic } from './Model'
import { Sized } from './ui'

const REF = '#3A3A66', ME = '#5546D6', GRID = '#EDEDF3', AXIS = '#8E8FA6'
const p1 = (v: number) => `${(v * 100).toFixed(1)}%`

/** S8 3번: 반기마다의 IC. 0보다 낮은 구간도 그대로 그린다 */
export function FoldChart({ folds, mean }: { folds: Shown['folds']; mean: number }) {
  const H = 232, top = 26, bottom = 190, left = 44
  return <Sized height={H} label={`반기별 IC. ${folds.map(f => `${half(f.name)} ${ic(f.ic)}`).join(', ')}. 평균 ${ic(mean)}`}>{W => {
    const all = [0, mean, ...folds.map(f => f.ic)], lo0 = Math.min(...all), hi0 = Math.max(...all), pad = (hi0 - lo0) * 0.12 || 0.01
    const lo = lo0 < 0 ? lo0 - pad : 0, hi = hi0 + pad, y = (v: number) => top + (hi - v) / (hi - lo) * (bottom - top)
    const cw = (W - left) / folds.length, bw = Math.min(28, cw * 0.55)
    return <>
      {ticks(lo, hi, 3).map(v => <Fragment key={v}><line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{v.toFixed(2).replace('-', '−')}</text></Fragment>)}
      {folds.map((f, i) => {
        const x = left + (i + 0.5) * cw, h = Math.abs(y(f.ic) - y(0)), r = Math.min(4, h, bw / 2), s = f.ic >= 0 ? 1 : -1, e = y(f.ic)
        return <Fragment key={f.name}>
          <path d={`M${x - bw / 2} ${y(0)}V${e + s * r}Q${x - bw / 2} ${e} ${x - bw / 2 + r} ${e}H${x + bw / 2 - r}Q${x + bw / 2} ${e} ${x + bw / 2} ${e + s * r}V${y(0)}Z`} fill={ME} />
          <text x={x} y={H - 14} textAnchor="middle">{half(f.name)}</text>
        </Fragment>
      })}
      <line x1={left} x2={W} y1={y(0)} y2={y(0)} stroke={AXIS} />
      <line x1={left} x2={W} y1={y(mean)} y2={y(mean)} stroke={REF} strokeWidth={2} />
      {folds.map((f, i) => {
        const x = left + (i + 0.5) * cw
        return <Fragment key={f.name}>
          <text className="k" x={x} y={y(f.ic) + (f.ic >= 0 ? -8 : 18)} textAnchor="middle" style={cw < 40 ? { fontSize: 10 } : undefined}>{ic(f.ic)}</text>
          <rect x={x - cw / 2} y={0} width={cw} height={H} fill="transparent" data-tip={`${half(f.name)}반기\nIC ${ic(f.ic)}, ${f.days}거래일`} />
        </Fragment>
      })}
    </>
  }}</Sized>
}

/** S8 5번: 실험을 늘릴수록 올라가는 통과 기준 */
export function NeedChart({ curve, n, sharpe, name }: { curve: Model['curve']; n: number; sharpe: number; name: string }) {
  const H = 214, top = 22, bottom = 176, left = 34, right = 62
  return <Sized height={H} label={`실험 ${n}번이면 샤프 ${curve.find(c => c.n === n)!.need.toFixed(2)}가 필요하고 ${name}은 ${sharpe.toFixed(2)}`}>{W => {
    const max = curve[curve.length - 1]!.n, x = (k: number) => left + 10 + Math.log(k) / Math.log(max) * (W - left - right - 10)
    const all = [...curve.map(c => c.need), sharpe], lo = Math.min(...all) - 0.15, hi = Math.max(...all) + 0.1
    const y = (v: number) => top + (hi - v) / (hi - lo) * (bottom - top), px = x(n), py = y(sharpe), last = curve[curve.length - 1]!
    const above = sharpe >= curve.find(c => c.n === n)!.need, label = `${name} ${sharpe.toFixed(2).replace('-', '−')}`
    return <>
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left} x2={W - right} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{v.toFixed(1).replace('-', '−')}</text></Fragment>)}
      <path d={curve.map((c, i) => `${i ? 'L' : 'M'}${x(c.n)} ${y(c.need)}`).join('')} fill="none" stroke={REF} strokeWidth={2} strokeLinejoin="round" />
      <text x={W - right + 6} y={y(last.need) + 4}>통과 기준</text>
      <line x1={px} x2={px} y1={Math.min(py, y(curve.find(c => c.n === n)!.need))} y2={bottom} stroke={AXIS} />
      <circle cx={px} cy={py} r={6} fill={ME} stroke="#fff" strokeWidth={2} />
      <text className="k" x={above ? px - 10 : px + 12} y={above ? py - 8 : py + 5} textAnchor={above ? 'end' : 'start'}>{label}</text>
      {[1, 2, n, 20, max].filter((k, i, a) => a.indexOf(k) === i).map(k => <text key={k} x={x(k)} y={H - 16} textAnchor="middle">{k}번</text>)}
      {curve.map((c, i) => {
        const a = i ? (x(curve[i - 1]!.n) + x(c.n)) / 2 : left, b = i < curve.length - 1 ? (x(c.n) + x(curve[i + 1]!.n)) / 2 : W - right
        return <rect key={c.n} x={a} y={0} width={Math.max(0, b - a)} height={bottom} fill="transparent" data-tip={`실험 ${c.n}번이면 샤프 ${c.need.toFixed(2)} 이상${c.n === n ? `\n${label}` : ''}`} />
      })}
    </>
  }}</Sized>
}

/** S8 6번: 확률 10묶음의 예측과 실제. 가로와 세로의 눈금 범위를 같게 둔다 */
export function CalibrationChart({ rows }: { rows: Shown['deciles'] }) {
  const H = 260, top = 14, bottom = 218, left = 44
  return <Sized height={H} label={`확률 묶음별 예측과 실제. ${rows.map(r => `${p1(r.pred)}는 ${p1(r.real)}`).join(', ')}`}>{W => {
    const all = rows.flatMap(r => [r.pred, r.real - 1.96 * r.se, r.real + 1.96 * r.se]), lo = Math.min(...all) - 0.004, hi = Math.max(...all) + 0.004
    const x = (v: number) => left + (v - lo) / (hi - lo) * (W - left - 14), y = (v: number) => bottom - (v - lo) / (hi - lo) * (bottom - top)
    const digits = hi - lo < 0.04 ? 1 : 0, f = (v: number) => `${(v * 100).toFixed(digits)}%`, near = Math.min(28, (W - left) / rows.length)
    return <>
      {ticks(lo, hi, 5).map(v => <Fragment key={v}><line x1={left} x2={W - 14} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{f(v)}</text><text x={x(v)} y={H - 20} textAnchor="middle">{f(v)}</text></Fragment>)}
      <line x1={x(lo)} y1={y(lo)} x2={x(hi)} y2={y(hi)} stroke={REF} strokeWidth={1.6} />
      {rows.map((r, i) => <Fragment key={i}>
        <line x1={x(r.pred)} x2={x(r.pred)} y1={y(r.real - 1.96 * r.se)} y2={y(r.real + 1.96 * r.se)} stroke="#B3AAEE" strokeWidth={1.6} />
        <circle cx={x(r.pred)} cy={y(r.real)} r={5} fill={ME} stroke="#fff" strokeWidth={2} />
      </Fragment>)}
      {rows.map((r, i) => <rect key={i} x={x(r.pred) - near / 2} y={0} width={near} height={bottom} fill="transparent" data-tip={`예측 ${p1(r.pred)}, 실제 ${p1(r.real)} (±${(r.se * 196).toFixed(1)}%p)\n${r.n.toLocaleString('ko-KR')}건`} />)}
    </>
  }}</Sized>
}
