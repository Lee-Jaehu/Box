import { useState, type ReactNode } from 'react'
import { usePoll, type Cell, type Factor, type Factors, type FactorBrief as Brief, type FactorDriver, type Mark } from './api'
import { Around, DotKey, Dots, Tens, Watch, type Line } from './factorCharts'
import { josa, md, mdk } from './format'
import { Basis, Card, Kpi, Table, Tag } from './ui'

/** 이 화면은 말투와 상관없이 기본 말만 쓴다 (docs/03) */
export const factorLink = (id: string) => `#/factors/${encodeURIComponent(id)}`
export const pct = (v: number, digits = 2) => { const t = (Math.abs(v) * 100).toFixed(digits); return `${+t === 0 ? '' : v > 0 ? '+' : '−'}${t}%` }
const ic = (v: number) => (+v.toFixed(3) === 0 ? 0 : v).toFixed(3).replace('-', '−')
/** 화면의 크기(5%, 0.1%p)를 시험에 쓴 단위로. 금리는 %p 그대로, 나머지는 로그 변화율 */
const amount = (d: { diff: boolean | null }, size: number) => d.diff ? size : Math.log1p(size)
export const step = (d: { step: number; diff: boolean }, sign = '+') => d.diff ? `${sign}${d.step}%p` : `${sign}${+(d.step * 100).toFixed(2)}%`

const MARK: Record<Mark, { kind: string; help: string }> = {
  '확인': { kind: 'ok', help: '앞 기간, 뒤 기간, 그 뒤에 쌓인 자료에서 모두 기준을 넘었어요. 원인이라는 뜻은 아니에요' },
  '흔들림': { kind: '', help: '확인된 관계인데 요즘 자료에서 힘이 줄고 있어요. 매일 지켜봐요' },
  '약해짐': { kind: 'warn', help: '예전에는 맞았지만 요즘 자료에서는 힘이 사라졌어요' },
  '새로 찾음': { kind: 'me', help: '기준을 처음 넘었어요. 60거래일이 더 쌓이면 다시 확인해요' },
  '근거 부족': { kind: '', help: '아직 기준을 넘지 못했어요. 영향이 없다는 뜻은 아니에요' },
  '시장 값': { kind: '', help: '그날 모든 종목이 같은 값이라 종목끼리 견주는 시험을 할 수 없어요' },
  '제안': { kind: 'me', help: 'AI가 낸 가설이에요. 받아들여야 시험해요' }, '기각': { kind: '', help: '쓰지 않기로 했어요' },
}
export const MarkTag = ({ mark }: { mark: Mark }) => <span className={`tag ${MARK[mark].kind}`} data-tip={MARK[mark].help}>{mark}</span>
const live = (c: Cell | Brief | undefined) => !!c && (c.mark === '확인' || c.mark === '흔들림') && !c.covered

export function FactorsPage({ id }: { id: string | null }) {
  return id ? <One key={id} id={id} /> : <Overview />
}

// ───────────── 첫 화면 ─────────────
function Overview() {
  const { data: d, error } = usePoll<Factors>('/api/factors', 300)
  if (!d) return <p className="empty" role={error ? 'alert' : undefined}>{error ?? '불러오는 중이에요.'}</p>
  if (!d.run) return <section className="card"><p className="empty">아직 시험한 적이 없어요. 2년 넘는 시세와 분석엔진 자료가 모이면 stockdash factors가 매달 시험하고 매일 점검해요.</p></section>
  const r = d.run, n = (k: string) => d.counts[k] ?? 0
  return <>
    {error && <p className="warnbar" role="alert">{error}. 아래는 마지막으로 받은 자료예요.</p>}
    <section className="card"><div className="kpi">
      <Kpi label="확인된 요소" value={`${n('확인')}개`}><Tag>{n('약해짐') ? `힘이 약해진 것 ${n('약해짐')}개` : '약해진 것 없음'}</Tag></Kpi>
      <Kpi label="새로 찾아 지켜보는 것" value={`${n('관찰')}개`}><Tag>60거래일 더 봐요</Tag></Kpi>
      <Kpi label={`${mdk(r.as_of)} 시험`} value={`${r.tested.toLocaleString('ko-KR')}개`}><Tag>기준을 넘은 것 {r.passed}개</Tag></Kpi>
      <Kpi label="마지막 점검" value={d.watch_day ? mdk(d.watch_day) : '아직'}><Tag>거래일마다 22:20</Tag></Kpi>
    </div>
      <p className="note">기준을 넘은 것 10개 가운데 1개쯤은 우연일 수 있어요. 그래서 새로 찾은 것은 그 뒤에 쌓인 자료로 한 번 더 확인해요. 확인된 것도 함께 움직인다는 뜻이지, 원인이라는 뜻은 아니에요.</p>
      {d.note && <p className="said"><Tag kind="me">AI 요약</Tag> {d.note.body}</p>}
    </section>
    <div className="g2"><Changes d={d} />{d.proposals.length > 0 && <Proposals d={d} />}</div>
    <Heat d={d} />
    <Scenario d={d} />
    <Info d={d} />
    <div className="g2"><Events d={d} /><Deep d={d} /></div>
  </>
}

