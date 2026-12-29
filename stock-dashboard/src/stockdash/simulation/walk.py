"""과거 시점 이동. 기준일마다 그날까지의 자료로 학습한 모델로 예측한다. 모델은 정한 간격마다 다시 학습한다."""

import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..brain.data import by_day_rank
from ..model import learn
from ..model.dataset import day_weights
from ..model.rules import COST
from . import dataset, predictor
from .config import LEARNED, Plan
from .dataset import World
from .timeline import Block, Timeline

VOL = "VOL"                    # 급등을 견줄 상대: 변동성이 큰 순서
STEP_H = 5                     # 변수 제거와 매매에 쓰는 예측 기간


@dataclass
class Pred:
    """예측 하나. 모델 → 예측 기준일의 행마다의 값"""
    score: dict[str, np.ndarray] = field(default_factory=dict)     # 그날 안에서 줄을 세우는 값
    prob: dict[str, np.ndarray] = field(default_factory=dict)      # 맞춘 확률. 수익률 모델은 비용을 뺀 기대 수익률
    miss: list[int] = field(default_factory=list)                  # 학습하지 못한 묶음


@dataclass
class Walk:
    """한 실험의 계산. 묶음 하나를 마칠 때마다 저장해 중간에 꺼져도 이어 간다."""
    w: World
    plan: Plan
    time: Timeline
    folder: Path | None = None
    tick: Callable[[str], None] = lambda _: None

    def __post_init__(self):
        self.at = self.w.rows(self.time.points)
        self.t = self.w.t[self.at]
        self.grid = np.isin(self.w.t, self.time.train_days(self.plan.thin, self.plan.horizons))
        self.learned = [m for m in self.plan.models if m in LEARNED]
        self.gain: dict[str, np.ndarray] = {}      # 예측 → LightGBM이 입력마다 얻은 몫의 합

    # ───────────── 무엇을 배우는지 ─────────────
    def target(self, task: str) -> tuple[np.ndarray, int, bool]:
        """(정답, 기간, 확률인지)"""
        kind, _, x = task.partition(":")
        if kind == "level":
            return self.w.level[x], dataset.LEVELS[x][1], True
        if kind == "ret":
            h = int(x)
            with np.errstate(invalid="ignore", divide="ignore"):
                y = np.clip(self.w.ret[h] / (self.w.vol * np.sqrt(h)), -5, 5)
            return np.where(np.isfinite(y), y, np.nan), h, False
        h = STEP_H if kind == "step" else int(x)
        return self.w.up(h), h, True

    def tasks(self) -> list[str]:
        p = self.plan
        return ([f"up:{h}" for h in p.horizons] + ([f"ret:{h}" for h in p.horizons] if p.returns else []) + ([f"level:{k}" for k in dataset.LEVELS] if p.surge else [])
                + ([f"step:{k}" for k, *_ in dataset.STEPS] if p.ablation else []))

    def part(self, block: Block, name: str, y: np.ndarray, h: int) -> np.ndarray:
        """구간의 행 번호. 정답은 구간의 끝에서 h거래일 뒤까지 나오고, 그날은 예측 기준일보다 늦지 않다."""
        a, b = block.parts(h, self.time.first, self.plan.train_years)[name]
        return np.flatnonzero(self.grid & (self.w.t >= a) & (self.w.t <= b) & np.isfinite(y))

    # ───────────── 예측 ─────────────
    def run(self, task: str) -> Pred:
        y, h, prob = self.target(task)
        cols = dataset.columns(self.w.names, next(r for k, _, r in dataset.STEPS if k == task[5:])) if task.startswith("step:") else list(range(len(self.w.names)))
        models = ["M5"] if task.startswith("step:") else [m for m in self.plan.models if m != "M9"] + ([VOL] if task.startswith("level:") else [])
        if not prob:
            models = [m for m in models if m != "M1"]
        out = Pred({m: np.full(len(self.at), np.nan) for m in models}, {m: np.full(len(self.at), np.nan) for m in models})
        for block in self.time.blocks:
            here = np.flatnonzero((self.t >= block.points[0]) & (self.t <= block.points[-1]))
            got = self._saved(task, block)
            if got is None:
                got = self._block(task, block, y, h, prob, cols, models, self.at[here])
                self._save(task, block, got)
            if "gain" in got:
                self.gain[task] = self.gain.get(task, 0.0) + got["gain"]
            for m in models:
                if f"s:{m}" in got:
                    out.score[m][here], out.prob[m][here] = got[f"s:{m}"], got[f"p:{m}"]
                elif block.no not in out.miss:
                    out.miss.append(block.no)
            self.tick(task)
        if "M9" in self.plan.models and not task.startswith("step:"):
            out.score["M9"] = np.mean([by_day_rank(out.score[m], self.t) for m in self.learned], axis=0)
            out.prob["M9"] = np.mean([out.prob[m] for m in self.learned], axis=0)
        return out

    def _block(self, task, block, y, h, prob, cols, models, use) -> dict[str, np.ndarray]:
        w, (fit, stop, cal) = self.w, (self.part(block, n, y, h) for n in ("fit", "stop", "calib"))
        if min(len(fit), len(stop), len(cal)) < 200 or (prob and min(y[fit].mean(), y[stop].mean(), y[cal].mean()) <= 0):
            return {}                                  # 배울 것이 모자라면 비워 두고 채점에서 뺀다
        weights = [day_weights(w.t[i]) for i in (fit, stop, cal)]
        rng = np.random.default_rng([self.plan.seed, block.no, zlib.crc32(task.encode())])
        X, out = w.X[:, cols] if len(cols) < w.X.shape[1] else w.X, {}
        size = None if prob else w.vol[use] * np.sqrt(h)
        for m in models:
            if m == "M0":
                raw = rng.random(len(use))
                p = np.full(len(use), np.average(y[fit], weights=weights[0]) if prob else np.average(w.ret[h][fit], weights=weights[0]) - COST)
            elif m in ("M1", VOL):
                rank = np.nan_to_num(w.X[:, w.names.index("ret_20" if m == "M1" else "vol_20")])
                raw = rank[use]
                p = self._calibrated(learn.sigmoid(rank[fit]), y[fit], weights[0], learn.sigmoid(rank[cal]), y[cal], weights[2], learn.sigmoid(raw))
            else:
                f = predictor.fit(m, prob, (X[fit], y[fit], weights[0]), (X[stop], y[stop], weights[1]), self.plan.thin, self.plan.seed)
                raw = np.asarray(f(X[use]), dtype=float)
                p = self._calibrated(f(X[fit]), y[fit], weights[0], f(X[cal]), y[cal], weights[2], raw) if prob else raw * size - COST
                raw = raw if prob else raw * size
                if hasattr(f, "gain"):
                    out["gain"] = f.gain.astype(np.float64)
            out[f"s:{m}"], out[f"p:{m}"] = raw.astype(np.float32), p.astype(np.float32)
        return out

    @staticmethod
    def _calibrated(raw_fit, y_fit, w_fit, raw_cal, y_cal, w_cal, raw) -> np.ndarray:
        return learn.calibrate_prob(raw_fit, y_fit, w_fit, raw_cal, y_cal, w_cal).prob(raw)

    # ───────────── 이어 가기 ─────────────
    def _file(self, task: str, block: Block) -> Path | None:
        return self.folder and self.folder / f"{task.replace(':', '_')}-{block.no}.npz"

    def _saved(self, task, block) -> dict | None:
        f = self._file(task, block)
        if f is None or not f.is_file():
            return None
        with np.load(f, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}

    def _save(self, task, block, got) -> None:
        f = self._file(task, block)
        if f is not None:
            f.parent.mkdir(parents=True, exist_ok=True)
            half = f.with_suffix(".part.npz")          # 쓰다가 꺼져도 반쪽짜리가 남지 않게
            np.savez(half, **got)
            half.replace(f)
