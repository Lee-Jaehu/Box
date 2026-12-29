"""설정과 비밀값. 비밀값은 systemd credentials 파일 또는 환경변수에서만 읽는다."""

import logging
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
ROOT = Path(__file__).resolve().parents[2]

KIS_BASE = {
    "real": "https://openapi.koreainvestment.com:9443",
    "demo": "https://openapivts.koreainvestment.com:29443",
}
# 공공데이터포털은 키가 주소 버전별로 등록된다. doctor가 되는 주소를 알려준다.
DATA_GO_PRICE_URLS = {
    v: f"https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_{v}/getStockPriceInfo_{v}"
    for v in ("V3", "V2")
}


class ConfigError(Exception):
    pass


def _secret(name: str) -> str | None:
    folder = os.environ.get("CREDENTIALS_DIRECTORY")
    if folder and (path := Path(folder) / name).is_file():
        return path.read_text(encoding="utf-8").strip() or None
    return os.environ.get(name, "").strip() or None


@dataclass(frozen=True)
class Settings:
    dsn: str = field(repr=False)
    kis_env: str = "real"
    data_go_version: str = "V3"
    state_dir: Path = Path("~/.local/state/stockdash")
    hours_file: Path = ROOT / "config" / "market_hours.toml"
    kis_app_key: str | None = field(default=None, repr=False)
    kis_app_secret: str | None = field(default=None, repr=False)
    data_go_kr_key: str | None = field(default=None, repr=False)
    dart_key: str | None = field(default=None, repr=False)
    kis_account: str | None = field(default=None, repr=False)   # 12345678-01
    kis_us_account: str | None = field(default=None, repr=False)      # 미국 주식(미니스탁) 계좌. 없으면 읽지 않는다
    kis_us_app_key: str | None = field(default=None, repr=False)      # 미국 주식 계좌의 앱키가 따로 있을 때만
    kis_us_app_secret: str | None = field(default=None, repr=False)
    kis_paper_app_key: str | None = field(default=None, repr=False)   # 모의투자 전용. 실전 앱키와 따로 받는다
    kis_paper_app_secret: str | None = field(default=None, repr=False)
    kis_paper_account: str | None = field(default=None, repr=False)
    token_name: str = ""
    costs_file: Path = ROOT / "config" / "costs.toml"
    mail_host: str | None = None
    mail_port: int = 465
    mail_user: str | None = field(default=None, repr=False)
    mail_password: str | None = field(default=None, repr=False)
    mail_to: str | None = field(default=None, repr=False)       # 없으면 mail_user에게 보낸다
    llm_key: str | None = field(default=None, repr=False)
    llm_model: str | None = None                                # 영향 요소 검증이 쓰는 AI. 없으면 AI 없이 돈다
    llm_price_in: float = 0.0                                   # 토큰 100만 개의 값(달러)
    llm_price_out: float = 0.0
    llm_low_model: str | None = None                            # 쉬운 일에 먼저 쓰는 값싼 모델. 없으면 모두 위의 모델이 한다
    llm_low_price_in: float = 0.0
    llm_low_price_out: float = 0.0

    def __post_init__(self):
        if self.kis_env not in KIS_BASE:
            raise ConfigError("KIS_ENV는 real 또는 demo여야 합니다")
        if self.data_go_version not in DATA_GO_PRICE_URLS:
            raise ConfigError("DATA_GO_KR_VERSION은 V3 또는 V2여야 합니다")
        for name in ("kis_account", "kis_us_account", "kis_paper_account"):
            if (v := getattr(self, name)) and not re.fullmatch(r"\d{8}-?\d{2}", v):
                raise ConfigError(f"{name.upper()}는 12345678-01 모양이어야 합니다")
        if bool(self.kis_us_app_key) != bool(self.kis_us_app_secret):
            raise ConfigError("KIS_US_APP_KEY와 KIS_US_APP_SECRET은 함께 넣어야 합니다")
        if (n := sum(map(bool, (self.kis_paper_app_key, self.kis_paper_app_secret, self.kis_paper_account)))) not in (0, 3):
            raise ConfigError(f"모의투자는 KIS_PAPER_APP_KEY, KIS_PAPER_APP_SECRET, KIS_PAPER_ACCOUNT를 모두 넣어야 합니다 (지금 {n}개)")
        if self.kis_paper_app_key and self.kis_env == "real" and (self.kis_paper_app_key == self.kis_app_key or self._digits(self.kis_paper_account) == self._digits(self.kis_account)):
            raise ConfigError("모의투자의 앱키와 계좌가 실전과 같습니다. 모의투자용으로 따로 받은 것을 넣으세요")
        if self.llm_model and not (self.llm_key and self.llm_price_in > 0 and self.llm_price_out > 0):
            raise ConfigError("LLM_MODEL을 넣었으면 ANTHROPIC_API_KEY, LLM_PRICE_IN, LLM_PRICE_OUT도 넣어야 합니다. 단가를 모르면 하루 한도를 지킬 수 없습니다")
        if self.llm_low_model and not (self.llm_model and self.llm_low_price_in > 0 and self.llm_low_price_out > 0):
            raise ConfigError("LLM_LOW_MODEL은 LLM_MODEL에 더해 쓰는 것입니다. LLM_LOW_PRICE_IN, LLM_LOW_PRICE_OUT도 넣어야 합니다")

    @staticmethod
    def _digits(account: str | None) -> str:
        return (account or "").replace("-", "")

    def need(self, name: str) -> str:
        value = getattr(self, name)
        if not value:
            raise ConfigError(f"{name.upper()} 설정이 없습니다. README의 '키 넣기'를 봐 주세요")
        return value

    def for_us(self) -> "Settings":
        """미국 주식 잔고를 읽는 설정. 미니스탁은 실전 계좌에만 있으므로 언제나 실전 주소를 쓴다."""
        if self.kis_us_app_key:
            return replace(self, kis_env="real", kis_account=self.kis_us_account, kis_app_key=self.kis_us_app_key,
                           kis_app_secret=self.kis_us_app_secret, token_name="us")
        if self.kis_env != "real":
            raise ConfigError("미국 주식은 실전 앱키로만 읽습니다. KIS_US_APP_KEY와 KIS_US_APP_SECRET을 넣으세요")
        return replace(self, kis_account=self.kis_us_account)

    def for_paper(self) -> "Settings":
        """모의투자 주문에 쓰는 설정. 주소는 언제나 모의투자 서버이고, 실전 앱키와 계좌는 가져오지 않는다."""
        return replace(self, kis_env="demo", kis_account=self.need("kis_paper_account"), kis_app_key=self.need("kis_paper_app_key"),
                       kis_app_secret=self.need("kis_paper_app_secret"), kis_paper_account=None, kis_paper_app_key=None,
                       kis_paper_app_secret=None, token_name="paper")

    @property
    def mail_ready(self) -> bool:
        return bool(self.mail_host and self.mail_user and self.mail_password)

    @property
    def secrets(self) -> list[str]:
        account = [t for a in (self.kis_account, self.kis_us_account, self.kis_paper_account) if a for t in (a, a.replace("-", ""), a[:8])]
        return [s for s in (self.kis_app_key, self.kis_app_secret, self.data_go_kr_key, self.dart_key, *account,
                            self.kis_us_app_key, self.kis_us_app_secret, self.kis_paper_app_key, self.kis_paper_app_secret,
                            self.mail_password, self.mail_user, self.mail_to, self.llm_key) if s]


