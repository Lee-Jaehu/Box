import { createContext, useContext, type ReactNode } from 'react'
import data from '../../screens/terms.json'

export type Voice = 'talk' | 'plain'
export const DICT = data
const BY_ID = new Map(data.terms.map(t => [t.id, t]))
export const VoiceContext = createContext<Voice>('plain')

function term(id: string) {
  const t = BY_ID.get(id)
  if (!t) throw new Error(`terms.json에 없는 용어: ${id}`)
  return t
}

/** 차트 글자처럼 뜻을 붙일 수 없는 곳에 쓴다 */
export function useWord() {
  const voice = useContext(VoiceContext)
  return (id: string) => term(id)[voice]
}

/** 커뮤니티 말투에서는 점선 밑줄이 생기고, 올리거나 누르면 쉬운 뜻이 나온다 */
export function Term({ id, children }: { id: string; children?: ReactNode }) {
  const voice = useContext(VoiceContext)
  const t = term(id)
  if (voice === 'plain') return <>{t.plain}</>
  return <button type="button" className="w" data-tip={`${t.talk}: ${t.mean}`} aria-description={t.mean}>{children ?? t.talk}</button>
}
