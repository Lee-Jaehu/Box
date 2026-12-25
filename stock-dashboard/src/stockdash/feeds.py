"""분석엔진이 쌓는 자료의 조회: 종목별 수급 네 가지, 추정 실적, ETF 주수, 뉴스 제목, 시장 전체 값, 장중 업종 지수와 환율."""

import json
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from .config import KST, ROOT
from .http import ApiError, Http, check_status
from .kis import INDEX_CODES, Kis, signed
from .parse import to_date, to_int, to_num, ymd

Q = "/uapi/domestic-stock/v1/quotations/"
WINDOW = timedelta(days=130)           # 기간으로 묻는 주소에 한 번에 물을 길이. 100건 한도 안에 든다


# ───────────── 1. 종목별 하루 수급 ─────────────
@dataclass(frozen=True)
class Flow:
    name: str
    path: str
    tr_id: str
    params: Callable[[str, date, date], dict]
    out: str                           # 자료가 담긴 칸
    day: str                           # 매매일 칸
    cols: dict[str, str]               # 표의 열 → 응답의 칸
    ask: str                           # 조회 조건이 가리키는 날짜 칸. 거슬러 갈 때 이 날짜를 옮긴다
    windowed: bool                     # 시작일과 종료일을 함께 묻는 주소인가

    @property
    def table_cols(self) -> tuple[str, ...]:
        return ("symbol", "trade_date", *self.cols)


FLOWS = {
    "investor": Flow(
        "투자자별 매매", "investor-trade-by-stock-daily", "FHPTJ04160001",
        lambda s, a, b: {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": s, "FID_INPUT_DATE_1": ymd(b),
                         "FID_ORG_ADJ_PRC": "", "FID_ETC_CLS_CODE": ""},
        "output2", "stck_bsop_date",
        {"volume": "acml_vol", "frgn_qty": "frgn_ntby_qty", "orgn_qty": "orgn_ntby_qty", "prsn_qty": "prsn_ntby_qty",
         "fund_qty": "fund_ntby_qty", "ivtr_qty": "ivtr_ntby_qty", "pef_qty": "pe_fund_ntby_vol",
         "scrt_qty": "scrt_ntby_qty", "insu_qty": "insu_ntby_qty", "bank_qty": "bank_ntby_qty",
         "corp_qty": "etc_corp_ntby_vol", "frgn_amt": "frgn_ntby_tr_pbmn", "orgn_amt": "orgn_ntby_tr_pbmn",
         "prsn_amt": "prsn_ntby_tr_pbmn", "fund_amt": "fund_ntby_tr_pbmn"},
        "stck_bsop_date", False),
    "short": Flow(
        "공매도", "daily-short-sale", "FHPST04830000",
        lambda s, a, b: {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": s, "FID_INPUT_DATE_1": ymd(a),
                         "FID_INPUT_DATE_2": ymd(b)},
        "output2", "stck_bsop_date",
        {"volume": "acml_vol", "short_qty": "ssts_cntg_qty", "short_amt": "ssts_tr_pbmn"},
        "stck_bsop_date", True),
    "credit": Flow(
        "신용융자", "daily-credit-balance", "FHPST04760000",
        lambda s, a, b: {"FID_COND_MRKT_DIV_CODE": "J", "FID_COND_SCR_DIV_CODE": "20476", "FID_INPUT_ISCD": s,
                         "FID_INPUT_DATE_1": ymd(b)},
        "output", "deal_date",
        {"settle_date": "stlm_date", "new_qty": "whol_loan_new_stcn", "repaid_qty": "whol_loan_rdmp_stcn",
         "left_qty": "whol_loan_rmnd_stcn", "left_amt": "whol_loan_rmnd_amt", "left_rate": "whol_loan_rmnd_rate",
         "lent_qty": "whol_stln_rmnd_stcn"},
        "stlm_date", False),
    "loan": Flow(
        "대차거래", "daily-loan-trans", "HHPST074500C0",
        lambda s, a, b: {"MRKT_DIV_CLS_CODE": "3", "MKSC_SHRN_ISCD": s, "START_DATE": ymd(a), "END_DATE": ymd(b),
                         "CTS": ""},
        "output1", "bsop_date",
        {"new_qty": "new_stcn", "repaid_qty": "rdmp_stcn", "left_qty": "rmnd_stcn", "left_amt": "rmnd_amt"},
        "bsop_date", True),
}
_READ = {"settle_date": to_date, "left_rate": to_num}


