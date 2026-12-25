import { useState } from 'react'
import { usePoll, type Basket, type ExitRow, type Lit, type SurgeLab, type SurgeStudy, type SurgeTrial, type Trait } from './api'
import { LineChart, ME, REF } from './charts'
import { half } from './Model'
import { CalibrationChart } from './modelCharts'
import { mdk, pct, pp, tone, won } from './format'
import { Card, Fail, Help, Kpi, Result, Seg, Table, Tag, Wait } from './ui'

const p1 = (v: number) => `${(v * 100).toFixed(1)}%`
const times = (l: Lit | undefined, k: 'U5' | 'D5') => l?.[k] && l[k].usual > 0 ? l[k].rate / l[k].usual : null
const x1 = (v: number | null) => v === null ? '−' : `${v.toFixed(1)}배`
const REGIME = { UP: '상승장', SIDE: '횡보장', DOWN: '하락장', VOL_HI: '고변동 구간', VOL_LO: '저변동 구간' } as const
const full = (d: string) => `${d.slice(0, 4)}.${+d.slice(5, 7)}.${+d.slice(8, 10)}`
const term = (v: string) => `${v.slice(0, 4)}년 ${v.endsWith('H1') ? '상' : '하'}반기`
const PARTS = [['open', '탐색 기간'], ['seal', '확인 기간']] as const
const CHECK: { [id: string]: [name: string, how: string, show: (v: number) => string, need: string] } = {
  brier: ['확률 오차 개선', '평소 발생률만 쓴 예측보다 Brier 점수가 낮을 것', v => pct(v), '0% 초과'], t: ['상위 10종목 적중', '매일 확률 상위 10종목의 발생률이 전 종목보다 높을 것 (t값)', v => v.toFixed(1), '2.0 이상'],
  vol: ['변동성 순 대비 우위', '변동성이 큰 순서로 고른 10종목보다 발생률이 높을 것 (t값)', v => v.toFixed(1), '2.0 이상'], folds: ['반기별 일관성', '상위 10종목 발생률이 평소보다 높은 반기의 비율', v => `${Math.round(v * 100)}%`, '60% 이상'],
  miss: ['상위 확률의 정확도', '확률 상위 10% 구간에서 예측과 실제 비율의 차이', v => `${Math.round(v * 100)}%`, '25% 이하'], net: ['상위 5종목 수익률', '비용 차감 후 평균. 대상 평균 대비 우위의 p값 0.025 미만 포함', v => pct(v), '0% 초과'],
}

export function SurgeLabPage() {
  const got = usePoll<SurgeLab>('/api/surge/study', 300), d = got.data
  if (!d) return <Wait got={got} what="급등 연구 자료" />
  return <><Fail got={got} what="급등 연구 자료" />
    {d.study ? <Study s={d.study.body} d={d} /> : <Card className="bare" title="급등 전 특징"><p className="empty">연구 기록 없음 · {d.ready ? <>실행 명령 <code>stockdash surge study</code></> : '급등·급락 모델 실험 등록 후 실행 가능'}</p></Card>}
    <Trials d={d} /></>
}

