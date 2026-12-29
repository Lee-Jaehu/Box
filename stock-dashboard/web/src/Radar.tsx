import { useEffect, useState } from 'react'
import { usePoll } from './api'
import { pct, tone, won } from './format'

const status = {waiting:'진입 대기',open:'모의 보유',closed:'모의 청산',skipped:'진입 제외',unknown:'산정 불가'}
type RadarData = {ready:false} | {ready:true; date:string; target:string; scanned:number; upcoming:boolean
  rows:{symbol:string;name:string;surge:number;relative:number;change:number;pos:number;risk:number}[]
  history:{day:string;name:string;symbol:string;status:keyof typeof status;entry?:number;exit?:number;gross?:number}[]}

export function Radar({background=false, standalone=false}:{background?:boolean;standalone?:boolean}) {

  const [notify, setNotify] = useState(() => {
    try { return 'Notification' in window && Notification.permission === 'granted' && localStorage.getItem('radar.notify') === '1' }
    catch { return false }
  })
  const {data:d,error} = usePoll<RadarData>(background && !notify ? null : "/api/radar", 60)
  const [problem,setProblem] = useState('')
  async function toggle() {
    try {
      if (!notify && (!('Notification' in window) || await Notification.requestPermission() !== 'granted')) {
        setProblem('이 브라우저에서 알림을 허용할 수 없습니다.'); return
      }
      localStorage.setItem('radar.notify', notify ? '0' : '1')
      setNotify(!notify); setProblem('')
    } catch { setProblem('알림 설정 실패') }
  }
  useEffect(() => {
    if (!notify || error || !d?.ready || !d.upcoming || !d.rows.length) return
    try {
      if (localStorage.getItem('radar.sent') === d.date) return
      new Notification('급등 관찰 · ' + d.target, {body:d.rows.map(r => r.name).join(', ') + ' · 미검증 조건검색', tag:'stockdash-radar'})
      localStorage.setItem('radar.sent', d.date)
    } catch { setProblem('브라우저 알림 전송 실패') }
  }, [d, error, notify])
  if (background) return problem ? <p role="alert">{problem}</p> : null
  return <section className="card">
    <div className="head"><div>{!standalone && <h2>급등 관찰</h2>}<span className="sub">실험 · 모의 기록</span></div>
      <button className="lk" aria-pressed={notify} onClick={toggle}>화면 알림 {notify ? '끄기' : '켜기'}</button></div>
    {problem && <p role="alert">{problem}</p>}
    {error ? <p role="alert">관찰 목록 갱신 실패</p> : !d ? '조회 중…' : !d.ready ? <p className="note">스캔 기록 없음</p> : <>
      <p className="note">{d.date} 종가 · {d.scanned}종목 검사 · {d.target} {d.upcoming ? '개장 전' : '과거 기록'}</p>
      <div aria-live="polite">{d.rows.length ? d.rows.map(r =>
        <a className="move" key={r.symbol} href={'#/stock/'+r.symbol}><span>{r.name}<small>거래대금 {r.surge.toFixed(1)}배 · 20일 지수 대비 {'+' + (r.relative*100).toFixed(2)}%p</small></span>
        <b className={tone(r.change)}>{pct(r.change)}</b></a>) : '조건 충족 종목 없음'}</div>
      <details><summary>모의 매매 · 최근 {d.history.length}건</summary>
        <div className="scroll"><table><thead><tr><th>관찰일</th><th>종목</th><th>상태</th><th>시가</th><th>청산가</th><th>비용 전</th></tr></thead>
          <tbody>{d.history.map(h=><tr key={h.day+h.symbol}><td>{h.day}</td><td>{h.name}</td><td>{status[h.status]}</td>
          <td>{h.entry ? won(h.entry) : '—'}</td><td>{h.exit ? won(h.exit) : '—'}</td><td>{h.gross == null ? '—' : pct(h.gross)}</td></tr>)}</tbody></table></div>
      </details>
    </>}
    <details><summary>선정 기준과 한계</summary>
      <p className="note">거래대금 20일 평균의 1.5배 이상, 당일 상승률 5% 미만, 20일 가격 범위 상위 20%, 평균 변동폭(ATR) 8% 이하, 최근 20일 희석 공시 표시 제외. 20일 시장 대비 초과수익 양수 중 상위 5개. 급등 확률은 검증되지 않았습니다.</p>
      <p className="note">다음 시가가 전일 종가 ±3% 이내면 모의 진입, 5거래일째 종가 청산 가정. 체결 가능성·세금·수수료 미반영. 알림은 홈, 종합 현황, 급등 관찰 화면에서만 확인합니다.</p>
    </details>
  </section>
}
