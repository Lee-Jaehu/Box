import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import type { Loaded } from './api'
import { signOf } from './format'
import { keep, load } from './saved'

const ICONS = {
  star: 'M9 2.2l2.1 4.4 4.7.6-3.5 3.3.9 4.7L9 12.9l-4.2 2.3.9-4.7L2.2 7.2l4.7-.6z', next: 'M7 4.5L11.5 9 7 13.5', prev: 'M11 4.5L6.5 9 11 13.5', eye: 'M1.6 9S4.4 4 9 4s7.4 5 7.4 5-2.8 5-7.4 5-7.4-5-7.4-5zM9 11.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4z', shut: 'M1.6 9S4.4 4 9 4s7.4 5 7.4 5-2.8 5-7.4 5-7.4-5-7.4-5zM3.4 15.2L14.6 2.8', up: 'M9 14V4.5M5 8.2L9 4.2l4 4', down: 'M9 4v9.5M5 9.8l4 4 4-4', close: 'M4.8 4.8l8.4 8.4M13.2 4.8l-8.4 8.4',
  plus: 'M9 4v10M4 9h10', minus: 'M4 9h10', tall: 'M9 2.5v13M5.8 5.6L9 2.4l3.2 3.2M5.8 12.4L9 15.6l3.2-3.2', check: 'M3.8 9.4l3.4 3.4 7-7.4', warn: 'M9 2.8L16 15H2zM9 7.6v3.4M9 13v.1', edit: 'M3 15h3l8-8-3-3-8 8z',
} as const

export const Icon = ({ name, fill, className = '' }: { name: keyof typeof ICONS; fill?: boolean; className?: string }) =>
  <svg className={`i ${className}`} viewBox="0 0 18 18" aria-hidden="true"><path d={ICONS[name]} fill={fill ? 'currentColor' : undefined} /></svg>

export function Card({ title, sub, right, children, className = '' }:
  { title?: ReactNode; sub?: ReactNode; right?: ReactNode; children?: ReactNode; className?: string }) {
  return <section className={`card ${className}`}>
    {title && <div className="head"><div><h2>{title}</h2>{sub && <span className="sub">{sub}</span>}</div>{right}</div>}
    {children}
  </section>
}

export function Kpi({ label, value, tone = '', children }: { label: ReactNode; value: ReactNode; tone?: string; children?: ReactNode }) {
  return <div><div className="l">{label}</div><div className={`v ${tone}`}>{value}</div>{children && <div className="d">{children}</div>}</div>
}

export function Tag({ kind = '', children }: { kind?: '' | 'r' | 'b' | 'ok' | 'me' | 'warn'; children: ReactNode }) {
  return <span className={`tag ${kind}`}>{children}</span>
}

/** 오르고 내린 값. 색만으로 구분하지 않게 세모를 함께 쓴다 */
export const Delta = ({ v, children }: { v: number; children: ReactNode }) =>
  <b className={v > 0 ? 'up' : v < 0 ? 'down' : ''}>{signOf(v)}{children}</b>

const BASIS = {
  fact: ['확인된 사실', '공시, 공식 발표, 실제 거래 자료'],
  est: ['통계적 추정', '과거 자료로 계산한 값. 원인을 뜻하지 않음'],
  word: ['AI 풀이', '공시 이름의 뜻을 AI가 풀이한 글. 내용은 원문 확인 필요'],
  ai: ['AI 가설', 'AI가 적은 설명. 자료로 확인되지 않음'],
} as const

/** 설명이 무엇에 기대는지. 움직인 이유를 말하는 구역에는 이 가운데 하나를 꼭 붙인다 */
export function Basis({ kind }: { kind: keyof typeof BASIS }) {
  const [name, help] = BASIS[kind]
  return <span className="basis" data-tip={help} tabIndex={0}>{name}</span>
}

export const Row = ({ label, children }: { label: ReactNode; children: ReactNode }) =>
  <div className="row"><span>{label}</span><b>{children}</b></div>

/** 통과 여부. 모르면 '대기' */
export const Result = ({ ok, words = ['통과', '미달', '대기'] }: { ok: boolean | null; words?: [string, string, string] }) =>
  <span className={ok ? 'res' : 'res no'}>{ok !== null && <Icon name={ok ? 'check' : 'close'} />}{ok === null ? words[2] : ok ? words[0] : words[1]}</span>

/** 늘 보일 필요는 없는 계산 기준. 접어 두고 필요할 때 연다 */
export function Help({ title = '계산 기준', children }: { title?: string; children: ReactNode }) {
  return <details><summary><Icon name="next" />{title}</summary><div className="note">{children}</div></details>
}

