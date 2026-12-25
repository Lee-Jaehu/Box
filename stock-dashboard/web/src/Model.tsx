import type { Check, Model, Shown } from './api'
import { factorLink, MarkTag } from './Factors'
import { Lean } from './forecast'
import { CalibrationChart, FoldChart, NeedChart } from './modelCharts'
import { mdk, pct as signed } from './format'
import { Card, Help, Kpi, Result as Pass, Table, Tag } from './ui'

/** 이 화면은 용어 표시와 상관없이 기본 용어만 쓴다 (docs/03) */
const PRE: Record<string, string> = { LEAK: '미래 정보 유입 없음', SHUFFLE: '무작위 정답 예측 불가', REPEAT: '반복 학습 결과 일치', RULE: '매매 규칙과 자료 일치' }
const TECH: Record<string, string> = { input: '입력 누락 없음', repeat: '반복 학습 결과 일치', file: '파일 무결성', like: '이전 모델과 순위 유사' }
export const half = (name: string) => `${name.slice(2, 4)}${name.endsWith('H1') ? '상' : '하'}`
export const ic = (v: number) => v.toFixed(3).replace('-', '−')
const ym = (d: string) => `${d.slice(2, 4)}.${+d.slice(5, 7)}`

const RULES: Record<string, { name: string; how: string; now: (c: Check) => string; need: string }> = {
  ic: { name: '순위 상관 (IC)', how: '예측 순위와 실제 수익 순위의 일별 상관. t는 우연과의 거리', now: c => `${ic(c.value!)}, t ${c.t!.toFixed(1)}`, need: '0 초과, t 2 이상' },
  brier: { name: '확률 정확도 (Brier)', how: '늘 같은 확률을 말하는 것보다 오차가 작은 정도', now: c => signed(c.value!), need: '0% 초과' },
  folds: { name: '유효 구간 비율', how: '반기 8개 중 IC가 0보다 높은 구간', now: c => `${Math.round(c.value! * 100)}%`, need: '60% 이상' },
  dsr: { name: '우연 배제 확률 (DSR)', how: '실험 횟수, 기간, 수익의 치우침을 반영한 확률', now: c => c.value!.toFixed(2), need: '0.95 이상' },
  loss: { name: '타 기간 손실 확률', how: '기간을 반으로 나누는 12,870가지 방법마다, 한쪽에서 고른 1등이 나머지 절반에서 손실을 낸 비율', now: c => `${(c.value! * 100).toFixed(1)}%`, need: '5% 이하' },
  trips: { name: '거래 횟수', how: '매수와 매도를 한 번으로 계산', now: c => `${c.value!.toLocaleString('ko-KR')}회`, need: '100회 이상' },
  slip2: { name: '체결 비용 2배 수익률', how: '체결 오차가 두 배일 때 비용을 뺀 평균 수익률', now: c => signed(c.value!), need: '0% 초과' },
}

export function ModelPage({ data: d }: { data: Model }) {
  return <>
    <Headline d={d} />
    {d.retrain_failed && <p className="warnbar" role="alert"><b>{d.retrain_failed.id} 재학습 점검 실패</b> {d.retrain_failed.failed.map(f => TECH[f] ?? f).join(', ')} · 신규 매수 제외 중</p>}
    {d.shown ? <Result d={d} s={d.shown} /> : <Before d={d} />}
  </>
}

function Headline({ d }: { d: Model }) {
  const now = d.models[0], pass = d.shown?.checks.filter(c => c.ok).length
  const [title, sub, tag] = d.status === 'PASSED'
    ? [now ? now.id : '검증 통과', now ? `${mdk(now.valid_from)}부터 사용` : `${d.shown!.no}번 실험 · 운영 모델 학습 대기`, <Tag kind="ok">검증 통과</Tag>]
    : d.status === 'FAILED' ? ['검증 통과 모델 없음', `실험 ${d.registered}회 모두 기준 미달 · 예측과 자동매매 중지`, null]
    : d.status === 'RUNNING' ? ['검증 중', `${d.registered}회 중 ${d.done}회 완료 · 전체 완료 후 결과 공개`, null]
    : ['검증 대기', '사전 점검 후 시작', null]
  return <section className="card bare slim"><h2>{title}</h2><span className="sub">{sub}{pass !== undefined && ` · ${d.status === 'FAILED' ? `최고 성적 ${d.shown!.no}번 ` : ''}조건 ${pass}/${d.shown!.checks.length} 충족`}</span>{tag}</section>
}

