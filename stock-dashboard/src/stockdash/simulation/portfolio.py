"""가상 계좌. 예측 순위를 받아 하루씩 사고팔고, 날마다의 잔고와 거래를 돌려준다.

현금으로만 사고, 한 종목은 투자금의 10%까지, 정수 주로만 산다. 그날 판 돈은 다음 날부터 쓴다.
"""

from dataclasses import dataclass

import numpy as np

from ..brain import stats
from ..model import judge
from ..model.rules import FEE, VALUE_SHARE, MarketRules
from .evaluation import num, strict
from .execution import LONGEST, STOP, STRATEGIES, SURGE_VOLUME, TARGET, TRAIL, WAIT, Market, Prices, Strategy

SLOTS, WEIGHT = 10, 0.10
DIVIDEND_TAX = 0.154
RANDOMS = 20                   # 같은 규칙으로 무작위 종목을 산 계좌의 수
NEAR = 0.01                    # 목표 비중과 이보다 적게 다르면 그대로 둔다


@dataclass
class Lot:
    qty: int
    cost: float                # 산 금액 + 수수료
    price: float               # 산 가격. 권리락이 있으면 함께 고친다
    peak: float
    day: int
    got: float = 0.0           # 일부 판 돈과 배당
    why: str | None = None     # 다음 날 시가에 팔 까닭


@dataclass(frozen=True)
class Result:
    equity: np.ndarray         # 첫날 앞의 투자금부터
    turnover: np.ndarray       # 날마다 사고판 금액 ÷ 잔고
    exposure: np.ndarray       # 주식의 비중
    trades: list[tuple[int, int, int, float, str]]     # (산 날, 판 날, 종목, 비용을 뺀 수익률, 까닭)
    missed: dict[str, int]
    left: int
    unsettled: int = 0         # 들고 있는 것 가운데 시세가 끊겼지만 상장폐지로 확인하지 못한 것
    doubt: float = 0.0         # 마지막 종가로 셈한 돈: 상장폐지로 끝낸 것과 위의 것. 실제로 그 값에 팔 수 있었는지 모른다

    @property
    def returns(self) -> np.ndarray:
        return self.equity[1:] / self.equity[:-1] - 1


