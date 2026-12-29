import { Fragment, useContext, useEffect, useId, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import type { Account, Bar, Holding, Range, StockChart, Week } from './api'
import { md, mdk, amt, pct, signed, won, WON, type Money } from './format'
import { Term, useWord, VoiceContext } from './terms'
import { Sized } from './ui'

/** 차트의 색. 값은 style.css에 있고 밝은 화면과 어두운 화면에서 다르다 */
export const UP = 'var(--up)', DOWN = 'var(--down)', INK = 'var(--ink)', REF = 'var(--ref)', AXIS = 'var(--axis)', ME = 'var(--mark)', GRID = 'var(--grid)', BAND = 'var(--band)', ERR = 'var(--err)', BG = 'var(--bg)'
const PLAIN = 'var(--band2)', VOL = 'var(--vol)', BURST = 'var(--vol2)'
const path = (pts: [number, number][]) => pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join('')

/** 보기 좋은 눈금 */
export function ticks(lo: number, hi: number, count: number): number[] {
  const raw = (hi - lo || 1) / count, unit = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map(m => m * unit).find(s => s >= raw)!
  const out = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(v)
  return out
}

const Hit = ({ x, y, w, h, tip }: { x: number; y: number; w: number; h: number; tip: string }) =>
  <rect x={x} y={y} width={Math.max(0, w)} height={h} fill="transparent" data-tip={tip} />

const barTip = (b: Bar, extra = '', m = WON.axis) => [
  `${mdk(b.d)}${b.live ? ' 장중' : ''}`,
  b.o === null ? `종가 ${m(b.c)} (거래 없음)` : `시가 ${m(b.o)}  고가 ${m(b.h!)}\n저가 ${m(b.l!)}  ${b.live ? '현재가' : '종가'} ${m(b.c)}`,
  `거래량 ${won(b.v)}주${extra}`].join('\n')

function Candle({ b, x, w, y }: { b: Bar; x: number; w: number; y: (v: number) => number }) {
  if (b.o === null) return <line x1={x - w / 2} x2={x + w / 2} y1={y(b.c)} y2={y(b.c)} stroke={AXIS} strokeWidth={1.4} />
  const c = b.c >= b.o ? UP : DOWN
  return <>
    <line x1={x} x2={x} y1={y(b.h!)} y2={y(b.l!)} stroke={c} strokeWidth={w < 4 ? 0.8 : 1.2} />
    <rect x={x - w / 2} y={y(Math.max(b.o, b.c))} width={w} height={Math.max(1.2, Math.abs(y(b.o) - y(b.c)))} fill={c} />
  </>
}

const span = (r: Range) => `예측 범위 ${won(r.q10)}~${won(r.q90)}`

/** 오래전에 산 종목은 평단이 멀리 있다. 그 선까지 담으면 봉이 납작해지므로 가까울 때만 그린다 */
const avgFits = (bars: Bar[], avg: number) => {
  const all = bars.flatMap(b => [b.h ?? b.c, b.l ?? b.c]), lo = Math.min(...all), hi = Math.max(...all), room = (hi - lo) * 0.35
  return avg > lo - room && avg < hi + room
}

export const PriceLegend = ({ f, bars, avg, money = WON, showMA = true }: { showMA?: boolean; f: StockChart['forecast']; bars?: Bar[]; avg?: number | null; money?: Money }) => <div className="lg">
  {showMA && <><span><i style={{ borderColor: REF }} />20일 평균</span><span><i style={{ borderColor: AXIS }} />60일 평균</span></>}
  <span><i className="box" style={{ background: BURST }} /><Term id="vol" /></span>
  {bars && avg && <span>{avgFits(bars, avg) && <i style={{ borderColor: INK, borderTopStyle: 'dashed' }} />}<Term id="avg" /> {money.axis(avg)}{!avgFits(bars, avg) && ' (차트 범위 밖)'}</span>}
  {f.path.length > 0 && <span><i className="box" style={{ background: f.range_kind === 'SIMPLE' ? PLAIN : BAND }} />5거래일 예측 범위 · 선은 중앙값</span>}
</div>

/** 가리킨 곳의 날짜와 가격, 끌어서 옮기기, Ctrl+휠(두 손가락 벌리기)로 확대. 움직일 때 봉은 다시 그리지 않는다 */
function Plot({ pw, cw, top, bottom, base, value, day, move, zoom, children }: { pw: number; cw: number; top: number; bottom: number; base: number; value: (y: number) => string; day: (i: number) => string | null
  move?: (bars: number) => void; zoom?: (closer: boolean) => void; children: ReactNode }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null), box = useRef<SVGGElement>(null), grab = useRef<{ x: number; done: number } | null>(null)
  useEffect(() => {
    const g = box.current!
    const wheel = (e: WheelEvent) => { if (e.ctrlKey && zoom) { e.preventDefault(); zoom(e.deltaY < 0) } }
    g.addEventListener('wheel', wheel, { passive: false })
    return () => g.removeEventListener('wheel', wheel)
  }, [zoom])
  const see = (e: PointerEvent<SVGGElement>) => {
    const r = e.currentTarget.ownerSVGElement!.getBoundingClientRect(), x = e.clientX - r.left
    if (grab.current && move) {
      const n = Math.round((x - grab.current.x) / cw)
      if (n !== grab.current.done) { move(n - grab.current.done); grab.current.done = n }
    }
    setAt({ x, y: e.clientY - r.top })
  }
  const i = at ? Math.floor(at.x / cw) : -1, d = at && at.x < pw ? day(i) : null, x = (i + 0.5) * cw
  return <g ref={box} className={move ? 'plot move' : 'plot'} onPointerMove={see} onPointerLeave={() => setAt(null)} onPointerUp={() => { grab.current = null }} onPointerCancel={() => { grab.current = null; setAt(null) }}
    onPointerDown={e => { if (move) { grab.current = { x: e.clientX - e.currentTarget.ownerSVGElement!.getBoundingClientRect().left, done: 0 }; e.currentTarget.setPointerCapture(e.pointerId) } }}>
    {children}
    {at && d && <g pointerEvents="none">
      <line x1={x} x2={x} y1={top} y2={base} stroke={AXIS} strokeDasharray="3 3" />
      <rect x={Math.max(0, Math.min(pw - 44, x - 22))} y={base + 4} width={44} height={20} rx={3} fill={BURST} /><text x={Math.max(22, Math.min(pw - 22, x))} y={base + 18} textAnchor="middle" className="inv">{d}</text>
      {at.y > top && at.y < bottom && <><line x1={0} x2={pw} y1={at.y} y2={at.y} stroke={AXIS} strokeDasharray="3 3" />
        <rect x={pw + 3} y={at.y - 10} width={61} height={20} rx={3} fill={BURST} /><text x={pw + 8} y={at.y + 4} className="inv">{value(at.y)}</text></>}
    </g>}
  </g>
}

