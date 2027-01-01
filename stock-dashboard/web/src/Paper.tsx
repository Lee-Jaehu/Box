import { useState, type ReactNode } from 'react'
import { get, usePoll, type OrderStatus, type PaperHeld, type PaperKind, type PaperOn, type PaperOrder, type PaperPage, type PaperPlan } from './api'
import { LineChart, ME } from './charts'
import { Goals } from './forecast'
import { hm, md, mdk, pct, signed, tone, won } from './format'
import { Card, Fail, Fold, Help, Icon, Kpi, Result, Tag, Wait } from './ui'

type Send = (kind: PaperKind, body?: object, note?: string) => Promise<boolean>
type On = PaperPage & PaperOn
const SIDE = { BUY: '매수', SELL: '매도' } as const, KIND = { PRACTICE: '연습', PAPER: '모의투자' } as const
const STATUS: Record<OrderStatus, string> = { SAVED: '전송 전', SENT: '전송', ACCEPTED: '접수', PARTIAL: '일부 체결', CANCELING: '취소 중', UNKNOWN: '접수 확인 중', NEEDS_USER: '직접 확인 필요', FILLED: '체결 완료', CANCELED: '취소', REJECTED: '거절', NOT_SENT: '미전송' }
const LIMIT: { [id: string]: string } = { symbol: '종목 한도', total: '전체 한도', cash: '주문 가능 현금', volume: '거래대금 0.1%' }
const ASK: Record<PaperKind, string> = { START: '시작', END: '종료', HALT: '긴급 정지', RELEASE: '정지 해제', SKIP: '오늘 제외', NOT_SENT: '미접수 처리' }
const EVENT: { [kind: string]: string } = { CANCEL_FAILED: '취소 실패', EXPIRED: '장 마감으로 소멸' }
const FIRST = 8
const PROGRAM = { ORDER: ['주문', '새 주문과 취소 없음 · 미체결 주문은 증권사 앱에서 취소'], GUARD: ['감시', '새 주문 없음 · 이미 낸 주문의 체결 확인과 취소는 계속 · 정지 해제 처리 없음'] } as const

export function PaperPageView() {
  const got = usePoll<PaperPage>('/api/paper', 5, 30), d = got.data
  const [said, say] = useState<string | null>(null), [busy, setBusy] = useState(false)
  const send: Send = async (kind, body = {}, note) => {
    setBusy(true); say(null)
    try { await get('/api/paper/asks', undefined, { method: 'POST', body: { kind, body, note } }); got.retry(); return true }
    catch (e) { say(`${ASK[kind]} 요청 실패: ${e instanceof TypeError ? '서버 연결 끊김' : (e as Error).message}`); return false }
    finally { setBusy(false) }
  }
  if (!d) return <Wait got={got} what="모의투자 자료" />
  return <><Fail got={got} what="모의투자 자료" />
    <Control d={d} send={send} busy={busy} said={said} />
    {d.run ? <Running d={d as On} send={send} busy={busy} /> : <Start d={d} send={send} busy={busy} />}
    <Rules d={d} /></>
}

