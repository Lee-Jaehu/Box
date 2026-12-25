"""무엇을 무엇에 대고 시험하는지. 이름과 뜻만 있고 계산은 하지 않는다."""

import csv
import tomllib
from dataclasses import dataclass
from datetime import date

from ..config import ROOT
from ..model.features import HOW, LABELS, MARKET, NAMES

KOSPI = "코스피"
STOCKS = "전체 종목"
SENS_H, PRED_H, EVENT_H = (0, 5, 20), (1, 5, 20, 60), (0, 5, 20)
KINDS = {"SENS": "시장 요인", "PRED": "종목 정보", "PAIR": "종목 정보 결합", "EVENT": "공시"}
CHANNELS = ("수익성", "성장성", "위험", "기대", "자금")


@dataclass(frozen=True)
class Driver:
    """시장 전체 값 하나. 하루 변화를 한국 거래일에 맞춘다."""
    id: str
    name: str
    series: tuple[str, ...]    # macro_raw의 계열. 앞의 것이 없으면 다음 것
    diff: bool = False         # 금리는 %p 차이, 나머지는 로그 변화율
    before: bool = True        # 뉴욕·런던 값은 다음 날 아침에 안다. 한국 거래일 t에는 t보다 앞선 날짜의 값만 쓴다
    late: int = 0              # 며칠 늦게 발표되는 값. '뒤따르는 움직임'을 시험할 때 그만큼 늦춘다
    step: float = 0.05         # 화면에서 처음 물어보는 크기
    bucket: str = ""           # 서로 닮은 값. '다른 요소를 빼고 보기'에서 같은 묶음끼리는 빼지 않는다


DRIVERS = [
    Driver("SPX", "S&P500", ("SPX",), step=0.02, bucket="미국 주식"),
    Driver("NASDAQ", "나스닥", ("NASDAQ",), step=0.02, bucket="미국 주식"),
    Driver("SOX", "미국 반도체 지수", ("SOX",), step=0.03, bucket="미국 주식"),
    Driver("VIX", "미국 변동성지수", ("VIX",), step=0.10, bucket="미국 주식"),
    Driver("USDKRW", "원·달러 환율", ("USDKRW",), before=False, step=0.01, bucket="환율"),
    Driver("USDJPY", "엔·달러 환율", ("USDJPY",), before=False, step=0.01, bucket="환율"),
    Driver("US2Y", "미국 2년 금리", ("US2Y",), diff=True, step=0.10, bucket="금리"),
    Driver("US10Y", "미국 10년 금리", ("US10Y",), diff=True, step=0.10, bucket="금리"),
    Driver("US10Y_REAL", "미국 10년 실질금리", ("US10Y_REAL",), diff=True, step=0.10, bucket="금리"),
    Driver("KTB3Y", "국고채 3년 금리", ("RATE_Y0101", "KTB3Y"), diff=True, before=False, step=0.10, bucket="금리"),
    Driver("KTB10Y", "국고채 10년 금리", ("RATE_Y0106", "KTB10Y"), diff=True, before=False, step=0.10, bucket="금리"),
    Driver("WTI", "WTI 원유", ("WTI",), step=0.05, bucket="원자재"),
    Driver("COPPER", "구리", ("COPPER",), step=0.03, bucket="원자재"),
    Driver("GOLD", "금", ("GOLD",), step=0.02, bucket="원자재"),
    Driver("DEPOSIT", "고객예탁금", ("FUND_CUST_DPMN_AMT",), before=False, late=3, step=0.03, bucket="돈"),
    Driver("TURNOVER", "시장 전체 거래대금", (), before=False, step=0.20, bucket="돈"),   # 저장한 시세에서 계산한다
]
DRIVER = {d.id: d for d in DRIVERS}
CONTROLS = ("SPX", "USDKRW", "US10Y", "WTI")        # '다른 요소를 빼고도 남는가'를 볼 때 함께 넣는 값

