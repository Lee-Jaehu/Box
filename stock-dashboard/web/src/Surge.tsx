import { useEffect, useRef, useState } from 'react'
import { get, usePoll, type PaperTrade, type SurgePage, type SurgeRow } from './api'
import { DOWN, UP } from './charts'
import { mdk, pct, pp, tone, won } from './format'
import { keep, load } from './saved'
import { SpotPageView } from './Spot'
import { Basis, Card, Fail, Help, Icon, Seg, Tag, Wait } from './ui'

const p1 = (v: number) => `${(v * 100).toFixed(1)}%`
const STAGE = { none: '급등 확률은 모델 실험 등록과 검증 통과 후 표시', wait: '급등 모델 실험 등록 완료 · 확률은 검증 통과 후 표시', fail: '급등 모델 검증 기준 미달 · 확률 미표시', pass: null } as const
const FIRST = 12

/** 새 후보가 기록되면 건수만 알린다. 알림은 잠금 화면에도 뜨므로 종목 이름을 넣지 않는다. 대시보드를 열어 둔 동안만 된다 */
export function useSurgeNotice(on: boolean) {
  useEffect(() => {
    if (!on) return
    const look = async () => {
      try {
        const d = await get<{ as_of: string | null; n: number; spot: { day: string; n: number } | null }>('/api/surge/latest', AbortSignal.timeout(15_000))
        if (d.as_of && d.n && load('surge.sent') !== d.as_of) {
          new Notification('급등 관찰 후보 갱신', { body: `${mdk(d.as_of)} 장 마감 기준 ${d.n}종목`, tag: 'stockdash-surge' })
          keep('surge.sent', d.as_of)
        }
        // 장중 감지는 판정을 통과한 조건이 있을 때만 온다
        const seen = d.spot && `${d.spot.day} ${d.spot.n}`
        if (d.spot && load('spot.sent') !== seen) {
          new Notification('장중 감지', { body: `오늘 ${d.spot.n}건 기록`, tag: 'stockdash-spot' })
          keep('spot.sent', seen!)
        }
      } catch { /* 서버가 잠시 멎었거나 브라우저가 막은 것. 5분 뒤에 다시 본다 */ }
    }
    void look()
    const timer = window.setInterval(look, 300_000)
    return () => window.clearInterval(timer)
  }, [on])
}

// 휴대폰 브라우저는 열어 둔 화면이 직접 띄우는 알림을 받지 않는다. 켠 것처럼 보이고 오지 않으므로 아예 내놓지 않는다
const able = () => 'Notification' in window && matchMedia('(hover:hover)').matches
export const canNotify = () => able() && Notification.permission === 'granted'

type Notice = { notice: boolean; setNotice: (on: boolean) => void }

export function SurgePageView({ spot, ...notice }: Notice & { spot: boolean }) {
  return <>
    <Seg label="급등 관찰 종류" items={[['day', '매일 후보'], ['spot', '장중 감지']]} value={spot ? 'spot' : 'day'} pick={v => { location.hash = v === 'spot' ? '#/surge/spot' : '#/surge' }} />
    {spot ? <SpotPageView /> : <Daily {...notice} />}
  </>
}

function Daily(notice: Notice) {
  const got = usePoll<SurgePage>('/api/surge', 60), d = got.data
  if (!d) return <Wait got={got} what="급등 관찰 자료" />
  return <><Fail got={got} what="급등 관찰 자료" /><Candidates d={d} {...notice} />{d.as_of && <Paper d={d} />}<Rules d={d} /></>
}

