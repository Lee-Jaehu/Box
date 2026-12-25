"""학습: 로지스틱 회귀, LightGBM, 둘의 평균, 확률과 기대 수익, 가격 범위."""

import json
import os
from dataclasses import asdict, dataclass, replace

import lightgbm as lgb
import numpy as np

from .dataset import Fold, Labels, day_weights
from .features import MARKET, NAMES, SETS, Rows
from .rules import COST, HORIZON

SEEDS = (7, 17, 27, 37, 47)
LOGIT_C = 0.01
TREE = {"learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 2000, "feature_fraction": 0.7,
        "bagging_fraction": 0.7, "bagging_freq": 1, "lambda_l2": 10}
MAX_TREES, PATIENCE = 1000, 50
QUANTILES = (0.1, 0.5, 0.9)
Z80 = 1.2815515655446004       # 정규분포에서 가운데 80%의 끝
_ENGINE = {"verbosity": -1, "deterministic": True, "force_row_wise": True, "num_threads": min(os.cpu_count() or 1, 8)}


def sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -35, 35)))


def at(columns: list) -> list[int]:
    """정보의 이름이 X의 몇 번째 칸인지. 급등 모델처럼 칸 순서가 다른 입력은 번호로 준다."""
    return [c if isinstance(c, int) else NAMES.index(c) for c in columns]


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


# ───────────── 로지스틱 회귀 ─────────────
@dataclass(frozen=True)
class Logistic:
    columns: list[str]
    coef: np.ndarray           # 정보마다 하나, 이어서 '빈 값' 표시마다 하나
    intercept: float

    def _design(self, X: np.ndarray) -> np.ndarray:
        x = X[:, at(self.columns)].astype(np.float64)
        miss = np.isnan(x)
        return np.hstack([np.where(miss, 0.0, x), miss])

    def predict(self, X: np.ndarray) -> np.ndarray:
        out = np.empty(len(X))
        for i in range(0, len(X), 200_000):
            out[i:i + 200_000] = self._design(X[i:i + 200_000]) @ self.coef + self.intercept
        return sigmoid(out)

    def explain(self, X: np.ndarray) -> np.ndarray:
        """행마다 정보 하나하나가 점수(로그 승산)를 움직인 양. 순위와 시장 값의 가운데(0)를 기준으로 본다."""
        part, k = self._design(X) * self.coef, len(self.columns)
        return part[:, :k] + part[:, k:]

    def influence(self, X: np.ndarray) -> np.ndarray:
        d = self._design(X)
        part = np.abs((d - d.mean(axis=0)) * self.coef).mean(axis=0)
        k = len(self.columns)
        return part[:k] + part[k:]


def fit_logistic(columns: list[str], X, y, w) -> Logistic:
    """L2 벌점(C = 0.01). 뉴턴법이라 난수가 없고 언제나 같은 답이 나온다."""
    model = Logistic(columns, np.zeros(2 * len(columns)), 0.0)
    beta = np.zeros(2 * len(columns) + 1)        # 마지막이 절편
    penalty = np.r_[np.ones(len(beta) - 1), 0.0] / LOGIT_C
    for _ in range(50):
        grad, hess = penalty * beta, np.diag(penalty)
        for i in range(0, len(X), 200_000):
            s = slice(i, i + 200_000)
            d = np.hstack([model._design(X[s]), np.ones((len(X[s]), 1))])
            p = sigmoid(d @ beta)
            grad = grad + d.T @ (w[s] * (p - y[s]))
            hess = hess + (d * (w[s] * p * (1 - p))[:, None]).T @ d
        step = np.linalg.solve(hess, grad)
        beta -= step
        if np.abs(step).max() < 1e-8:
            return Logistic(columns, beta[:-1], float(beta[-1]))
    raise RuntimeError("로지스틱 회귀가 답을 찾지 못했습니다")


# ───────────── LightGBM ─────────────
@dataclass(frozen=True)
class Trees:
    columns: list[str]
    boosters: list[lgb.Booster]

    def _x(self, X):
        return X[:, at(self.columns)]

    def predict(self, X: np.ndarray) -> np.ndarray:
        x = self._x(X)
        return np.mean([b.predict(x, num_threads=_ENGINE["num_threads"]) for b in self.boosters], axis=0)

    def explain(self, X: np.ndarray) -> np.ndarray:
        x = self._x(X)
        return np.mean([b.predict(x, pred_contrib=True)[:, :-1] for b in self.boosters], axis=0)

    def influence(self, X: np.ndarray) -> np.ndarray:
        x = self._x(X)
        return np.mean([np.abs(b.predict(x, pred_contrib=True)[:, :-1]).mean(axis=0) for b in self.boosters], axis=0)


