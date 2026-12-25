import { Fragment, type ReactNode } from 'react'
import { usePoll, type Divided, type Found, type LiveStock, type Moment, type Movers, type MoveSource, type MoveState } from './api'
import { ticks } from './charts'
import { factorLink } from './Factors'
import { hm, josa, md, mdk, pct, tone, won } from './format'
import { Search } from './Stock'
import { moved, Parts } from './StockFactors'
import { Basis, Card, Kpi, Sized, Table, Tag } from './ui'

/** 이 화면들은 말투와 상관없이 기본 말만 쓴다. 이유를 설명하는 글에 속된 말이 섞이면 단정처럼 읽힌다 (docs/04 3.9절) */
const INK = '#2C2C3A', MUT = '#8E8FA6', ME = '#5546D6', GRID = '#EDEDF3', GAP = '#CFCAF5'
export const moveLink = (symbol: string) => `#/analysis/${symbol}`
const times = (z: number) => `${Math.abs(z).toFixed(1)}배`
const minutes = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 60_000)

const STATE: Record<MoveState, { kind: '' | 'ok' | 'me'; name: string; short: string }> = {
  '찾음': { kind: 'ok', name: '맞는 소식이 있었어요', short: '' }, '짐작': { kind: 'me', name: '짐작이에요', short: '짐작: ' },
  '못 찾음': { kind: '', name: '이유를 찾지 못했어요', short: '이유를 찾지 못했어요' }, '찾는 중': { kind: '', name: '이유를 찾는 중이에요', short: '이유를 찾는 중이에요' },
  '꺼짐': { kind: '', name: '이유를 찾지 않았어요', short: '공시와 뉴스를 확인해 보세요' }, '버림': { kind: '', name: '답을 버렸어요', short: '답이 근거와 맞지 않아 버렸어요' },
  '한도': { kind: '', name: '오늘은 더 찾지 않아요', short: '오늘 분석 비용을 다 썼어요' }, '실패': { kind: '', name: '이유 찾기가 멈췄어요', short: '이유 찾기가 멈췄어요' },
}

/** 장이 열려 있을 때만 '지금'이다 */
const why = (d: LiveStock) => (!d.today ? `${mdk(d.day!)}에 왜 움직였나` : d.session ? '지금 왜 움직이나' : '오늘 왜 움직였나')

// ───────────── S1 눈에 띄는 움직임 ─────────────
export function MoversCard() {
  const { data: d, error } = usePoll<Movers>('/api/brain/movers', 30)
  if (error && !d) return <p className="warnbar" role="alert">눈에 띄는 움직임을 불러오지 못했어요. {error}</p>
  if (!d?.at || !d.rows.length) return null
  const lim = Math.max(5, ...d.rows.map(r => Math.abs(r.z ?? 0))), x = (v: number) => (v / lim + 1) * 50
  return <Card title={d.crossed ? `눈에 띄는 움직임 ${d.crossed}종목` : '눈에 띄는 움직임이 없어요'} sub={`지켜보는 ${d.watching}종목, ${hm(d.at)}까지`}
    right={<span className="chips"><Basis kind="est" /><a className="more" href="#/analysis">종목 분석</a></span>}>
    {(d.late || error) && <p className="warnbar" role="status">움직임을 새로 나누지 못하고 있어요. 아래는 {hm(d.at)}의 값이에요.</p>}
    <div className="mv">{d.rows.map(r => <div className="ln" key={r.symbol}><a href={moveLink(r.symbol)}>{r.name}</a><b className={tone(r.rest)}>{r.rest === null ? '−' : pct(r.rest)}</b>
      <div className="trk" role="img" aria-label={r.z === null ? '나누지 못했어요' : `평소 변동의 ${times(r.z)}`} data-tip={r.z === null ? undefined : `전날 종가보다 ${pct(r.total)}\n시장과 업종을 뺀 몫 ${pct(r.rest!)}\n이 시각 평소 변동의 ${times(r.z)}`}>
        {r.z !== null && <><i style={{ left: `${x(Math.min(0, r.z))}%`, width: `${Math.abs(r.z) / lim * 50}%`, background: r.z >= 0 ? 'var(--up)' : 'var(--down)' }} />
          <u style={{ left: `${x(d.threshold)}%` }} /><u style={{ left: `${x(-d.threshold)}%` }} /></>}<u className="mid" /></div>
      <span className={r.move ? '' : 'faint'}>{r.move ? <>{hm(r.move.at)} {STATE[r.move.state].short}{r.move.text}</> : r.why ?? (Math.abs(r.z ?? 0) >= d.threshold ? '크게 움직이고 있어요' : '평소 범위예요')}</span></div>)}</div>
    <p className="note">숫자는 시장과 업종을 따라 움직인 몫을 뺀 값이고, 막대는 그 값이 이 시각 평소 변동의 몇 배인지예요. 세로선({d.threshold}배)을 넘으면 이유를 찾아요. 아무 일이 없어도 하루에 한 번쯤은 넘어요.</p>
  </Card>
}

