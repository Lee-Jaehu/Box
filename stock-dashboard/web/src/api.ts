import { useEffect, useState } from 'react'
import { poller } from './poll'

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
  candidate: boolean; status: 'ok' | 'over' | 'out'; reason: string | null; price: number | null; change: number | null; late: boolean
  net: number | null; kospi: number | null; news: string[]; ex_dates: string[]
  size: { price: number; rows: { id: 'symbol' | 'total' | 'volume'; amount: number; qty: number }[]; binding: string; qty: number } | null }
export type Signals = { version: string | null; stage: string | null; date: string | null; dates: string[]; current: boolean
  saved_at: string | null; on_time?: boolean; no_buy: string | null; rows: Signal[]; more: number; count: number; total: number; base: number | null; cost: number; leaning: Leaning | null }
export type Goal = { id: 'days' | 'signals' | 'saved' | 'same'; value: number; need: number; ok: boolean | null }
export type Brief = { version: string; stage: string; current: boolean; date: string; count: number; rows: Signal[]; base: number | null
  no_buy: string | null; checks: Goal[]; ready: boolean; record: { n: number; hits: number; hit_err: number | null; base: number | null } | null }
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
  path: Range[]; range_kind: 'MODEL' | 'SIMPLE' | null; reasons: { label: string; gain: number; mark: Mark | null; id: string | null }[]; rest: number | null
  past: { d: string; from: string; low: number; high: number; real: number; inside: boolean }[]; past_need: number
  cover: { goal: number; real: number | null; err: number | null; days: number; rows: number; exam: number | null; state: 'few' | 'ok' | 'narrow' | 'wide' } | null }
export type Positions = { account: Account | null; performance: Performance; expected: { [symbol: string]: number }; us: Us | null
  costs: { fee: number; tax: number; slippage: number } }
export type Event = { d: string; kind: string; text: string; url: string | null }
export type StockChart = { symbol: string; name: string; as_of: string | null; bars: Bar[]; labels: string[]
  crosses: { d: string; at: number; term: string }[]; events: Event[]; limits: string[]; bursts20: number
  ma20: number | null; ma60: number | null; ret20: number | null; kospi20: number | null
  range52: { low: number; high: number; days: number } | null; value20: number | null
  price: { price: number; diff: number; change: number; day: string } | null; quote_at: string | null; quote_late: boolean; forecast: Forecast }
export type UsChart = StockChart & { at: string | null; late: boolean
  own: { qty: number; avg: number; rate: number; pct: number | null; pnl_krw: number | null; pct_krw: number | null } | null }
export type State = { now: string; demo: boolean; market: string; session: boolean; account_at: string | null
  account_age: number | null; stale: boolean; diff: number | null; todo: { title: string; text: string; to: string | null }[]
  prices: { day: string | null; official: string | null; late: boolean | null } }
export type Source = { name: string; used: string; last: string | null; state: 'ok' | 'late' | 'bad' | 'none'; text: string; fix: string | null }
export type Sources = { at: string; late: number; groups: { name: string; note: string | null; rows: Source[] }[] }
export type MorningLine = { no: number; part: string; basis: 'fact' | 'est'; symbol: string | null; us: boolean; held: boolean; as_of: string; got_at: string; url: string; place: string
  body: { id?: string; name: string; unit?: string; value?: number; change?: number; diff?: boolean; since?: { d: string; change: number } | null; title?: string; plain?: string | null; by_ai?: boolean
    d?: string | null; what?: string; last?: string; driver?: string; move?: number; effect?: number; err?: number; was?: Mark; now?: Mark; reason?: string; near?: string[] } }
/** 아침 요약 한 판. 줄마다 원문, 기준일, 받은 시각이 있다 */
export type Morning = { day: string; version: number; at: string; since: string; today: boolean; watching: number; missing: { name: string; last: string | null }[]; failed: string[]
  minor: number; account: boolean; until: string; closed: string[]; hours: { d: string; open: string }[]; parts: { id: string; name: string; lines: MorningLine[] }[]
  note: { text: string; nos: number[] }[]
  news: { at: string; title: string; from: string; names: string[] }[] }
export type MorningPage = { days: string[]; late: boolean; brief: Morning | null }
export type Pin = { symbol: string; name: string; us: boolean; change?: number | null }
export type Found = { symbol: string; name: string; held: boolean; us: boolean }

export type Check = { id: string; ok: boolean; value: number | null; need: number; t?: number }
export type Shown = { no: number; sharpe: number; checks: Check[]; ic: number; ic_t: number; brier_gain: number
  first: string; last: string; trips: number; trip_mean: number | null; win_rate: number | null; hold_mean: number | null
  folds: { name: string; ic: number; days: number }[]; months: { m: string; ic: number }[]
  deciles: Decile[]
  influence: { label: string; how: string; share: number; mark: Mark | null; id: string | null }[]; rest: { count: number; share: number }; leaning: Leaning | null }
