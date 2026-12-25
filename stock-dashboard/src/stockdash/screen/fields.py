"""조건에 쓰는 정보와 조건의 모양. t번째 거래일의 값은 그날 저녁까지 알 수 있던 것으로만 만든다."""

import hashlib
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..brain import catalog as cat
from ..model import features
from ..model.features import _div, _lag, _roll
from ..model.panel import Panel, _ffill

YEAR = 250
NEVER = 9999                   # 한 번도 없었던 사건
MAX_CONDS = 8
STATES = ("흑자 지속", "흑자 전환", "적자 전환", "적자 지속")       # fin.measure가 준 번호의 순서


@dataclass(frozen=True)
class Field:
    id: str
    group: str
    name: str
    how: str
    start: float | str = 0     # 화면에서 처음 넣어 주는 값
    unit: str = "%"
    scale: float = 100         # 계산한 값 × scale = 화면과 조건에 적는 값
    kind: str = "num"          # num 숫자, since 사건 뒤 지난 거래일, pick 고르기
    op: str = ">="
    options: tuple[str, ...] = ()


def _won(id_, name, how, start, op=">="):
    return Field(id_, "규모·시장" if id_ == "mcap" else "거래", name, how, start, "억원", 1e-8, op=op)


FIELDS = [
    Field("ret_1", "시세", "당일 등락률", "종가 ÷ 전일 종가 − 1", 5), Field("ret_5", "시세", "5일 수익률", "종가 ÷ 5거래일 전 종가 − 1", 10),
    Field("ret_20", "시세", "20일 수익률", "종가 ÷ 20거래일 전 종가 − 1", 10), Field("ret_60", "시세", "60일 수익률", "종가 ÷ 60거래일 전 종가 − 1", 20),
    Field("dist_ma20", "시세", "20일 평균 대비", "종가 ÷ 20일 평균 − 1", 0), Field("dist_ma60", "시세", "60일 평균 대비", "종가 ÷ 60일 평균 − 1", 0),
    Field("ma_gap", "시세", "20일 평균 ÷ 60일 평균", "20일 평균 ÷ 60일 평균 − 1", 0),
    Field("golden", "시세", "20일선 상향 돌파", "20일 평균이 60일 평균을 위로 지난 날", 5, "거래일", 1, "since", "<="),
    Field("dead", "시세", "20일선 하향 돌파", "20일 평균이 60일 평균을 아래로 지난 날", 5, "거래일", 1, "since", "<="),
    Field("high52", "시세", "52주 신고가", "당일 고가가 최근 250거래일의 최고", 5, "거래일", 1, "since", "<="),
    Field("dist_high52", "시세", "52주 최고가 대비", "종가 ÷ 250일 최고가 − 1", -5), Field("dist_low52", "시세", "52주 최저가 대비", "종가 ÷ 250일 최저가 − 1", 10, op="<="),
    Field("rsi_14", "시세", "RSI (14일)", "14일 상승폭 합 ÷ (상승폭 합 + 하락폭 합) × 100", 30, "", op="<="),
    Field("up_days", "시세", "연속 상승", "종가가 이어서 오른 거래일 수", 3, "거래일", 1), Field("down_days", "시세", "연속 하락", "종가가 이어서 내린 거래일 수", 3, "거래일", 1),
    Field("pos_20", "시세", "20일 가격 범위 위치", "(종가 − 20일 최저) ÷ (20일 최고 − 최저)", 80), Field("low_up", "시세", "저점 상승폭", "최근 10일 최저가 ÷ 그 앞 20일 최저가 − 1", 0),
    Field("ma_near", "시세", "이동평균 간격", "5·20·60일 평균의 최고와 최저 차이 ÷ 종가", 3, op="<="),
    Field("band", "시세", "볼린저밴드 폭", "20일 표준편차 × 4 ÷ 20일 평균", 10, op="<="), Field("band_low", "시세", "볼린저밴드 폭 위치", "최근 120일의 폭 가운데 지금의 위치. 0이면 가장 좁음", 20, op="<="),
    Field("value_surge", "거래", "거래대금 배수", "당일 거래대금 ÷ 20일 평균", 3, "배", 1), Field("adv_ratio", "거래", "거래대금 추세", "5일 평균 거래대금 ÷ 60일 평균", 1.5, "배", 1),
    Field("dry", "거래", "장기 대비 거래대금", "20일 평균 거래대금 ÷ 120일 평균", 0.7, "배", 1, op="<="), _won("adv20", "20일 평균 거래대금", "거래대금의 20일 평균", 100),
    Field("turn_20", "거래", "20일 회전율", "거래량 ÷ 상장주식수의 20일 평균", 2), Field("vol_20", "거래", "20일 변동성", "하루 수익률의 20일 표준편차", 2, op="<="),
    Field("vol_ratio", "거래", "변동성 추세", "5일 변동성 ÷ 60일 변동성", 0.7, "배", 1, op="<="), Field("atr_pct", "거래", "하루 변동폭", "20일 평균 실질 변동폭(ATR) ÷ 종가", 5, op="<="),
    _won("mcap", "시가총액", "종가 × 상장주식수", 5000),
    Field("market", "규모·시장", "시장", "거래소 구분", "코스피", "", 1, "pick", "in", ("코스피", "코스닥")),
    Field("group", "규모·시장", "업종", "거래소 업종을 묶은 분류. 지금의 분류를 과거에도 사용", "", "", 1, "pick", "in"),
    Field("rel_ret_20", "규모·시장", "20일 시장 대비 수익률", "20일 수익률 − 소속 시장 지수의 20일 수익률", 5, "%p"),
    Field("rel_group_20", "규모·시장", "20일 업종 대비 수익률", "20일 수익률 − 같은 업종 대상 종목의 평균", 5, "%p"),
    Field("group_5", "규모·시장", "업종 5일 수익률", "같은 업종 다른 대상 종목의 5일 수익률 평균", 3),
    Field("hold_up", "규모·시장", "하락일 방어력", "최근 60거래일 가운데 소속 지수가 내린 날의 지수 대비 평균", 0.2, "%p"),
    Field("beta_60", "규모·시장", "시장 민감도", "소속 시장 지수에 대한 60일 회귀 기울기", 1, "", 1),
    *(Field(k, "수급", name, how, 1, "%p" if k.startswith("credit") else "%", 1 if k.startswith("credit") else 100) for k, (name, how) in cat.FLOW_LABELS.items()),
    Field("sales_g", "재무", "매출 증가율", "사업연도 누적 매출의 전년 같은 기간 대비", 10), Field("op_g", "재무", "영업이익 증가율", "사업연도 누적 영업이익의 전년 같은 기간 대비. 전년 적자면 값 없음", 20),
    Field("op_state", "재무", "영업손익", "사업연도 누적 영업손익의 부호, 전년 같은 기간과 비교", "흑자 전환", "", 1, "pick", "in", STATES),
    Field("margin", "재무", "영업이익률", "최근 4분기 영업이익 ÷ 매출", 10), Field("debt", "재무", "부채비율", "부채총계 ÷ 자본총계", 100, op="<="),
    Field("roe", "재무", "ROE", "최근 4분기 순이익 ÷ 자본총계", 10), Field("per", "재무", "PER", "시가총액 ÷ 최근 4분기 순이익. 적자면 값 없음", 10, "배", 1, op="<="),
    Field("pbr", "재무", "PBR", "시가총액 ÷ 자본총계", 1, "배", 1, op="<="),
    *(Field(f"ev_{k}", "공시", name, "공시를 접수한 거래일. 정정과 철회 제외", 20, "거래일", 1, "since", "<=") for k, (name, _) in cat.EVENTS.items()),
]
FIELD = {f.id: f for f in FIELDS}
OPS = {"num": (">=", "<="), "since": ("<=", ">"), "pick": ("in",)}


