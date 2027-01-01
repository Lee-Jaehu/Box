"""실험 6번: 점검 → 등록 → 실행 → 판정. 여기를 거치지 않고는 검증 구간의 성적을 볼 수 없다."""

import logging
import subprocess
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
from psycopg.types.json import Jsonb

from .. import cal, db
from ..collect import decided
from ..config import ROOT
from ..parse import payload_hash
from . import backtest, features, judge, learn, panel
from .dataset import Fold, Labels, data_hash, fold, half, halves, labels
from .features import KIND_TEXT, NAMES, SETS, Rows
from .panel import Panel
from .rules import (
    COST,
    FEE,
    HORIZON,
    MAX_HOLD,
    RULES_FILE,
    SLIPPAGE,
    STAGES,
    STOP_ATR,
    VALUE_SHARE,
    MarketRules,
)

log = logging.getLogger("stockdash")

VALID = ("2023H1", "2026H2")   # 검증 구간 8개
TRIALS = [(k, i) for k in ("logit", "gbm", "avg") for i in SETS]
HYPOTHESIS = {"logit": "가격과 거래의 단순한 관계만으로 5거래일 수익의 순위를 맞힐 수 있다",
              "gbm": "정보들이 섞여 내는 효과까지 배우면 단순한 모델보다 잘 맞힌다",
              "avg": "두 모델을 평균하면 한쪽의 실수가 줄어 더 안정적이다"}
MANY_SIGNALS = 5               # 확률 50% 이상이 하루 이만큼 나오면 매매 규칙을 다시 정한다


def recipe(kind: str, info: str) -> dict:
    """방법 전부. 하나라도 바꾸면 해시가 달라져 새 실험이 된다."""
    return {
        "model": kind, "info": info, "features": SETS[info],
        "label": {"horizon": HORIZON, "cost": COST}, "valid": list(VALID),
        "split": {"fit": 30, "stop": 3, "calib": 3, "gap": HORIZON, "gap_before_valid": MAX_HOLD},
        "logit": {"C": learn.LOGIT_C}, "gbm": {**learn.TREE, "trees": learn.MAX_TREES, "patience": learn.PATIENCE,
                                               "seeds": list(learn.SEEDS)},
        "rule": {"buy": "exp_net > 0", "off": "exp_gross <= 0", "stop_atr": STOP_ATR, "max_hold": MAX_HOLD,
                 "slippage": SLIPPAGE, "fee": FEE, "value_share": VALUE_SHARE,
                 "stages": {k: asdict(v) for k, v in STAGES.items()}},
        "universe": {"days": features.MIN_DAYS, "value": features.MIN_VALUE, "close": features.MIN_CLOSE},
        "judge": judge.RULES,
    }


class Data:
    """특징과 정답까지 만든 자료"""

    def __init__(self, p: Panel):
        self.p = p
        self.rows: Rows = features.build(p)
        self.lab: Labels = labels(p, self.rows)
        self.hash = data_hash(p, self.rows, self.lab)

    def fold(self, name: str) -> Fold:
        return fold(self.p.days, *half(int(name[:4]), name.endswith("H2")))


# ───────────── 1. 점검 ─────────────
def find_leaks(calc, p: Panel, t: int) -> list[str]:
    """t번째 날 뒤를 지우고 다시 계산해 값이 달라진 것의 이름"""
    full, cut = calc(p), calc(p.upto(t))
    return [k for k in full if not np.array_equal(full[k][:t + 1], cut[k], equal_nan=True)]


def calc_all(p: Panel) -> dict[str, np.ndarray]:
    ok = features.eligible(p)
    return {"대상 종목": ok.astype(float), **features.raw_features(p, ok), "ATR": features.atr(p)}


def same_from_db(conn, d: Data, t: int) -> list[str]:
    """DB에서 t번째 날까지만 읽어 만든 입력과 전체를 읽어 만든 입력이 같은지"""
    cut = features.build(small := panel.load(conn, d.p.days[t].date(), d.p.days[0].date()))
    mine = d.rows.t <= t
    keys = [(r.t[m], np.asarray(q.symbols)[r.col[m]]) for r, q, m in
            ((d.rows, d.p, mine), (cut, small, np.ones(len(cut.t), bool)))]
    if not (np.array_equal(keys[0][0], keys[1][0]) and np.array_equal(keys[0][1], keys[1][1])):
        return ["(행의 개수나 순서)"]
    return [n for j, n in enumerate(NAMES) if not np.array_equal(d.rows.X[mine][:, j], cut.X[:, j], equal_nan=True)]


