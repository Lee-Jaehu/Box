"""가짜 증권사 서버. 고장 훈련과 시험, 예시 자료에 쓴다. 한국투자증권과 같은 주소와 칸으로 답하고, 정한 순간에 끊기거나 답을 잃는다.

체결은 단순하다. 지정가가 호가에 닿으면 바로 체결하고, depth를 정한 종목만 그 수량까지 체결한다. 실제 체결을 흉내 낸 것이 아니다.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime

import httpx

from ..config import KST
from ..model.rules import FEE, MarketRules
from .broker import CANCEL, CASH, ORDER, ORDERS, QUOTE


class Clock:
    """손으로 움직이는 시계. 기다리라는 만큼 앞으로 간다."""

    def __init__(self, at: datetime):
        self.at = at

    def now(self) -> datetime:
        return self.at

    def sleep(self, seconds: float) -> None:
        self.at += timedelta(seconds=max(0.0, seconds))

    def monotonic(self) -> float:
        return self.at.timestamp()


class Killed(BaseException):
    """프로그램이 이 순간에 꺼진 것으로 친다."""


@dataclass
class _Order:
    no: str
    day: date
    at: datetime
    symbol: str
    side: str
    qty: int
    price: int
    filled: int = 0
    amount: int = 0
    canceled: int = 0
    origin: str = ""

    @property
    def left(self) -> int:
        return self.qty - self.filled - self.canceled


@dataclass
class Sim:
    clock: Clock
    cash: int = 50_000_000
    price: dict[str, tuple[int, int]] = field(default_factory=dict)      # 종목 → (매도 1호가, 매수 1호가)
    names: dict[str, str] = field(default_factory=dict)
    base: dict[str, int] = field(default_factory=dict)
    depth: dict[str, int] = field(default_factory=dict)                  # 종목 → 지금까지 체결될 수 있는 누적 수량
    faults: list[tuple[str, str]] = field(default_factory=list)          # (주소의 끝, 고장). 맞는 요청이 오면 하나씩 꺼내 쓴다
    down: Callable[[datetime], bool] = lambda at: False                  # 이 시각에 서버에 닿지 않는가
    rules: MarketRules = field(default_factory=MarketRules)
    stale: set[str] = field(default_factory=set)                         # 호가 시각이 멈춘 종목
    orders: list[_Order] = field(default_factory=list)
    held: dict[str, list[int]] = field(default_factory=dict)             # 종목 → [수량, 산 금액]
    sent: list[str] = field(default_factory=list)                        # 도착한 주문의 거래 ID
    tokens: int = 0
    skew: float = 0                                                      # 이 서버의 시계가 빠른 만큼(초)
    page: int = 15                                                       # 모의투자 주문 내역은 한 번에 15건
    torn: Callable[[datetime], bool] = lambda at: False                  # 이 시각에 이어지는 쪽을 주지 못하는가
    tore: int = 0                                                        # 그래서 끊긴 횟수
    on: list[tuple[str, str, Callable[[], object]]] = field(default_factory=list)          # (주소의 끝, "전" 또는 "뒤", 할 일). 처리 직전이나 직후에 한 번 일어나는 일
    lag: float = 0                                                       # 잔고에 체결이 늦게 나타나는 만큼(초)
    past: list[tuple[datetime, dict[str, list[int]]]] = field(default_factory=list)        # 체결된 시각과 그 직전의 보유
    later: list[tuple[datetime, httpx.Request]] = field(default_factory=list)              # 아직 처리하지 않은 주문

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def http_kw(self) -> dict:
        return {"transport": self.transport(), "sleep": self.clock.sleep, "clock": self.clock.monotonic}

    # ───────────── 요청 ─────────────
    def _handle(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.clock.sleep(0.05)
        if self.down(self.clock.now()):
            raise httpx.ConnectError("down", request=req)
        self._catch_up()
        fault = next((f for f in self.faults if path.endswith(f[0])), None)
        if fault:
            self.faults.remove(fault)
        kind = fault[1] if fault else ""
        if kind == "끊김":                           # 서버에 닿기 전에 끊긴다
            raise httpx.ConnectError("cut", request=req)
        if kind == "꺼짐 전":
            raise Killed
        if kind in ("EGW00201", "EGW00123"):
            return self._no(kind, "초당 거래건수를 초과하였습니다." if kind == "EGW00201" else "기간이 만료된 token 입니다.", 500)
        if kind == "늦은 접수":                      # 답이 없다가 30초 뒤에야 주문 내역에 나타난다
            self.later.append((self.clock.now() + timedelta(seconds=30), req))
            self.clock.sleep(10)
            raise httpx.ReadTimeout("late", request=req)
        self._happen(path, "전")
        self._match()
        res = self._route(path, req)
        self._match()
        self._happen(path, "뒤")
        res.headers["date"] = format_datetime(self._time().astimezone(UTC), usegmt=True)
        if kind == "꺼짐 뒤":
            raise Killed
        if kind == "답 없음":                        # 서버는 처리했는데 답이 오지 않는다
            self.clock.sleep(10)
            raise httpx.ReadTimeout("late", request=req)
        return res

    def _catch_up(self) -> None:
        for x in [x for x in self.later if x[0] <= self.clock.now()]:
            self.later.remove(x)
            self._route(x[1].url.path, x[1])
            self._match()

    def _happen(self, path: str, when: str) -> None:
        for x in [x for x in self.on if path.endswith(x[0]) and x[1] == when][:1]:
            self.on.remove(x)
            x[2]()

    def _time(self) -> datetime:
        return self.clock.now() + timedelta(seconds=self.skew)

    def by_hand(self, symbol: str, side: str, qty: int, price: int) -> None:
        """사람이 증권사 앱에서 낸 주문"""
        self._add(symbol, side, qty, price)
        self._match()

    def _route(self, path: str, req: httpx.Request) -> httpx.Response:
        if path == "/oauth2/tokenP":
            self.tokens += 1
            until = (self.clock.now() + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
            return httpx.Response(200, json={"access_token": f"sim-{self.tokens}", "access_token_token_expired": until})
        tr, q = req.headers.get("tr_id", ""), dict(req.url.params)
        if path == QUOTE:
            return self._quote(q["FID_INPUT_ISCD"])
        if not tr.startswith("V"):
            return self._no("OPSQ0002", "없는 서비스 코드 입니다.")
        if path == CASH:
            return self._ok(output={"nrcvb_buy_amt": str(self._free()), "nrcvb_buy_qty": "0", "ord_psbl_cash": str(self._free())})
        if path == ORDERS:
            if q["CTX_AREA_NK100"] and self.torn(self.clock.now()):
                self.tore += 1
                raise httpx.ConnectError("torn", request=req)
            return self._list(q)
        if path.endswith("/inquire-balance"):
            return self._balance()
        body = json.loads(req.content)
        self.sent.append(tr)
        return self._order(tr, body) if path == ORDER else self._cancel(body) if path == CANCEL else self._no("OPSQ0001", "없는 주소")

    @staticmethod
    def _ok(headers: dict | None = None, **body) -> httpx.Response:
        return httpx.Response(200, json={"rt_cd": "0", "msg_cd": "40000000", "msg1": "정상처리 되었습니다.", **body}, headers=headers or {})

    @staticmethod
    def _no(code: str, text: str, status: int = 200) -> httpx.Response:
        return httpx.Response(status, json={"rt_cd": "1", "msg_cd": code, "msg1": text})

    # ───────────── 조회 ─────────────
    def _quote(self, symbol: str) -> httpx.Response:
        ask, bid = self.price[symbol]
        at = self._time() - timedelta(minutes=5 if symbol in self.stale else 0)
        return self._ok(output1={"aspr_acpt_hour": f"{at.astimezone(KST):%H%M%S}", "askp1": str(ask), "bidp1": str(bid)},
                        output2={"stck_prpr": str(bid), "stck_sdpr": str(self.base.get(symbol, bid))})

    def _list(self, q: dict) -> httpx.Response:
        rows, start = [o for o in self.orders if f"{o.day:%Y%m%d}" == q["INQR_STRT_DT"]], int(q["CTX_AREA_NK100"] or 0)
        page, more = rows[start:start + self.page], len(rows) > start + self.page
        return self._ok({"tr_cont": "M" if more else "D"}, ctx_area_fk100="F" if more else "", ctx_area_nk100=str(start + self.page) if more else "", output1=[{
            "ord_dt": f"{o.day:%Y%m%d}", "ord_gno_brno": "00950", "odno": o.no, "orgn_odno": o.origin or " ", "sll_buy_dvsn_cd": "02" if o.side == "BUY" else "01", "pdno": o.symbol,
            "prdt_name": self.names.get(o.symbol, o.symbol), "ord_qty": str(o.qty), "ord_unpr": str(o.price), "ord_tmd": f"{o.at.astimezone(KST):%H%M%S}", "tot_ccld_qty": str(o.filled),
            "tot_ccld_amt": str(o.amount), "cncl_yn": "Y" if o.canceled else "N", "cncl_cfrm_qty": str(o.canceled), "rmn_qty": str(0 if o.origin else o.left), "rjct_qty": "0"} for o in page])

    def _balance(self) -> httpx.Response:
        held = next((was for at, was in self.past if at > self.clock.now() - timedelta(seconds=self.lag)), self.held)
        rows = [{"pdno": s, "prdt_name": self.names.get(s, s), "hldg_qty": str(n), "pchs_avg_pric": str(cost / n), "pchs_amt": str(cost), "prpr": str(self.price[s][1]),
                 "evlu_amt": str(n * self.price[s][1]), "evlu_pfls_amt": str(n * self.price[s][1] - cost), "thdt_buyqty": "0"} for s, (n, cost) in held.items() if n]
        stock, cost = sum(int(r["evlu_amt"]) for r in rows), sum(int(r["pchs_amt"]) for r in rows)
        return self._ok({"tr_cont": "D"}, output1=rows, output2=[{"tot_evlu_amt": str(stock + self.cash), "scts_evlu_amt": str(stock), "prvs_rcdl_excc_amt": str(self.cash),
                                                                 "pchs_amt_smtl_amt": str(cost), "thdt_buy_amt": "0", "thdt_sll_amt": "0", "thdt_tlex_amt": "0"}])

    # ───────────── 주문 ─────────────
    def _free(self) -> int:
        return self.cash - sum(int(o.left * o.price * (1 + FEE)) + 1 for o in self.orders if o.side == "BUY" and not o.origin and self._live(o))

    def _live(self, o: _Order) -> bool:
        return o.day == self.clock.now().date() and o.left > 0

    def _add(self, symbol: str, side: str, qty: int, price: int, origin: str = "") -> _Order:
        at = self._time()
        self.orders.append(_Order(f"{len(self.orders) + 1001:010}", at.date(), at, symbol, side, qty, price, origin=origin))
        return self.orders[-1]

    def _order(self, tr: str, b: dict) -> httpx.Response:
        side, symbol, qty, price = {"VTTC0012U": "BUY", "VTTC0011U": "SELL"}[tr], b["PDNO"], int(b["ORD_QTY"]), int(b["ORD_UNPR"])
        if b["ORD_DVSN"] != "00" or b["EXCG_ID_DVSN_CD"] != "KRX":
            return self._no("APBK0000", "지정가 주문이 아닙니다.")
        wait = sum(o.left for o in self.orders if o.symbol == symbol and o.side == "SELL" and not o.origin and self._live(o))
        if side == "SELL" and self.held.get(symbol, [0])[0] - wait < qty:
            return self._no("APBK0400", "주문 가능한 수량을 초과했습니다.")
        if side == "BUY" and self._free() < qty * price * (1 + FEE):
            return self._no("APBK0952", "주문가능금액을 초과했습니다.")
        o = self._add(symbol, side, qty, price)
        return self._ok(output={"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": o.no, "ORD_TMD": f"{o.at.astimezone(KST):%H%M%S}"})

    def _cancel(self, b: dict) -> httpx.Response:
        o = next((o for o in self.orders if o.no == b["ORGN_ODNO"]), None)
        if o is None or not self._live(o) or b["RVSE_CNCL_DVSN_CD"] != "02" or b["QTY_ALL_ORD_YN"] != "Y":
            return self._no("APBK0344", "정정취소할 수량이 없습니다.")
        c = self._add(o.symbol, o.side, o.left, 0, o.no)
        o.canceled = o.left
        return self._ok(output={"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": c.no, "ORD_TMD": f"{c.at.astimezone(KST):%H%M%S}"})

    def _match(self) -> None:
        for o in self.orders:
            if o.origin or not self._live(o):
                continue
            ask, bid = self.price[o.symbol]
            price = ask if o.side == "BUY" and o.price >= ask else bid if o.side == "SELL" and 0 < o.price <= bid else None
            n = min(o.left, self.depth.get(o.symbol, o.qty) - o.filled)
            if price is None or n <= 0:
                continue
            self.past.append((self.clock.now(), {s: list(h) for s, h in self.held.items()}))
            o.filled, o.amount = o.filled + n, o.amount + n * price
            have = self.held.setdefault(o.symbol, [0, 0])
            if o.side == "BUY":
                self.held[o.symbol] = [have[0] + n, have[1] + n * price]
                self.cash -= round(n * price * (1 + FEE))
            else:
                self.held[o.symbol] = [have[0] - n, round(have[1] * (have[0] - n) / have[0])]
                self.cash += round(n * price * (1 - FEE - self.rules.tax(o.day)))