/** S7 3번: 일봉, 이동평균, 거래량, 공시와 권리락. 오른쪽에 앞으로 5거래일의 예측 범위. S2에서는 매수 상한선, 미국 주식에서는 평단선도 그린다 */
export function PriceChart({ data, cap, avg, money = WON, height: H = 420, move, zoom }: { data: StockChart; cap?: number | null; avg?: number | null; money?: Money; height?: number
  move?: (bars: number) => void; zoom?: (closer: boolean) => void }) {
  const word = useWord()
  const { bars, forecast: f } = data, n = bars.length, top = 12, bottom = H - 120, vTop = H - 86, vH = 52
  return <Sized height={H} label={`${data.name}의 일봉 및 거래량`}>{W => {
    // 예측은 마지막으로 본 종가에서 시작한다. 오늘 봉이 이미 있으면 첫날은 그 자리다
    const from = f.path.length ? bars.findIndex(b => b.d === f.last_day) : -1, ahead = from < 0 ? [] : f.path
    const right = 64, pw = W - right, slots = Math.max(n, from + 1 + ahead.length), cw = pw / slots, bw = Math.max(1, Math.min(14, cw * 0.62))
    const x = (i: number) => (i + 0.5) * cw
    const all = bars.flatMap(b => [b.h ?? b.c, b.l ?? b.c, ...[b.ma20, b.ma60].filter(v => v != null)]).concat(ahead.flatMap(r => [r.q10, r.q90]), cap ? [cap] : [])
    const mine = avg && avgFits(bars, avg) ? avg : null
    if (mine) all.push(mine)
    const lo0 = Math.min(...all), hi0 = Math.max(...all), pad = (hi0 - lo0) * 0.05 || 1
    const lo = lo0 - pad, hi = hi0 + pad, y = (v: number) => top + (hi - v) / (hi - lo) * (bottom - top)
    const vm = Math.max(1, ...bars.map(b => b.v)), index = new Map(bars.map((b, i) => [b.d, i]))
    const line = (k: 'ma20' | 'ma60') => path(bars.flatMap((b, i) => b[k] == null ? [] : [[x(i), y(b[k]!)] as [number, number]]))
    // 휴장일의 공시는 바로 다음 거래일에 둔다
    const marks = new Map<number, { kind: string; lines: string[] }>()
    for (const e of data.events) {
      const i = index.get(e.d) ?? bars.findIndex(b => b.d > e.d)
      if (i < 0 || e.d < bars[0]!.d) continue
      const m = marks.get(i) ?? { kind: e.kind, lines: [] }
      m.lines.push(`${md(e.d)} ${e.text}`)
      marks.set(i, m)
    }
    const last = bars[n - 1]!, step = Math.max(1, Math.ceil(slots / Math.floor(pw / 76)))
    let used = -Infinity
    // 교차가 잦으면 이름이 겹친다. 들어갈 자리가 있는 것만 적고 나머지는 동그라미와 설명으로 둔다
    let end = -Infinity
    const crosses = data.crosses.flatMap(c => {
      const i = index.get(c.d)
      if (i === undefined) return []
      const w = word(c.term).length * 11.5, left = Math.max(0, Math.min(pw - w, x(i) - w / 2)), fits = left > end + 6
      if (fits) end = left + w
      return [{ ...c, x: x(i), mid: left + w / 2, fits }]
    })
    return <>
      {ticks(lo, hi, 6).map(v => <Fragment key={v}><line x1={0} x2={pw} y1={y(v)} y2={y(v)} stroke={GRID} />{Math.abs(y(v) - y(last.c)) > 17 && <text x={pw + 8} y={y(v) + 4}>{money.axis(v)}</text>}</Fragment>)}
      <line x1={0} x2={pw} y1={vTop + vH} y2={vTop + vH} stroke={AXIS} />
      {ahead.length > 0 && (() => {
        const start: [number, number] = [x(from), y(bars[from]!.c)], at = (k: 'q10' | 'q50' | 'q90') => ahead.map((r, i): [number, number] => [x(from + 1 + i), y(r[k])])
        const color = f.range_kind === 'SIMPLE' ? PLAIN : BAND
        return <>
          <path d={path([start, ...at('q90'), ...at('q10').reverse()]) + 'Z'} fill={color} />
          <path d={path([start, ...at('q50')])} fill="none" stroke={f.range_kind === 'SIMPLE' ? BURST : ME} strokeWidth={2} />
        </>
      })()}
      {cap && <><line x1={0} x2={pw} y1={y(cap)} y2={y(cap)} stroke={REF} strokeWidth={1.8} /><text x={4} y={y(cap) - 6} className="k">매수 상한 {won(cap)}</text></>}
      {mine && <line x1={0} x2={pw} y1={y(mine)} y2={y(mine)} stroke={INK} strokeWidth={1.4} strokeDasharray="5 4" />}
      {bars.map((b, i) => <Fragment key={b.d}>
        <Candle b={b} x={x(i)} w={bw} y={y} />
        <rect x={x(i) - bw / 2} y={vTop + vH - b.v / vm * vH} width={bw} height={b.v / vm * vH} fill={b.burst ? BURST : VOL} />
      </Fragment>)}
      <path d={line('ma60')} fill="none" stroke={AXIS} strokeWidth={1.8} strokeLinejoin="round" />
      <path d={line('ma20')} fill="none" stroke={REF} strokeWidth={1.8} strokeLinejoin="round" />
      <text x={pw + 8} y={vTop + vH}>거래량</text>
      <rect x={pw + 3} y={y(last.c) - 10} width={right - 3} height={20} rx={3} fill={INK} />
      <text x={pw + 8} y={y(last.c) + 4} className="inv">{money.axis(last.c)}</text>
      {bars.map((b, i) => i % step === 0 && i <= n - step / 2 && <text key={b.d} x={Math.max(18, x(i))} y={H - 12} textAnchor="middle">{md(b.d)}</text>)}
      <Plot pw={pw} cw={cw} top={top} bottom={bottom} base={vTop + vH} move={move} zoom={zoom} value={v => money.axis(hi - (v - top) / (bottom - top) * (hi - lo))}
        day={i => (d => d ? md(d) : null)(bars[i]?.d ?? ahead[i - from - 1]?.d)}>
      {bars.map((b, i) => <Hit key={b.d} x={x(i) - cw / 2} y={0} w={cw} h={vTop + vH} tip={barTip(b, (b.burst ? ` (${word('vol')})` : '') + (i > from && from >= 0 && ahead[i - from - 1] ? `\n${span(ahead[i - from - 1]!)}` : ''), money.axis)} />)}
      {ahead.map((r, i) => from + 1 + i >= n && <Hit key={i} x={x(from + 1 + i) - cw / 2} y={0} w={cw} h={vTop + vH}
        tip={`${r.d ? mdk(r.d) : `${i + 1}거래일째`}, ${i + 1}거래일째 종가\n${span(r)}\n중앙값 ${won(r.q50)}`} />)}
      {[...marks].sort((a, b) => a[0] - b[0]).map(([i, m]) => {
        const b = bars[i]!, yy = Math.min(bottom - 20, y(b.l ?? b.c) + 8), label = x(i) - used > 40
        if (label) used = x(i)
        return <g key={i} data-tip={m.lines.join('\n')}>
          <path d={`M${x(i)} ${yy}l5 8h-10z`} fill={m.kind === '권리락' ? ME : REF} />
          {label && <text x={x(i)} y={yy + 21} textAnchor="middle">{m.kind}</text>}
          <rect x={x(i) - 12} y={yy - 4} width={24} height={28} fill="transparent" />
        </g>
      })}
      {crosses.map(c => <g key={c.d} data-tip={`${mdk(c.d)} ${word(c.term)}\n20일 평균이 60일 평균 ${c.term === 'golden' ? '상향 돌파' : '하향 돌파'}`}>
          {c.fits && <line x1={c.x} x2={c.x} y1={y(c.at) + 6} y2={bottom + 2} stroke={AXIS} strokeDasharray="2 3" />}
          <circle cx={c.x} cy={y(c.at)} r={5.5} fill={BG} stroke={REF} strokeWidth={2.2} />
          {c.fits && <text x={c.mid} y={bottom + 16} className="k" textAnchor="middle">{word(c.term)}</text>}
          <rect x={c.x - 12} y={y(c.at) - 12} width={24} height={24} fill="transparent" />
        </g>)}
      </Plot>
    </>
  }}</Sized>
}