def shuffled(d: Data, seed: int = 0) -> Labels:
    """날짜 안에서 정답을 종목끼리 섞는다."""
    rng, t = np.random.default_rng(seed), d.rows.t
    ok = np.flatnonzero(~np.isnan(d.lab.ret))
    to = np.lexsort((rng.random(len(ok)), t[ok]))          # 날짜 순서는 그대로, 안에서만 섞인다
    ret, y = d.lab.ret.copy(), d.lab.y.copy()
    ret[ok], y[ok] = d.lab.ret[ok[to]], d.lab.y[ok[to]]
    return Labels(ret, y, d.lab.path, d.lab.stopped)


def precheck(conn, d: Data) -> dict[str, dict]:
    """시험 1, 2, 5번과 매매 규칙 확인. 검증 구간은 보지 않는다."""
    first = d.fold(VALID[0])
    rng = np.random.default_rng(1)
    spots = sorted(rng.choice(np.arange(first.fit[0] + 200, len(d.p.days) - 30), 3, replace=False).tolist())
    leaks = {str(d.p.days[t].date()): find_leaks(calc_all, d.p, t) for t in spots}
    leaks["DB에서 다시 읽기"] = same_from_db(conn, d, spots[0])
    out = {"LEAK": {"passed": not any(leaks.values()), "detail": {"changed": leaks}}}

    r, cal_rows = d.rows, first.pick(d.rows, "calib")
    columns = SETS["가+나"]
    fake = shuffled(d)
    fit, stop = (learn.part(first, n, r, fake)[1:] for n in ("fit", "stop"))
    noise = learn.fit_trees(columns, fit, stop, learn.SEEDS[:1])
    ic = judge.daily_ic(r.t[cal_rows], noise.predict(r.X[cal_rows]), d.lab.ret[cal_rows]).to_numpy()
    t_value = judge.newey_west_t(ic)
    out["SHUFFLE"] = {"passed": abs(t_value) < 3, "detail": {"ic": float(ic.mean()), "t": t_value}}

    again = learn.fit_trees(columns, fit, stop, learn.SEEDS[:1])
    same = np.array_equal(noise.predict(r.X[cal_rows]), again.predict(r.X[cal_rows]))
    out["REPEAT"] = {"passed": same, "detail": {}}

    counts = {}
    for kind in ("logit", "gbm"):
        model = learn.fit_part(kind, "가+나", first, r, d.lab)
        raw = {n: model.predict(r.X[first.pick(r, n)]) for n in ("fit", "calib")}
        c = learn.calibrate_on(raw, first, r, d.lab)
        counts[KIND_TEXT[kind]] = float((c.prob(raw["calib"]) >= 0.5).sum() / len(np.unique(r.t[cal_rows])))
    out["RULE"] = {"passed": max(counts.values()) < MANY_SIGNALS, "detail": {"per_day": counts, "limit": MANY_SIGNALS}}
    for kind, v in out.items():
        save_check(conn, kind, v["passed"], v["detail"], d.hash)
    return out


def save_check(conn, kind, passed, detail, data) -> None:
    conn.execute("INSERT INTO model_check (kind, passed, detail, data_hash) VALUES (%s, %s, %s, %s)",
                 (kind, bool(passed), Jsonb(detail), data))


def last_checks(conn) -> dict[str, dict]:
    return {r["kind"]: r for r in conn.execute("SELECT DISTINCT ON (kind) * FROM model_check ORDER BY kind, id DESC")}