/** 프로그램이 살아 있는지, 멈췄는지, 무엇을 요청했는지. 멈추는 단추는 늘 같은 자리에 둔다 */
function Control({ d, send, busy, said }: { d: PaperPage; send: Send; busy: boolean; said: string | null }) {
  const [ending, setEnding] = useState(false), r = d.run, on = r ? d as On : null, t = on?.times, halted = d.state.state === 'FULL_HALT', lost = on?.plan.flatMap(p => p.orders.filter(o => o.status === 'NEEDS_USER').map(o => ({ p, o }))) ?? []
  const end = async (now: boolean) => { if (await send('END', { now })) setEnding(false) }
  return <Card className="bare" title={r ? <>{r.name} <Tag kind={r.kind === 'PAPER' ? 'ok' : ''}>{KIND[r.kind]}</Tag></> : '운용 중인 전략 없음'} sub={r && `${mdk(r.started_on)} 시작 · 모의 계좌`}
    right={<div className="tools">{r && !r.closing && <button className="lk" aria-expanded={ending} onClick={() => setEnding(!ending)}>운용 종료</button>}
      {!halted && r && <button className="lk stop" disabled={busy} onClick={() => void send('HALT')}>긴급 정지</button>}</div>}>
    {(['ORDER', 'GUARD'] as const).map(k => { const b = d.beats[k], [name, off] = PROGRAM[k]
      return !b?.alive ? (r || b) && <p key={k} className="warnbar" role="alert"><b>{name} 프로그램 꺼짐</b> {b ? `마지막 신호 ${mdk(b.at)} ${hm(b.at)}` : '실행 기록 없음'} · {off}</p>
        : b.note && <p key={k} className="warnbar" role="alert"><b>{name} 프로그램의 증권사 조회 실패</b> {b.note}</p> })}
    {!d.same && <p className="warnbar" role="alert"><b>주문과 감시 프로그램의 버전이 다름</b> 새 주문 없음 · 두 프로그램을 다시 켜면 재개</p>}
    {d.state.state !== 'OK' && <Halted d={d} send={send} busy={busy} />}
    {lost.map(({ p, o }) => <p key={o.id} className="warnbar" role="alert"><b>접수 여부 확인 필요</b> {p.name} {SIDE[p.side]} {won(o.qty)}주 · {won(o.price)}원 · 증권사 앱의 모의투자 주문 내역 확인
      <button className="lk" disabled={busy} onClick={() => void send('NOT_SENT', { order: o.id })}>내역에 없음</button></p>)}
    {ending && <div className="keep"><b>운용 종료 방법</b><p className="note">매도 후 종료: 새 매수 중단, 다음 매도 시각에 보유 종목 전량 매도. 즉시 종료: 매도 없이 종료, 남은 종목은 성적에서 제외.</p>
      <div className="tools"><button className="lk main" disabled={busy} onClick={() => void end(false)}>매도 후 종료</button><button className="lk" disabled={busy} onClick={() => void end(true)}>즉시 종료</button><button className="lk" onClick={() => setEnding(false)}>취소</button></div></div>}
    <div className="stack tight"><div className="chips">{(['ORDER', 'GUARD'] as const).map(k => d.beats[k]?.alive && <span key={k}><i className="pulse" /> {PROGRAM[k][0]} 프로그램 켜짐</span>)}{r && d.state.state === 'OK' && d.same && d.beats.ORDER?.alive && d.beats.GUARD?.alive && <span>주문 정상</span>}{r?.closing && <span>종료 예약 · 다음 매도 시각에 전량 매도</span>}
      {r && (t ? <span className="faint">주문 {hm(t.first)}~{hm(t.last)} · 마감 전 매도 {hm(t.sell[0]!)}~{hm(t.sell.at(-1)!)}</span> : <span className="faint">오늘 휴장</span>)}</div>
    <div role="status" className="stack tight">{said && <p className="warnbar">{said}</p>}{d.asks.slice(0, 2).map(a => <p key={a.id} className="note">{hm(a.at)} {ASK[a.kind]} 요청 · {a.done_at ? `${a.ok ? '' : '거부: '}${a.result}` : '처리 중'}</p>)}</div></div>
  </Card>
}