# 수급 정보. (표, 분자, 분모, 거래일, 셈, 늦추는 날). 예측은 21:00에 만들고 수급은 21:10에 받으므로 하루 늦춘다
FLOWS = {
    "frgn_5": ("flow_investor", "frgn_qty", "volume", 5, "sum", 1), "frgn_20": ("flow_investor", "frgn_qty", "volume", 20, "sum", 1),
    "orgn_5": ("flow_investor", "orgn_qty", "volume", 5, "sum", 1), "orgn_20": ("flow_investor", "orgn_qty", "volume", 20, "sum", 1),
    "fund_20": ("flow_investor", "fund_qty", "volume", 20, "sum", 1), "prsn_5": ("flow_investor", "prsn_qty", "volume", 5, "sum", 1),
    "short_5": ("flow_short", "short_qty", "volume", 5, "sum", 1), "short_60": ("flow_short", "short_qty", "volume", 60, "sum", 1),
    "credit": ("flow_credit", "left_rate", None, 1, "level", 3), "credit_20": ("flow_credit", "left_rate", None, 20, "diff", 3),
    "loan_20": ("flow_loan", "left_qty", "shares", 20, "diff", 2),
}
FLOW_LABELS = {
    "frgn_5": ("외국인 5일 순매수", "외국인 순매수 ÷ 거래량, 5일 합"), "frgn_20": ("외국인 20일 순매수", "외국인 순매수 ÷ 거래량, 20일 합"),
    "orgn_5": ("기관 5일 순매수", "기관 순매수 ÷ 거래량, 5일 합"), "orgn_20": ("기관 20일 순매수", "기관 순매수 ÷ 거래량, 20일 합"),
    "fund_20": ("연기금 20일 순매수", "연기금 순매수 ÷ 거래량, 20일 합"), "prsn_5": ("개인 5일 순매수", "개인 순매수 ÷ 거래량, 5일 합"),
    "short_5": ("5일 공매도 비중", "공매도 수량 ÷ 거래량, 5일 합"), "short_60": ("60일 공매도 비중", "공매도 수량 ÷ 거래량, 60일 합"),
    "credit": ("신용 잔고율", "신용융자로 산 주식 ÷ 상장주식수"), "credit_20": ("신용 잔고 증가", "신용 잔고율의 20일 변화"),
    "loan_20": ("대차 잔고 증가", "빌려 간 주식의 20일 변화 ÷ 상장주식수"),
}
INPUTS = [n for n in NAMES if n not in MARKET]      # 모델 입력. 그날 모든 종목이 같은 값은 순위로 시험할 수 없다
PRED_LABEL = {**{n: LABELS[n] for n in INPUTS}, **{k: v[0] for k, v in FLOW_LABELS.items()}}
PRED_HOW = {**{n: HOW[n] for n in INPUTS}, **{k: v[1] for k, v in FLOW_LABELS.items()}}

# 공시 이름으로 나눈 사건. (이름, 찾을 말). 정정 공시와 해지는 뺀다
EVENTS = {
    "RIGHTS": ("유상증자 결정", "유상증자결정"), "CB": ("전환사채 등 발행", "전환사채권발행결정|신주인수권부사채권발행결정|교환사채권발행결정"),
    "BONUS": ("무상증자 결정", "무상증자결정"), "BUYBACK": ("자사주 매입", "자기주식취득결정|자기주식취득신탁계약체결"),
    "CANCEL": ("자사주 소각", "주식소각결정"), "CONTRACT": ("공급계약 체결", "단일판매.공급계약체결"),
    "DIVIDEND": ("배당 결정", "현금.현물배당결정"), "EARNINGS": ("잠정실적", "영업.?잠정.?실적"),
    "CAPEX": ("신규 시설 투자", "신규시설투자등"), "OWNER": ("최대주주 변경", "최대주주변경$|최대주주 변경$"),
}

# 자연실험: 제도가 갑자기 바뀐 날. 공매도가 많던 종목과 적던 종목이 그 뒤 20거래일 동안 얼마나 벌어졌는지 본다
NATURAL = [("SHORT_BAN", "공매도 전면 금지", date(2023, 11, 6), "short_60"), ("SHORT_BACK", "공매도 전면 재개", date(2025, 3, 31), "short_60")]

STATUS_HELP = {"후보": "자동 탐색 조합, 기준 미달", "관찰": "기준 최초 통과, 60거래일 후 재확인",
               "제안": "AI 제안 가설, 승인 후 검증", "가설": "사전 등록 가설, 검증 중",
               "확인": "기준 모두 통과, 인과관계 미확정", "보류": "과거 통과, 현재 근거 부족", "기각": "사용하지 않음"}
# 화면에 붙이는 한 단어. AI에게 보낼 때도 같은 말을 쓴다
SHOW = {"확인": "확인", "관찰": "새로 찾음", "보류": "약해짐", "후보": "근거 부족", "가설": "근거 부족", "제안": "제안", "기각": "기각"}
# 글로 적을 때의 이름. 화면의 상태 꼬리표(web/src/Factors.tsx의 MARK)와 같다
SHOWN = {"확인": "확인", "흔들림": "약화 조짐", "약해짐": "약화", "새로 찾음": "관찰 중", "근거 부족": "근거 부족", "제안": "검토 대기", "기각": "기각"}

REGIMES = {"UP": "상승장", "SIDE": "횡보장", "DOWN": "하락장", "VOL_HI": "고변동 구간", "VOL_LO": "저변동 구간",
           "RATE_UP": "미국 금리 상승기", "RATE_DN": "미국 금리 하락기", "KRW_WEAK": "원화 약세기",
           "KRW_STRONG": "원화 강세기"}