function Changes({ d }: { d: Factors }) {
  const [all, setAll] = useState(false), list = all ? d.changes : d.changes.slice(0, 4)
  return <Card title="바뀐 것" sub="최근 두 달">
    {list.length ? <ul className="moved">{list.map((c, i) => <li key={i}><a href={factorLink(c.id)}>{c.name}</a>
      <span><MarkTag mark={c.was} /><i aria-label="에서">→</i><MarkTag mark={c.now} /></span><small>{md(c.as_of)} {c.reason}</small></li>)}</ul> : <p className="empty">바뀐 것이 없어요.</p>}
    {d.changes.length > 4 && <button className="lk" onClick={() => setAll(!all)}>{all ? '접기' : `${d.changes.length - 4}개 더 보기`}</button>}
  </Card>
}

function Proposals({ d }: { d: Factors }) {
  return <Card title="정할 가설" sub="받아들인 것만 시험해요" right={<Basis kind="ai" />}>
    <ul className="moved">{d.proposals.map(p => <li key={p.id}><b>{p.name}</b>{p.sign !== null && <span>예상 방향: {p.sign > 0 ? '같은 쪽' : '반대쪽'}</span>}
      <p>{p.why}</p>{p.other && <p className="note">다른 설명: {p.other}</p>}<code>stockdash factors approve {p.id.includes(' ') ? `'${p.id}'` : p.id}</code></li>)}</ul>
    <p className="note">쓰지 않으려면 approve 대신 reject와 --why를 적어요. 화면에서는 아무것도 바꿀 수 없어요.</p>
  </Card>
}

function Heat({ d }: { d: Factors }) {
  const at = new Map(d.cells.map(c => [`${c.d}|${c.t}`, c])), size = (x: FactorDriver) => amount(x, x.step)
  const shown = (c: Cell) => c.passed && !c.covered && c.mark !== '근거 부족'
  const high = Math.max(0.001, ...d.cells.filter(shown).map(c => Math.abs(c.b * size(d.drivers.find(x => x.id === c.d)!))))
  const strong = d.targets.filter(t => t.name === '코스피' || d.cells.some(c => c.t === t.name && (shown(c) || c.covered && c.passed))), none = d.targets.filter(t => !strong.includes(t))
  return <Card title="시장 요소와 업종" sub="요소가 오른 날 업종이 시장보다 더 움직인 폭">
    <div className="lg"><span><i className="box" style={{ background: tint(high, high) }} />더 오름</span><span><i className="box" style={{ background: tint(-high, high) }} />더 내림</span><span><b>·</b>근거 부족</span><span>칸을 누르면 자세히 나와요</span></div>
    <div className="scroll"><table className="heat"><thead><tr><th>업종</th>{d.drivers.map(x => <th key={x.id}>{x.name}<small>{step(x)}</small></th>)}</tr></thead>
      <tbody>{strong.map(t => <tr key={t.name}><th>{t.name}</th>{d.drivers.map(x => {
        const c = at.get(`${x.id}|${t.name}`)
        if (!c) return <td key={x.id} />
        const v = c.b * size(x), on = shown(c)
        const tip = `${x.name} ${step(x)} → ${t.name}\n${pct(v)} (오차 ±${(196 * c.se * size(x)).toFixed(2)}%p)\n${on ? c.mark : c.passed && c.covered ? `${c.covered}${josa(c.covered, '과', '와')} 겹쳐서 따로 세지 않아요` : '근거 부족'}`
        return <td key={x.id} className={c.mark === '새로 찾음' && on ? 'new' : undefined} style={on && c.mark !== '약해짐' ? { background: tint(v, high) } : undefined}>
          <a href={factorLink(c.id)} data-tip={tip} aria-label={tip}>{on ? pct(v, 1) : c.passed && c.covered ? <small>겹침</small> : '·'}</a></td>
      })}</tr>)}</tbody></table></div>
    <p className="note">코스피 줄은 코스피 자체가 움직인 폭이에요. 점선 칸은 새로 찾아 지켜보는 관계예요. '겹침'은 더 센 요소와 함께 움직여서 따로 세지 않은 것이에요.{none.length > 0 && ` ${none.map(t => t.name).join(', ')}${josa(none[none.length - 1]!.name, '은', '는')} 기준을 넘은 요소가 없어요.`}</p>
  </Card>
}
const tint = (v: number, high: number) => `rgba(${v > 0 ? '201,42,52' : '21,97,201'},${(0.1 + 0.32 * Math.min(1, Math.abs(v) / high)).toFixed(3)})`

