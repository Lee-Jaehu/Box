import { usePoll, type Morning, type MorningLine, type MorningPage } from './api'
import { hm, mdk, pct, pp, tone } from './format'
import { Card, Fail, Tag } from './ui'
import { usLink } from './Us'

const FIRST = ['SPX', 'NASDAQ', 'SOX', 'USDKRW', 'US10Y', 'WTI']   // 내 자산 화면에 먼저 보일 값
export const size = (v: number, unit: string) => v.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace('-', '−') + unit
export const move = (v: number, diff: boolean) => (diff ? pp(v / 100) : pct(v))
export const stock = (x: MorningLine) => (x.us ? usLink(x.symbol!) : `#/stock/${x.symbol}`)

export const Move = ({ v, diff }: { v: number; diff: boolean }) => <b className={tone(v)}>{move(v, diff)}</b>

export function Name({ x }: { x: MorningLine }) {
  return <><a href={stock(x)}>{x.body.name}</a>{x.held && <> <Tag>보유</Tag></>}</>
}

/** 공시가 한 줄도 없을 때. 받지 못한 날에 '없다'고 적지 않는다 */
export const noFilings = (b: Morning) => (b.failed.includes('공시') ? '공시 수신 실패 · 신규 공시 여부 미확인' : b.watching ? '신규 공시 없음' : '보유·관심종목 없음')

/** S1 카드. 줄마다의 출처는 '전체 보기'에 있다 */
export function BriefCard() {
  const got = usePoll<MorningPage>('/api/brief', 300), { data } = got, b = data?.brief
  if (!data) return <Fail got={got} what="아침 요약" />
  if (!b && !data.late) return null
  if (!b?.today) return <section className="strip" style={{ flexBasis: '100%' }}><b>아침 요약</b><span className={data.late ? 'old' : 'faint'}>{data.late ? '오늘 요약 생성 지연' : '거래일 06:40 생성'}</span>{b && <a className="more" href="#/brief">{mdk(b.day)} 요약</a>}</section>
  const part = (id: string) => b.parts.find(p => p.id === id)!.lines
  const values = FIRST.map(id => part('market').find(x => x.body.id === id)).filter(x => !!x)
  const filings = part('filing'), rest = b.parts.filter(p => p.id !== 'market' && p.id !== 'filing' && p.lines.length)
  return <Card title="아침 요약" sub={`${hm(b.at)} 기준`} right={<a className="more" href="#/brief">전체 보기</a>}>
    {values.length > 0 && <dl className="vals">{values.map(x => <div key={x.no}><dt>{x.body.name}</dt><dd>{size(x.body.value!, x.body.unit!)} <Move v={x.body.change!} diff={x.body.diff!} /></dd></div>)}</dl>}
    {b.note.length > 0 && <p className="said">{b.note.map(n => n.text).join('. ')}</p>}
    {filings.length > 0 ? <ul className="moved linked">{filings.slice(0, 3).map(x => <li key={x.no}><span><Name x={x} /> {x.body.title}</span><a href={x.url} target="_blank" rel="noreferrer">원문</a>
      {x.body.plain && <small>{x.body.plain}{x.body.by_ai && ' · AI 풀이'}</small>}</li>)}</ul> : <p className="note">{noFilings(b)}</p>}
    {(filings.length > 3 || rest.length > 0) && <p className="note">{[filings.length > 3 && `공시 ${filings.length - 3}건 추가`, ...rest.map(p => `${p.name} ${p.lines.length}건`)].filter(Boolean).join(' · ')}</p>}
    {b.failed.length > 0 && <p className="note old">미수신 · {b.failed.join(', ')}</p>}
  </Card>
}
