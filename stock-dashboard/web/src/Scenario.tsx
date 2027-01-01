import { Fragment, useEffect, useState } from 'react'
import { get, Refused, usePoll, type WhatDriver, type WhatIf, type WhatPage } from './api'
import { AXIS, BAND, BG, GRID, ME, ticks } from './charts'
import { DotKey, Dots } from './factorCharts'
import { amt, mdk, pct, signed, tone, won } from './format'
import { Basis, Card, Fail, Help, Icon, Kpi, Seg, Sized, Table, Wait } from './ui'

/** 이 화면은 용어 표시와 상관없이 기본 용어만 쓴다 (docs/03) */
const DAYS = [[1, '1거래일'], [5, '5거래일'], [20, '20거래일']] as const, MOST = 4
const WAYS = [['up', '상승'], ['down', '하락']] as const
type Way = 'up' | 'down'
type Draft = { id: string; way: Way; v: string }
const PRESETS: readonly (readonly [string, readonly (readonly [string, Way])[]])[] = [
  ['원화 약세·유가 상승·금리 상승', [['USDKRW', 'up'], ['WTI', 'up'], ['US10Y', 'up']]], ['미국 증시 급락·원화 약세', [['SPX', 'down'], ['USDKRW', 'up']]],
  ['국내 금리 상승', [['KTB3Y', 'up']]], ['경기 회복', [['SPX', 'up'], ['COPPER', 'up'], ['US10Y', 'up']]]]
const moved = (d: { diff: boolean }, v: number, digits = 1) => d.diff ? `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(2)}%p` : pct(v, digits)
const span = (low: number, high: number) => `${pct(low, 1)} ~ ${pct(high, 1)}`
const ymd = (d: string) => `${d.slice(0, 4)}.${+d.slice(5, 7)}.${+d.slice(8, 10)}`
/** 1, 2, 5로 시작하는 숫자로 맞춘다 */
const round = (v: number) => { const p = 10 ** Math.floor(Math.log10(v)), n = v / p; return +((n < 1.5 ? 1 : n < 3.5 ? 2 : n < 7.5 ? 5 : 10) * p).toPrecision(2) }
/** 처음 넣어 주는 크기: 그 기간에 스무 번에 한 번 볼 만한 변화(표준편차의 두 배) */
const start = (d: WhatDriver, days: number) => String(round(d.sizes![days]!.sd * 2 * (d.diff ? 1 : 100)))
const draft = (d: WhatDriver, way: Way, days: number): Draft => ({ id: d.id, way, v: start(d, days) })

/** 다른 화면을 보고 돌아와도 하던 자리에서 잇는다 */
let kept: { days: number; rows: Draft[] } | null = null

export function ScenarioPage() {
  const got = usePoll<WhatPage>('/api/scenario', 300), d = got.data
  if (!d) return <Wait got={got} what="시나리오 자료" />
  if (!d.as_of) return <p className="empty">시세 자료 미수신 · 매일 밤 장 마감 자료로 생성</p>
  if (!d.drivers.some(x => x.sizes)) return <p className="empty">환율·원자재·금리 자료 미수신 · 1년 이상의 자료 필요</p>
  return <><Fail got={got} what="시나리오 자료" /><Scenario d={d} /></>
}