/** 확인된 관계만으로 답하는 '만약에'. 요소 하나가 하루에 그만큼 움직였을 때 */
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
      tip: own && m ? `업종 몫 ${pct(a * move)}, 시장을 거친 몫 ${pct(m * move)}` : own ? '업종만의 몫이에요' : '시장을 거친 몫이에요' }]
  }).sort((p, q) => Math.abs(q.b) - Math.abs(p.b))
  const change = (id: string) => { const n = d.drivers.find(v => v.id === id)!; setPick(id); setText(String(n.diff ? n.step : +(n.step * 100).toFixed(2))) }
  return <Card title="이만큼 움직이면" sub="확인된 관계만으로 계산해요" right={<Basis kind="est" />}>
    <div className="ask">
      <label>요소<select value={pick} onChange={e => change(e.target.value)}>{order.map(v => <option key={v.id} value={v.id}>{v.name}{count(v.id) ? '' : ' (확인된 관계 없음)'}</option>)}</select></label>
      <label>하루 변화<input type="number" inputMode="decimal" step={x.diff ? 0.05 : 0.5} value={text} onChange={e => setText(e.target.value)} />{x.diff ? '%p' : '%'}</label>
    </div>
    {!good ? <p className="empty">0이 아닌 숫자를 적어 주세요. {x.diff ? '5%p' : '50%'}까지 볼 수 있어요.</p> : rows.length ? <>
      {x.max !== undefined && Math.abs(move) > x.max && <p className="warnbar">자료에서 하루에 이만큼 움직인 적이 없어요. 가장 컸던 날은 {x.diff ? `${x.max.toFixed(2)}%p` : `${((Math.exp(x.max) - 1) * 100).toFixed(1)}%`}예요. 그 밖의 값은 맞는다고 볼 근거가 없어요.</p>}
      <DotKey /><Dots rows={rows} format={v => pct(v, 1)} label={`${x.name} ${raw}${x.diff ? '%p' : '%'}일 때 업종의 움직임`} />
      <p className="note">그날 함께 움직인 평균이에요. 앞으로의 예측이 아니고, 다른 요소는 그대로라고 봐요.{!market && ' 코스피와의 관계는 확인되지 않아서 업종만의 몫만 셌어요.'}</p>
    </> : <p className="empty">{josa(x.name, `${x.name}과`, `${x.name}와`)} 이어진 관계 가운데 확인된 것이 없어요. 모른다는 뜻이지, 영향이 없다는 뜻은 아니에요.</p>}
  </Card>
}

const Ic = ({ c }: { c: Brief | undefined }) => <td className="wide">{c ? <a className={c.passed ? 'sure' : 'faint'} href={factorLink(c.id)}>{ic(c.b)}</a> : '−'}</td>

