"""하루씩 따라가는 백테스트. 판단은 실전과 같은 rules.decide()가 한다."""

from dataclasses import dataclass

import numpy as np

from ..universe import VALUE_DAYS
from .features import _roll, atr
from .panel import Panel
from .rules import FEE, VALUE_SHARE, Forecast, Holding, MarketRules, Stage, decide, entry_cap, stop_price


@dataclass
class _Lot:
    col: int
    units: float               # 수정가격으로 센 수량. 액면분할이 있어도 값이 이어진다
    cost: float                # 산 금액 + 수수료
    stop: float
    bought: int                # 산 날의 번호
    selling: list[str] | None = None


@dataclass(frozen=True)
class Result:
    returns: np.ndarray        # 하루 손익 ÷ 단계 총액
    trips: np.ndarray          # 왕복마다 비용을 뺀 수익률
    holds: np.ndarray          # 보유 거래일
    missed: dict[str, int]     # 사지 못한 까닭
    reasons: dict[str, int]    # 판 까닭
    open_at_end: int
    unsettled: int = 0         # 그 가운데 시세가 끊겼지만 상장폐지로 확인하지 못한 것. 마지막 종가로 평가해 두었을 뿐이다


def run(p: Panel, t: np.ndarray, col: np.ndarray, exp_net: np.ndarray, quiet: np.ndarray, use: tuple[int, int],
        stage: Stage, rules: MarketRules, slip_times: float = 1.0, delisted_to_zero: bool = False) -> Result:
    """t는 D−1의 번호, quiet은 사지 않기로 한 행이다. use는 매매하는 날(D)의 [시작, 끝]이고 마지막 날 종가로 평가하며 끝낸다."""
    f = p.f
    close, opens = f["close"] / f["cum"], f["open"] / f["cum"]
    width = atr(p)
    adv = _roll(np.nan_to_num(f["value"]), VALUE_DAYS, "mean", 1)
    # 확인 안 된 권리 변동은 그날 하루만 판정을 미룬다. 실전에서는 사람이 다음 날까지 확인한다
    pending = f["pending"] > 0
    order = np.argsort(t, kind="stable")
    t, col, exp_net, quiet = t[order], col[order], exp_net[order], quiet[order]
    starts = np.searchsorted(t, np.arange(len(p.days) + 1))
    names = p.symbols.tolist()
    where = {s: i for i, s in enumerate(names)}
    days = [d.date() for d in p.days]
    market = np.where(f["kosdaq"] == 1, "KOSDAQ", "KOSPI")
    gone = p.gone              # 그날까지의 자료로 정한다. 뒤에 거래가 다시 열렸는지는 보지 않는다
    lots: dict[int, _Lot] = {}
    cash, mark = 0.0, {}       # cash: 처음에 0원으로 두고 손익만 잰다
    returns, trips, holds = [], [], []
    missed: dict[str, int] = {}
    why: dict[str, int] = {}
    worth = 0.0

    def close_lot(i, price_adj, rate, day):
        nonlocal cash
        lot = lots.pop(i)
        got = lot.units * price_adj * rate
        cash += got
        trips.append(got / lot.cost - 1)
        holds.append(day - lot.bought + 1)
        for x in lot.selling:
            why[x] = why.get(x, 0) + 1

    for D in range(use[0], use[1] + 1):
        y = D - 1
        # ① D−1일 저녁의 판정
        s = slice(starts[y], starts[y + 1])
        good = np.isfinite(exp_net[s])
        forecasts = [Forecast(names[i], float(e), float(f["close"][y, i]), bool(q))
                     for i, e, q in zip(col[s][good], exp_net[s][good], quiet[s][good], strict=True)]
        waiting = {i for i, lot in lots.items() if lot.selling}
        holdings = [Holding(names[i], mark[i], lot.stop, D - lot.bought + 1, bool(pending[y, i])) for i, lot in lots.items()]
        d = decide(forecasts, holdings, stage)
        for sym, reasons in d.sells.items():
            if where[sym] not in waiting:      # 어제 못 판 종목은 다시 판정하지 않고 판다
                lots[where[sym]].selling = reasons
        room = stage.total - sum(lot.units * mark[i] for i, lot in lots.items())   # 오늘 판 돈은 내일부터 쓴다
        # ② D일 시가: 매도 먼저
        for i in [i for i, lot in lots.items() if lot.selling]:
            raw = f["open"][D, i]
            if not np.isfinite(raw) or raw <= rules.limits(f["base"][D, i], days[D], market[D, i])[0]:
                continue                       # 거래정지나 하한가면 다음 날 다시 판다
            slip = rules.slip(raw, days[D], market[D, i], slip_times)
            close_lot(i, opens[D, i], (1 - slip) * (1 - FEE - rules.tax(days[D])), D)
        # ③ 매수
        for c in d.buys:
            i = where[c.symbol]
            raw, m = f["open"][D, i], market[D, i]
            if not np.isfinite(raw):
                reason = "거래정지"
            elif abs(f["factor"][D, i] - 1) > 1e-6:
                reason = "권리락"
            elif raw >= rules.limits(f["base"][D, i], days[D], m)[1]:
                reason = "상한가"
            elif raw > entry_cap(c, days[D], m, rules):
                reason = "매수 상한보다 비쌈"
            else:
                fill = raw * (1 + rules.slip(raw, days[D], m, slip_times))
                qty = max(0, int(min(stage.per_symbol, room, adv[y, i] * VALUE_SHARE) / fill))   # 많이 올라 한도를 넘었으면 0
                reason = None if qty else "1주도 못 삼"
            if reason:
                missed[reason] = missed.get(reason, 0) + 1
                continue
            fill_adj = opens[D, i] * fill / raw
            spent = qty * fill * (1 + FEE)
            lots[i] = _Lot(i, qty * fill / fill_adj, spent, stop_price(fill_adj, width[y, i]), D)
            cash -= spent
            room -= qty * fill
        # ④ 종가로 평가
        for i in list(lots):
            if np.isfinite(close[D, i]):
                mark[i] = float(close[D, i])
            elif gone[D, i]:                   # 상장폐지로 확인한 날 0원 또는 마지막 종가로 끝낸다. 그 전에는 들고 있는 것으로 둔다
                lots[i].selling = ["상장폐지"]
                close_lot(i, 0.0 if delisted_to_zero else mark[i], 1.0, D)
        now = cash + sum(lot.units * mark[i] for i, lot in lots.items())
        returns.append((now - worth) / stage.total)
        worth = now
    return Result(np.array(returns), np.array(trips), np.array(holds), missed, why, len(lots),
                  sum(bool(f["present"][use[1], i] <= 0) for i in lots))

