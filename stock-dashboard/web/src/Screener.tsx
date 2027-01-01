import { useEffect, useRef, useState, type FormEvent } from 'react'
import { get, Refused, usePoll, type Cond, type Field, type Matched, type Period, type SavedCond, type Score, type ScreenPage, type Tested, type Verdict } from './api'
import { LineChart, ME, REF } from './charts'
import { mdk, pct, pp, tone, won } from './format'
import { Card, Fail, Fold, Help, Icon, Result, Seg, Tag, Wait } from './ui'

const REGIME = [['UP', '상승장'], ['SIDE', '횡보장'], ['DOWN', '하락장'], ['VOL_HI', '고변동 구간'], ['VOL_LO', '저변동 구간']] as const
const SAY: Record<Verdict, readonly ['ok' | '' | 'warn', string]> = {
  확인: ['ok', '열린 기간과 가린 기간 모두 기준 통과'], 미확인: ['', '두 기간 중 하나 이상 기준 미달'], '표본 부족': ['', '두 기간 중 하나 이상 30건 미만 또는 발생 시기 편중'], 약화: ['warn', '저장 후 성적의 방향이 반대'],
}
const OPS: Record<Field['kind'], readonly (readonly [Cond['op'], string])[]> = { num: [['>=', '이상'], ['<=', '이하']], since: [['<=', '내 있음'], ['>', '내 없음']], pick: [] }
const EXAMPLES: readonly (readonly [string, Cond[]])[] = [
  ['5일 급락', [{ f: 'ret_5', op: '<=', v: -10 }]], ['신고가와 거래 급증', [{ f: 'high52', op: '<=', v: 0 }, { f: 'value_surge', op: '>=', v: 2 }]],
  ['저PER·고ROE', [{ f: 'per', op: '<=', v: 10 }, { f: 'roe', op: '>=', v: 10 }]], ['외국인 매수 우위', [{ f: 'frgn_5', op: '>=', v: 10 }]]]
const MOST = 8, FIRST_ROWS = 15
const P_HELP = '실제 효과가 없는 조건에서도 이만큼 차이 나는 결과가 나올 확률'

/** 숫자는 쓰는 동안 빈칸일 수 있어 글자로 둔다 */
type Draft = { f: string; op: Cond['op']; v: string; picks: string[] }
type Shown = { asked: string; found: Matched; tested: Tested | null }
const draftOf = (c: Cond): Draft => Array.isArray(c.v) ? { f: c.f, op: c.op, v: '', picks: c.v } : { f: c.f, op: c.op, v: String(c.v), picks: [] }
const blank = (f: Field): Draft => ({ f: f.id, op: f.op, v: f.kind === 'pick' ? '' : String(f.start), picks: f.kind === 'pick' ? [String(f.start)] : [] })
const condOf = (d: Draft): Cond => d.op === 'in' ? { f: d.f, op: d.op, v: d.picks } : { f: d.f, op: d.op, v: Number(d.v) }
const post = <T,>(path: string, body: unknown) => get<T>(`/api/screen/${path}`, AbortSignal.timeout(30_000), { method: 'POST', body })
const failure = (e: unknown) => e instanceof Refused ? e.message : '서버 연결 끊김'
/** 종목을 보고 돌아와도 하던 자리에서 잇는다 */
let kept: { rows: Draft[]; shown: Shown | null } | null = null

export function ScreenerPage() {
  const got = usePoll<ScreenPage>('/api/screen', 300), d = got.data
  if (!d) return <Wait got={got} what="조건 검색 자료" />
  if (!d.as_of) return <p className="empty">조건 검색 자료 미수신 · 매일 밤 장 마감 자료로 생성</p>
  return <><Fail got={got} what="조건 검색 자료" /><Screener d={d} reload={got.retry} /></>
}