export type Model = { status: 'NONE' | 'RUNNING' | 'FAILED' | 'PASSED'; checks: { id: string; ok: boolean | null }[]
  registered: number; done: number; need: number | null; curve: { n: number; need: number }[]; pbo: number | null
  live: (Live & { odd_date: string; odd: { label: string; psi: number | null }[] }) | null
  shown: Shown | null; range: { ok: boolean; cover: number; better: boolean } | null
  trials: { no: number; name: string; info: string; done: boolean; ic: number | null; sharpe: number | null; passed: boolean | null }[]
  models: { id: string; fit_from: string; fit_to: string; valid_from: string; valid_to: string; checks: { id: string; ok: boolean }[] }[]
  retrain_failed: { id: string; failed: string[] } | null }

/** 영향 요소의 검증 상태. 서버의 brain/view.py가 붙인다 */
export type Mark = '확인' | '흔들림' | '약해짐' | '새로 찾음' | '근거 부족' | '시장 값' | '제안' | '기각'
export type Leaning = { confirmed: number; weak: number; unproven: number; market: number; weak_names: string[] }
export type Est = { b: number; se: number; n: number }
export type FactorBrief = { id: string; status: string; mark: Mark; grade: string | null; b: number; se: number; passed: boolean; covered: string | null }
export type Cell = FactorBrief & { d: string; t: string }
export type FactorDriver = { id: string; name: string; step: number; diff: boolean; bucket: string; sd?: number; max?: number }
export type Factors = { run: { as_of: string; first: string; split: string; tested: number; passed: number; missing: string[] } | null
  watch_day: string | null; counts: { [status: string]: number }; note: string | null
  changes: { id: string; name: string; was: Mark; now: Mark; as_of: string; reason: string }[]
  drivers: FactorDriver[]; targets: { name: string; beta: number | null }[]; cells: Cell[]
  info: { driver: string; name: string; how: string; used: boolean; share: number | null; h: { [days: string]: FactorBrief | undefined }; drop: Est | null }[]
  pairs: (FactorBrief & { name: string })[]; special: (FactorBrief & { name: string; origin: string })[]
  events: { name: string; n: number; h: { [days: string]: FactorBrief | undefined } }[]
  proposals: { id: string; name: string; sign: number | null; why: string; other: string | null }[]
  natural: { id: string; name: string; on: string; b: number; p: number }[]; ablation: { ic: number; se: number } | null }
export type Factor = FactorBrief & { kind: 'SENS' | 'PRED' | 'PAIR' | 'EVENT'; h: number; name: string; kind_name: string; driver_name: string
  step: number | null; diff: boolean | null; how: string | null; why: string | null; other: string | null; channel: string | null; by_ai: boolean
  status_help: string; reason: string; n: number; fit: number; later: number | null; score: number | null; path: [string, number][]
  history: { as_of: string; b: number; later: number | null; passed: boolean; grade: string | null }[]
  checks: { name: string; ok: boolean | null }[]; answers: { q: string; a: string; good: boolean | null }[]
  stocks: { symbol: string; name: string; b: number; se: number }[]
  detail: { years?: (Est & { y: number })[]; regimes?: (Est & { id: string })[]; lags?: (Est & { h: number })[]; bins?: Est[]
    path?: (Est & { d: number })[]; groups?: (Est & { g: string })[]; stocks?: { n: number } } }
export type StockFactors = { status: 'NONE' | 'OUT' | 'OK'; as_of: string | null; group: string | null; market: { beta: number } | null
  day: { d: string; ret: number; market: { name: string; move: number; effect: number }; group: number | null; rest: number; usual: number; odd: boolean
    parts: { id: string; name: string; move: number; diff: boolean; effect: number }[]; missing: string[] } | null
  drivers: { id: string; name: string; step: number; diff: boolean; effect: number; err: number; via_market: number; own: number; mark: Mark; hypo: string | null }[]
  events: { d: string; name: string; id: string; n: number; passed: boolean; day: number | null; after: { b: number; se: number } }[] }

