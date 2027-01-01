import { useEffect, useRef, useState, type ReactNode } from 'react'
import { get, usePoll, type SimAsk, type SimCell, type SimCheck, type SimClaim, type SimCrash, type SimDetail, type SimPage, type SimPlan, type SimSymbol } from './api'
import { LineChart, ME, REF } from './charts'
import { eok, hm, md, pct, pp, tone, won } from './format'
import { ic } from './Model'
import { CalibrationChart, SpreadChart } from './modelCharts'
import { Basis, Card, Fail, Help, Icon, Kpi, Result, Seg, Table, Tag, Wait } from './ui'

const full = (d: string) => `${d.slice(0, 4)}.${+d.slice(5, 7)}.${+d.slice(8, 10)}`
const p1 = (v: number | null | undefined) => v == null ? '−' : `${(v * 100).toFixed(1)}%`
const some = (v: number | null | undefined, show: (v: number) => string) => v == null ? '−' : show(v)
const Change = ({ v, digits = 1, show = pct }: { v: number | null | undefined; digits?: number; show?: (v: number, digits: number) => string }) => v == null ? <>−</> : <span className={tone(v)}>{show(v, digits)}</span>
const STATUS = { WAIT: '대기', RUNNING: '실행 중', DONE: '완료', FAILED: '실패', CANCELED: '취소' } as const
const ASK = { START: '실행', CONFIRM: '확인', CANCEL: '중단', EXPLAIN: 'AI 분석', IDEA: '가설 결정', RETEST: '가설 재시험' } as const
const TABS = [['', '전체 성과'], ['models', '모델별'], ['phases', '시장 상황별'], ['groups', '산업별'], ['symbols', '종목별'], ['surge', '급등 탐지'], ['trades', '매매 전략별'], ['failures', '실패 사례'], ['inputs', '변수 기여도']] as const
const IC = '같은 날 종목들의 예측 순위와 실제 수익률 순위가 닮은 정도. 0이면 무작위, 0.03 이상이면 쓸 만한 편'
const TOP = '날마다 예측 상위 10% 종목 가운데 비용을 빼고도 이익이 난 비율'
const Q = '여러 모델과 기간, 앞서 한 실험의 수까지 감안한 우연 확률. 0.05 미만이면 신호 후보'
const MODE = { explore: '탐색 실험', verify: '검증 실험' } as const
const send = <T,>(path: string, body: unknown) => get<T>(`/api/sim/${path}`, AbortSignal.timeout(20_000), { method: 'POST', body })
const Verdict = ({ v }: { v: string | null | undefined }) => v == null || v === '비교 기준' ? <span className="faint">비교 기준</span> : <Tag kind={v === '후보' ? 'ok' : v === '반대 방향' ? 'warn' : ''}>{v === '후보' ? '신호 후보' : v}</Tag>

export function LabPage({ run, view }: { run: number | null; view: string }) {
  const [busy, setBusy] = useState(false), got = usePoll<SimPage>('/api/sim', busy ? 5 : 30), d = got.data
  const moving = !!d && (d.runs.some(r => r.status === 'RUNNING' || r.status === 'WAIT') || d.asks.some(a => !a.done_at))
  if (moving !== busy) setBusy(moving)
  if (!d) return <Wait got={got} what="시뮬레이션 자료" />
  return <><Fail got={got} what="시뮬레이션 자료" />
    {run !== null ? <Report key={run} id={run} view={view} /> : view === 'new' || (!d.runs.length && !d.asks.length) ? <Setup d={d} reload={got.retry} /> : <Runs d={d} reload={got.retry} />}</>
}

/** 실험 이력. 끝난 실험은 이름을 눌러 결과로 간다 */
function Runs({ d, reload }: { d: SimPage; reload: () => void }) {
  const [failed, setFailed] = useState<string | null>(null)
  const ask = async (kind: 'CANCEL' | 'CONFIRM', id: number) => { try { await send('asks', { kind, body: { run: id } }); setFailed(null); reload() } catch (e) { setFailed((e as Error).message) } }
  const now = d.runs.find(r => r.status === 'RUNNING'), asks = d.asks.filter(a => !a.done_at || a.ok === false)
  const name = (id: string) => d.options.models.find(m => m.id === id)?.name ?? id
  return <>
    {now && <Card title={`${now.id}번 ${now.name}`} sub={now.cancel ? '중단 요청됨' : '실행 중'} right={!now.cancel && <button className="lk stop" onClick={() => void ask('CANCEL', now.id)}>실험 중단</button>} className="bare">
      <div className="trk" role="progressbar" aria-valuenow={now.done} aria-valuemax={now.total || 1} aria-label="실험 진행"><i style={{ width: `${now.total ? now.done / now.total * 100 : 0}%`, background: ME }} /></div>
      <p className="note">{now.step ?? '자료 읽기'}{now.total > 0 && ` · ${now.done}/${now.total}단계`}</p></Card>}
    <Card title="실험 이력" sub={`연구 실험 ${d.runs.filter(r => r.kind === 'RESEARCH' && r.status === 'DONE').length}개 완료`} right={<a className="lk main link" href="#/lab/new">새 실험</a>} className={now ? '' : 'bare'}>
      {!d.on && (asks.some(a => !a.done_at) || d.runs.some(r => r.status === 'WAIT')) && <p className="warnbar"><b>실험 프로그램 꺼짐</b> 요청은 저장됨 · <code>stockdash sim</code> 실행 시 시작</p>}
      {failed && <p className="warnbar" role="alert">{failed}</p>}
      {asks.map(a => <p key={a.id} className={a.done_at ? 'warnbar' : 'note'}>{a.done_at ? <><b>요청 거절</b> {a.result}</> : `요청 접수 · ${a.name ?? `${a.run}번 실험 ${ASK[a.kind]}`}`}</p>)}
      {d.runs.length > 0 ? <div className="scroll"><table className="list"><thead><tr><th>실험</th><th className="w1">요청일</th><th>예측 시점</th><th className="w1">예측 결과</th><th data-tip={Q}>신호 후보</th><th className="w1" data-tip="신호 후보를 이 실험이 보지 못한 새 자료로 한 번 확인">새 자료 확인</th><th>상태</th></tr></thead>
        <tbody>{d.runs.map(r => { const s = r.summary, done = d.runs.find(x => x.base_id === r.id && x.kind === 'CONFIRM' && x.status !== 'FAILED' && x.status !== 'CANCELED'); return <tr key={r.id}>
          <th>{s ? <a href={`#/lab/${r.id}`}>{r.name}</a> : r.name} <small>{r.id}번{r.kind === 'RESEARCH' && s?.mode !== undefined && ` · ${MODE[s.mode]}`}</small></th><td className="w1">{md(r.asked_at)} {hm(r.asked_at)}</td><td>{s ? `${s.points}회` : '−'}</td><td className="w1">{s ? `${won(s.predictions)}건` : '−'}</td>
          <td>{!s ? '−' : r.kind !== 'RESEARCH' ? <span className="faint">−</span> : s.claim ? <span data-tip={`가장 뚜렷한 것: ${name(s.claim.model)}, ${s.claim.h}거래일`} tabIndex={0}>{s.candidates}/{s.tested}</span> : `0/${s.tested}`}</td>
          <td className="w1">{r.kind === 'CONFIRM' ? (s?.confirm ? <Result ok={s.confirm.ok} words={['확인', '확인 실패', '']} /> : '−') : r.kind === 'RETEST' ? (s?.retest ? `가설 ${s.retest.filter(x => x.status === '확인').length}/${s.retest.length} 확인` : '−') : done ? <span className="faint">{done.id}번 실험</span> : r.kind === 'RESEARCH' && s?.claim && s.mode !== 'verify' ? <span className="faint" data-tip="탐색 실험의 신호 후보는 참고용. 검증 실험으로 다시 나와야 확인 가능" tabIndex={0}>검증 실험 필요</span> : r.fresh !== null && r.need !== null ? r.fresh >= r.need ? <button className="lk mini" onClick={() => void ask('CONFIRM', r.id)}>새 자료로 확인</button> : <span className="faint">{r.fresh}/{r.need}거래일</span> : '−'}</td>
          <td>{r.status === 'WAIT' ? <>{STATUS.WAIT}<button className="lk mini" onClick={() => void ask('CANCEL', r.id)}>취소</button></> : <span className={r.status === 'DONE' ? '' : 'faint'} data-tip={r.error ?? undefined} tabIndex={r.error ? 0 : undefined}>{STATUS[r.status]}</span>}</td></tr> })}</tbody></table></div>
        : <p className="empty">완료한 실험 없음</p>}
    </Card>
    <Rules />
  </>
}