function Halted({ d, send, busy }: { d: PaperPage; send: Send; busy: boolean }) {
  const [note, setNote] = useState(''), [adopt, setAdopt] = useState(false), full = d.state.state === 'FULL_HALT', wrong = d.run ? (d as On).recon.last?.items ?? [] : [], can = wrong.every(i => i.mine && i.broker && (i.kept ?? i.mine) === i.mine)
  return <div className="keep halt" role="alert"><p><b>{full ? '전체 정지' : '매수 정지'}</b> {d.state.reasons.join(' · ')}{d.state.at && ` · ${mdk(d.state.at)} ${hm(d.state.at)}`}</p>
    {!full ? <p className="note">매도는 계속 · 시계 차이는 맞으면 바로, 나머지는 다음 거래일에 재개</p> : <form className="stack tight" onSubmit={e => { e.preventDefault(); void send('RELEASE', { adopt }, note).then(ok => { if (ok) setNote('') }) }}>
      <p className="note">해제 전 매수·매도 없음 · 해제 시 계좌와 주문 내역을 다시 대조</p>
      {wrong.length > 0 && !can && <p className="note">수량 맞춤 불가 · 즉시 종료 후 모의 계좌를 정리하고 새로 시작</p>}
      {wrong.length > 0 && can && <label className="check"><input type="checkbox" checked={adopt} onChange={e => setAdopt(e.target.checked)} />보유 수량을 모의 계좌에 맞춤 ({wrong.map(i => `${i.name} ${won(i.mine)}→${won(i.broker)}주`).join(', ')})</label>}
      <div className="tools"><input type="text" aria-label="해제 사유" placeholder="해제 사유 (5자 이상)" minLength={5} maxLength={200} required value={note} onChange={e => setNote(e.target.value)} /><button className="lk main" disabled={busy || note.trim().length < 5}>정지 해제</button></div></form>}
  </div>
}

function Running({ d, send, busy }: { d: On; send: Send; busy: boolean }) {
  const k = d.kpi, need = d.checks.rows.filter(c => !c.ok).length
  return <>
    <section className="kpi" aria-label="운용 요약">
      <Kpi label="평가금액 · 지출 비용 차감" value={k.worth === null ? '−' : `${won(k.worth)}원`}>운용 금액 {won(d.run.capital)}원</Kpi>
      <Kpi label="누적 수익률" value={k.cum === null ? '−' : pct(k.cum)} tone={tone(k.cum)}>실제 체결과 다를 수 있음</Kpi>
      <Kpi label="오늘 변동" value={k.today_won === null ? '−' : `${signed(k.today_won)}원`} tone={tone(k.today_won)}>{k.today !== null && `${pct(k.today)} · −${d.limit.loss * 100}%에서 매수 정지`}</Kpi>
      <Kpi label="보유 자리" value={`${k.slots}/${d.run.slots}`}>현금 {won(k.cash)}원</Kpi>
    </section>
    <Plan d={d} send={send} busy={busy} />
    <Held d={d} />
    <div className="g2"><Curve d={d} /><Recon d={d} /></div>
    <Trades d={d} />
    <Fold title={`소액 실전 전환 조건 · ${!d.checks.counts ? '연습은 심사 제외' : need ? `${need}개 미달` : '모두 충족'}`} id="paper.checks"><Checks d={d} /></Fold>
    <Fold title="주문과 정지 기록" id="paper.log"><Log d={d} /></Fold>
  </>
}

/** 한 종목의 주문들을 한 줄로 줄인 것 */
function outcome(p: PaperPlan, d: On): { text: ReactNode; dim: boolean } {
  const o = p.orders.at(-1), t = d.times
  if (!o) return p.result ? { text: `${p.side === 'BUY' ? '매수' : '매도'} 안 함 · ${p.result}`, dim: true } : { text: t && d.day?.today ? `대기 · ${hm(p.part === 'CLOSE' ? t.sell[0]! : t.first)}` : '대기', dim: false }
  return { text: `${STATUS[o.status]}${o.status === 'NOT_SENT' || o.status === 'REJECTED' ? ` · ${o.note ?? ''}` : ''}${p.result && o.status !== 'FILLED' ? ` · ${p.result}` : ''}`, dim: false }
}
const each = (o: PaperOrder) => `${o.attempt}차 ${won(o.price)}원 ${won(o.qty)}주 · 체결 ${won(o.filled)}주${o.canceled ? ` · 취소 ${won(o.canceled)}주` : ''}${o.sent_at ? ` · ${hm(o.sent_at)}` : ''}\n수량 기준 ${LIMIT[o.binding] ?? '보유 수량'}`

