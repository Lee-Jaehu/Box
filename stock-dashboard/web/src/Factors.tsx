import { useState, type ReactNode } from 'react'
import { usePoll, type Cell, type Factor, type Factors, type FactorBrief as Brief, type FactorDriver, type Mark } from './api'
import { Around, DotKey, Dots, Tens, Watch, type Line } from './factorCharts'
import { md, mdk, pct } from './format'
import { Basis, Card, Fail, Fold, Help, Icon, Kpi, Result, Table, Tag, Wait } from './ui'

/** 이 화면은 용어 표시와 상관없이 기본 용어만 쓴다 (docs/03) */
export const factorLink = (id: string) => `#/factors/${encodeURIComponent(id)}`
const ic = (v: number) => (+v.toFixed(3) === 0 ? 0 : v).toFixed(3).replace('-', '−')
/** 화면의 크기(5%, 0.1%p)를 시험에 쓴 단위로. 금리는 %p 그대로, 나머지는 로그 변화율 */
const amount = (d: { diff: boolean | null }, size: number) => d.diff ? size : Math.log1p(size)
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
const live = (c: Cell | Brief | undefined) => !!c && (c.mark === '확인' || c.mark === '흔들림') && !c.covered
const EMPTY = <p className="empty">검증 결과 없음 · 2년 이상의 시세와 분석 자료 필요</p>

/** 투자 판단에 쓰는 화면. 무엇이 바뀌었나, 이만큼 움직이면 어디가 움직이나 */
export function FactorsPage({ id }: { id: string | null }) {
  return id ? <One key={id} id={id} /> : <Overview />
}

function Overview() {
  const got = usePoll<Factors>('/api/factors', 300), d = got.data
  if (!d) return <Wait got={got} what="영향 요인" />
  if (!d.run) return EMPTY
  const n = (k: string) => d.counts[k] ?? 0
  return <>
    <Fail got={got} what="영향 요인" />
    <section className="card bare"><div className="kpi">
      <Kpi label="확인된 요인" value={`${n('확인')}개`}>{mdk(d.run.as_of)} 검증</Kpi>
      <Kpi label="약화된 요인" value={`${n('약해짐')}개`}>최근 자료에서 유의하지 않음</Kpi>
      <Kpi label="관찰 중" value={`${n('관찰')}개`}>60거래일 후 재확인</Kpi>
      <Kpi label="최근 점검" value={d.watch_day ? mdk(d.watch_day) : '−'}><a href="#/tests">검증 상세</a></Kpi>
    </div>
      <p className="note">과거 상관관계 기준 · 인과관계 미확정 · 통과한 관계의 약 10%는 우연일 수 있음</p>
      {d.note && <p className="said"><Basis kind="sum" /> {d.note.body}</p>}
    </section>
    <Scenario d={d} />
    <div className="g2"><Changes d={d} /><Traits d={d} /></div>
    <Heat d={d} />
  </>
}

/** 시험의 근거를 확인하고 가설을 정하는 관리 화면 */
export function FactorTests() {
  const got = usePoll<Factors>('/api/factors', 300), d = got.data
  if (!d) return <Wait got={got} what="검증 결과" />
  if (!d.run) return EMPTY
  const r = d.run
  return <>
    <Fail got={got} what="검증 결과" />
    <section className="card bare"><div className="kpi">
      <Kpi label="검증한 관계" value={`${r.tested.toLocaleString('ko-KR')}개`}>{mdk(r.as_of)} 기준</Kpi>
      <Kpi label="기준 통과" value={`${r.passed}개`}>우연 포함 비율 약 10% 이내로 관리</Kpi>
      <Kpi label="검토 대기" value={`${d.proposals.length}건`}>AI 제안 가설</Kpi>
      <Kpi label="최근 점검" value={d.watch_day ? mdk(d.watch_day) : '−'}>거래일 22:20</Kpi>
    </div>{r.missing.length > 0 && <p className="note">자료 부족으로 미검증 · {r.missing.join(', ')}</p>}</section>
    {d.proposals.length > 0 && <Proposals d={d} />}
    <Info d={d} />
    <div className="g2"><Events d={d} /><Deep d={d} /></div>
  </>
}

