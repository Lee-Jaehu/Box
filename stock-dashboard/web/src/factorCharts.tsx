import { Fragment } from 'react'
import type { Est } from './api'
import { ticks } from './charts'
import { Sized } from './ui'

const ME = '#5546D6', REF = '#3A3A66', GRID = '#EDEDF3', AXIS = '#8E8FA6', ERR = '#B3AAEE', BAND = '#DDD8F8'
const day = (d: string) => d.slice(2).split('-').map(Number).join('.')
export type Line = { name: string; b: number; se: number; tip?: string }

/** 값과 95% 오차. 가로줄이 0을 지나면 방향을 말할 수 없다 */
export function Dots({ rows, format, label }: { rows: Line[]; format: (v: number) => string; label: string }) {
  const RH = 30, top = 6, H = top + rows.length * RH + 26
  return <Sized height={H} label={`${label}. ${rows.map(r => `${r.name} ${format(r.b)}`).join(', ')}`}>{W => {
    const left = Math.min(132, W * 0.34), right = 66, ends = rows.flatMap(r => [r.b - 1.96 * r.se, r.b + 1.96 * r.se, 0])
    const lo0 = Math.min(...ends), hi0 = Math.max(...ends), pad = (hi0 - lo0) * 0.05 || 0.01, lo = lo0 - pad, hi = hi0 + pad
    const x = (v: number) => left + (v - lo) / (hi - lo) * (W - left - right), bottom = top + rows.length * RH
    return <>
      {ticks(lo, hi, W < 460 ? 2 : 4).map(v => <Fragment key={v}><line x1={x(v)} x2={x(v)} y1={top} y2={bottom} stroke={GRID} /><text x={x(v)} y={H - 8} textAnchor="middle">{format(v)}</text></Fragment>)}
      <line x1={x(0)} x2={x(0)} y1={top} y2={bottom} stroke={AXIS} />
      {rows.map((r, i) => {
        const y = top + (i + 0.5) * RH, sure = Math.abs(r.b) > 1.96 * r.se
        return <Fragment key={r.name}>
          <text className="k" x={0} y={y + 4} style={{ fontWeight: 500 }}>{r.name}</text>
          <line x1={x(r.b - 1.96 * r.se)} x2={x(r.b + 1.96 * r.se)} y1={y} y2={y} stroke={ERR} strokeWidth={2} />
          <circle cx={x(r.b)} cy={y} r={5} fill={sure ? ME : '#fff'} stroke={sure ? '#fff' : ME} strokeWidth={2} />
          <text className="k" x={W} y={y + 4} textAnchor="end">{format(r.b)}</text>
          <rect x={0} y={y - RH / 2} width={W} height={RH} fill="transparent" data-tip={`${r.name}\n${format(r.b)} (오차 ±${format(1.96 * r.se).replace(/^[+−]/, '')})${r.tip ? `\n${r.tip}` : ''}`} />
        </Fragment>
      })}
    </>
  }}</Sized>
}
export const DotKey = () => <div className="lg"><span><i className="dotk" style={{ background: ME }} />방향이 분명함</span><span><i className="ring" style={{ borderColor: ME }} />아직 모름</span><span><i style={{ borderColor: ERR }} />95% 오차</span></div>

/** 정보가 작은 종목부터 큰 종목까지 열 묶음의 뒤 수익 */
export function Tens({ rows, format }: { rows: Est[]; format: (v: number) => string }) {
  const H = 200, top = 24, bottom = 162, left = 50
  return <Sized height={H} label={`열 묶음의 평균 수익. ${rows.map((r, i) => `${i + 1}번째 ${format(r.b)}`).join(', ')}`}>{W => {
    const all = [0, ...rows.map(r => r.b)], lo0 = Math.min(...all), hi0 = Math.max(...all), pad = (hi0 - lo0) * 0.1 || 0.001, lo = lo0 < 0 ? lo0 - pad : 0, hi = hi0 + pad
    const y = (v: number) => top + (hi - v) / (hi - lo) * (bottom - top), cw = (W - left) / rows.length, bw = Math.min(28, cw - 4)
    return <>
      {ticks(lo, hi, 3).map(v => <Fragment key={v}><line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{format(v)}</text></Fragment>)}
      {rows.map((r, i) => {
        const x = left + (i + 0.5) * cw, h = Math.abs(y(r.b) - y(0)), c = Math.min(4, h, bw / 2), s = r.b >= 0 ? 1 : -1, e = y(r.b)
        return <Fragment key={i}>
          <path d={`M${x - bw / 2} ${y(0)}V${e + s * c}Q${x - bw / 2} ${e} ${x - bw / 2 + c} ${e}H${x + bw / 2 - c}Q${x + bw / 2} ${e} ${x + bw / 2} ${e + s * c}V${y(0)}Z`} fill={ME} />
          {(i === 0 || i === rows.length - 1) && <text className="k" x={i ? x + bw / 2 : x - bw / 2} y={e + (r.b >= 0 ? -8 : 18)} textAnchor={i ? 'end' : 'start'}>{format(r.b)}</text>}
          <rect x={x - cw / 2} y={0} width={cw} height={bottom} fill="transparent" data-tip={`${i + 1}번째 묶음 (${i === 0 ? '가장 작은 10%' : i === rows.length - 1 ? '가장 큰 10%' : `${i * 10}~${i * 10 + 10}%`})\n시장보다 ${format(r.b)} (오차 ±${format(1.96 * r.se).replace(/^[+−]/, '')})`} />
        </Fragment>
      })}
      <line x1={left} x2={W} y1={y(0)} y2={y(0)} stroke={AXIS} />
      <text x={left} y={H - 14}>값이 작은 종목</text><text x={W} y={H - 14} textAnchor="end">값이 큰 종목</text>
    </>
  }}</Sized>
}

