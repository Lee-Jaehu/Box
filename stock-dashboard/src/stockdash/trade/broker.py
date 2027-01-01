"""한국투자증권 모의투자 서버의 주문과 조회.

실전 주문은 구조로 막는다. 주소는 모의투자 서버로 고정하고, 거래 ID는 모의투자용(V로 시작)만 적는다. 실전 주문의 거래 ID는 이 저장소 어디에도 없다.
감시 프로그램은 조회만 되는 PaperReader를 쓴다. 주문과 취소는 주문 프로그램의 PaperBroker에만 있다.
요청 칸과 거래 ID는 한국투자증권 공식 예제(open-trading-api)의 order_cash, order_rvsecncl, inquire_daily_ccld, inquire_psbl_order에서 가져왔다.
"""

import json
from dataclasses import dataclass, replace
from datetime import date, datetime, time

import httpx

from .. import account
from ..config import KIS_BASE, KST, Settings
from ..http import ApiError
from ..kis import MAX_PAGES, Kis
from ..parse import to_int, ymd

TRADING = "/uapi/domestic-stock/v1/trading/"
ORDER, CANCEL, ORDERS, CASH = (TRADING + p for p in ("order-cash", "order-rvsecncl", "inquire-daily-ccld", "inquire-psbl-order"))
QUOTE = "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn"
SIDES = {"BUY": "VTTC0012U", "SELL": "VTTC0011U"}
SHARE = 0.45                   # 모의투자 서버는 초당 2건 가까이 부르면 거절한다. 두 프로그램이 차례를 나눠 합쳐서 1.1초에 한 번만 부른다
ORDER_TIMEOUT = 10             # 초. 이때까지 답이 없으면 들어갔는지 모르는 주문이다
# 주문 접수 전에 거르는 오류: 초당 건수 초과, 토큰 오류와 만료. 나머지 EGW 오류는 어디까지 갔는지 알 수 없다
BEFORE = ("EGW00201", "EGW00121", "EGW00122", "EGW00123")


class Refused(ApiError):
    """증권사가 받지 않은 것이 확실하다."""


class Unclear(ApiError):
    """들어갔는지 알 수 없다. 다시 보내지 않고 주문 내역을 조회해 확인한다."""


@dataclass(frozen=True)
class Ask:
    """호가 맨 앞 값"""
    ask: int
    bid: int
    at: datetime | None        # 호가가 마지막으로 바뀐 시각
    base: int | None           # 오늘의 기준가. 하한가를 여기서 구한다


@dataclass(frozen=True)
class Row:
    """증권사가 아는 주문 하나"""
    no: str
    origin: str | None         # 취소 주문이면 원래 주문번호
    symbol: str
    side: str
    qty: int
    price: int
    at: datetime | None
    filled: int
    amount: int
    canceled: int
    rejected: int
    open: int                  # 증권사가 적은 남은 수량. 이것만으로는 체결인지 취소인지 알 수 없다
    org: str = ""              # 취소할 때 쓰는 주문 조직번호. 응답을 못 받은 주문은 여기서 얻는다

    @property
    def left(self) -> int:
        return self.qty - self.filled - self.canceled - self.rejected


def plain(no: str | None) -> str | None:
    """앞의 0을 뗀 주문번호. 주소마다 자릿수가 달라 견줄 때만 쓴다."""
    return (no or "").strip().lstrip("0") or None


def _check(res: httpx.Response) -> None:
    try:
        body = res.json()
    except json.JSONDecodeError:
        raise Unclear(f"HTTP{res.status_code}", "JSON이 아닌 응답") from None
    if body.get("rt_cd") == "0":
        return
    code, text = str(body.get("msg_cd") or ""), str(body.get("msg1") or "").strip()
    if not body.get("rt_cd") or not code or code.startswith("EGW") and code not in BEFORE:
        raise Unclear(code or f"HTTP{res.status_code}", text)
    raise Refused(code, text)


def _clock(day: date, text: str | None) -> datetime | None:
    t = (text or "").strip()
    return datetime.combine(day, time(int(t[:2]), int(t[2:4]), int(t[4:6])), KST) if len(t) >= 6 and t[:6].isdigit() and t[:2] < "24" else None