function Changes({ d }: { d: Factors }) {
  const [all, setAll] = useState(false), list = all ? d.changes : d.changes.slice(0, 4)
  return <Card title="최근 변경" sub="2개월">
    {list.length ? <ul className="moved">{list.map((c, i) => <li key={i}><a href={factorLink(c.id)}>{c.name}</a>
      <span><MarkTag mark={c.was} /><span className="arrow" aria-label="에서">→</span><MarkTag mark={c.now} /></span><small>{md(c.as_of)} · {c.reason}</small></li>)}</ul> : <p className="empty">변경 없음</p>}
    {d.changes.length > 4 && <button className="lk" onClick={() => setAll(!all)}>{all ? '접기' : `${d.changes.length - 4}건 더 보기`}</button>}
  </Card>
}

/** 확인된 종목 특성. 값이 큰 종목이 뒤에 더 올랐는지 덜 올랐는지만 말한다 */
function Traits({ d }: { d: Factors }) {
  const firm = d.info.filter(x => live(x.h['5'])).sort((a, b) => Math.abs(b.h['5']!.b) - Math.abs(a.h['5']!.b))
  return <Card title="종목 특성" sub="이후 5거래일 수익과의 관계" right={<Basis kind="est" />}>
    {firm.length ? <div className="scroll"><table className="list"><thead><tr><th>값이 높은 종목</th><th>이후 5거래일</th><th>상태</th></tr></thead>
      <tbody>{firm.slice(0, 8).map(x => { const c = x.h['5']!; return <tr key={x.driver}><th><a href={factorLink(c.id)} data-tip={x.how}>{x.name}</a></th><td><b className={c.b > 0 ? 'up' : 'down'}>상대 {c.b > 0 ? '강세' : '약세'}</b></td><td><MarkTag mark={c.mark} /></td></tr> })}</tbody></table></div>
      : <p className="empty">확인된 특성 없음</p>}
  </Card>
}

function Proposals({ d }: { d: Factors }) {
  return <Card title="검토 대기" sub="승인한 가설만 검증" right={<Basis kind="ai" />}>
    <ul className="moved">{d.proposals.map(p => <li key={p.id}><b>{p.name}</b>{p.sign !== null && <span className="sub">예상 방향 {p.sign > 0 ? '동일' : '반대'}</span>}
      <p>{p.why}</p>{p.other && <p className="note">다른 설명 · {p.other}</p>}<Help title="승인·기각 명령"><code>stockdash factors approve {p.id.includes(' ') ? `'${p.id}'` : p.id}</code> 기각은 approve 대신 reject와 --why를 사용합니다.</Help></li>)}</ul>
  </Card>
}

