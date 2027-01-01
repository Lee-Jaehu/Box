import { usePoll, type AiKind, type AiPage } from './api'
import { hm, mdk, md, pct } from './format'
import { Card, Fail, Fold, Help, Kpi, Result, Sized, Table, Tag, Wait } from './ui'

/** 작은 금액은 센트 아래까지. 0.0009달러를 $0.00으로 적으면 쓰지 않은 것처럼 보인다 */
const usd = (v: number) => v > 0 && v < 0.005 ? '$0.01 미만' : `$${v.toFixed(2)}`
const count = (v: number) => v.toLocaleString('ko-KR')
const tokens = (v: number) => v >= 1e4 ? `${(v / 1e4).toFixed(1)}만` : count(v)
const share = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`
const MOVE = { '찾음': '관련 소식 확인', '짐작': '간접 소식', '못 찾음': '원인 미확인' } as const
const CHOICE: Record<string, '' | 'me' | 'ok' | 'warn'> = { '호출': 'me', '표본': 'me', '재사용': 'ok', '규칙': '', '변화 없음': '', '한도': 'warn' }

export function AiUsage() {
  const got = usePoll<AiPage>('/api/ai', 300), d = got.data
  if (!d) return <Wait got={got} what="AI 사용 내역" />
  const t = d.total, month = `${+d.month.slice(5, 7)}월`, skipped = t.reused + t.rule, asked = t.calls + skipped
  return <>
    <Fail got={got} what="AI 사용 내역" />
    <section className="card bare"><div className="kpi">
      <Kpi label={`${month} 비용`} value={usd(t.usd)} tone={t.usd >= d.cap.month ? 'old' : ''}>한도 {usd(d.cap.month)}의 {share(d.cap.month ? t.usd / d.cap.month : 0, 0)}</Kpi>
      <Kpi label="오늘 비용" value={usd(d.today)} tone={d.today >= d.cap.day ? 'old' : ''}>한도 {usd(d.cap.day)}</Kpi>
      <Kpi label="AI 호출" value={`${count(t.calls)}회`}>{t.dropped || t.failed ? `버림 ${t.dropped} · 실패 ${t.failed}` : '버림·실패 없음'}</Kpi>
      <Kpi label="호출 없이 처리" value={`${count(skipped)}건`}>{asked ? `전체 ${count(asked)}건의 ${share(skipped / asked, 0)}` : '판단 내역 없음'}</Kpi>
    </div><p className="note">국내외 시세, 예측 모델, 조건 검색, 시뮬레이션 계산에는 AI 미사용 · 한도 도달 시 AI 설명만 중단</p></section>
    <Kinds d={d} />
    <div className="g2"><Quality d={d} /><Days d={d} /></div>
    <div className="g2"><Ideas d={d} /><After d={d} /></div>
    <Recent d={d} />
    {d.models.length > 0 && <Fold title="모델별 비용" id="ai-models"><div className="scroll"><table><thead><tr><th>모델</th><th>호출</th><th>버린 답</th><th>비용</th><th>쓸 수 있는 답 1건당</th></tr></thead>
      <tbody>{d.models.map(m => <tr key={m.name + m.tier}><th>{m.name}</th><td>{m.calls}회</td><td>{share(m.dropped / m.calls)}</td><td>{usd(m.usd)}</td><td>{m.each === null ? '−' : usd(m.each)}</td></tr>)}</tbody></table></div></Fold>}
  </>
}

function Kinds({ d }: { d: AiPage }) {
  const high = Math.max(...d.kinds.map(k => k.limit), 0.01)
  const row = (k: AiKind) => <tr key={k.kind}><th>{k.name}{!k.built && <small> 미구현</small>}{k.blocked > 0 && <> <Tag kind="warn">한도 {k.blocked}회</Tag></>}</th>
    <td>{usd(k.usd)} <small>/ {usd(k.limit)}</small></td>
    <td className="w2"><div className="trk" role="img" aria-label={`${k.name} 한도 ${usd(k.limit)} 중 ${usd(k.usd)} 사용`}><i className="cap" style={{ left: 0, width: `${k.limit / high * 100}%` }} /><i style={{ left: 0, width: `${Math.min(k.usd / high, 1) * 100}%`, background: 'var(--mark)' }} /></div></td>
    <td>{k.calls}</td><td>{k.reused}</td><td>{k.rule}</td><td className="w1">{tokens(k.tokens_in)}</td><td className="w1">{tokens(k.tokens_out)}</td></tr>
  return <Card title="기능별 사용" sub={`${+d.month.slice(5, 7)}월`}>
    <div className="scroll"><table className="list use"><thead><tr><th>기능</th><th>비용 / 한도</th><th className="w2"><span className="sr">한도 대비 비용</span></th><th>호출</th>
      <th><span data-tip="입력이 같은 질문의 저장된 답을 다시 사용" tabIndex={0}>재사용</span></th><th><span data-tip="새 내용이 없어 규칙으로 처리" tabIndex={0}>규칙 처리</span></th><th className="w1">입력 토큰</th><th className="w1">출력 토큰</th></tr></thead>
      <tbody>{d.kinds.map(row)}</tbody></table></div>
    <p className="note">예비 {usd(d.cap.spare)} · 기능별 한도 초과분에 사용</p>
    <Help title="한도 변경 명령"><code>stockdash ai limit --month 10 --day 2</code> 전체 한도, <code>stockdash ai limit '변동 원인' --month 3.5</code> 기능별 한도, <code>stockdash ai forget 번호</code> 저장된 답 재사용 중단.</Help>
  </Card>
}

function Quality({ d }: { d: AiPage }) {
  return <Card title="품질 지표" sub="기준 이하 유지">
    <div className="scroll"><table className="list"><thead><tr><th>지표</th><th>값</th><th>기준</th><th>결과</th></tr></thead>
      <tbody>{d.quality.map(q => <tr key={q.name}><th><span data-tip={q.text} tabIndex={0}>{q.name}</span></th><td>{q.rate === null ? '−' : <>{share(q.rate)} <small>{q.bad}/{q.n}</small></>}</td><td>{share(q.limit, 0)}</td>
        <td><Result ok={q.ok} words={['충족', '초과', '집계 전']} /></td></tr>)}</tbody></table></div>
  </Card>
}

function Days({ d }: { d: AiPage }) {
  const H = 168, top = Math.max(...d.days.map(x => x.usd)), used = d.days.filter(x => x.usd > 0)
  if (!used.length) return <Card title="일별 비용"><p className="empty">사용 내역 없음</p></Card>
  const tall = Math.ceil(top * 10) / 10 || 0.1                    // 눈금 끝은 10센트 단위로 올린다
  return <Card title="일별 비용" sub={`${mdk(d.days[0]!.d)}부터`}>
    <Sized height={H} label={`일별 AI 비용. 가장 많은 날 ${usd(top)}`}>{W => {
      const left = 40, base = H - 22, slot = (W - left) / d.days.length, w = Math.min(24, Math.max(slot - 2, 2)), y = (v: number) => base - v / tall * (base - 14)
      return <>
        {[0, tall / 2, tall].map(v => <g key={v}><line x1={left} x2={W} y1={y(v)} y2={y(v)} stroke={v ? 'var(--grid)' : 'var(--axis)'} /><text x={left - 8} y={y(v) + 4} textAnchor="end">{`$${v.toFixed(2)}`}</text></g>)}
        {d.days.map((x, i) => {
          const at = left + slot * i + (slot - w) / 2, h = Math.max(base - y(x.usd), x.usd > 0 ? 2 : 0), r = Math.min(3, h, w / 2)
          return <g key={x.d} data-tip={`${mdk(x.d)} ${x.usd ? usd(x.usd) : '사용 없음'}`}><rect x={left + slot * i} y={0} width={slot} height={base} fill="transparent" />
            {h > 0 && <path d={`M${at} ${base}v${-(h - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${h - r}z`} fill="var(--mark)" />}</g>
        })}
        {d.days.filter((_, i) => i % 7 === 0).map((x, i) => <text key={x.d} x={left + slot * (i * 7 + .5)} y={H - 5} textAnchor="middle">{md(x.d)}</text>)}
      </>
    }}</Sized>
    <Table head={['날짜', '비용']} rows={used.map(x => [mdk(x.d), usd(x.usd)])} />
  </Card>
}

function Ideas({ d }: { d: AiPage }) {
  return <Card title="AI 가설 성과" sub="누적">
    <div className="scroll"><table className="list"><thead><tr><th>종류</th><th>제안</th><th>기각</th><th>재검증</th><th>확인</th><th>확인 1건당 비용</th></tr></thead>
      <tbody>{d.ideas.map(x => <tr key={x.name}><th>{x.name}</th><td>{x.made}</td><td>{x.refused}</td><td>{x.judged}</td><td>{x.kept}</td><td>{x.each === null ? <small>확인된 가설 없음</small> : usd(x.each)}</td></tr>)}</tbody></table></div>
    <p className="note">확인은 제안 이후 새로 쌓인 자료로 검증을 통과한 가설 · 확인 없이 비용만 늘면 해당 호출 중단 검토</p>
  </Card>
}

function After({ d }: { d: AiPage }) {
  const m = d.moves
  return <Card title="원인 확인 여부별 이후 수익률" sub={`변동 후 ${m.days}거래일`}>
    <div className="scroll"><table className="list"><thead><tr><th>변동 당시 판정</th><th>사례</th><th>시장 대비 평균</th></tr></thead>
      <tbody>{m.rows.map(x => <tr key={x.verdict}><th>{MOVE[x.verdict]}</th><td>{x.n}건</td><td>{x.mean === null ? <small>표본 부족 {x.n}/{m.need}</small> : <b>{pct(x.mean)}</b>}</td></tr>)}</tbody></table></div>
    <p className="note">+는 변동 방향 지속, −는 되돌림 · 판정별 차이가 없으면 원인 확인은 참고용</p>
  </Card>
}

function Recent({ d }: { d: AiPage }) {
  return <Card title="최근 호출 판단" sub="최대 8건">
    {d.recent.length ? <ul className="moved">{d.recent.map((r, i) => <li key={i}><span><Tag kind={CHOICE[r.choice] ?? ''}>{r.choice}</Tag> <b>{r.kind}</b></span><span className="sub">{r.usd !== null && `${usd(r.usd)}${r.status && r.status !== '끝' ? ` · ${r.status}` : ''}`}</span>
      <small>{mdk(r.at)} {hm(r.at)} · {r.why}{r.run !== null && ` · ${r.run}번`}</small></li>)}</ul> : <p className="empty">판단 내역 없음 · AI 미설정 시 기록하지 않음</p>}
  </Card>
}