// ───────────── S7 지금 왜 움직이나 ─────────────
export function WhyCard({ symbol }: { symbol: string }) {
  const { data: d } = usePoll<LiveStock>(`/api/brain/${symbol}`, 30)
  if (!d?.today || !d.last) return null
  const m = d.moves[0], first = m?.claims.find(c => c.role === '이유'), more = <a className="more" href={moveLink(symbol)}>자세히 보기</a>
  if (d.last.why || !m) return <section className="card slim"><b>{why(d)}</b><span className="sub">{d.last.why ? `${d.last.why}. 그래서 움직임을 나누지 않아요`
    : Math.abs(d.last.z ?? 0) >= d.threshold ? `시장과 업종으로 설명되지 않는 몫이 ${pct(d.last.rest!)}예요` : `시장과 업종을 따라 움직${d.session ? '이고 있' : '였'}어요. 설명되지 않는 몫 ${pct(d.last.rest!)}`}</span>{more}</section>
  return <Card title={why(d)} sub={`${hm(d.last.at)}, 설명되지 않는 몫 ${pct(d.last.rest!)}`} right={more}>
    <div className="pair half"><Shares v={d.last} /><div className="stack tight">
      {first ? <><p className="say sure">{first.text}</p><p className="chips">{m.state === '짐작' && <Tag kind="me">짐작이에요</Tag>}<Basis kind="ai" /><Sources list={first.sources} at={m.at} /></p></>
        : <p className="say sure">{hm(m.at)}에 크게 움직였어요. {STATE[m.state].name}</p>}
      <p className="note">{first ? `${hm(m.at)}에 그 시각 평소 변동의 ${times(m.z)}까지 움직였어요. ${m.state === '짐작' ? '이 종목에 대한 소식은 아니에요.' : '먼저 알려진 소식과 시각을 맞춰 본 것이고, 원인이 확인됐다는 뜻은 아니에요.'}` : '그 무렵의 공시와 뉴스는 자세히 보기에 있어요.'}</p></div></div>
  </Card>
}

/** 실제로 움직인 폭을 나눈 값 */
function Shares({ v }: { v: Divided }) {
  return <Parts total={v.total} rows={[{ name: `${v.index}${josa(v.index, '을', '를')} 따라`, sub: `${v.index} ${pct(v.index_move!)}`, v: v.market! },
    ...(v.sector === null ? [] : [{ name: '업종을 따라', sub: `업종 지수 ${pct(v.sector_move!)}`, v: v.sector }]),
    ...v.parts.map(p => ({ name: p.name, sub: moved(p), v: p.effect })), { name: '설명되지 않는 몫', sub: '', v: v.rest! }]} />
}

/** 근거로 가는 표. 원문 주소가 있는 것은 공시뿐이다 */
function Sources({ list, at }: { list: MoveSource[]; at: string }) {
  return <>{list.map(f => { const when = `${f.known_at.slice(0, 10) === at.slice(0, 10) ? '' : `${md(f.known_at)} `}${hm(f.known_at)}`
    return f.url ? <a key={f.no} className="ref" href={f.url} target="_blank" rel="noreferrer">공시 원문, {when}</a>
      : <span key={f.no} className="ref" tabIndex={0} data-tip={`${f.text}\n${f.place}, ${when}`}>{f.kind === '뉴스' ? `${f.place} 제목, ${when}` : f.kind === '종목' ? '같은 업종의 움직임' : f.text.slice(0, 24)}</span> })}</>
}