# 처음 목록(config/edges_seed.csv)의 관계 가운데 지금 모으는 자료로 시험할 수 있는 것.
# 길(수익성, 위험 등)은 그 파일에서 읽고, 이유는 화면 말투로 여기에 적는다. E002는 실질금리 → 할인율(+) → 주가(−)를 이어 붙였다
SEEDS = [
    ("E002", "SENS", "US10Y_REAL", KOSPI, 0, -1, "물가를 뺀 금리가 할인율의 기준"),
    ("E011", "SENS", "WTI", KOSPI, 0, None, "원유 판매 기업과 사용 기업에 반대로 작용"),
    ("E035", "SENS", "USDKRW", "자동차", 0, 1, "수출·해외 매출의 원화 환산액 증가"),
    ("E039", "SENS", "KTB3Y", "은행", 0, None, "대출 금리가 먼저 상승"),
    ("E042", "SENS", "KTB10Y", "보험", 0, None, "신규 운용 자금의 이자율 상승"),
    ("E045", "SENS", "TURNOVER", "증권", 0, 1, "수수료 수입 증가"),
    ("E047", "SENS", "DEPOSIT", "증권", 0, 1, "거래 대기 자금 유입"),
    ("E055", "SENS", "USDKRW", "조선", 0, None, "선박 대금 달러 수령"),
    ("E057", "SENS", "WTI", "정유", 0, None, "보유 원유의 재고 가치 상승"),
    ("E065", "SENS", "WTI", "항공", 0, -1, "높은 연료비 비중"),
    ("E066", "SENS", "USDKRW", "항공", 0, -1, "유류비와 항공기 임차료 달러 결제"),
    ("E093", "SENS", "USDKRW", "식품", 0, None, "원재료 달러 매입"),
    ("E019", "PRED", "frgn_5", STOCKS, 5, None, "당일 동반 변동, 선행성은 확인 필요"),
    ("E015", "PRED", "short_5", STOCKS, 5, None, "주식을 빌려 파는 주문 증가"),
    ("E014", "EVENT", "RIGHTS", STOCKS, 5, None, "주식 수 증가로 주당 가치 희석"),
    ("E017", "EVENT", "BUYBACK", STOCKS, 5, None, "회사의 매수 주문 발생"),
    ("E016", "EVENT", "CANCEL", STOCKS, 5, 1, "주식 수 감소로 주당 가치 상승"),
]


def hypo_id(kind: str, driver: str, target: str, h: int, cond: str | None = None) -> str:
    return ":".join([kind, driver, target, str(h), *([cond] if cond else [])])


def name_of(kind: str, driver: str) -> str:
    if kind == "SENS":
        return DRIVER[driver].name
    if kind == "PAIR":
        return " × ".join(PRED_LABEL[x] for x in driver.split("*"))
    return EVENTS[driver][0] if kind == "EVENT" else PRED_LABEL[driver]


def label(hypo_id: str) -> str:
    """'WTI 원유 → 항공, 당일, 원화 약세기'"""
    kind, driver, target, h, *cond = hypo_id.split(":")
    when = "당일" if h == "0" and kind == "SENS" else "당일~익일" if h == "0" else f"{h}거래일"
    return f"{name_of(kind, driver)} → {target}, {when}{', ' + REGIMES[cond[0]] if cond else ''}"


def usable(kind: str, driver: str, target: str, h: int, cond: str | None, groups: list[str]) -> str | None:
    """이 자료로 시험할 수 있는 가설인지. 안 되면 이유를 돌려준다. 사람과 AI가 낸 가설을 여기서 거른다."""
    if kind not in KINDS:
        return f"모르는 종류입니다: {kind}"
    known = {"SENS": DRIVER, "EVENT": EVENTS, "PRED": PRED_LABEL}.get(kind)
    parts = driver.split("*")
    if (kind == "PAIR" and (len(parts) != 2 or parts[0] == parts[1] or any(x not in PRED_LABEL for x in parts))) or \
            (known is not None and driver not in known):
        return f"모으지 않는 요소입니다: {driver}"
    if h not in {"SENS": SENS_H, "EVENT": EVENT_H, "PRED": PRED_H, "PAIR": (5,)}[kind]:
        return f"시험하지 않는 기간입니다: {h}"
    if (target not in [KOSPI, *groups]) if kind == "SENS" else (target != STOCKS):
        return f"모르는 대상입니다: {target}"
    return None if cond is None or cond in REGIMES else f"모르는 조건입니다: {cond}"


def seeds() -> list[dict]:
    """처음부터 등록하는 가설: 말로 길을 적어 둔 관계와, 예측 모델이 쓰는 정보 전부"""
    with open(ROOT / "config" / "edges_seed.csv", encoding="utf-8") as f:
        edges = {r["id"]: r for r in csv.DictReader(f)}
    out = [{"kind": k, "driver": d, "target": t, "horizon": h, "sign": s, "channel": edges[e]["channel"], "why": why,
            "origin": "SEED", "edge_id": e} for e, k, d, t, h, s, why in SEEDS]
    return out + [{"kind": "PRED", "driver": n, "target": STOCKS, "horizon": 5, "sign": None, "channel": None,
                   "why": "예측 모델의 입력 정보", "origin": "MODEL", "edge_id": None} for n in INPUTS]


def load_groups() -> tuple[dict[str, str], dict[str, str]]:
    """(거래소 업종 코드 → 묶음, 종목 → 묶음)"""
    with open(ROOT / "config" / "groups.toml", "rb") as f:
        t = tomllib.load(f)
    return t["sector"], {s: g["name"] for g in t["group"] for s in g["symbols"]}