def load_settings() -> Settings:
    return Settings(
        dsn=_secret("DATABASE_URL") or "dbname=stockdash",
        kis_env=os.environ.get("KIS_ENV", "real"),
        data_go_version=os.environ.get("DATA_GO_KR_VERSION", "V3"),
        state_dir=Path(os.environ.get("STOCKDASH_STATE_DIR", "~/.local/state/stockdash")).expanduser(),
        hours_file=Path(os.environ.get("STOCKDASH_HOURS_FILE", ROOT / "config" / "market_hours.toml")),
        kis_app_key=_secret("KIS_APP_KEY"),
        kis_app_secret=_secret("KIS_APP_SECRET"),
        data_go_kr_key=_secret("DATA_GO_KR_KEY"),
        dart_key=_secret("DART_KEY"),
        kis_account=_secret("KIS_ACCOUNT"),
        kis_us_account=_secret("KIS_US_ACCOUNT"),
        kis_us_app_key=_secret("KIS_US_APP_KEY"),
        kis_us_app_secret=_secret("KIS_US_APP_SECRET"),
        kis_paper_app_key=_secret("KIS_PAPER_APP_KEY"),
        kis_paper_app_secret=_secret("KIS_PAPER_APP_SECRET"),
        kis_paper_account=_secret("KIS_PAPER_ACCOUNT"),
        costs_file=Path(os.environ.get("STOCKDASH_COSTS_FILE", ROOT / "config" / "costs.toml")),
        mail_host=os.environ.get("MAIL_HOST", "").strip() or None,
        mail_port=int(os.environ.get("MAIL_PORT", "465")),
        mail_user=_secret("MAIL_USER"),
        mail_password=_secret("MAIL_PASSWORD"),
        mail_to=_secret("MAIL_TO"),
        llm_key=_secret("ANTHROPIC_API_KEY"),
        llm_model=os.environ.get("LLM_MODEL", "").strip() or None,
        llm_price_in=float(os.environ.get("LLM_PRICE_IN") or 0),
        llm_price_out=float(os.environ.get("LLM_PRICE_OUT") or 0),
        llm_low_model=os.environ.get("LLM_LOW_MODEL", "").strip() or None,
        llm_low_price_in=float(os.environ.get("LLM_LOW_PRICE_IN") or 0),
        llm_low_price_out=float(os.environ.get("LLM_LOW_PRICE_OUT") or 0),
    )


def load_hours(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# ───────────── 로그에서 비밀값 지우기 ─────────────
_PATTERNS = [
    (re.compile(r"(?i)((?:service_?key|crtfc_key|app_?key|app_?secret|access_token)[\"']?\s*[=:]\s*[\"']?)[^&\s\"',}]+"),
     r"\1***"),
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1***"),
    (re.compile(r"\b\d{8}-\d{2}\b"), "********-**"),  # 계좌번호
]


def redact(text: str, secrets: list[str] = ()) -> str:
    for s in secrets:
        text = text.replace(s, "***")
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactFilter(logging.Filter):
    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = secrets

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = redact(record.getMessage(), self.secrets), ()
        return True


def setup_logging(settings: Settings) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.addFilter(RedactFilter(settings.secrets))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # httpx는 INFO에서 키가 든 요청 주소를 통째로 남긴다
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
