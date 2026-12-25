import { useState } from 'react'
import { usePoll, type Morning, type MorningLine, type MorningPage } from './api'
import { markName } from './Factors'
import { hm, md, mdk, pct, pp, tone } from './format'
import { Basis, Card, Fail, Fold, Tag, Wait } from './ui'
import { usLink } from './Us'

const FIRST = ['SPX', 'NASDAQ', 'SOX', 'USDKRW', 'US10Y', 'WTI']   // 내 자산 화면에 먼저 보일 값
const size = (v: number, unit: string) => v.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace('-', '−') + unit
const move = (v: number, diff: boolean) => (diff ? pp(v / 100) : pct(v))
const stock = (x: MorningLine) => (x.us ? usLink(x.symbol!) : `#/stock/${x.symbol}`)

const Move = ({ v, diff }: { v: number; diff: boolean }) => <b className={tone(v)}>{move(v, diff)}</b>

/** 줄이 기대는 곳. 이것이 없는 줄은 서버가 저장하지 않는다 */
function Source({ x, b }: { x: MorningLine; b: Morning }) {
  const out = x.url.startsWith('http')
  return <small className="from"><a href={x.url} {...(out && { target: '_blank', rel: 'noreferrer' })}>{x.place}</a>{x.as_of.slice(0, 4) !== b.day.slice(0, 4) && `${x.as_of.slice(0, 4)}년 `}{mdk(x.as_of)}{out ? '' : '까지의 자료로 계산'}{out && <span>{md(x.got_at)} {hm(x.got_at)} 수신</span>}</small>
}

function Name({ x }: { x: MorningLine }) {
  return <><a href={stock(x)}>{x.body.name}</a>{x.held && <> <Tag>보유</Tag></>}</>
}

/** 공시가 한 줄도 없을 때. 받지 못한 날에 '없다'고 적지 않는다 */
const noFilings = (b: Morning) => (b.failed.includes('공시') ? '공시 수신 실패 · 신규 공시 여부 미확인' : b.watching ? '신규 공시 없음' : '보유·관심종목 없음')

/** S1 카드. 줄마다의 출처는 '전체 보기'에 있다 */
export function BriefCard() {
  const got = usePoll<MorningPage>('/api/brief', 60), { data } = got, b = data?.brief
  if (!data) return <Fail got={got} what="아침 요약" />
  if (!b && !data.late) return null
  if (!b?.today) return <section className="strip" style={{ flexBasis: '100%' }}><b>아침 요약</b><span className={data.late ? 'old' : 'faint'}>{data.late ? '오늘 요약 생성 지연' : '거래일 06:40 생성'}</span>{b && <a className="more" href="#/brief">{mdk(b.day)} 요약</a>}</section>
  const part = (id: string) => b.parts.find(p => p.id === id)!.lines
  const values = FIRST.map(id => part('market').find(x => x.body.id === id)).filter(x => !!x)
  const filings = part('filing'), rest = b.parts.filter(p => p.id !== 'market' && p.id !== 'filing' && p.lines.length)
  return <Card title="아침 요약" sub={`${hm(b.at)} 기준`} right={<a className="more" href="#/brief">전체 보기</a>}>
    {values.length > 0 && <dl className="vals">{values.map(x => <div key={x.no}><dt>{x.body.name}</dt><dd>{size(x.body.value!, x.body.unit!)} <Move v={x.body.change!} diff={x.body.diff!} /></dd></div>)}</dl>}
    {b.note && b.note.market.length > 0 && <p className="said"><Basis kind="sum" /> {b.note.market.map(n => n.text).join('. ')}</p>}
    {filings.length > 0 ? <ul className="moved linked">{filings.slice(0, 3).map(x => <li key={x.no}><span><Name x={x} /> {x.body.title}</span><a href={x.url} target="_blank" rel="noreferrer">원문</a>
      {x.body.plain && <small>{x.body.plain}</small>}</li>)}</ul> : <p className="note">{noFilings(b)}</p>}
    {(filings.length > 3 || rest.length > 0) && <p className="note">{[filings.length > 3 && `공시 ${filings.length - 3}건 추가`, ...rest.map(p => `${p.name} ${p.lines.length}건`)].filter(Boolean).join(' · ')}</p>}
    {b.failed.length > 0 && <p className="note old">미수신 · {b.failed.join(', ')}</p>}
  </Card>
}