function Heat({ d }: { d: Factors }) {
  const at = new Map(d.cells.map(c => [`${c.d}|${c.t}`, c])), size = (x: FactorDriver) => amount(x, x.step)
  const shown = (c: Cell) => c.passed && !c.covered && c.mark !== '근거 부족'
  const high = Math.max(0.001, ...d.cells.filter(shown).map(c => Math.abs(c.b * size(d.drivers.find(x => x.id === c.d)!))))
  const strong = d.targets.filter(t => t.name === '코스피' || d.cells.some(c => c.t === t.name && (shown(c) || c.covered && c.passed))), none = d.targets.filter(t => !strong.includes(t))
  return <Card title="업종별 반응" sub="요인 상승 시 시장 대비 변동률" right={<Basis kind="est" />}>
    <div className="lg"><span><i className="box" style={{ background: tint(high, high) }} />상대 상승</span><span><i className="box" style={{ background: tint(-high, high) }} />상대 하락</span><span><b>·</b>근거 부족</span><span>점선 관찰 중</span></div>
    <div className="scroll"><table className="heat"><thead><tr><th>업종</th>{d.drivers.map(x => <th key={x.id}>{x.name}<small>{step(x)}</small></th>)}</tr></thead>
      <tbody>{strong.map(t => <tr key={t.name}><th>{t.name}</th>{d.drivers.map(x => {
        const c = at.get(`${x.id}|${t.name}`)
        if (!c) return <td key={x.id} />
        const v = c.b * size(x), on = shown(c)
        const tip = `${x.name} ${step(x)} → ${t.name}\n${pct(v)} (오차 ±${(196 * c.se * size(x)).toFixed(2)}%p)\n${on ? markName(c.mark) : c.passed && c.covered ? `${c.covered}에 포함된 효과로 별도 집계 제외` : '근거 부족'}`
        return <td key={x.id} className={c.mark === '새로 찾음' && on ? 'new' : undefined} style={on && c.mark !== '약해짐' ? { background: tint(v, high) } : undefined}>
          <a href={factorLink(c.id)} data-tip={tip} aria-label={tip}>{on ? pct(v, 1) : c.passed && c.covered ? <small>중복</small> : '·'}</a></td>
      })}</tr>)}</tbody></table></div>
    <Help title="표 읽는 법">코스피 행은 지수 자체의 변동률입니다. '중복'은 더 강한 요인과 함께 움직여 별도로 집계하지 않은 관계입니다.{none.length > 0 && ` 기준을 통과한 요인이 없는 업종: ${none.map(t => t.name).join(', ')}.`}</Help>
  </Card>
}
const tint = (v: number, high: number) => `color-mix(in srgb, var(--${v > 0 ? 'up' : 'down'}) ${Math.round((0.1 + 0.32 * Math.min(1, Math.abs(v) / high)) * 100)}%, transparent)`

/** 확인된 관계만으로 답하는 '만약에'. 요인 하나가 하루에 그만큼 움직였을 때의 업종. 여러 요인과 내 종목은 시나리오 화면에 있다 */
function Scenario({ d }: { d: Factors }) {
  const count = (id: string) => d.cells.filter(c => c.d === id && live(c)).length
  const order = d.drivers.slice().sort((a, b) => count(b.id) - count(a.id))
  const [pick, setPick] = useState(order[0]!.id), x = d.drivers.find(v => v.id === pick)!
  const [text, setText] = useState(String(x.diff ? x.step : +(x.step * 100).toFixed(2)))
  const raw = Number(text), good = text.trim() !== '' && Number.isFinite(raw) && raw !== 0 && Math.abs(raw) <= (x.diff ? 5 : 50), move = good ? amount(x, x.diff ? raw : raw / 100) : 0
  const cell = (t: string) => { const c = d.cells.find(v => v.d === pick && v.t === t); return live(c) ? c! : null }, market = cell('코스피')
  const rows: Line[] = d.targets.flatMap(t => {
    const own = t.name === '코스피' ? null : cell(t.name), beta = t.beta
    if (!own && !(market && beta !== null)) return []
    const a = own?.b ?? 0, m = market && beta !== null ? beta * market.b : 0
    return [{ name: t.name, b: (a + m) * move, se: Math.hypot(own?.se ?? 0, market && beta !== null ? beta * market.se : 0) * Math.abs(move),
      tip: own && m ? `업종 고유 ${pct(a * move)}, 시장 경유 ${pct(m * move)}` : own ? '업종 고유 효과' : '시장 경유 효과' }]
  }).sort((p, q) => Math.abs(q.b) - Math.abs(p.b))
  const change = (id: string) => { const n = d.drivers.find(v => v.id === id)!; setPick(id); setText(String(n.diff ? n.step : +(n.step * 100).toFixed(2))) }
  return <Card title="요인 하나와 업종 반응" sub="확인된 관계 기준 당일 평균" right={<a className="more" href="#/scenario">여러 요인과 내 종목</a>}>
    <div className="ask">
      <label>요인<select value={pick} onChange={e => change(e.target.value)}>{order.map(v => <option key={v.id} value={v.id}>{v.name}{count(v.id) ? '' : ' (확인된 관계 없음)'}</option>)}</select></label>
      <label>하루 변동<input type="number" inputMode="decimal" step={x.diff ? 0.05 : 0.5} value={text} onChange={e => setText(e.target.value)} />{x.diff ? '%p' : '%'}</label>
    </div>
    {!good ? <p className="empty">입력 범위 ±{x.diff ? '5%p' : '50%'} (0 제외)</p> : rows.length ? <>
      {x.max !== undefined && Math.abs(move) > x.max && <p className="warnbar">과거 최대 변동 {x.diff ? `${x.max.toFixed(2)}%p` : `${((Math.exp(x.max) - 1) * 100).toFixed(1)}%`} 초과 · 결과의 근거 없음</p>}
      <DotKey /><Dots rows={rows} format={v => pct(v, 1)} label={`${x.name} ${raw}${x.diff ? '%p' : '%'} 변동 시 업종 반응`} />
      <p className="note">미래 예측이 아닌 과거 평균 · 다른 요인은 변동 없음으로 가정{!market && ' · 코스피와의 관계 미확인으로 업종 고유 효과만 반영'}</p>
    </> : <p className="empty">확인된 관계 없음</p>}
  </Card>
}

