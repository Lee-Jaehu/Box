import { useState } from 'react'
import { usePoll, type Morning, type MorningLine, type MorningPage } from './api'
import { hm, md, mdk, pct, tone } from './format'
import { Basis, Card, Tag } from './ui'
import { usLink } from './Us'

const FIRST = ['SPX', 'NASDAQ', 'SOX', 'USDKRW', 'US10Y', 'WTI']   // 종합 현황에 먼저 보일 값
const size = (v: number, unit: string) => v.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace('-', '−') + unit
const move = (v: number, diff: boolean) => (diff ? pct(v / 100).replace('%', '%p') : pct(v))
const stock = (x: MorningLine) => (x.us ? usLink(x.symbol!) : `#/stock/${x.symbol}`)

const Move = ({ v, diff }: { v: number; diff: boolean }) => <b className={tone(v)}>{move(v, diff)}</b>

/** 줄이 기대는 곳. 이것이 없는 줄은 서버가 저장하지 않는다 */
function Source({ x, b }: { x: MorningLine; b: Morning }) {
  const out = x.url.startsWith('http')
  return <small className="from"><a href={x.url} {...(out && { target: '_blank', rel: 'noreferrer' })}>{x.place}</a>{x.as_of.slice(0, 4) !== b.day.slice(0, 4) && `${x.as_of.slice(0, 4)}년 `}{mdk(x.as_of)}{out ? ' 자료' : '까지의 자료로 계산'}{out && <span>{md(x.got_at)} {hm(x.got_at)}에 받음</span>}</small>
}

function Name({ x }: { x: MorningLine }) {
  return <><a href={stock(x)}>{x.body.name}</a>{x.held && <Tag>보유</Tag>}</>
}

/** 공시가 한 줄도 없을 때. 받지 못한 날에 '없다'고 적지 않는다 */
const noFilings = (b: Morning) => (b.failed.includes('공시') ? '공시를 새로 받지 못해서 새 공시가 있는지 아직 몰라요.'
  : b.watching ? '내 종목의 새 공시는 없어요.' : '종목 화면에서 관심종목을 넣거나 잔고를 받으면 새 공시를 보여드려요.')

/** S1의 맨 위 카드. 줄마다의 출처는 '모두 보기'에 있다 */
export function BriefCard() {
  const { data, error } = usePoll<MorningPage>('/api/brief', 60)
  const b = data?.brief
  if (error && !b) return <p className="warnbar" role="alert">아침 요약을 불러오지 못했어요. {error}</p>
  if (!data || (!b && !data.late)) return null
  if (!b?.today) return <section className="card slim"><i className={data.late ? 'dot off' : 'dot no'} /><b>오늘 요약이 아직 없어요</b>
    <span className="sub">{data.late ? '6시 50분까지 만들어야 하는데 늦었어요' : '거래일 아침 6시 40분에 만들어요'}</span>{b && <a className="more" href="#/brief">{mdk(b.day)} 요약 보기</a>}</section>
  const part = (id: string) => b.parts.find(p => p.id === id)!.lines
  const values = FIRST.map(id => part('market').find(x => x.body.id === id)).filter(x => !!x)
  const filings = part('filing'), rest = b.parts.filter(p => p.id !== 'market' && p.id !== 'filing' && p.lines.length)
  return <Card title="아침 요약" sub={`${hm(b.at)}에 만들었어요`} right={<a className="more" href="#/brief">모두 보기</a>}>
    {b.note && b.note.market.length > 0 && <p className="said"><Basis kind="sum" /> {b.note.market.map(n => n.text).join('. ')}</p>}
    {values.length > 0 && <dl className="vals">{values.map(x => <div key={x.no}><dt>{x.body.name}</dt><dd>{size(x.body.value!, x.body.unit!)} <Move v={x.body.change!} diff={x.body.diff!} /></dd></div>)}</dl>}
    {filings.length > 0 ? <ul className="moved linked">{filings.slice(0, 3).map(x => <li key={x.no}><span><Name x={x} /> {x.body.title}</span><a href={x.url} target="_blank" rel="noreferrer">원문</a>
      {x.body.plain && <small>{x.body.plain}</small>}</li>)}</ul> : <p className="note">{noFilings(b)}</p>}
    <p className="note">{[filings.length > 3 && `새 공시 ${filings.length - 3}건 더`, ...rest.map(p => `${p.name} ${p.lines.length}건`)].filter(Boolean).join(', ')}
      {b.failed.length > 0 && `${filings.length > 3 || rest.length ? '. ' : ''}받지 못한 것: ${b.failed.join(', ')}`}</p>
  </Card>
}