def run(m: Market, s: Strategy, signals: dict[int, list[int]], span: tuple[int, int], capital: float, step: int, delay: int = 0, miss: float = 0.0,
        weight: float = WEIGHT, seed: int = 0) -> Result:
    """signals: 예측한 날 저녁 → 점수가 높은 순서의 종목. span은 사고파는 날의 [시작, 끝]"""
    p, rng = m.p, np.random.default_rng(seed)
    lots: dict[int, Lot] = {}
    cash, watch = float(capital), {}
    pay: dict[int, float] = {}
    equity, turnover, exposure, trades, missed, doubt = [float(capital)], [], [], [], {}, 0.0
    room = min(SLOTS, max(1, round(SLOTS * step / s.hold))) if s.at_close else SLOTS     # 보유 기간에 나누어 사서 늘 비슷한 수를 들고 있는다

    def note(why: str) -> None:
        missed[why] = missed.get(why, 0) + 1

    def sell(i: int, price: float, D: int, why: str, qty: int | None = None) -> float:
        lot = lots[i]
        n = lot.qty if qty is None else qty
        got = n * price * (1 - m.slip(D, i, price)) * (1 - FEE - m.tax(D))
        if n == lot.qty:
            del lots[i]
            trades.append((lot.day, D, i, (got + lot.got) / lot.cost - 1, why))
        else:
            lot.qty, lot.got = lot.qty - n, lot.got + got
        return got

    def buy(i: int, price: float, D: int, budget: float) -> float:
        fill = price * (1 + m.slip(D, i, price))
        n = int(min(budget, cash / (1 + FEE), p.adv[D - 1, i] * VALUE_SHARE) / fill)
        if n < 1:
            note("현금 부족" if cash < min(budget, fill * (1 + FEE)) else "거래대금 부족" if p.adv[D - 1, i] * VALUE_SHARE < fill else "한 주가 비중보다 비쌈")
            return 0.0
        spent = n * fill * (1 + FEE)
        if i in lots:
            lot = lots[i]
            lot.price, lot.qty, lot.cost = (lot.price * lot.qty + fill * n) / (lot.qty + n), lot.qty + n, lot.cost + spent
        else:
            lots[i] = Lot(n, spent, fill, fill, D)
        return spent

    for D in range(span[0], span[1] + 1):
        y, worth, moved, income = D - 1, equity[-1], 0.0, pay.pop(D, 0.0)
        # ① 권리락과 배당. 권리는 그 값에 정리해 같은 종목을 더 산 것으로 치고, 한 주가 안 되는 몫은 그날 기준가로 셈해 돈으로 받는다
        for i, lot in list(lots.items()):
            k = p.factor[D, i]
            if np.isfinite(k) and abs(k - 1) > 1e-6:
                exact = lot.qty / k
                lot.qty, lot.price, lot.peak = int(exact + 1e-9), lot.price * k, lot.peak * k
                odd = max(0.0, exact - lot.qty) * p.base[D, i]
                income, lot.got = income + odd, lot.got + odd
                if not lot.qty:                         # 병합으로 한 주도 남지 않았다
                    del lots[i]
                    trades.append((lot.day, D, i, lot.got / lot.cost - 1, "단주 정산"))
        for i, amount, day in p.dividends.get(D, ()):
            if i in lots:
                cut = lots[i].qty * amount * (1 - DIVIDEND_TAX)
                pay[max(day, D + 1)] = pay.get(max(day, D + 1), 0.0) + cut
                lots[i].got += cut
        # ② 어제 정한 매도와 비중 맞추기
        picks = signals.get(y - delay)
        if s.rebalance and picks is not None:
            keep = set(picks[:s.rebalance])
            for i in [i for i in lots if i not in keep]:
                lots[i].why = lots[i].why or "순위 밖"
        sold = set()
        for i in [i for i, lot in lots.items() if lot.why]:
            if m.can_sell(D, i, p.open[D, i]):
                sold.add(i)
                moved += lots[i].qty * p.open[D, i]
                income += sell(i, p.open[D, i], D, lots[i].why)
        # ③ 매수. 장중의 매도보다 먼저다. 시가가 지난 뒤에 판 자리와 종목을 그 시가로 다시 살 수는 없다
        wanted: list[tuple[int, float | None]] = []
        if picks is not None and s.entry in ("open", "limit"):
            wanted = [(i, float(p.held[y, i]) if s.entry == "limit" else None) for i in picks[:s.rebalance or room]]
        if s.entry in ("volume", "break"):
            # 오늘 다시 뽑혀도 어제까지 쌓인 감시 기간은 먼저 검사한다.
            confirmed = set()
            for i, since in list(watch.items()):
                if y - since > WAIT:
                    del watch[i]
                elif y > since and _confirmed(p, s.entry, y, i):
                    wanted.append((i, None))
                    confirmed.add(i)
                    del watch[i]
            if picks is not None:
                for i in picks[:room]:
                    if i not in lots and i not in confirmed:
                        watch[i] = y
        for i, limit in wanted:
            held = lots.get(i)
            if held and not s.rebalance:
                continue                                # 이미 산 종목은 더 사지 않는다
            if i in sold:
                note("당일 매도 종목")                  # 시가에 판 종목을 같은 시가에 다시 사지 않는다. 다음 거래일부터 산다
                continue
            if not held and len(lots) >= (s.rebalance or SLOTS):
                note("자리 없음")
                continue
            if why := m.no_buy(D, i):
                note(why)
                continue
            if miss and rng.random() < miss:
                note("체결 실패")
                continue
            price, budget = p.open[D, i], worth * weight
            if limit is not None:
                if not np.isfinite(limit) or limit <= 0:
                    note("전일 종가 미수신")
                    continue
                if price > limit and (not np.isfinite(p.low[D, i]) or p.low[D, i] <= 0):
                    note("저가 미수신")
                    continue
                if p.low[D, i] >= limit and price > limit:      # 지정가보다 아래로 내려온 적이 있어야 체결로 본다
                    note("지정가에 닿지 않음")
                    continue
                price = min(price, limit)
            if held:
                gap = budget - held.qty * price
                if abs(gap) < worth * NEAR:
                    continue
                if gap < 0:
                    n = int(-gap / price)
                    if 0 < n < held.qty and m.can_sell(D, i, price):
                        moved += n * price
                        income += sell(i, price, D, "비중 조절", n)
                    continue
                budget = gap
            spent = buy(i, price, D, budget)
            cash -= spent
            moved += spent
        # ④ 목표가와 손절가. 산 날에도 저가가 손절가에 닿았으면 판다. 그날의 고가는 사기 전이었을 수 있어 목표가는 다음 날부터 본다
        if s.bracket:
            for i in list(lots):
                o, low, high, stop, goal, new = p.open[D, i], p.low[D, i], p.high[D, i], lots[i].price * (1 - STOP), lots[i].price * (1 + TARGET), lots[i].day == D
                if not np.isfinite(o) or not np.isfinite(low):
                    continue
                at, why = (stop if new else min(o, stop), "손절") if low <= stop else (max(o, goal), "목표가") if high >= goal and not new else (None, "")
                if at is not None and m.can_sell(D, i, at):
                    moved += lots[i].qty * at
                    income += sell(i, at, D, why)
        # ⑤ 종가의 판정과 매도
        for i, lot in list(lots.items()):
            c = p.close[D, i]
            if not np.isfinite(c):
                if p.gone[D, i]:                        # 상장폐지로 확인한 날 마지막 종가로 끝낸다. 그 전에는 들고 있는 것으로 둔다
                    income, doubt = income + lot.qty * p.held[D, i], doubt + lot.qty * p.held[D, i]
                    del lots[i]
                    trades.append((lot.day, D, i, (lot.qty * p.held[D, i] + lot.got) / lot.cost - 1, "상장폐지"))
                continue
            lot.peak = max(lot.peak, c)
            if s.rebalance:
                continue
            if D - lot.day + 1 >= s.hold:
                if s.at_close and m.can_sell(D, i, c):
                    moved += lot.qty * c
                    income += sell(i, c, D, "기간")
                else:
                    lot.why = "기간"
            elif s.ma and c < p.ma20[D, i]:
                lot.why = "추세 이탈"
            elif s.trail and c < lot.peak - TRAIL * p.atr[D, i]:
                lot.why = "추적 손절"
        cash += income
        stock = sum(lot.qty * p.held[D, i] for i, lot in lots.items())
        equity.append(cash + stock)
        turnover.append(moved / worth)
        exposure.append(stock / equity[-1])
    off = [i for i in lots if not np.isfinite(p.close[span[1], i])]
    return Result(np.array(equity), np.array(turnover), np.array(exposure), trades, missed, len(lots), len(off), doubt + sum(lots[i].qty * p.held[span[1], i] for i in off))