// ───────────── S9 종목 분석 ─────────────
export function AnalysisPage({ symbol }: { symbol: string | null }) {
  const movers = usePoll<Movers>('/api/brain/movers', 30), first = usePoll<Found[]>(symbol ? null : '/api/symbols', 300)
  const code = symbol ?? movers.data?.rows[0]?.symbol ?? (movers.data && first.data?.find(f => !f.us)?.symbol) ?? null
  const { data: d, error } = usePoll<LiveStock>(code && `/api/brain/${code}`, 10)
  const others = movers.data?.rows ?? []
  return <>
    <div className="pick"><Search name={d?.name ?? ''} to={f => (f.us ? `#/stock/us/${encodeURIComponent(f.symbol)}` : moveLink(f.symbol))} />
      {others.length > 0 && <section className="pins" aria-label="지켜보는 종목"><ul>{others.map(r => <li key={r.symbol}><a href={moveLink(r.symbol)} aria-current={r.symbol === code ? 'page' : undefined}>
        {r.name}<small className={tone(r.total)}>{pct(r.total)}</small>{r.move && <span className="tag me">{times(r.move.z)}</span>}</a></li>)}</ul></section>}</div>
    {!code && <section className="card"><p className="empty">{first.error ?? (first.data ? '위에서 종목을 찾아 주세요.' : '불러오는 중이에요.')}</p></section>}
    {error && <p className="warnbar" role="alert">{error}{d && '. 아래는 마지막으로 받은 자료예요.'}</p>}
    {d && <Analysis d={d} />}
  </>
}

const ago = (at: string | null, now: string) => {
  if (!at) return '받은 적 없음'
  const s = Math.max(0, Math.round((Date.parse(now) - Date.parse(at)) / 1000))
  return at.slice(0, 10) !== now.slice(0, 10) ? md(at) : s < 60 ? `${s}초 전` : s < 3600 ? `${Math.floor(s / 60)}분 전` : hm(at)
}

