"""급등 모델과 급락 모델. 등록 → 실행 → 판정 순서를 지키고, 합격한 모델의 확률만 화면에 나간다.

많이 움직이는 종목은 급등도 급락도 잦다. 그래서 변동성이 큰 순서로 고르기만 해도 급등을 꽤 맞힌다. 모델은 그것보다 나아야 한다.
"""

import hashlib
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from .. import cal, db
from ..model import judge, learn, trials
from ..model.dataset import Fold, day_weights, fold, half, halves
from ..model.features import Rows, _lag, _roll
from ..model.rules import COST
from ..parse import payload_hash
from ..screen import exam, fields
from ..screen.exam import Cube
from . import watch
from .cases import DOWN, TARGETS, UP, Outcomes, is_flag, level, name_of, usable
from .exits import range_of
from .view import winners

TRIALS = [(target, kind) for target in (UP, DOWN) for kind in ("logit", "gbm")]
VALID = trials.VALID
MIN_T, MIN_FOLDS, MAX_MISS, LEVEL = 2.0, 0.6, 0.25, 0.05
RULES = {"t": MIN_T, "folds": MIN_FOLDS, "miss": MAX_MISS, "level": LEVEL}
SHOWN = 10                     # 화면에 적는 후보
CALM = 0.8                     # 급락 확률이 그날 상위 20%인 종목을 뺐을 때의 성적도 함께 낸다


def recipe(target: str, kind: str, columns: list[str], valid=VALID, seeds=learn.SEEDS) -> dict:
    g = TARGETS[target]
    return {"target": target, "h": g.h, "move": g.move, "model": kind, "columns": columns, "valid": list(valid), "cost": COST, "judge": RULES,
            "logit": {"C": learn.LOGIT_C}, "gbm": {**learn.TREE, "trees": learn.MAX_TREES, "patience": learn.PATIENCE, "seeds": list(seeds)}}


def same(row: dict, columns: list[str]) -> bool:
    """등록할 때의 설정과 지금 코드의 설정이 같은지"""
    r = row["recipe"]
    return payload_hash(recipe(row["target"], row["kind"], columns, r["valid"], r["gbm"]["seeds"])) == row["recipe_hash"]


# ───────────── 입력 ─────────────
def inputs(c: Cube) -> tuple[list[str], np.ndarray]:
    """행마다의 입력. 숫자는 그날 순위(−0.5~0.5), 사건은 지난 거래일, 시장은 그날 모두 같은 값이다."""
    t, names, cols = c.parts["t"], [], []
    for k in usable(c):
        if fields.FIELD[k].kind == "since":
            v = np.minimum(c.parts[f"f:{k}"], 60) / 60 - 0.5
        else:
            v = level(c, k) - (0 if is_flag(k) else 0.5)
        names.append(k)
        cols.append(v.astype(np.float32))
    kospi = c.parts["kospi"][:, None]
    for k, v in (("mkt_ret_20", kospi / _lag(kospi, 20) - 1), ("mkt_vol_20", _roll(kospi / _lag(kospi) - 1, 20, "std"))):
        z = (v - _roll(v, 250, "mean", 20)) / _roll(v, 250, "std", 20)
        names.append(k)
        cols.append(z[t, 0].astype(np.float32))
    return [*names, "is_kosdaq"], np.column_stack([*cols, c.parts["f:market"] - 0.5]).astype(np.float32)


def label(name: str) -> str:
    return {"mkt_ret_20": "코스피 20일 수익률", "mkt_vol_20": "코스피 변동성", "is_kosdaq": "코스닥 여부"}.get(name) or name_of(name)


class Data:
    def __init__(self, c: Cube, o: Outcomes):
        self.c, self.o = c, o
        self.names, X = inputs(c)
        self.rows = Rows(c.parts["t"], c.parts["col"], X, c.parts["f:vol_20"])
        self.days = pd.DatetimeIndex(c.info["days"])

    def part(self, f: Fold, name: str, y: np.ndarray) -> tuple:
        i = f.pick(self.rows, name)
        i = i[np.isfinite(y[i])]
        return i, self.rows.X[i], y[i], day_weights(self.rows.t[i])

    def fit(self, f: Fold, kind: str, y: np.ndarray, seeds=learn.SEEDS):
        """(모델, 보정)"""
        columns = list(range(len(self.names)))
        (_, X, yy, w), stop = self.part(f, "fit", y), self.part(f, "stop", y)
        m = learn.fit_logistic(columns, X, yy, w) if kind == "logit" else learn.fit_trees(columns, (X, yy, w), stop[1:], seeds)
        _, Xc, yc, wc = self.part(f, "calib", y)
        return m, learn.calibrate_prob(m.predict(X), yy, w, m.predict(Xc), yc, wc)