# ───────────── 2. 등록 ─────────────
def register(conn, keep_rule: str = "") -> list[int]:
    """실험의 번호를 한꺼번에 받는다. 점검을 통과하지 않았거나, 정한 개수와 다르면 거부한다."""
    checks = last_checks(conn)
    for kind, name in (("LEAK", "미래 정보 검사"), ("SHUFFLE", "가짜 정답 검사"), ("REPEAT", "재현 검사")):
        if kind not in checks or not checks[kind]["passed"]:
            raise RuntimeError(f"{name}를 통과해야 등록할 수 있습니다. `stockdash trials check`를 실행하세요")
    if not checks["RULE"]["passed"] and not keep_rule:
        raise RuntimeError(
            f"확률 50% 이상이 하루 평균 {max(checks['RULE']['detail']['per_day'].values()):.1f}개입니다. 초안의 확률 50% 규칙을 "
            "쓸지 다시 정하세요. 지금 규칙(비용 뺀 기대 > 0)을 그대로 쓰려면 --keep-rule '이유'를 붙입니다")
    # 몇 개를 할지는 결과를 보기 전에 자료 이력만 보고 정한다. 8개로 정했으면 6개만 먼저 돌려 볼 수 없다
    planned = decided(conn)
    if planned is None:
        raise RuntimeError("자료 이력 점검이 실패한 채로 남아 있습니다. `stockdash history`를 다시 실행하세요")
    if planned != len(TRIALS):
        raise RuntimeError(f"실험을 {planned}개로 정했습니다. 7·8번의 입력(수급, 환율·금리)을 만든 뒤 {planned}개를 한꺼번에 등록합니다")
    with conn.transaction():
        for kind, info in TRIALS:
            r = recipe(kind, info)
            text = f"{HYPOTHESIS[kind]} (정보 묶음 {info})" + (f". 규칙 유지: {keep_rule}" if keep_rule else "")
            conn.execute("INSERT INTO trial_log (recipe, recipe_hash, hypothesis) VALUES (%s, %s, %s) "
                         "ON CONFLICT (recipe_hash) DO NOTHING", (Jsonb(r), payload_hash(r), text))
    return [r["trial_no"] for r in registered(conn)]


def registered(conn) -> list[dict]:
    return conn.execute("SELECT l.*, r.metrics, r.finished_at FROM trial_log l LEFT JOIN trial_result r USING (trial_no) "
                        "ORDER BY trial_no").fetchall()


# ───────────── 3. 실행 ─────────────
def needed_day(conn) -> date:
    """마지막 검증일의 정답까지 나오는 날"""
    end = half(int(VALID[1][:4]), VALID[1].endswith("H2"))[2]
    last = cal.open_days(conn, date(end.year, end.month, 1), end)
    after = cal.open_days(conn, end, date(end.year + 1, 1, 31))
    after = [d for d in after if d > end]
    if not last or len(after) < HORIZON:
        raise cal.CalendarGap(f"{end} 앞뒤의 달력이 아직 없습니다")
    return after[HORIZON - 1]


def rules_hash() -> str:
    return payload_hash({"text": RULES_FILE.read_text("utf-8")})


def pinned(conn) -> Data:
    """처음 실행할 때 자료를 고정하고, 그 뒤로는 똑같은 자료만 쓴다."""
    row = conn.execute("SELECT * FROM trial_data").fetchone()
    if row:
        d = Data(panel.load(conn, row["last_day"], known_at=row["known_at"]))
        if d.hash != row["data_hash"] or rules_hash() != row["detail"]["market_rules"]:
            raise RuntimeError("처음 실행할 때와 자료가 다릅니다. 실험 6개는 같은 자료로만 견줄 수 있어 멈춥니다")
        return d
    need = needed_day(conn)
    have = conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE source = 'DATA_GO_KR'").fetchone()["d"]
    if have is None or have < need:
        raise RuntimeError(f"검증 구간의 마지막 정답이 나오려면 {need}까지의 공식 시세가 필요합니다. 지금은 {have}까지 있습니다. "
                           "일부만으로 먼저 실험하면 결과를 미리 보는 셈이라 막아 두었습니다")
    known = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    d = Data(panel.load(conn, need, known_at=known))
    conn.execute("INSERT INTO trial_data (last_day, known_at, data_hash, detail) VALUES (%s, %s, %s, %s)",
                 (need, known, d.hash, Jsonb({"rows": len(d.rows.t), "days": len(d.p.days),
                                              "stopped": int(d.lab.stopped.sum()), "notes": list(d.p.warnings), "market_rules": rules_hash()})))
    return d