def _boost(params: dict, columns, fit, stop, seeds) -> list[lgb.Booster]:
    idx = at(columns)
    train = lgb.Dataset(fit[0][:, idx], fit[1], weight=fit[2], feature_name=list(map(str, columns)), free_raw_data=False,
                        params={**_ENGINE, "min_data_in_leaf": params["min_data_in_leaf"]})
    valid = lgb.Dataset(stop[0][:, idx], stop[1], weight=stop[2], reference=train, free_raw_data=False)
    out = []
    for seed in seeds:
        b = lgb.train({**params, **_ENGINE, "seed": seed}, train, MAX_TREES, valid_sets=[valid],
                      callbacks=[lgb.early_stopping(PATIENCE, verbose=False)])
        # 조기 종료한 자리까지만 남긴다. 파일로 저장했다가 읽어도 같은 예측이 나온다
        out.append(lgb.Booster(model_str=b.model_to_string(num_iteration=b.best_iteration)))
    return out


def fit_trees(columns, fit, stop, seeds=SEEDS) -> Trees:
    return Trees(columns, _boost({"objective": "binary", **TREE}, columns, fit, stop, seeds))


# ───────────── 모델 하나 ─────────────
@dataclass(frozen=True)
class Average:
    parts: list

    @property
    def columns(self):
        return self.parts[0].columns

    def predict(self, X):
        return np.mean([p.predict(X) for p in self.parts], axis=0)

    def explain(self, X):
        return np.mean([p.explain(X) for p in self.parts], axis=0)

    def influence(self, X):
        shares = [p.influence(X) for p in self.parts]
        return np.mean([s / max(s.sum(), 1e-12) for s in shares], axis=0)


@dataclass(frozen=True)
class Calibration:
    """모델 점수 하나에서 확률과 기대 수익을 만드는 값"""
    base: float                # 평소 확률
    m: float
    b: float
    c0: float
    c: float

    def prob(self, raw: np.ndarray) -> np.ndarray:
        return sigmoid(logit(self.base) + self.b * (logit(raw) - self.m))

    def exp_net(self, raw: np.ndarray, vol: np.ndarray) -> np.ndarray:
        return vol * np.sqrt(HORIZON) * (self.c0 + self.c * (logit(raw) - self.m)) - COST


def reasons(columns: list[str], phi: np.ndarray, raw: np.ndarray, c: Calibration, top: int = 5) -> list[tuple[list, float]]:
    """행마다 확률을 평소보다 가장 크게 움직인 정보와 나머지. 모두 더하면 (확률 − 평소 확률)이 된다."""
    z = c.b * (logit(raw) - c.m)
    gain = c.prob(raw) - c.base
    near = np.abs(z) < 1e-9
    per = np.where(near, c.base * (1 - c.base), gain / np.where(near, 1.0, z))     # 로그 승산 1만큼에 확률이 움직인 양
    part = phi * (per * c.b)[:, None]
    out = []
    for row, g in zip(part, gain, strict=True):
        best = np.argsort(-np.abs(row), kind="stable")[:top]
        best = [i for i in best if row[i] != 0]
        out.append(([[columns[i], float(row[i])] for i in best], float(g - row[best].sum())))
    return out


# ───────────── 입력이 학습 때와 다른지 ─────────────
MAX_PSI = 0.25
COUNTS = ("disc_cnt_5", "report_5")     # 공시가 몰리는 때마다 비율이 크게 움직여 PSI로는 날마다 걸린다


@dataclass(frozen=True)
class InputRef:
    """학습 구간의 입력 분포. 종목마다 다른 값은 묶음별 비율로, 하루에 하나인 값은 최소와 최대로 남긴다."""
    edges: dict[str, list[float]]
    share: dict[str, list[float]]      # 묶음마다의 비율. 마지막은 빈 값
    limits: dict[str, list[float]]

    def odd(self, X: np.ndarray) -> dict[str, float | None]:
        """크게 달라진 입력 → PSI. 하루에 하나인 값은 학습 때 하루하루의 범위를 벗어났는지만 보고 PSI는 비운다."""
        out = {}
        for name, edges in self.edges.items():
            now = np.maximum(_shares(X[:, NAMES.index(name)], edges), 1e-4)
            then = np.maximum(self.share[name], 1e-4)
            psi = float(np.sum((now - then) * np.log(now / then)))
            if psi > MAX_PSI:
                out[name] = round(psi, 3)
        for name, (low, high) in self.limits.items():
            v = _daily(name, X)
            if not low <= v <= high:                # 빈 값도 여기서 걸린다
                out[name] = None
        return out