function Plan({ d, send, busy }: { d: On; send: Send; busy: boolean }) {
  const y = d.day
  return <Card title={y && !y.today ? `${mdk(y.day)} 주문` : '오늘의 주문'} sub={y && `${hm(y.planned_at)} 계획 저장${y.done_at ? ' · 마감 대조 완료' : ''}`}>
    {y?.no_buy && <p className="warnbar">새 매수 없음 · {y.no_buy}</p>}
    {!y ? <p className="empty">계획 없음 · 개장 50분 전부터 작성</p> : !d.plan.length ? <p className="empty">매수·매도 대상 없음</p> :
      <div className="scroll"><table className="list"><thead><tr><th>종목</th><th className="l">구분</th><th className="w1" data-tip="매수는 이 가격을 넘으면 주문하지 않음">매수 상한</th><th className="w1">주문가</th><th>체결</th><th className="l">상태</th></tr></thead>
        <tbody>{d.plan.map(p => { const o = p.orders.at(-1), did = p.orders.reduce((n, x) => n + x.filled, 0), s = outcome(p, d), can = y.today && p.side === 'BUY' && !p.result && !p.orders.length && !y.done_at
          return <tr key={p.symbol + p.side} className={s.dim ? 'dim' : ''}><th><a href={`#/stock/${p.symbol}`}>{p.name}</a> <small>{p.reasons.join(', ')}</small></th><td className="l"><Tag kind={p.side === 'BUY' ? 'r' : 'b'}>{SIDE[p.side]}</Tag></td>
            <td className="w1">{p.cap ? `${won(p.cap)}원` : '−'}</td><td className="w1">{o ? `${won(o.price)}원` : '−'}</td><td>{o ? <span data-tip={p.orders.map(each).join('\n')} tabIndex={0}>{won(did)}/{won(Math.max(...p.orders.map(x => x.qty)))}주</span> : '−'}</td>
            <td className="l">{s.text}{can && <> <button className="lk mini" disabled={busy} aria-label={`${p.name} 오늘 매수에서 제외`} onClick={() => void send('SKIP', { symbol: p.symbol })}>오늘 제외</button></>}</td></tr> })}</tbody></table></div>}
  </Card>
}

function Held({ d }: { d: On }) {
  const long = (h: PaperHeld) => h.limit ? `${h.days}/${h.limit}일` : `${h.days}일`
  return <Card title="모의 보유 종목" sub={d.kpi.priced_at && `${hm(d.kpi.priced_at)} 가격 기준`}>
    {!d.held.length ? <p className="empty">보유 종목 없음</p> : <div className="scroll"><table className="list"><thead><tr><th>종목</th><th data-tip="산 날을 1일로 센 거래일">보유일</th><th className="w1">수량</th><th className="w1">매입가</th><th>현재가</th><th className="w1">평가금액</th><th data-tip="지금 팔 때 낼 수수료와 세금까지 차감한 추정값">평가손익</th></tr></thead>
      <tbody>{d.held.map(h => <tr key={h.symbol}><th><a href={`#/stock/${h.symbol}`}>{h.name}</a>{h.stop && <small> 손절 {won(h.stop)}원</small>}</th><td>{long(h)}</td><td className="w1">{won(h.qty)}주</td><td className="w1">{won(h.avg)}원</td><td>{h.price === null ? '−' : `${won(h.price)}원`}</td>
        <td className="w1">{h.value === null ? '−' : `${won(h.value)}원`}</td><td className={tone(h.net)}>{h.net === null ? '−' : <><b>{pct(h.ret!)}</b> <small>{signed(h.net)}원</small></>}</td></tr>)}</tbody></table></div>}
  </Card>
}

function Curve({ d }: { d: On }) {
  return <Card title="평가금액 추이" sub="마감 기준 · 지출 비용 차감">{d.curve.length < 2 ? <p className="empty">마감 기록 2일부터 표시</p> :
    <LineChart days={d.curve.map(c => c.d)} series={[{ name: '', values: d.curve.map(c => c.v), color: ME, bold: true }]} refLine={{ v: d.run.capital, name: '운용 금액' }} height={220} format={v => `${won(v / 1e4)}만`} label={`평가금액 ${won(d.curve[0]!.v)}원에서 ${won(d.curve.at(-1)!.v)}원`} />}</Card>
}

