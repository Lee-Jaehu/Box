import { useEffect, useId, useState, type ReactNode } from 'react'
import { get, Refused, usePoll, type Found, type Pin } from './api'
import { josa, pct, tone } from './format'
import { drop as forget, load } from './saved'
import { Mono, Turn } from './Phone'
import { Icon, usePhone } from './ui'
import { usLink } from './Us'

type Key = Pick<Pin, 'symbol' | 'us'>
const OLD = 'stockdash.pins.1'   // 서버로 옮기기 전에 브라우저에 두던 목록
const href = (p: Key) => (p.us ? usLink(p.symbol) : `#/stock/${p.symbol}`)
export const moveLink = (symbol: string) => `#/analysis/${symbol}`
const put = (p: Key) => get<Pin[]>('/api/pins', AbortSignal.timeout(15_000), { method: 'POST', body: { symbol: p.symbol, us: p.us } })
const take = (p: Key) => get<Pin[]>(`/api/pins?symbol=${encodeURIComponent(p.symbol)}&us=${p.us}`, AbortSignal.timeout(15_000), { method: 'DELETE' })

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

/** 종목 화면의 머리. 지금 종목, 찾기, 바로 옮겨 갈 종목들. 시세와 변동 원인이 함께 쓴다 */
export function StockHead({ stock, sub, view, strip }: { stock: (Key & { name: string }) | null; sub?: string | null; view: 'stock' | 'analysis'; strip?: ReactNode }) {
  const [turn, setTurn] = useState(0), [last, setLast] = useState<Pin[]>([]), [busy, setBusy] = useState(false), [failed, setFailed] = useState<string | null>(null), [edit, setEdit] = useState(false)
  const list = usePoll<Pin[]>(`/api/pins?turn=${turn}`, 30)   // 바꿀 때마다 새로 읽어, 먼저 떠난 조회가 새 목록을 덮지 않게 한다
  const pins = list.data ?? last
  useEffect(() => {
    let gone = false
    moving ??= move()
    moving.then(did => { if (did && !gone) setTurn(t => t + 1) }).catch(e => { moving = null; if (!gone) setFailed(`이 브라우저의 관심종목 이전 실패 · ${e instanceof Refused ? e.message : '새로고침 시 재시도'}`) })
    return () => { gone = true }
  }, [])
  const on = !!stock && pins.some(p => href(p) === href(stock)), phone = usePhone(), rows = phone && !stock && !strip
  // 휴대폰에서 넘기는 차례. 관심종목이면 관심종목끼리, 아니면 보유 종목끼리
  const held = usePoll<Found[]>(phone && stock && list.data && !on ? '/api/symbols' : null, 300).data ?? []
  const group: (Key & { name: string })[] = on ? pins : held, at = stock ? group.findIndex(p => href(p) === href(stock)) : -1
  const change = async (work: Promise<Pin[]>) => {
    setBusy(true)
    try { setLast(await work); setFailed(null) } catch (e) { setFailed(e instanceof Refused ? e.message : '서버 연결 끊김 · 관심종목 변경 실패') }
    setBusy(false)
    setTurn(t => t + 1)
  }
  const error = failed ?? (list.error && `관심종목 수신 실패 · ${list.error}`), link = (p: Pin) => (view === 'analysis' && !p.us ? moveLink(p.symbol) : href(p))
  return <div className={stock ? 'pick one' : 'pick'}>
    {phone && stock && <Turn at={at} what={on ? '관심' : '보유'} list={group.map(p => ({ name: p.name, href: view === 'analysis' && !p.us ? moveLink(p.symbol) : href(p) }))} />}
    <div className="who">
      {stock && <h2>{stock.name}<small>{[stock.symbol, sub].filter(Boolean).join(' · ')}</small>
        <button className="icon" aria-pressed={on} disabled={busy} aria-label={on ? '관심종목 해제' : '관심종목 추가'} onClick={() => void change(on ? take(stock) : put(stock))}><Icon name="star" fill={on} /></button></h2>}
      <Search to={f => link({ ...f })} />
    </div>
    <section className={strip ? 'pins strips' : rows ? 'pins rows' : 'pins'} aria-label={strip ? '변동 분석 종목' : '관심종목'} aria-busy={busy}>
      {rows && <h2>관심종목</h2>}{rows && list.data && !pins.length && <p className="empty">종목 화면의 별을 누르면 추가됨</p>}
      {rows && !edit && pins.map(p => <a className="move" key={href(p)} href={href(p)}><Mono name={p.name} /><span>{p.name}<small>{p.us && '미국 '}{p.symbol}</small></span><b className={tone(p.change)}>{p.change == null ? '' : pct(p.change)}</b></a>)}
      {strip ?? (!rows && pins.length > 0 && !edit && <ul>{pins.map(p => <li key={href(p)}><a href={link(p)} aria-current={stock && href(stock) === href(p) ? 'page' : undefined}>{p.name}
        {p.us ? <small className="faint">미국</small> : p.change != null && <small className={tone(p.change)}>{pct(p.change)}</small>}</a></li>)}</ul>)}
      {!strip && pins.length > 0 && <button className="icon" aria-label={edit ? '편집 완료' : '관심종목 편집'} aria-pressed={edit} onClick={() => setEdit(!edit)}><Icon name={edit ? 'check' : 'edit'} /></button>}
      {error && <p className="warnbar" role="alert">{error}</p>}
    </section>
    {edit && !strip && pins.length > 0 && <ul className="edit">{pins.map((p, i) => <li key={href(p)}><span>{p.name}</span>
      <button className="icon" disabled={busy || i === 0} aria-label={`${p.name}${josa(p.name, '을', '를')} 맨 앞으로`} onClick={() => void change(put(p))}><Icon name="up" /></button>
      <button className="icon" disabled={busy} aria-label={`${p.name} 관심종목 해제`} onClick={() => void change(take(p))}><Icon name="close" /></button></li>)}</ul>}
    {stock && !stock.us && <nav className="sibs" aria-label="종목 보기"><a href={href(stock)} aria-current={view === 'stock' ? 'page' : undefined}>시세</a><a href={moveLink(stock.symbol)} aria-current={view === 'analysis' ? 'page' : undefined}>변동 원인</a></nav>}
  </div>
}