/** 움직인 이유의 상태. 뒤의 다섯은 보여줄 답이 없다 */
export type MoveState = '찾음' | '짐작' | '못 찾음' | '찾는 중' | '꺼짐' | '버림' | '한도' | '실패'
export type MoveSource = { no: number; kind: string; text: string; url: string | null; place: string; known_at: string; before: boolean; own: boolean }
export type MoveClaim = { text: string; role: '이유' | '뒤에 나온 보도' | '배경'; quote: string; sources: MoveSource[] }
export type Moment = { id: number; at: string; total: number; rest: number; z: number; state: MoveState; told_at: string | null; unknown: string; by_rule: boolean; missing: string[]; claims: MoveClaim[] }
/** 마지막으로 나눈 1분. why가 있으면 나누지 못한 까닭이고 나머지 값은 비어 있다 */
export type Divided = { at: string; late: boolean; total: number; why: string | null; index: string; index_move: number | null; sector_move: number | null; market: number | null; sector: number | null
  parts: { id: string; name: string; diff: boolean; move: number; effect: number }[]; rest: number | null; z: number | null; usual: number | null; missing: string[] }
export type LiveStock = { symbol: string; name: string; now: string; session: boolean; day: string | null; today: boolean; group: string | null; open?: string; close?: string
  line: [number, number, number | null][]; last: Divided | null; moves: Moment[]; threshold: number; alive: boolean; cost: { used: number; limit: number; month_used: number; month_limit: number }; heard: { filings: string | null; news: string | null }
  news: { kind: string; text: string; url: string | null; place: string; known_at: string; plain: string | null }[]; after: StockFactors['events']
  price: { price: number; diff: number; change: number; at: string; late: boolean } | null; forecast: { status: string; date: string | null; prob: number | null; base: number | null; why: string | null } }
export type Movers = { day: string; at: string | null; late: boolean; threshold: number; watching: number; crossed: number; undivided: number
  rows: { symbol: string; name: string; total: number; rest: number | null; z: number | null; why: string | null; move: { at: string; z: number; state: MoveState; text: string | null } | null }[] }

/** 조건검색. 값은 화면에 적는 단위(%, 억원, 거래일)다 */
export type Cond = { f: string; op: '>=' | '<=' | '>' | 'in'; v: number | string[] }
export type Field = { id: string; group: string; name: string; how: string; start: number | string; unit: string; kind: 'num' | 'since' | 'pick'; op: Cond['op']; options: string[]; cover: number | null }
/** 한 보유 기간의 성적. 30건이 안 되면 n과 shut뿐이다 */
export type Score = { h: number; n: number; shut: number; net?: number; kospi?: number; win?: number; base_win?: number; low?: number; b?: number; se?: number | null; p?: number | null
  regimes?: { [id: string]: { n: number; b?: number; se?: number | null } } }
export type Period = { first: string | null; last: string | null; rows: Score[]; path: { n: number; mine: number[]; all: number[] } | null }
export type Verdict = '확인' | '미확인' | '표본 부족' | '약화'
export type SavedCond = { id: number; name: string; conds: Cond[]; text: string[]; as_of: string; seal_from: string; tests: number; seq: number; h: number; n: number; b: number | null; p: number | null
  seal_n: number; seal_b: number | null; seal_p: number | null; level: number; seal_level: number; state: Verdict; open: Period; seal: Period; live: (Period & { days: number; now: number }) | null }
export type ScreenPage = { as_of: string | null; from: string | null; seal_from: string | null; locked: boolean; tests: number; level: number; opened: number; hidden: number
  rules: { sealed: number; gap: number; least: number; cost: number; judged: number[]; level: number }; fields: Field[]; saved: SavedCond[]
  past: { conds: Cond[]; text: string[]; h: number | null; n: number; b: number | null; p: number | null; as_of: string; saved: number | null }[] }
export type Matched = { as_of: string; conds: Cond[]; text: string[]; key: string; tested: boolean; saved: number | null; columns: { f: string; name: string; unit: string; kind: Field['kind'] }[]
  total: number; of: number; rows: { symbol: string; name: string; days: number; fresh: boolean; values: (number | string | null)[]; change: number | null }[] }
export type Tested = { open: Period; h: number | null; tests: number; level: number; passed: boolean }

/** 급등 관찰. 비율은 모두 0~1 */
export type Alike = { n: number; up: number; up_usual: number; down: number; down_usual: number; net: number; all: number }
export type SurgeRow = { symbol: string; name: string; change: number | null; rules: string[]; held: boolean; risen: boolean; days: number; ret_1: number | null; ret_20: number | null; rel_ret_20: number | null; value_surge: number | null
  pos_20: number | null; band_low: number | null; atr_pct: number | null; alike: Alike | null; up?: number; down?: number | null; usual?: number; why?: [string, number][]; rest?: number }
export type PaperTrade = { rule: string; as_of: string; symbol: string; name: string; state: '모의 매도' | '모의 보유' | '매수 대기' | '매수 불가' | '시가 이탈'; entered?: string; entry?: number; last?: string; exit?: number
  net?: number; excess?: number; high?: number; low?: number }