function Analysis({ d }: { d: LiveStock }) {
  const v = d.last, p = d.price, f = d.forecast, same = v && v.why === null, late = !!p?.late || !!v?.late
  const spent = d.cost.used >= d.cost.limit
  return <>
    <section className="card slim live"><b><i className={d.session && !late && same ? 'dot' : 'dot no'} />{!d.session ? '장이 닫혀 있어요' : late ? '시세가 멈췄어요' : v?.why ? '지금은 나누지 못해요' : v ? '1분마다 나누고 있어요' : '곧 나누기 시작해요'}</b>
      <span>시세 {ago(p?.at ?? null, d.now)}</span><span>공시 {ago(d.heard.filings, d.now)}</span><span>뉴스 제목 {ago(d.heard.news, d.now)}</span>
      <span className={spent ? 'old' : ''}>오늘 분석 비용 ${d.cost.used.toFixed(2)} / ${d.cost.limit.toFixed(2)}</span></section>
    <Card title={d.name} sub={[d.group, d.day && !d.today && `${mdk(d.day)}의 움직임이에요`].filter(Boolean).join(', ')} right={<a className="more" href={`#/stock/${d.symbol}`}>차트 보기</a>}>
      <div className="kpi">
        <Kpi label={p ? `최근 시세, ${p.at.slice(0, 10) === d.now.slice(0, 10) ? hm(p.at) : `${md(p.at)} ${hm(p.at)}`}` : '최근 시세'} value={p ? `${won(p.price)}원` : '−'}>
          {p ? <Tag kind={p.diff > 0 ? 'r' : p.diff < 0 ? 'b' : ''}>{p.diff > 0 ? '▲ ' : p.diff < 0 ? '▼ ' : ''}{won(Math.abs(p.diff))}원 ({pct(p.change)})</Tag> : <Tag>아직 받지 못했어요</Tag>}</Kpi>
        <Kpi label="시장과 업종을 따라 움직인 몫" value={same ? pct(v.total - v.rest!) : '−'} tone={same ? tone(v.total - v.rest!) : ''}>
          {same && <Tag>{[`${v.index} ${pct(v.market!)}`, v.sector !== null && `업종 ${pct(v.sector)}`, v.parts.length > 0 && `요소 ${pct(v.parts.reduce((a, x) => a + x.effect, 0))}`].filter(Boolean).join(', ')}</Tag>}</Kpi>
        <Kpi label="설명되지 않는 몫" value={same ? pct(v.rest!) : '−'} tone={same ? tone(v.rest) : ''}>
          {same && <Tag kind={v.z !== null && Math.abs(v.z) >= d.threshold ? 'me' : ''}>{v.z === null ? `하루 평소 변동 ${(v.usual! * 100).toFixed(1)}%` : `이 시각 평소 변동의 ${times(v.z)}`}</Tag>}</Kpi>
        <Kpi label="비용을 빼고 수익이 날 확률" value={f.status === 'OK' ? `${(f.prob! * 100).toFixed(0)}%` : '−'}>
          <Tag>{f.status === 'OK' ? `평소 ${(f.base! * 100).toFixed(0)}%, 아침에 저장한 값` : f.status === 'NONE' ? '검증을 통과한 모델이 없어요' : f.status === 'OUT' ? '예측하지 않는 종목이에요' : '오늘 예측이 없어요'}</Tag></Kpi>
      </div>
      {v?.why && <p className="warnbar" role="status">{v.why}. 그래서 움직임을 나누지 않고, 이유도 찾지 않아요.</p>}
      {!v && <p className="note">{d.session ? '이 화면을 열어 두면 1~2분 뒤부터 이 종목의 움직임을 나눠 보여드려요.' : '아직 나눈 기록이 없어요. 장이 열린 동안 보유 종목, 관심종목, 이 화면에서 보는 종목을 1분마다 나눠요.'}</p>}
    </Card>
    {v && <Card title={why(d)} sub="전날 종가보다 오르고 내린 폭" right={same && <Basis kind="est" />}>
      <div className={same ? 'pair' : ''}><div className="stack tight">
        {d.line.some(r => r[2] !== null) && <div className="lg"><span><i style={{ borderColor: INK }} />{d.name}</span><span><i style={{ borderColor: MUT }} />시장과 업종을 따라 움직인 몫</span><span><i className="box" style={{ background: GAP }} />설명되지 않는 몫</span></div>}
        <DayChart d={d} />
        <Table title="10분마다 숫자로 보기" head={['시각', d.name, '시장과 업종', '설명되지 않는 몫']} rows={d.line.filter((r, i) => r[0] % 10 === 0 || i === d.line.length - 1).map(r =>
          [clock(d, r[0]), pct(r[1]), r[2] === null ? '−' : pct(r[2]), r[2] === null ? '나누지 못함' : pct(r[1] - r[2])])} /></div>
        {same && <div className="stack tight"><h3>{hm(v.at)}까지 움직인 {pct(v.total)}를 나누면</h3><Shares v={v} />
          <p className="note">어제까지 최근 250거래일의 관계로 나눴어요. 평소에 설명되지 않는 몫은 하루 {(v.usual! * 100).toFixed(1)}% 안팎이에요.{v.missing.length > 0 && ` ${v.missing.join(', ')}${josa(v.missing.at(-1)!, '은', '는')} 아직 발표 전이라 설명되지 않는 몫에 들어 있어요.`} <a href="#/factors">요소가 이만큼 움직이면</a></p></div>}
      </div></Card>}
    {v && <div className="g2 top"><div className="stack">{d.moves.length ? d.moves.map(m => <Reason key={m.id} m={m} d={d} />) : <Card title="찾은 이유"><p className="empty">{v.why ? '움직임을 나누지 못한 동안에는 이유도 찾지 않아요. 공시와 뉴스 제목에서 직접 확인해 주세요.' : <>{d.today ? '오늘은' : '이날은'} 이유를 찾을 만큼 크게 움직인 순간이 {d.session ? '아직 없어요' : '없었어요'}. 설명되지 않는 몫이 그 시각 평소의 {d.threshold}배를 넘고 하루 평소 변동보다도 클 때만 찾아요. 개장 뒤 10분은 원래 많이 움직여서 빼요.</>}</p></Card>}</div>
      <div className="stack"><Around d={d} />{d.after.length > 0 && <After d={d} />}</div></div>}
  </>
}