function Study({ s, d }: { s: SurgeStudy; d: SurgeLab }) {
  const [part, setPart] = useState<'open' | 'seal'>('open'), b = d.study!.basis, r = s.rates[part], a = s.after[part]
  return <>
    <section className="card bare"><div className="kpi">
      <Kpi label="급등 사례" value={`${won(s.cases.open.up)}건`}>{full(s.days.open[0])}~{full(s.days.open[1])}</Kpi>
      <Kpi label="급등 전 특징" value={`${s.sure}개 확인`}>{s.tests}개 비교 · 탐색 기간 {s.found}개</Kpi>
      <Kpi label="평소 급등 발생률" value={p1(s.rates.open.all.U5!)}>{d.goals.U5}</Kpi>
      <Kpi label="평소 급락 발생률" value={p1(s.rates.open.all.D5!)}>{d.goals.D5}</Kpi>
    </div></section>
    <Traits s={s} back={b.back} />
    <div className="tools"><Seg label="기간" items={PARTS} value={part} pick={setPart} /><span className="note">{full(s.days[part][0])}~{full(s.days[part][1])}</span></div>
    <div className="g2">
      <Card title="급등 이후 20거래일" sub={a && `${won(a.n)}건 · 비용 차감 전`}>
        {!a ? <p className="empty">사례 30건 미만</p> : <><LineChart days={a.mean.map((_, i) => String(i))} named={v => v === '0' ? '매수일 시가' : `${v}거래일`} height={240} label="급등 사례의 매수 후 20거래일 수익률" format={v => pct(v, 0)}
          series={[{ name: '하위 25%', color: REF, values: a.low }, { name: '평균', color: ME, values: a.mean, bold: true }, { name: '상위 25%', color: REF, values: a.high }]} />
          <p className="note">10% 도달까지 평균 {a.day.toFixed(1)}거래일 · 20거래일 후 10% 이상 유지 {Math.round(a.kept * 100)}%, 매수가 이하 {Math.round(a.lost * 100)}%</p>
          <p className="note">급등한 종목만 모은 결과. 사전에 이 수익률을 얻을 수 있다는 뜻이 아님</p></>}
      </Card>
      <Card title="발생률" sub={`대상 종목의 모든 거래일 ${won(r.rows)}건`}>
        <table><thead><tr><th>기준</th><th>발생률</th></tr></thead><tbody>{Object.entries(d.goals).map(([k, name]) => <tr key={k}><th>{name}</th><td>{r.all[k] == null ? '−' : p1(r.all[k])}</td></tr>)}
          <tr><th>시가에 이미 올라 매수하지 못한 급등</th><td>{p1(r.missed)}</td></tr></tbody></table>
        <Table title="시장 상황별" head={['시장', '급등', '급락']} rows={Object.entries(REGIME).filter(([k]) => r.regimes[k]).map(([k, name]) => [name, p1(r.regimes[k]!.up), p1(r.regimes[k]!.down)])} />
        <Table title="연도별" head={['연도', '급등', '급락']} rows={r.years.map(y => [y.y, p1(y.up), p1(y.down)])} />
        <Table title="업종별" head={['업종', '급등', '같은 날 평균', '급락', 'p값']} rows={r.groups.map(g => [g.name, p1(g.up), p1(g.usual), p1(g.down), g.p === null ? '−' : g.p.toFixed(3)])} />
      </Card>
    </div>
    <Exits s={s} d={d} part={part} />
    <Help>
      <p>급등: 다음 거래일 시가에 매수해 5거래일 안에 종가가 10% 이상 오른 경우. 급락은 7% 이상 내린 경우. 직전 20거래일에 이미 같은 폭으로 움직인 종목은 제외.</p>
      <p>비교: 사례마다 같은 날, 같은 시장에서 시가총액·변동성·거래대금이 가장 비슷하면서 급등하지 않은 {b.peers}종목과 비교. 숫자는 그날 전 종목 안의 순위 차이(%p), 공시·신호는 20거래일 안 발생 비율의 차이.</p>
      <p>판정: 탐색 기간에서 비교 {s.tests}개의 우연을 감안해 추린 뒤(BH {b.q}, 순위 차이 {b.gap * 100}%p·비율 차이 {b.flag * 100}%p 이상) 확인 기간에서 방향이 같고 p값이 0.05 ÷ {Math.max(s.found, 1)} 미만인 것만 '확인'.</p>
      <p>확인 기간은 한 번만 공개. 다음 연구는 새 거래일 120일이 쌓인 뒤 가능.</p>
    </Help>
  </>
}

/** 사례가 대조 종목보다 높으면 초록, 낮으면 회색. 주가의 오름과 내림이 아니라서 빨강과 파랑을 쓰지 않는다 */
const shade = (b: number, flag: boolean) => `color-mix(in srgb, var(--${b > 0 ? 'mark' : 'vol2'}) ${Math.round((0.12 + 0.4 * Math.min(1, Math.abs(b) / (flag ? 0.1 : 0.2))) * 100)}%, transparent)`