function Recon({ d }: { d: On }) {
  const r = d.recon, l = r.last
  return <Card title="계좌 대조" sub="프로그램 기록과 모의 계좌 비교">
    {!l ? <p className="empty">대조 전</p> : <>
      <dl className="vals"><div><dt>마지막 대조</dt><dd>{md(l.at)} {hm(l.at)}</dd></div><div><dt>보유 수량</dt><dd><Result ok={!l.items.length} words={[`${l.count}종목 일치`, `${l.items.length}종목 불일치`, '']} /></dd></div>
        <div><dt data-tip="프로그램이 내지 않은 주문">기록에 없는 주문</dt><dd><Result ok={!l.strangers} words={['없음', `${l.strangers}건`, '']} /></dd></div><div><dt>누적 불일치</dt><dd>{won(r.n)}회 중 {won(r.bad)}회</dd></div>
        {r.cash && <><div><dt data-tip="운용 금액에서 체결 금액과 예상 비용을 뺀 값">운용 현금 ({md(r.cash.day)})</dt><dd>{won(r.cash.cash)}원</dd></div><div><dt data-tip="운용에 쓰지 않는 금액 포함">모의 계좌 현금</dt><dd>{r.cash.broker_cash === null ? '−' : `${won(r.cash.broker_cash)}원`}</dd></div></>}</dl>
      {l.items.length > 0 && <div className="scroll"><table className="list"><thead><tr><th>불일치 종목</th><th data-tip="체결만 더한 수량">체결 합계</th><th data-tip="주문 프로그램이 적은 수량">보유 기록</th><th>계좌</th></tr></thead><tbody>{l.items.map(i => <tr key={i.symbol}><th>{i.name}</th><td>{won(i.mine)}주</td><td>{won(i.kept ?? i.mine)}주</td><td>{won(i.broker)}주</td></tr>)}</tbody></table></div>}</>}
  </Card>
}

function Trades({ d }: { d: On }) {
  const [all, setAll] = useState(false), t = d.trades
  return <Card title="끝난 매매" sub={t.n > 0 && <>{t.n}건 · 이익 {t.wins}건 · 평균 <span className={tone(t.mean)}>{pct(t.mean!)}</span> · 합계 <span className={tone(t.net)}>{signed(t.net)}원</span></>}>
    {!t.n ? <p className="empty">매도까지 끝난 종목 없음</p> : <div className="scroll"><table className="list"><thead><tr><th>종목</th><th>매수일</th><th>매도일</th><th className="w1">보유일</th><th className="w1">매수 금액</th><th data-tip="수수료와 세금 추정값 차감">손익</th></tr></thead>
      <tbody>{(all ? t.rows : t.rows.slice(0, FIRST)).map(r => <tr key={r.symbol + r.opened_on}><th><a href={`#/stock/${r.symbol}`}>{r.name}</a></th><td>{md(r.opened_on)}</td><td>{md(r.closed_on)}</td><td className="w1">{r.days}일</td><td className="w1">{won(r.buy)}원</td><td className={tone(r.net)}><b>{pct(r.ret)}</b> <small>{signed(r.net)}원</small></td></tr>)}</tbody></table></div>}
    {!all && t.rows.length > FIRST && <button className="lk" onClick={() => setAll(true)}>{t.rows.length - FIRST}건 더 보기</button>}
  </Card>
}

const CHECK = { days: ['대조가 모두 맞은 거래일', '일'], trips: ['매도까지 끝난 매매', '건'], wrong: ['보유 수량 불일치', '건'], twice: ['중복 주문·외부 주문', '건'], drills: ['고장 훈련 통과', '종'] } as const