const NUMBERS = ['stocks', 'rounds', 'step', 'train_years', 'retrain', 'resamples', 'capital', 'paths'] as const
const UNIT: { [k in typeof NUMBERS[number]]: string } = { stocks: '종목', rounds: '회', step: '거래일', train_years: '년', retrain: '거래일', resamples: '회', capital: '원', paths: '회' }

/** 실험 설정. 값이 바뀌면 실제 자료로 할 수 있는 횟수와 예측 결과의 수를 다시 센다 */
function Setup({ d, reload }: { d: SimPage; reload: () => void }) {
  const [preset, setPreset] = useState('모델 비교'), [plan, setPlan] = useState<SimPlan>(d.presets['모델 비교']!)
  const [got, setGot] = useState<{ data: SimCheck | null; error: string | null }>({ data: null, error: null }), [busy, setBusy] = useState(false), turn = useRef(0)
  const text = JSON.stringify(plan), change = (next: Partial<SimPlan>) => setPlan({ ...plan, ...next })
  useEffect(() => {
    if (d.refuse) return
    const mine = ++turn.current, timer = window.setTimeout(async () => {
      const next = await send<SimCheck>('check', JSON.parse(text)).then(data => ({ data, error: null }), (e: Error) => ({ data: null, error: e.message }))
      if (mine === turn.current) setGot(next)
    }, 350)
    return () => window.clearTimeout(timer)
  }, [text, d.refuse])
  if (d.refuse) return <Card title="새 실험" className="bare"><p className="empty">{d.refuse}</p><p className="note">공식 검증보다 먼저 같은 기간의 성적을 보면 그 검증을 믿을 수 없게 됨 · 등록만 하면 결과가 나오기 전에도 실행 가능</p></Card>
  const o = d.options, c = got.data
  const start = async () => { setBusy(true); try { await send('asks', { kind: 'START', body: plan }); reload(); location.hash = '#/lab' } catch (e) { setGot({ data: c, error: (e as Error).message }) } finally { setBusy(false) } }
  const number = (k: typeof NUMBERS[number]) => <label className="val"><input type="number" aria-label={o.names[k]} min={o.limits[k]![0]} max={o.limits[k]![1]} step={k === 'capital' ? 1_000_000 : 1} value={plan[k] || (k === 'paths' || k === 'resamples' ? plan[k] : '')} onChange={e => change({ [k]: Number(e.target.value) })} />{UNIT[k]}</label>
  const list = <T,>(all: T[], on: T[], v: T, yes: boolean) => all.filter(x => x === v ? yes : on.includes(x))
  const line = (name: string, child: ReactNode) => <><b>{name}</b><div>{child}</div></>
  return <div className="pair">
    <Card title="새 실험" sub={d.data && `자료 ${full(d.data.from)}~${full(d.data.to)}`} className="bare" right={d.runs.length > 0 && <a className="more" href="#/lab">실험 이력</a>}>
      <div className="tools"><Seg label="실험 종류" items={Object.keys(d.presets).map(k => [k, k] as const)} value={preset} pick={k => { setPreset(k); setPlan(d.presets[k]!) }} /></div>
      <div className="set">
        {line('실험 구분', <><Seg label="실험 구분" items={Object.entries(o.modes) as ['explore' | 'verify', string][]} value={plan.mode ?? 'explore'} pick={mode => change(mode === 'verify' ? { mode, stocks: Math.max(plan.stocks, o.verify), rounds: Math.max(plan.rounds, o.verify) } : { mode })} />
          <p className="note">{plan.mode === 'verify' ? `${o.verify}종목, ${o.verify}회 이상. 하나라도 모자라면 결과 없이 중단` : '자료가 모자라면 가능한 만큼 실행. 결과는 참고용이며 새 자료 확인 불가'}</p></>)}
        {line('시장', <Seg label="시장" items={Object.entries(o.markets) as [SimPlan['market'], string][]} value={plan.market} pick={market => change({ market })} />)}
        {line('종목 선정', <Seg label="종목 선정" items={Object.entries(o.picks) as [SimPlan['pick'], string][]} value={plan.pick} pick={pick => change({ pick })} />)}
        {plan.pick === 'strata' && line('회차별 종목 수', number('stocks'))}
        {line('예측 시점', number('rounds'))}{line('시점 이동 간격', number('step'))}{line('최초 학습 기간', number('train_years'))}{line('재학습 간격', number('retrain'))}
        {line('예측 기간', <div className="checks">{o.horizons.map(h => <label key={h} className="check"><input type="checkbox" checked={plan.horizons.includes(h)} onChange={e => change({ horizons: list(o.horizons, plan.horizons, h, e.target.checked) })} />{h}거래일</label>)}</div>)}
        {line('예측 모델', <><div className="checks">{o.models.map(m => { const fixed = m.id === 'M0' || m.id === 'M1'; return <label key={m.id} className={`check${m.ok && !fixed ? '' : ' off'}`}><input type="checkbox" disabled={!m.ok || fixed} checked={fixed || plan.models.includes(m.id)} onChange={e => change({ models: list(o.models.map(x => x.id), plan.models, m.id, e.target.checked) })} />{m.name}{!m.ok && ' (미설치)'}</label> })}</div>
          {o.models.some(m => !m.ok) && <p className="note">미설치 모델은 <code>pip install -e ".[sim]"</code> 후 사용 가능</p>}</>)}
        {line('추가 분석', <div className="checks">{([['returns', '수익률 예측'], ['surge', '급등·급락'], ['ablation', '변수 제거'], ['trading', '매매 전략']] as const).map(([k, name]) => <label key={k} className="check"><input type="checkbox" checked={plan[k]} onChange={e => change({ [k]: e.target.checked, ...(k === 'trading' ? { paths: e.target.checked ? 10_000 : 0 } : {}) })} />{name}</label>)}</div>)}
        {line('종목 재추출', number('resamples'))}
        {plan.trading && <>{line('가상 투자금', number('capital'))}{line('체결 오차', <Seg label="체결 오차" items={[[1, '기본'], [2, '2배'], [3, '3배']] as const} value={plan.slip as 1 | 2 | 3} pick={slip => change({ slip })} />)}{line('몬테카를로', number('paths'))}</>}
      </div>
    </Card>
    <aside className="est" aria-label="예상 규모">
      {got.error && <p className="warnbar" role="alert">{got.error}</p>}
      {c ? <><div><div className="note">예상 예측 결과</div><div className="v">{won(c.results)}건</div><div className="note">{c.points}회 × {won(c.per_day)}종목 × {c.plan.models.length}모델 × {c.plan.horizons.length}기간</div></div>
        <div>{([['예측 시점', `${c.points}/${c.wanted}회`], ['회차별 종목', plan.pick === 'strata' ? `${won(c.low)}/${won(plan.stocks)}종목` : `${won(c.low)}종목 이상`], ['겹치지 않는 기간', `${c.apart}개`], ['시점 범위', `${full(c.first)}~${full(c.last)}`], ['모델 학습', `${won(c.fits)}번`]] as const).map(([k, v]) => <div key={k} className="row"><span>{k}</span><b>{v}</b></div>)}</div>
        <ul>{c.notes.map(n => <li key={n}>{n}</li>)}<li>같은 날의 종목과 겹치는 기간은 독립된 실험이 아니므로 판정은 시간 묶음 수로 계산</li><li>실행 후 {full(c.seen_to)}까지는 이미 본 기간. 최종 확인은 그 뒤의 새 자료로만 가능</li></ul>
        {c.refuse && <p className="warnbar">{c.refuse}</p>}
        {!d.on && <p className="note">실험 프로그램 꺼짐 · 요청만 저장되며 <code>stockdash sim</code> 실행 시 시작</p>}</> : !got.error && <p className="note" role="status">계산 중</p>}
      <button className="lk main" disabled={busy || !c || !!c.refuse || !!got.error} onClick={() => void start()}>{busy ? '요청 중' : '시뮬레이션 실행'}</button>
    </aside>
  </div>
}