function Traits({ s, back }: { s: SurgeStudy; back: number[] }) {
  const [all, setAll] = useState(false), rows = all ? s.traits : s.traits.filter((t, i) => t.found || i < 6)
  const state = (t: Trait) => t.sure ? <Tag kind="ok">확인</Tag> : t.found ? <Tag>미확인</Tag> : <span className="faint">기준 미달</span>
  return <Card title="급등 전 특징" sub="급등하지 않은 유사 종목과의 차이">
    <div className="scroll"><table className="list lag"><thead><tr><th>정보</th>{back.map(b => <th key={b} className="w1">D−{b}</th>)}<th data-tip="차이가 끊기지 않고 이어진 가장 이른 시점">시작 시점</th>
      <th data-tip="이 특징이 뚜렷한 상위 10% 종목의 급등 비율 ÷ 같은 날 전 종목">급등 배수</th><th data-tip="같은 종목들의 급락 비율 ÷ 같은 날 전 종목">급락 배수</th><th className="w1" data-tip="같은 종목들을 5거래일 보유한 평균 수익률. 비용 차감 후">5일 수익률</th><th>결과</th></tr></thead>
      <tbody>{rows.map(t => { const l = t.signal?.open; return <tr key={t.id}><th>{t.name}{t.both && <> <small data-tip="급락하기 전에도 같은 방향의 차이가 있어 상승 신호로 보기 어려움" tabIndex={0}>급락 전에도 같음</small></>}</th>
        {t.back.map(b => <td key={b.d} className="w1 cell" style={b.b !== null && b.q < 0.05 ? { background: shade(b.b, t.flag) } : undefined} data-tip={b.b === null ? undefined : `D−${b.d} · ${won(b.n)}건\n차이 ${pp(b.b, 1)} (오차 ±${(b.se! * 196).toFixed(1)}%p)`}>{b.b === null ? '−' : pct(b.b, 0).replace('%', '')}</td>)}
        <td>{t.found ? `D−${t.lead}` : '−'}</td><td>{x1(times(l, 'U5'))}</td><td>{x1(times(l, 'D5'))}</td><td className={`w1 ${tone(l?.net)}`}>{l?.net === undefined ? '−' : pct(l.net)}</td><td>{state(t)}</td></tr> })}</tbody></table></div>
    {rows.length < s.traits.length && <button className="lk" onClick={() => setAll(true)}>기준 미달 정보 {s.traits.length - rows.length}개 더 보기</button>}
    {!s.found && <p className="note">탐색 기간에서 기준을 넘은 특징 없음</p>}
    {s.stack && <Table title={`확인된 특징 ${s.stack.of}개가 겹칠 때`} head={['겹친 수', '건수', '급등', '급락', '5일 수익률', '확인 기간 급등']} rows={s.stack.rows.map(r => [`${r.k}개 이상`, won(r.open.n), x1(times(r.open, 'U5')), x1(times(r.open, 'D5')), r.open.net === undefined ? '−' : pct(r.open.net), x1(times(r.seal, 'U5'))])} />}
    <p className="note key">색은 통계적으로 뚜렷한 차이. 초록 급등 종목이 높음 · 회색 낮음. 단위 %p</p>
  </Card>
}

function Exits({ s, d, part }: { s: SurgeStudy; d: SurgeLab; part: 'open' | 'seal' }) {
  const ids = Object.keys(s.exits), [rule, setRule] = useState(ids[0]!), e = s.exits[rule]![part], level = d.study!.basis.exit_level
  const good = (x: ExitRow) => x.diff_p !== null && x.diff_p < level
  return <Card title="매도 방식 비교" sub={`같은 매수 기록 ${won(e.n)}건`} right={<Seg label="선정 조건" items={ids.map(k => [k, d.study!.rules[k]!] as const)} value={rule} pick={setRule} />}>
    {!e.rows.length ? <p className="empty">매수 기록 30건 미만</p> : <div className="scroll"><table className="list"><thead><tr><th>매도 방식</th><th className="w1">평균 보유</th><th data-tip="비용 차감 후">평균 수익률</th><th className="w1" data-tip="비용 차감 전, 같은 날 전 종목 평균과의 차이">대상 평균 대비</th>
      <th data-tip="같은 매수를 5거래일 보유했을 때와의 차이">5거래일 보유 대비</th><th className="w1">이익 비율</th><th className="w1" data-tip="100번 중 5번은 이보다 나쁨. 비용 차감 후">하위 5%</th></tr></thead>
      <tbody>{e.rows.map(x => <tr key={x.id}><th>{x.name}</th><td className="w1">{x.hold.toFixed(1)}거래일</td><td className={tone(x.net)}>{pct(x.net)}</td><td className="w1">{pp(x.b)}</td>
        <td>{x.id === 'H5' ? <span className="faint">기준</span> : <>{pp(x.diff)}{x.diff_se !== null && <small> ±{(x.diff_se * 196).toFixed(2)}</small>}{good(x) && <> <Tag kind="ok">유의</Tag></>}</>}</td><td className="w1">{Math.round(x.win * 100)}%</td><td className="w1">{pct(x.bad)}</td></tr>)}</tbody></table></div>}
    <p className="note">종가로 판정하고 다음 거래일 시가에 매도 · 최대 20거래일 · 유의 기준 p값 {level.toFixed(4)}. {e.rows.some(x => good(x) && x.diff > 0) ? '두 기간 모두 유의한 방식만 채택 검토' : '5거래일 보유보다 뚜렷하게 나은 방식 없음'}</p>
  </Card>
}