def _confirmed(p: Prices, entry: str, y: int, i: int) -> bool:
    c = p.close[y, i]
    if entry == "volume":
        return bool(c > p.open[y, i] and p.volume[y, i] >= SURGE_VOLUME * p.vol20[y, i])
    return bool(c > p.high20[y, i])


# ───────────── 성적 ─────────────
def signals(t: np.ndarray, col: np.ndarray, score: np.ndarray, k: int = 2 * SLOTS) -> dict[int, list[int]]:
    ok = np.isfinite(score)
    t, col, score = t[ok], col[ok], score[ok]
    order = np.lexsort((np.random.default_rng(len(t)).random(len(t)), -score, t))      # 점수가 같으면 무작위로
    t, col = t[order], col[order]
    days, start = np.unique(t, return_index=True)
    ends = np.r_[start[1:], len(t)]
    return {int(d): col[a:min(a + k, b)].tolist() for d, a, b in zip(days, start, ends, strict=True)}


def drawdown(equity: np.ndarray) -> np.ndarray:
    return equity / np.maximum.accumulate(equity) - 1


def summary(r: Result, kospi: np.ndarray, days: np.ndarray) -> dict:
    x, won = r.returns, np.array([t[3] for t in r.trades])
    e = stats.mean(x - kospi, stats.block_of(days))
    return {"final": round(float(r.equity[-1])), "ret": num(r.equity[-1] / r.equity[0] - 1), "year": num((r.equity[-1] / r.equity[0]) ** (judge.YEAR / len(x)) - 1),
            "mdd": num(drawdown(r.equity).min()), "sharpe": num(judge.sharpe(x) * np.sqrt(judge.YEAR)), "trades": len(won), "won": num((won > 0).mean() if len(won) else None),
            "left": r.left, "unsettled": r.unsettled, "ret_zero": num((r.equity[-1] - r.doubt) / r.equity[0] - 1),
            "each": num(won.mean() if len(won) else None), "hold": num(np.mean([b - a + 1 for a, b, *_ in r.trades]) if r.trades else None),
            "exposure": num(r.exposure.mean()), "turnover": num(r.turnover.mean() * judge.YEAR), "excess": num(e.b * judge.YEAR), "p": num(e.p), "missed": r.missed,
            "why": {k: int(sum(t[4] == k for t in r.trades)) for k in sorted({t[4] for t in r.trades})}}