/** 이름, 코드, 줄임말(삼전)로 종목 찾기 */
function Search({ to }: { to: (f: Found) => string }) {
  const id = useId()
  const [text, setText] = useState(''), [open, setOpen] = useState(false), [found, setFound] = useState<Found[]>([]), [at, setAt] = useState(0)
  const [state, setState] = useState<'wait' | 'done' | 'failed'>('wait')
  useEffect(() => {
    if (!open) return
    const stop = new AbortController()
    const t = window.setTimeout(() => {
      get<Found[]>(`/api/symbols?q=${encodeURIComponent(text)}`, stop.signal)
        .then(r => { setFound(r); setAt(0); setState('done') })
        .catch(() => { if (!stop.signal.aborted) { setFound([]); setState('failed') } })
    }, 150)
    return () => { stop.abort(); window.clearTimeout(t) }
  }, [text, open])
  const go = (f: Found | undefined) => { if (f) { location.hash = to(f); setFound([]); setText(''); setOpen(false); (document.activeElement as HTMLElement | null)?.blur() } }
  return <div className="search">
    <input type="search" id={id} role="combobox" aria-label="종목 검색" aria-expanded={open} aria-controls={`${id}l`} aria-activedescendant={open && found[at] ? `${id}${at}` : undefined}
      autoComplete="off" value={text} placeholder="종목명, 코드" onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
      onChange={e => { setFound([]); setState('wait'); setAt(0); setText(e.target.value); setOpen(true) }} onKeyDown={e => {
        if (e.nativeEvent.isComposing) return
        if (e.key === 'ArrowDown') { e.preventDefault(); setAt(Math.max(0, Math.min(found.length - 1, at + 1))) }
        else if (e.key === 'ArrowUp') { e.preventDefault(); setAt(Math.max(0, at - 1)) }
        else if (e.key === 'Enter') go(found[at])
        else if (e.key === 'Escape') setOpen(false)
      }} />
    {open && <ul id={`${id}l`} role="listbox">
      {found.map((f, i) => <li key={`${f.us}${f.symbol}`} id={`${id}${i}`} role="option" aria-selected={i === at} onPointerDown={e => { e.preventDefault(); go(f) }}>
        <span>{f.name}</span><small>{f.held ? '보유 · ' : ''}{f.us ? '미국 ' : ''}{f.symbol}</small></li>)}
      {!found.length && <li className="none">{state === 'failed' ? '검색 실패 · 서버 연결 확인' : state === 'wait' ? '검색 중…' : text ? '검색 결과 없음' : '종목명 또는 코드를 입력하세요.'}</li>}
    </ul>}
  </div>
}