const Ic = ({ c, wide }: { c: Brief | undefined; wide?: boolean }) => <td className={wide ? 'w1' : ''}>{c ? <a className={c.passed ? 'sure' : 'faint'} href={factorLink(c.id)}>{ic(c.b)}</a> : '−'}</td>

function Info({ d }: { d: Factors }) {
  const [all, setAll] = useState(false), firm = d.info.filter(x => x.h['5'] && x.h['5'].mark !== '근거 부족'), rest = d.info.length - firm.length
  return <Card title="종목 정보별 예측력" sub="정보 순위와 이후 수익 순위의 상관 (IC)">
    <div className="scroll"><table className="list"><thead><tr><th>정보</th><th>모델 비중</th><th className="w1">1일</th><th>5일</th><th className="w1">20일</th><th className="w1">60일</th><th>상태</th></tr></thead>
      <tbody>{(all ? d.info : firm).map(x => <tr key={x.driver}><th><span data-tip={x.how} tabIndex={0}>{x.name}</span></th><td>{x.share === null ? <span className="faint">{x.used ? '−' : '미사용'}</span> : `${Math.round(x.share * 100)}%`}</td>
        <Ic c={x.h['1']} wide /><Ic c={x.h['5']} /><Ic c={x.h['20']} wide /><Ic c={x.h['60']} wide /><td>{x.h['5'] && <MarkTag mark={x.h['5'].mark} />}</td></tr>)}</tbody></table></div>
    {!firm.length && <p className="empty">5거래일 기준 통과 정보 없음</p>}
    {rest > 0 && <button className="lk" onClick={() => setAll(!all)}>{all ? '통과한 정보만 보기' : `근거 부족 ${rest}개 보기`}</button>}
    <Help title="표 읽는 법">굵은 값은 기준 통과, 상태는 5일 기준입니다. 0보다 크면 값이 큰 종목의 이후 수익률이 더 높았고, 작으면 더 낮았습니다.</Help>
  </Card>
}

function Events({ d }: { d: Factors }) {
  const cell = (c: Brief | undefined) => c ? <a className={c.passed ? 'sure' : 'faint'} href={factorLink(c.id)} data-tip={`오차 ±${(196 * c.se).toFixed(2)}%p\n${markName(c.mark)}`}>{pct(c.b, 1)}</a> : '−'
  return <Card title="공시별 시장 대비 수익률" sub="굵은 값은 기준 통과">
    {d.events.length ? <div className="scroll"><table className="list"><thead><tr><th>공시</th><th className="w1">건수</th><th>당일~익일</th><th>이후 5일</th><th>이후 20일</th></tr></thead>
      <tbody>{d.events.map(e => <tr key={e.name}><th>{e.name}</th><td className="w1">{e.n.toLocaleString('ko-KR')}</td><td>{cell(e.h['0'])}</td><td>{cell(e.h['5'])}</td><td>{cell(e.h['20'])}</td></tr>)}</tbody></table></div>
      : <p className="empty">표본 부족 · 공시별 60건 필요</p>}
    <p className="note">계약·증자 규모 미반영</p>
  </Card>
}