function Scenario({ d }: { d: WhatPage }) {
  const able = d.drivers.filter(x => x.sizes), at = (id: string) => able.find(x => x.id === id)
  const fill = (set: readonly (readonly [string, Way])[], days: number) => set.flatMap(([id, way]) => at(id) ? [draft(at(id)!, way, days)] : [])
  const [days, setDays] = useState(kept?.days ?? 5), [rows, setRows] = useState<Draft[]>(() => {
    const old = kept?.rows.filter(r => at(r.id)), first = old?.length ? old : fill(PRESETS[0]![1], 5)
    return first.length ? first : [draft(able[0]!, 'up', 5)]
  })
  useEffect(() => { kept = { days, rows } }, [days, rows])
  const size = (r: Draft) => (r.way === 'up' ? 1 : -1) * Number(r.v) / (at(r.id)!.diff ? 1 : 100)
  const fine = (r: Draft) => r.v.trim() !== '' && Number(r.v) > 0 && (at(r.id)!.diff ? Number(r.v) <= 5 : Number(r.v) <= (r.way === 'up' ? 100 : 50))
  const good = rows.every(fine), ask = good ? JSON.stringify({ days, moves: rows.map(r => ({ id: r.id, size: size(r) })) }) : null
  const [answer, setAnswer] = useState<{ ask: string; a: WhatIf } | null>(null), [failed, setFailed] = useState<string | null>(null), [turn, setTurn] = useState(0)
  useEffect(() => {
    if (!ask) return
    const stop = new AbortController()
    const timer = window.setTimeout(async () => {          // 숫자를 쓰는 동안에는 묻지 않는다
      try {
        const a = await get<WhatIf>('/api/scenario', AbortSignal.any([stop.signal, AbortSignal.timeout(30_000)]), { method: 'POST', body: JSON.parse(ask) })
        setAnswer({ ask, a }); setFailed(null)
      } catch (e) { if (!stop.signal.aborted) setFailed(e instanceof Refused ? e.message : '서버 연결 끊김') }
    }, 300)
    return () => { stop.abort(); window.clearTimeout(timer) }
  }, [ask, d.as_of, turn])
  const change = (i: number, next: Partial<Draft>) => setRows(rows.map((r, j) => j === i ? { ...r, ...next } : r))
  const period = (n: number) => { setDays(n); setRows(rows.map(r => r.v === start(at(r.id)!, days) ? { ...r, v: start(at(r.id)!, n) } : r)) }      // 고쳐 쓴 크기는 그대로 둔다
  const spare = able.find(x => !rows.some(r => r.id === x.id)), stale = answer?.ask !== ask, waiting = good && stale && !failed

  return <>
    <div className="pair half">
      <Card className="bare" title="가정" sub={`${mdk(d.as_of!)} 장 마감 자료 기준`}>
        <div className="chips"><span className="faint">예시</span>{PRESETS.filter(([, set]) => set.every(([id]) => at(id))).map(([name, set]) => <button key={name} className="to" onClick={() => setRows(fill(set, days))}>{name}</button>)}</div>
        <div className="set"><b>변동 기간</b><Seg label="변동 기간" items={DAYS} value={days as 1 | 5 | 20} pick={period} /></div>
        <div className="conds">
          {rows.map((r, i) => <Line key={r.id} r={r} days={days} drivers={d.drivers} taken={rows.map(x => x.id)} good={fine(r)} change={next => change(i, next)} drop={rows.length > 1 ? () => setRows(rows.filter((_, j) => j !== i)) : null} />)}
          <div className="tools"><button type="button" className="lk" disabled={rows.length >= MOST || !spare} onClick={() => setRows([...rows, draft(spare!, 'up', days)])}>요인 추가</button><span className="note">최대 {MOST}개 · 자료가 없는 요인은 선택 불가</span></div>
        </div>
      </Card>
      <div aria-busy={waiting} data-old={stale || undefined} className="stack">
        {failed && <p className="warnbar" role="alert"><b>계산 실패</b> {failed}<button className="lk" onClick={() => { setFailed(null); setTurn(turn + 1) }}>다시 시도</button></p>}
        {answer ? <Sum a={answer.a} held={d.held} /> : !failed && <p className="empty">계산 중…</p>}
      </div>
    </div>
    <p className="sr" role="status">{waiting ? '계산 중' : answer ? '계산 완료' : ''}</p>
    {answer && <div className="stack" aria-busy={waiting} data-old={stale || undefined}><Detail a={answer.a} /></div>}
    {d.risk && <Risk r={d.risk} />}
    <Help>기준금리는 국고채 3년과 미국 2년 금리로 대신합니다. 리튬은 수집하는 자료가 없어 넣지 않았습니다. 고른 요인을 하나의 회귀식에 함께 넣어 최근 {Math.round(d.window / 250)}년의 관계를 계산합니다. 하나씩 계산해 더하지 않으므로 함께 움직이는 요인이 중복되지 않습니다. 고르지 않은 요인은 과거에 함께 움직인 평균만큼 움직인 것으로 봅니다.
      범위는 관계의 오차와 요인으로 설명되지 않는 변동을 합친 값으로, 같은 가정에서 10번 중 8번이 들어오는 폭입니다. 비슷한 과거는 {ymd(d.from)} 이후 모든 요인이 같은 방향으로 가정의 절반~2배 움직인 기간입니다. 합계에 현금은 넣지 않습니다. 미국 주식은 원화 금액 기준으로, 전날 밤 종가를 한국 거래일에 맞춰 계산합니다.</Help>
  </>
}

