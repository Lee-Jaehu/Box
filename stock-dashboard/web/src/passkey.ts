import { get } from './api'

/** 서버가 준 글자를 브라우저가 쓰는 바이트로, 서명은 다시 글자로 바꾼다. 브라우저의 변환 기능은 iOS 18.4부터라 쓰지 않는다 */
export const bytes = (text: string) => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
export const text = (raw: ArrayBuffer | null) => btoa(String.fromCharCode(...new Uint8Array(raw ?? new ArrayBuffer(0)))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=/g, '')

export const canPasskey = () => isSecureContext && 'PublicKeyCredential' in window
type Named = { id: string; type: 'public-key'; transports?: AuthenticatorTransport[] }
type Ask = Omit<PublicKeyCredentialRequestOptions, 'challenge' | 'allowCredentials'> & { challenge: string }
type Make = Omit<PublicKeyCredentialCreationOptions, 'challenge' | 'user' | 'excludeCredentials'> & { challenge: string; user: { id: string; name: string; displayName: string }; excludeCredentials?: Named[] }

const pack = (c: PublicKeyCredential, response: Record<string, string>) => ({ id: c.id, rawId: text(c.rawId), type: c.type, clientExtensionResults: {}, response })

export async function enter(): Promise<void> {
  const o = await get<Ask>('/api/login/ask', undefined, { method: 'POST' })
  const c = await navigator.credentials.get({ publicKey: { ...o, challenge: bytes(o.challenge), allowCredentials: [] } }) as PublicKeyCredential
  const r = c.response as AuthenticatorAssertionResponse
  await get('/api/login', undefined, { method: 'POST', body: pack(c, { clientDataJSON: text(r.clientDataJSON), authenticatorData: text(r.authenticatorData), signature: text(r.signature), userHandle: text(r.userHandle) }) })
}

export async function enroll(code: string, name: string): Promise<void> {
  const o = await get<Make>('/api/login/enroll/ask', undefined, { method: 'POST', body: { code } })
  const c = await navigator.credentials.create({ publicKey: { ...o, challenge: bytes(o.challenge), user: { ...o.user, id: bytes(o.user.id) },
    excludeCredentials: (o.excludeCredentials ?? []).map(x => ({ ...x, id: bytes(x.id) })) } }) as PublicKeyCredential
  const r = c.response as AuthenticatorAttestationResponse
  await get('/api/login/enroll', undefined, { method: 'POST', body: { code, name, credential: pack(c, { clientDataJSON: text(r.clientDataJSON), attestationObject: text(r.attestationObject) }) } })
}

export const why = (e: unknown) => {
  const name = (e as Error).name
  return name === 'NotAllowedError' ? '취소되었거나 시간 초과 · 다시 시도' : name === 'InvalidStateError' ? '이미 등록된 패스키 · 로그인으로 진행' : name === 'SecurityError' ? '등록한 주소로 접속 필요' : e instanceof TypeError ? '서버 연결 끊김' : (e as Error).message
}