export type PaperSum = { n: number; open: number; skipped: number; net?: number; b?: number; se?: number | null; p?: number | null; win?: number; high?: number; low?: number }
export type SurgeStage = 'none' | 'wait' | 'fail' | 'pass'
export type SurgePage = { stage: SurgeStage; ready: boolean; cost: number; hold: number; gap: number; alike: number; goals: { [id: string]: string }; rules: { id: string; name: string; how: string }[]
  as_of: string | null; since: string | null; rows: SurgeRow[]; scans: { rule: string; scanned: number; found: number; at: string }[]; trades: PaperTrade[]; sums: { [rule: string]: PaperSum }
  target?: string; n?: number; upcoming?: boolean; names?: { [rule: string]: string }; days?: number; least?: number }
/** 장중 감지. ret은 감지했을 때의 등락률, since는 감지한 가격부터 지금까지 */
export type SpotHit = { rule: string; at: string; price: number; ret: number; times: number; burst: number; push: number; market: number
  score: { state: string; net?: number; edge?: number; high?: number; low?: number; lead?: number | null } | null }
export type SpotRow = { symbol: string; name: string; early: boolean; hits: SpotHit[]; price: number; change: number; since: number; path: (number | null)[] }
export type SpotState = 'none' | 'few' | 'wait' | 'pass' | 'stop'
export type SpotSum = { n: number; days: number; skipped: number; next?: number | null; net?: number; edge?: number; se?: number | null; win?: number; high?: number; low?: number; up?: number; up_usual?: number
  down?: number; down_usual?: number; lead?: number | null }
export type SpotPage = { day: string | null; open: boolean; today: boolean; stopped: boolean; at: string | null; targets: number; checked: number; opened?: string; closed?: string; times: string[]; rows: SpotRow[]
  cost: number; least: number; look: number; left: number; days: number; since: string | null; past: { n: number; since: string; until: string } | null
  rules: { id: string; name: string; how: string; early: boolean; state: SpotState; judged: { days: number; n: number; edge: number | null; level: number } | null }[]; sums: { live: { [rule: string]: SpotSum }; past?: { [rule: string]: SpotSum } } }
export type Lit = { n: number; net?: number; b?: number; se?: number | null; p?: number | null; U5?: { rate: number; usual: number; p: number | null }; D5?: { rate: number; usual: number; p: number | null } }
export type Part = 'open' | 'seal'
export type Gap = { n: number; b: number | null; se: number | null; p: number }
export type Trait = { id: string; name: string; flag: boolean; back: (Gap & { d: number; q: number })[]; fall: Gap; seal: Gap; found: boolean; sure: boolean; both: boolean; lead: number; signal?: { [p in Part]: Lit } }
export type Rates = { all: { [id: string]: number | null }; rows: number; missed: number; years: { y: string; up: number; down: number }[]; regimes: { [id: string]: { up: number; down: number } }
  groups: { name: string; n: number; up: number; down: number; usual: number; p: number | null }[] }
export type ExitRow = { id: string; name: string; net: number; b: number; se: number | null; p: number | null; win: number; hold: number; bad: number; diff: number; diff_se: number | null; diff_p: number | null }
export type SurgeStudy = { days: { [p in Part]: [string, string] }; cases: { [p in Part]: { up: number; down: number } }; tests: number; found: number; sure: number; traits: Trait[]; rates: { [p in Part]: Rates }
  stack: { of: number; rows: ({ k: number } & { [p in Part]: Lit })[] } | null; after: { [p in Part]: { n: number; mean: number[]; low: number[]; high: number[]; kept: number; lost: number; day: number } | null }
  exits: { [rule: string]: { [p in Part]: { n: number; skipped: number; rows: ExitRow[] } } } }
export type Basket = { n: number; net?: number; b?: number; se?: number | null; p?: number | null; win?: number; high?: number; low?: number; fell?: number; lead?: number | null; mdd?: number; total?: number }
export type SurgeTrial = { trial_no: number; target: 'U5' | 'D5'; kind: string; name: string; at: string; as_of: string | null; passed: boolean | null; used: boolean; valid: [string, string]
  metrics: { days: number; usual: number; p5: number; p10: number; lift10: number; vol10: number; t: number; t_vol: number; recall10: number; ap: number; brier: number; brier_base: number; deciles: Decile[]
    folds: { name: string; lift: number; days: number }[]; checks: (Check & { p?: number | null })[]; top5?: Basket; calm5?: Basket } | null }
export type SurgeLab = { stage: SurgeStage; ready: boolean; goals: { [id: string]: string }; cost: number; trials: SurgeTrial[]
  study: { as_of: string; seal_from: string; body: SurgeStudy; rules: { [id: string]: string }; basis: { back: number[]; peers: number; q: number; gap: number; flag: number; top: number; exit_level: number } } | null }