const clock = (d: LiveStock, minute: number) => { const [h, m] = hm(d.open!).split(':').map(Number), t = h! * 60 + m! + minute; return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}` }

/** 실제로 움직인 선과 따라 움직인 선. 그 사이가 설명되지 않는 몫이다 */
function DayChart({ d }: { d: LiveStock }) {
  const H = 290, line = d.line, end = Math.max(60, line.at(-1)![0]), last = line.at(-1)!
  const seen = d.moves.flatMap(m => m.claims.filter(c => c.role === '이유').flatMap(c => c.sources)).filter(f => f.kind === '뉴스').map(f => ({ ...f, plain: null }))
  const marks = [...d.news.filter(n => n.kind === '공시'), ...seen].map(n => ({ n, x: minutes(d.open!, n.known_at) })).filter(m => m.x > 0 && m.x <= end)
  return <Sized height={H} label={`${d.name}${josa(d.name, '과', '와')} 시장·업종 몫의 하루 움직임`}>{W => {
    const left = 44, right = 58, base = H - 26, all = line.flatMap(r => [r[1], ...(r[2] === null ? [] : [r[2]])]).concat(0)
    const lo0 = Math.min(...all), hi0 = Math.max(...all), pad = (hi0 - lo0) * 0.08 || 0.002, lo = lo0 - pad, hi = hi0 + pad
    const x = (m: number) => left + m / end * (W - left - right), y = (v: number) => 14 + (hi - v) / (hi - lo) * (base - 18)
    // 나누지 못한 분에서는 끊는다. 0으로 이으면 갑자기 움직인 것처럼 보인다
    const runs: [number, number, number][][] = []
    line.forEach((r, i) => { if (r[2] === null) return; const prev = line[i - 1]; if (!prev || prev[2] === null || r[0] - prev[0] > 5) runs.push([]); runs.at(-1)!.push(r as [number, number, number]) })
    const path = (pts: [number, number][]) => pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('')
    const cw = (W - left - right) / end, step = end > 200 ? 60 : 30, start = +hm(d.open!).slice(3) % step
    const ends = [{ v: last[1], bold: true }, ...(last[2] === null ? [] : [{ v: last[2], bold: false }])].map(e => ({ ...e, y: y(e.v) }))
    if (ends.length === 2 && Math.abs(ends[0]!.y - ends[1]!.y) < 15) { const up = ends[0]!.y <= ends[1]!.y ? 1 : -1, mid = (ends[0]!.y + ends[1]!.y) / 2; ends[0]!.y = mid - 8 * up; ends[1]!.y = mid + 8 * up }
    let free = Infinity
    return <>
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left} x2={W - right} y1={y(v)} y2={y(v)} stroke={Math.abs(v) < 1e-9 ? '#B9BACB' : GRID} /><text x={0} y={y(v) + 4}>{pct(v, 1)}</text></Fragment>)}
      {runs.map((r, i) => <Fragment key={i}><path d={path([...r.map(p => [p[0], p[1]] as [number, number]), ...r.map(p => [p[0], p[2]] as [number, number]).reverse()]) + 'Z'} fill={GAP} />
        <path d={path(r.map(p => [p[0], p[2]]))} fill="none" stroke={MUT} strokeWidth={2} strokeLinejoin="round" /></Fragment>)}
      <path d={path(line.map(p => [p[0], p[1]]))} fill="none" stroke={INK} strokeWidth={2.2} strokeLinejoin="round" />
      {[...marks].sort((a, b) => b.x - a.x).map(({ n, x: m }, i) => { const text = `${hm(n.known_at)} ${n.kind}`, w = text.length * 8.4, fits = x(m) + 4 < free && x(m) - w > left
        if (fits) free = x(m) - w
        return <Fragment key={i}><line x1={x(m)} x2={x(m)} y1={14} y2={base} stroke={ME} strokeWidth={1.4} strokeDasharray="3 3" />{fits && <text x={x(m) - 6} y={base - 8} className="k" textAnchor="end">{text}</text>}</Fragment> })}
      {d.moves.map(m => { const at = minutes(d.open!, m.at); return <circle key={m.id} cx={x(at)} cy={y(m.total)} r={5} fill={ME} stroke="#fff" strokeWidth={2} /> })}
      {ends.map((e, i) => <text key={i} x={W - right + 8} y={e.y + 4} className={e.bold ? 'k' : ''}>{pct(e.v)}</text>)}
      {Array.from({ length: Math.floor(end / step) + 1 }, (_, i) => i * step - start).filter(t => t >= 0 && t <= end).map(t => <text key={t} x={x(t)} y={H - 6} textAnchor="middle">{clock(d, t)}</text>)}
      {line.map(r => { const near = marks.filter(m => m.x === r[0]), hit = d.moves.find(m => minutes(d.open!, m.at) === r[0])
        return <rect key={r[0]} x={x(r[0]) - Math.max(cw, 1) / 2} y={0} width={Math.max(cw, 1)} height={base} fill="transparent"
          data-tip={[`${clock(d, r[0])}`, `${d.name} ${pct(r[1])}`, r[2] === null ? '나누지 못했어요' : `시장과 업종 ${pct(r[2])}\n설명되지 않는 몫 ${pct(r[1] - r[2])}`, hit && `문턱을 넘었어요 (${times(hit.z)})`, ...near.map(m => `${m.n.kind}: ${m.n.text}`)].filter(Boolean).join('\n')} /> })}
    </>
  }}</Sized>
}

const NOTE: Record<MoveState, (m: Moment, d: LiveStock) => ReactNode> = {
  '찾음': () => '먼저 알려진 소식과 움직인 시각, 크기를 맞춰 본 것이에요. 원인이 확인됐다는 뜻은 아니에요.',
  '짐작': () => "이 종목에 대한 소식은 아니어서 '짐작'으로 적어요.",
  '못 찾음': (m, d) => `${hm(m.told_at!)}까지 나온 공시와 기사 제목, 같은 업종 종목을 확인했지만 맞는 이유가 없었어요.${d.today && minutes(m.at, d.now) < 30 ? ' 새 소식이 나오면 30분 뒤까지 다시 확인해요.' : ''}`,
  '찾는 중': m => `${hm(m.at)}에 문턱을 넘었어요. 보통 3분 안에 끝나요. 그동안에도 위의 숫자는 계속 새로워져요.`,
  '꺼짐': () => '이유 찾기가 꺼져 있었어요. 움직임을 나눈 숫자와 공시, 뉴스 제목은 그대로 볼 수 있어요.',
  '버림': () => 'AI가 쓴 답이 근거와 맞지 않아 보여주지 않아요. 공시와 뉴스 제목에서 직접 확인해 주세요.',
  '한도': (_, d) => !d.today ? '그날의 분석 비용을 다 써서 찾지 않았어요.' : `오늘 분석 비용 $${d.cost.limit.toFixed(2)}를 다 썼어요. 숫자와 공시 목록은 그대로 볼 수 있고, 내일 다시 시작해요.`,
  '실패': (_, d) => `AI에게 묻다가 실패했어요. ${d.today ? '몇 분 뒤에 다시 해 봐요. ' : ''}숫자와 공시 목록은 그대로 볼 수 있어요.`,
}

/** 문턱을 넘은 순간 하나와 찾은 이유 */
function Reason({ m, d }: { m: Moment; d: LiveStock }) {
  const s = STATE[m.state], shown = m.claims.length > 0 || !!m.unknown
  return <Card title="찾은 이유" sub={`${hm(m.at)}에 넘음${m.told_at ? `, ${hm(m.told_at)} 작성` : ''}`} right={<span className="chips"><Tag kind={s.kind}>{m.state === '한도' && !d.today ? '분석 비용을 다 썼어요' : s.name}</Tag>{m.claims.length > 0 && <Basis kind="ai" />}</span>}>
    <p className="say">설명되지 않는 몫 <b className={tone(m.rest)}>{pct(m.rest)}</b>, 그 시각 평소 변동의 {times(m.z)}</p>
    {shown && <ul className="cl">{m.claims.map((c, i) => <li key={i}><Tag kind={c.role === '이유' ? 'me' : ''}>{c.role === '이유' && m.state === '짐작' ? '짐작' : c.role}</Tag>
      <div>{c.text}{c.quote && <q>{c.quote}</q>}<div className="refs"><Sources list={c.sources} at={m.at} /></div></div></li>)}
      {m.unknown && <li><Tag>모르는 것</Tag><div>{m.unknown}</div></li>}</ul>}
    {m.missing.length > 0 && <p className="warnbar">{m.missing.join(', ')}{josa(m.missing.at(-1)!, '을', '를')} 확인하지 못했어요. 빠진 소식이 있을 수 있어요.</p>}
    <p className="note">{NOTE[m.state](m, d)}</p>
  </Card>
}

const apart = (m: number) => (m < 1 ? '바로' : m < 60 ? `${Math.round(m)}분` : `${Math.round(m / 60)}시간쯤`)

function Around({ d }: { d: LiveStock }) {
  const m = d.moves[0], stale = d.session && (!d.heard.filings || Date.parse(d.now) - Date.parse(d.heard.filings) > 600_000)
  return <Card title="이 무렵의 공시와 뉴스" sub="앞 거래일 마감 뒤부터" right={<Basis kind="fact" />}>
    {stale && <p className="warnbar">새 공시를 확인하지 못하고 있어요. 빠진 것이 있을 수 있어요.</p>}
    {d.news.length ? <ul className="moved near">{d.news.map((n, i) => { const lag = m && n.known_at.slice(0, 10) === m.at.slice(0, 10) ? (Date.parse(m.at) - Date.parse(n.known_at)) / 60_000 : null
      return <li key={i}><span>{n.url ? <a href={n.url} target="_blank" rel="noreferrer">{n.text}</a> : n.text}</span>
        <small>{n.known_at.slice(0, 10) === d.day ? '' : `${md(n.known_at)} `}{hm(n.known_at)}, {n.kind === '공시' ? '공시' : `${n.place} 제목`}{lag !== null && `. 크게 움직이기 ${apart(Math.abs(lag))} ${lag >= 0 ? '전' : '뒤'}`.replace(/움직이기 (.*) 뒤/, '움직인 $1 뒤')}{n.plain && `. ${n.plain}`}</small></li> })}</ul>
      : <p className="empty">이 종목의 새 공시와 뉴스 제목이 없어요.</p>}
    <p className="note">공시 시각은 이 프로그램이 받은 때라 실제보다 1분쯤 늦을 수 있어요. 뉴스는 증권사가 주는 제목만 있어서 원문으로 가는 주소가 없어요.</p>
  </Card>
}

function After({ d }: { d: LiveStock }) {
  return <Card title="비슷한 공시 뒤에는" sub="다른 종목들의 평균" right={<Basis kind="est" />}>
    <ul className="moved">{d.after.map((e, i) => { const same = !e.passed || Math.abs(e.after.b) < 1.96 * e.after.se
      return <li key={i}><a href={factorLink(e.id)}>{e.name}</a><span>{e.n.toLocaleString('ko-KR')}건</span>
        <small>{e.day !== null && `당일과 다음 날 시장보다 평균 ${pct(e.day, 1)}. `}그 뒤 20거래일에는 {pct(e.after.b, 1)} (오차 ±{(1.96 * e.after.se * 100).toFixed(1)}%p){same && '. 0과 구분되지 않아서 더 오른다고도 내린다고도 할 수 없어요'}</small></li> })}</ul>
  </Card>
}