function Before({ d }: { d: Model }) {
  return <div className="g2">
    <Card title="사전 점검">
      <Conditions head={['점검', '결과']} rows={d.checks.map(c => ({ key: c.id, name: PRE[c.id]!, cells: [], ok: c.ok }))} />
      <Help title="점검 명령"><code>stockdash trials check</code></Help>
    </Card>
    <Card title="검증 계획" sub="횟수와 기준 사전 확정">
      {d.trials.length ? <Trials d={d} /> : <p className="note">로지스틱 회귀, LightGBM, 두 모델의 평균 · 정보 범위 2종 · 총 6회</p>}
      <p className="note">검증 구간 2026년 하반기까지 · 전체 정답 확보 후 시작</p>
    </Card>
  </div>
}

function Result({ d, s }: { d: Model; s: Shown }) {
  const up = s.folds.filter(f => f.ic > 0).length, bad = s.folds.filter(f => f.ic <= 0)
  const ok = s.checks.filter(c => c.ok).length, high = Math.max(...s.influence.map(x => x.share), s.rest.share)
  const short = s.sharpe < d.need!, live = d.live && d.live.days >= 20 ? d.live : null, off = live !== null && live.days >= 60 && live.ic! <= 0
  const deciles = live?.deciles.length ? live.deciles : s.deciles
  const text = (n: string) => `20${n.slice(2, 4)}년 ${n.endsWith('H1') ? '상' : '하'}반기`
  const inside = (v: number) => v >= 0.75 && v <= 0.85, vs = (v: number) => `${signed(v, Math.abs(v) < 0.001 ? 2 : 1)}`
  return <>
    <section className="card bare"><div className="kpi">
      {live ? <>
        <Kpi label={`순위 상관 (IC) · 최근 ${live.days}거래일`} value={ic(live.ic!)}>{off ? <span className="old">최근 예측력 없음</span> : `검증 기간 ${ic(s.ic)}`}</Kpi>
        <Kpi label="확률 정확도 · 평소 대비" value={signed(live.gain!)}>{live.gain_err !== null && Math.abs(live.gain!) < live.gain_err ? '유의하지 않음' : `검증 기간 ${signed(s.brier_gain)}`}</Kpi>
        <Kpi label="가격 범위 적중률" value={`${Math.round(live.cover! * 100)}%`}>{inside(live.cover!) ? '목표 80%' : <span className="old">목표 75~85% 이탈</span>}</Kpi>
      </> : <>
        <Kpi label="순위 상관 (IC)" value={ic(s.ic)}>검증 {ym(s.first)}~{ym(s.last)}</Kpi>
        <Kpi label="확률 정확도 · 평소 대비" value={vs(s.brier_gain)}>Brier 점수 기준</Kpi>
        <Kpi label="가격 범위 적중률" value={d.range ? `${Math.round(d.range.cover * 100)}%` : '−'}>{d.range && (d.range.ok ? '목표 80%' : d.range.better ? '목표 이탈 · 단순 범위 사용' : '단순 범위보다 낮아 미사용')}</Kpi></>}
      {d.live ? <Kpi label="입력 분포 변화" value={`${d.live.odd.length}개`}>{d.live.odd.length ? d.live.odd.map(o => o.label).join(', ') : `${mdk(d.live.odd_date)} 예측`}</Kpi> :
        <Kpi label="평균 거래 수익률" value={s.trip_mean === null ? '−' : signed(s.trip_mean)}>{s.win_rate === null ? '거래 없음' : `비용 차감 · 이익 비율 ${Math.round(s.win_rate * 100)}%`}</Kpi>}
    </div></section>
    <div className="g2">
      <Card title="검증 조건" sub={`${ok}/${s.checks.length} 충족`}>
        <Conditions head={['조건', '결과', '기준', '판정']} rows={s.checks.map(c => {
          const r = RULES[c.id]!
          return { key: c.id, name: r.name, how: c.id === 'loss' ? `${r.how}. 중간 아래로 떨어진 비율(PBO) ${(d.pbo! * 100).toFixed(1)}%` : r.how, cells: [c.value === null ? '−' : r.now(c), r.need], ok: c.ok }
        })} />
        {d.live && s.win_rate !== null && <p className="note">검증 기간 평균 거래 수익률 {signed(s.trip_mean!)} (비용 차감) · 이익 비율 {Math.round(s.win_rate * 100)}%</p>}
      </Card>
      <Card title="반기별 예측력 (IC)" sub="막대 반기 · 선 평균">
        <FoldChart folds={s.folds} mean={s.ic} />
        <p className="note">{s.folds.length}개 반기 중 {up}개 양수{bad.length > 0 && ` · 음수 ${bad.map(b => text(b.name)).join(', ')}`}</p>
        <Table title="월별 IC" head={['월', 'IC']} rows={s.months.map(m => [m.m.replace('-', '.'), ic(m.ic)])} />
      </Card>
      <Card title="실험 횟수와 통과 기준" sub={`${d.registered}회 중 ${d.done}회 완료`}>
        <NeedChart curve={d.curve} n={d.registered} sharpe={s.sharpe} name={d.status === 'PASSED' ? '통과 모델' : `${s.no}번 실험`} />
        <p className="note">통과 기준 샤프 {d.need!.toFixed(2)} · {d.status === 'PASSED' ? '통과 모델' : `${s.no}번 실험`} {s.sharpe.toFixed(2).replace('-', '−')}{short && ` (${(d.need! - s.sharpe).toFixed(2)} 부족)`}</p>
        <Trials d={d} />
      </Card>
      <Card title="예측 확률과 실제 비율" sub={live ? `저장한 예측 ${live.days}거래일` : `검증 기간${d.live ? ' · 실제 예측은 20거래일 후 집계' : ''}`}>
        <CalibrationChart rows={deciles} />
        <Table head={['예측', '실제', '오차', '건수']} rows={deciles.map(x => [`${(x.pred * 100).toFixed(1)}%`, `${(x.real * 100).toFixed(1)}%`, `±${(x.se * 196).toFixed(1)}%p`, x.n.toLocaleString('ko-KR')])} />
      </Card>
      <Card title="정보별 비중" sub="예측에 미친 영향의 비율">
        <div>{[...s.influence, { label: `기타 ${s.rest.count}개`, how: '', share: s.rest.share, mark: null, id: null }].map((x, i) =>
          <div className="inf" key={x.label}><span><span {...(x.how ? { 'data-tip': x.how, tabIndex: 0 } : {})}>{x.label}</span>{x.mark && (x.id ? <a href={factorLink(x.id)}><MarkTag mark={x.mark} /></a> : <MarkTag mark={x.mark} />)}</span>
            <div className="trk"><i style={{ left: 0, width: `${x.share / high * 100}%`, background: i < s.influence.length ? 'var(--mark)' : 'var(--vol)' }} /></div><b>{Math.round(x.share * 100)}%</b></div>)}</div>
        <Lean x={s.leaning} />
        <p className="note">비중이 큰 정보가 주가를 움직인다는 뜻은 아님</p>
      </Card>
      <Card title="학습 이력" sub="6개월 주기">
        {d.models.length ? <Conditions head={['모델', '학습 기간', '사용 기간', '기술 점검']} rows={d.models.map(m => ({ key: m.id, name: m.id,
          how: m.checks.map(c => `${TECH[c.id] ?? c.id}: ${c.ok ? '통과' : '실패'}`).join('\n'),
          cells: [`${ym(m.fit_from)}~${ym(m.fit_to)}`, `${ym(m.valid_from)}~${ym(m.valid_to)}`], ok: m.checks.every(c => c.ok) }))} />
          : <p className="empty">학습 이력 없음</p>}
        {d.models.length > 0 && <p className="note">다음 학습 {+d.models[0]!.valid_to.slice(5, 7) <= 6 ? '7월' : '1월'} 첫 거래일 전 주말 · 방법 변경 시 새 버전으로 재검증</p>}
      </Card>
    </div>
  </>
}

type Line = { key: string; name: string; how?: string; cells: string[]; ok: boolean | null }
function Conditions({ head, rows }: { head: string[]; rows: Line[] }) {
  return <div className="scroll"><table className="cond"><thead><tr>{head.map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map(r => <tr key={r.key}><th {...(r.how ? { 'data-tip': r.how, tabIndex: 0 } : {})}>{r.name}</th>{r.cells.map((c, i) => <td key={i}>{c}</td>)}
      <td><Pass ok={r.ok} /></td></tr>)}</tbody></table></div>
}

function Trials({ d }: { d: Model }) {
  const seen = d.trials.some(t => t.sharpe !== null)
  return <Table title="실험 목록" head={['번호', '모델', '정보', ...(seen ? ['IC', '샤프', '결과'] : ['상태'])]}
    rows={d.trials.map(t => [`${t.no}번`, t.name, t.info === '가' ? '가격·거래' : '시장·공시 포함',
      ...(seen ? [ic(t.ic!), t.sharpe!.toFixed(2).replace('-', '−'), t.passed ? '통과' : '미달'] : [t.done ? '완료' : '대기'])])} />
}
