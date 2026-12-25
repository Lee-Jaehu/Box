import { useEffect, useRef, useState, type ReactNode } from 'react'

export function Card({ title, sub, right, children, className = '' }:
  { title?: ReactNode; sub?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {title && <div className="head"><div><h2>{title}</h2>{sub && <><span className="bar" /><span className="sub">{sub}</span></>}</div>{right}</div>}
      {children}
    </section>
  )
}

export function Kpi({ label, value, tone = '', children }: { label: ReactNode; value: ReactNode; tone?: string; children?: ReactNode }) {
  return <div><div className="l">{label}</div><div className={`v ${tone}`}>{value}</div>{children}</div>
}

export function Tag({ kind = '', children }: { kind?: '' | 'r' | 'b' | 'ok' | 'me'; children: ReactNode }) {
  return <span className={`tag ${kind}`}>{children}</span>
}

const BASIS = {
  fact: ['', '확인된 사실', '공시, 공식 발표, 실제 거래 자료예요'],
  est: ['', '통계적 추정', '지난 자료로 계산한 값이에요. 원인이라는 뜻은 아니에요'],
  sum: ['me', 'AI 요약', 'AI가 저장된 줄을 이어 적은 글이에요. 줄에 없는 숫자나 이유가 든 문장은 버려요'],
  ai: ['me', 'AI 가설', 'AI가 적은 설명이에요. 자료로 확인한 것이 아니에요'],
} as const

/** 설명이 무엇에 기대는지. 움직인 이유를 말하는 카드에는 이 가운데 하나를 꼭 붙인다 */
export function Basis({ kind }: { kind: keyof typeof BASIS }) {
  const [color, name, help] = BASIS[kind]
  return <span className={`tag ${color}`} data-tip={help} tabIndex={0}>{name}</span>
}

export const Row = ({ label, children }: { label: ReactNode; children: ReactNode }) =>
  <div className="row"><span>{label}</span><b>{children}</b></div>

export function Table({ title, head, rows }: { title: string; head: string[]; rows: (string | number)[][] }) {
  return (
    <details><summary>{title}</summary><div className="scroll"><table>
      <thead><tr>{head.map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => j ? <td key={j}>{c}</td> : <th key={j}>{c}</th>)}</tr>)}</tbody>
    </table></div></details>
  )
}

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
    const show = (text: string, x: number, y: number) => {
      box.textContent = text
      box.style.display = 'block'
      box.style.left = `${Math.max(8, Math.min(innerWidth - box.offsetWidth - 8, x + 14))}px`
      const above = y - box.offsetHeight - 10
      box.style.top = `${above > 8 ? above : y + 22}px`
    }
    const at = (e: Event) => (e.target as Element | null)?.closest?.('[data-tip]')
    const move = (e: PointerEvent) => { const t = at(e); if (t) show(t.getAttribute('data-tip')!, e.clientX, e.clientY); else hide() }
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
