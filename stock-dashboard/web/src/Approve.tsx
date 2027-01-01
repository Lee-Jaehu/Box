import { useEffect, useRef, useState } from 'react'
import { get, usePoll, type ApprovalPage, type Given, type Offer } from './api'
import { amt, hm, hush, isCovered, mdk, pct, won } from './format'
import { canPasskey, enroll, enter, why } from './passkey'
import { Card, Fail, Fold, Help, Icon, Result, Tag, Wait } from './ui'

const SIDE = { BUY: '매수', SELL: '매도' } as const
const BOUND: { [id: string]: string } = { approved: '승인 수량', held: '보유 수량', symbol: '종목 한도', total: '전체 한도', cash: '예수금', volume: '거래대금 0.1%' }
const GATE = { observe: ['예측 관찰 조건', '개'], paper: ['모의투자 전환 조건', '개'], practice: ['승인 연습', '거래일'], sender: ['실계좌 주문 전송 기능', ''] } as const
type Open = ApprovalPage & { day: string }
const key = (o: { symbol: string; side: string }) => o.side + o.symbol
const most = (o: Offer, qty: number) => qty * (o.cap ?? o.close)

export function ApprovePage() {
  const got = usePoll<ApprovalPage>('/api/approvals', 10, 30), d = got.data
  if (!d) return <Wait got={got} what="승인 자료" />
  return <><Fail got={got} what="승인 자료" />
    {d.day ? <Today key={d.day} d={d as Open} retry={got.retry} /> : <Card className="bare" title={<>주문 승인 <Tag kind="warn">승인 연습</Tag></>}><p className="empty">승인할 예측 없음 · 모델 검증을 통과한 예측이 있으면 전날 21:10부터 표시</p><Only /></Card>}
    <Fold title={`실계좌 주문 시작 조건 · ${d.gate.filter(g => g.need !== null && g.value < g.need).length}개 미달`} id="approve.gate"><Gate d={d} /></Fold>
    {d.past.length > 0 && <Fold title={`지난 승인 · ${d.past.length}건`} id="approve.past"><Past rows={d.past} /></Fold>}
  </>
}

const Only = () => <p className="note">실계좌 주문 전송 없음 · 승인과 주문 직전 확인 결과만 기록</p>