# ───────────── 등록 ─────────────
def shuffled_gain(d: Data, f: Fold) -> float:
    """날짜 안에서 정답을 섞어 학습한 모델이 보정 구간에서 고른 상위 10개의 t값. 0에 가까워야 한다."""
    y, t = d.o.y[UP].copy(), d.rows.t
    ok = np.flatnonzero(np.isfinite(y))
    y[ok] = y[ok[np.lexsort((np.random.default_rng(0).random(len(ok)), t[ok]))]]
    m, _ = d.fit(f, "gbm", y, learn.SEEDS[:1])
    i = f.pick(d.rows, "calib")
    return judge.newey_west_t(np.diff(top_rates(t[i], m.predict(d.rows.X[i]), d.o.y[UP][i], 10), axis=0)[0])


def register(conn, d: Data, valid=VALID, seeds=learn.SEEDS) -> list[dict]:
    """네 실험을 한꺼번에 등록한다. 연구 결과를 보기 전이어야 한다."""
    if not conn.execute("SELECT EXISTS (SELECT 1 FROM trial_log) AS x").fetchone()["x"]:
        raise RuntimeError("5거래일 예측 모델의 실험을 먼저 등록하세요 (`stockdash trials register`). 같은 기간의 결과를 미리 보게 되기 때문입니다")
    old = conn.execute("SELECT * FROM surge_trial ORDER BY trial_no").fetchall()
    if old:
        return old
    name, *span = halves(*valid)[0]
    t = shuffled_gain(d, fold(d.days, name, *span))
    if abs(t) >= 3:
        raise RuntimeError(f"정답을 섞었는데도 맞힙니다 (t = {t:.1f}). 입력에 나중 정보가 섞였는지 확인하세요")
    with conn.transaction():
        for target, kind in TRIALS:
            r = recipe(target, kind, d.names, valid, seeds)
            conn.execute("INSERT INTO surge_trial (target, kind, recipe, recipe_hash, checks) VALUES (%s, %s, %s, %s, %s)", (target, kind, Jsonb(r), payload_hash(r), Jsonb({"shuffle_t": t})))
    return conn.execute("SELECT * FROM surge_trial ORDER BY trial_no").fetchall()


# ───────────── 성적 ─────────────
def top_rates(t: np.ndarray, score: np.ndarray, y: np.ndarray, k: int) -> np.ndarray:
    """날마다 (대상 종목 평균, 점수가 높은 k개의 평균)"""
    order = np.lexsort((-score, t))
    t, y = t[order], y[order]
    ok = np.isfinite(y)
    first = watch.first_of_day(t, k)
    df = pd.DataFrame({"all": np.where(ok, y, np.nan), "top": np.where(ok & first, y, np.nan)}).groupby(t).mean().dropna()
    return df.to_numpy().T


def average_precision(score: np.ndarray, y: np.ndarray) -> float:
    """PR-AUC. 아무렇게나 고르면 평소 발생률과 같다."""
    y = y[np.argsort(-score, kind="stable")]
    return float((np.cumsum(y) / np.arange(1, len(y) + 1) * y).sum() / max(y.sum(), 1))


def basket(d: Data, i: np.ndarray, score: np.ndarray, n: int = 5) -> dict:
    """날마다 점수가 높은 n개를 다음 거래일 시가에 사서 5거래일째 종가에 판 성적"""
    c, t = d.c, d.rows.t[i]
    order = np.lexsort((-score, t))
    i = i[order][watch.first_of_day(t[order], n)]
    r, t, col = d.o.ret[5][i].astype(float), d.rows.t[i], d.rows.col[i]
    ok = np.isfinite(r)
    i, r, t, col = i[ok], r[ok], t[ok], col[ok]
    if len(r) < exam.LEAST:
        return {"n": len(r)}
    y = r - c.parts["u:path"][5, t]
    got = exam.judge(y, t, 5) or (None, None)
    high, low = range_of(c, t, col, d.o.buy[i])
    # 자금을 다섯으로 나눠 하루에 하나씩 굴린 것으로 치고 하루 수익률을 만든다
    held = np.stack([np.ones(len(t)), *(c.parts["close"][t + h, col] / d.o.buy[i] for h in range(1, 6))])
    daily = np.zeros(c.T)
    for h in range(1, 6):
        step = pd.Series(held[h] - held[h - 1]).groupby(t + h).mean()
        daily[step.index] += step.to_numpy() / 5
    paid = np.unique(t)
    daily[paid + 1] -= COST / 5
    worth = np.cumprod(1 + daily[paid[0] + 1:paid[-1] + 6])
    up = held[1:] >= 1 + TARGETS[UP].move - 1e-6
    hit = up.any(axis=0)
    return {"n": len(r), "net": r.mean() - COST, "b": y.mean(), "se": got[0], "p": got[1], "win": (r > COST).mean(), "high": high.mean(), "low": low.mean(),
            "fell": np.nanmean(d.o.y[DOWN][i]), "lead": (up.argmax(axis=0)[hit] + 1).mean() if hit.any() else None, "mdd": float((worth / np.maximum.accumulate(np.maximum(worth, 1)) - 1).min()), "total": float(worth[-1] - 1)}