function Checks({ d }: { d: On }) {
  return <><div>{d.checks.rows.map(c => { const [name, unit] = CHECK[c.id], part = c.need ? Math.min(1, c.value / c.need) : c.value ? 0 : 1
    return <div className="goal" key={c.id}><span>{name}</span><div className="trk" role="img" aria-label={`${name} ${c.value}${unit}`}><i style={{ left: 0, width: `${part * 100}%`, background: ME }} /></div><b>{c.need ? `${c.value}/${c.need}${unit}` : `${c.value}${unit}`}</b><Result ok={c.ok} words={['충족', '미달', '']} /></div> })}</div>
    <p className="note">수익률은 조건에서 제외 · 모의투자의 체결은 실제 체결률과 다름{!d.checks.counts && ' · 연습 기록은 모두 충족해도 심사에 미사용'}</p>
    <Drills d={d} /></>
}

const Drills = ({ d }: { d: PaperPage }) => <div className="stack tight"><h3>고장 훈련</h3><dl className="qa">{d.drills.map(x => <div key={x.name}><dt>{x.name}</dt><dd>{x.detail || (x.ok === null ? '훈련 전' : '')}{x.at && <span className="faint"> · {mdk(x.at)}</span>}</dd>
  {x.ok === null ? <span aria-label="훈련 전">−</span> : <Icon name={x.ok ? 'check' : 'close'} className={x.ok ? '' : 'no'} />}</div>)}</dl></div>

function Log({ d }: { d: On }) {
  if (!d.log.length) return <p className="empty">기록 없음</p>
  return <div className="scroll"><table className="text"><thead><tr><th>시각</th><th>종류</th><th>내용</th></tr></thead><tbody>{d.log.map((e, i) => {
    const b = e.body, [kind, text] = e.what === 'ORDER' ? [`${SIDE[e.side!]} ${EVENT[e.kind] ?? STATUS[e.kind as OrderStatus] ?? e.kind}`, [e.name, b.filled ? `체결 ${won(b.filled)}주` : '', b.canceled ? `취소 ${won(b.canceled)}주` : '', b.why ?? b.text].filter(Boolean).join(' · ')]
      : e.what === 'STATE' ? [{ OK: '정지 해제', BUY_HALT: '매수 정지', FULL_HALT: '전체 정지' }[e.kind] ?? e.kind, [...(b.reasons ?? []), e.note].filter(Boolean).join(' · ') || '다음 거래일 재개']
        : [`${ASK[e.kind as PaperKind]} 요청`, `${b.ok ? '' : '거부: '}${b.result ?? ''}`]
    return <tr key={i}><th>{md(e.at)} {hm(e.at)}</th><td>{kind}</td><td>{text}</td></tr> })}</tbody></table></div>
}

