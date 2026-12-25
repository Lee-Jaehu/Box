import { useEffect, useState } from 'react'
import { get, Refused, usePoll, type Pin, type StockChart } from './api'
import { josa } from './format'
import { drop as forget, load } from './saved'
import { usLink } from './Us'

const OLD = 'stockdash.pins.1'   // 서버로 옮기기 전에 브라우저에 두던 목록
const href = (p: Pick<Pin, 'symbol' | 'us'>) => (p.us ? usLink(p.symbol) : `#/stock/${p.symbol}`)
const put = (p: Pick<Pin, 'symbol' | 'us'>) => get<Pin[]>('/api/pins', AbortSignal.timeout(15_000), { method: 'POST', body: { symbol: p.symbol, us: p.us } })
const take = (p: Pin) => get<Pin[]>(`/api/pins?symbol=${encodeURIComponent(p.symbol)}&us=${p.us}`, AbortSignal.timeout(15_000), { method: 'DELETE' })

/** 브라우저에 남은 옛 목록. 손으로 고칠 수 있으므로 모양을 확인하고 쓴다 */
function old(): Pin[] {
  try {
    const rows: unknown = JSON.parse(load(OLD) ?? '[]')
    return Array.isArray(rows) ? rows.filter(p => typeof p?.us === 'boolean' && typeof p.symbol === 'string' && (p.us ? /^[A-Z0-9./-]{1,16}$/ : /^[A-Z0-9]{6}$/).test(p.symbol)) : []
  } catch { return [] }
}

/** 옛 목록을 서버로 한 번 옮긴다. 다 옮겼을 때만 지우고, 없어진 종목은 넘어간다 */
let moving: Promise<boolean> | null = null
async function move(): Promise<boolean> {
  const rows = old()
  if (!rows.length) return false
  const there = await get<Pin[]>('/api/pins', AbortSignal.timeout(15_000))
  for (const p of rows.reverse()) if (!there.some(t => href(t) === href(p))) await put(p).catch(e => { if (!(e instanceof Refused && e.status === 404)) throw e })
  forget(OLD)
  return true
}

/** 관심종목. 서버에 두므로 PC와 휴대폰이 같고 아침 요약이 읽는다 */
export function Pins({ chart, us }: { chart: StockChart | null; us: boolean }) {
  const [turn, setTurn] = useState(0), [last, setLast] = useState<Pin[]>([]), [busy, setBusy] = useState(false), [failed, setFailed] = useState<string | null>(null)
  const list = usePoll<Pin[]>(`/api/pins?turn=${turn}`, 30)   // 바꿀 때마다 새로 읽어, 먼저 떠난 조회가 새 목록을 덮지 않게 한다
  const pins = list.data ?? last
  useEffect(() => {
    let gone = false
    moving ??= move()
    moving.then(did => { if (did && !gone) setTurn(t => t + 1) }).catch(e => { moving = null; if (!gone) setFailed(`이 브라우저에 있던 관심종목을 다 옮기지 못했어요. ${e instanceof Refused ? e.message : '화면을 새로 열면 다시 해 볼게요'}`) })
    return () => { gone = true }
  }, [])
  const now = chart && { name: chart.name, symbol: chart.symbol, us }
  const on = !!now && pins.some(p => href(p) === href(now))
  const change = async (work: Promise<Pin[]>) => {
    setBusy(true)
    try { setLast(await work); setFailed(null) } catch (e) { setFailed(e instanceof Refused ? e.message : '서버와 연결이 끊겨 바꾸지 못했어요') }
    setBusy(false)
    setTurn(t => t + 1)
  }
  const error = failed ?? (list.error && `관심종목을 읽지 못했어요. ${list.error}`)
  return <section className="pins" aria-label="관심종목" aria-busy={busy}>
    {now && <button className="lk" aria-pressed={on} disabled={busy} onClick={() => void change(on ? take(now) : put(now))}>
      <span aria-hidden>{on ? '★' : '☆'}</span> {on ? '관심종목에서 빼기' : '관심종목에 넣기'}</button>}
    {pins.length > 0 && <ul>{pins.map((p, i) => <li key={href(p)}>
      <a href={href(p)} aria-current={now && href(now) === href(p) ? 'page' : undefined}>{p.name}{p.us && <small>미국</small>}</a>
      {i > 0 && <button disabled={busy} aria-label={`${p.name}${josa(p.name, '을', '를')} 맨 앞으로`} title="맨 앞으로" onClick={() => void change(put(p))}>↑</button>}
      <button disabled={busy} aria-label={`${p.name}${josa(p.name, '을', '를')} 관심종목에서 빼기`} title="빼기" onClick={() => void change(take(p))}>×</button></li>)}</ul>}
    {pins.length > 0 && <small>새 공시와 일정이 <a href="#/brief">아침 요약</a>에 나와요</small>}
    {error && <p className="warnbar" role="alert">{error}</p>}
  </section>
}