/** 아침 요약 한 장 */
export function BriefPage() {
  const [day, setDay] = useState<string | null>(null)
  const { data: d, error } = usePoll<MorningPage>(`/api/brief${day ? `?date=${day}` : ''}`, 60)
  if (!d) return <p className="empty" role={error ? 'alert' : undefined}>{error ?? '불러오는 중이에요.'}</p>
  const b = d.brief
  return <>
    {error && <p className="warnbar" role="alert">{error}. 아래는 마지막으로 받은 요약이에요.</p>}
    {d.late && <p className="warnbar" role="status">오늘 요약이 아직 없어요. 6시 50분까지 만들어야 하는데 늦었어요. <a href="#/sources">데이터 상태 보기</a></p>}
    {!b ? <section className="card"><p className="empty">거래일 아침 6시 40분에 만들어요. 지금 만들려면 서버에서 <code>stockdash brief</code>를 실행해 주세요.</p></section> : <>
      <section className="card slim"><b>{mdk(b.day)} 요약</b><span className="sub">{hm(b.at)}에 만들었어요. {mdk(b.since)}부터 새로 나온 것이에요</span>
        {d.days.length > 1 && <label className="date">날짜<select value={b.day} onChange={e => setDay(e.target.value === d.days[0] ? null : e.target.value)}>{d.days.map(x => <option key={x} value={x}>{mdk(x)}</option>)}</select></label>}</section>
      {b.failed.length > 0 && <p className="warnbar" role="status">{b.failed.join(', ')} 자료를 새로 받지 못했어요. 빠진 것이 있을 수 있어요.</p>}
      {b.note && (b.note.market.length > 0 || b.note.stocks.length > 0) && <Note b={b} />}
      <Market b={b} />
      <Filings b={b} />
      <div className="g2"><Schedule b={b} /><Care b={b} /></div>
      <Relations b={b} />
      {b.news.length > 0 && <details className="card news"><summary>원문 주소가 없는 뉴스 제목 {b.news.length}건</summary>
        <p className="note">증권사가 제목만 줘서 확인할 원문이 없어요. 그래서 요약에는 넣지 않았어요.</p>
        <ul className="moved">{b.news.map((n, i) => <li key={i}><span>{n.title}</span><small>{n.names.join(', ')}. {n.from}, {mdk(n.at)} {hm(n.at)}</small></li>)}</ul></details>}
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
  return <Card title="한눈에" sub="아래 줄을 이어 적은 글이에요" right={<Basis kind="sum" />}>
    <ul className="moved">{[...b.note!.market.map(n => ({ ...n, who: null })), ...b.note!.stocks.map(n => ({ ...n, who: name_of(n.symbol) }))].map((n, i) =>
      <li key={i}><p className="said">{n.who && <b>{n.who}. </b>}{n.text}</p>
        <small>근거: {n.nos.map((no, j) => <span key={no}>{j > 0 && ', '}<button className="to" onClick={() => toLine(no)}>{n.who ? '공시 줄' : name(no)}</button></span>)}</small></li>)}</ul>
  </Card>
}

function Market({ b }: { b: Morning }) {
  const rows = lines(b, 'market')
  return <Card title="밤사이 시장" sub="앞 거래일과 견준 값이에요" right={<Basis kind="fact" />}>
    {rows.length ? <div className="scroll"><table className="list vt"><thead><tr><th>이름</th><th>값</th><th>변화</th><th>확인할 곳</th></tr></thead>
      <tbody>{rows.map(x => <tr key={x.no} id={`line-${x.no}`} tabIndex={-1}><th>{x.symbol ? <a href={stock(x)}>{x.body.name}</a> : x.body.name}</th><td>{size(x.body.value!, x.body.unit!)}</td>
        <td><Move v={x.body.change!} diff={x.body.diff!} />{x.body.since && <small className="dim">쉰 사이 모두 <span>{move(x.body.since.change, x.body.diff!)}</span></small>}</td><td><Source x={x} b={b} /></td></tr>)}</tbody></table></div>
      : <p className="empty">받은 값이 없어요.</p>}
    {b.missing.length > 0 && <p className="note">아직 나오지 않은 값: {b.missing.map(m => m.name).join(', ')}. 앞 날짜의 값을 대신 적지 않았어요.</p>}
  </Card>
}

function Filings({ b }: { b: Morning }) {
  const rows = lines(b, 'filing')
  return <Card title="내 종목의 새 공시" sub={`보유와 관심 ${b.watching}종목`} right={<Basis kind="fact" />}>
    {rows.length ? <ul className="moved">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.body.title}</span>{x.body.plain && <p>{x.body.plain}</p>}<Source x={x} b={b} /></li>)}</ul>
      : <p className="empty">{noFilings(b)}</p>}
    {b.minor > 0 && <p className="note">자주 나오는 지분 보고 {b.minor}건은 뺐어요. 종목 화면에는 있어요.</p>}
    {!b.account && <p className="note">아직 잔고를 받지 않아 관심종목만 봤어요.</p>}
  </Card>
}

