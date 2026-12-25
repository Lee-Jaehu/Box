"""한국투자증권 조회. 이 파일에는 주문 기능이 없고, 조회 주소가 아니면 부르지 않는다."""

import io
import json
import os
import zipfile
from datetime import date, datetime, timedelta

import httpx

from .config import KIS_BASE, KST, Settings
from .http import ApiError, Http, check_status
from .parse import to_date, to_int, to_num, ymd

READ_ONLY = ("/uapi/domestic-stock/v1/quotations/", "/uapi/domestic-stock/v1/ksdinfo/",
             "/uapi/overseas-price/v1/quotations/", "/uapi/etfetn/v1/quotations/")
# trading/ 아래에는 주문도 있다. 잔고 조회 주소 두 개만 글자 그대로 허용한다
BALANCE = "/uapi/domestic-stock/v1/trading/inquire-balance"
US_BALANCE = "/uapi/overseas-stock/v1/trading/inquire-present-balance"
US_MARKETS = ("NAS", "NYS", "AMS")         # 나스닥, 뉴욕, 아멕스
INDEX_CODES = {"KOSPI": "0001", "KOSDAQ": "1001"}
MASTER_URL = "https://new.real.download.dws.co.kr/common/master/{}_code.mst.zip"
MAX_PAGES = 50

# 종류: (주소, 거래 ID, 추가 조건)
SCHEDULES = {
    "RIGHTS": ("paidin-capin", "HHKDB669100C0", {"GB1": "2"}),
    "BONUS": ("bonus-issue", "HHKDB669101C0", {}),
    "STOCK_DIV": ("dividend", "HHKDB669102C0", {"GB1": "0", "HIGH_GB": ""}),
    "MERGER": ("merger-split", "HHKDB669104C0", {}),
    "SPLIT": ("rev-split", "HHKDB669105C0", {"MARKET_GB": "0"}),
    "CAP_REDUCTION": ("cap-dcrs", "HHKDB669106C0", {}),
}


def _check(res: httpx.Response) -> None:
    # 한투는 업무 오류도 HTTP 500과 함께 JSON으로 준다. 오류 코드를 먼저 읽는다
    try:
        body = res.json()
    except json.JSONDecodeError:
        check_status(res)
        raise ApiError("BAD_JSON", "JSON이 아닌 응답이 왔습니다") from None
    if body.get("rt_cd") == "0":
        return
    code = str(body.get("msg_cd") or body.get("error_code") or f"HTTP{res.status_code}")
    text = str(body.get("msg1") or body.get("error_description") or "")
    raise ApiError(code, text.strip(), retry=code == "EGW00201" or code.startswith("HTTP5"))  # 초당 건수 초과


def _check_token(res: httpx.Response) -> None:
    body = res.json() if res.text.lstrip().startswith("{") else {}
    if "access_token" not in body:
        raise ApiError(str(body.get("error_code", f"HTTP{res.status_code}")), str(body.get("error_description", "")))


def signed(diff: str, sign: str):
    """전일 대비. 부호 코드가 4·5면 하락, 1·2면 상승이다. 값의 부호와 상관없이 코드로 맞춘다."""
    n = to_num(diff)
    if n is None:
        return None
    return {"1": abs(n), "2": abs(n), "3": n * 0, "4": -abs(n), "5": -abs(n)}.get(str(sign).strip(), n)