function Line({ r, days, drivers, taken, good, change, drop }: { r: Draft; days: number; drivers: WhatDriver[]; taken: string[]; good: boolean; change: (next: Partial<Draft>) => void; drop: (() => void) | null }) {
  const x = drivers.find(v => v.id === r.id)!, s = x.sizes![days]!, most = r.way === 'up' ? s.up : s.down
  return <fieldset><legend className="sr">{x.name} 가정</legend>
    <select aria-label="요인" value={r.id} onChange={e => { const n = drivers.find(v => v.id === e.target.value)!; change({ id: n.id, v: start(n, days) }) }}>
      {[...new Set(drivers.map(v => v.bucket))].map(b => <optgroup key={b} label={b}>{drivers.filter(v => v.bucket === b).map(v => <option key={v.id} value={v.id} disabled={!v.sizes || (v.id !== r.id && taken.includes(v.id))}>{v.name}{v.sizes ? '' : ' (자료 없음)'}</option>)}</optgroup>)}
    </select>
    <div className="how"><Seg label={`${x.name} 방향`} items={WAYS} value={r.way} pick={way => change({ way })} />
      <label className="val"><input type="number" min={0} step="any" inputMode="decimal" aria-label={`${x.name} 변동 크기`} aria-invalid={!good} value={r.v} onChange={e => change({ v: e.target.value })} />{x.diff ? '%p' : '%'}</label></div>
    {drop && <button type="button" className="icon" aria-label={`${x.name} 삭제`} onClick={drop}><Icon name="close" /></button>}
    <small className={good ? undefined : 'old'}>{good ? `${days}거래일 평소 ±${moved(x, x.diff ? s.sd : Math.expm1(s.sd)).slice(1)} · 과거 최대 ${moved(x, most)} · ${x.sure.length ? `확인된 관계 ${x.sure.join(', ')}` : '내 업종과 확인된 관계 없음'}` : `입력 범위 0 초과 ${x.diff ? '5%p' : r.way === 'up' ? '100%' : '50%'} 이하`}</small>
  </fieldset>
}

const weakest = (a: WhatIf) => a.rows.filter(r => r.value !== null).sort((p, q) => p.b - q.b)

function Sum({ a, held }: { a: WhatIf; held: number }) {
  const t = a.total, weak = weakest(a)[0]
  const over = a.warn.flatMap(w => w.kind === 'size' ? [w] : []), few = a.warn.find(w => w.kind === 'few')
  return <Card className="bare" title="과거 반응" sub={`${a.days}거래일 · ${a.moves.map(m => `${m.name} ${moved(m, m.size)}`).join(' · ')}`}>
      {(over.length > 0 || few) && <div className="warnbar">{over.map(w => <div key={w.id}><b>{w.name} 과거 범위 초과</b> {w.most === null ? '같은 방향으로 움직인 기록 없음' : `${a.days}거래일 최대 ${moved(a.moves.find(m => m.id === w.id)!, w.most)}`} · 관계를 연장한 값</div>)}
        {few && few.kind === 'few' && <div><b>{few.n ? `비슷한 과거 ${few.n}번` : '비슷한 과거 없음'}</b> {few.n ? '사례가 적어 결과의 신뢰도 낮음' : '함께 일어난 적이 없는 조합'}</div>}</div>}
      {t ? <div className="kpi two">
        <Kpi label="보유 종목 합계 80% 범위" value={span(t.low / t.value, t.high / t.value)}>{amt(`${signed(t.low)} ~ ${signed(t.high)}원`)}</Kpi>
        <Kpi label="보유 종목 합계 평균" value={pct(t.won / t.value, 1)} tone={Math.abs(t.won) > 1.96 * t.se ? tone(t.won) : ''}>{amt(`${signed(t.won)}원`)}{Math.abs(t.won) > 1.96 * t.se ? '' : ' · 방향 불확실'}</Kpi>
        <Kpi label="가장 약한 종목" value={weak!.name}>평균 {pct(weak!.b, 1)} · {span(weak!.low, weak!.high)}</Kpi>
        <Kpi label="과거 범위 적중률" value={a.check ? `${Math.round(a.check.cover * 100)}%` : '−'}>{a.check ? `목표 80% · 요인 설명력 ${Math.max(0, Math.round(a.check.explained * 100))}%` : '자료 부족으로 미확인'}</Kpi>
      </div> : <p className="empty">{held ? '계산 가능한 보유 종목 없음 · 지수만 표시' : '보유 종목 없음 · 지수만 표시'}</p>}
      <p className="note"><Basis kind="est" /> · 예측이 아닌 과거의 동반 변동 · 가정이 일어날 가능성은 미포함{a.check && a.check.explained < 0.02 && ' · 이 요인들은 보유 종목의 과거 변동을 거의 설명하지 못함'}</p>
      {a.left.length > 0 && <p className="note">계산 제외 · {[...new Set(a.left.map(r => r.why))].map(why => `${a.left.filter(r => r.why === why).map(r => r.name).join(', ')} (${why})`).join(' · ')}</p>}
    </Card>
}

