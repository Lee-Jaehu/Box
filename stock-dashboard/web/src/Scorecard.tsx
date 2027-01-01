import type { Model, Scorecard } from './api'
import { LineChart, ME, WeeklyChart } from './charts'
import { Goals } from './forecast'
import { hm, md, mdk, pct, pp, tone } from './format'
import { ic } from './Model'
import { CalibrationChart } from './modelCharts'
import { Card, Help, Kpi, Result, Table, Tag } from './ui'

const STAGE: { [k: string]: string } = { OBSERVE: '성과 검증 중', PAPER: '모의투자', SMALL: '소액 실전', AUTO: '자동매매', RETIRED: '사용 중지' }
const FLAG: { [k: string]: string } = { ic: '종목 순위 예측 실패', brier: '확률 정확도가 평소 확률보다 낮음', slope: '확률 차이가 실제 차이로 이어지지 않음', cover: '가격 범위 적중률이 75~85%를 벗어남' }
const err = (v: number | null, unit: string, scale = 100) => v === null ? '오차 집계 중' : `오차 ±${(v * scale).toFixed(scale === 1 ? 3 : 1)}${unit}`
const EMPTY = <p className="empty">평가 결과 없음 · 예측 후 5거래일에 집계</p>
/** 오차보다 큰 차이일 때만 좋고 나쁨을 말한다 */
const judge = (v: number | null, e: number | null) => (v === null || e === null || Math.abs(v) < e ? null : v > 0)

/** 투자 판단에 쓰는 화면. 과거 예측이 얼마나 맞았고, 그래서 얼마나 믿을 수 있나 */
export function ScorecardPage({ data: d, model, pick }: { data: Scorecard; model: Model | null; pick: (v: string) => void }) {
  const p = d.progress, s = d.signals, l = d.live
  if (!d.version || !p || !s || !l) return EMPTY
  const days = p.checks.find(c => c.id === 'days')!, odd = model?.live?.odd ?? []
  const words: [string, string, string] = ['양호', '미달', '판단 보류']
  const rows: { name: string; how: string; now: string; need: string; ok: boolean | null; words?: [string, string, string] }[] = [
    { name: '선정 종목 수익', how: '비용을 뺀 한 번 거래의 평균 수익률이 오차보다 큰지', now: s.net === null ? '집계 전' : `${pct(s.net)} ±${s.net_err === null ? '−' : `${(s.net_err * 100).toFixed(1)}%p`}`, need: '0% 초과', ok: judge(s.net, s.net_err) },
    { name: '확률 정확도', how: '늘 평소 확률을 말하는 것과 비교한 정확도', now: l.gain === null ? '집계 전' : `평소 대비 ${pct(l.gain)}`, need: '0% 초과', ok: judge(l.gain, l.gain_err) },
    { name: '종목 순위', how: '예측 순위와 실제 수익 순위의 상관 (IC). 1에 가까울수록 정확', now: l.ic === null ? '집계 전' : ic(l.ic), need: '0 초과', ok: judge(l.ic, l.ic_err) },
    { name: '가격 범위', how: '80% 범위에 실제 종가가 들어온 비율', now: l.cover === null ? '집계 전' : `${(l.cover * 100).toFixed(0)}%`, need: '75~85%', ok: l.cover === null || l.days < 20 ? null : l.cover >= 0.75 && l.cover <= 0.85 },
    { name: '모델 검증', how: '과거 자료로 한 사전 검증의 통과 여부', now: model ? (model.status === 'PASSED' ? '통과' : '미통과') : '−', need: '통과', ok: model ? model.status === 'PASSED' : null },
    { name: '입력 자료', how: '학습 때와 분포가 달라진 입력의 수', now: model?.live ? (odd.length ? `변화 ${odd.length}개` : '변화 없음') : '−', need: '변화 없음', ok: model?.live ? !odd.length : null },
    { name: '표본', how: '장 시작 전에 저장한 예측의 거래일 수', now: `${days.value}거래일 · ${s.n}건`, need: `${days.need}거래일`, ok: days.ok ? true : null, words: ['충족', '부족', '부족'] }]
  return <>
    {l.flags.length > 0 && <p className="warnbar" role="alert"><b>예측 성능 저하</b> 최근 {l.days}거래일 · {l.flags.map(f => FLAG[f]).join(', ')}</p>}
    <section className="card bare">
      <div className="head"><div><h2>모델 선정 종목 성과</h2><span className="sub">{mdk(p.first)}부터 {l.days}거래일 집계 · {STAGE[d.stage!]}</span></div>{d.versions.length > 1 && <Version d={d} pick={pick} />}</div>
      <div className="kpi">
        <Kpi label="평균 수익률 · 비용 차감" value={s.net === null ? '−' : pct(s.net)} tone={tone(s.net)}>{s.net === null ? '집계 전' : err(s.net_err, '%p')}</Kpi>
        <Kpi label="코스피 대비" value={s.net === null || s.kospi === null ? '−' : pp(s.net - s.kospi)} tone={s.net === null || s.kospi === null ? '' : tone(s.net - s.kospi)}>{s.kospi !== null && `같은 기간 코스피 ${pct(s.kospi)}`}</Kpi>
        <Kpi label="적중률" value={s.n ? `${(s.hits / s.n * 100).toFixed(1)}%` : '−'}>{s.n > 0 && `평소 ${(s.base! * 100).toFixed(0)}% · ${err(s.hit_err, '%p')}`}</Kpi>
        <Kpi label="가격 범위 적중률" value={l.cover === null ? '−' : `${(l.cover * 100).toFixed(0)}%`}>목표 80%</Kpi>
      </div>
      <Help>선정 종목을 당일 시가에 매수해 5거래일째 종가에 매도했다고 가정한 값으로 실제 거래가 아닙니다. 적중은 비용을 뺀 수익이 0보다 큰 경우입니다. 코스피는 종목별로 같은 기간을 비교합니다.</Help>
    </section>
    <div className="g2">
      <Card title="예측 신뢰도" right={<a className="more" href="#/model">모델 검증</a>}>
        <div className="scroll"><table className="cond"><thead><tr><th>항목</th><th>결과</th><th className="w1">기준</th><th>판정</th></tr></thead>
          <tbody>{rows.map(r => <tr key={r.name}><th data-tip={r.how} tabIndex={0}>{r.name}</th><td>{r.now}</td><td className="w1">{r.need}</td><td><Result ok={r.ok} words={r.words ?? words} /></td></tr>)}</tbody></table></div>
        <p className="note">판단 보류 · 차이가 오차보다 작거나 표본 부족</p>
      </Card>
      <div className="stack"><Card title="선정 종목 주간 수익률" sub="막대 선정 종목 · 선 코스피">
        {s.weekly.length ? <><WeeklyChart weeks={s.weekly} who="선정 종목" />
          <Table head={['매수 주간', '종목', '평균', '코스피']} rows={s.weekly.map(w => [`${md(w.from)}~${md(w.to)}`, `${w.n}건`, pct(w.mine), pct(w.kospi)])} /></> : <p className="empty">집계 전</p>}
      </Card>
      <Card title="예측 확률과 실제 비율" sub="전 종목 · 대각선에 가까울수록 정확">
        {l.deciles.length ? <><CalibrationChart rows={l.deciles} />
          <Table head={['예측', '실제', '오차', '건수']} rows={l.deciles.map(x => [`${(x.pred * 100).toFixed(1)}%`, `${(x.real * 100).toFixed(1)}%`, `±${(x.se * 196).toFixed(1)}%p`, x.n.toLocaleString('ko-KR')])} /></>
          : <p className="empty">집계 {l.days}거래일 · 최소 20거래일 필요</p>}
      </Card></div>
    </div>
    <p className="note">예측 기록 확정 07:50 · 이후 수정 불가 · <a href="#/records">예측 기록</a></p>
  </>
}

