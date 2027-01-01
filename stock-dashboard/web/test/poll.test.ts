// node --test web/test/  (Node 22.18부터 타입을 지우고 바로 돌린다)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { poller } from '../src/poll.ts'

type Ask = { signal: AbortSignal; answer: (v: string) => void; fail: (e: Error) => void }
const later = () => new Promise(r => setTimeout(r, 0))
function setup(wait: () => number | null = () => null) {
  const asks: Ask[] = [], shown: string[] = [], failed: string[] = []
  const p = poller<string>(signal => new Promise((answer, fail) => asks.push({ signal, answer, fail })), v => shown.push(v), e => failed.push((e as Error).message), wait)
  return { asks, shown, failed, p }
}

test('늦게 온 앞의 답은 나중 답을 덮지 않는다', async () => {
  const { asks, shown, p } = setup()
  void p.load(); void p.load()                     // 첫 요청이 늦는 사이 화면으로 돌아왔다
  assert.equal(asks[0]!.signal.aborted, true)      // 앞의 요청은 취소한다
  asks[1]!.answer('tick2'); await later()
  asks[0]!.answer('tick1'); await later()          // 취소를 무시하고 답이 와도
  assert.deepEqual(shown, ['tick2'])
})

test('앞의 요청이 실패해도 새 답을 오류로 덮지 않는다', async () => {
  const { asks, shown, failed, p } = setup()
  void p.load(); void p.load()
  asks[0]!.fail(new Error('취소')); await later()
  asks[1]!.answer('새 답'); await later()
  assert.deepEqual([shown, failed], [['새 답'], []])
})

test('멈춘 뒤의 답과 실패는 버리고 다시 읽지 않는다', async () => {
  const { asks, shown, failed, p } = setup(() => 1)
  void p.load(); p.stop(); asks[0]!.answer('늦음'); await later()
  void p.load(); p.stop(); asks[1]!.fail(new Error('늦음'))
  await new Promise(r => setTimeout(r, 20))
  assert.deepEqual([shown, failed, asks.length], [[], [], 2])
})

test('답을 받은 뒤에만 다음을 예약하고, 한 번에 하나만 묻는다', async () => {
  const { asks, shown, failed, p } = setup(() => 5)
  void p.load()
  await new Promise(r => setTimeout(r, 30))
  assert.equal(asks.length, 1)                     // 답이 없으면 겹쳐 묻지 않는다
  asks[0]!.fail(new Error('끊김')); await new Promise(r => setTimeout(r, 30))
  assert.deepEqual([asks.length, failed], [2, ['끊김']])      // 실패해도 이어서 묻는다
  void p.load(); void p.load()
  asks.at(-1)!.answer('a'); await new Promise(r => setTimeout(r, 30))
  assert.deepEqual([shown, asks.length], [['a'], 5])          // 예약은 하나만 남는다
  p.stop()
})

test('간격은 물을 때마다 새로 정한다', async () => {
  let calm = false
  const { asks, p } = setup(() => calm ? null : 1)
  void p.load(); asks[0]!.answer('a'); await new Promise(r => setTimeout(r, 15))
  assert.equal(asks.length, 2)
  calm = true
  asks[1]!.answer('b'); await new Promise(r => setTimeout(r, 15))
  assert.equal(asks.length, 2)
})
