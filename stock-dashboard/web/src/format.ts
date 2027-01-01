export const won = (v: number) => Math.round(v).toLocaleString('ko-KR')

// 금액 숨기기. 실계좌의 금액과 수량은 반드시 amt()을 거쳐 화면, 설명, 읽어 주는 글에 나간다. 시세와 비율은 그대로 둔다
let covered = false
/** App이 다른 것을 그리기 전에 정한다. 그래서 새로고침할 때도 금액이 잠깐 보이지 않는다 */
export const cover = (on: boolean) => { covered = on }
export const isCovered = () => covered
export const amt = (text: string) => (covered ? '•••' : text)
/** 서버가 만든 문장 안의 금액 */
export const hush = (text: string) => (covered ? text.replace(/[+−-]?\d[\d,]*원/g, '•••') : text)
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

/** 차트의 조회 기간(거래일) */
export const PERIODS = [[20, '1개월'], [60, '3개월'], [250, '1년']] as const