function Trials({ d }: { d: SurgeLab }) {
  const [picked, pick] = useState<number | null>(null)
  if (!d.trials.length) return <Card title="급등·급락 모델"><p className="empty">실험 등록 전 · 5거래일 예측 모델의 실험 등록 후 <code>stockdash surge register</code></p></Card>
  const done = d.trials.filter(t => t.metrics), on = done.find(t => t.trial_no === picked) ?? done.find(t => t.used) ?? done[0]
  return <Card title="급등·급락 모델" sub={`실험 ${d.trials.length}개 등록 · ${done.length}개 완료`}>
    <div className="scroll"><table className="list"><thead><tr><th>모델</th><th data-tip="매일 확률 상위 10종목 중 실제로 발생한 비율 (Precision@10)">상위 10종목</th><th>평소</th><th className="w1" data-tip="변동성이 큰 순서로 고른 10종목의 발생률">변동성 순</th>
      <th className="w1" data-tip="전체 발생 건 중 상위 10종목에 들어온 비율 (Recall@10)">포착률</th><th className="w1" data-tip="순위 전체의 정확도 (PR-AUC). 무작위면 평소 발생률과 같음">PR-AUC</th><th>결과</th></tr></thead>
      <tbody>{d.trials.map(t => <tr key={t.trial_no} className={t === on ? 'on' : ''}><th>{t.metrics ? <button aria-pressed={t === on} onClick={() => pick(t.trial_no)}>{t.name}</button> : t.name} {t.used && <Tag kind="ok">사용 중</Tag>}</th>{!t.metrics ? <td colSpan={6} className="faint">{mdk(t.at)} 등록 · 실행 전</td> : <><td><b>{p1(t.metrics.p10)}</b></td><td>{p1(t.metrics.usual)}</td>
        <td className="w1">{p1(t.metrics.vol10)}</td><td className="w1">{p1(t.metrics.recall10)}</td><td className="w1">{p1(t.metrics.ap)}</td><td><Result ok={t.passed} /></td></>}</tr>)}</tbody></table></div>
    {on && <><p className="note">학습에 쓰지 않은 {term(on.valid[0])}~{term(on.valid[1])}의 결과 · 조건을 모두 통과한 모델만 급등 관찰에 사용</p>
      <Trial key={on.trial_no} t={on} m={on.metrics!} /></>}
  </Card>
}

function Trial({ t, m }: { t: SurgeTrial; m: NonNullable<SurgeTrial['metrics']> }) {
  const line = (b: Basket | undefined, name: string) => b?.net === undefined ? [] : [[name, pct(b.net), pp(b.b!), `${Math.round(b.win! * 100)}%`, pct(b.high!, 1), pct(b.low!, 1), b.fell == null ? '−' : p1(b.fell), pct(b.mdd!, 1)]]
  const bags = [...line(m.top5, '확률 상위 5종목'), ...line(m.calm5, '급락 위험 상위 20% 제외')]
  return <div className="g2">
    <div className="stack tight"><h3>검증 조건<span className="sub">{t.name}</span></h3><div className="scroll"><table className="cond"><thead><tr><th>조건</th><th>결과</th><th>기준</th><th>판정</th></tr></thead>
      <tbody>{m.checks.map(c => { const [name, how, show, need] = CHECK[c.id]!; return <tr key={c.id}><th data-tip={how} tabIndex={0}>{name}</th><td>{c.value === null ? '−' : show(c.value)}</td><td>{need}</td><td><Result ok={c.ok} /></td></tr> })}</tbody></table></div>
      <Table title="반기별" head={['반기', '발생률 배수', '거래일']} rows={m.folds.map(f => [half(f.name), `${f.lift.toFixed(2)}배`, f.days])} /></div>
    <div className="stack tight"><h3>예측 확률과 실제 비율</h3><CalibrationChart rows={m.deciles} /></div>
    {bags.length > 0 && <div className="stack tight wide"><h3>5거래일 보유 성과<span className="sub">다음 거래일 시가 매수, 비용 차감</span></h3><div className="scroll"><table><thead><tr>{['선정', '평균 수익률', '대상 평균 대비', '이익 비율', '최대 상승 (MFE)', '최대 하락 (MAE)', '급락 비율', '최대 낙폭 (MDD)'].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{bags.map(r => <tr key={r[0]}>{r.map((c, i) => i ? <td key={i}>{c}</td> : <th key={i}>{c}</th>)}</tr>)}</tbody></table></div>
      {m.top5?.lead != null && <p className="note">적중한 {t.target === 'U5' ? '급등' : '급락'}은 매수 후 평균 {m.top5.lead.toFixed(1)}거래일째 도달</p>}</div>}
  </div>
}