def flow(kis: Kis, kind: str, symbol: str, end: date, start: date | None = None) -> list[dict]:
    """end까지의 하루 수급. 새것부터 한 쪽만 온다. asked는 다음에 물을 날짜를 정할 때 쓴다."""
    f = FLOWS[kind]
    start = start or end - WINDOW
    body, _ = kis.call(Q + f.path, f.tr_id, f.params(symbol, start, end))
    rows = {}
    for r in body.get(f.out) or []:
        if not (day := to_date(r.get(f.day))):
            continue                   # 자료가 없는 자리는 빈 객체로 온다
        values = {c: _READ.get(c, to_int)(r[src]) for c, src in f.cols.items()}
        asked = to_date(r.get(f.ask)) or day
        # 기준일을 무시하고 늘 최근 자료를 주는 경우에 엉뚱한 날을 저장하지 않게 여기서 거른다
        if start <= asked <= end and any(v is not None for c, v in values.items() if c != "settle_date"):
            rows[day] = {"symbol": symbol, "trade_date": day, "asked": asked, **values}
    return [rows[d] for d in sorted(rows, reverse=True)]


def flow_back(kis: Kis, kind: str, symbol: str, end: date, first: date):
    """end부터 first까지 거슬러 간다. (받은 행, 거기까지 확인한 날)을 한 쪽씩 준다."""
    while end >= first:
        start = max(first, end - WINDOW) if FLOWS[kind].windowed else first - timedelta(days=5)
        rows = flow(kis, kind, symbol, end, start)
        if rows:
            end = min(r["asked"] for r in rows) - timedelta(days=1)
        elif FLOWS[kind].windowed:
            end = start - timedelta(days=1)
        else:
            end = first - timedelta(days=1)  # 그 앞에는 자료가 없다
        yield rows, max(end + timedelta(days=1), first)


# ───────────── 2. 추정 실적, ETF, 뉴스 제목 ─────────────
def estimate(kis: Kis, symbol: str) -> dict | None:
    """증권사 추정 실적. 행의 뜻이 공식 예제에 없어 해석하지 않고 받은 그대로 돌려준다. 없으면 None."""
    body, _ = kis.call(Q + "estimate-perform", "HHKST668300C0", {"SHT_CD": symbol})
    parts = {k: body.get(k) or [] for k in ("output1", "output2", "output3", "output4")}
    filled = [v for k in ("output2", "output3") for r in parts[k] for v in r.values() if str(v).strip()]
    if not any(to_num(v) for v in filled):
        return None                    # 추정하는 증권사가 없는 종목은 빈칸이나 0으로 온다
    return {"symbol": symbol, "body": json.dumps(parts, ensure_ascii=False, sort_keys=True)}


def etf(kis: Kis, symbol: str) -> dict:
    body, _ = kis.call("/uapi/etfetn/v1/quotations/inquire-price", "FHPST02400000",
                       {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol})
    r = body.get("output") or {}
    shares = to_int(r.get("etf_crcl_stcn"))
    if not shares or shares < 0:
        raise ApiError("EMPTY", f"{symbol}: ETF 유통 주수가 비었습니다")
    return {"symbol": symbol, "shares": shares, "nav": to_num(r.get("nav")),
            "net_assets": to_num(r.get("etf_ntas_ttam")), "price": to_num(r.get("stck_prpr"))}