def measure(d: Data, target: str, parts: list[dict]) -> dict:
    t, i, prob, base = (np.concatenate([p[k] for p in parts]) for k in ("t", "i", "prob", "base"))
    y, vol = d.o.y[target][i], np.nan_to_num(d.rows.vol[i])
    ok = np.isfinite(y)
    usual, top = top_rates(t, prob, y, 10)
    risky = top_rates(t, vol, y, 10)[1]
    model, plain = judge.brier(t[ok], prob[ok], base[ok], y[ok])
    tens = judge.deciles(t[ok], prob[ok], y[ok])
    out = {"days": len(usual), "usual": usual.mean(), "p5": top_rates(t, prob, y, 5)[1].mean(), "p10": top.mean(), "lift10": top.mean() / max(usual.mean(), 1e-12),
           "vol10": risky.mean(), "t": judge.newey_west_t(top - usual), "t_vol": judge.newey_west_t(top - risky) if np.any(top != risky) else 0.0,
           "recall10": float(np.nansum(y[best_rows(t, prob, 10)]) / max(np.nansum(y), 1)), "ap": average_precision(prob[ok], y[ok]), "brier": model, "brier_base": plain, "deciles": tens,
           "folds": [{"name": p["name"], "lift": float(b.mean() / max(a.mean(), 1e-12)), "days": len(a), "calib": p["calib"]}
                     for p in parts for a, b in [top_rates(p["t"], p["prob"], d.o.y[target][p["i"]], 10)]]}
    checks = [{"id": "brier", "value": 1 - model / plain, "need": 0.0, "ok": model < plain}, {"id": "t", "value": out["t"], "need": MIN_T, "ok": out["t"] >= MIN_T},
              {"id": "vol", "value": out["t_vol"], "need": MIN_T, "ok": out["t_vol"] >= MIN_T}]
    up = float(np.mean([f["lift"] > 1 for f in out["folds"]]))
    miss = abs(tens[-1]["pred"] / max(tens[-1]["real"], 1e-12) - 1)
    checks += [{"id": "folds", "value": up, "need": MIN_FOLDS, "ok": up >= MIN_FOLDS - 1e-9}, {"id": "miss", "value": miss, "need": MAX_MISS, "ok": miss <= MAX_MISS}]
    if target == UP:
        got = out["top5"] = basket(d, i, prob)
        good = got.get("p") is not None and got["net"] > 0 and got["b"] > 0 and got["p"] < LEVEL / 2      # 급등 실험이 둘이다
        checks.append({"id": "net", "value": got.get("net"), "need": 0.0, "p": got.get("p"), "ok": bool(good)})
    return out | {"checks": checks, "passed": all(k["ok"] for k in checks)}


def best_rows(t: np.ndarray, score: np.ndarray, k: int) -> np.ndarray:
    """날마다 점수가 높은 k개의 자리"""
    order = np.lexsort((-score, t))
    return order[watch.first_of_day(t[order], k)]


