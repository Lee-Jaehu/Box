export const won = (v: number) => Math.round(v).toLocaleString('ko-KR')
export const usd = (v: number) => `$${v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
/** 차트의 돈 표시. axis는 자리가 좁은 눈금, full은 문장 안 */
export type Money = { axis: (v: number) => string; full: (v: number) => string }
export const WON: Money = { axis: v => won(v), full: v => `${won(v)}원` }
export const USD: Money = { axis: usd, full: usd }
export const signed = (v: number) => (v > 0 ? '+' : v < 0 ? '−' : '') + won(Math.abs(v))
export const pct = (v: number, digits = 2) => {
  const t = (Math.abs(v) * 100).toFixed(digits)
  return (Number(t) === 0 ? '' : v > 0 ? '+' : '−') + t + '%'
}
/** 오름과 내림 표시 */
export const signOf = (v: number) => (v > 0 ? '▲ ' : v < 0 ? '▼ ' : '')
/** 비율의 차이 */
export const pp = (v: number, digits = 2) => pct(v, digits).replace('%', '%p')
export const tone = (v: number | null | undefined) => (!v ? '' : v > 0 ? 'up' : 'down')
/** 2027-01-14 → 1/14 */
export const md = (d: string) => `${+d.slice(5, 7)}/${+d.slice(8, 10)}`
export const mdk = (d: string) => `${+d.slice(5, 7)}월 ${+d.slice(8, 10)}일`
export const hm = (iso: string) => iso.slice(11, 16)
/** 큰 금액: 68.5억 */
export const eok = (v: number) => (v >= 1e8 ? `${(v / 1e8).toFixed(v >= 1e10 ? 0 : 1)}억 원` : `${won(v / 1e4)}만 원`)
/** 끝 글자 받침에 맞춘 조사 */
export const josa = (word: string, withFinal: string, without: string) => {
  const code = word.charCodeAt(word.length - 1) - 0xac00
  return code >= 0 && code < 11172 && code % 28 > 0 ? withFinal : without
}