def _row(r: dict, day: date) -> Row:
    def n(key: str) -> int:
        if (v := to_int(r.get(key))) is None:
            raise ApiError("ORDER_FORMAT", f"주문 내역에 {key} 값이 없습니다")
        return v

    qty, filled, rejected = n("ord_qty"), n("tot_ccld_qty"), to_int(r.get("rjct_qty")) or 0
    # 취소 확인 수량의 이름이 공식 예제(cnc_cfrm_qty)와 다르게 온다는 기록이 있어 둘 다 본다.
    # 이름이 또 다르면 취소 여부가 Y이고 남은 수량이 0일 때만 취소로 친다
    canceled = next((v for k in ("cnc_cfrm_qty", "cncl_cfrm_qty") if (v := to_int(r.get(k)))), 0)
    if not canceled and str(r.get("cncl_yn", "")).strip().upper() == "Y" and n("rmn_qty") == 0:
        canceled = qty - filled - rejected
    side = {"01": "SELL", "02": "BUY"}.get(str(r.get("sll_buy_dvsn_cd", "")).strip())
    if side is None:
        raise ApiError("ORDER_FORMAT", "주문 내역의 매수·매도 구분을 읽지 못했습니다")
    return Row(str(r["odno"]).strip(), plain(r.get("orgn_odno")), str(r["pdno"]).strip(), side, qty, n("ord_unpr"), _clock(day, r.get("ord_tmd")),
               filled, n("tot_ccld_amt"), canceled, rejected, n("rmn_qty"), str(r.get("ord_gno_brno") or "").strip())


class PaperReader(Kis):
    """주문 내역과 잔고만 읽는다. 토큰도 받지 않고 주문 프로그램이 받아 둔 파일을 읽는다. 둘이 따로 받다가 앞의 토큰이 막히는 일을 피한다."""
    TRADE = (ORDERS,)          # 조회 전용인 Kis에 더 허용하는 조회 주소

    def __init__(self, settings: Settings, **kw):
        s = settings.for_paper()
        super().__init__(s, share=SHARE, **{"attempts": 2, "turns": s.state_dir / "kis_turn_paper", "wall": kw.get("now", lambda: datetime.now(KST)), **kw})     # 응답마다 증권사와 이 기계의 시계를 견준다
        self._account = s.need("kis_account").replace("-", "")
        if str(self.http.base) != KIS_BASE["demo"]:
            raise ApiError("FORBIDDEN", "모의투자 서버가 아닙니다")

    @property
    def _who(self) -> dict:
        return {"CANO": self._account[:8], "ACNT_PRDT_CD": self._account[8:]}

    @property
    def skews(self) -> list[float]:
        """증권사 시계 − 이 시계(초). 마지막 두 번"""
        return list(self.http.skews)

    def token(self, renew: bool = False) -> str:
        if renew:
            raise ApiError("NEW_TOKEN", "증권사가 토큰을 받지 않음")
        if self._token_file.is_file():
            saved = json.loads(self._token_file.read_text())
            if datetime.fromisoformat(saved["expires_at"]) > self._now():
                return saved["token"]
        raise ApiError("TOKEN", "접속 토큰이 아직 없음")

    def orders(self, day: date) -> list[Row]:
        """그날의 주문 전부. 모의투자는 한 번에 15건이라 끝까지 이어 읽는다. 끝을 보지 못하면 실패로 친다."""
        rows, last, fk, nk, cont = [], None, "", "", ""
        for _ in range(MAX_PAGES):
            body, more = self.call(ORDERS, "VTTC0081R", {
                **self._who, "INQR_STRT_DT": ymd(day), "INQR_END_DT": ymd(day), "SLL_BUY_DVSN_CD": "00", "PDNO": "", "CCLD_DVSN": "00",
                "INQR_DVSN": "01", "INQR_DVSN_3": "00", "ORD_GNO_BRNO": "", "ODNO": "", "INQR_DVSN_1": "", "EXCG_ID_DVSN_CD": "KRX",
                "CTX_AREA_FK100": fk, "CTX_AREA_NK100": nk}, cont)
            page = body.get("output1") or []
            if page and page == last:
                raise ApiError("PAGING", "주문 내역 연속조회가 같은 쪽을 되풀이합니다")
            rows, last = rows + page, page
            if more not in ("M", "F"):
                found = [_row(r, day) for r in rows if str(r.get("odno") or "").strip()]
                gone = {r.origin for r in found if r.origin}
                # 취소 수량이 비어 있어도, 이 주문을 취소한 주문이 있고 남은 수량이 0이면 취소된 것이다
                return [replace(r, canceled=r.canceled + r.left) if r.left > 0 and r.open == 0 and plain(r.no) in gone else r for r in found]
            fk, nk, cont = body.get("ctx_area_fk100", ""), body.get("ctx_area_nk100", ""), "N"
        raise ApiError("PAGING", f"주문 내역이 {MAX_PAGES}쪽을 넘습니다")

    def holdings(self) -> dict:
        """{종목 목록, 현금}"""
        a = account.parse(self.balance())
        return {"rows": a["holdings"], "cash": a["cash"]}