/** 고르고, 다시 보고, 패스키로 확인하는 세 단계. 한 번 눌러서 승인되는 단추는 두지 않는다 */
function Today({ d, retry }: { d: Open; retry: () => void }) {
  const [picked, pick] = useState<Record<string, number>>({}), [said, say] = useState<{ ok: boolean; text: string } | null>(null), [busy, setBusy] = useState(false)
  const box = useRef<HTMLDialogElement>(null)
  const live = new Set(d.given.filter(g => !g.revoked_at).map(key)), open = d.phase === 'RESERVED' || d.phase === 'NOW'
  const offers = [...d.sells, ...d.buys], chosen = offers.filter(o => key(o) in picked && !live.has(key(o)) && !stopped(o, d)), buys = chosen.filter(o => o.side === 'BUY')
  const sum = buys.reduce((n, o) => n + most(o, picked[key(o)]!), 0), bad = chosen.some(o => !(picked[key(o)]! >= 1 && picked[key(o)]! <= o.qty))
  const over = sum > d.room.left ? '남은 한도 초과' : buys.length > d.room.slots_left ? `매수는 ${d.room.slots_left}종목까지` : bad ? '수량 확인 필요' : isCovered() ? '금액 숨기기 해제 후 승인' : null
  const drop = async (g: Given) => {
    setBusy(true); say(null)
    try { await get(`/api/approvals/${g.id}`, undefined, { method: 'DELETE' }); say({ ok: true, text: `${g.name} 승인 취소` }) } catch (e) { say({ ok: false, text: `취소 실패: ${why(e)}` }) } finally { setBusy(false); retry() }
  }
  const row = { d, picked, pick, open, live }
  return <>
    <Card className="bare" title={<>{mdk(d.day)} 주문 승인 <Tag kind="warn">승인 연습</Tag></>} sub={`${hm(d.saved_at)} 저장한 예측 기준${d.demo ? ` · 예시 시각 ${hm(d.at)}` : ''}`}>
      {d.halt && <p className="warnbar" role="alert"><b>{d.halt.state === 'FULL_HALT' ? '전체 정지' : '매수 정지'}</b> {d.halt.reasons.join(' · ')}</p>}
      {!d.halt && d.no_buy && <p className="warnbar"><b>새 매수 없음</b> {d.no_buy}</p>}
      <ol className="when" aria-label="승인 일정"><li aria-current={d.phase === 'RESERVED' ? 'step' : undefined}><b>예약 승인</b>{mdk(d.opens)} {hm(d.opens)}~</li><li aria-current={d.phase === 'NOW' ? 'step' : undefined}><b>주문 직전 확인</b>{hm(d.first)}~{hm(d.until)}</li><li aria-current={d.phase === 'CLOSED' ? 'step' : undefined}><b>승인 종료</b>{hm(d.until)}</li></ol>
      <Only />
    </Card>
    <div role="status" className="sayso">{said && <p className={said.ok ? 'okbar' : 'warnbar'}>{said.text}</p>}</div>
    {d.given.length > 0 && <Card title="승인 내역" sub={`${d.given.filter(g => !g.revoked_at).length}건 유효`}><ul className="gave">{d.given.map(g => <li key={g.id} className={g.revoked_at ? 'dim' : ''}><div><Tag kind={g.side === 'BUY' ? 'r' : 'b'}>{SIDE[g.side]}</Tag> <a href={`#/stock/${g.symbol}`}>{g.name}</a><small>{limit(g)} · {hm(g.at)} {g.by}</small></div>
      <div className="end"><State g={g} d={d} />{!g.revoked_at && !g.checked_at && open && <button className="lk" disabled={busy} aria-label={`${g.name} 승인 취소`} onClick={() => void drop(g)}>승인 취소</button>}</div></li>)}</ul></Card>}
    {d.phase === 'CLOSED' ? <p className="empty">오늘 승인 시간 종료 · 다음 거래일 승인은 21:10부터</p> : <>
      {d.sells.length > 0 && <Card title="매도 대상" sub="전날 청산 판정 · 매수 1호가로 주문"><ul className="give">{d.sells.map(o => <Line key={key(o)} o={o} {...row} />)}</ul></Card>}
      <Card title="매수 대상" sub={`모델 선정 ${d.buys.length}종목 · 남은 한도 ${amt(won(d.room.left))}원, ${d.room.slots_left}종목`}>
        {d.buys.length ? <ul className="give">{d.buys.map(o => <Line key={key(o)} o={o} {...row} />)}</ul> : <p className="empty">모델 선정 종목 없음</p>}
        <Help>승인은 최대 수량과 매수 상한을 정합니다. 주문 직전에 종목 한도 {won(d.room.symbol)}원, 전체 한도 {won(d.room.total)}원, 예수금, 20일 평균 거래대금의 0.1%를 다시 계산해 승인 수량과 비교하고 가장 작은 수량을 씁니다. 매도 1호가가 매수 상한보다 높거나, 승인한 뒤 새 공시·거래 제한·권리락이 생기면 제외합니다.</Help>
      </Card>
      {!open ? <p className="note">{mdk(d.opens)} {hm(d.opens)}부터 승인 가능</p> : chosen.length > 0 && <div className="sum"><div><b>{`${[buys.length && `매수 ${buys.length}`, chosen.length - buys.length && `매도 ${chosen.length - buys.length}`].filter(Boolean).join(' · ')}종목 선택`}</b>
        <span className={over ? 'old' : ''}>{over ?? `매수 최대 ${amt(won(sum))}원 · 남은 한도 ${amt(won(d.room.left))}원`}</span></div>
        <button className="go" disabled={!!over || busy} onClick={() => { say(null); box.current!.showModal() }}>승인 내용 확인</button></div>}
    </>}
    <dialog ref={box} aria-labelledby="ap" onClick={e => { if (e.target === e.currentTarget && !busy) e.currentTarget.close() }}><Confirm d={d} rows={chosen} qty={picked} sum={sum} busy={busy} setBusy={setBusy} close={() => box.current!.close()}
      done={text => { box.current!.close(); pick({}); say({ ok: true, text }); retry(); scrollTo(0, 0) }} /></dialog>
  </>
}