function Candidates({ d, notice, setNotice }: { d: SurgePage } & Notice) {
  const [picked, pick] = useState<string | null>(null), [blocked, setBlocked] = useState(false)
  const toggle = async () => {
    if (!notice && (!able() || await Notification.requestPermission() !== 'granted')) { setBlocked(true); return }
    setBlocked(false); setNotice(!notice)
  }
  const detail = useRef<HTMLDivElement>(null)
  const choose = (symbol: string) => {
    pick(symbol)
    requestAnimationFrame(() => { const at = detail.current; if (at && at.getBoundingClientRect().top > innerHeight - 160) at.scrollIntoView() })   // 휴대폰에서는 상세가 표 아래에 있다
  }
  const chance = d.stage === 'pass', on = d.rows.find(r => r.symbol === picked) ?? d.rows[0]
  return <Card className="bare" title="상승 후보" sub={d.as_of && `${mdk(d.as_of)} 장 마감 기준 · ${won(d.scans[0]?.scanned ?? 0)}종목 검사`}
    right={able() && <button className="lk" aria-pressed={notice} onClick={() => void toggle()}>알림 {notice ? '끄기' : '켜기'}</button>}>
    {blocked && <p className="warnbar" role="alert">브라우저 설정에서 알림이 차단됨</p>}
    <p className="note">주문 신호 아님 · 급등 전 징후의 관찰 기록{!able() && ' · 알림은 PC 브라우저에서만 지원'}{STAGE[d.stage] && ` · ${STAGE[d.stage]}`}</p>
    {!d.as_of ? <p className="empty">기록 없음 · 매일 밤 장 마감 자료로 생성</p> : !on ? <p className="empty">조건에 맞는 종목 없음</p> : <div className="pair">
      <div className="scroll"><table className="list"><thead><tr><th>종목</th><th data-tip="현재가 기준. 현재가가 없으면 마지막 종가 기준">등락률</th>{chance && <><th data-tip={d.goals.U5}>급등 확률</th><th className="w1" data-tip={d.goals.D5}>급락 확률</th></>}
        <th className={chance ? 'w1' : ''} data-tip="기준일 거래대금 ÷ 앞선 20일 평균">거래대금</th><th className="w1" data-tip="최근 20거래일, 같은 시장 지수와의 차이">20일 시장 대비</th><th>상태</th></tr></thead>
        <tbody>{d.rows.map(r => <tr key={r.symbol} className={r === on ? 'on' : ''}><th><button aria-pressed={r === on} onClick={() => choose(r.symbol)}>{r.name}</button> <small>{r.rules.map(k => d.names![k]).join(' · ')}</small></th>
          <td className={tone(r.change)}>{r.change === null ? '−' : pct(r.change)}</td>{chance && <><td><b>{r.up == null ? '−' : p1(r.up)}</b></td><td className="w1">{r.down == null ? '−' : p1(r.down)}</td></>}
          <td className={chance ? 'w1' : ''}>{r.value_surge === null ? '−' : `${r.value_surge.toFixed(1)}배`}</td><td className={`w1 ${tone(r.rel_ret_20)}`}>{r.rel_ret_20 === null ? '−' : pp(r.rel_ret_20, 1)}</td>
          <td>{r.held ? <Tag>모의 보유</Tag> : r.risen ? <Tag kind="warn">이미 상승</Tag> : r.days > 1 ? `${r.days}거래일째` : <Tag kind="ok">신규</Tag>}</td></tr>)}</tbody></table></div>
      <div ref={detail}><Detail key={on.symbol} r={on} d={d} /></div>
    </div>}
  </Card>
}

function Detail({ r, d }: { r: SurgeRow; d: SurgePage }) {
  const a = r.alike, lim = a && Math.max(a.up, a.up_usual, a.down, a.down_usual)
  const why = r.why && [...r.why, ['기타', r.rest ?? 0] as [string, number]], most = Math.max(0.001, ...(why ?? []).map(w => Math.abs(w[1])))
  return <section className="stack tight" aria-label={`${r.name} 상세`}>
    <div className="head"><h3>{r.name}<span className="sub">{r.symbol}</span></h3><a className="more" href={`#/stock/${r.symbol}`}>종목 화면</a></div>
    <dl className="vals"><div><dt>기준일 등락률</dt><dd className={tone(r.ret_1)}>{r.ret_1 === null ? '−' : pct(r.ret_1)}</dd></div><div><dt>20일 수익률</dt><dd className={tone(r.ret_20)}>{r.ret_20 === null ? '−' : pct(r.ret_20)}</dd></div>
      <div><dt data-tip="최근 20거래일의 최저가 0%, 최고가 100%">20일 가격 범위 위치</dt><dd>{r.pos_20 === null ? '−' : `${Math.round(r.pos_20 * 100)}%`}</dd></div><div><dt>하루 평균 변동폭</dt><dd>{r.atr_pct === null ? '−' : p1(r.atr_pct)}</dd></div></dl>
    {why && <div><h3>확률 근거<span className="sub">평소 {p1(r.usual!)} → {p1(r.up!)}</span></h3>{why.map(([name, gain]) => <div className="inf why" key={name}><span>{name}</span>
      <div className="trk"><i style={{ left: `${gain >= 0 ? 50 : 50 + gain / most * 50}%`, width: `${Math.abs(gain) / most * 50}%`, background: gain >= 0 ? UP : DOWN }} /><u className="mid" /></div><b>{pp(gain, 1)}</b></div>)}</div>}
    <div><h3>과거 유사 사례{a && <span className="sub">{a.n}건 · 괄호는 같은 날 전 종목</span>}</h3>
      {!a ? <p className="empty">{d.ready ? '비교할 사례 30건 미만' : '급등 모델 실험 등록 후 공개'}</p> : <>
        {([['up', d.goals.U5!, UP], ['down', d.goals.D5!, DOWN]] as const).map(([k, name, color]) => <div className="inf like" key={k}><span>{name}</span>
          <div className="trk"><i style={{ left: 0, width: `${a[k] / lim! * 100}%`, background: color }} /><u style={{ left: `${a[`${k}_usual`] / lim! * 100}%` }} /></div><b>{p1(a[k])} <small>({p1(a[`${k}_usual`])})</small></b></div>)}
        <div className="inf like"><span>5거래일 후 평균 수익률</span><i /><b><span className={tone(a.net)}>{pct(a.net)}</span> <small>({pct(a.all)})</small></b></div></>}
    </div>
    {a && <p className="note"><Basis kind="est" /> · 예측 확률이 아닌 과거 비율. 비용 {p1(d.cost)} 차감</p>}
  </section>
}