/** 근거와 검증 자료처럼 먼저 볼 필요가 없는 구역. id가 있으면 열어 둔 것을 기억한다 */
export function Fold({ title, id, children }: { title: string; id?: string; children: ReactNode }) {
  const key = `stockdash.fold.${id}`, [open] = useState(() => !!id && load(key) === 'open')
  return <details className="fold" open={open} onToggle={e => { if (id) keep(key, e.currentTarget.open ? 'open' : 'closed') }}><summary><Icon name="next" />{title}</summary><div className="stack">{children}</div></details>
}

export function Table({ title = '숫자로 보기', head, rows }: { title?: string; head: string[]; rows: (string | number)[][] }) {
  return <details><summary><Icon name="next" />{title}</summary><div className="scroll"><table>
    <thead><tr>{head.map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => j ? <td key={j}>{c}</td> : <th key={j}>{c}</th>)}</tr>)}</tbody>
  </table></div></details>
}

export function Seg<T extends string | number>({ label, items, value, pick }: { label: string; items: readonly (readonly [T, string])[]; value: T; pick: (v: T) => void }) {
  return <div className="seg" role="group" aria-label={label}>{items.map(([v, name]) => <button key={v} aria-pressed={v === value} onClick={() => pick(v)}>{name}</button>)}</div>
}

/** 휴대폰과 태블릿 세로 화면인지. style.css의 900px과 같다 */
const NARROW = matchMedia('(max-width:900px)')
export const usePhone = () => useSyncExternalStore(f => { NARROW.addEventListener('change', f); return () => NARROW.removeEventListener('change', f) }, () => NARROW.matches)

/** 받지 못했을 때. 남은 자료가 있으면 그렇다고 알리고, 없으면 그 자리에 오류를 둔다 */
export function Fail({ got, what }: { got: Loaded<unknown>; what: string }) {
  if (!got.error) return null
  return <p className="warnbar" role="alert"><b>{what} 수신 실패</b> {got.error}{got.data ? ' · 마지막 수신 자료 표시 중' : ''}<button className="lk" onClick={got.retry}>다시 시도</button></p>
}

/** 처음 받는 동안과 받지 못했을 때 */
export const Wait = ({ got, what }: { got: Loaded<unknown>; what: string }) => got.error ? <Fail got={got} what={what} /> : <p className="empty" role="status">불러오는 중…</p>

/** 차트를 실제 너비로 그린다. 줄여서 그리면 휴대폰에서 글자가 읽히지 않는다 */
export function Sized({ height, label, children }: { height: number; label: string; children: (width: number) => ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const seen = new ResizeObserver(([e]) => setWidth(Math.floor(e!.contentRect.width)))
    seen.observe(ref.current!)
    return () => seen.disconnect()
  }, [])
  return <div ref={ref} style={{ minHeight: height }}>
    {width > 0 && <svg width={width} height={height} role="img" aria-label={label}>{children(width)}</svg>}
  </div>
}

/** data-tip이 있는 곳의 설명. 마우스, 키보드, 손가락 모두 된다 */
export function Tooltip() {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const box = ref.current!
    const hide = () => { box.style.display = 'none' }
    const show = (text: string, x: number, y: number, finger = false) => {
      box.textContent = text
      box.style.display = 'block'
      box.style.left = `${Math.max(8, Math.min(innerWidth - box.offsetWidth - 8, finger ? x - box.offsetWidth / 2 : x + 14))}px`
      const above = y - box.offsetHeight - (finger ? 40 : 10)   // 손가락에 가리지 않게 더 띄운다
      box.style.top = `${above > 8 ? above : y + 22}px`
    }
    // 손가락은 처음 닿은 곳에 묶여 있어, 차트 위에서 밀면 지금 손가락 아래에 있는 것을 다시 찾아야 한다
    const at = (e: Event) => {
      const t = e.target as Element | null
      return (e instanceof PointerEvent && e.type === 'pointermove' && e.pointerType === 'touch' && t?.closest?.('.plot') ? document.elementFromPoint(e.clientX, e.clientY) : t)?.closest?.('[data-tip]')
    }
    const move = (e: PointerEvent) => { const t = at(e); if (t) show(t.getAttribute('data-tip')!, e.clientX, e.clientY, e.pointerType === 'touch'); else hide() }
    const focus = (e: FocusEvent) => { const t = at(e); if (t) { const r = t.getBoundingClientRect(); show(t.getAttribute('data-tip')!, r.left - 14, r.top) } }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') hide() }
    document.addEventListener('pointermove', move)
    document.addEventListener('pointerdown', move)
    document.addEventListener('focusin', focus)
    document.addEventListener('focusout', hide)
    document.addEventListener('keydown', key)
    document.addEventListener('scroll', hide, true)
    return () => {
      document.removeEventListener('pointermove', move)
      document.removeEventListener('pointerdown', move)
      document.removeEventListener('focusin', focus)
      document.removeEventListener('focusout', hide)
      document.removeEventListener('keydown', key)
      document.removeEventListener('scroll', hide, true)
    }
  }, [])
  return <div id="tip" role="status" ref={ref} />
}