class PaperBroker(PaperReader):
    TRADE = (ORDERS, CASH)
    token = Kis.token

    def ask(self, symbol: str) -> Ask:
        body, _ = self.call(QUOTE, "FHKST01010200", {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol})
        r = body.get("output1") or {}
        ask, bid = to_int(r.get("askp1")), to_int(r.get("bidp1"))
        if ask is None or bid is None:
            raise ApiError("QUOTE_FORMAT", "호가 응답에 값이 없습니다")
        return Ask(ask, bid, _clock(self._now().date(), r.get("aspr_acpt_hour")), to_int((body.get("output2") or {}).get("stck_sdpr")))

    def cash(self, symbol: str, price: int) -> int:
        """미수 없이 살 수 있는 금액"""
        body, _ = self.call(CASH, "VTTC8908R", {**self._who, "PDNO": symbol, "ORD_UNPR": str(price), "ORD_DVSN": "00",
                                                "CMA_EVLU_AMT_ICLD_YN": "N", "OVRS_ICLD_YN": "N"})
        if (v := to_int((body.get("output") or {}).get("nrcvb_buy_amt"))) is None:
            raise ApiError("CASH_FORMAT", "매수 가능 금액 응답에 값이 없습니다")
        return v

    # ───────────── 주문 ─────────────
    def ready(self) -> None:
        """토큰과 부를 차례를 미리 받아 둔다. DB가 마지막으로 확인한 뒤 전송까지의 틈을 줄인다."""
        self.token()
        self.http.take_turn()

    def _send(self, path: str, tr_id: str, body: dict) -> dict:
        """딱 한 번 보낸다. 어떤 오류에도 다시 보내지 않는다."""
        if not tr_id.startswith("VTTC"):
            raise ApiError("FORBIDDEN", "모의투자 주문이 아닙니다")
        try:
            token = self.token()
        except ApiError as e:
            raise Refused(e.code, "접속 토큰이 없어 보내지 않음") from None
        headers = {"authorization": f"Bearer {token}", "appkey": self._key, "appsecret": self._secret, "tr_id": tr_id, "custtype": "P",
                   "content-type": "application/json; charset=utf-8"}
        try:
            res = self.http.request("POST", path, _check, attempts=1, timeout=ORDER_TIMEOUT, json={**self._who, **body}, headers=headers)
        except (Refused, Unclear):
            raise
        except ApiError as e:                                        # 끊김과 시간 초과
            raise Unclear(e.code, str(e).split("] ", 1)[-1]) from None
        return res.json().get("output") or {}

    def order(self, side: str, symbol: str, qty: int, price: int) -> tuple[str, str]:
        """지정가 주문. (주문 조직번호, 주문번호)를 돌려준다."""
        out = self._send(ORDER, SIDES[side], {"PDNO": symbol, "ORD_DVSN": "00", "ORD_QTY": str(qty), "ORD_UNPR": str(price),
                                              "EXCG_ID_DVSN_CD": "KRX", "SLL_TYPE": "", "CNDT_PRIC": ""})
        if not (no := str(out.get("ODNO") or "").strip()):
            raise Unclear("NO_NUMBER", "주문번호가 없는 응답")
        return str(out.get("KRX_FWDG_ORD_ORGNO") or "").strip(), no

    def cancel(self, org: str, no: str) -> None:
        """남은 수량을 모두 취소한다. 취소는 두 번 보내도 수량이 늘지 않는다."""
        self._send(CANCEL, "VTTC0013U", {"KRX_FWDG_ORD_ORGNO": org, "ORGN_ODNO": no, "ORD_DVSN": "00", "RVSE_CNCL_DVSN_CD": "02", "ORD_QTY": "0",
                                         "ORD_UNPR": "0", "QTY_ALL_ORD_YN": "Y", "EXCG_ID_DVSN_CD": "KRX"})