const price = (t: PaperTrade) => t.entry === undefined ? '−' : <>{won(t.entry)} → {won(t.exit!)}</>

function Paper({ d }: { d: SurgePage }) {
  const [all, setAll] = useState(false), rows = all ? d.trades : d.trades.slice(0, FIRST), kinds = Object.entries(d.sums)
  return <Card title="모의 매매" sub={`${mdk(d.since!)}부터 ${d.days}거래일 기록 · 실제 주문 없음`}>
    <div className="scroll"><table className="list"><thead><tr><th>선정 조건</th><th>매도 완료</th><th className="w1">보유 중</th><th className="w1" data-tip="시가가 전일 종가에서 3% 넘게 벗어났거나 매수할 수 없던 종목">매수 제외</th><th data-tip="비용 차감 후">평균 수익률</th>
      <th data-tip="비용 차감 전, 같은 날 예측 대상 전 종목 평균과의 차이">대상 평균 대비</th><th className="w1">이익 비율</th><th className="w1" data-tip="보유 중 가장 유리했던 가격까지의 평균 (MFE)">최대 상승</th><th className="w1" data-tip="보유 중 가장 불리했던 가격까지의 평균 (MAE)">최대 하락</th></tr></thead>
      <tbody>{kinds.map(([k, s]) => <tr key={k}><th>{d.names![k]}</th><td>{s.n}건</td><td className="w1">{s.open}</td><td className="w1">{s.skipped}</td>
        {s.net === undefined ? <td colSpan={5} className="faint">매도 {d.least}건 이상부터 집계</td> : <><td className={tone(s.net)}>{pct(s.net)}</td><td><b className={tone(s.b)}>{pp(s.b!)}</b>{s.se != null && <small> ±{(s.se * 196).toFixed(2)}</small>}</td>
          <td className="w1">{Math.round(s.win! * 100)}%</td><td className="w1">{pct(s.high!, 1)}</td><td className="w1">{pct(s.low!, 1)}</td></>}</tr>)}</tbody></table></div>
    {kinds.some(([, s]) => s.net !== undefined && s.se == null) && <p className="note">기간이 짧아 오차 미산출 · 우연 여부 판정 불가</p>}
    {d.trades.length > 0 && <><h3>최근 기록</h3>
    <div className="scroll"><table className="list"><thead><tr><th>종목</th><th className="w1">선정일</th><th>상태</th><th className="w1">매수가 → 매도가·현재가</th><th>수익률</th></tr></thead>
      <tbody>{rows.map(t => <tr key={t.rule + t.symbol + t.as_of}><th><a href={`#/stock/${t.symbol}`}>{t.name}</a> <small>{d.names![t.rule]}</small></th><td className="w1">{mdk(t.as_of)}</td><td>{t.state}</td><td className="w1">{price(t)}</td>
        <td className={tone(t.net)}>{t.net === undefined ? '−' : pct(t.net)}</td></tr>)}</tbody></table></div></>}
    {!all && d.trades.length > FIRST && <button className="lk" onClick={() => setAll(true)}>{d.trades.length - FIRST}건 더 보기</button>}
  </Card>
}

const Rules = ({ d }: { d: SurgePage }) => <Help title="선정 기준과 계산">
  {d.rules.map(r => <p key={r.id}>{r.name}: {r.how}. 공통으로 당일 상승률 0~5%, 하루 평균 변동폭 8% 이하, 20거래일 안에 유상증자·전환사채 공시 없음. 조건별 하루 최대 5종목.</p>)}
  {d.stage === 'pass' && <p>급등 모델: 검증을 통과한 모델의 급등 확률 상위 10종목. 기준일에 5% 이상 오른 종목도 포함하며 '이미 상승'으로 구분. 확률은 다음 거래일 시가부터의 추가 상승 기준.</p>}
  <p>모의 매매: 다음 거래일 시가 매수, {d.hold}거래일째 종가 매도. 시가가 전일 종가에서 {(d.gap * 100).toFixed(0)}% 넘게 벗어나면 제외. 비용 왕복 {(d.cost * 100).toFixed(2)}% 차감. 보유 중 다시 선정된 종목은 추가 매수 없음.</p>
  <p>기록: 매일 밤 저장 후 수정 불가. 장 시작 뒤에는 저장 불가. 손익은 저장한 후보와 수정주가로 계산.</p>
  <p>유사 사례: 거래대금, 수급, 가격 위치, 변동성, 시가총액 등의 그날 순위가 가장 가까운 과거 {d.alike}건. 같은 종목은 20거래일 간격.</p>
  <p>알림: 대시보드를 열어 둔 브라우저와 메일로 건수만 발송. <a href="#/surge-study">급등 연구<Icon name="next" /></a></p>
</Help>
