import { useEffect, useState } from 'react'

export type Bar = { d: string; o: number | null; h: number | null; l: number | null; c: number; v: number; live: boolean
  ma20?: number | null; ma60?: number | null; burst?: boolean }
export type Holding = { symbol: string; name: string; qty: number; avg: number; price: number; value: number; pnl: number
  diff: number | null; change: number | null; today: number | null; net: number; net_pct: number | null
  even_pct: number | null; stop: number | null; days: number | null; labels: string[]; floor: string | null
  limits: string[]; bars: Bar[] }
export type Account = { at: string; total: number; stock: number; cash: number; cost: number; today: number | null
  net: number; net_pct: number | null; rows: Holding[] }
export type Week = { from: string; to: string; mine: number | null; kospi: number | null }
export type Performance = { days: number; from: string | null; seed: number | null; cum: number | null; kospi: number | null
  weekly: Week[]; equity: { d: string; v: number }[]; unexplained: { d: string; amount: number }[] }
export type Market = { as_of: string | null; mood: string | null; align: string | null; above: number | null
  surge: number | null; plunge: number | null
  rows: { d: string; c: number; ma20: number | null; above: number | null }[] }
export type Summary = { market: Market; account: Account | null; performance: Performance; signals: Brief | null; us: Us | null }
export type Us = { at: string; value_krw: number; value: number; pnl_krw: number | null; pct: number | null; pct_krw: number | null; rate: number | null
  rows: { symbol: string; name: string; kind: 'MINI' | 'STOCK'; qty: number; price: number; avg: number; value: number; value_krw: number
    pnl_krw: number | null; pct: number | null; pct_krw: number | null }[]
  days: { d: string; value: number; cost: number | null }[] }

export type Signal = { symbol: string; name: string; close: number | null; cap: number | null; prob: number; exp: number; rank: number
  candidate: boolean; status: 'ok' | 'over' | 'out'; reason: string | null; price: number | null; change: number | null
  net: number | null; kospi: number | null; news: string[]; ex_dates: string[]
  size: { price: number; rows: { id: 'symbol' | 'total' | 'volume'; amount: number; qty: number }[]; binding: string; qty: number } | null }
export type Signals = { version: string | null; stage: string | null; date: string | null; dates: string[]; current: boolean
  saved_at: string | null; on_time?: boolean; no_buy: string | null; rows: Signal[]; more: number; count: number; total: number; base: number | null }
export type Goal = { id: 'days' | 'signals' | 'saved' | 'same'; value: number; need: number; ok: boolean | null }
export type Brief = { version: string; stage: string; current: boolean; date: string; count: number; rows: Signal[]; base: number | null
  no_buy: string | null; checks: Goal[]; ready: boolean }
export type Decile = { pred: number; real: number; n: number; se: number }
export type Live = { days: number; first: string | null; last: string | null; ic: number | null; ic_err: number | null
  gain: number | null; gain_err: number | null; cover: number | null; slope: number | null; rows: number
  daily: { d: string; ic: number }[]; deciles: Decile[]; flags: string[] }
export type Record = { d: string; saved_at: string | null; on_time?: boolean; rows?: number; candidates?: number; digest?: string | null
  emailed?: boolean; same?: boolean | null; scored?: boolean }
export type Scorecard = { versions: string[]; version: string | null; stage: string | null; live: Live | null
  progress: { first: string; checks: Goal[]; ready: boolean; missing: string[]; wrong: string[]; records: Record[] } | null
  signals: { n: number; hits: number; hit_err: number | null; base: number | null; net: number | null; net_err: number | null
    kospi: number | null; weekly: { from: string; to: string; n: number; mine: number; kospi: number }[] } | null }
export type Range = { d: string | null; q10: number; q50: number; q90: number }
export type Forecast = { status: 'NONE' | 'MISSING' | 'OUT' | 'OK'; why: string | null; date: string | null; last_day: string | null
  prob: number | null; base: number | null; exp: number | null; rank: number | null; total: number | null; candidate: boolean; cap: number | null
  path: Range[]; range_kind: 'MODEL' | 'SIMPLE' | null; reasons: { label: string; gain: number }[]; rest: number | null
  past: { d: string; from: string; low: number; high: number; real: number; inside: boolean }[]; past_need: number }