export type OrderStatus = 'SAVED' | 'SENT' | 'ACCEPTED' | 'PARTIAL' | 'CANCELING' | 'UNKNOWN' | 'NEEDS_USER' | 'FILLED' | 'CANCELED' | 'REJECTED' | 'NOT_SENT'
export type PaperOrder = { id: number; attempt: number; qty: number; price: number; filled: number; canceled: number; rejected: number; status: OrderStatus; note: string | null; sent_at: string | null
  binding: string; limits: { [id: string]: number }; paid: number | null }
export type PaperPlan = { symbol: string; name: string; side: 'BUY' | 'SELL'; part: 'OPEN' | 'CLOSE'; reasons: string[]; close: number | null; cap: number | null; low: number | null; result: string | null; orders: PaperOrder[] }
export type PaperHeld = { symbol: string; name: string; qty: number; avg: number; opened_on: string; days: number; price: number | null; value: number | null; net: number | null; ret: number | null; stop: number | null; limit: number | null }
export type PaperTrip = { symbol: string; name: string; opened_on: string; closed_on: string; days: number; buy: number; net: number; ret: number }
export type PaperKind = 'START' | 'END' | 'HALT' | 'RELEASE' | 'SKIP' | 'NOT_SENT'
export type PaperAsk = { id: number; kind: PaperKind; note: string | null; at: string; done_at: string | null; ok: boolean | null; result: string | null }
export type PaperLog = { at: string; what: 'ORDER' | 'STATE' | 'ASK'; kind: string; name: string | null; side: 'BUY' | 'SELL' | null; note: string | null
  body: { filled?: number; canceled?: number; rejected?: number; why?: string; text?: string; reasons?: string[]; ok?: boolean; result?: string } }
export type PaperRun = { id: number; strategy: string; name: string; kind: 'PRACTICE' | 'PAPER'; capital: number; per_symbol: number; started_on: string; slots: number; closing: boolean; why: Goal[] }
export type Offer = { symbol: string; side: 'BUY' | 'SELL'; name: string; qty: number; close: number; blocked: string | null; cap?: number; prob?: number; exp?: number; rank?: number; news?: string[]; ex_dates?: string[]; reasons?: string[]; avg?: number; stop?: number; days?: number }
export type Given = { id: number; day: string; symbol: string; side: 'BUY' | 'SELL'; name: string; max_qty: number; bound: number | null; kind: string; by: string; at: string; revoked_at: string | null
  checked_at: string | null; reason: string | null; price: number | null; qty: number | null; binding: string | null }
/** day가 없으면 승인할 예측이 없는 날이라 past와 gate만 온다 */
export type ApprovalPage = { at: string; demo: boolean; day: string | null; confirmed: string | null; passkey: boolean; past: Given[]; gate: { id: 'observe' | 'paper' | 'practice' | 'sender'; value: number; need: number | null }[]
  phase: 'WAIT' | 'RESERVED' | 'NOW' | 'CLOSED'; opens: string; first: string; until: string; saved_at: string; halt: { state: 'BUY_HALT' | 'FULL_HALT'; reasons: string[] } | null; no_buy: string | null
  room: { total: number; symbol: number; slots: number; left: number; slots_left: number }; buys: Offer[]; sells: Offer[]; given: Given[] }
export type PaperBeat = { at: string; alive: boolean; ready: boolean; note: string | null }
export type PaperPage = { at: string; beats: { ORDER: PaperBeat | null; GUARD: PaperBeat | null }; same: boolean; state: { state: 'OK' | 'BUY_HALT' | 'FULL_HALT'; reasons: string[]; note: string | null; at: string | null }
  drills: { name: string; ok: boolean | null; detail: string; at: string | null }[]; limit: { total: number; symbol: number; slots: number; loss: number }; asks: PaperAsk[]
  choices: { id: string; name: string; checks: Goal[]; ready: boolean }[]; past: { id: number; name: string; kind: PaperRun['kind']; from: string; to: string; days: number; trips: number; cum: number | null }[] }
  & ({ run: null } | PaperOn)
export type PaperOn = { run: PaperRun; times: { open: string; close: string; first: string; second: string; last: string; sell: string[] } | null
  day: { day: string; planned_at: string; no_buy: string | null; checked_at: string | null; done_at: string | null; today: boolean } | null; plan: PaperPlan[]; held: PaperHeld[]
  kpi: { worth: number | null; cash: number; stock: number | null; cum: number | null; today: number | null; today_won: number | null; slots: number; priced_at: string | null }
  recon: { last: { why: string; items: { symbol: string; name: string; mine: number; broker: number; kept?: number }[]; count: number; strangers: number; ok: boolean; at: string } | null; n: number; bad: number; cash: { day: string; cash: number; broker_cash: number | null } | null }
  trades: { n: number; wins: number; mean: number | null; net: number; rows: PaperTrip[] }; curve: { d: string; v: number }[]
  checks: { rows: { id: 'days' | 'trips' | 'wrong' | 'twice' | 'drills'; value: number; need: number; ok: boolean }[]; counts: boolean; ready: boolean }; log: PaperLog[] }