function Report({ id, view }: { id: number; view: string }) {
  const [busy, setBusy] = useState(false), got = usePoll<SimDetail>(`/api/sim/runs/${id}`, busy ? 5 : 600), d = got.data, moving = !!d?.asks.some(a => !a.done_at)
  if (moving !== busy) setBusy(moving)
  if (!d) return <Wait got={got} what="실험 결과" />
  if (!d.summary) return <Card title={d.name} sub={STATUS[d.status]} right={<a className="more" href="#/lab">실험 이력</a>} className="bare"><p className="empty">{d.error ?? '완료 후 결과 표시'}</p></Card>
  const p = d.parts, tabs = TABS.filter(([k]) => (k !== 'surge' || p.surge) && (k !== 'trades' || p.trades)), at = tabs.some(t => t[0] === view) ? view : ''
  return <>
    <div className="pick"><div className="head"><div><h2>{d.name}</h2><span className="sub">{id}번 · {d.kind === 'RESEARCH' && d.summary.mode && `${MODE[d.summary.mode]} · `}예측 시점 {d.summary.points}회 · {full(d.summary.first)}~{full(d.summary.last)}</span></div><a className="more" href="#/lab">실험 이력</a></div>
    <Tabs id={id} tabs={tabs} at={at} /></div>
    {at === '' ? <Overall d={d} /> : at === 'models' ? <Models d={d} /> : at === 'phases' ? <Sliced key="p" d={d} rows={p.phases} what="시장 상황" first />
      : at === 'groups' ? <><Sliced key="g" d={d} rows={p.groups} what="업종" first /><Sliced key="t" d={d} rows={p.tiers} what="기업 규모" /></> : at === 'symbols' ? <Symbols d={d} /> : at === 'surge' ? <Surges d={d} /> : at === 'trades' ? <Trades d={d} />
      : at === 'failures' ? <Failures d={d} reload={got.retry} /> : <Inputs d={d} />}
  </>
}

const hs = (d: SimDetail) => d.plan.horizons.map(h => [h, `${h}거래일`] as const)

/** 휴대폰에서는 고른 탭이 줄 밖에 있을 수 있어 가운데로 옮긴다 */
function Tabs({ id, tabs, at }: { id: number; tabs: readonly (readonly [string, string])[]; at: string }) {
  const nav = useRef<HTMLElement>(null)
  useEffect(() => { const n = nav.current!, a = n.querySelector<HTMLElement>('[aria-current]'); if (a) n.scrollLeft = a.offsetLeft - n.offsetLeft - (n.clientWidth - a.clientWidth) / 2 }, [at])
  return <nav ref={nav} className="sibs" aria-label="실험 결과">{tabs.map(([k, name]) => <a key={k} href={`#/lab/${id}${k && `/${k}`}`} aria-current={k === at ? 'page' : undefined}>{name}</a>)}</nav>
}

function Overall({ d }: { d: SimDetail }) {
  const s = d.summary!, p = d.parts, main = p.models.filter(m => m.model === s.main), [h, setH] = useState(p.time.h), name = d.model_names[s.main]!, rows = p.calibration[h] ?? []
  return <>
    <section className="card bare"><div className="kpi">
      <Kpi label="예측 시점" value={`${s.points}회`}>{s.points < s.wanted ? `요청 ${s.wanted}회 중 자료로 가능한 횟수` : `모델 ${s.trained}회 재학습`}</Kpi>
      <Kpi label="예측 결과" value={`${won(s.predictions)}건`}>{won(s.symbols)}종목{s.gone > 0 && ` · 지금 거래되지 않는 ${s.gone}종목 포함`}</Kpi>
      <Kpi label="신호 후보" value={d.kind !== 'RESEARCH' ? '−' : `${s.candidates}/${s.tested}`}>모델 × 예측 기간 조합</Kpi>
      <Kpi label="앞서 한 실험" value={`${d.before - 1}회`}>많을수록 판정 기준 강화</Kpi>
    </div></section>
    <Claim d={d} />
    <Card title="예측 기간별 성과" sub={`${name} · 보는 모델은 성적과 무관하게 미리 고정`}>
      <div className="scroll"><table className="list"><thead><tr><th>예측 기간</th><th data-tip={IC}>순위 일치도</th><th data-tip={TOP}>상위 10% 이익 비율</th><th className="w1">전 종목</th><th data-tip="상위 10% 종목의 평균 수익률과 같은 날 전 종목 평균의 차이">전 종목 대비</th><th className="w1" data-tip="상위 10% 종목의 평균 수익률. 비용 0.43% 차감">비용 차감 수익률</th><th>판정</th></tr></thead>
        <tbody>{main.map(m => <tr key={m.h}><th>{m.h}거래일</th><td><b>{some(m.ic, ic)}</b> <small data-tip="t값. 절댓값 2 이상이면 우연으로 보기 어려움">({some(m.t, v => v.toFixed(1).replace('-', '−'))})</small></td><td>{p1(m.top)}</td><td className="w1">{p1(m.base)}</td><td><Change v={m.gain} digits={2} show={pp} /></td><td className="w1"><Change v={m.net} digits={2} /></td><td><Verdict v={m.verdict} /></td></tr>)}</tbody></table></div>
    </Card>
    <div className="g2">
      <Card title="시기별 순위 일치도" sub={`${p.time.h}거래일 예측`}>
        <LineChart days={p.time.from} series={[{ name: '무작위', color: REF, values: p.time.models.M0! }, { name: '이 모델', color: ME, values: p.time.models[s.main]!, bold: true }]} height={240} label="시기별 순위 일치도" format={ic} named={v => `${v.slice(2, 4)}.${+v.slice(5, 7)}`} />
        <Table head={['시기', name, '무작위']} rows={p.time.from.map((v, i) => [`${full(v)}~${full(p.time.to[i]!)}`, some(p.time.models[s.main]![i], ic), some(p.time.models.M0![i], ic)])} /></Card>
      <Card title="예측 확률과 실제 비율" right={<Seg label="예측 기간" items={hs(d)} value={h} pick={setH} />}>
        {rows.length ? <CalibrationChart rows={rows as Parameters<typeof CalibrationChart>[0]['rows']} /> : <p className="empty">자료 부족</p>}<p className="note">선에 가까울수록 확률이 정확함. 세로선은 95% 범위</p></Card>
    </div>
    <Record d={d} />
    <Card title="미래 정보 점검" sub="하나라도 실패하면 결과를 만들지 않음"><table className="cond text"><tbody>{p.checks.map(c => <tr key={c.name}><th>{c.name}</th><td>{c.detail}</td><td><Result ok={c.ok} /></td></tr>)}</tbody></table></Card>
    <Rules />
  </>
}