const stopped = (o: Offer, d: ApprovalPage) => d.halt?.state === 'FULL_HALT' ? '전체 정지' : o.blocked ?? (o.side === 'BUY' ? d.no_buy ?? null : null)
const limit = (g: Given) => `최대 ${amt(won(g.max_qty))}주${g.bound ? ` · 상한 ${won(g.bound)}원` : ''}`

function Line({ o, d, picked, pick, open, live }: { o: Offer; d: Open; picked: Record<string, number>; pick: (v: Record<string, number>) => void; open: boolean; live: Set<string> }) {
  const id = key(o), on = id in picked, no = stopped(o, d), given = live.has(id), can = open && !no && !given, qty = picked[id] ?? o.qty
  const set = (v: number | null) => { const next = { ...picked }; if (v === null) delete next[id]; else next[id] = v; pick(next) }
  return <li className={no ? 'dim' : ''}>
    <input type="checkbox" id={id} aria-label={`${o.name} ${SIDE[o.side]} 승인 선택`} checked={on && can} disabled={!can} onChange={e => set(e.target.checked ? o.qty : null)} />
    <div className="who"><a href={`#/stock/${o.symbol}`}>{o.name}</a><small>{o.side === 'BUY' ? `수익 확률 ${(o.prob! * 100).toFixed(0)}% · 기대수익률 ${pct(o.exp!)}` : `${o.reasons!.join(', ')} · 매입가 대비 ${pct(o.close / o.avg! - 1)}`}</small>
      {o.news?.map((n, i) => <small className="old" key={i}>새 공시: {n}</small>)}{o.ex_dates?.map(x => <small className="old" key={x}>{mdk(x)} 권리락</small>)}</div>
    {no || given ? <span className="why">{given ? <Result ok words={['승인됨', '', '']} /> : no}</span> : <>
      <label className="many">최대 수량<span>{!isCovered() && <input type="number" inputMode="numeric" min={1} max={o.qty} value={qty || ''} disabled={!on} aria-label={`${o.name} 최대 수량`} aria-invalid={on && !(qty >= 1 && qty <= o.qty)} onChange={e => set(Math.max(0, Math.floor(+e.target.value)))} />}{isCovered() ? '' : '/ '}{amt(won(o.qty))}주</span></label>
      <dl><div><dt>{o.cap ? '매수 상한' : '전일 종가'}</dt><dd>{won(o.cap ?? o.close)}원</dd></div><div><dt>{o.cap ? '최대 금액' : '예상 금액'}</dt><dd>{amt(won(most(o, qty)))}원</dd></div></dl></>}
  </li>
}

function State({ g, d }: { g: Given; d?: Open }) {
  if (g.revoked_at) return <span className="faint">취소 · {hm(g.revoked_at)}</span>
  if (g.checked_at) return g.reason ? <span><Result ok={false} words={['', '제외', '']} /> <small>{hush(g.reason)}</small></span> : <span><Result ok words={['통과', '', '']} /> <small>{won(g.price!)}원 {amt(won(g.qty!))}주 · {BOUND[g.binding!] ?? ''}</small></span>
  return <span className={d && d.phase !== 'CLOSED' ? 'faint wait' : 'old'}>{d && d.phase !== 'CLOSED' ? `${hm(d.first)} 확인 대기` : '확인 누락'}</span>
}