/** 아침 요약 한 장 */
export function BriefPage() {
  const [day, setDay] = useState<string | null>(null)
  const got = usePoll<MorningPage>(`/api/brief${day ? `?date=${day}` : ''}`, 60), d = got.data
  if (!d) return <Wait got={got} what="아침 요약" />
  const b = d.brief
  return <>
    <Fail got={got} what="아침 요약" />
    {d.late && <p className="warnbar" role="status">오늘 요약 생성 지연 · <a href="#/sources">데이터 상태</a></p>}
    {!b ? <p className="empty">저장된 요약 없음 · 거래일 06:40 생성</p> : <>
      <section className="card bare slim"><b>{mdk(b.day)} {hm(b.at)} 기준</b><span className="sub">{mdk(b.since)} 이후 신규</span>
        {d.days.length > 1 && <label className="date">조회 날짜<select value={b.day} onChange={e => setDay(e.target.value === d.days[0] ? null : e.target.value)}>{d.days.map(x => <option key={x} value={x}>{mdk(x)}</option>)}</select></label>}</section>
      {b.failed.length > 0 && <p className="warnbar" role="status">{b.failed.join(', ')} 수신 실패 · 누락된 내용이 있을 수 있음</p>}
      {b.note && (b.note.market.length > 0 || b.note.stocks.length > 0) && <Note b={b} />}
      <Market b={b} />
      <Filings b={b} />
      <div className="g2"><Schedule b={b} /><Care b={b} /></div>
      <Relations b={b} />
      {b.news.length > 0 && <Fold title={`뉴스 제목 ${b.news.length}건`}><div><p className="note">증권사 제공 제목 · 원문 주소가 없어 요약에서 제외</p>
        <ul className="moved">{b.news.map((n, i) => <li key={i}><span>{n.title}</span><small>{n.names.join(', ')} · {n.from} · {mdk(n.at)} {hm(n.at)}</small></li>)}</ul></div></Fold>}
    </>}
  </>
}

const lines = (b: Morning, id: string) => b.parts.find(p => p.id === id)!.lines
const toLine = (no: number) => {
  const row = document.getElementById(`line-${no}`)
  row?.scrollIntoView({ block: 'center' })
  row?.focus({ preventScroll: true })
}

function Note({ b }: { b: Morning }) {
  const all = b.parts.flatMap(p => p.lines), name = (no: number) => all.find(x => x.no === no)?.body.name
  const name_of = (symbol: string) => all.find(x => x.symbol === symbol && !x.us)?.body.name
  return <Card title="요약" right={<Basis kind="sum" />}>
    <ul className="moved">{[...b.note!.market.map(n => ({ ...n, who: null })), ...b.note!.stocks.map(n => ({ ...n, who: name_of(n.symbol) }))].map((n, i) =>
      <li key={i}><p className="said">{n.who && <b>{n.who} </b>}{n.text}</p>
        <small>근거 {n.nos.map((no, j) => <span key={no}>{j > 0 && ', '}<button className="to" onClick={() => toLine(no)}>{n.who ? '공시' : name(no)}</button></span>)}</small></li>)}</ul>
  </Card>
}