/** S4 종목 카드: 최근 21일과 평단 */
export function MiniChart({ h }: { h: Holding }) {
  const word = useWord(), H = 178
  return <Sized height={H} label={`${h.name} 최근 ${h.bars.length}거래일, 평균 매입가 ${won(h.avg)}원`}>{W => {
    const right = 88, pw = W - right, cw = pw / h.bars.length, x = (i: number) => (i + 0.5) * cw
    const levels = [h.avg, ...(h.stop ? [h.stop] : [])]
    const vals = [...h.bars.flatMap(b => [b.h ?? b.c, b.l ?? b.c]), ...levels]
    const hi = Math.max(...vals), lo = Math.min(...vals), y = (v: number) => 8 + (hi - v) / (hi - lo || 1) * 140
    return <>
      {h.bars.map((b, i) => <Candle key={b.d} b={b} x={x(i)} w={Math.min(12, cw * 0.62)} y={y} />)}
      <line x1={0} x2={pw} y1={y(h.avg)} y2={y(h.avg)} stroke={BURST} strokeWidth={1.2} strokeDasharray="4 3" />
      <text x={pw + 6} y={y(h.avg) + 4}>{word('avg') === '평단' ? '평단' : '매입'} {won(h.avg)}</text>
      {h.stop && <><line x1={0} x2={pw} y1={y(h.stop)} y2={y(h.stop)} stroke={REF} strokeWidth={1.8} /><text x={pw + 6} y={y(h.stop) + 4}>손절 {won(h.stop)}</text></>}
      <text x={0} y={H - 6}>{md(h.bars[0]!.d)}</text>
      <text x={pw} y={H - 6} textAnchor="end">{md(h.bars.at(-1)!.d)}</text>
      {h.bars.map((b, i) => <Hit key={b.d} x={x(i) - cw / 2} y={0} w={cw} h={152} tip={barTip(b)} />)}
    </>
  }}</Sized>
}

