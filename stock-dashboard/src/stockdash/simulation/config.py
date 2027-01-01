"""실험 하나의 설정. 화면과 명령이 같은 검사를 지나고, 실행하기 전에 통째로 저장한다."""

from dataclasses import asdict, dataclass
from importlib.util import find_spec

from ..parse import payload_hash

HORIZONS = (1, 3, 5, 10, 20, 60)
MARKETS = {"ALL": "코스피와 코스닥", "KOSPI": "코스피", "KOSDAQ": "코스닥"}
MODES = {"explore": "탐색 실험", "verify": "검증 실험"}
VERIFY = 100                   # 검증 실험의 최소 종목 수와 최소 시점 수
PICKS = {"strata": "규모·업종 층화추출", "all": "적격 종목 전체"}
# 이름, 필요한 도구. 도구가 깔려 있지 않으면 고를 수 없다
MODELS = {"M0": ("무작위", None), "M1": ("단순 모멘텀", None), "M2": ("로지스틱 회귀", None), "M3": ("Random Forest", "sklearn"), "M4": ("XGBoost", "xgboost"),
          "M5": ("LightGBM", None), "M6": ("CatBoost", "catboost"), "M9": ("모델 평균", None)}
LEARNED = ("M2", "M3", "M4", "M5", "M6")
LIMITS = {"stocks": (30, 1000), "rounds": (20, 1000), "step": (1, 60), "train_years": (1, 8), "retrain": (20, 250), "thin": (1, 10), "resamples": (0, 500),
          "paths": (0, 10_000), "capital": (1_000_000, 1_000_000_000), "slip": (1, 3)}


class BadPlan(ValueError):
    """설정을 읽을 수 없다. 글은 화면에 그대로 보인다."""


@dataclass(frozen=True)
class Plan:
    name: str = "모델 비교"
    mode: str = "explore"          # verify면 종목이나 시점이 하나라도 모자랄 때 결과를 내지 않는다
    market: str = "ALL"
    pick: str = "strata"
    stocks: int = 300              # 회차마다 채점할 종목. 전체로 하면 쓰지 않는다
    rounds: int = 200              # 예측 기준일의 수. 자료가 모자라면 할 수 있는 만큼만 한다
    step: int = 5                  # 기준일 사이의 거래일
    horizons: tuple[int, ...] = HORIZONS
    models: tuple[str, ...] = tuple(MODELS)
    returns: bool = True           # 수익률도 따로 학습한다
    surge: bool = True             # 급등 등급 다섯과 급락
    ablation: bool = True          # 정보를 더하고 빼 보는 열 가지
    trading: bool = True           # 가상 계좌와 매매 전략 여섯
    resamples: int = 100           # 종목 구성을 바꿔 보는 횟수
    paths: int = 10_000            # 몬테카를로 횟수. 매매 전략을 켰을 때만
    train_years: int = 3
    retrain: int = 60              # 모델을 다시 학습하는 거래일 간격
    thin: int = 5                  # 학습할 때 며칠에 하루씩 쓰는지. 정답이 겹치므로 5면 거의 잃지 않는다
    capital: int = 10_000_000
    slip: int = 1                  # 체결 오차의 배수
    seed: int = 7

    def expected(self, rounds: int, eligible: int | None = None) -> int:
        """예측 결과의 수. 전체 종목이면 회차마다의 적격 종목 수를 곱한다."""
        return rounds * (self.stocks if self.pick == "strata" else eligible or 0) * len(self.models) * len(self.horizons)

    def body(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()}

    @property
    def key(self) -> str:
        """이름만 다른 설정은 같은 실험이다."""
        return payload_hash({k: v for k, v in self.body().items() if k != "name"})


_SMALL = {"models": ("M0", "M1", "M2", "M5", "M9"), "horizons": (5,), "returns": False, "surge": False, "ablation": False, "trading": False, "resamples": 0, "paths": 0}
PRESETS: dict[str, dict] = {
    "기준 실험": _SMALL | {"mode": "verify", "stocks": 100, "rounds": 100},
    # 2020년부터의 자료로 채울 수 있는 크기. 모델의 성능과 전략의 수익률을 한 번의 실험으로 견준다 (시험 횟수를 아낀다)
    "대규모 검증": {"mode": "verify", "stocks": 300, "rounds": 150, "horizons": (1, 5, 20), "returns": False, "surge": False, "ablation": False},
    "모델 비교": {"surge": False, "ablation": False, "trading": False, "paths": 0},
    "급등·급락 전조": _SMALL | {"pick": "all", "surge": True},
    "변수 제거": _SMALL | {"ablation": True},
    "매매 전략": _SMALL | {"pick": "all", "models": ("M0", "M1", "M2", "M3", "M4", "M5", "M6", "M9"), "trading": True, "paths": 10_000},
    "전체": {}}