function Screener({ d, reload }: { d: ScreenPage; reload: () => void }) {
  const [rows, setRows] = useState<Draft[]>(() => kept?.rows ?? [blank(d.fields.find(f => f.id === 'ret_20')!)])
  const [shown, setShown] = useState<Shown | null>(() => kept?.shown?.found.as_of === d.as_of ? kept.shown : null), [busy, setBusy] = useState<'match' | 'test' | 'save' | null>(null), [failed, setFailed] = useState<string | null>(null)
  const result = useRef<HTMLDivElement>(null)
  useEffect(() => { kept = { rows, shown } }, [rows, shown])
  const field = (id: string) => d.fields.find(f => f.id === id)!
  const change = (i: number, next: Partial<Draft>) => setRows(rows.map((r, j) => j === i ? { ...r, ...next } : r))
  const work = async (kind: 'match' | 'test' | 'save', job: () => Promise<void>) => {
    setBusy(kind); setFailed(null)
    try { await job() } catch (e) { setFailed(failure(e)) }
    setBusy(null)
  }
  const find = (use: Draft[]) => work('match', async () => {
    const found = await post<Matched>('match', { conds: use.map(condOf) })
    setShown({ asked: JSON.stringify(use), found, tested: null })
    requestAnimationFrame(() => { const at = result.current; if (at && at.getBoundingClientRect().top > innerHeight - 160) at.scrollIntoView() })   // 휴대폰에서는 결과가 화면 아래에 생긴다
  })
  const fill = (conds: Cond[]) => { const next = conds.map(draftOf); setRows(next); void find(next) }
  const submit = (e: FormEvent) => { e.preventDefault(); void find(rows) }
  const test = () => work('test', async () => {
    const tested = await post<Tested>('test', { conds: shown!.found.conds })
    setShown({ ...shown!, found: { ...shown!.found, tested: true }, tested })
    reload()
  })
  const save = (name: string) => work('save', async () => {
    const { id } = await post<{ id: number }>('saved', { name, conds: shown!.found.conds })
    setShown({ ...shown!, found: { ...shown!.found, tested: true, saved: id }, tested: null })
    reload()
  })
  const show = (id: number) => work('save', async () => { await post(`saved/${id}`, { hidden: false }); reload() })
  const ready = rows.length > 0 && rows.every(r => r.op === 'in' ? r.picks.length : r.v.trim() !== '' && Number.isFinite(Number(r.v)))
  const moved = shown && shown.asked !== JSON.stringify(rows)
  const saved = shown?.found.saved ? d.saved.find(s => s.id === shown.found.saved) : undefined

  return <>
    <div className="pair">
      <Card className="bare" title="조건" sub={`${mdk(d.as_of!)} 장 마감 기준 · 예측 대상 종목`}>
        <form className="conds" onSubmit={submit}>
          {rows.map((r, i) => <Line key={i} r={r} f={field(r.f)} fields={d.fields} change={next => change(i, next)} drop={rows.length > 1 ? () => setRows(rows.filter((_, j) => j !== i)) : null} />)}
          <div className="tools">
            <button type="submit" className="lk main" disabled={!ready || busy !== null}>{busy === 'match' ? '조회 중' : '종목 조회'}</button>
            <button type="button" className="lk" disabled={rows.length >= MOST} onClick={() => setRows([...rows, blank(d.fields.find(f => f.cover && f.kind === 'num' && !rows.some(r => r.f === f.id))!)])}>조건 추가</button>
            {moved && <span className="note" role="status">조건 변경됨 · 아래는 변경 전 결과</span>}
          </div>
        </form>
        <div className="chips"><span className="faint">예시</span>{EXAMPLES.filter(([, c]) => c.every(x => field(x.f).cover)).map(([name, c]) => <button key={name} className="to" disabled={busy !== null} onClick={() => fill(c)}>{name}</button>)}</div>
        {failed && <p className="warnbar" role="alert">{failed}</p>}
      </Card>
      <SavedList d={d} on={saved?.id} pick={s => fill(s.conds)} />
    </div>
    {shown && <div ref={result}><Found key={shown.found.key} found={shown.found} /></div>}
    {shown && (saved ? <Record key={saved.id} s={saved} d={d} reload={reload} /> : shown.found.saved ? <Card title="숨긴 조건" sub="가린 기간 공개 완료"><button className="lk" disabled={busy !== null} onClick={() => void show(shown.found.saved!)}>저장 목록에 다시 표시</button></Card>
      : <Past d={d} shown={shown} busy={busy} test={() => void test()} save={name => void save(name)} />)}
    {d.past.length > 0 && <Fold title={`시험한 조건 ${d.tests}개`} id="screen-past"><div className="scroll"><table className="list text">
      <thead><tr><th>조건</th><th className="w1">자료 기준일</th><th className="num">판정 기간</th><th className="num">건수</th><th className="num">대상 평균 대비</th><th className="num" data-tip={P_HELP}>p값</th></tr></thead>
      <tbody>{d.past.map(p => <tr key={p.text.join()}><th><button className="to" disabled={busy !== null} onClick={() => fill(p.conds)}>{p.text.join(' · ')}</button>{p.saved && <> <Tag>저장</Tag></>}</th>
        <td className="w1">{mdk(p.as_of)}</td><td className="num">{p.h ? `${p.h}거래일` : '−'}</td><td className="num">{won(p.n)}</td><td className="num">{p.b === null ? '−' : <span className={tone(p.b)}>{pp(p.b)}</span>}</td><td className="num">{pv(p.p)}</td></tr>)}</tbody></table></div>
      {d.tests > d.past.length && <p className="note">최근 {d.past.length}개 표시</p>}</Fold>}
    <Rules d={d} />
  </>
}