/** S4 표 안의 21일 추이. 축이 없으므로 모양만 본다 */
export function Spark({ bars }: { bars: Bar[] }) {
  const c = bars.map(b => b.c), lo = Math.min(...c), hi = Math.max(...c), W = 76, H = 24
  if (c.length < 2) return <span className="faint">−</span>
  const pts = c.map((v, i): [number, number] => [i / (c.length - 1) * (W - 6) + 1, 3 + (hi - v) / (hi - lo || 1) * (H - 6)]), end = pts.at(-1)!
  return <svg width={W} height={H} role="img" aria-label={`최근 ${c.length}거래일 ${pct(c.at(-1)! / c[0]! - 1, 1)}`} data-tip={`최근 ${c.length}거래일 ${pct(c.at(-1)! / c[0]! - 1, 1)}`}>
    <path d={path(pts)} fill="none" stroke={AXIS} strokeWidth={1.6} strokeLinejoin="round" /><circle cx={end[0]} cy={end[1]} r={2.6} fill={ME} /></svg>
}

/** S1: 막대는 내 계좌(또는 선정 종목), 가로선은 코스피 */
export function WeeklyChart({ weeks, who = '내 계좌' }: { weeks: Week[]; who?: string }) {
  const H = 236
  return <Sized height={H} label={`주간 수익률, ${who}와 코스피`}>{W => {
    const vals = weeks.flatMap(w => [w.mine ?? 0, w.kospi ?? 0]).map(v => v * 100)
    const hi = Math.max(1, ...vals) * 1.1, lo = Math.min(-1, ...vals) * 1.1
    const y = (v: number) => 12 + (hi - v) / (hi - lo) * 164, left = 40, cw = (W - left) / weeks.length, bw = Math.min(28, cw * 0.5)
    return <>
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left - 6} x2={W} y1={y(v)} y2={y(v)} stroke={Math.abs(v) < 1e-9 ? AXIS : GRID} /><text x={0} y={y(v) + 4}>{pct(v / 100, 1)}</text></Fragment>)}
      {weeks.map((w, i) => {
        const x = left + (i + 0.5) * cw, a = (w.mine ?? 0) * 100, k = w.kospi === null ? null : w.kospi * 100
        return <Fragment key={w.from}>
          {w.mine !== null && <rect x={x - bw / 2} y={Math.min(y(0), y(a))} width={bw} height={Math.abs(y(a) - y(0))} fill={a >= 0 ? UP : DOWN} />}
          {k !== null && <line x1={x - bw * 0.7} x2={x + bw * 0.7} y1={y(k)} y2={y(k)} stroke={REF} strokeWidth={2.6} />}
          <text x={x} y={210} className="k" textAnchor="middle">{w.mine === null ? '확인' : pct(w.mine, W < 420 ? 1 : 2).replace('%', '')}</text>
          {(cw >= 44 || (weeks.length - 1 - i) % 2 === 0) && <text x={x} y={228} textAnchor="middle">{md(w.from)}</text>}
          <Hit x={x - cw / 2} y={0} w={cw} h={H} tip={`${md(w.from)}~${md(w.to)}\n${who} ${w.mine === null ? '입출금 확인 필요' : pct(w.mine)}\n코스피 ${w.kospi === null ? '자료 없음' : pct(w.kospi)}`} />
        </Fragment>
      })}
    </>
  }}</Sized>
}

