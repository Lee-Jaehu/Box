import { useEffect, type ReactNode } from 'react'
import { isCovered } from './format'
import { Icon } from './ui'

/** 휴대폰 메뉴의 그림. 한 가지 굵기의 선으로만 그린다 */
const GLYPHS = {
  home: 'M3.5 10.5L12 3.5l8.5 7V20H15v-6H9v6H3.5z', search: 'M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0zM15.3 15.3L20.5 20.5', pulse: 'M2.5 12.5h4.5l3-8 4 15 3-7h4.5', trend: 'M3 17.5l6-6 4 3.5 7.5-9M15 6h5.5v5.5', more: 'M4 6.5h16M4 12h16M4 17.5h16',
  wallet: 'M20 8.5H5.5a2 2 0 0 1 0-4H18v4M3.5 6.5V18a2 2 0 0 0 2 2H20V8.5M20 12.5h-4.5v3.5H20', branch: 'M3.5 12h6M9.5 12l5-6h6M9.5 12l5 6h6', aim: 'M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0z', sift: 'M3.5 5h17L14 12.5V19l-4-2v-4.5z',
  seal: 'M12 3l7.5 3v5.5c0 4.5-3 7.8-7.5 9.5-4.5-1.7-7.5-5-7.5-9.5V6zM8.5 12l2.5 2.5 4.5-5', check: 'M8 12.5l3 3 5.5-6.5M4 4h16v16H4z', layers: 'M3 8l9-4.5L21 8l-9 4.5zM3 12.5l9 4.5 9-4.5M3 16.5l9 4.5 9-4.5', sun: 'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4', why: 'M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0zM9.5 9.7a2.5 2.5 0 1 1 3.6 2.2c-.8.4-1.1.9-1.1 1.8M12 16.5v.1', book: 'M12 6.5C9.5 4.5 6 4.5 3 5v14c3-.5 6.5-.5 9 1.5 2.5-2 6-2 9-1.5V5c-3-.5-6.5-.5-9 1.5zM12 6.5v14',
} as const
export type Glyph = keyof typeof GLYPHS
export const Pic = ({ name }: { name: Glyph }) => <svg className="i pic" viewBox="0 0 24 24" aria-hidden="true"><path d={GLYPHS[name]} /></svg>

/** 목록에서 종목을 빨리 찾게 하는 글자. 색에는 뜻이 없으므로 한 가지만 쓴다. 회사 로고를 쓰지 않는 까닭은 docs/13 3절 */
export function Mono({ name }: { name: string }) {
  const words = name.trim().split(/\s+/), last = words.length > 1 ? words.at(-1)![0]! : ''
  return <i className="mono" aria-hidden="true">{name.trim()[0]}{last}</i>
}

/** 금액 숨기기. 평가액 옆과 설정에서 바꾼다 */
export function Eye({ set }: { set: (on: boolean) => void }) {
  const on = isCovered()
  return <button className="icon eye" aria-pressed={on} aria-label="금액 숨기기" onClick={() => set(!on)}><Icon name={on ? 'shut' : 'eye'} /></button>
}

type Step = { name: string; href: string }

/** 옆으로 스스로 움직이는 것(차트, 표, 메뉴) 위에서 시작한 밀기는 종목을 넘기지 않는다 */
function busy(at: Element | null) {
  for (let e = at; e && e !== document.body; e = e.parentElement)
    if (e.matches('.plot, input, select, dialog') || (e.scrollWidth > e.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(e).overflowX))) return true
  return false
}

/** 종목 화면의 앞뒤 종목. 버튼과 좌우로 밀기가 같은 일을 한다. 넘긴 종목은 뒤로 가기에 쌓지 않아 한 번에 목록으로 돌아간다 */
export function Turn({ list, at, what }: { list: Step[]; at: number; what: ReactNode }) {
  const prev = list[at - 1]?.href, next = list[at + 1]?.href
  useEffect(() => {
    let from: { x: number; y: number; t: number } | null = null
    const go = (href: string | undefined) => { if (href) location.replace(href) }
    const down = (e: TouchEvent) => {
      const t = e.touches[0]!
      // 화면 양 끝은 휴대폰의 뒤로 가기 몸짓이 쓴다
      from = e.touches.length === 1 && t.clientX > 28 && t.clientX < innerWidth - 28 && !busy(e.target as Element) ? { x: t.clientX, y: t.clientY, t: e.timeStamp } : null
    }
    const up = (e: TouchEvent) => {
      const t = e.changedTouches[0]!
      if (from && !e.touches.length) {
        const x = t.clientX - from.x, y = t.clientY - from.y
        if (Math.abs(x) > 64 && Math.abs(x) > Math.abs(y) * 2 && e.timeStamp - from.t < 700) go(x < 0 ? next : prev)
      }
      from = null
    }
    const main = document.getElementById('content')!
    main.addEventListener('touchstart', down, { passive: true })
    main.addEventListener('touchend', up, { passive: true })
    return () => { main.removeEventListener('touchstart', down); main.removeEventListener('touchend', up) }
  }, [prev, next])
  const step = (s: Step | undefined, way: 'prev' | 'next', word: string) =>
    <button className="icon" disabled={!s} aria-label={s ? `${word} 종목 ${s.name}` : `${word} 종목 없음`} onClick={() => location.replace(s!.href)}><Icon name={way} /></button>
  return <nav className="turn" aria-label="종목 이동"><a href="#/stock"><Icon name="prev" />목록</a>
    {list.length > 1 && at >= 0 && <div>{step(list[at - 1], 'prev', '이전')}<span>{what} {at + 1}/{list.length}</span>{step(list[at + 1], 'next', '다음')}</div>}</nav>
}
