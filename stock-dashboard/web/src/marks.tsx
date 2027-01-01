import type { Mark, Signal } from './api'
import { Term } from './terms'

export const factorLink = (id: string) => `#/factors/${encodeURIComponent(id)}`
export const step = (d: { step: number; diff: boolean }, sign = '+') => d.diff ? `${sign}${d.step}%p` : `${sign}${+(d.step * 100).toFixed(2)}%`

const MARK: Record<Mark, { kind: '' | 'ok' | 'warn' | 'me'; name?: string; help: string }> = {
  '확인': { kind: 'ok', help: '학습 기간, 검증 기간, 이후 자료에서 모두 기준 통과. 인과관계는 미확정' },
  '흔들림': { kind: '', name: '약화 조짐', help: '확인된 관계이나 최근 자료에서 크기가 줄어드는 중' },
  '약해짐': { kind: 'warn', name: '약화', help: '과거에 확인됐으나 최근 자료에서는 유의하지 않음' },
  '새로 찾음': { kind: 'me', name: '관찰 중', help: '기준을 처음 통과. 60거래일 후 재확인' },
  '근거 부족': { kind: '', help: '기준 미달. 영향이 없다는 뜻은 아님' },
  '시장 값': { kind: '', name: '시장 지표', help: '모든 종목에 같은 값이라 종목 간 비교 불가' },
  '제안': { kind: 'me', name: '검토 대기', help: 'AI가 제안한 가설. 승인 후 검증' }, '기각': { kind: '', help: '사용하지 않는 가설' },
}
export const MarkTag = ({ mark }: { mark: Mark }) => <span className={`tag ${MARK[mark].kind}`} data-tip={MARK[mark].help} tabIndex={0}>{markName(mark)}</span>
export const markName = (mark: Mark) => MARK[mark].name ?? mark

export const moveLink = (symbol: string) => `#/analysis/${symbol}`

/** 지금 가격과 거래 제한으로 본 상태 */
export function nowTag(r: Signal, current: boolean) {
  if (r.status === 'out') return <span className="faint">{r.reason ?? '제외'}</span>
  if (!current) return <span className="faint">지난 기록</span>
  if (r.status === 'over') return <b className="old"><Term id="chase" /></b>
  return r.price === null ? <span className="faint">시세 대기</span> : '상한 이내'
}