def run(conn, d: Data, need: date | None) -> list[dict]:
    """등록한 네 실험을 같은 자료로 한꺼번에 돌린다. 하나씩 보면서 멈출 수 없다."""
    rows = conn.execute("SELECT t.*, r.metrics IS NOT NULL AS done FROM surge_trial t LEFT JOIN surge_result r USING (trial_no) ORDER BY trial_no").fetchall()
    if not rows:
        raise RuntimeError("등록한 실험이 없습니다. `stockdash surge register`를 먼저 실행하세요")
    if any(r["done"] for r in rows):
        raise RuntimeError("이미 실행했습니다. 같은 기간의 성적을 다시 재지 않습니다")
    valid, seeds = rows[0]["recipe"]["valid"], rows[0]["recipe"]["gbm"]["seeds"]
    for r in rows:
        if not same(r, d.names):
            raise RuntimeError(f"{r['trial_no']}번 실험을 등록한 뒤 설정이나 입력이 바뀌었습니다. 등록할 때의 것으로 되돌리세요")
    if need and d.days[-1].date() < need:
        raise RuntimeError(f"검증 구간의 마지막 정답이 나오려면 {need}까지의 자료가 필요합니다. 지금은 {d.days[-1]:%Y-%m-%d}까지 있습니다")
    folds, kept, out = [fold(d.days, *h) for h in halves(*valid)], {}, []
    with db.lock(conn, "surge_trials"):
        for r in rows:
            parts = []
            for f in folds:
                m, calib = d.fit(f, r["kind"], d.o.y[r["target"]], seeds)
                i = f.pick(d.rows, "use")
                raw = m.predict(d.rows.X[i])
                parts.append({"name": f.name, "i": i, "t": d.rows.t[i], "prob": calib.prob(raw), "base": np.full(len(i), calib.base), "calib": asdict(calib)})
            kept[r["target"], r["kind"]] = parts
            out.append(measure(d, r["target"], parts))
        for r, m in zip(rows, out, strict=True):
            if r["target"] == UP:              # 급락 위험이 큰 종목을 빼면 나아지는지. 판정에는 넣지 않는다
                i, p, q, t = (np.concatenate([x[k] for x in kept[side, r["kind"]]]) for side, k in ((UP, "i"), (UP, "prob"), (DOWN, "prob"), (UP, "t")))
                risk = pd.Series(q).groupby(t).rank(pct=True).to_numpy()
                m["calm5"] = basket(d, i[risk < CALM], p[risk < CALM])
        with conn.transaction():
            for r, m in zip(rows, out, strict=True):
                conn.execute("INSERT INTO surge_result (trial_no, as_of, passed, metrics) VALUES (%s, %s, %s, %s)", (r["trial_no"], d.c.day(-1), m["passed"], Jsonb(exam.tidy(m))))
    return out


# ───────────── 날마다 ─────────────
def current(conn, d: Data, win: dict, day: date, folder: Path) -> tuple:
    """이번 반기에 쓸 모델. 없으면 지금 학습해 둔다. 반기가 시작되기 전 자료로만 학습하므로 언제 학습해도 같다."""
    name, start, end = half(day.year, day.month > 6)
    row = conn.execute("SELECT * FROM surge_model WHERE trial_no = %s AND half = %s", (win["trial_no"], name)).fetchone()
    if row is None:
        if not same(win, d.names):
            raise RuntimeError("합격한 실험과 지금 코드의 설정이나 입력이 다릅니다. 바꾼 방법은 새 실험으로 등록해야 합니다")
        m, calib = d.fit(fold(d.days, name, start, end), win["kind"], d.o.y[win["target"]], win["recipe"]["gbm"]["seeds"])
        body = learn.to_bytes({"model": m, "calib": calib})
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"surge-{win['trial_no']}-{name}.json"
        path.write_bytes(body)
        row = conn.execute("INSERT INTO surge_model (trial_no, half, as_of, file_path, sha256) VALUES (%s, %s, %s, %s, %s) RETURNING *",
                           (win["trial_no"], name, d.c.day(-1), str(path), hashlib.sha256(body).hexdigest())).fetchone()
    body = Path(row["file_path"]).read_bytes()
    if hashlib.sha256(body).hexdigest() != row["sha256"]:
        raise RuntimeError(f"{row['file_path']} 파일이 저장할 때와 다릅니다. 쓰지 않습니다")
    got = learn.from_bytes(body)
    return got["model"], got["calib"]


def predict(conn, d: Data, folder: Path) -> dict[str, tuple[np.ndarray, list[dict]]]:
    """합격한 모델이 있으면 오늘의 확률. 급등 모델이 없으면 후보를 만들지 않는다."""
    win = winners(conn)
    if UP not in win:
        return {}
    day = cal.next_open(conn, date.fromisoformat(d.c.day(-1)))
    now = np.flatnonzero(d.rows.t == d.c.T - 1)
    X, prob, why = d.rows.X[now], {}, None
    for k, w in win.items():
        m, calib = current(conn, d, w, day, folder)
        raw = m.predict(X)
        prob[k] = calib.prob(raw)
        if k == UP:
            why = learn.reasons([label(n) for n in d.names], m.explain(X), raw, calib, 4)
            usual = calib.base
    best = np.argsort(-prob[UP], kind="stable")[:SHOWN]
    extra = [{"up": float(prob[UP][j]), "down": float(prob[DOWN][j]) if DOWN in prob else None, "usual": usual, "why": why[j][0], "rest": why[j][1]} for j in best]
    return {watch.MODEL: (now[best], exam.tidy(extra))}