/** 마지막 확인. 5분 안에 패스키로 확인했으면 다시 묻지 않는다 */
function Confirm({ d, rows, qty, sum, busy, setBusy, close, done }: { d: Open; rows: Offer[]; qty: Record<string, number>; sum: number; busy: boolean; setBusy: (v: boolean) => void; close: () => void; done: (text: string) => void }) {
  const [error, say] = useState<string | null>(null), [now, tick] = useState(Date.now)
  useEffect(() => { const t = window.setInterval(() => tick(Date.now()), 5000); return () => window.clearInterval(t) }, [])
  const fresh = !!d.confirmed && Date.parse(d.confirmed) > now + 10_000, here = location.hostname === 'localhost', make = here && !d.passkey
  const place = location.hostname === '127.0.0.1' ? 'localhost 주소로 접속 필요' : !canPasskey() ? '이 브라우저에서 패스키 사용 불가' : null
  const go = async () => {
    setBusy(true); say(null)
    try {
      if (make) await enroll((await get<{ code: string }>('/api/devices/code', undefined, { method: 'POST' })).code, '이 PC')
      else if (!fresh) await enter()
      await get('/api/approvals', undefined, { method: 'POST', body: { day: d.day, items: rows.map(o => ({ symbol: o.symbol, side: o.side, max_qty: qty[key(o)], price_bound: o.cap ?? null })) } })
      done(`${rows.length}종목 승인 · ${hm(d.first)}에 주문 직전 확인`)
    } catch (e) { say(why(e)) } finally { setBusy(false) }
  }
  return <div>
    <div className="head"><h2 id="ap">{mdk(d.day)} 주문 승인</h2><button className="icon" aria-label="닫기" disabled={busy} onClick={close}><Icon name="close" /></button></div>
    <ul className="gave">{rows.map(o => <li key={key(o)}><div><Tag kind={o.side === 'BUY' ? 'r' : 'b'}>{SIDE[o.side]}</Tag> <b>{o.name}</b><small>{o.cap ? `${won(o.cap)}원 이하` : '매수 1호가'}</small></div><div className="end"><b>최대 {won(qty[key(o)] ?? 0)}주</b><small>{o.cap ? `${won(most(o, qty[key(o)] ?? 0))}원` : `약 ${won(most(o, qty[key(o)] ?? 0))}원`}</small></div></li>)}</ul>
    {sum > 0 && <div className="row"><span>매수 최대 금액</span><b>{won(sum)}원</b></div>}
    <p className="note">유효 시간 {mdk(d.until)} {hm(d.until)}까지 · 확인 전까지 취소 가능 · 실계좌 주문 전송 없음</p>
    {(error || place) && <p className="warnbar" role="alert">{error ?? place}</p>}
    <button className="go" disabled={busy || !!place || !rows.length} onClick={() => void go()}>{busy ? '확인 중…' : make ? '이 PC에 패스키 등록 후 승인' : fresh ? '승인' : '패스키 확인 후 승인'}</button>
  </div>
}

function Gate({ d }: { d: ApprovalPage }) {
  return <Card className="bare"><ul className="gate">{d.gate.map(g => { const [name, unit] = GATE[g.id]
    return <li key={g.id}><span>{name}</span><b>{g.id === 'sender' ? '없음' : g.need === null ? `${g.value}${unit}` : `${g.value}/${g.need}${unit}`}</b>{g.need !== null && <Result ok={g.value >= g.need} words={['충족', '미달', '']} />}</li> })}</ul>
    <p className="note">조건을 모두 충족해도 자동 전환 없음 · 모의투자 연습 운용은 조건에서 제외</p></Card>
}

function Past({ rows }: { rows: Given[] }) {
  return <Card className="bare"><ul className="gave">{rows.map(g => <li key={g.id} className={g.revoked_at ? 'dim' : ''}><div><span className="faint">{mdk(g.day)}</span> {g.name} <small>{SIDE[g.side]} · {limit(g)}</small></div><div className="end"><State g={g} /></div></li>)}</ul></Card>
}