function Deep({ d }: { d: Factors }) {
  const drops = d.info.filter(x => x.drop && x.drop.b > 2 * x.drop.se).sort((a, b) => b.drop!.b - a.drop!.b).slice(0, 6)
  const list = (title: string, rows: (Brief & { name: string })[]) => rows.length > 0 && <><h3>{title}</h3><ul className="moved">{rows.map(p => <li key={p.id}><a href={factorLink(p.id)}>{p.name}</a><span><MarkTag mark={p.mark} /></span></li>)}</ul></>
  return <Card title="정보별 기여도" sub="제외 시 줄어드는 예측력 (IC)">
    {d.ablation && drops.length ? <><DotKey /><Dots rows={drops.map(x => ({ name: x.name, b: x.drop!.b, se: x.drop!.se }))} format={ic} label="정보를 제외했을 때 줄어드는 IC" />
      <p className="note">전체 사용 시 IC {ic(d.ablation.ic)} · 회귀 모델 기준으로 실제 예측 모델의 비중과 다름</p></> : <p className="empty">제외 시 유의한 감소 없음 · 정보 간 중복</p>}
    {list('결합 시 예측력이 높아지는 정보', d.pairs)}
    {list('시장 상황별 가설', d.special)}
    {d.natural.length > 0 && <><h3>제도 변경 전후 비교</h3>{d.natural.map(n => <p className="note" key={n.id}><b>{n.name} ({n.on.replaceAll('-', '.')})</b> 공매도 상위 종목의 이후 20거래일 차이 {pct(n.b, 1)}p · {n.p < 0.05 ? '유의함' : '유의하지 않음'}</p>)}</>}
  </Card>
}