function Detail({ a }: { a: WhatIf }) {
  const t = a.total, mine = weakest(a), index = a.rows.filter(r => r.value === null), s = a.similar
  const known = s.rows.filter(r => r.own !== null), some = known.some(r => r.share < 0.999), hue = (v: number | null) => v && Math.abs(v) >= 0.0005 ? tone(v) : ''
  return <>
    <Card title="종목별 반응" sub={`${a.days}거래일 변동률 · 약한 순`}>
      <div className="lg"><span><i className="box" style={{ background: BAND }} />80% 범위</span><span><i className="dotk" style={{ background: ME }} />평균</span><span><i className="ring" style={{ borderColor: ME }} />평균의 방향 불확실</span></div>
      <Spans rows={mine} index={index} moves={a.moves} />
      <Table head={['종목', '평가금액', '평균', '80% 범위', '평균 금액', ...a.moves.map(m => m.name), '사용 거래일']} rows={[...mine, ...index].map(r => [r.name, r.value === null ? '−' : amt(`${won(r.value)}원`), pct(r.b), `${pct(r.low)} ~ ${pct(r.high)}`, r.value === null ? '−' : amt(`${signed(r.value * r.b)}원`), ...r.parts.map(v => pct(v)), r.n])} />
    </Card>
    <div className="g2">
      <Card title="비슷했던 과거" sub={s.n ? `${s.n}번 중 가까운 ${s.rows.length}번` : null}>
        {s.rows.length ? <><div className="scroll"><table className="list"><thead><tr><th>기간</th>{known.length > 0 && <th>내 종목</th>}<th>코스피</th>{a.moves.map(m => <th key={m.id}>{m.name}</th>)}</tr></thead>
          <tbody>{s.rows.map(r => <tr key={r.to}><th>{a.days === 1 ? ymd(r.to) : `${ymd(r.from)}~${r.to.slice(0, 4) === r.from.slice(0, 4) ? ymd(r.to).slice(5) : ymd(r.to)}`}</th>{known.length > 0 && <td>{r.own === null ? '−' : <><b className={hue(r.own)}>{pct(r.own, 1)}</b>{r.share < 0.999 && <span className="faint"> *</span>}</>}</td>}
            <td className={hue(r.kospi)}>{r.kospi === null ? '−' : pct(r.kospi, 1)}</td>{r.moves.map((v, i) => <td key={i}>{moved(a.moves[i]!, v)}</td>)}</tr>)}</tbody></table></div>
          {s.known > 0 && <p className="note">현재 보유 비중을 적용한 값 · {s.known}번 중 {s.fell}번 하락, 중간값 {pct(s.mid!, 1)}{some && ' · * 당시 시세가 없는 종목 제외'}</p>}</>
          : <p className="empty">{ymd(a.from)} 이후 함께 일어난 기간 없음</p>}
      </Card>
      <div className="stack">
        {t && a.moves.length > 1 && <Card title="요인별 몫" sub="보유 종목 합계 평균"><div>{a.moves.map((m, i) => <div className="row" key={m.id}><span>{m.name} {moved(m, m.size)}</span><b>{pct(t.parts[i]! / t.value)} · {amt(`${signed(t.parts[i]!)}원`)}</b></div>)}</div></Card>}
        <Card title="함께 움직인 요인" sub="과거 평균 · 결과에 포함">
          {a.others.length ? <div>{a.others.slice(0, 5).map(m => <div className="row" key={m.id}><span>{m.name}</span><b>{moved(m, m.size)}</b></div>)}</div> : <p className="empty">뚜렷하게 함께 움직인 요인 없음</p>}
        </Card>
      </div>
    </div>
  </>
}

/** 자리에 맞게 자른 이름. 한글은 넓고 영문과 빈칸은 좁다 */
const clip = (name: string, room: number) => {
  let used = 0
  for (let i = 0; i < name.length; i++) {
    used += /[가-힣A-Z&]/.test(name[i]!) ? 11.5 : 7
    if (used > room) return `${name.slice(0, Math.max(1, i - 1)).trim()}…`
  }
  return name
}

