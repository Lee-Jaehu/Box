import { Fragment, type ReactNode } from 'react'
import { useKept, usePoll, type Divided, type Found, type LiveStock, type Moment, type Movers, type MoveSource, type MoveState } from './api'
import { AXIS, BAND, BG, GRID, INK, ME, ticks } from './charts'
import { factorLink } from './Factors'
import { hm, josa, md, mdk, pct, tone, won } from './format'
import { moveLink, StockHead } from './Pins'
import { moved, Parts } from './StockFactors'
import { Basis, Card, Delta, Fail, Help, Icon, Kpi, Sized, Table, Tag, Wait } from './ui'

/** 이 화면들은 말투와 상관없이 기본 말만 쓴다. 이유를 설명하는 글에 속된 말이 섞이면 단정처럼 읽힌다 (docs/04 3.9절) */
const times = (z: number) => `${Math.abs(z).toFixed(1)}배`
const minutes = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 60_000)

const STATE: Record<MoveState, { kind: '' | 'ok' | 'me'; name: string }> = {
  '찾음': { kind: 'ok', name: '관련 소식 확인' }, '짐작': { kind: 'me', name: '간접 소식' }, '못 찾음': { kind: '', name: '원인 미확인' }, '찾는 중': { kind: '', name: '원인 확인 중' },
  '꺼짐': { kind: '', name: '원인 분석 꺼짐' }, '버림': { kind: '', name: '근거 불일치로 제외' }, '한도': { kind: '', name: '분석 비용 한도 도달' }, '실패': { kind: '', name: '원인 분석 실패' },
}

/** 장이 열려 있을 때만 '현재'다 */
const why = (d: LiveStock) => (d.today ? (d.session ? '현재 변동 요인' : '오늘 변동 요인') : `${mdk(d.day!)} 변동 요인`)

// ───────────── S1 눈에 띄는 움직임 ─────────────
export function MoversCard() {
  const got = usePoll<Movers>('/api/brain/movers', 30), d = got.data
  if (!d) return <Fail got={got} what="변동 종목" />
  if (!d.at || !d.rows.length) return null
  const lim = Math.max(5, ...d.rows.map(r => Math.abs(r.z ?? 0))), x = (v: number) => (v / lim + 1) * 50
  return <Card title="주요 변동 종목" sub={`${d.watching}종목 중 ${d.crossed}종목 · ${hm(d.at)} 기준`} right={<a className="more" href="#/analysis">변동 원인</a>}>
    {(d.late || got.error) && <p className="warnbar" role="status">변동 계산 지연 · {hm(d.at)} 자료</p>}
    <div className="mv">{d.rows.map(r => <div className="ln" key={r.symbol}><a href={moveLink(r.symbol)}>{r.name}</a><b className={tone(r.rest)}>{r.rest === null ? '−' : pct(r.rest)}</b>
      <div className="trk" role="img" aria-label={r.z === null ? '계산 불가' : `평소 변동의 ${times(r.z)}`} data-tip={r.z === null ? undefined : `전일 대비 ${pct(r.total)}\n시장·업종 외 ${pct(r.rest!)}\n같은 시각 평소 변동의 ${times(r.z)}`}>
        {r.z !== null && <><i style={{ left: `${x(Math.min(0, r.z))}%`, width: `${Math.abs(r.z) / lim * 50}%`, background: r.z >= 0 ? 'var(--up)' : 'var(--down)' }} />
          <u style={{ left: `${x(d.threshold)}%` }} /><u style={{ left: `${x(-d.threshold)}%` }} /></>}<u className="mid" /></div>
      <span className={r.move ? '' : 'faint'}>{r.move ? <>{hm(r.move.at)} {r.move.text ? <>{r.move.state === '짐작' && '간접 소식 · '}{r.move.text}</> : STATE[r.move.state].name}</> : r.why ?? (Math.abs(r.z ?? 0) >= d.threshold ? '기준 초과' : '평소 범위')}</span></div>)}</div>
    <Help>시장과 업종을 따라 움직인 부분을 뺀 변동률이며, 막대는 같은 시각 평소 변동과의 배수입니다. 세로선({d.threshold}배)을 넘으면 원인을 확인합니다. 특별한 일이 없어도 하루 한 번 정도는 넘습니다.</Help>
  </Card>
}

