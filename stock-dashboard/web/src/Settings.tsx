import { useState } from 'react'
import { DevicesCard, NoticeCard } from './Devices'
import type { Who } from './Login'
import { keep, load } from './saved'
import type { Voice } from './terms'
import { isCovered } from './format'
import { Pic, type Glyph } from './Phone'
import { Card, Icon, Seg } from './ui'

export const THEMES = [['system', '시스템 설정'], ['light', '밝게'], ['dark', '어둡게']] as const
export type Theme = typeof THEMES[number][0]
const VOICES = [['plain', '기본'], ['talk', '커뮤니티']] as const

/** 내 자산 화면에서 고를 수 있는 구역. 평가액과 확인 필요 알림은 늘 보인다 */
export const ITEMS = { brief: '아침 요약', movers: '주요 변동 종목', forecast: '5거래일 예측', market: '시장 지표', us: '미국 주식', weekly: '주간 수익률', holdings: '보유 종목 손익' } as const
export type Item = keyof typeof ITEMS
export type HomeItem = { id: Item; on: boolean }
const KEY = 'stockdash.home'

/** 'brief,-market,…'처럼 순서와 숨김을 한 줄로 둔다. 나중에 생긴 구역은 끝에 보이는 채로 붙는다 */
export function useHomeItems(): [HomeItem[], (v: HomeItem[]) => void] {
  const [items, set] = useState<HomeItem[]>(() => {
    const saved = (load(KEY) ?? '').split(',').map(v => ({ id: v.replace('-', '') as Item, on: !v.startsWith('-') })).filter((v, i, all) => v.id in ITEMS && all.findIndex(x => x.id === v.id) === i)
    return [...saved, ...(Object.keys(ITEMS) as Item[]).filter(id => !saved.some(v => v.id === id)).map(id => ({ id, on: true }))]
  })
  return [items, next => { keep(KEY, next.map(v => (v.on ? '' : '-') + v.id).join(',')); set(next) }]
}

/** 휴대폰에는 위쪽 메뉴가 없으므로 아래 다섯 칸에 없는 화면을 여기에 모은다 */
const ELSE: readonly (readonly [to: string, name: string, pic: Glyph])[] = [['holdings', '보유 종목', 'wallet'], ['scenario', '시나리오', 'branch'], ['paper', '모의투자', 'aim'], ['approve', '주문 승인', 'seal'], ['screen', '조건 검색', 'sift'],
  ['scorecard', '예측 성과', 'check'], ['factors', '영향 요인', 'layers'], ['brief', '아침 요약', 'sun'], ['analysis', '변동 원인', 'why']]

export function Settings({ theme, setTheme, voice, setVoice, items, setItems, setCover, words, who, engine }: { who: Who | null; setCover: (on: boolean) => void; theme: Theme; setTheme: (v: Theme) => void; voice: Voice; setVoice: (v: Voice) => void
  items: HomeItem[]; setItems: (v: HomeItem[]) => void; words: () => void; engine: readonly (readonly [string, string])[] }) {
  const swap = (i: number, j: number) => setItems(items.map((v, k) => (k === i ? items[j]! : k === j ? items[i]! : v)))
  return <>
    <nav className="every" aria-label="전체 메뉴">{ELSE.map(([to, name, pic]) => <a key={to} href={`#/${to}`}><Pic name={pic} />{name}</a>)}<button onClick={words}><Pic name="book" />용어 사전</button></nav>
    <Card className="bare prefs"><div className="set">
      <b>실계좌 금액</b><Seg label="실계좌 금액" items={[['show', '표시'], ['hide', '숨기기']]} value={isCovered() ? 'hide' : 'show'} pick={v => setCover(v === 'hide')} />
      <b>화면 모드</b><Seg label="화면 모드" items={THEMES} value={theme} pick={setTheme} />
      <b>용어 표시</b><div className="tools"><Seg label="용어 표시" items={VOICES} value={voice} pick={setVoice} /><button className="lk" onClick={words}>용어 사전</button></div>
      <b>내 자산 화면</b><ul className="edit">{items.map((v, i) => <li key={v.id}>
        <label className="check"><input type="checkbox" checked={v.on} onChange={e => setItems(items.map(x => (x === v ? { ...v, on: e.target.checked } : x)))} />{ITEMS[v.id]}</label>
        <button className="icon" aria-label={`${ITEMS[v.id]} 위로`} disabled={i === 0} onClick={() => swap(i, i - 1)}><Icon name="up" /></button>
        <button className="icon" aria-label={`${ITEMS[v.id]} 아래로`} disabled={i === items.length - 1} onClick={() => swap(i, i + 1)}><Icon name="down" /></button></li>)}</ul>
    </div></Card>
    <NoticeCard />
    <DevicesCard who={who} />
    <Card title="연구실과 관리" sub="시뮬레이션, 모델 검증, 데이터 상태"><ul className="links">{engine.map(([to, name]) => <li key={to}><a href={`#/${to}`}>{name}<Icon name="next" /></a></li>)}</ul></Card>
  </>
}