/** 요청한 만큼 했는지, 몇 건을 채점했는지, 다시 돌리면 같은지 알 수 있는 정보 */
function Record({ d }: { d: SimDetail }) {
  const s = d.summary!, k = s.stocks, x = s.stamp
  if (!k) return <Card title="실험 규모"><p className="note">요청 대비 실행 수와 재현 정보를 남기기 전의 실험</p></Card>
  const rows: [string, string, string][] = [
    ['예측 시점', `${s.points}회`, `요청 ${s.wanted}회`],
    ['회차별 종목', k.low === k.high ? `${won(k.low)}종목` : `${won(k.low)}~${won(k.high)}종목`, k.wanted === null ? '적격 종목 전체' : `요청 ${won(k.wanted)}종목`],
    ['실제 종목', `${won(s.symbols)}종목`, '여러 회차에 뽑힌 종목은 한 번만 계산'],
    ['채점한 예측', `${won(s.scored ?? 0)}건`, `결과나 예측값이 없어 제외 ${won(s.dropped ?? 0)}건`],
    ['겹치지 않는 기간', Object.entries(s.apart ?? {}).map(([h, n]) => `${h}거래일 ${n}개`).join(', '), '판정에 쓰는 독립 구간 수'],
  ]
  return <Card title="실험 규모" sub={s.mode && `${MODE[s.mode]}${s.mode === 'explore' ? ' · 참고용' : ''}`}>
    <table className="cond text"><tbody>{rows.map(([a, b, c]) => <tr key={a}><th>{a}</th><td><b>{b}</b></td><td className="faint">{c}</td></tr>)}</tbody></table>
    <p className="note">같은 날의 종목은 함께 움직이고 예측 기간은 서로 겹침. 예측 {won(s.predictions)}건은 독립된 {won(s.predictions)}회가 아님</p>
    {x && <details><summary><Icon name="next" />재현 정보</summary><table className="cond text"><tbody>{([
      ['코드', `${x.code.commit?.slice(0, 12) ?? '기록 없음'}${x.code.changed ? ' (저장하지 않은 수정 포함)' : ''}`], ['자료 기준일', full(x.as_of)], ...Object.entries(x.inputs).map(([n, v]) => [INPUT[n] ?? n, v.slice(0, 12)]),
      ['난수 씨앗', x.seed], ['왕복 비용', pct(x.costs.round_trip).replace('+', '')], ['도구', Object.entries(x.tools).map(([n, v]) => `${n} ${v}`).join(', ')], ['결과 지문', x.result.slice(0, 12)], ['다시 실행', `stockdash sim repeat ${d.id}`]] as [string, string | number][]).map(([a, v]) => <tr key={a}><th>{a}</th><td>{v}</td></tr>)}</tbody></table></details>}
  </Card>
}
const INPUT: { [k: string]: string } = { cube: '조건 자료 지문', macro: '시장 요소 지문', prices: '시세·배당 지문' }

/** 이 결과로 어디까지 말할 수 있는지 */
function Claim({ d }: { d: SimDetail }) {
  const s = d.summary!, c = d.kind === 'CONFIRM' ? d.claim as SimClaim : s.claim, say = c && `${d.model_names[c.model]} ${c.h}거래일 예측`
  if (d.kind === 'CONFIRM') return <div className="strip"><Result ok={s.confirm!.ok} words={['확인', '확인 실패', '']} /><span>{say} · {s.confirm!.why}</span><a className="more" href={`#/lab/${d.base_id}`}>앞의 실험</a></div>
  if (d.kind === 'RETEST') { const names = Object.fromEntries((d.claim as { ideas: { id: number; label: string }[] }).ideas.map(x => [x.id, x.label])); return <Card title="가설 재시험" sub="새 자료의 급락 비율" right={<a className="more" href={`#/lab/${d.base_id}/failures`}>앞의 실험</a>}>
    <table className="cond text"><tbody>{(s.retest ?? []).map(x => <tr key={x.id}><th>{names[x.id]}</th><td>{x.result.rate === null ? x.result.why : `${p1(x.result.rate)}, 그 외 ${p1(x.result.rest)}`}</td><td><Result ok={x.status === '판정 불가' ? null : x.status === '확인'} words={['확인', '확인 실패', '판정 불가']} /></td></tr>)}</tbody></table></Card> }
  if (!c) return <div className="strip"><b>신호 후보 없음</b><span>이 설정에서는 무작위보다 낫다고 말할 근거 부족</span></div>
  if (s.mode !== 'verify') return <div className="strip"><b>{say}</b><span>탐색 실험의 신호 후보 · 참고용. 새 자료 확인은 검증 실험({d.verify}종목, {d.verify}회 이상)의 신호 후보만 가능</span></div>
  return <div className="strip"><b>{say}</b><span>가장 뚜렷한 신호 후보 · {full(d.seen_to!)}까지는 이미 본 기간이라 새 자료로 확인 필요</span>
    {d.confirm?.summary?.confirm ? <a className="more" href={`#/lab/${d.confirm.id}`}>{d.confirm.summary.confirm.ok ? '확인 완료' : '확인 실패'}</a> : <span className="faint">미확인</span>}</div>
}

function Models({ d }: { d: SimDetail }) {
  const p = d.parts, [h, setH] = useState(p.time.h), name = (m: string) => d.model_names[m] ?? m, r = p.resample, back = p.returns?.filter(x => x.h === h)
  return <>
    <div className="tools"><Seg label="예측 기간" items={hs(d)} value={h} pick={setH} /></div>
    <Card title="모델 비교" sub="같은 시점, 같은 종목, 같은 채점" className="bare">
      <div className="scroll"><table className="list"><thead><tr><th>모델</th><th data-tip={IC}>순위 일치도</th><th data-tip={TOP}>상위 10% 이익 비율</th><th className="w1">전 종목</th><th data-tip="상위 10% 종목의 평균 수익률과 같은 날 전 종목 평균의 차이">전 종목 대비</th><th className="w1" data-tip="확률 50%를 기준으로 이익 여부를 맞힌 비율. 대부분 손실인 기간에는 늘 '손실'이라고만 해도 높게 나옴">방향 정확도</th>
        <th className="w1" data-tip="평소 비율만 말하는 예측과 견준 확률 오차. 0%보다 높아야 확률로 쓸 수 있음">확률 오차 개선</th><th className="w1" data-tip={Q}>q값</th><th>판정</th></tr></thead>
        <tbody>{p.models.filter(m => m.h === h).map(m => <tr key={m.model}><th>{name(m.model)}</th><td><b>{some(m.ic, ic)}</b> <small>({some(m.t, v => v.toFixed(1).replace('-', '−'))})</small></td><td>{p1(m.top)}</td><td className="w1">{p1(m.base)}</td><td><Change v={m.gain} digits={2} show={pp} /></td>
          <td className="w1">{p1(m.right)}</td><td className="w1">{some(m.brier, v => pct(v, 1))}</td><td className="w1">{some(m.q, v => v < 0.001 ? '< 0.001' : v.toFixed(3))}</td><td><Verdict v={m.verdict} /></td></tr>)}</tbody></table></div>
      <p className="note">괄호는 t값 · 겹치지 않는 시간 묶음 {p.models.find(m => m.h === h)?.blocks}개로 계산</p></Card>
    {r && <Card title="종목 구성을 바꿔도 유지되는지" sub={`${r.rows[0]?.count}종목을 ${r.rows[0]?.times}번 다시 뽑아 채점 · ${r.h}거래일 예측`}>
      <div className="scroll"><table className="list"><thead><tr><th>모델</th><th>순위 일치도 중앙값</th><th data-tip="다시 뽑은 결과의 5%~95%">범위</th><th>전 종목 대비</th><th className="w1">범위</th><th data-tip="전 종목 평균보다 나았던 비율">양수 비율</th></tr></thead>
        <tbody>{r.rows.map(x => <tr key={x.model}><th>{name(x.model)}</th><td><b>{some(x.ic, ic)}</b></td><td>{some(x.ic_low, ic)}~{some(x.ic_high, ic)}</td><td><Change v={x.gain} digits={2} show={pp} /></td><td className="w1">{some(x.gain_low, v => pp(v))}~{some(x.gain_high, v => pp(v))}</td><td>{some(x.above, v => `${Math.round(v * 100)}%`)}</td></tr>)}</tbody></table></div>
      <p className="note">종목 구성의 영향만 보는 분석. 기간은 같으므로 새로운 증거가 아님</p></Card>}
    {back && back.length > 0 && <Card title="수익률 예측" sub="이익 확률과 따로 학습"><div className="scroll"><table className="list"><thead><tr><th>모델</th><th data-tip={IC}>순위 일치도</th><th data-tip="0%보다 높아야 '평균 수익률'만 말하는 것보다 나음">설명력 (R²)</th><th>평균 오차</th><th className="w1" data-tip="학습 기간의 평균 수익률만 말했을 때">평균만 쓴 오차</th></tr></thead>
      <tbody>{back.map(x => <tr key={x.model}><th>{name(x.model)}</th><td>{some(x.ic, ic)}</td><td>{some(x.r2, v => pct(v, 1))}</td><td>{some(x.mae, v => pp(v).replace('+', ''))}</td><td className="w1">{some(x.mae_flat, v => pp(v).replace('+', ''))}</td></tr>)}</tbody></table></div></Card>}
  </>
}