// ───────────── 요인 하나 ─────────────
function One({ id }: { id: string }) {
  const got = usePoll<Factor>(`/api/factors/one?id=${encodeURIComponent(id)}`, 300), d = got.data
  const back = <a className="more" href="#/factors">영향 요인 전체</a>
  if (!d) return <>{back}<Wait got={got} what="검증 결과" /></>
  const sens = d.kind === 'SENS', event = d.kind === 'EVENT', size = sens ? amount(d, d.step!) : 1, show = sens || event ? pct : ic, f = (v: number) => show(v * size)
  const x = d.detail, line = (name: string, e: { b: number; se: number; n: number }): Line => ({ name, b: e.b * size, se: e.se * size, tip: `${e.n.toLocaleString('ko-KR')}${event ? '건' : '일'}` })
  const years = (x.years ?? []).map(y => line(`${y.y}년`, y)), on = (x.regimes ?? []).map(r => line(REGIME[r.id] ?? r.id, r))
  return <>
    {back}
    <Fail got={got} what="검증 결과" />
    <section className="card bare">
      <div className="head"><div><h2>{d.name}</h2><span className="sub">{d.kind_name}</span></div><MarkTag mark={d.mark} /></div>
      <div className="kpi">
        <Kpi label={sens ? `${d.driver_name} ${step({ step: d.step!, diff: d.diff! })} 시` : event ? '평균 변동률' : '순위 상관 (IC)'} value={f(d.b)}>오차 ±{f(1.96 * d.se).replace(/^[+−]/, '')}{sens || event ? 'p' : ''}</Kpi>
        <Kpi label="신뢰도" value={d.grade ? `${d.grade}등급` : '−'}>{d.grade ? GRADE[d.grade] : '기준 미달'}</Kpi>
        <Kpi label="최근 250거래일" value={d.later === null ? '−' : f(d.later)}>{d.later === null ? '집계 전' : `${d.later * d.fit > 0 ? '방향 유지' : '방향 반대'} · 이전 ${f(d.fit)}`}</Kpi>
        <Kpi label="약화 점수" value={d.score === null ? '−' : d.score.toFixed(2)}>1 초과 시 약화</Kpi>
      </div>
      <p className="note">{[d.reason || d.status_help, `${d.n.toLocaleString('ko-KR')}${event ? '건' : '거래일'} 기준`, d.covered && `${d.covered}와 중복`, d.how && `계산식 ${d.how}`].filter(Boolean).join(' · ')}</p>
    </section>
    {(d.why || d.other) && <Card title="배경" sub={d.by_ai ? '자료로 확인되지 않음' : '검증 전에 정한 가설'} right={d.by_ai && <Basis kind="ai" />}>
      {d.why && <p className="say">{d.channel && <Tag>{d.channel}</Tag>} {d.why}</p>}{d.other && <p className="say"><Tag>다른 설명</Tag> {d.other}</p>}</Card>}
    <div className="g2">
      {d.stocks.length > 0 && <Lines title="종목별" sub={(x.stocks?.n ?? 0) > 10 ? '상위 5 · 하위 5' : '업종 평균으로 보정'} rows={d.stocks.map(s => ({ name: s.name, b: s.b * size, se: s.se * size }))} f={show} />}
      {years.length > 0 && <Lines title="연도별" rows={years} f={show} />}
      {x.path && x.path.length > 1 && <Card title="공시 전후 20거래일" sub="시장 대비 누적"><Around rows={x.path} format={v => pct(v, 1)} /></Card>}
      {x.bins && x.bins.every(Boolean) && <Card title="10분위별 수익률" sub={`이후 ${d.h}거래일`}><Tens rows={x.bins} format={v => pct(v, 1)} /></Card>}
    </div>
    <Fold title="검증 상세" id="factor">
      <div className="g2">
        <Card className="bare" title="검증 항목"><dl className="qa">{d.answers.map(a => <div key={a.q}><dt>{a.q}</dt><dd>{a.a}</dd>{a.good !== null && <span role="img" aria-label={a.good ? '충족' : '미달'}><Icon name={a.good ? 'check' : 'close'} className={a.good ? '' : 'no'} /></span>}</div>)}</dl></Card>
        <div className="stack">
          <Card className="bare" title="인과관계 근거" sub="아래로 갈수록 강한 근거"><ol className="steps">{d.checks.map(c => <li key={c.name}><span>{c.name}</span><Result ok={c.ok} words={['통과', '미달', '미검증']} /></li>)}</ol>
            <p className="note">모두 통과해도 인과관계는 확정되지 않음</p></Card>
          {d.path.length > 1 && <Card title="약화 점수 추이" sub="거래일마다 점검"><Watch path={d.path} /></Card>}
        </div>
        {sens && x.lags && x.lags.length > 1 && <Lines title="시차별" sub="당일부터 누적" rows={x.lags.map(l => line(l.h ? `${l.h}일 후까지` : '당일', l))} f={show} />}
        {on.length > 0 && <Lines title="시장 상황별" rows={on} f={show} />}
        {x.groups && x.groups.length > 1 && <Lines title="업종별" sub="업종 내 비교" rows={x.groups.map(g => line(g.g, g))} f={show} />}
      </div>
      <Table title="검증 이력" head={['검증일', '크기', '최근 250일', '기준', '등급']} rows={d.history.slice().reverse().map(h => [h.as_of, f(h.b), h.later === null ? '−' : f(h.later), h.passed ? '통과' : '미달', h.grade ?? '−'])} />
    </Fold>
  </>
}
const GRADE: Record<string, string> = { A: '여러 방법에서 같은 결과', B: '기준 통과, 일부 항목 미달', C: '방향만 일치, 기준 미달' }
const REGIME: Record<string, string> = { UP: '상승장', SIDE: '횡보장', DOWN: '하락장', VOL_HI: '고변동 구간', VOL_LO: '저변동 구간', RATE_UP: '미국 금리 상승기', RATE_DN: '미국 금리 하락기', KRW_WEAK: '원화 약세기', KRW_STRONG: '원화 강세기' }

function Lines({ title, sub, rows, f }: { title: string; sub?: ReactNode; rows: Line[]; f: (v: number) => string }) {
  return <Card title={title} sub={sub}><Dots rows={rows} format={f} label={title} /></Card>
}