def news(kis: Kis, at: datetime | None = None) -> list[dict]:
    """at 이전의 뉴스·공시 제목 한 쪽. 새것부터 온다. 종목을 비우면 전체가 온다."""
    when = at.astimezone(KST) if at else None
    body, _ = kis.call(Q + "news-title", "FHKST01011800", {
        "FID_NEWS_OFER_ENTP_CODE": "", "FID_COND_MRKT_CLS_CODE": "", "FID_INPUT_ISCD": "", "FID_TITL_CNTT": "",
        "FID_INPUT_DATE_1": f"00{when:%Y%m%d}" if when else "", "FID_INPUT_HOUR_1": f"0000{when:%H%M%S}" if when else "",
        "FID_RANK_SORT_CLS_CODE": "", "FID_INPUT_SRNO": ""})
    rows = []
    for r in body.get("output") or []:
        srno, title = (r.get("cntt_usiq_srno") or "").strip(), (r.get("hts_pbnt_titl_cntt") or "").strip()
        if not srno or not title:
            continue
        rows.append({"srno": srno, "title": title, "provider": (r.get("news_ofer_entp_code") or "").strip(),
                     "source": (r.get("dorg") or "").strip(),
                     "at": datetime.strptime(r["data_dt"] + r["data_tm"], "%Y%m%d%H%M%S").replace(tzinfo=KST),
                     "symbols": [s for i in range(1, 6) if (s := (r.get(f"iscd{i}") or "").strip())]})
    return sorted(rows, key=lambda r: (r["at"], r["srno"]), reverse=True)


# ───────────── 3. 시장 전체 값 ─────────────
@dataclass(frozen=True)
class Series:
    id: str
    name: str
    source: str                        # kis 또는 treasury
    code: str                          # 한투 심볼, 또는 재무부 XML의 칸 이름
    kind: str                          # 한투: N 해외지수, X 환율, I 국채, S 금선물. 재무부: 자료 이름
    trial: bool = False                # 실험 8번의 입력에 필요한가
    find: str = ""                     # 심볼이 틀렸을 때 해외지수 파일에서 찾을 말
    probe: bool = False                # 아직 받지 않고, 과거를 되받을 수 있는지만 물어본다
    place: str = ""                    # 값을 발표하는 기관과 그 화면의 주소. 아침 요약이 '확인할 곳'으로 붙인다
    page: str = ""
    unit: str = ""


def load_series(probe: bool = False) -> list[Series]:
    """매일 받는 계열. probe면 물어보기만 하는 계열까지"""
    with open(ROOT / "config" / "macro.toml", "rb") as f:
        return [x for s in tomllib.load(f)["series"] if (x := Series(**s)).probe <= probe]


def other_kinds(kis: Kis, s: Series, today: date) -> str:
    """적어 둔 구분으로 자료가 안 올 때, 다른 구분 가운데 최근 자료가 오는 것. 원자재의 구분은 공식 예제에 없다."""
    found = ""
    for kind in "NXIS".replace(s.kind, ""):
        try:
            if overseas_daily(kis, replace(s, kind=kind), today - timedelta(days=14), today):
                found += kind
        except ApiError:
            continue
    return found


def _macro(s_id: str, name: str, source: str, day: date | None, value) -> dict | None:
    """한투는 없는 값을 0으로 주지만, 재무부의 0은 진짜 0%다(2020~2022년 실질금리는 0 아래였다)."""
    value = to_num(value)
    if day is None or value is None or (value == 0 and source == "KIS"):
        return None
    return {"series": s_id, "obs_date": day, "value": value, "name": name, "source": source}