const pv = (p: number | null | undefined) => p == null ? '−' : p < 0.0001 ? '< 0.0001' : p.toFixed(4)

function Line({ r, f, fields, change, drop }: { r: Draft; f: Field; fields: Field[]; change: (next: Partial<Draft>) => void; drop: (() => void) | null }) {
  const groups = [...new Set(fields.map(x => x.group))]
  return <fieldset><legend className="sr">조건 {f.name}</legend>
    <select aria-label="항목" value={r.f} onChange={e => change(blank(fields.find(x => x.id === e.target.value)!))}>
      {groups.map(g => <optgroup key={g} label={g}>{fields.filter(x => x.group === g).map(x => <option key={x.id} value={x.id} disabled={!x.cover}>{x.name}{x.cover ? '' : ' (자료 없음)'}</option>)}</optgroup>)}
    </select>
    {f.kind === 'pick' ? <div className="picks">{f.options.map(o => <label key={o} className="check"><input type="checkbox" checked={r.picks.includes(o)} onChange={e => change({ picks: e.target.checked ? [...r.picks, o] : r.picks.filter(x => x !== o) })} />{o}</label>)}</div>
      : <div className="how"><label className="val"><input type="number" step="any" inputMode="decimal" aria-label={`${f.name} 값`} value={r.v} onChange={e => change({ v: e.target.value })} min={f.kind === 'since' ? 0 : undefined} max={f.kind === 'since' ? 250 : undefined} required />{f.unit}</label>
        <Seg label="비교" items={OPS[f.kind]} value={r.op} pick={op => change({ op })} /></div>}
    {drop && <button type="button" className="icon" aria-label={`${f.name} 조건 삭제`} onClick={drop}><Icon name="close" /></button>}
    <small>{f.how}{f.cover !== null && f.cover < 0.95 && ` · 값이 있는 비율 ${Math.round(f.cover * 100)}%`}</small>
  </fieldset>
}

function SavedList({ d, on, pick }: { d: ScreenPage; on?: number; pick: (s: SavedCond) => void }) {
  return <Card className="bare" title="저장한 조건" sub={d.saved.length ? `${d.saved.length}개` : null}>
    {d.saved.length ? <ul className="moved tagged">{d.saved.map(s => <li key={s.id}><span><button className="to" aria-current={s.id === on ? 'true' : undefined} onClick={() => pick(s)}><b>{s.name}</b></button> <Tag kind={SAY[s.state][0]}>{s.state}</Tag></span>
      <span className="faint">{s.live ? `해당 ${s.live.now}종목` : '다음 거래일부터 기록'}</span><small>{s.text.join(' · ')}</small></li>)}</ul>
      : <p className="empty">저장한 조건 없음 · 과거 성적 조회 후 저장 가능</p>}
  </Card>
}