/** 종목마다의 80% 범위와 평균. 아래 두 줄은 견주어 볼 지수다 */
function Spans({ rows, index, moves }: { rows: WhatIf['rows']; index: WhatIf['rows']; moves: WhatIf['moves'] }) {
  const all = [...rows, ...index], RH = 34, top = 6, gap = rows.length && index.length ? 12 : 0, H = top + all.length * RH + gap + 26
  return <Sized height={H} label={`종목별 80% 범위. ${all.map(r => `${r.name} 평균 ${pct(r.b, 1)}, ${span(r.low, r.high)}`).join(', ')}`}>{W => {
    const left = Math.min(150, W * 0.34), right = 58, lo0 = Math.min(0, ...all.map(r => r.low)), hi0 = Math.max(0, ...all.map(r => r.high)), pad = (hi0 - lo0) * 0.03 || 0.01, lo = lo0 - pad, hi = hi0 + pad
    const x = (v: number) => left + (v - lo) / (hi - lo) * (W - left - right), bottom = H - 26
    return <>
      {ticks(lo, hi, W < 460 ? 3 : 6).map(v => <Fragment key={v}><line x1={x(v)} x2={x(v)} y1={top} y2={bottom} stroke={GRID} /><text x={x(v)} y={H - 8} textAnchor="middle">{pct(v, 0)}</text></Fragment>)}
      <line x1={x(0)} x2={x(0)} y1={top} y2={bottom} stroke={AXIS} />
      {all.map((r, i) => {
        const y = top + (i + 0.5) * RH + (i >= rows.length ? gap : 0), sure = Math.abs(r.b) > 1.96 * r.se
        return <Fragment key={r.symbol ?? r.name}>
          <text className="k" x={0} y={y + 4} style={{ fontWeight: 500 }}>{clip(r.name, left - 10)}</text>
          <rect x={x(r.low)} y={y - 6} width={x(r.high) - x(r.low)} height={12} rx={4} fill={BAND} />
          <circle cx={x(r.b)} cy={y} r={5} fill={sure ? ME : BG} stroke={sure ? BG : ME} strokeWidth={2} />
          <text className="k" x={W} y={y + 4} textAnchor="end">{pct(r.b, 1)}</text>
          <rect x={0} y={y - RH / 2} width={W} height={RH} fill="transparent" data-tip={`${r.name}\n80% 범위 ${span(r.low, r.high)}\n평균 ${pct(r.b)}${sure ? '' : ' (방향 불확실)'}${moves.length > 1 ? `\n${moves.map((m, j) => `${m.name} ${pct(r.parts[j]!)}`).join('\n')}` : ''}`} />
        </Fragment>
      })}
    </>
  }}</Sized>
}

function Risk({ r }: { r: NonNullable<WhatPage['risk']> }) {
  const firm = r.lean[0]
  return <Card title="보유 종목의 쏠림" right={<Basis kind="est" />}>
    <div className="kpi">
      <Kpi label="가장 큰 종목" value={`${Math.round(r.top.share * 100)}%`}>{r.top.name}</Kpi>
      <Kpi label="가장 큰 업종" value={`${Math.round(r.group.share * 100)}%`}>{r.group.name} · 전체 {r.groups}개 업종</Kpi>
      <Kpi label="종목 간 상관" value={r.corr === null ? '−' : r.corr.toFixed(2).replace('-', '−')}>1에 가까울수록 함께 변동</Kpi>
      <Kpi label="가장 큰 영향 요인" value={firm && Math.abs(firm.b) > 1.96 * firm.se ? firm.name : '−'}>{firm && Math.abs(firm.b) > 1.96 * firm.se ? `${moved(firm, firm.size)} 시 ${pct(firm.b, 1)}` : '뚜렷한 요인 없음'}</Kpi>
    </div>
    {r.lean.length > 0 && <><h3>요인별 민감도<span className="sub">요인 하나가 5거래일에 평소 크기만큼 상승할 때</span></h3><DotKey />
      <Dots rows={r.lean.slice(0, 8).map(v => ({ name: v.name, b: v.b, se: v.se, tip: `${v.name} ${moved(v, v.size)} 기준` }))} format={v => pct(v, 1)} label="요인별 보유 종목 합계의 반응" />
      <p className="note">요인을 하나씩 본 값이라 서로 더할 수 없음</p></>}
  </Card>
}