def overseas_daily(kis: Kis, s: Series, start: date, end: date) -> list[dict]:
    """환율, 해외 지수의 일별 값. 한 번에 오는 건수가 정해져 있어 끝 날짜를 옮겨 가며 받는다."""
    found: dict[date, dict] = {}
    while end >= start:
        body, _ = kis.call("/uapi/overseas-price/v1/quotations/inquire-daily-chartprice", "FHKST03030100", {
            "FID_COND_MRKT_DIV_CODE": s.kind, "FID_INPUT_ISCD": s.code, "FID_PERIOD_DIV_CODE": "D",
            "FID_INPUT_DATE_1": ymd(max(start, end - WINDOW)), "FID_INPUT_DATE_2": ymd(end)})
        rows = [_macro(s.id, s.name, "KIS", to_date(r.get("stck_bsop_date")), r.get("ovrs_nmix_prpr"))
                for r in body.get("output2") or []]
        rows = [r for r in rows if r and start <= r["obs_date"] <= end]
        if not rows:
            break
        found |= {r["obs_date"]: r for r in rows}
        end = min(r["obs_date"] for r in rows) - timedelta(days=1)
    return [found[d] for d in sorted(found)]


FUNDS = {"cust_dpmn_amt": "고객예탁금", "uncl_amt": "미수금", "crdt_loan_rmnd": "신용융자 잔고",
         "sttp_amt": "주식형 펀드", "mxtp_amt": "혼합형 펀드", "bntp_amt": "채권형 펀드", "mmf_amt": "MMF",
         "futs_tfam_amt": "선물예수금", "secu_lend_amt": "증권 담보대출"}


def market_funds(kis: Kis, start: date, end: date) -> list[dict]:
    """예탁금과 펀드 잔고. 며칠 늦게 나온다. 아직 안 나온 칸은 뺀다."""
    out = []
    while end >= start:
        body, _ = kis.call(Q + "mktfunds", "FHKST649100C0", {"FID_INPUT_DATE_1": ymd(end)})
        rows = [_macro(f"FUND_{k.upper()}", name, "KIS", to_date(r.get("bsop_date")), r.get(k))
                for r in body.get("output") or [] for k, name in FUNDS.items()]
        rows = [r for r in rows if r and r["obs_date"] <= end]
        if not rows:
            break
        out += rows
        end = min(r["obs_date"] for r in rows) - timedelta(days=1)
    return [r for r in out if r["obs_date"] >= start]


def korea_rates(kis: Kis) -> list[dict]:
    """국고채, 회사채, CD의 지금 금리. 지난 값은 주지 않는다."""
    body, _ = kis.call(Q + "comp-interest", "FHPST07020000", {
        "FID_COND_MRKT_DIV_CODE": "I", "FID_COND_SCR_DIV_CODE": "20702", "FID_DIV_CLS_CODE": "1", "FID_DIV_CLS_CODE1": ""})
    rows = [_macro(f"RATE_{r['bcdt_code'].strip()}", (r.get("hts_kor_isnm") or "").strip(), "KIS",
                   to_date(r.get("stck_bsop_date")), r.get("bond_mnrt_prpr"))
            for k in ("output1", "output2") for r in body.get(k) or [] if (r.get("bcdt_code") or "").strip()]
    return list({(r["series"], r["obs_date"]): r for r in rows if r}.values())


class Treasury:
    """미국 재무부의 일별 금리. 키가 없다. https://home.treasury.gov/treasury-daily-interest-rate-xml-feed"""

    def __init__(self, **http_kw):
        self.http = Http("https://home.treasury.gov", per_second=1, timeout=30, secrets=[], **http_kw)

    def rates(self, series: list[Series], period: str) -> list[dict]:
        """period는 2026(한 해) 또는 202612(한 달)이다."""
        out = []
        key = "field_tdr_date_value" + ("_month" if len(period) == 6 else "")
        for kind in dict.fromkeys(s.kind for s in series):
            res = self.http.request("GET", "/resource-center/data-chart-center/interest-rates/pages/xml", check_status,
                                    params={"data": kind, key: period})
            try:
                root = ET.fromstring(res.content)
            except ET.ParseError:
                raise ApiError("BAD_XML", "재무부 응답이 XML이 아닙니다") from None
            for entry in root.iter():
                if not entry.tag.endswith("}properties"):
                    continue
                v = {e.tag.split("}")[1]: e.text for e in entry}
                out += [_macro(s.id, s.name, "TREASURY", to_date(v.get("NEW_DATE")), v.get(s.code))
                        for s in series if s.kind == kind]
        return [r for r in out if r]


