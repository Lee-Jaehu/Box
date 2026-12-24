import type { Check, Model, Shown } from './api'
import { factorLink, MarkTag } from './Factors'
import { Lean } from './forecast'
import { CalibrationChart, FoldChart, NeedChart } from './modelCharts'
import { Card, Kpi, Table, Tag } from './ui'

/** 이 화면은 말투와 상관없이 기본 말만 쓴다 (docs/03) */
const PRE: Record<string, string> = { LEAK: '미래 정보가 섞이지 않는지', SHUFFLE: '가짜 정답은 맞히지 못하는지', REPEAT: '두 번 학습해도 같은지', RULE: '매매 규칙이 자료와 맞는지' }
const TECH: Record<string, string> = { input: '입력 누락 없음', repeat: '두 번 학습해도 같음', file: '파일 확인', like: '이전 모델과 비슷한 순위' }
export const half = (name: string) => `${name.slice(2, 4)}${name.endsWith('H1') ? '상' : '하'}`
export const ic = (v: number) => v.toFixed(3).replace('-', '−')
const signed = (v: number | null, digits = 2) => v === null ? '없음' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${(Math.abs(v) * 100).toFixed(digits)}%`
const ym = (d: string) => `${d.slice(2, 4)}.${+d.slice(5, 7)}`

const RULES: Record<string, { name: string; how: string; now: (c: Check) => string; need: string }> = {
  ic: { name: '순위를 맞힌 정도 (IC)', how: '날마다 예측 순위와 실제 수익 순위가 얼마나 같았는지. t는 우연과 얼마나 먼지를 뜻해요', now: c => `${ic(c.value!)}, t ${c.t!.toFixed(1)}`, need: '0 초과, t 2 이상' },
  brier: { name: '평소 확률보다 정확', how: '확률 예측의 오차(Brier 점수)가 늘 같은 확률을 말하는 것보다 얼마나 작은지', now: c => signed(c.value), need: '0% 초과' },
  folds: { name: '예측이 통한 구간', how: '반기 8개 중 IC가 0보다 높은 구간의 비율', now: c => `${Math.round(c.value! * 100)}%`, need: '60% 이상' },
  dsr: { name: '운으로 볼 수 없는 정도 (DSR)', how: '실험 횟수, 기간, 수익의 치우침을 감안했을 때 진짜 실력일 확률', now: c => c.value!.toFixed(2), need: '0.95 이상' },
  loss: { name: '다른 기간에 손해 볼 확률', how: '기간을 반으로 나누는 12,870가지 방법마다, 한쪽에서 고른 1등이 나머지 절반에서 손해를 본 비율', now: c => `${(c.value! * 100).toFixed(1)}%`, need: '5% 이하' },
  trips: { name: '검증 구간 사고판 횟수', how: '사고 다시 판 것을 한 번으로 셈', now: c => `${c.value!.toLocaleString('ko-KR')}번`, need: '100번 이상' },
  slip2: { name: '슬리피지 두 배일 때 평균 수익', how: '체결이 예상보다 두 배 불리해도 비용을 빼고 남는지', now: c => signed(c.value), need: '0% 초과' },
}

export function ModelPage({ data: d }: { data: Model }) {
  const s = d.shown
  return <>
    <Headline d={d} />
    {d.retrain_failed && <p className="warnbar" role="alert">{d.retrain_failed.id} 학습이 점검에 떨어졌어요: {d.retrain_failed.failed.map(f => TECH[f] ?? f).join(', ')}. 새로 사지 않고 있어요.</p>}
    {s ? <Result d={d} s={s} /> : <Before d={d} />}
  </>
}

function Headline({ d }: { d: Model }) {
  const now = d.models[0]
  const [title, sub, tag] = d.status === 'PASSED'
    ? now ? [now.id, `${+now.valid_from.slice(5, 7)}월 ${+now.valid_from.slice(8, 10)}일부터 쓰는 모델`, <Tag kind="ok">통과</Tag>]
      : ['통과한 모델이 있어요', `${d.shown!.no}번 실험. 아직 쓸 모델을 학습하지 않았어요 (stockdash train)`, <Tag kind="ok">통과</Tag>]
    : d.status === 'FAILED' ? ['아직 통과한 모델이 없어요', `실험 ${d.registered}번 모두 기준에 모자라요. 예측과 자동 매매는 켜지 않아요. 아래는 가장 나았던 ${d.shown!.no}번 실험이에요`, null]
    : d.status === 'RUNNING' ? ['실험하는 중이에요', `${d.registered}번 중 ${d.done}번 끝났어요. 성적은 모두 끝난 뒤에 한꺼번에 보여드려요`, null]
    : ['아직 실험 전이에요', '모델을 만들기 전에 아래 점검부터 해요', null]
  return <section className="card slim"><h2>{title}</h2><span className="bar" /><span className="sub">{sub}</span>{tag}</section>
}

function Before({ d }: { d: Model }) {
  return <div className="g2">
    <Card title="실험 전 점검" sub="통과하지 못하면 먼저 원인을 확인해요">
      <Conditions head={['점검', '결과']} rows={d.checks.map(c => ({ key: c.id, name: PRE[c.id]!, cells: [], ok: c.ok }))} />
      <p className="note">stockdash trials check로 점검해요.</p>
    </Card>
    <Card title="실험 순서" sub="미리 정한 횟수만 하고, 결과를 본 뒤 기준을 바꾸지 않아요">
      {d.trials.length ? <Trials d={d} /> : <p className="note">로지스틱 회귀, LightGBM, 둘의 평균을 가격 정보만으로 한 번, 시장·공시 정보를 더해 한 번씩 실험해요.</p>}
      <p className="note">검증 구간이 2026년 하반기까지라서, 그 기간의 정답이 모두 나와야 실험이 시작돼요. 일부만 먼저 보면 결과를 미리 보는 셈이에요.</p>
    </Card>
  </div>
}

function Result({ d, s }: { d: Model; s: Shown }) {
  const up = s.folds.filter(f => f.ic > 0).length, bad = s.folds.filter(f => f.ic <= 0)
  const ok = s.checks.filter(c => c.ok).length, high = Math.max(...s.influence.map(x => x.share), s.rest.share)
  const short = s.sharpe < d.need!, live = d.live && d.live.days >= 20 ? d.live : null, off = live !== null && live.days >= 60 && live.ic! <= 0
  const deciles = live?.deciles.length ? live.deciles : s.deciles
  const text = (n: string) => `20${n.slice(2, 4)}년 ${n.endsWith('H1') ? '상' : '하'}반기`
  return <>
    <section className="card"><div className="kpi">
      {live ? <>
        <Kpi label={`실제 IC, 최근 ${live.days}거래일`} value={ic(live.ic!)}><Tag>{off ? '요즘은 예측이 맞지 않아요' : `검증 때 ${ic(s.ic)}`}</Tag></Kpi>
        <Kpi label="평소 확률로 찍기보다" value={`${(Math.abs(live.gain!) * 100).toFixed(2)}% ${live.gain! > 0 ? '나음' : '못함'}`}><Tag>{live.gain_err !== null && Math.abs(live.gain!) < live.gain_err ? '아직 차이를 알 수 없어요' : `검증 때 ${(s.brier_gain * 100).toFixed(2)}%`}</Tag></Kpi>
        <Kpi label="예측 범위에 들어온 비율" value={`${Math.round(live.cover! * 100)}%`}><Tag kind={live.cover! >= 0.75 && live.cover! <= 0.85 ? 'ok' : ''}>목표 80%, 75~85%{live.cover! >= 0.75 && live.cover! <= 0.85 ? ' 안쪽' : '를 벗어남'}</Tag></Kpi>
      </> : <>
      <Kpi label="순위를 맞힌 정도 (IC)" value={ic(s.ic)}><Tag>검증 {ym(s.first)}~{ym(s.last)}</Tag></Kpi>
      <Kpi label="평소 확률로 찍기보다" value={`${(Math.abs(s.brier_gain) * 100).toFixed(Math.abs(s.brier_gain) < 0.001 ? 2 : 1)}% ${s.brier_gain > 0 ? '나음' : '못함'}`}><Tag>Brier 점수 기준</Tag></Kpi>
      <Kpi label="예측 범위에 들어온 비율" value={d.range ? `${Math.round(d.range.cover * 100)}%` : '없음'}>{d.range && <Tag kind={d.range.ok ? 'ok' : ''}>{d.range.ok ? '목표 80%, 75~85% 안쪽' : d.range.better ? '75~85% 밖이라 단순한 범위 사용' : '단순한 범위보다 못해 쓰지 않음'}</Tag>}</Kpi></>}
      {d.live ? <Kpi label="학습 때와 다른 입력" value={`${d.live.odd.length}개`}><Tag>{d.live.odd.length ? d.live.odd.map(o => o.label).join(', ') : `${+d.live.odd_date.slice(5, 7)}월 ${+d.live.odd_date.slice(8, 10)}일 예측`}</Tag></Kpi> :
      <Kpi label="한 번 사고팔 때 평균" value={signed(s.trip_mean)}><Tag>{s.win_rate === null ? '사고판 적 없음' : `비용 뺀 값, 이익 비율 ${Math.round(s.win_rate * 100)}%`}</Tag></Kpi>}
    </div></section>
    <div className="g2">
      <Card title="검증 구간별 예측력" sub="막대는 반기마다의 IC, 가로선은 평균">
        <FoldChart folds={s.folds} mean={s.ic} />
        <p className="note">{s.folds.length}개 구간 중 {up}개에서 0보다 높아요.{bad.length > 0 && ` ${bad.map(b => text(b.name)).join(', ')}는 예측이 통하지 않았어요.`}</p>
        <Table title="월별로 보기" head={['월', 'IC']} rows={s.months.map(m => [m.m.replace('-', '.'), ic(m.ic)])} />
      </Card>
      <Card title="검증 통과 조건" sub={`${s.checks.length}개 중 ${ok}개 통과`}>
        <Conditions head={['조건', '지금', '기준', '결과']} rows={s.checks.map(c => {
          const r = RULES[c.id]!
          return { key: c.id, name: r.name, how: c.id === 'loss' ? `${r.how}. 중간 아래로 떨어진 비율(PBO)은 ${(d.pbo! * 100).toFixed(1)}%예요` : r.how, cells: [c.value === null ? '없음' : r.now(c), r.need], ok: c.ok }
        })} />
        {d.live && s.win_rate !== null && <p className="note">검증 때 한 번 사고팔아 비용을 빼고 평균 {signed(s.trip_mean)}, 이익으로 끝난 비율은 {Math.round(s.win_rate * 100)}%였어요.</p>}
      </Card>
      <Card title="실험 횟수" sub={`${d.registered}번 중 ${d.done}번 사용`}>
        <NeedChart curve={d.curve} n={d.registered} sharpe={s.sharpe} name={d.status === 'PASSED' ? '이 모델' : `${s.no}번 실험`} />
        <p className="note">실험을 늘릴수록 운 좋은 결과가 섞여서 통과 기준이 올라가요. 지금은 샤프 {d.need!.toFixed(2)}{'을 넘어야 하고, '}{d.status === 'PASSED' ? '이 모델' : `가장 나았던 ${s.no}번`}은 {s.sharpe.toFixed(2).replace('-', '−')}{short ? `이라 ${(d.need! - s.sharpe).toFixed(2)} 모자라요.` : '이에요.'}</p>
        <Trials d={d} />
      </Card>
      <Card title="확률이 맞는 정도" sub="예측 확률 vs 실제 비율">
        <CalibrationChart rows={deciles} />
        <p className="note">점이 대각선에 가까울수록 확률을 믿을 수 있어요. {live ? `실제로 저장한 ${live.days}거래일 예측` : d.live ? '채점이 20거래일 모일 때까지는 검증 기간의 값이에요. 대상 종목 전체' : '검증 기간의 대상 종목 전체'}{live ? '을' : '를'} 확률 순으로 10묶음으로 나눴고, 세로줄은 오차예요.</p>
        <Table title="묶음별로 보기" head={['예측', '실제', '오차', '건수']} rows={deciles.map(x => [`${(x.pred * 100).toFixed(1)}%`, `${(x.real * 100).toFixed(1)}%`, `±${(x.se * 196).toFixed(1)}%p`, x.n.toLocaleString('ko-KR')])} />
      </Card>
      <Card title="많이 참고하는 정보" sub="전체 영향에서 차지하는 비율">
        <div>{[...s.influence, { label: `나머지 ${s.rest.count}개`, how: '', share: s.rest.share, mark: null, id: null }].map((x, i) =>
          <div className="inf" key={x.label}><span {...(x.how ? { 'data-tip': x.how, tabIndex: 0 } : {})}>{x.label}{x.mark && (x.id ? <a href={factorLink(x.id)}><MarkTag mark={x.mark} /></a> : <MarkTag mark={x.mark} />)}</span>
            <div className="trk"><i style={{ left: 0, width: `${x.share / high * 100}%`, background: i < s.influence.length ? 'var(--me)' : '#B9BACB' }} /></div><b>{Math.round(x.share * 100)}%</b></div>)}</div>
        <p className="note">이름에 올리거나 누르면 계산식이 나와요. 많이 참고한다고 그 정보가 주가를 움직인다는 뜻은 아니에요.</p>
        <Lean x={s.leaning} />
      </Card>
      <Card title="학습 기록" sub="같은 방법으로 6개월마다">
        {d.models.length ? <Conditions head={['모델', '학습 기간', '쓰는 기간', '기술 점검']} rows={d.models.map(m => ({ key: m.id, name: m.id,
          how: m.checks.map(c => `${TECH[c.id] ?? c.id}: ${c.ok ? '통과' : '실패'}`).join('\n'),
          cells: [`${ym(m.fit_from)}~${ym(m.fit_to)}`, `${ym(m.valid_from)}~${ym(m.valid_to)}`], ok: m.checks.every(c => c.ok) }))} />
          : <p className="empty">{d.status === 'PASSED' ? '아직 학습하지 않았어요.' : '통과한 실험이 있어야 쓸 모델을 학습해요.'}</p>}
        {d.models.length > 0 && <p className="note">다음 학습은 {+d.models[0]!.valid_to.slice(5, 7) <= 6 ? '7월' : '1월'} 첫 거래일 전 주말이에요. 방법을 바꾸면 새 버전이 되고 관찰 단계부터 다시 시작해요.</p>}
      </Card>
    </div>
  </>
}

type Line = { key: string; name: string; how?: string; cells: string[]; ok: boolean | null }
function Conditions({ head, rows }: { head: string[]; rows: Line[] }) {
  return <div className="scroll"><table className="cond"><thead><tr>{head.map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map(r => <tr key={r.key}><th {...(r.how ? { 'data-tip': r.how, tabIndex: 0 } : {})}>{r.name}</th>{r.cells.map((c, i) => <td key={i}>{c}</td>)}
      <td><span className="res">{r.ok === null ? '아직' : r.ok ? '통과' : '모자람'}<i className={r.ok ? 'dot' : 'dot no'} /></span></td></tr>)}</tbody></table></div>
}

function Trials({ d }: { d: Model }) {
  const seen = d.trials.some(t => t.sharpe !== null)
  return <Table title="실험 목록" head={['번호', '모델', '정보', ...(seen ? ['IC', '샤프', '결과'] : ['상태'])]}
    rows={d.trials.map(t => [`${t.no}번`, t.name, t.info === '가' ? '가격·거래' : '시장·공시 추가',
      ...(seen ? [ic(t.ic!), t.sharpe!.toFixed(2).replace('-', '−'), t.passed ? '통과' : '모자람'] : [t.done ? '끝남' : '대기'])])} />
}