export type SimPlan = { name: string; market: 'ALL' | 'KOSPI' | 'KOSDAQ'; pick: 'strata' | 'all'; stocks: number; rounds: number; step: number; horizons: number[]; models: string[]; returns: boolean; surge: boolean; ablation: boolean; trading: boolean
  resamples: number; paths: number; train_years: number; retrain: number; thin: number; capital: number; slip: number; seed: number; mode?: 'explore' | 'verify' }
/** 실험을 다시 돌려 볼 수 있게 남긴 것. 이것을 남기기 전의 실험에는 없다 */
export type SimStamp = { code: { commit: string | null; changed: boolean | null; source: string }; inputs: { [k: string]: string }; as_of: string; seed: number; costs: { fee: number; slippage: number; round_trip: number }; tools: { [k: string]: string | number }; result: string }
export type SimClaim = { model: string; h: number; ic: number; t: number; gain: number; q: number }
export type SimSummary = { points: number; wanted: number; first: string; last: string; trained: number; rows: number; predictions: number; per_day: number; symbols: number; gone: number; inputs: number; missing: number[]; main: string
  mode?: 'explore' | 'verify'; stocks?: { wanted: number | null; low: number; high: number }; scored?: number; dropped?: number; apart?: { [h: string]: number }; stamp?: SimStamp
  candidates: number; tested: number; claim: SimClaim | null; confirm?: { ok: boolean; why: string; p?: number; ic?: number; gain?: number; points?: number }; retest?: { id: number; status: SimIdea['status']; result: SimCrash & { why: string } }[] }
export type SimStatus = 'WAIT' | 'RUNNING' | 'DONE' | 'FAILED' | 'CANCELED'
export type SimRun = { id: number; kind: 'RESEARCH' | 'CONFIRM' | 'RETEST'; base_id: number | null; name: string; status: SimStatus; asked_at: string; started_at: string | null; finished_at: string | null; step: string | null; done: number; total: number; cancel: boolean
  error: string | null; as_of: string | null; seen_from: string | null; seen_to: string | null; summary: SimSummary | null }
export type SimPage = { refuse: string | null; refuse_surge: string | null; on: boolean; data: { T: number; from: string; to: string; markets: { [id: string]: { first: number; per_day: number } } } | null
  options: { modes: { [id: string]: string }; verify: number; markets: { [id: string]: string }; picks: { [id: string]: string }; horizons: number[]; limits: { [id: string]: [number, number] }; names: { [id: string]: string }; models: { id: string; name: string; ok: boolean }[] }
  presets: { [name: string]: SimPlan }; runs: (SimRun & { fresh: number | null; need: number | null })[]
  asks: SimAsk[] }
export type SimAsk = { id: number; kind: 'START' | 'CONFIRM' | 'CANCEL' | 'EXPLAIN' | 'IDEA' | 'RETEST'; name: string | null; run: number | null; idea: number | null; at: string; done_at: string | null; ok: boolean | null; result: string | null }
export type SimCheck = { plan: SimPlan; points: number; wanted: number; first: string; last: string; per_day: number; low: number; apart: number; results: number; blocks: number; fits: number; seen_to: string; notes: string[]; refuse: string | null }
type Num = number | null
export type SimCell = { model: string; h: number; points: number; n: number; ic: Num; t: Num; top: Num; base: Num; gain: Num; net: Num; name?: string; how?: string }
export type SimModel = SimCell & { blocks: number; p: Num; q: Num; right: Num; brier: Num; gain_t: Num; verdict: string }
export type SimSurge = { level: string; name: string; h: number; model: string; points: number; picks: number; hits: number; rate: Num; base: Num; lift: Num; q?: Num; over_vol?: Num; verdict?: string | null; days: Num; dip: Num; after: Num; kept: Num; early: Num; net: Num; net_all: Num }
export type SimTrade = { code: string; name: string; how: string; ret: Num; year: Num; final: number; mdd: Num; sharpe: Num; trades: number; won: Num; each: Num; hold: Num; exposure: Num; excess: Num; q: Num; luck: Num; beat: number; of: number; unsettled?: number; ret_zero?: Num
  slip: { [k: string]: Num }; missed: { [why: string]: number }; why: { [why: string]: number }; left: number; curve: number[] }