def _daily(name: str, X: np.ndarray) -> float:
    """하루치 X에서 구한 값 하나. 시장 값은 그대로, 공시는 있는 종목의 비율이다."""
    v = X[:, NAMES.index(name)]
    return float(v[0]) if name in MARKET else float(np.mean(v > (0 if name == "report_5" else v.min())))


def _shares(v: np.ndarray, edges: list[float]) -> np.ndarray:
    known = v[~np.isnan(v)]
    count = np.bincount(np.searchsorted(edges, known, side="left"), minlength=len(edges) + 1)
    return np.append(count, len(v) - len(known)) / len(v)


def input_ref(columns: list[str], X: np.ndarray, t: np.ndarray) -> InputRef:
    """t: 행마다의 거래일 번호"""
    days = [X[t == d] for d in np.unique(t)]
    edges, share, limits = {}, {}, {}
    for name in columns:
        v = X[:, NAMES.index(name)]
        if name in MARKET or name in COUNTS:
            every = [_daily(name, x) for x in days]
            limits[name] = [float(np.nanmin(every)), float(np.nanmax(every))]
            continue
        # 0과 1뿐인 값은 끊는 점이 겹치므로 하나만 남긴다. 최댓값에서 끊으면 빈 묶음이 생겨 뺀다
        cut = np.unique(np.nanquantile(v, np.arange(1, 10) / 10, method="lower"))
        edges[name] = [float(x) for x in cut if x < np.nanmax(v)]
        share[name] = _shares(v, edges[name]).tolist()
    return InputRef(edges, share, limits)


def calibrate_prob(raw_fit, y_fit, w_fit, raw_cal, y_cal, w_cal) -> Calibration:
    """확률만 맞춘다. 평소 확률과 m은 학습 구간에서, b는 보정 구간에서 구한다."""
    base, m = np.average(y_fit, weights=w_fit), np.average(logit(raw_fit), weights=w_fit)
    z, start, b = logit(raw_cal) - m, logit(base), 0.0
    for _ in range(100):
        p = sigmoid(start + b * z)
        step = np.sum(w_cal * z * (p - y_cal)) / max(np.sum(w_cal * z * z * p * (1 - p)), 1e-12)
        b -= np.clip(step, -1, 1)
        if abs(step) < 1e-10:
            break
    return Calibration(float(base), float(m), max(float(b), 0.0), 0.0, 0.0)


def calibrate(raw_fit, y_fit, r_fit, w_fit, raw_cal, y_cal, r_cal, w_cal) -> Calibration:
    """확률에 이어 기대 수익의 c0는 학습 구간에서, c는 보정 구간에서 구한다. r은 5일 변동성으로 나눈 수익률이다."""
    p = calibrate_prob(raw_fit, y_fit, w_fit, raw_cal, y_cal, w_cal)
    ok = np.isfinite(r_fit)
    c0 = np.average(r_fit[ok], weights=w_fit[ok])
    ok, z = np.isfinite(r_cal), logit(raw_cal) - p.m
    c = np.sum(w_cal[ok] * z[ok] * (r_cal[ok] - c0)) / max(np.sum(w_cal[ok] * z[ok] ** 2), 1e-12)
    return replace(p, c0=float(c0), c=max(float(c), 0.0))


def part(fold: Fold, name: str, r: Rows, lab: Labels, y=None) -> tuple:
    """구간 하나의 (행 번호, X, y, 가중치). 정답이 없는 행은 뺀다."""
    i = fold.pick(r, name)
    i = i[~np.isnan(lab.ret[i])]
    return i, r.X[i], (lab.y if y is None else y)[i], day_weights(r.t[i])


def fit_part(kind: str, info: str, fold: Fold, r: Rows, lab: Labels, y=None):
    """로지스틱이나 LightGBM 하나를 학습한다."""
    fit, stop = part(fold, "fit", r, lab, y), part(fold, "stop", r, lab, y)
    if kind == "logit":
        return fit_logistic(SETS[info], *fit[1:])
    return fit_trees(SETS[info], fit[1:], stop[1:])


def calibrate_on(raw: dict[str, np.ndarray], fold: Fold, r: Rows, lab: Labels) -> Calibration:
    """raw: 구간 이름 → 그 구간의 모든 행에 대한 모델 출력"""
    args = []
    for name in ("fit", "calib"):
        i = fold.pick(r, name)
        ok = ~np.isnan(lab.ret[i])
        i = i[ok]
        args += [raw[name][ok], lab.y[i], lab.ret[i] / (r.vol[i] * np.sqrt(HORIZON)), day_weights(r.t[i])]
    return calibrate(*args)


