import { useState } from 'react'
import type { StockChart } from './api'
import { josa } from './format'
import { keep, load } from './saved'
import { usLink } from './Us'

type Pin = { name: string; symbol: string; us: boolean }
const KEY = 'stockdash.pins.1'
const href = (p: Pin) => (p.us ? usLink(p.symbol) : `#/stock/${p.symbol}`)

/** 저장한 값은 손으로 고칠 수 있으므로 모양을 확인하고 쓴다 */
function read(): Pin[] {
  try {
    const rows: unknown = JSON.parse(load(KEY) ?? '[]')
    return Array.isArray(rows) ? rows.filter(p => typeof p?.us === 'boolean' && typeof p.name === 'string' && typeof p.symbol === 'string'
      && (p.us ? /^[A-Z0-9./-]{1,16}$/ : /^[A-Z0-9]{6}$/).test(p.symbol)) : []
  } catch { return [] }
}

/** 관심종목. 서버는 조회만 하므로 목록은 이 브라우저에 둔다 */
export function Pins({ chart, us }: { chart: StockChart | null; us: boolean }) {
  const [pins, set] = useState(read), [failed, setFailed] = useState(false)
  const now = chart && { name: chart.name, symbol: chart.symbol, us }
  const same = (a: Pin) => (b: Pin) => href(a) === href(b)
  const on = !!now && pins.some(same(now))
  // 다른 탭에서 바꾼 목록을 지우지 않게 저장된 것을 다시 읽고 고친다
  const save = (change: (rows: Pin[]) => Pin[]) => {
    const next = change(read()), ok = keep(KEY, JSON.stringify(next))
    setFailed(!ok)
    if (ok) set(next)
  }
  const drop = (p: Pin) => save(rows => rows.filter(x => !same(p)(x)))
  return <section className="pins" aria-label="관심종목">
    {now && <button className="lk" aria-pressed={on} onClick={() => (on ? drop(now) : save(rows => [now, ...rows.filter(x => !same(now)(x))]))}>
      <span aria-hidden>{on ? '★' : '☆'}</span> {on ? '관심종목에서 빼기' : '관심종목에 넣기'}</button>}
    {pins.length > 0 && <ul>{pins.map((p, i) => <li key={href(p)}>
      <a href={href(p)} aria-current={now && same(now)(p) ? 'page' : undefined}>{p.name}{p.us && <small>미국</small>}</a>
      {i > 0 && <button aria-label={`${p.name}${josa(p.name, '을', '를')} 맨 앞으로`} title="맨 앞으로" onClick={() => save(rows => [p, ...rows.filter(x => !same(p)(x))])}>↑</button>}
      <button aria-label={`${p.name}${josa(p.name, '을', '를')} 관심종목에서 빼기`} title="빼기" onClick={() => drop(p)}>×</button></li>)}</ul>}
    {pins.length > 0 && <small>이 브라우저에만 저장돼요</small>}
    {failed && <p className="warnbar" role="alert">저장하지 못했어요. 브라우저가 저장소를 막고 있는지 확인해 주세요.</p>}
  </section>
}