function Found({ found: r }: { found: Matched }) {
  const [all, setAll] = useState(false), rows = all ? r.rows : r.rows.slice(0, FIRST_ROWS)
  const cell = (v: number | string | null, c: Matched['columns'][number]) => v === null ? (c.kind === 'since' ? '없음' : '−') : typeof v === 'string' ? v : c.kind === 'since' ? (v ? `${v}거래일 전` : '당일')
    : `${v.toLocaleString('ko-KR', { minimumFractionDigits: c.unit === '%' ? 2 : 0, maximumFractionDigits: c.unit !== '%' && Math.abs(v) >= 100 ? 0 : 2 }).replace('-', '−')}${c.unit}`
  return <Card title={`해당 종목 ${won(r.total)}개`} sub={`대상 ${won(r.of)}종목 중 · ${mdk(r.as_of)} 장 마감 기준`}>
    <p className="note" role="status">{r.text.join(' · ')}</p>
    {r.total ? <div className="scroll"><table className="list"><thead><tr><th>종목</th><th>등락률</th><th>해당 기간</th>{r.columns.map((c, i) => <th key={c.f} className={i > 1 ? 'w1' : ''}>{c.name}</th>)}</tr></thead>
      <tbody>{rows.map(x => <tr key={x.symbol}><th><a href={`#/stock/${x.symbol}`}>{x.name}</a> <small>{x.symbol}</small></th><td className={tone(x.change)}>{x.change === null ? '−' : pct(x.change)}</td><td>{x.fresh ? <Tag kind="ok">신규</Tag> : `${x.days}거래일째`}</td>
        {x.values.map((v, i) => <td key={i} className={i > 1 ? 'w1' : ''}>{cell(v, r.columns[i]!)}</td>)}</tr>)}</tbody></table></div> : <p className="empty">해당 종목 없음</p>}
    {!all && r.rows.length > FIRST_ROWS && <button className="lk" onClick={() => setAll(true)}>{r.rows.length - FIRST_ROWS}종목 더 보기</button>}
    {all && r.total > r.rows.length && <p className="note">신규와 시가총액 순으로 {r.rows.length}종목까지 표시</p>}
  </Card>
}

/** 저장하기 전의 성적. 볼 때마다 시험한 수에 들어가므로 누르기 전에 알린다 */
function Past({ d, shown: { found, tested: t }, busy, test, save }: { d: ScreenPage; shown: Shown; busy: string | null; test: () => void; save: (name: string) => void }) {
  const [name, setName] = useState<string | null>(null)
  if (d.locked) return <Card title="과거 성적"><p className="empty">예측 모델 실험 등록 후 공개 · 같은 기간의 성적을 먼저 보면 실험 결과의 신뢰도 하락</p></Card>
  if (!t) return <Card title="과거 성적" sub={`지금까지 ${d.tests}개 시험`}>
    <p className="note">{found.tested ? '이미 시험한 조건 · 다시 조회해도 시험 수 유지' : `조회 시 시험한 조건 ${d.tests + 1}개로 집계 · 많이 시험할수록 확인 기준 강화`}</p>
    <button className="lk" disabled={busy !== null} onClick={test}>{busy === 'test' ? '계산 중' : '과거 성적 조회'}</button></Card>
  const best = t.open.rows.find(r => r.h === t.h)
  return <Card title="과거 성적" sub={t.open.first && `${full(t.open.first)}~${full(t.open.last!)} · 이후 ${d.rules.sealed}거래일은 가림`} right={<span className="sub">지금까지 {t.tests}개 시험</span>}>
    <Judge best={best} passed={t.passed} level={t.level} least={d.rules.least} />
    <Scores p={t.open} h={t.h} least={d.rules.least} />
    {name === null ? <button className="lk" onClick={() => setName('')}>조건 저장</button>
      : <form className="keep" onSubmit={e => { e.preventDefault(); save(name) }}>
        <p className="note"><b>저장 시 가린 {d.rules.sealed}거래일 공개.</b> 한 번만 가능하며 취소 불가 · 이후 성적은 저장일부터 새로 쌓인 자료로만 집계</p>
        <div className="tools"><input type="search" aria-label="조건 이름" placeholder="조건 이름" maxLength={40} value={name} onChange={e => setName(e.target.value)} autoFocus />
          <button type="submit" className="lk main" disabled={!name.trim() || busy !== null}>{busy === 'save' ? '저장 중' : '저장 및 공개'}</button><button type="button" className="lk" onClick={() => setName(null)}>취소</button></div></form>}
  </Card>
}

function Judge({ best, passed, level, least }: { best?: Score; passed: boolean; level: number; least: number }) {
  if (!best) return <p className="note">판정 불가 · 1·5·20거래일 모두 {least}건 미만 또는 발생 시기 편중</p>
  return <div className="strip"><Result ok={passed} words={['열린 기간 기준 통과', '열린 기간 기준 미달', '']} /><span>{best.h}거래일 보유 · 대상 평균 대비 <b className={tone(best.b)}>{pp(best.b!)}</b> ±{(best.se! * 196).toFixed(2)}</span>
    <span><span data-tip={P_HELP} tabIndex={0}>p값</span> {pv(best.p)} · 기준 {pv(level)}</span></div>
}

const full = (d: string) => `${d.slice(0, 4)}.${+d.slice(5, 7)}.${+d.slice(8, 10)}`