function Market({ b }: { b: Morning }) {
  const rows = lines(b, 'market')
  return <Card title="해외 시장" sub="전 거래일 대비" right={<Basis kind="fact" />}>
    {rows.length ? <div className="scroll"><table className="list vt"><thead><tr><th>지표</th><th>값</th><th>변동</th><th>출처</th></tr></thead>
      <tbody>{rows.map(x => <tr key={x.no} id={`line-${x.no}`} tabIndex={-1}><th>{x.symbol ? <a href={stock(x)}>{x.body.name}</a> : x.body.name}</th><td>{size(x.body.value!, x.body.unit!)}</td>
        <td><Move v={x.body.change!} diff={x.body.diff!} />{x.body.since && <small className="dim">휴장 기간 누적 <span>{move(x.body.since.change, x.body.diff!)}</span></small>}</td><td><Source x={x} b={b} /></td></tr>)}</tbody></table></div>
      : <p className="empty">조회 내역 없음</p>}
    {b.missing.length > 0 && <p className="note">미발표 · {b.missing.map(m => m.name).join(', ')}</p>}
  </Card>
}

function Filings({ b }: { b: Morning }) {
  const rows = lines(b, 'filing')
  return <Card title="보유·관심종목 공시" sub={`${b.watching}종목`} right={<Basis kind="fact" />}>
    {rows.length ? <ul className="moved">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.body.title}</span>{x.body.plain && <p>{x.body.plain}</p>}<Source x={x} b={b} /></li>)}</ul>
      : <p className="empty">{noFilings(b)}</p>}
    {b.minor > 0 && <p className="note">임원·대주주 지분 보고 {b.minor}건 제외</p>}
    {!b.account && <p className="note">국내 잔고 미수신 · 관심종목만 조회</p>}
  </Card>
}

function Schedule({ b }: { b: Morning }) {
  const rows = lines(b, 'schedule')
  return <Card title="예정 일정" sub={`${mdk(b.until)}까지`}>
    {rows.length ? <ul className="moved tagged">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.body.d ? `${mdk(x.body.d)} ${x.body.what}` : `잠정실적 일정 미정 · 작년 ${mdk(x.body.last!)}`}</span><Basis kind={x.basis} /><Source x={x} b={b} /></li>)}</ul>
      : <p className="empty">조회 내역 없음</p>}
    {(b.closed.length > 0 || b.hours.length > 0) && <p className="note">{[b.closed.length > 0 && `국내 휴장 ${b.closed.map(mdk).join(', ')}`, ...b.hours.map(h => `${mdk(h.d)} ${h.open} 개장`)].filter(Boolean).join(' · ')}</p>}
  </Card>
}

function Care({ b }: { b: Morning }) {
  const rows = lines(b, 'care'), felt = rows.some(x => x.basis === 'est')
  return <Card title="주의 종목" sub="거래 제한·해외 시장 영향">
    {rows.length ? <ul className="moved tagged">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.basis === 'fact' ? x.body.what
      : <>{x.body.driver} <Move v={x.body.move!} diff={x.body.diff!} /> · 예상 반응 <Move v={x.body.effect!} diff={false} /></>}</span><Basis kind={x.basis} />
      {x.basis === 'est' && <p>과거 평균 반응 · 오차 ±{(x.body.err! * 100).toFixed(2)}%p</p>}<Source x={x} b={b} /></li>)}</ul>
      : <p className="empty">조회 내역 없음</p>}
    {felt && <p className="note">해외 변동은 대부분 시가에 반영 · 장중 방향 예측 아님</p>}
  </Card>
}

function Relations({ b }: { b: Morning }) {
  const rows = lines(b, 'relation')
  return <Card title="영향 요인 변경" sub="검증 결과" right={<Basis kind="est" />}>
    {rows.length ? <ul className="moved">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><a href={x.url}>{x.body.name}</a><span>{markName(x.body.was!)}<span className="arrow" aria-label="에서">→</span><b>{markName(x.body.now!)}</b></span><p>{x.body.reason}</p>
      <Source x={x} b={b} />{!!x.body.near?.length && <small>관련 보유·관심종목 {x.body.near.join(', ')}</small>}</li>)}</ul>
      : <p className="empty">변경 없음 · <a href="#/factors">영향 요인</a></p>}
  </Card>
}