class BadCondition(ValueError):
    """조건을 읽을 수 없다. 글은 화면에 그대로 보인다."""


# ───────────── 조건 ─────────────
def clean(conds: list[dict], options: dict[str, list[str]]) -> list[dict]:
    """순서와 표기만 다른 조건을 같은 것으로 만든다. 시험한 수를 셀 때 이 모양의 해시를 쓴다."""
    if not 1 <= len(conds) <= MAX_CONDS:
        raise BadCondition(f"조건은 1개부터 {MAX_CONDS}개까지 가능")
    out = {}
    for c in conds:
        f = FIELD.get(c["f"])
        if f is None or c["op"] not in OPS[f.kind]:
            raise BadCondition("알 수 없는 조건")
        if f.kind == "pick":
            v = sorted({str(x) for x in c["v"]} if isinstance(c["v"], list) else {str(c["v"])})
            if not v or not set(v) <= set(options.get(f.id, f.options)):
                raise BadCondition(f"{f.name}: 선택한 값 없음")
        else:
            v = c["v"]
            if isinstance(v, bool) or not isinstance(v, int | float) or not np.isfinite(v) or abs(v) > 1e9 or f.kind == "since" and not 0 <= v <= YEAR:
                raise BadCondition(f"{f.name}: 숫자 확인 필요")
            v = round(float(v), 4) + 0.0      # -0을 0으로
        if (f.id, c["op"]) in out:
            raise BadCondition(f"{f.name}: 같은 조건 중복")
        out[f.id, c["op"]] = {"f": f.id, "op": c["op"], "v": v}
    return [out[k] for k in sorted(out)]


