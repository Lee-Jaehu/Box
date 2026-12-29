import { useCallback, useEffect, useRef, useState } from 'react'
import { get, LOCKED, usePoll } from './api'
import { hm, mdk } from './format'
import type { Who } from './Login'
import { bytes, text } from './passkey'
import { keep, load, drop } from './saved'
import { Card, Wait } from './ui'

type Device = { id: number; name: string; host: string; at: string; used_at: string | null; push: number }
type Devices = { rows: Device[]; hosts: string[] }

/** 등록 코드 발급과 삭제는 PC에서만. 휴대폰을 주운 사람이 자기 기기를 더하지 못하게 한다 */
export function DevicesCard({ who }: { who: Who | null }) {
  const got = usePoll<Devices>('/api/devices', 20), d = got.data
  const [code, setCode] = useState<{ code: string; until: number } | null>(null), [left, setLeft] = useState(0), [sure, setSure] = useState<number | null>(null), [error, say] = useState<string | null>(null)
  useEffect(() => {
    if (!code) return
    const tick = () => { const s = Math.ceil((code.until - Date.now()) / 1000); if (s <= 0) setCode(null); else setLeft(s) }
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  }, [code])
  const act = async (work: () => Promise<unknown>) => { say(null); try { await work() } catch (e) { say((e as Error).message) } }
  const make = () => act(async () => { const r = await get<{ code: string; minutes: number }>('/api/devices/code', undefined, { method: 'POST' }); setCode({ code: r.code, until: Date.now() + r.minutes * 60_000 }) })
  const remove = (id: number) => act(async () => { await get(`/api/devices/${id}`, undefined, { method: 'DELETE' }); setSure(null); got.retry() })
  const leave = () => act(async () => { await get('/api/login', undefined, { method: 'DELETE' }); dispatchEvent(new Event(LOCKED)) })
  if (!d) return <Card title="로그인 기기"><Wait got={got} what="로그인 기기" /></Card>
  return <Card title="로그인 기기" sub={who?.name ? `로그인 중 · ${who.name}` : 'VPN으로 접속하는 휴대폰'}
    right={who?.name ? <button className="lk" onClick={() => void leave()}>로그아웃</button> : who?.local && d.hosts.length > 0 && !code && <button className="lk" onClick={() => void make()}>등록 코드 발급</button>}>
    {error && <p className="warnbar" role="alert">{error}</p>}
    {who?.local && !d.hosts.length && <p className="note">휴대폰 접속 주소 미설정 · 설치와 설정 문서 9절</p>}
    {code && <div className="code"><b role="status">{code.code}</b><span>{Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')} 남음</span><p>휴대폰에서 https://{d.hosts[0]} 접속 후 '이 기기 등록'에 입력</p></div>}
    {d.rows.length ? <ul className="devices">{d.rows.map(r => <li key={r.id}><div><b>{r.name}</b><small>{r.used_at ? `마지막 로그인 ${mdk(r.used_at)} ${hm(r.used_at)}` : `등록 ${mdk(r.at)}`}{r.push > 0 && ' · 알림 켜짐'}</small></div>
      {who?.local && (sure === r.id ? <span className="tools"><button className="lk stop" onClick={() => void remove(r.id)}>삭제 확인</button><button className="lk" onClick={() => setSure(null)}>취소</button></span>
        : <button className="lk" aria-label={`${r.name} 삭제`} onClick={() => setSure(r.id)}>삭제</button>)}</li>)}</ul> : <p className="empty">등록한 기기 없음</p>}
    <p className="note">12시간 미사용 또는 7일 경과 시 재로그인{!who?.local && ' · 등록과 삭제는 PC에서만 가능'}</p>
  </Card>
}

// ───────────── 알림 ─────────────
type Push = { key: string | null; alive: boolean; choice: { id: string; name: string }[]; night: [number, number]; kinds: string[] | null; error: string | null; tested: boolean }
const LAST = 'stockdash.push', post = <T,>(path: string, body: unknown, method: 'POST' | 'DELETE' = 'POST') => get<T>(path, undefined, { method, body })
const can = () => isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
const current = async () => can() ? await (await navigator.serviceWorker.getRegistration())?.pushManager.getSubscription() ?? null : null
const pack = (s: PushSubscription, kinds: string[]) => ({ endpoint: s.endpoint, p256dh: text(s.getKey('p256dh')), auth: text(s.getKey('auth')), kinds })

/** 켜 둔 브라우저가 주소를 새로 받았으면 서버에 다시 적는다. 휴대폰은 가끔 알림 주소를 바꾼다 */
export async function refreshPush(): Promise<void> {
  const kinds = load(LAST)
  if (kinds === null || !can() || Notification.permission !== 'granted') return
  try {
    const s = await current()
    if (s && (await post<Push>('/api/push/look', { endpoint: s.endpoint })).kinds === null) await post('/api/push', pack(s, kinds.split(',').filter(Boolean)))
  } catch { /* 다음에 열 때 다시 본다 */ }
}

export function NoticeCard() {
  const [d, set] = useState<Push | null>(null), [at, setAt] = useState<string | null>(null), [busy, setBusy] = useState(false), [error, say] = useState<string | null>(null), [wait, setWait] = useState(false)
  const look = useCallback(async () => {
    try { const s = await current(); setAt(s?.endpoint ?? null); const r = await post<Push>('/api/push/look', { endpoint: s?.endpoint ?? null }); set(r); return r } catch (e) { say((e as Error).message); return null }
  }, [])
  useEffect(() => { void look() }, [look])
  useEffect(() => {
    if (!wait) return
    const from = Date.now(), timer = window.setInterval(async () => { const r = await look(); if (r?.tested || r?.error || Date.now() - from > 60_000) setWait(false) }, 3000)
    return () => window.clearInterval(timer)
  }, [wait, look])
  const run = async (work: () => Promise<unknown>) => { setBusy(true); say(null); try { await work() } catch (e) { say((e as Error).name === 'NotAllowedError' ? '브라우저 설정에서 알림이 차단됨' : (e as Error).message) } finally { setBusy(false) } }
  const store = async (s: PushSubscription, kinds: string[]) => { set(await post<Push>('/api/push', pack(s, kinds))); setAt(s.endpoint); keep(LAST, kinds.join(',')) }
  const on = () => run(async () => {
    if (await Notification.requestPermission() !== 'granted') throw new Error('브라우저 설정에서 알림이 차단됨')
    await navigator.serviceWorker.register('/sw.js')
    const reg = await navigator.serviceWorker.ready
    await (await reg.pushManager.getSubscription())?.unsubscribe()       // 서버의 키가 바뀌었을 수 있어 늘 새로 받는다
    await store(await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(d!.key!) }), load(LAST)?.split(',').filter(Boolean) ?? d!.choice.map(c => c.id))
  })
  const off = () => run(async () => { const s = await current(); if (s) { await post('/api/push', { endpoint: s.endpoint }, 'DELETE'); await s.unsubscribe() }; drop(LAST); await look() })
  // 누르면 바로 바뀌고, 저장은 누른 순서대로 한다. 실패하면 서버에 있는 대로 되돌린다
  const line = useRef(Promise.resolve())
  const pick = (id: string, yes: boolean) => {
    const kinds = d!.choice.map(c => c.id).filter(k => (k === id ? yes : d!.kinds!.includes(k)))
    say(null); set({ ...d!, kinds })
    line.current = line.current.then(async () => { const s = await current(); if (s) await post('/api/push', pack(s, kinds)); keep(LAST, kinds.join(',')) }).catch(async e => { await look(); say((e as Error).message) })
  }
  const ios = /iPhone|iPad/.test(navigator.userAgent), kinds = d?.kinds ?? null
  return <Card title="알림" sub="건수만 표시 · 종목과 금액 미포함"
    right={d && can() && (kinds ? <button className="lk" disabled={busy} onClick={() => void off()}>알림 끄기</button> : d.key && <button className="lk" disabled={busy} onClick={() => void on()}>알림 켜기</button>)}>
    {error && <p className="warnbar" role="alert">{error}</p>}
    {!can() ? <p className="note">{ios ? 'iPhone·iPad는 홈 화면에 추가한 앱에서만 지원 · 공유 › 홈 화면에 추가' : '이 브라우저에서는 알림 미지원'}</p> : !d ? !error && <p className="empty" role="status">불러오는 중…</p> : <>
      {!d.alive && <p className="warnbar"><b>알림 프로그램 꺼짐</b> {kinds ? '켜질 때까지 발송 중단' : 'PC에서 실행 필요'}</p>}
      {d.error && <p className="warnbar"><b>발송 실패</b> {d.error}</p>}
      {kinds && <><fieldset disabled={busy}><legend className="sr">받을 알림</legend><div className="set"><div className="checks">{d.choice.map(c => <label className="check" key={c.id}><input type="checkbox" checked={kinds.includes(c.id)} onChange={e => pick(c.id, e.target.checked)} />{c.name}</label>)}</div></div></fieldset>
        <div className="tools"><button className="lk" disabled={busy || wait || !d.alive} onClick={() => void run(async () => { await post('/api/push/test', { endpoint: at }); setWait(true) })}>시험 알림 발송</button><span className="sub" role="status">{wait ? '발송 중…' : d.tested ? '발송 완료' : ''}</span></div></>}
      <p className="note">{d.night[0]}시~{d.night[1]}시에는 긴급 알림만 발송 · 새 기기 등록 알림은 항상 발송</p></>}
  </Card>
}