type Series = { name: string; color: string; values: (number | null)[]; bold?: boolean }

/** 마우스나 손가락이 가리킨 날. 세로선과 점을 그리고, 숫자는 설명(Tooltip)이 보여 준다 */
function Track({ n, x, base, dots, children }: { n: number; x: (i: number) => number; base: number; dots: (i: number) => { y: number; color: string }[]; children: ReactNode }) {
  const [i, setI] = useState(-1)
  const see = (e: PointerEvent<SVGGElement>) => {
    const px = e.clientX - e.currentTarget.ownerSVGElement!.getBoundingClientRect().left
    setI(Math.max(0, Math.min(n - 1, n > 1 ? Math.round((px - x(0)) / (x(1) - x(0))) : 0)))
  }
  return <g className="plot" onPointerDown={see} onPointerMove={see} onPointerLeave={() => setI(-1)} onPointerCancel={() => setI(-1)}>
    {children}
    {i >= 0 && i < n && <g pointerEvents="none"><line x1={x(i)} x2={x(i)} y1={8} y2={base} stroke={AXIS} strokeDasharray="3 3" />
      {dots(i).map((d, k) => <circle key={k} cx={x(i)} cy={d.y} r={4.5} fill={d.color} stroke={BG} strokeWidth={2} />)}</g>}
  </g>
}