const Version = ({ d, pick }: { d: Scorecard; pick: (v: string) => void }) =>
  <label className="date">모델 버전<select value={d.version!} onChange={e => pick(e.target.value)}>{d.versions.map(v => <option key={v}>{v}</option>)}</select></label>

/** 관찰 조건과 저장 기록을 확인하는 관리 화면 */
export function RecordsPage({ data: d, pick }: { data: Scorecard; pick: (v: string) => void }) {
  const p = d.progress, l = d.live
  if (!d.version || !p || !l) return <p className="empty">저장된 예측 없음 · 모델 검증 통과 후 매일 21:00 저장</p>
  return <>
    <section className="card bare slim"><h2>{d.version}</h2><span className="sub">{STAGE[d.stage!]} · {mdk(p.first)}부터 저장 · {l.days}거래일 집계</span>{d.versions.length > 1 && <Version d={d} pick={pick} />}</section>
    <div className="g2">
      <Card title={d.stage === 'OBSERVE' ? '모의투자 전환 조건' : '검증 단계 조건'} sub={`${p.checks.filter(c => c.ok).length}/${p.checks.length} 충족`}>
        <Goals checks={p.checks} />
        {p.missing.length > 0 && <p className="note">저장 누락 · {p.missing.map(md).join(', ')}</p>}
        {p.wrong.length > 0 && <p className="note old">재계산 불일치 · {p.wrong.map(md).join(', ')}</p>}
        <p className="note">기록의 신뢰성 기준으로 수익 조건은 미포함{p.ready && d.stage === 'OBSERVE' && ' · 모의투자 기능 미구현'}</p>
      </Card>
      <Card title="일별 순위 상관 (IC)" sub="전 종목">
        {l.daily.length > 1 ? <><LineChart days={l.daily.map(x => x.d)} height={200} label="일별 IC" format={ic} refLine={{ v: 0, name: '우연' }} series={[{ name: '', color: ME, values: l.daily.map(x => x.ic), bold: true }]} />
          <p className="note">평균 {ic(l.ic!)} · {err(l.ic_err, '', 1)}{l.ic_err !== null && ` · ${Math.abs(l.ic!) > l.ic_err ? '유의함' : '유의하지 않음'}`}</p></> : <p className="empty">집계 2거래일 필요</p>}
      </Card>
    </div>
    <Card title="저장 기록" sub="최근 40거래일">
      <div className="scroll tall"><table className="log"><thead><tr><th>거래일</th><th>저장</th><th>종목</th><th>선정</th><th>해시</th><th>메일</th><th>재계산</th><th>집계</th></tr></thead>
        <tbody>{p.records.map(r => <tr key={r.d}><th>{md(r.d)}</th>{r.saved_at === null ? <td colSpan={7}><Tag kind="warn">저장 누락</Tag></td> : <>
          <td>{md(r.saved_at)} {hm(r.saved_at)}{!r.on_time && <span className="old"> 지연</span>}</td><td>{r.rows!.toLocaleString('ko-KR')}</td><td>{r.candidates}</td><td><code>{r.digest ?? '−'}</code></td>
          <td>{r.emailed ? '발송' : '−'}</td><td>{r.same === null ? '대기' : r.same ? '일치' : <span className="old">불일치</span>}</td><td>{r.scored ? '완료' : '대기'}</td></>}</tr>)}</tbody></table></div>
      <Help title="해시란">예측 전체를 줄인 값입니다. 메일에 남은 값과 같으면 저장 후 변경되지 않은 기록입니다. 확정 시각은 07:50입니다.</Help>
    </Card>
  </>
}