def key(conds: list[dict]) -> str:
    return hashlib.sha256(json.dumps(conds, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def text(c: dict) -> str:
    f = FIELD[c["f"]]
    if f.kind == "pick":
        return f"{f.name} {', '.join(c['v'])}"
    v = f"{c['v']:,.4f}".rstrip("0").rstrip(".").replace("-", "−")
    if f.kind == "since":
        return f"{f.name} {'당일' if c['v'] == 0 else f'{v}거래일 내'}{'' if c['op'] == '<=' else ' 없음'}"
    return f"{f.name} {v}{f.unit} {'이상' if c['op'] == '>=' else '이하'}"


def mask(conds: list[dict], column, options: dict[str, list[str]]) -> np.ndarray:
    """조건을 모두 만족하는 행. 값이 없는 행은 어떤 조건도 만족하지 않는다."""
    out = None
    for c in conds:
        f, x = FIELD[c["f"]], column(c["f"])
        if f.kind == "pick":
            names = list(options.get(f.id, f.options))
            hit = np.isin(x, [names.index(v) for v in c["v"]])
        else:
            v = np.float32(c["v"] / f.scale)
            # 5%처럼 딱 떨어지는 값이 소수점 오차로 빠지지 않게 아주 조금 너그럽게 본다
            slack = np.abs(v) * np.float32(1e-6) + np.float32(1e-9)
            hit = x >= v - slack if c["op"] == ">=" else x <= v + slack if c["op"] == "<=" else x > v + slack
        out = hit if out is None else out & hit
    return out


# ───────────── 값 만들기 ─────────────
def since(flag: np.ndarray) -> np.ndarray:
    """마지막으로 일어난 뒤 지난 거래일. 그날이면 0"""
    out, n = np.empty(flag.shape, dtype=np.float32), np.full(flag.shape[1], NEVER, dtype=np.float32)
    for t, now in enumerate(flag):
        n = np.where(now, 0, np.minimum(n + 1, NEVER))
        out[t] = n
    return out


def run_length(flag: np.ndarray) -> np.ndarray:
    out, n = np.empty(flag.shape, dtype=np.float32), np.zeros(flag.shape[1], dtype=np.float32)
    for t, now in enumerate(flag):
        n = np.where(now, n + 1, 0)
        out[t] = n
    return out


def _group_mean(v: np.ndarray, ok: np.ndarray, group: np.ndarray, itself: bool) -> np.ndarray:
    """같은 업종 대상 종목의 평균. itself가 거짓이면 자기는 빼고 낸다. 다섯 종목이 안 되면 빈 값"""
    out, use = np.full(v.shape, np.nan), ok & np.isfinite(v)
    for g in sorted(set(group) - {""}):
        at = np.flatnonzero(group == g)
        own = np.where(use[:, at], v[:, at], 0.0)
        n, total = use[:, at].sum(axis=1, keepdims=True), own.sum(axis=1, keepdims=True)
        if not itself:
            n, total = n - use[:, at], total - own
        out[:, at] = np.where(n >= 5, total / np.maximum(n, 1), np.nan)
    return out


def values(p: Panel, ok: np.ndarray, group: np.ndarray, flows: dict, events: pd.DataFrame, fin: dict):
    """(이름, 거래일 × 종목 표)를 하나씩 내놓는다. 한꺼번에 들고 있으면 메모리를 많이 쓴다."""
    f = p.f
    x = features.raw_features(p, ok)
    for k in ("ret_1", "ret_5", "ret_20", "ret_60", "dist_ma20", "dist_ma60", "value_surge", "turn_20", "vol_20", "rel_ret_20", "beta_60",
              "pos_20", "adv_ratio", "vol_ratio", "atr_pct"):
        yield k, x[k]
    yield "adv20", np.exp(x["ln_adv20"])
    mcap = np.exp(x["ln_mcap"])
    yield "mcap", mcap
    ret_5, ret_20 = x["ret_5"], x["ret_20"]
    del x
    c = f["close"] / f["cum"]
    hi, lo = (np.where(np.isnan(f[k]), f["close"], f[k]) / f["cum"] for k in ("high", "low"))
    top, bottom = _roll(hi, YEAR, "max"), _roll(lo, YEAR, "min")
    yield "dist_high52", c / top - 1
    yield "dist_low52", c / bottom - 1
    yield "high52", since(hi >= top)
    with np.errstate(invalid="ignore"):
        gap = _roll(c, 20, "mean") / _roll(c, 60, "mean") - 1
        yield "ma_gap", gap
        lines = np.stack([_roll(c, n, "mean") for n in (5, 20, 60)])
        yield "ma_near", (lines.max(axis=0) - lines.min(axis=0)) / c
        band = 4 * _roll(c, 20, "std") / lines[1]
        yield "band", band
        low = _roll(band, 120, "min", 60)
        yield "band_low", _div(band - low, _roll(band, 120, "max", 60) - low)
        yield "low_up", _roll(lo, 10, "min") / _lag(_roll(lo, 20, "min"), 10) - 1
        yield "dry", _div(_roll(f["value"], 20, "mean"), _roll(f["value"], 120, "mean", 60))
        m = np.where(f["kosdaq"] == 1, *(p.index[k][:, None] / _lag(p.index[k][:, None]) - 1 for k in ("KOSDAQ", "KOSPI")))
        fell = np.where(m < 0, c / _lag(c) - 1 - m, np.nan)
        yield "hold_up", _roll(fell, 60, "mean", 10)
        was = _lag(gap)
        yield "golden", since((gap > 0) & (was <= 0))
        yield "dead", since((gap < 0) & (was >= 0))
        step = c - _lag(c)
        up, down = _roll(np.maximum(step, 0), 14, "sum"), _roll(np.maximum(-step, 0), 14, "sum")
        yield "rsi_14", _div(up, up + down)
        yield "up_days", run_length(step > 0)
        yield "down_days", run_length(step < 0)
    yield "market", f["kosdaq"]
    names = sorted(set(group) - {""})
    yield "rel_group_20", ret_20 - _group_mean(ret_20, ok, group, itself=True)
    yield "group_5", _group_mean(ret_5, ok, group, itself=False)
    yield "group", np.broadcast_to(np.array([names.index(g) if g else np.nan for g in group], dtype=np.float32), c.shape)
    yield from flows.items()
    for k, v in fin.items():
        if k not in ("net4", "equity"):
            yield k, v
    if fin:
        yield "per", np.where(fin["net4"] > 0, mcap / fin["net4"], np.nan)
        yield "pbr", np.where(fin["equity"] > 0, mcap / fin["equity"], np.nan)
    for kind in cat.EVENTS:
        mine = events[events["kind"] == kind]
        if len(mine):
            flag = np.zeros(c.shape, dtype=bool)
            flag[mine["day"].to_numpy(dtype=int), mine["col"].to_numpy(dtype=int)] = True
            yield f"ev_{kind}", since(flag)


def build(p: Panel, names: list[str], group: np.ndarray, flows: dict, events: pd.DataFrame, fin: dict, index_open: np.ndarray | None = None) -> dict:
    """저장할 묶음. info는 JSON이고 parts는 숫자 배열이다. 조건 값은 그날의 예측 대상 종목만 둔다."""
    f = p.f
    ok = features.eligible(p)
    t, col = np.nonzero(ok)
    parts = {"t": t.astype(np.int32), "col": col.astype(np.int32)}
    cover = {}
    for k, v in values(p, ok, group, flows, events, fin):
        parts[f"f:{k}"] = v[t, col].astype(np.float32)
        cover[k] = round(float(np.isfinite(parts[f"f:{k}"]).mean()), 4) if len(t) else 0.0
    held = _ffill(f["close"] / f["cum"])
    low = np.where(np.isnan(f["low"]), f["close"], f["low"]) / f["cum"]
    opens = f["open"] / f["cum"]
    with np.errstate(invalid="ignore"):
        shut = f["open"] >= f["base"] * 1.297         # 상한가로 시작하면 살 수 없다. 호가 단위로 내린 폭까지 넉넉히 본다
    kospi = p.index["KOSPI"]
    high = np.where(np.isnan(f["high"]), f["close"], f["high"]) / f["cum"]
    parts |= {"close": held.astype(np.float32), "high": np.where(np.isnan(high), held, high).astype(np.float32), "low": np.where(np.isnan(low), held, low).astype(np.float32),
              "open": opens.astype(np.float32), "shut": shut.astype(np.int8),
              "kospi": kospi.astype(np.float64), "kospi_open": np.where(np.isfinite(index_open), index_open, _lag(kospi)).astype(np.float64)
              if index_open is not None else _lag(kospi).astype(np.float64)}
    up = pd.Series(kospi).pct_change(60).to_numpy()
    vol = pd.Series(kospi).pct_change().rolling(20).std()
    mid = vol.rolling(YEAR, min_periods=60).median()
    with np.errstate(invalid="ignore"):
        regimes = {"UP": up > 0.05, "SIDE": np.abs(up) <= 0.05, "DOWN": up < -0.05, "VOL_HI": (vol > mid).to_numpy(), "VOL_LO": (vol <= mid).to_numpy()}
    parts |= {f"r:{k}": v.astype(np.int8) for k, v in regimes.items()}
    return {"info": {"days": [str(d.date()) for d in p.days], "symbols": list(map(str, p.symbols)), "names": names, "cover": cover,
                     "options": {"group": sorted(set(group) - {""})}}, "parts": parts}