/** 공시 앞뒤 20거래일 동안 시장보다 얼마나 더 움직였는지 */
export function Around({ rows, format }: { rows: (Est & { d: number })[]; format: (v: number) => string }) {
  const H = 230, top = 12, bottom = 190, left = 50
  return <Sized height={H} label={`공시 앞뒤의 평균 움직임. 20거래일 전부터 재서 당일 ${format(rows.find(r => r.d === 0)?.b ?? 0)}, 20거래일 뒤 ${format(rows[rows.length - 1]!.b)}`}>{W => {
    const all = [0, ...rows.flatMap(r => [r.b - 1.96 * r.se, r.b + 1.96 * r.se])], lo = Math.min(...all), hi = Math.max(...all)
    const a = rows[0]!.d, z = rows[rows.length - 1]!.d, x = (d: number) => left + (d - a) / (z - a) * (W - left - 8), y = (v: number) => top + (hi - v) / (hi - lo || 1) * (bottom - top)
    const line = (f: (r: Est) => number, back = false) => (back ? rows.slice().reverse() : rows).map((r, i) => `${i || back ? 'L' : 'M'}${x(r.d).toFixed(1)} ${y(f(r)).toFixed(1)}`).join('')
    const cw = (W - left) / rows.length
    return <>
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{format(v)}</text></Fragment>)}
      <path d={line(r => r.b + 1.96 * r.se) + line(r => r.b - 1.96 * r.se, true) + 'Z'} fill={BAND} />
      <line x1={left} x2={W} y1={y(0)} y2={y(0)} stroke={AXIS} />
      <line x1={x(0)} x2={x(0)} y1={top} y2={bottom} stroke={REF} strokeWidth={1.4} />
      <path d={line(r => r.b)} fill="none" stroke={ME} strokeWidth={2} strokeLinejoin="round" />
      {[a, -10, 0, 10, z].map(d => <text key={d} x={x(d)} y={H - 14} textAnchor={d === z ? 'end' : d === a ? 'start' : 'middle'}>{d === 0 ? '공시한 날' : d < 0 ? `${-d}일 전` : `${d}일 뒤`}</text>)}
      {rows.map(r => <rect key={r.d} x={x(r.d) - cw / 2} y={0} width={cw} height={bottom} fill="transparent" data-tip={`${r.d === 0 ? '공시한 날' : r.d < 0 ? `${-r.d}거래일 전` : `${r.d}거래일 뒤`}까지\n시장보다 ${format(r.b)} (오차 ±${format(1.96 * r.se).replace(/^[+−]/, '')})`} />)}
    </>
  }}</Sized>
}

/** 매일 점검: '힘이 사라졌다'는 증거가 쌓이는 정도. 1을 넘으면 약해졌다고 본다 */
export function Watch({ path }: { path: [string, number][] }) {
  const H = 180, top = 14, bottom = 144, left = 34
  return <Sized height={H} label={`힘이 사라졌다는 증거. 지금 ${path[path.length - 1]![1].toFixed(2)}, 1이 문턱`}>{W => {
    const hi = Math.max(1.25, ...path.map(p => p[1])) * 1.04, n = path.length, x = (i: number) => left + i / Math.max(1, n - 1) * (W - left - 6), y = (v: number) => top + (hi - v) / hi * (bottom - top), cw = (W - left) / n
    return <>
      {ticks(0, hi, 3).map(v => <Fragment key={v}><line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{v.toFixed(1)}</text></Fragment>)}
      <line x1={left} x2={W} y1={y(1)} y2={y(1)} stroke={REF} strokeWidth={2} /><text className="k" x={left + 6} y={y(1) - 6}>여기를 넘으면 약해짐</text>
      <path d={path.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('')} fill="none" stroke={ME} strokeWidth={2} strokeLinejoin="round" />
      <circle cx={x(n - 1)} cy={y(path[n - 1]![1])} r={5} fill={ME} stroke="#fff" strokeWidth={2} />
      <text x={left} y={H - 14}>{day(path[0]![0])}</text><text x={W} y={H - 14} textAnchor="end">{day(path[n - 1]![0])}</text>
      {path.map((p, i) => <rect key={p[0]} x={x(i) - cw / 2} y={0} width={cw} height={bottom} fill="transparent" data-tip={`${day(p[0])}\n${p[1].toFixed(2)}`} />)}
    </>
  }}</Sized>
}
