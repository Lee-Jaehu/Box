import { usePoll, type Source, type Sources } from './api'
import { hm, mdk } from './format'
import { Card, Tag, Fail, Wait } from './ui'

const STATE = { ok: null, late: ['warn', '지연'], bad: ['warn', '불일치'], none: ['', '미수신'] } as const
const when = (t: string | null) => (t ? mdk(t) + (t.length > 10 ? ` ${hm(t)}` : '') : '−')

/** 자료마다 언제 것인지. 문제가 있는 것만 표시하고, 고치는 명령은 이 화면에만 둔다 */
export function SourcesPage() {
  const got = usePoll<Sources>('/api/sources', 30), d = got.data
  if (!d) return <Wait got={got} what="데이터 상태" />
  const empty = d.groups.flatMap(g => g.rows).filter(r => r.state === 'none').length
  return <>
    <Fail got={got} what="데이터 상태" />
    {d.late > 0 && <p className="warnbar" role="status"><b>확인 필요 {d.late}건</b> {d.groups.flatMap(g => g.rows).filter(r => r.state === 'late' || r.state === 'bad').map(r => r.name).join(', ')}</p>}
    {d.groups.map((g, i) => <Card key={g.name} className={i ? '' : 'bare'} title={g.name} sub={g.note} right={i === 0 && <span className="sub">{hm(d.at)} 확인{empty > 0 && ` · 미수신 ${empty}건`}</span>}>
      {g.rows.every(r => r.state === 'none') && g.rows.length > 3 ? <p className="empty">미수신 · {g.rows.map(r => r.name).join(', ')} <code>{g.rows[0]!.fix}</code></p>
        : <ul className="src">{g.rows.map(r => <Item key={r.name} r={r} />)}</ul>}</Card>)}
  </>
}

function Item({ r }: { r: Source }) {
  const tag = STATE[r.state]
  return <li><b>{r.name}</b><span>{when(r.last)}</span>{tag ? <Tag kind={tag[0]}>{tag[1]}</Tag> : <span className="sr">정상</span>}
    <small>{[r.used, r.text].filter(Boolean).join(' · ')}{r.fix && <> <code>{r.fix}</code></>}</small></li>
}