function Schedule({ b }: { b: Morning }) {
  const rows = lines(b, 'schedule')
  return <Card title="다가오는 일정" sub={`${mdk(b.until)}까지`}>
    {rows.length ? <ul className="moved tagged">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.body.d ? `${mdk(x.body.d)} ${x.body.what}` : `작년에는 ${mdk(x.body.last!)}에 잠정실적을 냈어요. 올해 날짜는 아직 몰라요`}</span><Basis kind={x.basis} /><Source x={x} b={b} /></li>)}</ul>
      : <p className="empty">내 종목의 배당과 권리락 일정이 없어요.</p>}
    {(b.closed.length > 0 || b.hours.length > 0) && <p className="note">{b.closed.length > 0 && `국내 장이 쉬는 날: ${b.closed.map(mdk).join(', ')}. `}{b.hours.map(h => `${mdk(h.d)}은 ${h.open}에 열어요. `)}</p>}
  </Card>
}

function Care({ b }: { b: Morning }) {
  const rows = lines(b, 'care'), felt = rows.some(x => x.basis === 'est')
  return <Card title="주의할 것" sub="새 거래 제한과 크게 닿을 수 있는 해외 움직임">
    {rows.length ? <ul className="moved tagged">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><span><Name x={x} /> {x.basis === 'fact' ? x.body.what
      : <>{x.body.driver} <Move v={x.body.move!} diff={x.body.diff!} />, 평균 반응 <Move v={x.body.effect!} diff={false} /></>}</span><Basis kind={x.basis} />
      {x.basis === 'est' && <p>지난 자료에서 이만큼 움직인 날의 평균이에요. 오차 ±{(x.body.err! * 100).toFixed(2)}%p</p>}<Source x={x} b={b} /></li>)}</ul>
      : <p className="empty">새로 걸린 거래 제한이나 크게 닿을 만한 움직임이 없어요.</p>}
    {felt && <p className="note">밤사이 움직임은 대부분 시가에 이미 반영돼요. 장이 열린 뒤에 더 오르거나 내린다는 뜻이 아니에요.</p>}
  </Card>
}

function Relations({ b }: { b: Morning }) {
  const rows = lines(b, 'relation')
  return <Card title="바뀐 영향 관계" sub="영향 요소 시험의 새 결과" right={<Basis kind="est" />}>
    {rows.length ? <ul className="moved">{rows.map(x => <li key={x.no} id={`line-${x.no}`} tabIndex={-1}><a href={x.url}>{x.body.name}</a><span>{x.body.was}<i>→</i><b>{x.body.now}</b></span><p>{x.body.reason}</p>
      <Source x={x} b={b} />{!!x.body.near?.length && <small>같은 업종의 내 종목: {x.body.near.join(', ')}</small>}</li>)}</ul>
      : <p className="empty">지난 요약 뒤에 바뀐 관계가 없어요. <a href="#/factors">영향 요소 보기</a></p>}
  </Card>
}