// ───────────── S7 지금 왜 움직이나 ─────────────
export function WhyCard({ symbol }: { symbol: string }) {
  const { data: d } = usePoll<LiveStock>(`/api/brain/${symbol}`, 30)
  if (!d?.today || !d.last) return null
  const m = d.moves[0], first = m?.claims.find(c => c.role === '이유'), more = <a className="more" href={moveLink(symbol)}>상세</a>
  if (d.last.why || !m) return <section className="strip"><b>{why(d)}</b><span>{d.last.why ? `계산 불가 · ${d.last.why}`
    : `${Math.abs(d.last.z ?? 0) >= d.threshold ? '시장·업종 외 변동' : '시장·업종과 비슷한 흐름 · 미설명 변동'} ${pct(d.last.rest!)}`}</span>{more}</section>
  return <Card title={why(d)} sub={`${hm(d.last.at)} · 미설명 변동 ${pct(d.last.rest!)}`} right={more}>
    <div className="pair half"><div className="stack tight">
      <p className="say sure">{first ? first.text : STATE[m.state].name}</p>
      {first && <p className="chips"><Basis kind="ai" /><Sources list={first.sources} at={m.at} /></p>}
      <p className="note">{hm(m.at)} 평소 변동의 {times(m.z)} · {first ? (m.state === '짐작' ? '이 종목의 직접 소식 아님' : '시각이 맞는 소식이며 원인 미확정') : '공시·뉴스 직접 확인 필요'}</p></div><Shares v={d.last} /></div>
  </Card>
}

/** 실제로 움직인 폭을 나눈 값 */
function Shares({ v }: { v: Divided }) {
  return <Parts total={v.total} rows={[{ name: '시장', sub: `${v.index} ${pct(v.index_move!)}`, v: v.market! },
    ...(v.sector === null ? [] : [{ name: '업종', sub: `업종 지수 ${pct(v.sector_move!)}`, v: v.sector }]),
    ...v.parts.map(p => ({ name: p.name, sub: moved(p), v: p.effect })), { name: '미설명 변동', sub: '', v: v.rest! }]} />
}

/** 근거로 가는 표. 원문 주소가 있는 것은 공시뿐이다 */
function Sources({ list, at }: { list: MoveSource[]; at: string }) {
  return <>{list.map(f => { const when = `${f.known_at.slice(0, 10) === at.slice(0, 10) ? '' : `${md(f.known_at)} `}${hm(f.known_at)}`
    return f.url ? <a key={f.no} className="ref" href={f.url} target="_blank" rel="noreferrer">공시 원문 {when}</a>
      : <span key={f.no} className="ref" tabIndex={0} data-tip={`${f.text}\n${f.place} · ${when}`}>{f.kind === '뉴스' ? `${f.place} 제목 ${when}` : f.kind === '종목' ? '동일 업종 변동' : f.text.slice(0, 24)}</span> })}</>
}

// ───────────── S9 변동 원인 ─────────────
export function AnalysisPage({ symbol }: { symbol: string | null }) {
  const movers = usePoll<Movers>('/api/brain/movers', 30), first = usePoll<Found[]>(symbol ? null : '/api/symbols', 300)
  const code = symbol ?? movers.data?.rows[0]?.symbol ?? (movers.data && first.data?.find(f => !f.us)?.symbol) ?? null
  const got = usePoll<LiveStock>(code && `/api/brain/${code}`, 10), last = useKept(got.data), d = last?.symbol === code ? last : null, others = movers.data?.rows ?? []
  return <>
    <StockHead stock={d && { symbol: d.symbol, name: d.name, us: false }} sub={d?.group} view="analysis"
      strip={others.length > 0 && <ul>{others.map(r => <li key={r.symbol}><a href={moveLink(r.symbol)} aria-current={r.symbol === code ? 'page' : undefined}>{r.name}<small className={tone(r.total)}>{pct(r.total)}</small></a></li>)}</ul>} />
    {!code ? (first.data ? <p className="empty">종목명 또는 코드를 검색하세요.</p> : <Wait got={first} what="종목 목록" />) : d ? <><Fail got={got} what="변동 자료" /><Analysis d={d} /></> : <Wait got={got} what="변동 자료" />}
  </>
}

const ago = (at: string | null, now: string) => {
  if (!at) return '미수신'
  const s = Math.max(0, Math.round((Date.parse(now) - Date.parse(at)) / 1000))
  return at.slice(0, 10) !== now.slice(0, 10) ? md(at) : s < 60 ? `${s}초 전` : s < 3600 ? `${Math.floor(s / 60)}분 전` : hm(at)
}