/** 선 하나 또는 둘. 오른쪽 끝에 이름을 적는다. area는 선 아래를 옅게 채운다. exact는 가리켰을 때 보이는 값 */
export function LineChart({ days, series, height, label, format, exact = format, refLine, range, named, area }: {
  days: string[]; series: Series[]; height: number; label: string; format: (v: number) => string; exact?: (v: number) => string
  refLine?: { v: number; name: string }; range?: [number, number]; named?: (day: string) => string; area?: boolean }) {
  const shade = useId()
  return <Sized height={height} label={label}>{W => {
    const short = named ?? md, long = named ?? mdk, vals = series.flatMap(s => s.values.filter(v => v !== null)), names = series.some(s => s.name) || refLine
    const left = 58, right = names ? 72 : 8, pw = W - right - left, base = height - 26, n = days.length
    let [lo, hi] = range ?? [Math.min(...vals, ...(refLine ? [refLine.v] : [])), Math.max(...vals, ...(refLine ? [refLine.v] : []))]
    if (!range) { const p = (hi - lo) * 0.06 || Math.abs(hi) * 0.01 || 1; lo -= p; hi += p }
    const y = (v: number) => 8 + (hi - v) / (hi - lo) * (base - 14), x = (i: number) => left + (n > 1 ? i * pw / (n - 1) : pw / 2)
    const ends = series.map(s => { const i = s.values.findLastIndex(v => v !== null); return { ...s, i, y: i < 0 ? 0 : y(s.values[i]!) } })
    if (ends.length === 2 && Math.abs(ends[0]!.y - ends[1]!.y) < 15) {
      const [a, b] = ends[0]!.y <= ends[1]!.y ? [ends[0]!, ends[1]!] : [ends[1]!, ends[0]!]
      const mid = (a.y + b.y) / 2; a.y = mid - 8; b.y = mid + 8
    }
    return <>
      {ticks(lo, hi, range ? 2 : 4).map(v => <Fragment key={v}><line x1={left} x2={left + pw} y1={y(v)} y2={y(v)} stroke={GRID} /><text x={0} y={y(v) + 4}>{format(v)}</text></Fragment>)}
      {refLine && <><line x1={left} x2={left + pw} y1={y(refLine.v)} y2={y(refLine.v)} stroke={REF} strokeWidth={1.4} /><text x={left + pw + 8} y={y(refLine.v) + 4}>{refLine.name}</text></>}
      {area && ends[0] && ends[0].i > 0 && <><defs><linearGradient id={shade} x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={ends[0].color} stopOpacity=".2" /><stop offset="1" stopColor={ends[0].color} stopOpacity="0" /></linearGradient></defs>
        <path d={`${path(ends[0].values.flatMap((v, i) => v === null ? [] : [[x(i), y(v)] as [number, number]]))}L${x(ends[0].i)} ${base}L${x(ends[0].values.findIndex(v => v !== null))} ${base}Z`} fill={`url(#${shade})`} /></>}
      {series.map(s => <path key={s.name} d={path(s.values.flatMap((v, i) => v === null ? [] : [[x(i), y(v)] as [number, number]]))} fill="none" stroke={s.color} strokeWidth={s.bold ? 2.2 : 1.6} strokeLinejoin="round" />)}
      {ends.map(e => e.i >= 0 && <Fragment key={e.name}>
        {e.bold && <circle cx={x(e.i)} cy={y(e.values[e.i]!)} r={4.5} fill={e.color} stroke={BG} strokeWidth={2} />}
        {e.name && <text x={left + pw + 8} y={e.y + 4} className={e.bold ? 'k' : ''}>{e.name}</text>}
      </Fragment>)}
      <text x={left} y={height - 6}>{short(days[0]!)}</text>
      <text x={left + pw} y={height - 6} textAnchor="end">{short(days[n - 1]!)}</text>
      <Track n={n} x={x} base={base} dots={i => series.flatMap(s => s.values[i] == null ? [] : [{ y: y(s.values[i]!), color: s.color }])}>
      {days.map((d, i) => { const w = pw / Math.max(1, n - 1); return <Hit key={d} x={x(i) - w / 2} y={0} w={w} h={base} tip={[long(d), ...series.map(s => `${s.name ? s.name + ' ' : ''}${s.values[i] == null ? '자료 없음' : exact(s.values[i]!)}`)].join('\n')} /> })}
      </Track>
    </>
  }}</Sized>
}