function Info({ d }: { d: Factors }) {
  const [all, setAll] = useState(false), firm = d.info.filter(x => x.h['5'] && x.h['5'].mark !== '근거 부족'), rest = d.info.length - firm.length
  return <Card title="종목 정보" sub="정보의 순위와 뒤 수익의 순위가 얼마나 같은지 (IC)">
    <div className="scroll"><table className="list"><thead><tr><th>정보</th><th>모델이 기대는 비중</th><th className="wide">1일</th><th>5일</th><th className="wide">20일</th><th className="wide">60일</th><th>상태</th></tr></thead>
      <tbody>{(all ? d.info : firm).map(x => {
        const five = x.h['5']
        return <tr key={x.driver}><th><span data-tip={x.how} tabIndex={0}>{x.name}</span></th><td>{x.share === null ? <span className="sub">{x.used ? '−' : '안 씀'}</span> : `${Math.round(x.share * 100)}%`}</td>
          <Ic c={x.h['1']} /><td>{five ? <a className={five.passed ? 'sure' : 'faint'} href={factorLink(five.id)}>{ic(five.b)}</a> : '−'}</td><Ic c={x.h['20']} /><Ic c={x.h['60']} />
          <td>{five && <MarkTag mark={five.mark} />}</td></tr>
      })}</tbody></table></div>
    {!firm.length && <p className="empty">5거래일 뒤 수익과의 관계가 확인된 정보가 아직 없어요.</p>}
    {rest > 0 && <button className="lk" onClick={() => setAll(!all)}>{all ? '확인된 것만 보기' : `근거가 부족한 ${rest}개도 보기`}</button>}
    <p className="note">굵은 값은 기준을 넘은 것이에요. 0보다 크면 값이 큰 종목이 뒤에 더 올랐고, 작으면 덜 올랐어요. 모델은 5거래일 수익을 맞히므로 상태는 5일을 기준으로 붙여요.{d.run!.missing.length > 0 && ` 자료가 모자라 시험하지 못한 것: ${d.run!.missing.join(', ')}.`}</p>
  </Card>
}

function Events({ d }: { d: Factors }) {
  const cell = (c: Brief | undefined) => c ? <a className={c.passed ? 'sure' : 'faint'} href={factorLink(c.id)} data-tip={`오차 ±${(196 * c.se).toFixed(2)}%p\n${c.mark}`}>{pct(c.b, 1)}</a> : '−'
  return <Card title="공시" sub="시장보다 더 움직인 평균">
    {d.events.length ? <div className="scroll"><table className="list"><thead><tr><th>공시</th><th className="wide">건수</th><th>당일과 다음 날</th><th>그 뒤 5일</th><th>그 뒤 20일</th></tr></thead>
      <tbody>{d.events.map(e => <tr key={e.name}><th>{e.name}</th><td className="wide">{e.n.toLocaleString('ko-KR')}</td><td>{cell(e.h['0'])}</td><td>{cell(e.h['5'])}</td><td>{cell(e.h['20'])}</td></tr>)}</tbody></table></div>
      : <p className="empty">60건 넘게 모인 공시가 아직 없어요.</p>}
    <p className="note">굵은 값은 기준을 넘은 것이에요. 얼마짜리 계약이나 증자인지는 아직 나눠 보지 않아요.</p>
  </Card>
}

