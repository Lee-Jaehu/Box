/** 주소 하나를 되풀이해 읽는 일. React 없이 시험할 수 있게 떼어 놓았다 (web/test/poll.test.ts) */
export type Poll = { load: () => Promise<void>; stop: () => void }

/** 새로 읽기 시작하면 앞의 요청을 취소하고, 그래도 늦게 온 답은 버린다. 나중에 물은 답만 화면에 닿는다.
 *  wait는 다음에 읽을 때까지의 시간(밀리초). null이면 멈춰 있다가 load로 다시 시작한다 */
export function poller<T>(read: (signal: AbortSignal) => Promise<T>, done: (data: T) => void, failed: (e: unknown) => void, wait: () => number | null): Poll {
  let now: AbortController | null = null, timer: ReturnType<typeof setTimeout> | undefined
  const stop = () => { now?.abort(); now = null; clearTimeout(timer) }
  const load = async () => {
    stop()
    const mine = now = new AbortController()
    try {
      const data = await read(mine.signal)
      if (now !== mine) return
      done(data)
    } catch (e) {
      if (now !== mine) return
      failed(e)
    }
    const next = now === mine ? wait() : null              // done이 그사이에 멈추게 했을 수 있다
    if (next !== null) timer = setTimeout(() => void load(), next)
  }
  return { load, stop }
}