def tools() -> dict[str, bool]:
    return {k: need is None or find_spec(need) is not None for k, (_, need) in MODELS.items()}


def preset(name: str) -> Plan:
    if name not in PRESETS:
        raise BadPlan(f"알 수 없는 실험 종류. 고를 수 있는 것: {', '.join(PRESETS)}")
    have = tools()
    p = PRESETS[name]
    return Plan(**{**p, "name": name, "models": tuple(m for m in p.get("models", tuple(MODELS)) if have[m])})


def clean(body: dict) -> Plan:
    """받은 설정을 검사한다. 모르는 칸이나 범위를 벗어난 값이 있으면 실행하지 않는다."""
    base = Plan().body()
    if extra := set(body) - set(base):
        raise BadPlan(f"알 수 없는 설정: {', '.join(sorted(map(str, extra)))}")
    got = base | body
    for k, (low, high) in LIMITS.items():
        if isinstance(got[k], bool) or not isinstance(got[k], int) or not low <= got[k] <= high:
            raise BadPlan(f"{NAMES[k]} {low:,}~{high:,} 가능")
    for k in ("returns", "surge", "ablation", "trading"):
        if not isinstance(got[k], bool):
            raise BadPlan("켜고 끄는 설정 확인 필요")
    name = " ".join(str(got["name"]).split())
    if not 1 <= len(name) <= 40:
        raise BadPlan("이름은 1~40자")
    if got["market"] not in MARKETS or got["pick"] not in PICKS:
        raise BadPlan("시장과 종목 선정 방식 확인 필요")
    if got["mode"] not in MODES:
        raise BadPlan("실험 구분 확인 필요")
    if got["mode"] == "verify" and (got["rounds"] < VERIFY or (got["pick"] == "strata" and got["stocks"] < VERIFY)):
        raise BadPlan(f"검증 실험은 {VERIFY}종목, {VERIFY}회 이상 필요")
    hs, ms = got["horizons"], got["models"]
    if any(not isinstance(v, int | str) for x in (hs, ms) if isinstance(x, list | tuple) for v in x):
        raise BadPlan("예측 기간과 모델 확인 필요")
    if not isinstance(hs, list | tuple) or not hs or not set(hs) <= set(HORIZONS):
        raise BadPlan("예측 기간을 하나 이상 선택")
    if not isinstance(ms, list | tuple) or not set(ms) <= set(MODELS) or not set(ms) & set(LEARNED):
        raise BadPlan("학습하는 모델을 하나 이상 선택")
    have = tools()
    if missing := [MODELS[m][0] for m in ms if not have[m]]:
        raise BadPlan(f"설치되지 않은 모델: {', '.join(missing)}")
    if got["ablation"] and "M5" not in ms:
        raise BadPlan("변수 제거 실험에는 LightGBM 필요")
    if got["trading"] and 5 not in hs:
        raise BadPlan("매매 전략에는 5거래일 예측 필요")
    # 무작위와 모멘텀은 비교 기준이라 늘 넣는다. 평균은 학습한 모델이 둘 이상일 때만 뜻이 있다
    chosen = {*ms, "M0", "M1"} - ({"M9"} if len(set(ms) & set(LEARNED)) < 2 else set())
    if not isinstance(got["seed"], int) or not 0 <= got["seed"] < 2**31:
        raise BadPlan("난수 씨앗 확인 필요")
    return Plan(**{**got, "name": name, "horizons": tuple(h for h in HORIZONS if h in hs), "models": tuple(m for m in MODELS if m in chosen),
                   "paths": got["paths"] if got["trading"] else 0})


NAMES = {"stocks": "회차별 종목 수", "rounds": "시점 반복 횟수", "step": "시점 이동 간격", "train_years": "학습 기간", "retrain": "재학습 간격", "thin": "학습 표본 간격",
         "resamples": "종목 재추출 횟수", "paths": "몬테카를로 횟수", "capital": "가상 투자금", "slip": "체결 오차 배수"}