export type SimScene = { code: string; name: string; how: string; low: number; mid: number; high: number; lose: number; mdd: number; mdd_bad: number; deep: number; streak: number; hist: number[] }
export type SimParts = { checks: { name: string; ok: boolean; detail: string }[]; models: SimModel[]; time: { h: number; from: string[]; to: string[]; models: { [id: string]: Num[] } }; calibration: { [h: string]: { pred: number; real: number; n: number; se: number }[] }
  phases: SimCell[]; phase_points: { [name: string]: number }; groups: SimCell[]; tiers: SimCell[]
  symbols: { model: string; h: number; rows: { symbol: string; name: string; group: string; n: number; prob: Num; real: Num; picked: number; won: Num; net: Num }[] }
  inputs: { id: string; name: string; kind: string; share: Num; ic?: Num; t?: Num; q?: Num }[]
  failures: { model: string; h: number; picks: number; lost: number; rate: Num; tested: number; passed: number; ideas: string[]; missed: { n: number; caught?: Num; bottom?: Num }
    causes: { code: string; name: string; how: string; n: number; share: number; won_share: Num; loss: Num }[]; signs: { id: string; name: string; high: Num; low: Num; q: Num }[]; where: { kind: string; name: string; rate: Num; n: number; q: Num }[]
    repeat: { symbol: string; name: string; n: number; lost: number }[] }
  returns?: { model: string; h: number; r2: Num; mae: Num; mae_flat: Num; ic: Num; t: Num; pred: Num; real: Num }[]
  resample?: { h: number; rows: { model: string; times: number; count: number; ic: Num; ic_low: Num; ic_high: Num; gain: Num; gain_low: Num; gain_high: Num; above: Num }[] }
  surge?: SimSurge[]; steps?: { code: string; name: string; inputs: number; ic: Num; top: Num; gain: Num; against: string | null; empty: boolean; diff: Num; q?: Num }[]
  trades?: { model: string; h: number; capital: number; rows: SimTrade[]; days: string[]; kospi: number[]; kospi_ret: Num; kospi_mdd: Num }
  montecarlo?: { strategy: string; paths: number; days: number; edges: number[]; scenes: SimScene[] } }
export type SimCrash = { n: number; rate: Num; rest: Num; p: Num }
export type SimNote = { model: string; h: number; limit: number; total: { picked: number; crashed: number; crashed_percent: number; points: number }; tested: number; asked: number; summary: string
  answers: { id: string; name: string; grade: string; text: string; nos: number[] }[]; rows: { no: number; label: string; n: number; rate: Num; rest: Num; q: Num; grade: string; later: boolean }[]; needs: { name: string; why: string }[] }
export type SimIdea = { id: number; label: string; why: string; other: string; found: SimCrash & { q: Num; grade: string }; status: '제안' | '채택' | '기각' | '확인' | '확인 실패' | '판정 불가'; at: string; known_to: string | null; retest_id: number | null
  result: (SimCrash & { why: string }) | null }
export type SimDetail = SimRun & { plan: SimPlan; claim: SimClaim | { ideas: { id: number; label: string }[]; known_to: string; h: number } | null; before: number; parts: SimParts; note: { at: string; body: SimNote } | null; no_ai: string | null; on: boolean; ideas: SimIdea[]; asks: SimAsk[]
  retest: { ideas: number; known_to: string; h: number; fresh: number; need: number; run: { id: number; status: SimStatus } | null } | null
  confirm: { id: number; status: SimStatus; summary: SimSummary | null } | null; verify: number; model_names: { [id: string]: string }; strategies: { [code: string]: string }; levels: { [id: string]: string }; kept: boolean }
export type SimSymbol = { symbol: string; name: string; model: string; days: string[]; rows: { [h: string]: [Num, Num][] } }

/** 경제 시나리오. 서버의 brain/scenario.py */
export type WhatSize = { sd: number; up: number; down: number }
export type WhatDriver = { id: string; name: string; bucket: string; diff: boolean; sizes: { [days: string]: WhatSize } | null; sure: string[] }
export type WhatRow = { symbol: string | null; name: string; us: boolean; value: number | null; group: string | null }
export type WhatPage = { as_of: string | null; from: string; window: number; drivers: WhatDriver[]; held: number
  risk: { top: { name: string; share: number }; group: { name: string; share: number }; groups: number; corr: number | null; lean: { id: string; name: string; diff: boolean; size: number; b: number; se: number }[] } | null }
type Moved = { id: string; name: string; diff: boolean; size: number }
export type WhatIf = { days: number; as_of: string; from: string; moves: Moved[]
  total: { value: number; won: number; se: number; low: number; high: number; parts: number[]; cash: number; all: number } | null
  rows: (WhatRow & { b: number; se: number; low: number; high: number; n: number; parts: number[] })[]; left: (WhatRow & { why: string })[]
  warn: ({ kind: 'size'; id: string; name: string; most: number | null } | { kind: 'few'; n: number })[]; others: Moved[]; check: { cover: number; n: number; explained: number } | null
  similar: { n: number; known: number; mid: number | null; fell: number; rows: { from: string; to: string; moves: number[]; kospi: number | null; own: number | null; share: number }[] } }

