"""합격한 방법으로 실제로 쓸 모델을 반기마다 학습한다. 합격한 실험이 없으면 학습하지 않는다."""

import hashlib
import os
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from .. import cal, db
from ..parse import payload_hash
from . import judge, learn, panel, trials
from .dataset import fold, half
from .features import NAMES, SETS

RECENT = 20                    # 이전 모델과 견주는 거래일 수
MIN_LIKE = 0.5
MAX_EXTRA_MISSING = 0.05       # 빈 값 비율이 학습 때보다 이만큼 넘게 늘면 입력이 빠진 것으로 본다


def version_of(conn) -> dict:
    """쓰는 버전. 처음이면 합격한 실험으로 v1.0을 만든다."""
    v = trials.verdict(conn)
    if not v or not v["passed_trial"]:
        raise RuntimeError("합격한 실험이 없어 학습하지 않습니다. `stockdash trials show`로 확인하세요" if v else
                           "실험을 아직 판정하지 않았습니다. `stockdash trials run`을 먼저 실행하세요")
    recipe = conn.execute("SELECT recipe, recipe_hash FROM trial_log WHERE trial_no = %s", (v["passed_trial"],)).fetchone()
    old = conn.execute("SELECT * FROM strategy_version WHERE recipe_hash = %s", (recipe["recipe_hash"],)).fetchone()
    if old:
        return old
    count = conn.execute("SELECT count(*) AS n FROM strategy_version").fetchone()["n"]
    with conn.transaction():
        new = conn.execute("INSERT INTO strategy_version (version, recipe, recipe_hash) VALUES (%s, %s, %s) RETURNING *",
                           (f"v1.{count}", Jsonb(recipe["recipe"]), recipe["recipe_hash"])).fetchone()
        conn.execute("INSERT INTO stage_history (version, stage, reason, evidence, decided_by) "
                     "VALUES (%s, 'OBSERVE', '백테스트 통과', %s, 'SYSTEM')",
                     (new["version"], Jsonb({"trial": v["passed_trial"], "verdict": v["id"]})))
    return new


def next_half(today: date) -> str:
    """지금 학습할 반기. 6월과 12월에는 다음 반기를 학습한다."""
    d = today + timedelta(31) if today.month in (6, 12) else today
    return f"{d.year}H{1 if d.month <= 6 else 2}"


def run(conn, name: str, folder: Path) -> dict:
    """학습 → 기술 점검 → 저장. 점검에 떨어지면 모델을 바꾸지 않고 기록만 남긴다."""
    v = version_of(conn)
    kind, info = v["recipe"]["model"], v["recipe"]["info"]
    if payload_hash(trials.recipe(kind, info)) != v["recipe_hash"]:
        raise RuntimeError("코드의 설정이 합격한 실험과 다릅니다. 바꾼 방법은 새 실험으로 등록해야 합니다")
    model_id = f"{v['version']}-{name}"
    if conn.execute("SELECT 1 FROM model_artifact WHERE model_id = %s", (model_id,)).fetchone():
        raise RuntimeError(f"{model_id}는 이미 있습니다")
    _, start, end = half(int(name[:4]), name.endswith("H2"))
    first = cal.next_open(conn, start - timedelta(1))
    last = conn.execute("SELECT max(trade_date) AS d FROM price_raw WHERE source = 'DATA_GO_KR'").fetchone()["d"]
    if last is None:
        raise RuntimeError("공식 시세가 없습니다")
    d = trials.Data(panel.load(conn, last))
    head = d.p.days[0].date()
    f = fold(pd.DatetimeIndex(pd.to_datetime(cal.open_days(conn, head, first))), name, start, end)
    if f.calib[1] + learn.HORIZON - 1 > len(d.p.days) - 1:
        raise RuntimeError(f"{name} 모델의 보정 구간까지 시세가 아직 없습니다. 지금은 {last}까지 있습니다")
    with db.lock(conn, "train"):
        models = _fit(kind, info, f, d, with_range=trials.last_checks(conn).get("RANGE", {}).get("passed", False))
        again = _fit(kind, info, f, d, with_range="range" in models)
        data = learn.to_bytes(models)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{model_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        checks = _checks(conn, v["version"], models, again, tmp, data, d, f, SETS[info])
        passed = all(c["ok"] for c in checks)
        with conn.transaction():
            trials.save_check(conn, "RETRAIN", passed, {"model_id": model_id, "checks": checks}, d.hash)
            if passed:
                os.replace(tmp, path)
                days = d.p.days
                conn.execute(
                    "INSERT INTO model_artifact (model_id, version, fit_from, fit_to, valid_from, valid_to, data_hash, "
                    "code_commit, seed, file_path, file_sha256, calibration, tech_checks) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (model_id, v["version"], days[f.fit[0]].date(), days[f.calib[1]].date(), first, end, d.hash,
                     trials.commit(), learn.SEEDS[0], str(path), hashlib.sha256(data).hexdigest(),
                     Jsonb({**learn.dump(models["calib"]), "ranges": "range" in models}), Jsonb(checks)))
            else:
                tmp.unlink()
    return {"model_id": model_id, "passed": passed, "checks": checks}


def _fit(kind, info, f, d: trials.Data, with_range: bool) -> dict:
    r, lab = d.rows, d.lab
    model = learn.Average([learn.fit_part(k, info, f, r, lab) for k in ("logit", "gbm")]) if kind == "avg" \
        else learn.fit_part(kind, info, f, r, lab)
    raw = {n: model.predict(r.X[f.pick(r, n)]) for n in ("fit", "calib")}
    out = {"model": model, "calib": learn.calibrate_on(raw, f, r, lab),
           "inputs": learn.input_ref(SETS[info], r.X[f.pick(r, "fit")], r.t[f.pick(r, "fit")])}
    if with_range:
        out["range"] = learn.fit_ranges(f, r, lab)
    return out


def _checks(conn, version, models, again, path: Path, data: bytes, d: trials.Data, f, columns) -> list[dict]:
    r = d.rows
    recent = np.flatnonzero(r.t > len(d.p.days) - 1 - RECENT)
    fit = f.pick(r, "fit")
    at = [NAMES.index(c) for c in columns]
    extra = np.isnan(r.X[recent][:, at]).mean(axis=0) - np.isnan(r.X[fit][:, at]).mean(axis=0)
    bad = [c for c, e in zip(columns, extra, strict=True) if e > MAX_EXTRA_MISSING]
    now = models["model"].predict(r.X[recent])
    same = np.array_equal(now, again["model"].predict(r.X[recent])) and learn.to_bytes(again) == data
    out = [{"id": "input", "ok": len(recent) > 0 and not bad, "detail": bad},
           {"id": "repeat", "ok": bool(same)},
           {"id": "file", "ok": path.read_bytes() == data}]
    old = conn.execute("SELECT * FROM model_artifact WHERE version = %s ORDER BY valid_from DESC LIMIT 1", (version,)).fetchone()
    if old:
        like = float(judge.daily_ic(r.t[recent], now, open_model(old)["model"].predict(r.X[recent])).mean())
        out.append({"id": "like", "ok": like >= MIN_LIKE, "detail": like})
    return out


def open_model(row: dict) -> dict:
    """model_artifact 한 줄의 파일을 읽는다. 저장할 때와 한 글자라도 다르면 쓰지 않는다."""
    data = Path(row["file_path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != row["file_sha256"]:
        raise RuntimeError(f"{row['model_id']} 모델 파일이 저장할 때와 다릅니다. 쓰지 않습니다")
    return learn.from_bytes(data)

