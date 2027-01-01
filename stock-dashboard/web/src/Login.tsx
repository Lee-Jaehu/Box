import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { get, LOCKED } from './api'
import { canPasskey, enroll, enter, why } from './passkey'

export type Who = { local: boolean; need: boolean; name: string | null; known: boolean }

/** 로그인해야 하는 주소면 화면을 아예 만들지 않는다. 쓰는 중에 시간이 지나도 여기로 돌아온다 */
export function Gate({ children }: { children: (who: Who | null) => ReactNode }) {
  const [who, set] = useState<Who | null>(null), [ready, setReady] = useState(false)
  const look = useCallback(async () => {
    try { set(await get<Who>('/api/login')) } catch { /* 서버가 꺼져 있으면 본 화면이 '연결 끊김'을 보인다 */ }
    setReady(true)
  }, [])
  useEffect(() => {
    const lock = () => { set(old => old && { ...old, need: true, name: null }); void look() }
    void look()
    addEventListener(LOCKED, lock)
    return () => removeEventListener(LOCKED, lock)
  }, [look])
  if (!ready) return null
  return who?.need && !who.name ? <Login known={who.known} done={look} /> : children(who)
}

const guess = () => /iPhone/.test(navigator.userAgent) ? 'iPhone' : /iPad/.test(navigator.userAgent) ? 'iPad' : /Android/.test(navigator.userAgent) ? 'Android' : /Mac/.test(navigator.userAgent) ? 'Mac' : /Windows/.test(navigator.userAgent) ? 'Windows PC' : '브라우저'

function Login({ known, done }: { known: boolean; done: () => Promise<void> }) {
  const [join, setJoin] = useState(!known), [code, setCode] = useState(''), [name, setName] = useState(guess), [busy, setBusy] = useState(false), [error, say] = useState<string | null>(null)
  useEffect(() => { document.title = '로그인 | 내 주식' }, [])
  const run = async (work: () => Promise<void>) => {
    setBusy(true); say(null)
    try { await work(); await done() } catch (e) { say(why(e)); if ((e as Error).name === 'InvalidStateError') setJoin(false) } finally { setBusy(false) }
  }
  return <main className="login">
    <p className="brand"><svg width="22" height="21" viewBox="0 0 18 17" aria-hidden="true"><path d="M0 10h4.6v7H0zM6.6 5h4.6v12H6.6zM13.2 0H18v17h-4.8z" /></svg>내 주식</p>
    <h1>{join ? '이 기기 등록' : '로그인'}</h1>
    {error && <p className="warnbar" role="alert">{error}</p>}
    {!canPasskey() ? <p className="warnbar" role="alert"><b>패스키 사용 불가</b> {isSecureContext ? '최신 브라우저 필요' : 'https로 시작하는 주소로 접속 필요'}</p> : join ? <form onSubmit={e => { e.preventDefault(); void run(() => enroll(code, name)) }}>
      <p className="note">등록 코드는 PC 화면의 설정 › 로그인 기기에서 발급</p>
      <label>등록 코드<input type="text" value={code} onChange={e => setCode(e.target.value.toUpperCase())} placeholder="ABCD-2345" maxLength={9} autoComplete="off" autoCapitalize="characters" spellCheck={false} required /></label>
      <label>기기 이름<input type="text" value={name} onChange={e => setName(e.target.value)} maxLength={30} required /></label>
      <button className="go" disabled={busy || code.replace(/[^A-Z0-9]/g, '').length !== 8}>패스키로 등록</button>
    </form> : <><p className="note">지문, 얼굴 또는 화면 잠금으로 본인 확인</p><button className="go" disabled={busy} onClick={() => void run(enter)}>패스키로 로그인</button></>}
    <button className="lk" disabled={busy} onClick={() => { setJoin(!join); say(null) }}>{join ? '등록한 기기 로그인' : '새 기기 등록'}</button>
  </main>
}