function Scores({ p, h, least }: { p: Period; h: number | null; least: number }) {
  const shut = Math.max(...p.rows.map(r => r.shut)), at = p.rows.find(r => r.h === h && r.regimes)
  return <>
    <div className="scroll"><table className="list"><thead><tr><th>보유 기간</th><th>건수</th><th data-tip="다음 거래일 시가 매수, 보유 기간 마지막 날 종가 매도. 비용 0.43% 차감">평균 수익률</th><th data-tip="비용 차감 전, 같은 날 매수·매도한 코스피와의 차이" className="w1">코스피 대비</th>
      <th data-tip="비용 차감 전, 같은 날 예측 대상 전 종목 평균과의 차이. 판정에 쓰는 값">대상 평균 대비</th><th data-tip="비용을 빼고 이익인 비율. 괄호는 대상 전 종목" className="w1">이익 비율</th><th data-tip="보유 중 가장 낮은 가격까지의 손실 평균" className="w1">보유 중 최저</th></tr></thead>
      <tbody>{p.rows.map(r => <tr key={r.h} className={r.h === h ? 'on' : ''}><th>{r.h}거래일</th><td>{won(r.n)}</td>{r.net === undefined ? <td colSpan={5} className="faint">{least}건 미만 · 성적 미표시</td>
        : <><td className={tone(r.net)}>{pct(r.net)}</td><td className={`w1 ${tone(r.kospi)}`}>{pp(r.kospi!)}</td><td><b className={tone(r.b)}>{pp(r.b!)}</b>{r.se != null && <small> ±{(r.se * 196).toFixed(2)}</small>}</td>
          <td className="w1">{Math.round(r.win! * 100)}% <small>({Math.round(r.base_win! * 100)}%)</small></td><td className="w1">{pct(r.low!)}</td></>}</tr>)}</tbody></table></div>
    {shut > 0 && <p className="note">시가 매수 불가 {shut}건 제외 · 최대 상승폭으로 시작 또는 거래정지</p>}
    {(p.path || at) && <div className="pair half">
      {p.path && <div><h3>발생 후 평균 수익률<span className="sub">{won(p.path.n)}건 · 비용 차감 전</span></h3>
        <LineChart days={p.path.mine.map((_, i) => String(i))} named={d => `${d}거래일`} series={[{ name: '대상 평균', color: REF, values: p.path.all }, { name: '이 조건', color: ME, values: p.path.mine, bold: true }]} height={220} label="조건 발생 뒤 60거래일 동안의 평균 수익률" format={v => pct(v, 1)} /></div>}
      {at && <div><h3>시장 상황별<span className="sub">{at.h}거래일 보유 · 대상 평균 대비</span></h3>
        <table><tbody>{REGIME.map(([k, name]) => { const r = at.regimes![k]!; return <tr key={k}><th>{name}</th><td>{won(r.n)}건</td><td>{r.b === undefined ? <span className="faint">{least}건 미만</span> : <><b className={tone(r.b)}>{pp(r.b)}</b>{r.se != null && <small> ±{(r.se * 196).toFixed(2)}</small>}</>}</td></tr> })}</tbody></table></div>}
    </div>}
  </>
}