/** S1 6번, S4 6번: 가운데가 평단인 손익 막대 */
export function HoldingBars({ account }: { account: Account }) {
  const word = useWord(), talk = useContext(VoiceContext) === 'talk'
  const vals = account.rows.flatMap(h => [h.net_pct ?? 0, ...(h.stop ? [h.stop / h.avg - 1] : [])]).map(v => v * 100)
  const lim = Math.max(5, Math.ceil(Math.max(...vals.map(Math.abs)) / 5) * 5), x = (v: number) => (v + lim) / (2 * lim) * 100
  return <div>
    {account.rows.map(h => {
      const v = (h.net_pct ?? 0) * 100, at = x(Math.max(-lim, Math.min(lim, v)))
      return <div className="ln" key={h.symbol}>
        <a href={`#/stock/${h.symbol}`}>{h.name}</a>
        <b className={h.net >= 0 ? 'up' : 'down'}>{h.net_pct === null ? '−' : pct(h.net_pct)}</b>
        <div className="trk" role="img" aria-label={`평가손익 ${pct(h.net_pct ?? 0)}, ${amt(`${signed(h.net)}원`)}`} data-tip={`${h.name}\n평가손익 ${amt(`${signed(h.net)}원`)} (${pct(h.net_pct ?? 0)})`}>
          <i style={{ left: `${Math.min(50, at)}%`, width: `${Math.abs(at - 50)}%`, background: v >= 0 ? UP : DOWN }} />
          {h.stop && <u style={{ left: `${x((h.stop / h.avg - 1) * 100)}%` }} />}
          <u className="mid" />
        </div>
        <span>{amt(`${signed(h.net)}원`)}{talk && <> <Term id={h.net >= 0 ? 'win' : 'stuck'} /></>}</span>
      </div>
    })}
    <div className="ln axis"><span /><span /><span><i>−{lim}%</i><i>{word('avg')}</i><i>+{lim}%</i></span><span /></div>
  </div>
}