export type Loaded<T> = { data: T | null; error: string | null; retry: () => void }

/** 서버가 거절했을 때의 까닭. status로 무엇을 할지 고른다 */
export class Refused extends Error {
  constructor(message: string, readonly status: number) { super(message) }
}

/** 로그인이 풀렸다는 신호. Login.tsx의 Gate가 듣는다 */
export const LOCKED = 'stockdash.locked'

export async function get<T>(path: string, signal?: AbortSignal, change?: { method: 'POST' | 'DELETE'; body?: unknown }): Promise<T> {
  const res = await fetch(path, { signal, ...(change && { method: change.method, body: change.body ? JSON.stringify(change.body) : undefined,
    headers: { 'X-Stockdash': '1', 'Content-Type': 'application/json' } }) })
  if (res.status === 401 && !path.startsWith('/api/login')) dispatchEvent(new Event(LOCKED))
  if (!res.ok) throw new Refused(((await res.json().catch(() => null)) as { detail?: string } | null)?.detail ?? '자료를 읽지 못함', res.status)
  return res.json() as Promise<T>
}

// 정규장이 아닐 때는 시세와 잔고가 거의 바뀌지 않는다. /api/state를 읽을 때마다 main.tsx가 알려 준다
let calm = false
export const setCalm = (v: boolean) => { calm = v }

/** 주소를 주기적으로 다시 읽는다. rest는 정규장이 아닐 때의 간격. 실패하면 마지막 자료를 남기고 error로 알린다. retry는 기다리지 않고 바로 다시 읽는다 */
export function usePoll<T>(path: string | null, seconds: number, rest = seconds): Loaded<T> {
  const [state, set] = useState<{ data: T | null; error: string | null; path: string | null }>({ data: null, error: null, path: null })
  const [turn, setTurn] = useState(0)
  useEffect(() => {
    if (!path) return
    const p = poller<T>(signal => get<T>(path, AbortSignal.any([signal, AbortSignal.timeout(15_000)])), data => set({ data, error: null, path }), e => {
      const error = e instanceof TypeError || (e as Error).name === 'TimeoutError' ? '서버 연결 끊김' : (e as Error).message
      // 다른 종목의 지난 자료를 지금 종목인 것처럼 남기지 않는다
      set(old => ({ data: old.path === path ? old.data : null, error, path }))
    }, () => document.hidden ? null : (calm ? Math.max(rest, seconds) : seconds) * 1000)
    const wake = () => { if (!document.hidden) void p.load() }
    void p.load()
    document.addEventListener('visibilitychange', wake)
    return () => { p.stop(); document.removeEventListener('visibilitychange', wake) }
  }, [path, seconds, rest, turn])
  const retry = () => setTurn(t => t + 1)
  return state.path === path ? { data: state.data, error: state.error, retry } : { data: null, error: null, retry }
}

/** 조회 기간처럼 조건만 바뀐 동안 앞의 자료를 남긴다. 다른 종목으로 넘어갈 때는 key로 새로 시작한다 */
export function useKept<T>(data: T | null): T | null {
  const [kept, keep] = useState(data)
  if (data && data !== kept) keep(data)
  return data ?? kept
}

export type AiKind = { kind: string; name: string; built: boolean; limit: number; usd: number; calls: number; simple: number; tokens_in: number; tokens_out: number; dropped: number; failed: number
  reused: number; rule: number; sampled: number; blocked: number }
/** AI 사용 현황. 금액은 달러 */
export type AiPage = { month: string; day: string; cap: { day: number; month: number; spare: number }; today: number
  total: { calls: number; tokens_in: number; tokens_out: number; dropped: number; failed: number; usd: number; reused: number; rule: number; blocked: number }
  kinds: AiKind[]; days: { d: string; usd: number }[]; quality: { name: string; bad: number; n: number; rate: number | null; limit: number; ok: boolean | null; text: string }[]
  ideas: { name: string; made: number; waiting: number; refused: number; judged: number; kept: number; usd: number; each: number | null }[]
  moves: { days: number; need: number; rows: { verdict: '찾음' | '짐작' | '못 찾음'; n: number; mean: number | null }[] }
  models: { name: string; tier: string; calls: number; dropped: number; usd: number; each: number | null }[]
  recent: { at: string; kind: string; choice: string; why: string; run: number | null; usd: number | null; status: string | null }[] }