/** 운용을 시작하기 전. 무엇이 준비됐고, 어떤 전략을 어떤 증거로 고르는지 */
function Start({ d, send, busy }: { d: PaperPage; send: Send; busy: boolean }) {
  const [picked, pick] = useState<string | null>(null), c = d.choices.find(x => x.id === picked) ?? d.choices[0], left = d.drills.filter(x => !x.ok).length
  const ready = [...(['ORDER', 'GUARD'] as const).map(k => ({ name: `${PROGRAM[k][0]} 프로그램`, ok: !!d.beats[k]?.alive, words: ['켜짐', '꺼짐'] })), { name: '두 프로그램의 버전', ok: d.beats.ORDER?.alive && d.beats.GUARD?.alive ? d.same : null, words: ['같음', '다름'] },
    { name: '모의투자 계좌 연결', ok: (['ORDER', 'GUARD'] as const).every(k => d.beats[k]?.alive && d.beats[k].ready), words: ['확인', '미확인'] }, { name: '고장 훈련', ok: !left, words: ['통과', `${d.drills.length}종 중 ${left}종 미통과`] }]
  return <><div className="pair">
    <Card title="전략 선택" sub="한 번에 하나">{!c ? <p className="empty">고를 수 있는 전략 없음 · 예측이나 급등 관찰 기록이 쌓이면 표시</p> : <>
      <div className="stack tight" role="radiogroup" aria-label="전략">{d.choices.map(x => <label key={x.id} className="check"><input type="radio" name="strategy" checked={x === c} onChange={() => pick(x.id)} />{x.name} <Tag kind={x.ready ? 'ok' : ''}>{x.ready ? '모의투자 가능' : '연습만 가능'}</Tag></label>)}</div>
      <h3>관찰 기록</h3><Goals checks={c.checks} />
      <p className="note">{c.ready ? '관찰 조건 충족 · 모의투자 기록은 소액 실전 심사에 사용' : '관찰 조건 미달 · 연습 기록은 소액 실전 심사에서 제외'}</p>
      <button className="lk main" disabled={busy || ready.some(r => !r.ok)} onClick={() => void send('START', { strategy: c.id })}>{c.ready ? '모의투자' : '연습'} 시작</button></>}</Card>
    <Card title="시작 준비"><ul className="steps">{ready.map(r => <li key={r.name}><span>{r.name}</span><Result ok={r.ok} words={[r.words[0]!, r.words[1]!, '미확인']} /></li>)}</ul>
      <p className="note">운용 금액 최대 {won(d.limit.total)}원 · 종목당 최대 {won(d.limit.symbol)}원 · 시작할 때 모의 계좌의 보유 종목이 없어야 함</p></Card></div>
    <Fold title="고장 훈련 결과" id="paper.drills"><Drills d={d} /></Fold>
    {d.past.length > 0 && <Card title="지난 운용"><div className="scroll"><table className="list"><thead><tr><th>전략</th><th>기간</th><th className="w1">거래일</th><th className="w1">끝난 매매</th><th>누적 수익률</th></tr></thead>
      <tbody>{d.past.map(p => <tr key={p.id}><th>{p.name} <small>{KIND[p.kind]}</small></th><td>{md(p.from)}~{md(p.to)}</td><td className="w1">{p.days}일</td><td className="w1">{p.trips}건</td><td className={tone(p.cum)}>{p.cum === null ? '−' : pct(p.cum)}</td></tr>)}</tbody></table></div></Card>}</>
}

const Rules = ({ d }: { d: PaperPage }) => <Help title="주문 규칙과 정지 조건">
  <p>주문: 증권사의 모의투자 계좌에만 전송. 실계좌 주문 기능 없음. 매수는 매도 1호가, 매도는 매수 1호가의 지정가 주문. 매도를 먼저 처리.</p>
  <p>시각: 개장 10분 뒤 첫 주문, 15분 뒤 남은 매도 재주문, 20분 뒤 미체결 취소. 마지막 보유일의 매도는 마감 20분 전부터 11분 전까지.</p>
  <p>비용: 평가금액은 이미 낸 수수료와 세금만 차감. 보유 종목의 평가손익은 지금 팔 때 낼 비용까지 차감하므로 합계가 서로 다름.</p>
  <p>수량: 종목 한도 {won(d.limit.symbol)}원, 전체 한도 {won(d.limit.total)}원, 주문 가능 현금, 20일 평균 거래대금의 0.1% 가운데 가장 작은 금액. 매수 상한을 넘거나 호가가 60초 넘게 멈춘 종목은 주문하지 않음.</p>
  <p>전체 정지: 보유 수량 불일치, 프로그램 밖의 주문, 같은 주문 두 건, 접수 미확인 10분, 증권사 연결 끊김 30초, 주문 시간 중 주문 프로그램 신호 없음 30초, 긴급 정지. 미체결 주문을 취소하고 직접 해제할 때까지 중단.</p>
  <p>매수 정지: 하루 손실 {d.limit.loss * 100}%, 같은 이유의 주문 거절 3번은 다음 거래일에 재개. 증권사와 시계가 2초 넘게 차이 나면 맞을 때까지.</p>
  <p>프로그램: 주문과 감시를 따로 실행. 감시는 계좌 대조와 정지·해제만 담당하고 주문 기능 없음. 감시의 신호가 30초 끊기면 새 주문 중단.</p>
  <p>손익: 수수료와 세금은 추정값. 모의투자는 체결 물량이 실제 시장과 달라 수익률을 실제 성과로 보지 않음.</p>
</Help>
