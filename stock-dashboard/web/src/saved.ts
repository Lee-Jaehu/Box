import { useState } from 'react'

/** 이 브라우저에만 남는 설정. 저장소가 막혀 있어도 화면은 떠야 한다 */
export function load(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

export function keep(key: string, value: string): boolean {
  try { localStorage.setItem(key, value); return true } catch { return false }
}

export function drop(key: string): void {
  try { localStorage.removeItem(key) } catch { /* 막혀 있으면 남아도 된다 */ }
}

/** 고른 값을 다음에 열 때도 쓴다. 저장하지 못하면 지금 화면에서만 바뀐다 */
export function useSaved<T extends string | number>(key: string, first: T, allowed: readonly T[]): [T, (v: T) => void] {
  const [v, set] = useState<T>(() => allowed.find(a => String(a) === load(key)) ?? first)
  return [v, next => { keep(key, String(next)); set(next) }]
}