# ───────────── 4. 장중 값 ─────────────
def sectors(kis: Kis, market: str) -> dict[str, float]:
    """한 시장의 종합 지수와 업종 지수가 전일 종가에서 움직인 비율. 코드는 종목 파일의 업종 코드와 같은 네 자리다."""
    body, _ = kis.call(Q + "inquire-index-category-price", "FHPUP02140000", {
        "FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": INDEX_CODES[market], "FID_COND_SCR_DIV_CODE": "20214",
        "FID_MRKT_CLS_CODE": "K" if market == "KOSPI" else "Q", "FID_BLNG_CLS_CODE": "0"})
    out = {}
    for r in [{**(body.get("output1") or {}), "bstp_cls_code": INDEX_CODES[market]}, *(body.get("output2") or [])]:
        code, now = (r.get("bstp_cls_code") or "").strip(), to_num(r.get("bstp_nmix_prpr"))
        diff = signed(r.get("bstp_nmix_prdy_vrss"), r.get("prdy_vrss_sign"))
        if code and now and diff is not None and now > diff:
            out.setdefault(code.zfill(4), float(now / (now - diff) - 1))
    if INDEX_CODES[market] not in out or len(out) < 2:
        raise ApiError("EMPTY", f"{market} 업종 지수가 비었습니다")
    if odd := [c for c, v in out.items() if abs(v) > 0.31]:
        raise ApiError("ODD", f"업종 지수의 움직임이 가격 제한폭을 넘습니다: {', '.join(odd[:5])}")
    return out


def fx_now(kis: Kis, s: Series) -> float:
    """환율의 지금 값"""
    body, _ = kis.call("/uapi/overseas-price/v1/quotations/inquire-time-indexchartprice", "FHKST03030200", {
        "FID_COND_MRKT_DIV_CODE": s.kind, "FID_INPUT_ISCD": s.code, "FID_HOUR_CLS_CODE": "0", "FID_PW_DATA_INCU_YN": "N"})
    now = to_num((body.get("output1") or {}).get("ovrs_nmix_prpr"))
    if not now:
        raise ApiError("EMPTY", f"{s.name}의 지금 값이 비었습니다")
    return float(now)


def minute_bars(kis: Kis, symbol: str, day: date, close: datetime) -> dict[datetime, float]:
    """지난 거래일의 1분 봉 종가"""
    return {t: r["price"] for t, r in minute_rows(kis, symbol, day, close).items()}


def minute_rows(kis: Kis, symbol: str, day: date, close: datetime) -> dict[datetime, dict]:
    """지난 거래일의 1분 봉. 한 번에 120건까지, 마감부터 거슬러 온다. 시각은 그 1분이 시작한 때라, 값을 안 것은 1분 뒤다."""
    found: dict[datetime, dict] = {}
    at = close
    for _ in range(8):
        body, _ = kis.call(Q + "inquire-time-dailychartprice", "FHKST03010230", {
            "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol, "FID_INPUT_HOUR_1": f"{at.astimezone(KST):%H%M%S}",
            "FID_INPUT_DATE_1": ymd(day), "FID_PW_DATA_INCU_YN": "Y", "FID_FAKE_TICK_INCU_YN": ""})
        page = {}
        for r in body.get("output2") or []:
            if to_date(r.get("stck_bsop_date")) == day and (p := to_num(r.get("stck_prpr"))):
                page[datetime.strptime(r["stck_bsop_date"] + r["stck_cntg_hour"], "%Y%m%d%H%M%S").replace(tzinfo=KST)] = {
                    "price": float(p), "high": float(to_num(r.get("stck_hgpr")) or p), "low": float(to_num(r.get("stck_lwpr")) or p), "volume": to_int(r.get("cntg_vol")) or 0}
        if not (fresh := page.keys() - found.keys()):
            break
        found |= page
        at = min(fresh) - timedelta(minutes=1)
    return found
