import type { Scorecard } from './api'
import { LineChart, WeeklyChart } from './charts'
import { Goals } from './forecast'
import { hm, md, mdk, pct, tone } from './format'
import { ic } from './Model'
import { CalibrationChart } from './modelCharts'
import { Term } from './terms'
import { Card, Kpi, Table, Tag } from './ui'

const STAGE: { [k: string]: string } = { OBSERVE: '관찰', PAPER: '모의', SMALL: '소액 실전', AUTO: '자동', RETIRED: '사용 안 함' }
const FLAG: { [k: string]: string } = { ic: '예측 순위가 실제와 맞지 않아요', brier: '평소 확률로 찍는 것보다 못해요', slope: '확률 차이가 실제 차이로 이어지지 않아요', cover: '가격 범위에 들어온 비율이 75~85% 밖이에요' }
const err = (v: number | null, unit: string, scale = 100) => v === null ? '오차는 거래일이 더 모이면 나와요' : `오차 ±${(v * scale).toFixed(scale === 1 ? 3 : 1)}${unit}`

export function ScorecardPage({ data: d, pick }: { data: Scorecard; pick: (v: string) => void }) {
  const p = d.progress, s = d.signals, l = d.live
  if (!d.version || !p || !s || !l) return <section className="card"><p className="empty">아직 저장한 예측이 없어요. 매일 예측을 저장하고 5거래일 뒤에 채점하면 여기에 성적이 쌓여요.</p></section>
  const observing = d.stage === 'OBSERVE'
  return <>
    <section className="card slim"><h2>{d.version}, {STAGE[d.stage!]} 단계</h2><span className="bar" />
      <span className="sub">{mdk(p.first)}부터 저장, {l.days}거래일 채점</span>
      {d.versions.length > 1 && <label className="date">버전<select value={d.version} onChange={e => pick(e.target.value)}>{d.versions.map(v => <option key={v}>{v}</option>)}</select></label>}</section>
    {l.flags.length > 0 && <p className="warnbar" role="alert">최근 {l.days}거래일: {l.flags.map(f => FLAG[f]).join(', ')}.</p>}
    <section className="card"><div className="kpi">
      <Kpi label="선정 종목을 샀다면, 한 번 평균" value={s.net === null ? '−' : pct(s.net)} tone={tone(s.net)}><Tag>{s.net === null ? '채점한 종목이 없어요' : `비용 뺀 값, ${err(s.net_err, '%p')}`}</Tag></Kpi>
      <Kpi label="같은 기간 코스피" value={s.kospi === null ? '−' : pct(s.kospi)} tone={tone(s.kospi)}>{s.net !== null && s.kospi !== null && <Tag>선정 종목이 코스피보다 {pct(s.net - s.kospi).replace('%', '%p')}</Tag>}</Kpi>
      <Kpi label="적중률" value={s.n ? `${(s.hits / s.n * 100).toFixed(1)}%` : '−'}>{s.n > 0 && <Tag>평소 {(s.base! * 100).toFixed(0)}%, {err(s.hit_err, '%p')}</Tag>}</Kpi>
      <Kpi label="순위를 맞힌 정도 (IC)" value={l.ic === null ? '−' : ic(l.ic)}>{l.ic !== null && <Tag>전 종목, {err(l.ic_err, '', 1)}</Tag>}</Kpi>
    </div>
      {s.n > 0 && <p className="note">모델이 고른 {s.n}건 중 {s.hits}건이 5거래일째 종가에 비용을 넘겼어요. 실제로 산 것이 아니라 샀다고 보고 계산한 값이에요. 코스피는 종목마다 같은 날 시가에 사서 같은 날 종가에 판 수익이에요.</p>}</section>

    <div className="g2">
      <Card title={observing ? '모의투자로 넘어가려면' : '관찰 단계 조건'} sub={p.ready ? '모두 채웠어요' : `4개 중 ${p.checks.filter(c => c.ok).length}개 채움`}>
        <Goals checks={p.checks} />
        {p.missing.length > 0 && <p className="note">저장하지 못한 날: {p.missing.map(md).join(', ')}</p>}
        {p.wrong.length > 0 && <p className="note">다시 계산하니 달랐던 날: {p.wrong.map(md).join(', ')}</p>}
        <p className="note">{p.ready && observing ? '모의투자 기능은 아직 준비 중이에요. 그동안에도 예측은 계속 쌓여요.' : '이 조건은 수익이 아니라 기록이 믿을 만한지 봐요. 수익은 모의투자에서 다시 확인해요.'}</p>
      </Card>
      <Card title="선정 종목의 주별 수익" sub="선정 종목 vs 코스피" right={<span className="sub">막대는 선정 종목, 가로선은 코스피</span>}>
        {s.weekly.length ? <><WeeklyChart weeks={s.weekly} who="선정 종목" />
          <Table title="숫자로 보기" head={['산 주', '종목', '평균', '코스피']} rows={s.weekly.map(w => [`${md(w.from)}~${md(w.to)}`, `${w.n}건`, pct(w.mine), pct(w.kospi)])} /></>
          : <p className="empty">첫 선정 종목을 채점하면 보여드려요.</p>}
      </Card>
      <Card title="날마다의 예측력" sub="전 종목 IC, 0보다 높아야 좋아요">
        {l.daily.length > 1 ? <><LineChart days={l.daily.map(x => x.d)} height={200} label="날마다의 IC" format={ic} refLine={{ v: 0, name: '우연' }}
          series={[{ name: '', color: '#5546D6', values: l.daily.map(x => x.ic), bold: true }]} />
          <p className="note">하루하루는 크게 흔들려요. 평균 {ic(l.ic!)}{l.ic_err !== null && (Math.abs(l.ic!) > l.ic_err ? '이고, 오차보다 커요.' : '이고, 아직 우연과 구별되지 않아요.')}</p></>
          : <p className="empty">이틀을 채점하면 보여드려요.</p>}
      </Card>
      <Card title="예측 정확도" sub="예측 확률 vs 실제 비율, 전 종목">
        {l.deciles.length ? <><CalibrationChart rows={l.deciles} />
          <p className="note">{l.gain_err === null || Math.abs(l.gain!) < l.gain_err ? `평소 확률로 찍는 것과 비교하면 ${pct(l.gain!)}인데 오차가 ±${(l.gain_err! * 100).toFixed(2)}%p라 아직 차이를 알 수 없어요.`
            : l.gain! > 0 ? `평소 확률로 찍는 것보다 ${(l.gain! * 100).toFixed(2)}% 정확해요.` : `평소 확률로 찍는 것보다 ${(-l.gain! * 100).toFixed(2)}% 못해요.`} 가격 범위에는 {(l.cover! * 100).toFixed(0)}%가 들어왔어요 (목표 80%).</p>
          <Table title="묶음별로 보기" head={['예측', '실제', '오차', '건수']} rows={l.deciles.map(x => [`${(x.pred * 100).toFixed(1)}%`, `${(x.real * 100).toFixed(1)}%`, `±${(x.se * 196).toFixed(1)}%p`, x.n.toLocaleString('ko-KR')])} /></>
          : <p className="empty">20거래일을 채점하면 보여드려요. 지금은 {l.days}일이에요.</p>}
      </Card>
    </div>
    <Card title="저장 기록" sub="최근 40거래일">
      <div className="scroll tall"><table className="log"><thead><tr><th>거래일</th><th>저장</th><th>종목</th><th>선정</th><th>해시</th><th>메일</th><th>재계산</th><th>채점</th></tr></thead>
        <tbody>{p.records.map(r => <tr key={r.d}><th>{md(r.d)}</th>{r.saved_at === null ? <td colSpan={7}>저장하지 못했어요</td> : <>
          <td>{md(r.saved_at)} {hm(r.saved_at)}{!r.on_time && ' (늦음)'}</td><td>{r.rows!.toLocaleString('ko-KR')}</td><td>{r.candidates}</td><td><code>{r.digest ?? '−'}</code></td>
          <td>{r.emailed ? '보냄' : '−'}</td><td>{r.same === null ? '아직' : r.same ? '같음' : '다름'}</td><td>{r.scored ? '끝남' : '아직'}</td></>}</tr>)}</tbody></table></div>
      <p className="note">저장한 예측은 07:50에 잠그고 그 뒤에는 고칠 수 없어요. 해시는 예측 전체를 짧게 줄인 값이라, 메일에 남은 값과 같으면 나중에 바꾸지 않았다는 증거가 돼요.</p>
    </Card>
    <p className="note">실제로 사고판 <Term id="take" />·<Term id="cut" /> 횟수와 실제 비용은 모의투자부터 나와요.</p>
  </>
}