function Deep({ d }: { d: Factors }) {
  const drops = d.info.filter(x => x.drop && x.drop.b > 2 * x.drop.se).sort((a, b) => b.drop!.b - a.drop!.b).slice(0, 6)
  return <Card title="하나씩 빼 보기" sub="그 정보가 없으면 예측력이 얼마나 주는지">
    {d.ablation && drops.length ? <><DotKey /><Dots rows={drops.map(x => ({ name: x.name, b: x.drop!.b, se: x.drop!.se }))} format={ic} label="정보를 뺐을 때 줄어드는 IC" />
      <p className="note">정보를 모두 쓰면 IC가 {ic(d.ablation.ic)}예요. 빠른 계산용 회귀 모델로 잰 값이라, 실제 예측 모델에서의 몫과는 달라요.</p></> : <p className="empty">빼도 예측력이 줄지 않아요. 정보끼리 겹치는 부분이 많다는 뜻이에요.</p>}
    {d.pairs.length > 0 && <><h3>둘을 함께 볼 때 힘이 더해지는 정보</h3><ul className="moved">{d.pairs.map(p => <li key={p.id}><a href={factorLink(p.id)}>{p.name}</a><span><MarkTag mark={p.mark} /></span></li>)}</ul></>}
    {d.special.length > 0 && <><h3>시장 상황을 붙인 가설</h3><ul className="moved">{d.special.map(p => <li key={p.id}><a href={factorLink(p.id)}>{p.name}</a><span><MarkTag mark={p.mark} /></span></li>)}</ul></>}
    {d.natural.length > 0 && <><h3>제도가 갑자기 바뀐 날</h3>{d.natural.map(n => <p className="note" key={n.id}><b>{n.name} ({n.on.replaceAll('-', '.')})</b> 공매도가 많던 종목이 그 뒤 20거래일에 {pct(n.b, 1)}p 다르게 움직였어요. {n.p < 0.05 ? '다른 날에는 보기 드문 차이예요.' : '다른 날에도 흔한 차이라 제도 때문이라고 할 수 없어요.'}</p>)}</>}
  </Card>
}