def compare(p: Prices, rules: MarketRules, t: np.ndarray, col: np.ndarray, score: np.ndarray, plan, before: int, tell=lambda _: None) -> tuple[list[dict], dict, dict[str, Result]]:
    """전략 여섯을 같은 예측으로 돌리고, 같은 규칙에 무작위 종목을 넣은 계좌와 견준다."""
    points = np.unique(t)
    span = (int(points[0]) + 1, min(len(p.days) - 1, int(points[-1]) + LONGEST))
    days = np.arange(span[0], span[1] + 1)
    flat = p.kospi[days] / np.r_[p.kospi_open[span[0]], p.kospi[days[:-1]]] - 1
    ranked, market = signals(t, col, score), {k: Market(p, rules, k) for k in {plan.slip, 1, 2, 3}}
    rng, luck = np.random.default_rng([plan.seed, 1]), []
    for _ in range(RANDOMS):
        luck.append(signals(t, col, rng.random(len(t))))
    out, best = [], {}
    for s in STRATEGIES:
        r = run(market[plan.slip], s, ranked, span, plan.capital, plan.step)
        other = [run(market[plan.slip], s, x, span, plan.capital, plan.step).equity[-1] / plan.capital - 1 for x in luck]
        got = summary(r, flat, days)
        got |= {"code": s.code, "name": s.name, "how": s.how, "luck": num(np.mean(other)), "beat": int(sum(got["ret"] > x for x in other)), "of": RANDOMS,
                "slip": {str(k): num(run(market[k], s, ranked, span, plan.capital, plan.step).equity[-1] / plan.capital - 1) for k in (1, 2, 3)},
                "curve": [round(float(v)) for v in r.equity[1:]]}
        out.append(got)
        best[s.code] = r
        tell(s.code)
    for r, x in zip(out, strict([r["p"] for r in out], before), strict=True):
        r["q"] = num(x)
    line = np.cumprod(1 + flat)
    return out, {"days": [str(p.days[d]) for d in days], "kospi": [round(float(v * plan.capital)) for v in line], "kospi_ret": num(line[-1] - 1),
                 "kospi_mdd": num(drawdown(np.r_[1, line]).min())}, best