# ───────────── 가격 범위 ─────────────
@dataclass(frozen=True)
class RangeModel:
    """1~5거래일째 종가의 10%, 50%, 90% 지점. 변동성 × √h로 나눈 값을 배워 다시 곱한다."""
    trees: list[Trees]         # h마다 분위 셋
    widen: list[float]         # h마다 보정 구간에서 구한 폭

    def predict(self, X: np.ndarray, vol: np.ndarray) -> np.ndarray:
        out = np.empty((len(X), HORIZON, 3))
        for h in range(HORIZON):
            q = np.stack([t.predict(X) for t in self.trees[3 * h:3 * h + 3]], axis=1)
            q = np.sort(q, axis=1) + np.array([-self.widen[h], 0.0, self.widen[h]])
            out[:, h] = np.sort(q, axis=1) * (vol * np.sqrt(h + 1))[:, None]
        return out


def simple_range(vol: np.ndarray) -> np.ndarray:
    """견줄 상대: 전일 종가 ± 변동성 × √h"""
    width = vol[:, None] * np.sqrt(np.arange(1, HORIZON + 1)) * Z80
    return np.stack([-width, np.zeros_like(width), width], axis=2)


def _range_rows(fold, name, r, lab):
    i = fold.pick(r, name)
    return i[np.isfinite(lab.path[i]).all(axis=1) & np.isfinite(r.vol[i])]


def fit_ranges(fold: Fold, r: Rows, lab: Labels) -> RangeModel:
    fit, stop, cal = (_range_rows(fold, n, r, lab) for n in ("fit", "stop", "calib"))
    trees, widen = [], []
    for h in range(HORIZON):
        scaled = lab.path[:, h] / (r.vol * np.sqrt(h + 1))
        got = []
        for a in QUANTILES:
            data = [(r.X[i], scaled[i], day_weights(r.t[i])) for i in (fit, stop)]
            got.append(Trees(NAMES, _boost({"objective": "quantile", "alpha": a, **TREE}, NAMES, *data, SEEDS[:1])))
        q = np.sort(np.stack([t.predict(r.X[cal]) for t in got], axis=1), axis=1)
        miss = np.maximum(q[:, 0] - scaled[cal], scaled[cal] - q[:, 2])   # 0보다 크면 범위를 벗어난 만큼
        widen.append(weighted_quantile(miss, day_weights(r.t[cal]), QUANTILES[2] - QUANTILES[0]))
        trees += got
    return RangeModel(trees, widen)


def weighted_quantile(v, w, q: float) -> float:
    o = np.argsort(v, kind="stable")
    at = np.cumsum(w[o]) / w.sum()
    return float(v[o][min(np.searchsorted(at, q), len(v) - 1)])


def pinball(q: np.ndarray, y: np.ndarray) -> np.ndarray:
    """행마다 다섯 날과 세 분위의 평균 오차"""
    a = np.array(QUANTILES)
    e = y[:, :, None] - q
    return np.maximum(a * e, (a - 1) * e).mean(axis=(1, 2))


# ───────────── 파일로 저장 ─────────────
def dump(model) -> dict:
    if isinstance(model, Logistic):
        return {"kind": "logit", "columns": model.columns, "coef": model.coef.tolist(), "intercept": model.intercept}
    if isinstance(model, Trees):
        return {"kind": "gbm", "columns": list(model.columns), "boosters": [b.model_to_string() for b in model.boosters]}
    if isinstance(model, Average):
        return {"kind": "avg", "parts": [dump(p) for p in model.parts]}
    if isinstance(model, RangeModel):
        return {"kind": "range", "trees": [dump(t) for t in model.trees], "widen": model.widen}
    if isinstance(model, InputRef):
        return {"kind": "inputs", **asdict(model)}
    return asdict(model)


def restore(d: dict):
    kind = d.get("kind")
    if kind == "logit":
        return Logistic(d["columns"], np.array(d["coef"]), d["intercept"])
    if kind == "gbm":
        return Trees(d["columns"], [lgb.Booster(model_str=s) for s in d["boosters"]])
    if kind == "avg":
        return Average([restore(p) for p in d["parts"]])
    if kind == "range":
        return RangeModel([restore(t) for t in d["trees"]], d["widen"])
    if kind == "inputs":
        return InputRef(d["edges"], d["share"], d["limits"])
    return Calibration(**d)


def to_bytes(models: dict) -> bytes:
    return json.dumps({k: dump(v) for k, v in models.items()}, ensure_ascii=False, sort_keys=True).encode()


def from_bytes(data: bytes) -> dict:
    return {k: restore(v) for k, v in json.loads(data).items()}
