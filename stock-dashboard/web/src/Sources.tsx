import { usePoll, type Source, type Sources } from './api'
import { hm, mdk } from './format'
import { Card, Tag } from './ui'

const STATE = { ok: ['ok', '정상'], late: ['warn', '밀림'], bad: ['warn', '다름'], none: ['', '아직 없음'] } as const
const when = (t: string | null) => (t ? mdk(t) + (t.length > 10 ? ` ${hm(t)}` : '') : '−')

/** 자료마다 언제 것인지. 분석을 믿기 전에 먼저 보는 화면 */
export function SourcesPage() {
  const { data: d, error } = usePoll<Sources>('/api/sources', 30)
  if (!d) return <p className="empty" role={error ? 'alert' : undefined}>{error ?? '불러오는 중이에요.'}</p>
  const empty = d.groups.flatMap(g => g.rows).filter(r => r.state === 'none').length
  return <>
    {error && <p className="warnbar" role="alert">{error}. 아래는 마지막으로 받은 상태예요.</p>}
    <section className="card slim"><i className={d.late ? 'dot off' : 'dot'} /><b>{d.late ? `확인할 자료가 ${d.late}개 있어요` : '밀린 자료가 없어요'}</b>
      <span className="sub">{empty > 0 && `아직 없는 자료 ${empty}개. `}{mdk(d.at)} {hm(d.at)}에 확인했어요</span></section>
    {d.groups.map(g => <Card key={g.name} title={g.name} sub={g.note}>
      {g.rows.every(r => r.state === 'none') && g.rows.length > 3 ? <p className="empty">아직 하나도 받지 않았어요: {g.rows.map(r => r.name).join(', ')}. <code>{g.rows[0]!.fix}</code></p>
        : <ul className="src">{g.rows.map(r => <Item key={r.name} r={r} />)}</ul>}</Card>)}
  </>
}

function Item({ r }: { r: Source }) {
  const [kind, word] = STATE[r.state]
  return <li><b>{r.name}</b><span>{when(r.last)}</span>{kind === 'warn' ? <span className="tag warn">{word}</span> : <Tag kind={kind}>{word}</Tag>}
    <small>{[r.used, r.text].filter(Boolean).join('. ')}{r.fix && <> <code>{r.fix}</code></>}</small></li>
}