const MEASURE = [['ic', '순위 일치도'], ['top', '상위 10% 이익 비율'], ['gain', '전 종목 대비']] as const

/** 시장 상황, 업종, 규모마다 모델 넷 이상을 나란히. 한 칸의 우연에 끌리지 않게 뚜렷한 것만 굵게 둔다 */
function Sliced({ d, rows, what, first }: { d: SimDetail; rows: SimCell[]; what: string; first?: boolean }) {
  const [h, setH] = useState(d.parts.time.h), [by, setBy] = useState<'ic' | 'top' | 'gain'>('ic')
  const mine = rows.filter(r => r.h === h), names = [...new Set(mine.map(r => r.name!))], models = d.plan.models.filter(m => mine.some(r => r.model === m)), none = what === '시장 상황' ? Object.entries(d.parts.phase_points).filter(([k]) => !names.includes(k)) : []
  const show = (r: SimCell | undefined) => !r || r[by] === null ? '−' : by === 'ic' ? ic(r.ic!) : by === 'top' ? p1(r.top) : pp(r.gain!)
  return <Card title={`${what}별 성과`} className={first ? 'bare' : ''} right={<Seg label="예측 기간" items={hs(d)} value={h} pick={setH} />}>
    <div className="tools"><Seg label="지표" items={MEASURE} value={by} pick={setBy} /></div>
    {names.length ? <div className="scroll"><table className="list"><thead><tr><th>{what}</th><th className="w1">{what === '시장 상황' ? '시점' : '예측'}</th>{by === 'top' && <th>전 종목</th>}{models.map(m => <th key={m}>{d.model_names[m]}</th>)}</tr></thead>
      <tbody>{names.map(n => { const line = mine.filter(r => r.name === n), one = line[0]!; return <tr key={n}><th data-tip={one.how} tabIndex={one.how ? 0 : undefined}>{n}</th><td className="w1">{what === '시장 상황' ? `${one.points}회` : `${won(one.n)}건`}</td>{by === 'top' && <td>{p1(one.base)}</td>}
        {models.map(m => { const r = line.find(x => x.model === m), sure = r?.t != null && Math.abs(r.t) >= 2; return <td key={m} data-tip={r ? `t값 ${some(r.t, v => v.toFixed(1))}` : undefined} className={by === 'top' ? '' : sure ? tone(r[by]) : 'no'}>{sure && by !== 'top' ? <b>{show(r)}</b> : show(r)}</td> })}</tr> })}</tbody></table></div> : <p className="empty">나눌 만큼 시점이 쌓이지 않음</p>}
    <p className="note">굵은 값은 t값 2 이상. 여러 칸을 함께 보면 스무 칸에 하나는 우연히 굵어짐{none.length > 0 && ` · 시점 부족: ${none.map(([k, v]) => `${k} ${v}회`).join(', ')}`}</p>
  </Card>
}

function Symbols({ d }: { d: SimDetail }) {
  const s = d.parts.symbols, [query, setQuery] = useState(''), [all, setAll] = useState(false), [on, setOn] = useState<string | null>(null)
  const found = s.rows.filter(r => !query.trim() || `${r.name} ${r.symbol} ${r.group}`.toLowerCase().includes(query.trim().toLowerCase())), rows = all ? found : found.slice(0, 20)
  return <>
    {on && <One key={on} id={d.id} symbol={on} close={() => setOn(null)} />}
    <Card title="종목별 성과" sub={`${d.model_names[s.model]} · ${s.h}거래일 예측 · ${won(s.rows.length)}종목`} className={on ? '' : 'bare'} right={<input type="search" aria-label="종목 검색" placeholder="종목명, 업종" value={query} onChange={e => setQuery(e.target.value)} />}>
      <div className="scroll"><table className="list"><thead><tr><th>종목</th><th className="w1 l">업종</th><th>예측</th><th data-tip="예측한 이익 확률의 평균">평균 확률</th><th data-tip="비용을 빼고도 이익이 난 비율">실제 비율</th><th data-tip="날마다의 예측 상위 10%에 든 횟수">상위 선정</th><th className="w1">선정 시 이익 비율</th><th className="w1" data-tip="선정된 때의 평균 수익률. 비용 차감">선정 시 수익률</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.symbol} className={r.symbol === on ? 'on' : ''}><th>{d.kept ? <button aria-pressed={r.symbol === on} onClick={() => { setOn(r.symbol); window.scrollTo({ top: 0 }) }}>{r.name}</button> : r.name} <small>{r.symbol}</small></th><td className="w1 l">{r.group}</td><td>{r.n}회</td><td>{p1(r.prob)}</td><td>{p1(r.real)}</td><td>{r.picked}회</td><td className="w1">{p1(r.won)}</td><td className="w1"><Change v={r.net} digits={2} /></td></tr>)}</tbody></table></div>
      {!rows.length && <p className="empty">일치하는 종목 없음</p>}
      {!all && found.length > rows.length && <button className="lk" onClick={() => setAll(true)}>{found.length - rows.length}종목 더 보기</button>}
      <p className="note">종목 하나의 예측은 수십 회뿐이라 순위로 종목을 고르는 근거가 되지 않음{!d.kept && ' · 예측 하나하나의 기록은 최근 실험 3회만 보관'}</p></Card>
  </>
}

function One({ id, symbol, close }: { id: number; symbol: string; close: () => void }) {
  const got = usePoll<SimSymbol>(`/api/sim/runs/${id}/symbols/${symbol}`, 3600), d = got.data, keys = d ? Object.keys(d.rows) : [], [pick, setPick] = useState('5'), h = keys.includes(pick) ? pick : keys[0]
  if (!d) return <Wait got={got} what="종목별 예측 기록" />
  const rows = d.rows[h!]!.map((r, i) => ({ d: d.days[i]!, prob: r[0], ret: r[1] })).reverse()
  return <Card title={d.name} sub={`${d.symbol} · 예측 ${rows.length}회`} className="bare" right={<button className="icon" aria-label="닫기" onClick={close}><Icon name="close" /></button>}>
    <div className="tools"><Seg label="예측 기간" items={keys.map(k => [k, `${k}거래일`] as const)} value={h!} pick={setPick} /><a className="more" href={`#/stock/${d.symbol}`}>종목 차트</a></div>
    <div className="scroll tall"><table className="list log"><thead><tr><th>예측일</th><th>이익 확률</th><th data-tip="다음 거래일 시가 매수, 마지막 날 종가 매도. 비용 차감">실제 수익률</th><th>결과</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.d}><th>{full(r.d)}</th><td>{p1(r.prob)}</td><td><Change v={r.ret} digits={2} /></td><td>{r.prob === null || r.ret === null ? <span className="faint">−</span> : <Result ok={(r.prob >= 0.5) === (r.ret > 0)} words={['적중', '빗나감', '']} />}</td></tr>)}</tbody></table></div>
    <p className="note">채점 표본으로 뽑히지 않은 날의 예측도 포함 · 확률 50% 이상을 이익 예측으로 봄</p>
  </Card>
}

