import { useState } from 'react'
import { type State, type Summary } from './api'
import { md, signed, tone, won, pct } from './format'
import { dayWord } from './Home'
import { Search, readPins } from './Stock'
import { usLink } from './Us'

const paths = {
  home:'M3 10 12 3l9 7v10H15v-6H9v6H3Z',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  pulse:'M2 12h5l3-8 4 16 3-8h5',
  more:'M4 6h16M4 12h16M4 18h16',
  next:'M9 6l6 6-6 6',
  book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  wallet:'M20 8H5a2 2 0 0 1 0-4h13v4M3 6v12q0 2 2 2h15V8m0 4h-5v4h5',
  chart:'M4 19v-6m8 6V4m8 15V9',
  grid:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  check:'M3 12l6 6L21 6'
}
function Icon({id}:{id:keyof typeof paths}) {
  return <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[id]}/></svg>
}
const tabs = [['','home','홈'],['stock','search','종목 검색'],['radar','pulse','급등 관찰'],['more','more','더보기']] as const
export function Dock({page}:{page:string}) {
  const active = tabs.some(([key])=>key===page) ? page : 'more'
  return <nav className="dock" aria-label="주 메뉴">{tabs.map(([key,id,label])=>
    <a key={key} aria-current={key===active?'page':undefined} href={'#/'+key}><Icon id={id}/>{label}</a>)}</nav>
}
export function More({open}:{open:()=>void}) {
  const items = [['overview','grid','종합 현황'],['holdings','wallet','보유 종목'],['signals','pulse','5거래일 예측'],['factors','layers','영향 요인'],['scorecard','chart','예측 성과'],['model','check','모델 검증']] as const
  return <div className="phoneList">{items.map(([key,id,label])=>
    <a key={key} href={'#/'+key}><Icon id={id}/>{label}<Icon id="next"/></a>)}
    <button onClick={open}><Icon id="book"/>용어 사전<Icon id="next"/></button></div>
}
export function FindStock(){
  const pins = readPins()
  return <><Search name=""/><h2>관심 종목</h2><div className="phoneList">
    {pins.length ? pins.map(p=><a key={p.symbol} href={p.us?usLink(p.symbol):'#/stock/'+p.symbol}>{p.name} <small>{p.symbol}</small><Icon id="next"/></a>) : <p className="note">종목 상세에서 관심 종목을 추가하세요.</p>}</div></>
}

function Curve({values,mini=false}:{values:number[],mini?:boolean}){
  if(values.length<2) return null
  const lo=Math.min(...values), hi=Math.max(...values)
  const w=mini?62:330, h=mini?28:126
  const y=(v:number)=>hi===lo?h/2:h-(v-lo)/(hi-lo)*h
  const d=values.map((v,i)=>(i?'L':'M')+(i*w/(values.length-1)).toFixed(1)+' '+y(v).toFixed(1)).join(' ')
  return <svg className={mini?'spark':'curve'} viewBox={mini?'-2 -3 66 34':'-6 -10 342 150'} aria-hidden="true">
    {!mini&&<><defs><linearGradient id="fade" x2="0" y2="1"><stop stopColor="#20bd91" stopOpacity=".22"/><stop offset="1" stopColor="#20bd91" stopOpacity="0"/></linearGradient></defs>
      <path d={d+'V140H0Z'} fill="url(#fade)"/>
      <circle cx={w} cy={y(values.at(-1)!)} r="5" fill="#008369" stroke="white" strokeWidth="2"/></>}
    <path d={d} fill="none" stroke="currentColor" strokeWidth={mini?1.8:2.7} strokeLinejoin="round" strokeLinecap="round"/>
  </svg>
}
export function Pocket({data,state}:{data:Summary;state:State}){
  const a=data.account
  const [days,select]=useState(60)
  const series=data.performance.equity.slice(-days)
  const start=series[0],end=series.at(-1)
  return <div className="pocket">
    {state.todo.map((t,i)=><details key={i} className="warnbar"><summary>{t.title}</summary>{t.text}</details>)}
    {a ? <>
      <div className="sumLabel">국내 계좌 평가액</div>
      <strong className="bigSum">{won(a.total)}<span>원</span></strong>
      <div className="delta">{dayWord(state,a.at)} 보유분 <b className={tone(a.today)}>{a.today===null?'기준가 미수신':signed(a.today)+'원'}</b></div>
      {start && end && series.length>1 && <div className="historyMini">
        <small className="sumLabel">마감 평가액</small><Curve values={series.map(p=>p.v)}/>
        <div className="ends"><span>{md(start.d)} · {won(start.v)}원</span><span>{md(end.d)} · {won(end.v)}원</span></div>
        <div className="periodMini" role="group" aria-label="마감 평가액 기간">
          {([[20,'1개월'],[60,'3개월'],[0,'전체']] as const).map(([n,label])=><button key={n} aria-pressed={days===n} onClick={()=>select(n)}>{label}</button>)}
        </div>
      </div>}
      <div className="myHead"><h2>내 주식 <small>{a.rows.length}</small></h2><a href="#/holdings">전체 보기 <Icon id="next"/></a></div>
      {!a.rows.length&&<p className="note">보유한 국내 주식이 없습니다.</p>}
      {a.rows.slice(0,5).map(r=><a className="myRow" key={r.symbol} href={'#/stock/'+r.symbol}>
        <span className="initial" aria-hidden="true">{r.name[0]}</span>
        <span>{r.name}<small>{won(r.qty)}주</small></span>
        <Curve mini values={(r.bars??[]).slice(-20).map(b=>b.c)}/>
        <span>{won(r.price)}원<small className={tone(r.change)}>{r.change===null?'—':pct(r.change)}</small></span>
      </a>)}
    </>:<p>국내 잔고 미수신</p>}
    {data.us&&<a className="myHead" href="#/holdings">미국 주식 <b>{won(data.us.value_krw)}원</b></a>}
    <a className="allView" href="#/overview">종합 현황 보기</a>
  </div>
}