// ───────────── 하나 자세히 ─────────────
function One({ id }: { id: string }) {
  const { data: d, error } = usePoll<Factor>(`/api/factors/one?id=${encodeURIComponent(id)}`, 300)
  const back = <div className="pick"><a href="#/factors">← 영향 요소 모두 보기</a></div>
  if (!d) return <>{back}<p className="empty" role={error ? 'alert' : undefined}>{error ?? '불러오는 중이에요.'}</p></>
  const sens = d.kind === 'SENS', event = d.kind === 'EVENT', size = sens ? amount(d, d.step!) : 1, show = sens || event ? pct : ic, f = (v: number) => show(v * size)
  const x = d.detail, line = (name: string, e: { b: number; se: number; n: number }): Line => ({ name, b: e.b * size, se: e.se * size, tip: `${e.n.toLocaleString('ko-KR')}${event ? '건' : '일'}` })
  const years = (x.years ?? []).map(y => line(`${y.y}년`, y)), on = (x.regimes ?? []).map(r => line(REGIME[r.id] ?? r.id, r))
  return <>
    {back}
    {error && <p className="warnbar" role="alert">{error}. 아래는 마지막으로 받은 자료예요.</p>}
    <section className="card">
      <div className="head"><div><h2>{d.name}</h2><span className="bar" /><span className="sub">{d.kind_name}</span></div><MarkTag mark={d.mark} /></div>
      <div className="kpi">
        <Kpi label={sens ? `${d.driver_name} ${step({ step: d.step!, diff: d.diff! })}일 때` : event ? '평균 움직임' : '순위가 같은 정도 (IC)'} value={f(d.b)}><Tag>오차 ±{f(1.96 * d.se).replace(/^[+−]/, '')}{sens || event ? 'p' : ''}</Tag></Kpi>
        <Kpi label="믿을 만한 정도" value={d.grade ?? '없음'}><Tag>{d.grade ? GRADE[d.grade] : '기준 미달'}</Tag></Kpi>
        <Kpi label="재는 데 쓰지 않은 최근 250일" value={d.later === null ? '−' : f(d.later)}><Tag>그 전 {f(d.fit)}</Tag></Kpi>
        <Kpi label="매일 점검" value={d.score === null ? '아직' : d.score.toFixed(2)}><Tag>1을 넘으면 약해짐</Tag></Kpi>
      </div>
      <p className="note">{d.reason || d.status_help}. {d.n.toLocaleString('ko-KR')}{event ? '건' : '거래일'}의 자료로 쟀어요.{d.covered && ` ${d.covered}${josa(d.covered, '과', '와')} 겹쳐요.`}{d.how && ` 계산식: ${d.how}`}</p>
    </section>
    <div className="g2">
      <Card title="물음과 답" sub={d.answers.length > 1 ? undefined : '기준을 넘으면 열다섯 가지를 모두 적어요'}>
        <dl className="qa">{d.answers.map(a => <div key={a.q}><dt>{a.q}</dt><dd><i className={a.good === null ? 'none' : a.good ? 'dot' : 'dot no'} role="img" aria-label={a.good === null ? '' : a.good ? '좋은 근거' : '모자란 근거'} />{a.a}</dd></div>)}</dl>
      </Card>
      <div className="stack">
        <Card title="원인에 얼마나 가까운지" sub="아래로 갈수록 강한 증거예요">
          <ol className="steps">{d.checks.map(c => <li key={c.name}><i className={c.ok ? 'dot' : 'dot no'} />{c.name}<b>{c.ok === null ? '시험 안 함' : c.ok ? '통과' : '모자람'}</b></li>)}</ol>
          <p className="note">모두 통과해도 원인일 가능성이 커질 뿐이에요. 이 자료로 원인을 확정할 수는 없어요.</p>
        </Card>
        {(d.why || d.other) && <Card title="왜 그럴까" sub={d.by_ai ? '자료로 확인한 것이 아니에요' : '시험하기 전에 적어 둔 길이에요'} right={d.by_ai && <Basis kind="ai" />}>
          {d.why && <p className="say">{d.channel && <Tag>{d.channel}</Tag>} {d.why}</p>}{d.other && <p className="say"><Tag kind="b">다른 설명</Tag> {d.other}</p>}</Card>}
        {d.path.length > 1 && <Card title="매일 점검" sub="힘이 사라졌다는 증거가 쌓인 정도"><Watch path={d.path} /></Card>}
      </div>
    </div>
    <div className="g2">
      {x.bins && x.bins.every(Boolean) && <Card title="값의 크기와 뒤 수익" sub={`종목을 열 묶음으로 나눈 ${d.h}거래일 수익`}><Tens rows={x.bins} format={v => pct(v, 1)} /></Card>}
      {x.path && x.path.length > 1 && <Card title="공시 앞뒤 20거래일" sub="시장보다 더 움직인 폭을 더한 값"><Around rows={x.path} format={v => pct(v, 1)} /></Card>}
      {sens && x.lags && x.lags.length > 1 && <Lines title="며칠에 걸쳐 나타나는지" sub="그날부터 더한 폭" rows={x.lags.map(l => line(l.h ? `${l.h}일 뒤까지` : '같은 날', l))} f={show} />}
      {years.length > 0 && <Lines title="해마다" sub="방향이 되풀이되는지" rows={years} f={show} />}
      {on.length > 0 && <Lines title="시장 상황마다" sub="언제 크고 언제 작은지" rows={on} f={show} />}
      {d.stocks.length > 0 && <Lines title="회사마다" sub={(x.stocks?.n ?? 0) > 10 ? '가장 큰 다섯과 가장 작은 다섯' : '업종 평균 쪽으로 당긴 값'} rows={d.stocks.map(s => ({ name: s.name, b: s.b * size, se: s.se * size }))} f={show} />}
      {x.groups && x.groups.length > 1 && <Lines title="업종마다" sub="업종 안에서만 다시 잰 값" rows={x.groups.map(g => line(g.g, g))} f={show} />}
    </div>
    <section className="card"><Table title="지난 시험 결과" head={['시험한 날', '크기', '최근 250일', '기준', '등급']} rows={d.history.slice().reverse().map(h => [h.as_of, f(h.b), h.later === null ? '−' : f(h.later), h.passed ? '통과' : '모자람', h.grade ?? '−'])} /></section>
  </>
}
const GRADE: Record<string, string> = { A: '여러 방법으로 같은 결과', B: '기준은 넘었지만 약한 곳이 있음', C: '방향만 맞고 기준에 모자람' }
const REGIME: Record<string, string> = { UP: '오르는 장', SIDE: '횡보하는 장', DOWN: '내리는 장', VOL_HI: '변동이 큰 때', VOL_LO: '잔잔한 때', RATE_UP: '미국 금리 상승기', RATE_DN: '미국 금리 하락기', KRW_WEAK: '원화 약세기', KRW_STRONG: '원화 강세기' }

function Lines({ title, sub, rows, f }: { title: ReactNode; sub: string; rows: Line[]; f: (v: number) => string }) {
  return <Card title={title} sub={sub}><Dots rows={rows} format={f} label={String(title)} /></Card>
}
