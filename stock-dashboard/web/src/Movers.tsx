import { usePoll, type Movers, type MoveState } from './api'
import { hm, pct, tone } from './format'
import { moveLink } from './marks'
import { Card, Fail, Help } from './ui'

export const times = (z: number) => `${Math.abs(z).toFixed(1)}배`

export const STATE: Record<MoveState, { kind: '' | 'ok' | 'me'; name: string }> = {
  '찾음': { kind: 'ok', name: '관련 소식 확인' }, '짐작': { kind: 'me', name: '간접 소식' }, '못 찾음': { kind: '', name: '원인 미확인' }, '찾는 중': { kind: '', name: '원인 확인 중' },
  '꺼짐': { kind: '', name: '원인 분석 꺼짐' }, '버림': { kind: '', name: '근거 불일치로 제외' }, '한도': { kind: '', name: '분석 비용 한도 도달' }, '실패': { kind: '', name: '원인 분석 실패' },
}

export function MoversCard() {
  const got = usePoll<Movers>('/api/brain/movers', 30, 300), d = got.data
  if (!d) return <Fail got={got} what="변동 종목" />
  if (!d.at || !d.rows.length) return null
  const lim = Math.max(5, ...d.rows.map(r => Math.abs(r.z ?? 0))), x = (v: number) => (v / lim + 1) * 50
  return <Card title="주요 변동 종목" sub={`${d.watching}종목 중 ${d.crossed}종목 · ${hm(d.at)} 기준`} right={<a className="more" href="#/analysis">변동 원인</a>}>
    {(d.late || got.error) && <p className="warnbar" role="status">변동 계산 지연 · {hm(d.at)} 자료</p>}
    <div className="mv">{d.rows.map(r => <div className="ln" key={r.symbol}><a href={moveLink(r.symbol)}>{r.name}</a><b className={tone(r.rest)}>{r.rest === null ? '−' : pct(r.rest)}</b>
      <div className="trk" role="img" aria-label={r.z === null ? '계산 불가' : `평소 변동의 ${times(r.z)}`} data-tip={r.z === null ? undefined : `전일 대비 ${pct(r.total)}\n시장·업종 외 ${pct(r.rest!)}\n같은 시각 평소 변동의 ${times(r.z)}`}>
        {r.z !== null && <><i style={{ left: `${x(Math.min(0, r.z))}%`, width: `${Math.abs(r.z) / lim * 50}%`, background: r.z >= 0 ? 'var(--up)' : 'var(--down)' }} />
          <u style={{ left: `${x(d.threshold)}%` }} /><u style={{ left: `${x(-d.threshold)}%` }} /></>}<u className="mid" /></div>
      <span className={r.move ? '' : 'faint'}>{r.move ? <>{hm(r.move.at)} {r.move.text ? <>{r.move.state === '짐작' && '간접 소식 · '}{r.move.text}</> : STATE[r.move.state].name}</> : r.why ?? (Math.abs(r.z ?? 0) >= d.threshold ? '기준 초과' : '평소 범위')}</span></div>)}</div>
    <Help>시장과 업종을 따라 움직인 부분을 뺀 변동률이며, 막대는 같은 시각 평소 변동과의 배수입니다. 세로선({d.threshold}배)을 넘으면 원인을 확인합니다. 특별한 일이 없어도 하루 한 번 정도는 넘습니다.</Help>
  </Card>
}