function Analysis({ d }: { d: LiveStock }) {
  const v = d.last, p = d.price, f = d.forecast, same = v && v.why === null, late = !!p?.late || !!v?.late
  const c = d.cost, spent = c.used >= c.limit || c.month_used >= c.month_limit
  return <>
    <section className="chips live">{d.session && (late ? <span className="bad"><Icon name="warn" />시세 지연</span> : <b><i className="pulse" />{v?.why ? '계산 불가' : '1분 간격 갱신'}</b>)}{!d.session && <b>장 마감</b>}
      <span>시세 {ago(p?.at ?? null, d.now)}</span><span>공시 {ago(d.heard.filings, d.now)}</span><span>뉴스 {ago(d.heard.news, d.now)}</span>
      <span className={spent ? 'old' : ''}>AI 비용 오늘 ${c.used.toFixed(2)} / ${c.limit.toFixed(2)} · 이번 달 ${c.month_used.toFixed(2)} / ${c.month_limit.toFixed(2)}</span></section>
    <section className="card bare"><div className="kpi">
      <Kpi label={p ? `${p.at.slice(0, 10) === d.now.slice(0, 10) ? '' : `${md(p.at)} `}${hm(p.at)} 현재` : '현재가'} value={p ? `${won(p.price)}원` : '−'}>{p ? <Delta v={p.diff}>{won(Math.abs(p.diff))}원 ({pct(p.change)})</Delta> : '미수신'}</Kpi>
      <Kpi label="시장·업종 요인" value={same ? pct(v.total - v.rest!) : '−'} tone={same ? tone(v.total - v.rest!) : ''}>
        {same && [`${v.index} ${pct(v.market!)}`, v.sector !== null && `업종 ${pct(v.sector)}`, v.parts.length > 0 && `기타 ${pct(v.parts.reduce((a, x) => a + x.effect, 0))}`].filter(Boolean).join(' · ')}</Kpi>
      <Kpi label="미설명 변동" value={same ? pct(v.rest!) : '−'} tone={same ? tone(v.rest) : ''}>
        {same && (v.z === null ? `평소 하루 ${(v.usual! * 100).toFixed(1)}%` : <span className={Math.abs(v.z) >= d.threshold ? 'old' : ''}>같은 시각 평소의 {times(v.z)}</span>)}</Kpi>
      <Kpi label="5거래일 수익 확률" value={f.status === 'OK' ? `${(f.prob! * 100).toFixed(0)}%` : '−'}>
        {f.status === 'OK' ? `평소 ${(f.base! * 100).toFixed(0)}% · 장전 저장` : f.status === 'NONE' ? '검증 통과 모델 없음' : f.status === 'OUT' ? '예측 제외 종목' : '오늘 예측 없음'}</Kpi>
    </div></section>
    {v?.why && <p className="warnbar" role="status">변동 요인 계산 불가 · {v.why}</p>}
    {!v && <p className="empty">{d.session ? '계산 대기 중 · 1~2분 소요' : '변동 기록 없음 · 장중 1분 간격으로 계산'}</p>}
    {v && <Card title={why(d)} sub="전일 종가 대비" right={same && <Basis kind="est" />}>
      <div className={same ? 'pair' : ''}><div className="stack tight">
        {d.line.some(r => r[2] !== null) && <div className="lg"><span><i style={{ borderColor: INK }} />{d.name}</span><span><i style={{ borderColor: AXIS }} />시장·업종 요인</span><span><i className="box" style={{ background: BAND }} />미설명 변동</span></div>}
        <DayChart d={d} />
        <Table title="10분 간격 시세" head={['시각', d.name, '시장·업종', '미설명']} rows={d.line.filter((r, i) => r[0] % 10 === 0 || i === d.line.length - 1).map(r =>
          [clock(d, r[0]), pct(r[1]), r[2] === null ? '−' : pct(r[2]), r[2] === null ? '−' : pct(r[1] - r[2])])} /></div>
        {same && <div className="stack tight"><h3>{hm(v.at)}까지</h3><Shares v={v} />
          {v.missing.length > 0 && <p className="note">{v.missing.join(', ')} 미발표 · 미설명 변동에 포함</p>}
          <Help>전일까지 최근 250거래일의 관계로 나눈 값입니다. 미설명 변동의 평소 크기는 하루 {(v.usual! * 100).toFixed(1)}%.</Help></div>}
      </div></Card>}
    {v && <div className="g2"><div className="stack">{d.moves.length ? d.moves.map(m => <Reason key={m.id} m={m} d={d} />) : <Card title="추정 원인"><p className="empty">{v.why ? '변동 요인 계산 불가 · 공시와 뉴스 직접 확인 필요' : '기준을 넘은 변동 없음'}</p>
      <Help title="확인 기준">미설명 변동이 같은 시각 평소의 {d.threshold}배를 넘고 하루 평소 변동보다 클 때 원인을 확인합니다. 개장 후 10분은 제외합니다.</Help></Card>}</div>
      <div className="stack"><Around d={d} />{d.after.length > 0 && <After d={d} />}</div></div>}
  </>
}