export type Positions = { account: Account | null; performance: Performance; expected: { [symbol: string]: number }; us: Us | null
  costs: { fee: number; tax: number; slippage: number } }
export type Event = { d: string; kind: string; text: string; url: string | null }
export type StockChart = { symbol: string; name: string; as_of: string | null; bars: Bar[]; labels: string[]
  crosses: { d: string; at: number; term: string }[]; events: Event[]; limits: string[]; bursts20: number
  ma20: number | null; ma60: number | null; ret20: number | null; kospi20: number | null
  range52: { low: number; high: number; days: number } | null; value20: number | null
  price: { price: number; diff: number; change: number; day: string } | null; quote_at: string | null; forecast: Forecast }
export type UsChart = StockChart & { at: string | null; late: boolean
  own: { qty: number; avg: number; rate: number; pct: number | null; pnl_krw: number | null; pct_krw: number | null } | null }
export type State = { now: string; demo: boolean; market: string; session: boolean; account_at: string | null
  account_age: number | null; stale: boolean; diff: number | null; todo: { title: string; text: string }[] }
export type Found = { symbol: string; name: string; held: boolean; us: boolean }

export type Check = { id: string; ok: boolean; value: number | null; need: number; t?: number }
export type Shown = { no: number; sharpe: number; checks: Check[]; ic: number; ic_t: number; brier_gain: number
  first: string; last: string; trips: number; trip_mean: number | null; win_rate: number | null; hold_mean: number | null
  folds: { name: string; ic: number; days: number }[]; months: { m: string; ic: number }[]
  deciles: Decile[]
  influence: { label: string; how: string; share: number }[]; rest: { count: number; share: number } }
export type Model = { status: 'NONE' | 'RUNNING' | 'FAILED' | 'PASSED'; checks: { id: string; ok: boolean | null }[]
  registered: number; done: number; need: number | null; curve: { n: number; need: number }[]; pbo: number | null
  live: (Live & { odd_date: string; odd: { label: string; psi: number | null }[] }) | null
  shown: Shown | null; range: { ok: boolean; cover: number; better: boolean } | null
  trials: { no: number; name: string; info: string; done: boolean; ic: number | null; sharpe: number | null; passed: boolean | null }[]
  models: { id: string; fit_from: string; fit_to: string; valid_from: string; valid_to: string; checks: { id: string; ok: boolean }[] }[]
  retrain_failed: { id: string; failed: string[] } | null }

export type Loaded<T> = { data: T | null; error: string | null; path: string | null }

export async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal })
  if (!res.ok) throw new Error(((await res.json().catch(() => null)) as { detail?: string } | null)?.detail ?? '자료를 읽지 못했어요')
  return res.json() as Promise<T>
}

/** 주소를 주기적으로 다시 읽는다. 실패하면 마지막 자료를 남기고 error로 알린다. */
export function usePoll<T>(path: string | null, seconds: number): Loaded<T> {
  const [state, set] = useState<Loaded<T>>({ data: null, error: null, path: null })
  useEffect(() => {
    if (!path) return
    const stop = new AbortController()
    let timer: number | undefined
    const load = async () => {
      window.clearTimeout(timer)
      try {
        const data = await get<T>(path, AbortSignal.any([stop.signal, AbortSignal.timeout(15_000)]))
        set({ data, error: null, path })
      } catch (e) {
        if (stop.signal.aborted) return
        const error = e instanceof TypeError || (e as Error).name === 'TimeoutError' ? '서버와 연결이 끊겼어요' : (e as Error).message
        // 다른 종목의 지난 자료를 지금 종목인 것처럼 남기지 않는다
        set(old => ({ data: old.path === path ? old.data : null, error, path }))
      }
      if (!stop.signal.aborted && !document.hidden) timer = window.setTimeout(load, seconds * 1000)
    }
    const wake = () => { if (!document.hidden) void load() }
    void load()
    document.addEventListener('visibilitychange', wake)
    return () => { stop.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', wake) }
  }, [path, seconds])
  return state.path === path ? state : { data: null, error: null, path }
}