function Surges({ d }: { d: SimDetail }) {
  const all = d.parts.surge!, ids = [...new Set(all.map(r => r.level))], [level, setLevel] = useState(ids[2] ?? ids[0]!), rows = all.filter(r => r.level === level), up = level !== 'D5', word = up ? '급등' : '급락'
  return <>
    <div className="tools"><Seg label="등급" items={ids.map(k => [k, all.find(r => r.level === k)!.name] as const)} value={level} pick={setLevel} /></div>
    <Card title={`${word} 사전 탐지`} sub={`시점마다 확률 상위 5종목 · 전 종목 발생률 ${p1(rows[0]?.base)}`} className="bare">
      <div className="scroll"><table className="list"><thead><tr><th>모델</th><th data-tip={`고른 5종목 가운데 실제로 ${word}한 비율`}>발생률</th><th data-tip="전 종목 발생률의 몇 배인지">배수</th><th data-tip="변동성이 큰 순서로 고른 5종목과의 차이. 이보다 나아야 '크게 움직일 종목' 이상을 안 것">변동성 순 대비</th>
        {up && <><th className="w1" data-tip="목표에 닿기까지의 거래일. 중앙값">도달 기간</th><th className="w1" data-tip="목표에 닿기 전까지 매수가 대비 가장 낮은 가격. 중앙값">도달 전 최저</th><th className="w1" data-tip="목표에 닿은 날의 종가부터 5거래일 뒤까지의 수익률. 중앙값">도달 후 5일</th><th className="w1" data-tip="최고가에 닿기 전에 5일 평균선을 밑돈 비율">최고가 전 매도 신호</th></>}<th className="w1" data-tip="고른 5종목을 기간 끝까지 보유한 평균 수익률. 비용 차감">보유 수익률</th><th>판정</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.model}><th>{d.model_names[r.model] ?? r.model}</th><td><b>{p1(r.rate)}</b></td><td>{some(r.lift, v => `${v.toFixed(1)}배`)}</td><td>{r.over_vol == null ? <span className="faint">기준</span> : <Change v={r.over_vol} show={pp} />}</td>
          {up && <><td className="w1">{some(r.days, v => `${v}거래일`)}</td><td className="w1">{some(r.dip, v => pct(v, 1))}</td><td className="w1"><Change v={r.after} /></td><td className="w1">{p1(r.early)}</td></>}<td className="w1"><Change v={r.net} digits={2} /></td><td><Verdict v={r.verdict} /></td></tr>)}</tbody></table></div>
      <p className="note">다음 거래일 시가에 살 수 있던 종목만 집계 · {up ? '기간 안의 장중 고가가 목표에 닿으면 발생' : '기간 안의 장중 저가가 매수가보다 7% 낮으면 발생'}. 급등 연구는 종가 기준이라 발생률이 다름</p></Card>
  </>
}