const clock = (d: LiveStock, minute: number) => { const [h, m] = hm(d.open!).split(':').map(Number), t = h! * 60 + m! + minute; return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}` }

/** 실제로 움직인 선과 따라 움직인 선. 그 사이가 설명되지 않는 몫이다 */
function DayChart({ d }: { d: LiveStock }) {
  const H = 290, line = d.line, end = Math.max(60, line.at(-1)![0]), last = line.at(-1)!
  const seen = d.moves.flatMap(m => m.claims.filter(c => c.role === '이유').flatMap(c => c.sources)).filter(f => f.kind === '뉴스').map(f => ({ ...f, plain: null }))
  const marks = [...d.news.filter(n => n.kind === '공시'), ...seen].map(n => ({ n, x: minutes(d.open!, n.known_at) })).filter(m => m.x > 0 && m.x <= end)
  return <Sized height={H} label={`${d.name}${josa(d.name, '과', '와')} 시장·업종 요인의 장중 변동`}>{W => {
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
      {ticks(lo, hi, 4).map(v => <Fragment key={v}><line x1={left} x2={W - right} y1={y(v)} y2={y(v)} stroke={Math.abs(v) < 1e-9 ? AXIS : GRID} /><text x={0} y={y(v) + 4}>{pct(v, 1)}</text></Fragment>)}
      {runs.map((r, i) => <Fragment key={i}><path d={path([...r.map(p => [p[0], p[1]] as [number, number]), ...r.map(p => [p[0], p[2]] as [number, number]).reverse()]) + 'Z'} fill={BAND} />
        <path d={path(r.map(p => [p[0], p[2]]))} fill="none" stroke={AXIS} strokeWidth={2} strokeLinejoin="round" /></Fragment>)}
      <path d={path(line.map(p => [p[0], p[1]]))} fill="none" stroke={INK} strokeWidth={2.2} strokeLinejoin="round" />
      {[...marks].sort((a, b) => b.x - a.x).map(({ n, x: m }, i) => { const text = `${hm(n.known_at)} ${n.kind}`, w = text.length * 8.4, fits = x(m) + 4 < free && x(m) - w > left
        if (fits) free = x(m) - w
        return <Fragment key={i}><line x1={x(m)} x2={x(m)} y1={14} y2={base} stroke={ME} strokeWidth={1.4} strokeDasharray="3 3" />{fits && <text x={x(m) - 6} y={base - 8} className="k" textAnchor="end">{text}</text>}</Fragment> })}
      {d.moves.map(m => { const at = minutes(d.open!, m.at); return <circle key={m.id} cx={x(at)} cy={y(m.total)} r={5} fill={ME} stroke={BG} strokeWidth={2} /> })}
      {ends.map((e, i) => <text key={i} x={W - right + 8} y={e.y + 4} className={e.bold ? 'k' : ''}>{pct(e.v)}</text>)}
      {Array.from({ length: Math.floor(end / step) + 1 }, (_, i) => i * step - start).filter(t => t >= 0 && t <= end).map(t => <text key={t} x={x(t)} y={H - 6} textAnchor="middle">{clock(d, t)}</text>)}
      {line.map(r => { const near = marks.filter(m => m.x === r[0]), hit = d.moves.find(m => minutes(d.open!, m.at) === r[0])
        return <rect key={r[0]} x={x(r[0]) - Math.max(cw, 1) / 2} y={0} width={Math.max(cw, 1)} height={base} fill="transparent"
          data-tip={[`${clock(d, r[0])}`, `${d.name} ${pct(r[1])}`, r[2] === null ? '계산 불가' : `시장·업종 ${pct(r[2])}\n미설명 ${pct(r[1] - r[2])}`, hit && `기준 초과 (${times(hit.z)})`, ...near.map(m => `${m.n.kind}: ${m.n.text}`)].filter(Boolean).join('\n')} /> })}
    </>
  }}</Sized>
}

const NOTE: Record<MoveState, (m: Moment, d: LiveStock) => ReactNode> = {
  '찾음': () => '변동 전에 알려진 소식과 시각·크기가 맞음 · 원인 미확정',
  '짐작': () => '이 종목의 직접 소식 아님 · 원인 미확정',
  '못 찾음': (m, d) => `${hm(m.told_at!)}까지의 공시, 기사 제목, 동일 업종 종목에서 원인 미확인${m.by_rule ? ' · AI 호출 없이 판정' : ''}${d.today && minutes(m.at, d.now) < 30 ? ' · 30분간 재확인' : ''}`,
  '찾는 중': () => '약 3분 소요',
  '꺼짐': () => '변동 요인 수치와 공시·뉴스 목록만 제공',
  '버림': () => 'AI 답변이 근거와 맞지 않음 · 공시와 뉴스 직접 확인 필요',
  '한도': (_, d) => (d.today ? (d.cost.month_used >= d.cost.month_limit ? '이번 달 AI 비용 한도 도달 · 다음 달 재개' : 'AI 비용 한도 도달 · 변동 요인 수치와 공시·뉴스 목록만 제공') : 'AI 비용 한도 도달로 미분석'),
  '실패': (_, d) => `AI 응답 오류${d.today ? ' · 자동 재시도' : ''}`,
}

/** 기준을 넘은 순간 하나와 추정한 원인 */
function Reason({ m, d }: { m: Moment; d: LiveStock }) {
  const s = STATE[m.state], shown = m.claims.length > 0 || !!m.unknown
  return <Card title={`${hm(m.at)} 추정 원인`} sub={<>미설명 <b className={tone(m.rest)}>{pct(m.rest)}</b> · 평소의 {times(m.z)}</>} right={<span className="chips"><Tag kind={s.kind}>{s.name}</Tag>{m.claims.length > 0 && <Basis kind="ai" />}</span>}>
    {shown && <ul className="cl">{m.claims.map((c, i) => <li key={i}><Tag kind={c.role === '이유' ? 'me' : ''}>{c.role === '이유' ? (m.state === '짐작' ? '간접 소식' : '추정 원인') : c.role === '배경' ? '배경' : '이후 보도'}</Tag>
      <div>{c.text}{c.quote && <q>{c.quote}</q>}<div className="refs"><Sources list={c.sources} at={m.at} /></div></div></li>)}
      {m.unknown && <li><Tag>미확인</Tag><div>{m.unknown}</div></li>}</ul>}
    {m.missing.length > 0 && <p className="warnbar">{m.missing.join(', ')} 확인 실패 · 누락된 소식이 있을 수 있음</p>}
    <p className="note">{NOTE[m.state](m, d)}{m.told_at && m.state !== '못 찾음' && ` · ${hm(m.told_at)} 작성`}</p>
  </Card>
}

const apart = (m: number) => (m < 1 ? '직' : m < 60 ? `${Math.round(m)}분 ` : `약 ${Math.round(m / 60)}시간 `)

function Around({ d }: { d: LiveStock }) {
  const m = d.moves[0], stale = d.session && (!d.heard.filings || Date.parse(d.now) - Date.parse(d.heard.filings) > 600_000)
  return <Card title="공시·뉴스" sub="전 거래일 마감 이후" right={<Basis kind="fact" />}>
    {stale && <p className="warnbar">공시 수신 지연 · 누락된 공시가 있을 수 있음</p>}
    {d.news.length ? <ul className="moved near">{d.news.map((n, i) => { const lag = m && n.known_at.slice(0, 10) === m.at.slice(0, 10) ? (Date.parse(m.at) - Date.parse(n.known_at)) / 60_000 : null
      return <li key={i}><span>{n.url ? <a href={n.url} target="_blank" rel="noreferrer">{n.text}</a> : n.text}</span>
        <small>{n.known_at.slice(0, 10) === d.day ? '' : `${md(n.known_at)} `}{hm(n.known_at)} · {n.kind === '공시' ? '공시' : `${n.place} 제목`}{lag !== null && ` · 변동 ${apart(Math.abs(lag))}${lag >= 0 ? '전' : '후'}`}{n.plain && ` · ${n.plain}`}</small></li> })}</ul>
      : <p className="empty">조회 내역 없음</p>}
    <Help title="조회 기준">공시 시각은 수신 시각으로 실제보다 약 1분 늦습니다. 뉴스는 증권사가 제공하는 제목만 있어 원문 주소가 없습니다.</Help>
  </Card>
}

function After({ d }: { d: LiveStock }) {
  return <Card title="유사 공시 이후 평균" sub="다른 종목 기준" right={<Basis kind="est" />}>
    <ul className="moved">{d.after.map((e, i) => { const same = !e.passed || Math.abs(e.after.b) < 1.96 * e.after.se
      return <li key={i}><a href={factorLink(e.id)}>{e.name}</a><span>{e.n.toLocaleString('ko-KR')}건</span>
        <small>{e.day !== null && `당일~익일 시장 대비 ${pct(e.day, 1)} · `}이후 20거래일 {pct(e.after.b, 1)} (오차 ±{(1.96 * e.after.se * 100).toFixed(1)}%p){same && ' · 유의하지 않음'}</small></li> })}</ul>
  </Card>
}
