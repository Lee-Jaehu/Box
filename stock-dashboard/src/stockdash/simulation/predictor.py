"""모델마다 같은 약속: 학습 자료를 받아 '입력 → 점수'인 함수를 돌려준다. 점수가 클수록 오를 것으로 본다.

확률 모델과 수익률 모델은 따로 학습한다. 크기를 정하는 값은 모두 처음부터 고정하고, 결과를 보고 고르지 않는다.
"""

import os

import lightgbm as lgb
import numpy as np

from ..model import learn

THREADS = max(1, min((os.cpu_count() or 1) - 1, 8))     # 하나는 다른 프로그램 몫으로 남긴다
TREES, PATIENCE, BINS = 300, 30, 63    # 입력이 순위라 63칸으로 나눠도 거의 잃지 않고 몇 배 빨라진다
RECIPE = {"M2": {"C": learn.LOGIT_C}, "M3": {"trees": 100, "depth": 8, "max_samples": 0.3},
          "M4": {"eta": 0.1, "max_depth": 5, "subsample": 0.7, "colsample_bytree": 0.7, "lambda": 10, "max_bin": BINS},
          "M5": {**learn.TREE, "learning_rate": 0.1, "max_bin": BINS}, "M6": {"learning_rate": 0.1, "depth": 5, "l2_leaf_reg": 10, "subsample": 0.7, "border_count": BINS}}


def leaf(n: int, thin: int) -> int:
    """잎 하나의 최소 행. 공식 모델의 2,000행을 솎은 만큼 줄이고, 종목이 적은 시장에서는 더 줄인다."""
    return int(np.clip(n // 200, 20, 2000 // thin))


def fit(kind: str, prob: bool, train: tuple, stop: tuple, thin: int, seed: int):
    """train과 stop은 (X, y, 가중치). prob이면 y는 0과 1이다."""
    (X, y, w), small = train, leaf(len(train[0]), thin)
    columns = list(range(X.shape[1]))
    if kind == "M2":
        return learn.fit_logistic(columns, X, y, w).predict if prob else _ridge(X, y, w)
    if kind == "M3":
        from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
        r = RECIPE["M3"]
        m = (RandomForestClassifier if prob else RandomForestRegressor)(
            r["trees"], max_depth=r["depth"], min_samples_leaf=small, max_features="sqrt", max_samples=r["max_samples"], n_jobs=THREADS, random_state=seed).fit(X, y, w)
        return (lambda x: m.predict_proba(x)[:, 1]) if prob else m.predict
    if kind == "M4":
        import xgboost as xgb
        b = xgb.train({"objective": "binary:logistic" if prob else "reg:squarederror", "min_child_weight": small * (0.25 if prob else 1), "tree_method": "hist",
                       "nthread": THREADS, "seed": seed, "verbosity": 0, **RECIPE["M4"]},
                      xgb.DMatrix(X, y, weight=w), TREES, evals=[(xgb.DMatrix(stop[0], stop[1], weight=stop[2]), "stop")], early_stopping_rounds=PATIENCE, verbose_eval=False)
        return lambda x: b.predict(xgb.DMatrix(x), iteration_range=(0, b.best_iteration + 1)).astype(float)
    if kind == "M5":
        return _lightgbm({"objective": "binary" if prob else "regression", **RECIPE["M5"], "min_data_in_leaf": small, "seed": seed, "num_threads": THREADS,
                          "verbosity": -1, "deterministic": True, "force_row_wise": True}, train, stop)
    if kind == "M6":
        import catboost as cb
        r = RECIPE["M6"]
        m = (cb.CatBoostClassifier if prob else cb.CatBoostRegressor)(iterations=TREES, od_type="Iter", od_wait=PATIENCE, bootstrap_type="Bernoulli", thread_count=THREADS,
                                                                     random_seed=seed, verbose=False, allow_writing_files=False, **r)
        m.fit(cb.Pool(X, y, weight=w), eval_set=cb.Pool(stop[0], stop[1], weight=stop[2]))
        return (lambda x: m.predict_proba(x)[:, 1]) if prob else m.predict
    raise ValueError(kind)


def _lightgbm(params: dict, train: tuple, stop: tuple):
    data = lgb.Dataset(train[0], train[1], weight=train[2], params=params)
    b = lgb.train(params, data, TREES, valid_sets=[lgb.Dataset(stop[0], stop[1], weight=stop[2], reference=data)], callbacks=[lgb.early_stopping(PATIENCE, verbose=False)])

    def score(x):
        return b.predict(x, num_iteration=b.best_iteration, num_threads=THREADS)
    score.gain = b.feature_importance("gain", b.best_iteration)
    return score


def _ridge(X, y, w):
    """수익률을 배우는 선형 모델. 로지스틱 회귀와 같은 벌점을 준다."""
    design = lambda x: np.hstack([np.nan_to_num(x.astype(np.float64)), np.isnan(x)])
    A, mean = design(X), np.average(y, weights=w)
    at = np.average(A, axis=0, weights=w)
    A = A - at
    beta = np.linalg.solve((A * w[:, None]).T @ A + np.eye(A.shape[1]) / learn.LOGIT_C, (A * w[:, None]).T @ (y - mean))
    return lambda x: (design(x) - at) @ beta + mean