function Trades({ d }: { d: SimDetail }) {
  const t = d.parts.trades!, m = d.parts.montecarlo, [code, setCode] = useState('A'), r = t.rows.find(x => x.code === code)!, [scene, setScene] = useState('base'), s = m?.scenes.find(x => x.code === scene)
  const count = (o: { [k: string]: number }) => Object.entries(o).map(([k, v]) => `${k} ${won(v)}`).join(' · ')
  return <>
    <Card title="매매 전략 비교" sub={`가상 투자금 ${eok(t.capital)} · 같은 예측, 다른 매매 · ${d.model_names[t.model]}`} className="bare">
      <div className="scroll"><table className="list"><thead><tr><th>전략</th><th>누적 수익률</th><th className="w1">최종 자산</th><th data-tip="가장 많이 줄었을 때의 폭 (MDD)">최대 낙폭</th><th className="w1" data-tip="수익률 ÷ 변동성 (샤프)">샤프</th><th className="w1">이익 거래</th><th className="w1">거래</th><th data-tip="같은 규칙으로 무작위 종목을 산 계좌보다 나았던 횟수">무작위 대비</th><th className="w1" data-tip="연평균. 코스피를 같은 비중만큼 보유했을 때와의 차이">연 초과 수익률</th></tr></thead>
        <tbody>{t.rows.map(x => <tr key={x.code} className={x === r ? 'on' : ''}><th><button aria-pressed={x === r} onClick={() => setCode(x.code)}>{x.name}</button></th><td><b><Change v={x.ret} /></b></td><td className="w1">{won(x.final)}원</td><td>{some(x.mdd, v => pct(v, 1))}</td><td className="w1">{some(x.sharpe, v => v.toFixed(2).replace('-', '−'))}</td><td className="w1">{p1(x.won)}</td><td className="w1">{won(x.trades)}회</td><td>{x.beat}/{x.of}</td>
          <td className="w1"><Change v={x.excess} show={pp} /></td></tr>)}<tr className="dim"><th>코스피 보유</th><td><Change v={t.kospi_ret} /></td><td className="w1">{won(t.capital * (1 + (t.kospi_ret ?? 0)))}원</td><td>{some(t.kospi_mdd, v => pct(v, 1))}</td><td colSpan={5} className="w1" /></tr></tbody></table></div>
      <p className="note">최대 10종목, 종목당 10%, 정수 주, 신용·미수 없음 · 수수료, 시기별 거래세, 호가 단위, 체결 오차 반영</p></Card>
    <Card title={r.name} sub={r.how}>
      <LineChart days={t.days} series={[{ name: '코스피', color: REF, values: t.kospi.map(v => v / t.capital - 1) }, { name: r.name.slice(0, 5), color: ME, values: r.curve.map(v => v / t.capital - 1), bold: true }]} height={280} label={`${r.name} 가상 계좌와 코스피의 누적 수익률`} format={v => pct(v, 0)} named={full} />
      <dl className="vals">{([['거래당 평균', some(r.each, v => pct(v))], ['평균 보유', some(r.hold, v => `${v.toFixed(1)}거래일`)], ['평균 주식 비중', p1(r.exposure)], ['체결 오차 2배', some(r.slip['2'], v => pct(v, 1))], ['체결 오차 3배', some(r.slip['3'], v => pct(v, 1))], ['무작위 종목 평균', some(r.luck, v => pct(v, 1))]] as const).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <p className="note">매도 이유: {count(r.why) || '없음'}{r.left > 0 && ` · 기간 끝 보유 ${r.left}종목`}{!!r.unsettled && ` · 시세가 끊겼으나 상장폐지 미확인 ${r.unsettled}종목 (모두 0원으로 치면 누적 ${some(r.ret_zero, v => pct(v, 1))})`}{Object.keys(r.missed).length > 0 && <><br />매수하지 못한 이유: {count(r.missed)}</>}</p></Card>
    {m && s && <Card title="위험 시뮬레이션" sub={`${t.rows.find(x => x.code === m.strategy)!.name} 전략의 표본 외 거래를 ${won(m.paths)}번 다시 뽑아 만든 1년`}>
      <div className="pair"><div className="scroll"><table className="list"><thead><tr><th>가정</th><th>하위 5%</th><th>중앙값</th><th className="w1">상위 5%</th><th data-tip="1년 뒤 투자금보다 적을 확률">손실 확률</th><th className="w1" data-tip="1년 동안 20% 넘게 줄어든 적이 있을 확률">20% 이상 하락</th><th className="w1" data-tip="이어진 손실일 수. 100번 중 5번은 이보다 길어짐">연속 손실</th></tr></thead>
        <tbody>{m.scenes.map(x => <tr key={x.code} className={x === s ? 'on' : ''}><th><button aria-pressed={x === s} onClick={() => setScene(x.code)} data-tip={x.how}>{x.name}</button></th><td><Change v={x.low} /></td><td><b><Change v={x.mid} /></b></td><td className="w1"><Change v={x.high} /></td><td>{p1(x.lose)}</td><td className="w1">{p1(x.deep)}</td><td className="w1">{Math.round(x.streak)}일</td></tr>)}</tbody></table></div>
        <div><h3>{s.name}<span className="sub">1년 뒤 수익률 분포</span></h3><SpreadChart hist={s.hist} edges={m.edges} name={s.name} /><p className="note">{s.how}</p></div></div>
      <p className="note">위험의 크기를 보는 계산. 예측력이 있다는 증거가 아니며, 앞으로의 시장이 이 기간과 비슷하다는 가정에 기댐</p></Card>}
  </>
}

function Failures({ d, reload }: { d: SimDetail; reload: () => void }) {
  const f = d.parts.failures, most = Math.max(...f.causes.map(c => c.share), 0.01), sure = (q: number | null) => q !== null && q < 0.05
  if (!f.picks) return <p className="empty">살필 예측 부족</p>
  return <>
    <Card title="손실로 끝난 예측" sub={`${d.model_names[f.model]} · ${f.h}거래일 · 상위 10% 선정 ${won(f.picks)}건 중 ${won(f.lost)}건 (${p1(f.rate)})`} className="bare">
      <div className="g2"><div className="stack tight"><h3>함께 나타난 일<span className="sub">손실 비율</span></h3>
        {f.causes.map(c => <div key={c.code} className="inf why"><span data-tip={c.how} tabIndex={0}>{c.name}</span><div className="trk"><i style={{ width: `${c.share / most * 100}%`, background: ME }} /></div><b>{p1(c.share)}</b></div>)}
        <Table head={['구분', '기준', '손실 건수', '손실 비율', '이익이 난 예측의 비율', '평균 손실']} rows={f.causes.map(c => [c.name, c.how, won(c.n), p1(c.share), p1(c.won_share), some(c.loss, v => pct(v))])} />
        <p className="note">위에서부터 먼저 해당하는 하나로 분류. 함께 나타난 일이며 원인으로 단정할 수 없음</p></div>
        <div className="stack tight"><h3>다음에 시험할 것<span className="sub">코드가 고른 가설</span></h3><ul className="moved">{f.ideas.map(x => <li key={x}>{x}</li>)}</ul>
          <p className="note">{f.tested}개 비교 · 우연을 감안해도 뚜렷한 것 {f.passed}개 · 같은 자료로 다시 확인하지 않고 새 자료로 시험</p>
          {f.missed.n > 0 && <p className="note">놓친 상승: 크게 오른 {won(f.missed.n)}건 중 상위 10%로 고른 것 {p1(f.missed.caught)}, 하위 절반으로 본 것 {p1(f.missed.bottom)}</p>}</div></div></Card>
    {d.kind === 'RESEARCH' && <Reader d={d} reload={reload} />}
    <div className="g2">
      <Card title="예측한 날 알 수 있던 정보" sub="높은 쪽과 낮은 쪽의 손실 비율"><div className="scroll"><table className="list"><thead><tr><th>정보</th><th>높을 때</th><th>낮을 때</th><th data-tip="비교한 항목 전체의 우연을 감안한 값">q값</th></tr></thead>
        <tbody>{f.signs.map(x => <tr key={x.id} className={sure(x.q) ? '' : 'dim'}><th>{x.name}</th><td>{p1(x.high)}</td><td>{p1(x.low)}</td><td>{some(x.q, v => v.toFixed(2))}</td></tr>)}</tbody></table></div></Card>
      <Card title="되풀이되는 곳" sub="업종, 규모, 시장 상황"><div className="scroll"><table className="list"><thead><tr><th>구분</th><th>손실 비율</th><th>선정</th><th>q값</th></tr></thead>
        <tbody>{f.where.map(x => <tr key={x.kind + x.name} className={sure(x.q) ? '' : 'dim'}><th>{x.name} <small>{x.kind}</small></th><td>{p1(x.rate)}</td><td>{won(x.n)}건</td><td>{some(x.q, v => v.toFixed(2))}</td></tr>)}</tbody></table></div>
        <Table title="손실이 잦은 종목" head={['종목', '선정', '손실']} rows={f.repeat.map(x => [`${x.name} (${x.symbol})`, `${x.n}회`, `${x.lost}회`])} /></Card>
    </div>
  </>
}

/** 급락으로 끝난 예측을 AI가 읽은 결과와 가설. 판정과 숫자는 코드가, 글은 AI가 쓴 것이다 */
function Reader({ d, reload }: { d: SimDetail; reload: () => void }) {
  const [failed, setFailed] = useState<string | null>(null), n = d.note?.body, r = d.retest
  const ask = async (kind: SimAsk['kind'], body: object = {}) => { try { await send('asks', { kind, body: { run: d.id, ...body } }); setFailed(null); reload() } catch (e) { setFailed((e as Error).message) } }
  const waits = d.asks.filter(a => !a.done_at), waiting = (kind: SimAsk['kind'], idea?: number) => waits.some(a => a.kind === kind && (idea === undefined || a.idea === idea)), said = d.asks.find(a => a.ok === false)
  const tell = <>
    {failed && <p className="warnbar" role="alert">{failed}</p>}
    {said && !waits.length && <p className="warnbar"><b>요청 거절</b> {said.result}</p>}
    {waits.length > 0 && <p className="note" role="status">{d.on ? '요청 처리 중' : <>요청 저장됨 · <code>stockdash sim</code> 실행 시 시작</>}</p>}</>
  if (!n) return <Card title="AI 분석" sub="크게 내린 예측만 모아 여섯 가지를 확인" right={!d.no_ai && <button className="lk" disabled={waiting('EXPLAIN')} onClick={() => void ask('EXPLAIN')}>{waiting('EXPLAIN') ? '요청됨' : 'AI 분석 실행'}</button>}>
    {tell}<p className="note">{d.no_ai ?? '놓친 정보, 반복된 업종, 공시 반영 시점, 외국인 수급, 시장 상황, 추가로 필요한 정보. 종목 이름과 코드는 보내지 않음 · AI 설정이 있을 때 실행 · 한 번에 최대 0.5달러'}</p></Card>
  const crash = (x: SimCrash) => x.rate === null ? '−' : <><b>{p1(x.rate)}</b> <small>그 외 {p1(x.rest)}</small></>
  return <>
    <Card title="AI 분석" sub={<><Basis kind="ai" /> · {n.h}거래일 뒤 {pct(n.limit, 0)} 이하로 내린 예측 {won(n.total.crashed)}/{won(n.total.picked)}건</>}>
      <p className="said">{n.summary}</p>
      <dl className="ans">{n.answers.map(a => <div key={a.id}><dt>{a.name}</dt><dd><Tag kind={a.grade === '뚜렷함' ? 'warn' : ''}>{a.grade}</Tag></dd><dd>{a.text}</dd></div>)}</dl>
      <p className="note">판정은 코드의 통계, 설명은 AI의 해석 · 비교 {n.tested}가지(AI 추가 {n.asked}가지)의 우연을 모두 감안</p>
      <Table title="근거가 된 비교" head={['조건', '선정', '급락 비율', '그 외 급락 비율', 'q값', '판정']} rows={n.rows.map(x => [x.label, `${won(x.n)}건`, p1(x.rate), p1(x.rest), some(x.q, v => v.toFixed(2)), x.grade])} />
      {n.needs.length > 0 && <div className="stack tight"><h3>추가로 필요한 자료</h3><dl className="ans two">{n.needs.map(x => <div key={x.name}><dt>{x.name}</dt><dd>{x.why}</dd></div>)}</dl></div>}</Card>
    <Card title="AI가 제안한 가설" sub="이 조건이면 급락이 더 잦음" right={r && !r.run && r.fresh >= r.need && <button className="lk main" disabled={waiting('RETEST')} onClick={() => void ask('RETEST')}>{waiting('RETEST') ? '요청됨' : '새 자료로 재시험'}</button>}>
      {tell}
      {d.ideas.length === 0 ? <p className="empty">제안한 가설 없음</p> : <ul className="hyp">{d.ideas.map(x => <li key={x.id}>
        <div><h3>{x.label}</h3><p>{x.why}</p><p className="note">다른 설명: {x.other}</p></div>
        <dl><div><dt>이 실험의 급락 비율</dt><dd>{crash(x.found)}</dd></div>{x.result && <div><dt>새 자료의 급락 비율</dt><dd>{crash(x.result)}</dd></div>}</dl>
        <div className="end">{x.status === '제안' || x.status === '채택' ? <>{x.status === '채택' && <b>채택</b>}
          {!r?.run && <>{x.status === '제안' && <button className="lk mini" disabled={waiting('IDEA', x.id)} aria-label={`${x.label} 채택`} onClick={() => void ask('IDEA', { idea: x.id, to: '채택' })}>채택</button>}
            <button className="lk mini" disabled={waiting('IDEA', x.id)} aria-label={`${x.label} 기각`} onClick={() => void ask('IDEA', { idea: x.id, to: '기각' })}>기각</button></>}</>
          : x.status === '기각' ? <span className="faint">기각</span> : <Result ok={x.status === '판정 불가' ? null : x.status === '확인'} words={['확인', '확인 실패', '판정 불가']} />}</div></li>)}</ul>}
      {r && <p className="note">{r.run ? <><a href={`#/lab/${r.run.id}`}>{r.run.id}번 재시험</a> {STATUS[r.run.status]}</> : <>재시험까지 새 거래일 {Math.min(r.fresh, r.need)}/{r.need}일 · {full(r.known_to)} 이후 자료만 사용</>}</p>}
      <p className="note">이미 본 자료에서 고른 가설이라 아직 증거가 아님 · 채택한 뒤에 쌓인 자료로 한 번만 시험 · 확인돼도 예측 모델과 매매에 자동으로 쓰지 않음</p></Card>
  </>
}

function Inputs({ d }: { d: SimDetail }) {
  const rows = d.parts.inputs, steps = d.parts.steps, kinds = [...new Set(rows.map(r => r.kind))].map(k => ({ k, share: rows.filter(r => r.kind === k).reduce((a, r) => a + (r.share ?? 0), 0), n: rows.filter(r => r.kind === k).length })).sort((a, b) => b.share - a.share)
  const [all, setAll] = useState(false), shown = all ? rows : rows.slice(0, 15), has = kinds.some(k => k.share > 0), most = kinds[0]?.share || 1
  return <>
    {steps && <Card title="정보를 더하고 뺀 결과" sub={`${d.model_names.M5} · 5거래일 예측 · 목록은 실험 전에 고정`} className="bare">
      <div className="scroll"><table className="list"><thead><tr><th>입력 정보</th><th className="w1">변수</th><th data-tip={IC}>순위 일치도</th><th className="w1" data-tip={TOP}>상위 10% 이익 비율</th><th>전 종목 대비</th><th data-tip="바로 앞 단계 또는 '전체'와 견준 순위 일치도의 차이">변화</th><th data-tip="아홉 번 비교한 우연을 감안한 값. 0.05 미만이면 차이가 뚜렷함">q값</th></tr></thead>
        <tbody>{steps.map(x => <tr key={x.code}><th>{x.name} <small>{x.code}</small></th><td className="w1">{x.inputs}개</td><td><b>{some(x.ic, ic)}</b></td><td className="w1">{p1(x.top)}</td><td><Change v={x.gain} digits={2} show={pp} /></td>
          {x.empty ? <td colSpan={2} className="faint">추가할 자료 없음</td> : <><td>{x.diff === null ? <span className="faint">기준</span> : <>{ic(x.diff)} <small>{x.against} 대비</small></>}</td><td>{x.q == null ? '−' : x.q < 0.05 ? <b>{x.q.toFixed(2)}</b> : x.q.toFixed(2)}</td></>}</tr>)}</tbody></table></div>
      <p className="note">과거 뉴스 제목은 없어 '공시'로만 비교</p></Card>}
    <div className="pair">
      <Card title="변수별 기여도" sub={`${d.parts.time.h}거래일 이익 확률`} className={steps ? '' : 'bare'}><div className="scroll"><table className="list"><thead><tr><th>변수</th><th className="w1 l">구분</th>{has && <th data-tip="LightGBM이 종목을 가르는 데 이 변수를 쓴 몫. 서로 닮은 변수끼리는 몫이 나뉨">모델 내 비중</th>}<th data-tip="이 변수 하나만으로 줄을 세웠을 때의 순위 일치도. 시장 전체의 값은 종목을 가르지 못해 비움">단독 순위 일치도</th><th data-tip="변수 전체의 우연을 감안한 값">q값</th></tr></thead>
        <tbody>{shown.map(r => <tr key={r.id}><th>{r.name}</th><td className="w1 l">{r.kind}</td>{has && <td>{p1(r.share)}</td>}<td>{r.q != null && r.q < 0.05 ? <b>{some(r.ic, ic)}</b> : some(r.ic, ic)}</td><td>{some(r.q, v => v.toFixed(2))}</td></tr>)}</tbody></table></div>
        {!all && rows.length > shown.length && <button className="lk" onClick={() => setAll(true)}>{rows.length - shown.length}개 더 보기</button>}</Card>
      {has && <Card title="정보 종류별 비중" className={steps ? '' : 'bare'}><div>{kinds.map(k => <div key={k.k} className="inf why"><span>{k.k} <small>{k.n}개</small></span><div className="trk"><i style={{ width: `${k.share / most * 100}%`, background: ME }} /></div><b>{p1(k.share)}</b></div>)}</div>
        <p className="note">비중이 높다고 예측력이 있다는 뜻은 아님. 우연한 모양을 외우는 데 쓴 것일 수도 있어 단독 순위 일치도와 함께 봄</p></Card>}
    </div>
  </>
}

const Rules = () => <Help>
  <p>이익: 다음 거래일 시가에 사서 예측 기간 마지막 날 종가에 팔고, 비용 0.43%를 빼고도 남은 경우. 시가에 이미 최대 폭으로 올랐거나 거래가 멈춰 살 수 없던 종목은 제외.</p>
  <p>시점: 예측일까지 결과가 나온 자료로만 학습. 학습, 조기 종료, 확률 보정 구간 사이를 예측 기간만큼 비움. 종목은 그날 실제로 상장돼 있던 기업에서 선정.</p>
  <p>판정: 겹치는 날을 시간 묶음으로 모아 확실한 정도를 재고, 모델과 기간의 조합 수와 앞서 한 연구 실험의 수를 함께 감안. 신호 후보는 '더 확인할 것'이라는 뜻이며 매매에 쓰지 않음.</p>
  <p>탐색 실험: 자료가 모자라도 가능한 만큼 실행하는 참고용. 검증 실험: 요청한 종목과 시점이 하나라도 모자라거나 학습에 실패한 구간이 있으면 결과를 내지 않음.</p>
  <p>확인: 검증 실험의 신호 후보 하나를 이 실험이 보지 못한 새 거래일로 한 번만 시험. 같은 기간을 다시 쓰면 확인으로 치지 않음.</p>
  <p>급락 가설: 채택한 날까지 있던 자료는 모두 본 것으로 치고, 그 뒤의 자료로만 한 번 재시험. 채택한 가설의 수만큼 판정 기준 강화.</p>
  <p>공식 모델 검증과 별개의 연구용 기능. 여기의 결과로 예측 모델을 바꾸려면 새 실험으로 등록한 뒤 새 기간에서 검증 필요.</p>
</Help>