class Kis:
    TRADE: tuple[str, ...] = ()            # trading/ 아래에서 더 허용하는 조회 주소. 모의투자 주문(trade/broker.py)만 쓴다

    def __init__(self, settings: Settings, *, now=lambda: datetime.now(KST), share: float = 1, **http_kw):
        """share: 초당 호출 한도에서 이 프로그램이 쓰는 몫. 한도는 앱키마다 하나라 장중에 함께 도는 것끼리 나눈다."""
        self._s, self._now, self._http_kw = settings, now, http_kw
        self._key, self._secret = settings.need("kis_app_key"), settings.need("kis_app_secret")
        self._token_file = settings.state_dir / f"kis_token_{settings.token_name or settings.kis_env}.json"
        self.http = Http(KIS_BASE[settings.kis_env], per_second=share * (10 if settings.kis_env == "real" else 2),
                         timeout=5, secrets=settings.secrets, **http_kw)

    # ───────────── 토큰 ─────────────
    def token(self, renew: bool = False) -> str:
        """토큰은 1분에 한 번만 발급되고 발급마다 문자가 가므로 파일에 두고 함께 쓴다."""
        if not renew and self._token_file.is_file():
            saved = json.loads(self._token_file.read_text())
            if datetime.fromisoformat(saved["expires_at"]) - self._now() > timedelta(hours=1):
                return saved["token"]
        body = self.http.request("POST", "/oauth2/tokenP", _check_token, json={
            "grant_type": "client_credentials", "appkey": self._key, "appsecret": self._secret}).json()
        expires = datetime.strptime(body["access_token_token_expired"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
        self._token_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._token_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"token": body["access_token"], "expires_at": expires.isoformat()}, f)
        tmp.replace(self._token_file)
        return body["access_token"]

    # ───────────── 공통 호출 ─────────────
    def call(self, path: str, tr_id: str, params: dict, tr_cont: str = "") -> tuple[dict, str]:
        if not path.startswith(READ_ONLY) and path not in (BALANCE, US_BALANCE, *self.TRADE):
            raise ApiError("FORBIDDEN", f"조회 주소가 아닙니다: {path}")
        for renewed in (False, True):
            headers = {"authorization": f"Bearer {self.token(renew=renewed)}", "appkey": self._key,
                       "appsecret": self._secret, "tr_id": tr_id, "tr_cont": tr_cont, "custtype": "P",
                       "content-type": "application/json; charset=utf-8"}
            try:
                res = self.http.request("GET", path, _check, params=params, headers=headers)
                return res.json(), res.headers.get("tr_cont", "").strip()
            except ApiError as e:
                if e.code not in ("EGW00121", "EGW00123") or renewed:  # 토큰이 틀리거나 만료됨
                    raise
        raise AssertionError("도달하지 않는다")

    # ───────────── 시세 ─────────────
    def daily_bars(self, symbol: str, start: date, end: date) -> list[dict]:
        """원주가 일봉. 한 번에 100건까지 온다."""
        body, _ = self.call("/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice", "FHKST03010100", {
            "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol, "FID_INPUT_DATE_1": ymd(start),
            "FID_INPUT_DATE_2": ymd(end), "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "1"})
        rows = []
        for r in body.get("output2") or []:
            if not (day := to_date(r.get("stck_bsop_date"))):
                continue  # 자료가 없는 자리는 빈 객체로 온다
            rows.append({
                "source": "KIS", "trade_date": day, "symbol": symbol, "name": None, "market": None,
                "open": to_num(r["stck_oprc"]), "high": to_num(r["stck_hgpr"]), "low": to_num(r["stck_lwpr"]),
                "close": to_num(r["stck_clpr"]), "diff": signed(r["prdy_vrss"], r["prdy_vrss_sign"]),
                "volume": to_int(r["acml_vol"]), "value": to_int(r["acml_tr_pbmn"]), "shares": None,
                "ex_code": r.get("flng_cls_code") or None,
            })
        return rows

    def index_bars(self, market: str, start: date, end: date) -> list[dict]:
        """지수 일봉. market은 KOSPI, KOSDAQ 또는 업종 코드. 한 번에 오는 건수가 정해져 있어 끝 날짜를 앞으로 옮겨 가며 받는다."""
        found: dict[date, dict] = {}
        while end >= start:
            body, _ = self.call("/uapi/domestic-stock/v1/quotations/inquire-daily-indexchartprice", "FHKUP03500100", {
                "FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": INDEX_CODES.get(market, market),
                "FID_INPUT_DATE_1": ymd(max(start, end - timedelta(days=130))), "FID_INPUT_DATE_2": ymd(end),
                "FID_PERIOD_DIV_CODE": "D"})
            days = [(d, r) for r in body.get("output2") or [] if (d := to_date(r.get("stck_bsop_date")))]
            days = [(d, r) for d, r in days if start <= d <= end]
            if not days:
                break
            for d, r in days:
                found[d] = {"source": "KIS", "trade_date": d, "index_code": market,
                            "open": to_num(r["bstp_nmix_oprc"]), "close": to_num(r["bstp_nmix_prpr"])}
            end = min(d for d, _ in days) - timedelta(days=1)
        return [found[d] for d in sorted(found)]

    def holidays(self, base: date) -> dict[date, bool]:
        """기준일부터의 개장 여부. 원장과 이어진 서비스라 하루 한 번만 부르라고 안내한다."""
        found, fk, nk, cont = {}, "", "", ""
        for _ in range(4):
            body, more = self.call("/uapi/domestic-stock/v1/quotations/chk-holiday", "CTCA0903R",
                                   {"BASS_DT": ymd(base), "CTX_AREA_FK": fk, "CTX_AREA_NK": nk}, cont)
            out = body.get("output") or []
            for r in [out] if isinstance(out, dict) else out:
                found[to_date(r["bass_dt"])] = r["opnd_yn"] == "Y"
            if more not in ("M", "F"):
                break
            fk, nk, cont = body.get("ctx_area_fk", ""), body.get("ctx_area_nk", ""), "N"
        return found

    def schedules(self, kind: str, start: date, end: date) -> list[dict]:
        """예탁원 권리 일정 원본. ex_date 계산은 actions.py에서 한다."""
        path, tr_id, extra = SCHEDULES[kind]
        rows, cont, last = [], "", None
        for _ in range(MAX_PAGES):
            body, more = self.call(f"/uapi/domestic-stock/v1/ksdinfo/{path}", tr_id, {
                "CTS": "", "F_DT": ymd(start), "T_DT": ymd(end), "SHT_CD": "", **extra}, cont)
            page = body.get("output1") or []
            if page and page == last:
                raise ApiError("PAGING", f"{kind} 연속조회가 같은 쪽을 되풀이합니다")
            rows, last = rows + page, page
            if more not in ("M", "F"):
                return [r for r in rows if (r.get("sht_cd") or "").strip()]
            cont = "N"
        raise ApiError("PAGING", f"{kind} 일정이 {MAX_PAGES}쪽을 넘습니다. 기간을 줄이세요")

    # ───────────── 잔고와 현재가 ─────────────
    def balance(self) -> dict:
        """계좌 잔고 원본. 연속조회 키에는 계좌번호가 들어 있으므로 돌려주지 않는다."""
        account = self._s.need("kis_account").replace("-", "")
        tr_id = "TTTC8434R" if self._s.kis_env == "real" else "VTTC8434R"
        rows, last, fk, nk, cont = [], None, "", "", ""
        for page_no in range(1, MAX_PAGES + 1):
            body, more = self.call(BALANCE, tr_id, {
                "CANO": account[:8], "ACNT_PRDT_CD": account[8:], "AFHR_FLPR_YN": "N", "OFL_YN": "",
                "INQR_DVSN": "02", "UNPR_DVSN": "01", "FUND_STTL_ICLD_YN": "N", "FNCG_AMT_AUTO_RDPT_YN": "N",
                "PRCS_DVSN": "00", "CTX_AREA_FK100": fk, "CTX_AREA_NK100": nk}, cont)
            page = body.get("output1") or []
            if page and page == last:
                raise ApiError("PAGING", "잔고 연속조회가 같은 쪽을 되풀이합니다")
            rows, last = rows + page, page
            if more not in ("M", "F"):
                summary = body.get("output2") or []
                summary = summary[0] if isinstance(summary, list) and summary else summary
                if not summary:
                    raise ApiError("EMPTY", "잔고 합계가 비었습니다")
                return {"holdings": rows, "summary": summary, "pages": page_no}
            fk, nk, cont = body.get("ctx_area_fk100", ""), body.get("ctx_area_nk100", ""), "N"
        raise ApiError("PAGING", f"잔고가 {MAX_PAGES}쪽을 넘습니다")

    def us_balance(self, kind: str) -> list[dict]:
        """미국 주식 잔고 원본. kind는 01 일반 해외주식, 02 미니스탁이다.

        해외주식 잔고(TTTS3012R)로는 미니스탁이 나오지 않아 체결기준현재잔고를 쓴다. 금액은 달러(02)로 받는다.
        """
        account = self._s.need("kis_account").replace("-", "")
        rows, last, cont = [], None, ""
        for _ in range(MAX_PAGES):
            body, more = self.call(US_BALANCE, "CTRP6504R", {
                "CANO": account[:8], "ACNT_PRDT_CD": account[8:], "WCRC_FRCR_DVSN_CD": "02", "NATN_CD": "840",
                "TR_MKET_CD": "00", "INQR_DVSN_CD": kind}, cont)
            page = body.get("output1") or []
            if page and page == last:
                raise ApiError("PAGING", "미국 주식 잔고 연속조회가 같은 쪽을 되풀이합니다")
            rows, last = rows + page, page
            if more not in ("M", "F"):
                return rows
            cont = "N"
        raise ApiError("PAGING", f"미국 주식 잔고가 {MAX_PAGES}쪽을 넘습니다")

    def us_bars(self, symbol: str, known: str | None = None, count: int = 310) -> tuple[str, list[dict]]:
        """미국 주식의 수정주가 일봉과 그 종목이 있는 거래소. 1년 차트와 60일 평균에 310일이 든다.

        잔고에는 이 주소가 쓰는 거래소 코드가 없다. 차례로 물어 찾고, 다음부터는 known으로 먼저 묻는다.
        """
        error = ApiError("EMPTY", "나스닥, 뉴욕, 아멕스에서 일봉을 찾지 못했습니다")
        for market in dict.fromkeys(m for m in (known, *US_MARKETS) if m):
            try:
                if rows := self._us_bars(symbol, market, count):
                    return market, rows
            except ApiError as e:
                if e.retry:
                    raise
                error = e
        raise error

    def _us_bars(self, symbol: str, market: str, count: int) -> list[dict]:
        found: dict[date, dict] = {}
        base = ""                              # 빈칸이면 오늘부터 거슬러 온다
        while len(found) < count:
            body, _ = self.call("/uapi/overseas-price/v1/quotations/dailyprice", "HHDFS76240000", {
                "AUTH": "", "EXCD": market, "SYMB": symbol, "GUBN": "0", "BYMD": base, "MODP": "1"})
            page = {d: r for r in body.get("output2") or [] if (d := to_date(r.get("xymd"))) and to_num(r.get("clos"))}
            fresh = {d: r for d, r in page.items() if d not in found}
            # 겹치는 날의 종가가 다르면 두 쪽의 수정 기준이 다른 것이다. 이어 붙이면 없던 급등락이 생긴다
            if not fresh or any(to_num(found[d]["clos"]) != to_num(page[d]["clos"]) for d in page.keys() & found.keys()):
                break
            found |= fresh
            base = ymd(min(found))
        return [{"trade_date": d, "open": to_num(r.get("open")), "high": to_num(r.get("high")), "low": to_num(r.get("low")),
                 "close": to_num(r["clos"]), "volume": to_int(r.get("tvol")) or 0} for d, r in sorted(found.items())]

    def quotes(self, symbols: list[str]) -> list[dict]:
        """여러 종목의 현재가. 한 번에 30종목까지 묻는다."""
        rows = []
        for i in range(0, len(symbols), 30):
            params = {}
            for n, s in enumerate(symbols[i:i + 30], 1):
                params |= {f"FID_COND_MRKT_DIV_CODE_{n}": "J", f"FID_INPUT_ISCD_{n}": s}
            body, _ = self.call("/uapi/domestic-stock/v1/quotations/intstock-multprice", "FHKST11300006", params)
            for r in body.get("output") or []:
                price = to_num(r.get("inter2_prpr"))
                base = to_num(r.get("inter2_sdpr")) or to_num(r.get("inter2_prdy_clpr"))
                if not (r.get("inter_shrn_iscd") or "").strip() or not price or not base:
                    continue  # 없는 종목의 자리는 0이나 빈칸으로 온다
                rows.append({"symbol": r["inter_shrn_iscd"].strip(), "price": price, "base": base,
                             "open": to_num(r.get("inter2_oprc")), "high": to_num(r.get("inter2_hgpr")),
                             "low": to_num(r.get("inter2_lwpr")), "volume": to_int(r.get("acml_vol")) or 0,
                             "value": to_int(r.get("acml_tr_pbmn"))})
        return rows

    # ───────────── 종목 파일 ─────────────
    def master(self, market: str) -> list[dict]:
        """전 종목의 종류와 거래 제한. 키 없이 받는 공개 파일이다."""
        http = Http(per_second=1, timeout=30, secrets=self._s.secrets, **self._http_kw)
        res = http.request("GET", MASTER_URL.format(market.lower()), check_status)
        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            raw = z.read(f"{market.lower()}_code.mst")
        return parse_master(raw, market)


def foreign_symbols(settings: Settings, **http_kw) -> list[tuple[str, str, str]]:
    """해외지수 종목 파일의 (구분, 심볼, 이름). 심볼이 틀렸을 때 맞는 것을 찾는 데만 쓴다."""
    http = Http(per_second=1, timeout=30, secrets=settings.secrets, **http_kw)
    res = http.request("GET", MASTER_URL.format("frgn"), check_status)
    with zipfile.ZipFile(io.BytesIO(res.content)) as z:
        raw = z.read("frgn_code.mst")

    def text(b: bytes) -> str:
        return b.decode("cp949", "replace").strip()

    # 구분 1 + 심볼 10 + 영문명 39 + 한글명 40 (stocks_info의 '해외주식지수정보.h')
    return [(text(b[:1]), text(b[1:11]), f"{text(b[50:90])} {text(b[11:50])}".strip()) for b in raw.splitlines() if b.strip()]


# 종목 파일은 '단축코드 9 + 표준코드 12 + 이름' 뒤에 고정 길이 칸이 붙는다.
# 뒷부분은 한 글자가 1바이트라 바이트로 자른다. 값은 (시작, 길이)이고
# 한투 저장소 stocks_info의 '종목마스터정보(코스피/코스닥).h' 칸 길이를 더해 구했다.
_TAIL = {
    "KOSPI": (227, {"group": (0, 2), "big": (3, 4), "mid": (7, 4), "spac": (29, 1), "overheat": (32, 1), "halted": (60, 1), "delisting": (61, 1),
                    "managed": (62, 1), "warn": (63, 2), "listed": (105, 8), "preferred": (158, 1)}),
    "KOSDAQ": (221, {"group": (0, 2), "big": (3, 4), "mid": (7, 4), "spac": (24, 1), "overheat": (27, 1), "halted": (55, 1), "delisting": (56, 1),
                     "managed": (57, 1), "warn": (58, 2), "listed": (100, 8), "preferred": (153, 1)}),
}


def parse_master(raw: bytes, market: str) -> list[dict]:
    size, spec = _TAIL[market]
    rows = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        head, tail = line[:-size], line[-size:]
        v = {k: tail[a:a + n].decode("cp949", "replace").strip() for k, (a, n) in spec.items()}
        row = {
            "symbol": head[:9].decode("ascii").strip(), "isin": head[9:21].decode("ascii").strip(),
            "name": head[21:].decode("cp949").strip(), "market": market, "group_code": v["group"],
            "is_spac": v["spac"] == "Y", "is_preferred": v["preferred"] not in ("0", ""),
            "is_halted": v["halted"] == "Y", "is_delisting": v["delisting"] == "Y", "is_managed": v["managed"] == "Y",
            "warn_code": v["warn"], "overheat_code": v["overheat"], "listed_on": to_date(v["listed"]),
            "sector": next((c for c in (v["mid"], v["big"]) if c.isdigit() and c != "0000"), None),   # 업종. 중분류가 없으면 대분류
        }
        # 칸이 한 자리만 밀려도 잘못된 종목을 사게 된다. 형식이 다르면 파일 전체를 버린다
        flags_ok = all(v[k] in ("Y", "N") for k in ("halted", "delisting", "managed"))
        stock_ok = flags_ok and row["listed_on"] and v["warn"].isdigit() and v["preferred"].isdigit()
        if len(v["group"]) != 2 or not v["group"].isalpha() or (v["group"] == "ST" and not stock_ok):
            raise ApiError("MASTER_FORMAT", f"{market} 종목 파일의 형식이 달라졌습니다: {row['symbol']}")
        rows.append(row)
    return rows