class Runner:
    """실험을 실행한다. 학습한 부품은 파일로 남겨, 끊겨도 이어서 하고 5·6번은 1~4번의 것을 다시 쓴다."""

    def __init__(self, d: Data, folder: Path, fold_names: list[str] | None = None):
        self.d, self.folder = d, folder / d.hash[:16]
        self.folder.mkdir(parents=True, exist_ok=True)
        self.folds = [d.fold(n) for n in fold_names or [h[0] for h in halves(*VALID)]]
        self.rules = MarketRules()

    def part(self, kind: str, info: str, f: Fold):
        path = self.folder / f"{kind}-{len(SETS[info])}-{f.name}.json"
        if not path.exists():
            log.info("학습 %s %s %s", KIND_TEXT[kind], info, f.name)
            data = learn.to_bytes({"model": learn.fit_part(kind, info, f, self.d.rows, self.d.lab)})
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.rename(path)
        return learn.from_bytes(path.read_bytes())["model"]

    def model(self, kind: str, info: str, f: Fold):
        return learn.Average([self.part(k, info, f) for k in ("logit", "gbm")]) if kind == "avg" else self.part(kind, info, f)

    def run(self, kind: str, info: str) -> dict:
        r, lab, parts, shares = self.d.rows, self.d.lab, [], []
        for f in self.folds:
            m = self.model(kind, info, f)
            raw = {n: m.predict(r.X[f.pick(r, n)]) for n in ("fit", "calib", "use")}
            c = learn.calibrate_on(raw, f, r, lab)
            i = f.pick(r, "use")
            parts.append({"i": i, "raw": raw["use"], "prob": c.prob(raw["use"]), "base": np.full(len(i), c.base),
                          # b나 c가 0이면 그 반기에는 사지 않는다
                          "exp": c.exp_net(raw["use"], r.vol[i]), "quiet": np.full(len(i), c.b == 0 or c.c == 0),
                          "fold": f.name, "calib": asdict(c)})
            pick = i[np.linspace(0, len(i) - 1, min(3000, len(i))).astype(int)]
            shares.append(m.influence(r.X[pick]))
        return self._measure(parts, np.mean([s / max(s.sum(), 1e-12) for s in shares], axis=0), SETS[info])

    def _measure(self, parts, share, columns) -> dict:
        r, lab, p = self.d.rows, self.d.lab, self.d.p
        i, raw, prob, base, exp, quiet = (np.concatenate([x[k] for x in parts])
                                          for k in ("i", "raw", "prob", "base", "exp", "quiet"))
        ic = judge.daily_ic(r.t[i], raw, lab.ret[i])
        ok = ~np.isnan(lab.ret[i])
        model, plain = judge.brier(r.t[i][ok], prob[ok], base[ok], lab.y[i][ok])
        month = p.days[np.minimum(ic.index.to_numpy() + 1, len(p.days) - 1)].strftime("%Y-%m")
        folds = []
        for f, x in zip(self.folds, parts, strict=True):
            mine = ic[(ic.index + 1 >= f.use[0]) & (ic.index + 1 <= f.use[1])]
            folds.append({"name": f.name, "ic": float(mine.mean()), "days": len(mine), "calib": x["calib"]})
        use = (self.folds[0].use[0], self.folds[-1].use[1])

        def test(stage, **kw):
            return backtest.run(p, r.t[i], r.col[i], exp, quiet, use, STAGES[stage], self.rules, **kw)

        auto, small, slip2, zero = test("AUTO"), test("SMALL"), test("AUTO", slip_times=2.0), \
            test("AUTO", delisted_to_zero=True)

        def mean(x):
            return float(np.mean(x)) if len(x) else None

        return {
            "ic": float(ic.mean()), "ic_t": judge.newey_west_t(ic.to_numpy()), "brier": model, "brier_base": plain,
            "folds": folds, "months": [{"m": m, "ic": float(v)} for m, v in ic.groupby(month).mean().items()],
            "deciles": judge.deciles(r.t[i][ok], prob[ok], lab.y[i][ok]), "rows": int(ok.sum()),
            "influence": sorted(({"name": n, "share": float(s)} for n, s in zip(columns, share, strict=True)),
                                key=lambda v: -v["share"]),
            "first": str(p.days[use[0]].date()), "last": str(p.days[use[1]].date()),
            "returns": [round(float(v), 9) for v in auto.returns], "trips": len(auto.trips), "trip_mean": mean(auto.trips),
            "win_rate": mean(auto.trips > 0), "hold_mean": mean(auto.holds), "missed": auto.missed, "reasons": auto.reasons,
            "trip_mean_slip2": mean(slip2.trips), "trip_mean_zero": mean(zero.trips), "unsettled": auto.unsettled,
            "small": {"sharpe": judge.sharpe(small.returns) * judge.YEAR ** 0.5, "trips": len(small.trips),
                      "trip_mean": mean(small.trips)}}

    def ranges(self) -> dict:
        """가격 범위 모델이 단순한 범위보다 나은지. 주문에 쓰지 않으므로 실험에 넣지 않는다."""
        r, lab, inside, scores, days = self.d.rows, self.d.lab, [], [], []
        for f in self.folds:
            path = self.folder / f"range-{f.name}.json"
            if not path.exists():
                log.info("학습 가격 범위 %s", f.name)
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(learn.to_bytes({"model": learn.fit_ranges(f, r, lab)}))
                tmp.rename(path)
            i = f.pick(r, "use")
            i = i[np.isfinite(lab.path[i]).all(axis=1) & np.isfinite(r.vol[i])]
            q, plain = learn.from_bytes(path.read_bytes())["model"].predict(r.X[i], r.vol[i]), learn.simple_range(r.vol[i])
            y = lab.path[i]
            inside.append((y >= q[:, :, 0]) & (y <= q[:, :, 2]))
            scores.append(np.stack([learn.pinball(q, y), learn.pinball(plain, y)], axis=1))
            days.append(learn.day_weights(r.t[i]))
        w, s, hit = np.concatenate(days), np.concatenate(scores), np.concatenate(inside)
        by_day = np.average(hit, axis=0, weights=w)
        cover, loss = float(by_day.mean()), np.average(s, axis=0, weights=w)
        return {"passed": bool(0.75 <= cover <= 0.85 and loss[0] < loss[1]),
                "detail": {"cover": cover, "by_day": by_day.tolist(), "loss": float(loss[0]), "loss_simple": float(loss[1])}}