/** 저장한 조건의 성적. 앞의 두 기간은 저장한 순간 그대로다 */
function Record({ s, d, reload }: { s: SavedCond; d: ScreenPage; reload: () => void }) {
  const [view, setView] = useState<'open' | 'seal' | 'live'>('seal'), [name, setName] = useState<string | null>(null), [failed, setFailed] = useState<string | null>(null)
  const edit = async (body: { name?: string; hidden?: boolean }) => {
    try { await post(`saved/${s.id}`, body); setName(null); setFailed(null); reload() } catch (e) { setFailed(failure(e)) }
  }
  const p = view === 'live' ? s.live : s[view], now = s.live?.rows.find(r => r.h === s.h)
  const cell = (n: number, b: number | null | undefined, v: number | null | undefined, need: number | null) => <><td>{won(n)}</td><td>{b == null ? <span className="faint">{n < d.rules.least ? `${d.rules.least}건 미만` : '판정 불가'}</span> : <b className={tone(b)}>{pp(b)}</b>}</td>
    <td className="w1">{need === null ? '−' : `${pv(v)} / ${pv(need)}`}</td><td>{need === null ? (b == null || s.b === null ? '−' : b * s.b > 0 ? '방향 유지' : '방향 반대') : v == null ? '−' : <Result ok={v < need && (b === s.b || b! * s.b! > 0)} />}</td></>
  return <Card title={s.name} sub={`${full(s.as_of)} 저장 · 당시 ${s.tests}개 시험, ${s.seq}번째 공개`} right={<Tag kind={SAY[s.state][0]}>{s.state}</Tag>}>
    <p className="note">{SAY[s.state][1]} · {s.h}거래일 보유 기준{s.state === '확인' && s.b! < 0 && ' · 대상 평균보다 낮은 방향'}{s.state === '확인' && ' · 통계 결과로 이후 수익 미보장, 예측 모델에 자동 반영 안 함'}</p>
    <div className="scroll"><table className="list"><thead><tr><th>기간</th><th>건수</th><th>대상 평균 대비</th><th className="w1" data-tip={P_HELP}>p값 / 기준</th><th>결과</th></tr></thead><tbody>
      <tr><th>열린 기간 <small>{s.open.first && `${full(s.open.first)}~${full(s.open.last!)}`}</small></th>{cell(s.n, s.b, s.p, s.level)}</tr>
      <tr><th>가린 기간 <small>{full(s.seal_from)}~{full(s.as_of)}</small></th>{cell(s.seal_n, s.seal_b, s.seal_p, s.seal_level)}</tr>
      <tr><th>저장 후 <small>{s.live ? `${s.live.days}거래일` : '다음 거래일부터'}</small></th>{cell(now?.n ?? 0, now?.b, null, null)}</tr></tbody></table></div>
    <div className="tools"><Seg label="기간" items={[['open', '열린 기간'], ['seal', '가린 기간'], ['live', '저장 후']] as const} value={view} pick={setView} />
      <span className="end"><button className="lk" onClick={() => setName(name === null ? s.name : null)}>이름 변경</button><button className="lk" onClick={() => void edit({ hidden: true })}>숨기기</button></span></div>
    {name !== null && <form className="tools" onSubmit={e => { e.preventDefault(); void edit({ name }) }}><input type="search" aria-label="새 이름" maxLength={40} value={name} onChange={e => setName(e.target.value)} autoFocus /><button type="submit" className="lk" disabled={!name.trim()}>확인</button></form>}
    {failed && <p className="warnbar" role="alert">{failed}</p>}
    {p ? <Scores key={view} p={p} h={s.h} least={d.rules.least} /> : <p className="empty">저장 후 성적은 다음 거래일부터 집계</p>}
  </Card>
}

const Rules = ({ d: { rules: r, level, tests, opened, hidden, from } }: { d: ScreenPage }) => <Help>
  <p>매매 가정: 장 마감 자료로 조건 충족 → 다음 거래일 시가 매수 → 1·5·20·60거래일째 종가 매도. 비용 왕복 {(r.cost * 100).toFixed(2)}%. 상장폐지 종목은 마지막 종가로 매도.</p>
  <p>건수: 같은 종목이 {r.gap}거래일 안에 다시 해당하면 한 건. 보유 기간이 겹치는 건 제외. {r.least}건 미만은 건수만 표시.</p>
  <p>판정: 같은 날 예측 대상 전 종목 평균과의 차이 기준. 1·5·20거래일 중 가장 뚜렷한 기간 사용. 60거래일은 가린 기간에 겹치지 않는 구간이 부족해 판정 제외.</p>
  <p>확인 기준: 열린 기간 p값 {r.level} ÷ ({r.judged.length} × 시험한 조건 수), 가린 기간 p값 {r.level} ÷ 공개 순번, 두 기간의 방향 일치. 현재 {tests}개 시험으로 열린 기간 기준 {pv(level)}. 문턱만 바꾼 조건도 별도 1개로 집계.</p>
  <p>가린 기간: 마지막 {r.sealed}거래일. 조건 저장 시 한 번만 공개. 지금까지 {opened}번 공개{hidden > 0 && `, 숨긴 조건 ${hidden}개 포함`}. 저장 후 성적은 매일 밤 기록한 해당 종목으로만 집계.</p>
  <p>자료: {from && full(from)}부터. 재무 값은 공시 다음 거래일부터, 정정된 보고서는 정정일부터 사용. 은행·보험·증권 등 금융업은 재무 자료 없음. 업종은 현재 분류를 과거에도 사용.</p>
</Help>
