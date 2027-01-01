import { useState } from 'react'
import { usePoll, type Morning, type MorningLine, type MorningPage } from './api'
import { Move, move, Name, noFilings, size, stock } from './BriefCard'
import { hm, md, mdk } from './format'
import { markName } from './marks'
import { Basis, Card, Fail, Fold, Wait } from './ui'

/** 줄이 기대는 곳. 이것이 없는 줄은 서버가 저장하지 않는다 */
function Source({ x, b }: { x: MorningLine; b: Morning }) {
  const out = x.url.startsWith('http')
  return <small className="from"><a href={x.url} {...(out && { target: '_blank', rel: 'noreferrer' })}>{x.place}</a>{x.as_of.slice(0, 4) !== b.day.slice(0, 4) && `${x.as_of.slice(0, 4)}년 `}{mdk(x.as_of)}{out ? '' : '까지의 자료로 계산'}{out && <span>{md(x.got_at)} {hm(x.got_at)} 수신</span>}</small>
}

/** 아침 요약 한 장 */
export function BriefPage() {
  const [day, setDay] = useState<string | null>(null)
  const got = usePoll<MorningPage>(`/api/brief${day ? `?date=${day}` : ''}`, 300), d = got.data
  if (!d) return <Wait got={got} what="아침 요약" />
  const b = d.brief
  return <>
    <Fail got={got} what="아침 요약" />
    {d.late && <p className="warnbar" role="status">오늘 요약 생성 지연 · <a href="#/sources">데이터 상태</a></p>}
    {!b ? <p className="empty">저장된 요약 없음 · 거래일 06:40 생성</p> : <>
      <section className="card bare slim"><b>{mdk(b.day)} {hm(b.at)} 기준</b><span className="sub">{mdk(b.since)} 이후 신규</span>
        {d.days.length > 1 && <label className="date">조회 날짜<select value={b.day} onChange={e => setDay(e.target.value === d.days[0] ? null : e.target.value)}>{d.days.map(x => <option key={x} value={x}>{mdk(x)}</option>)}</select></label>}</section>
      {b.failed.length > 0 && <p className="warnbar" role="status">{b.failed.join(', ')} 수신 실패 · 누락된 내용이 있을 수 있음</p>}
      {b.note.length > 0 && <Note b={b} />}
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
  return <Card title="요약" right={<Basis kind="fact" />}>
    <ul className="moved">{b.note.map((n, i) => <li key={i}><p className="said">{n.text}</p>
      <small>근거 {n.nos.map((no, j) => <span key={no}>{j > 0 && ', '}<button className="to" onClick={() => toLine(no)}>{name(no)}</button></span>)}</small></li>)}</ul>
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
    {rows.length ? <ul className="moved">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.body.title}</span>{x.body.plain && <p>{x.body.plain}{x.body.by_ai && <> <Basis kind="word" /></>}</p>}<Source x={x} b={b} /></li>)}</ul>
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