def run_all(conn, folder: Path) -> None:
    """남은 실험을 차례로 실행하고, 다 끝나면 판정한다."""
    rows = registered(conn)
    if not rows:
        raise RuntimeError("등록한 실험이 없습니다. `stockdash trials register`를 먼저 실행하세요")
    known = {payload_hash(recipe(*k)): k for k in TRIALS}
    left = [r for r in rows if r["metrics"] is None]
    for r in left:
        if r["recipe_hash"] not in known:
            raise RuntimeError(f"{r['trial_no']}번 실험을 등록한 뒤 코드의 설정이 바뀌었습니다. 등록할 때의 설정으로 되돌리세요")
    with db.lock(conn, "trials"):
        if left or "RANGE" not in last_checks(conn):
            d = pinned(conn)
            runner = Runner(d, folder)
            for r in left:
                m = runner.run(*known[r["recipe_hash"]])
                conn.execute("INSERT INTO trial_result (trial_no, status, metrics) VALUES (%s, 'DONE', %s)",
                             (r["trial_no"], Jsonb({**m, "data_hash": d.hash, "commit": commit()})))
                log.info("%s번 실험을 마쳤습니다", r["trial_no"])
            got = runner.ranges()
            save_check(conn, "RANGE", got["passed"], got["detail"], d.hash)
        save_verdict(conn)


def save_verdict(conn) -> dict:
    rows = registered(conn)
    if any(r["metrics"] is None for r in rows):
        raise RuntimeError("아직 끝나지 않은 실험이 있습니다")
    v = judge.judge({r["trial_no"]: r["metrics"] for r in rows}, len(rows))
    conn.execute("INSERT INTO trial_verdict (trials, passed_trial, verdict) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                 ([r["trial_no"] for r in rows], v["winner"], Jsonb(v)))
    return v


def verdict(conn) -> dict | None:
    r = conn.execute("SELECT * FROM trial_verdict ORDER BY id DESC LIMIT 1").fetchone()
    return r


def commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5,
                              check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
