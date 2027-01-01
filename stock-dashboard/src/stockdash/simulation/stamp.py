"""실험을 다시 돌려 볼 수 있게 남기는 것: 코드, 입력 자료, 설정, 비용, 도구의 버전과 결과의 지문.

설정이 같아도 원본 자료가 고쳐지면 결과가 달라진다. 그래서 자료의 지문까지 함께 적는다.
"""

import hashlib
import json
import platform
import subprocess
from dataclasses import fields
from functools import cache
from importlib.metadata import PackageNotFoundError, version

import numpy as np

from ..config import ROOT
from ..model import rules, trials
from ..screen.exam import Cube
from . import predictor
from .config import Plan
from .execution import Prices

PACKAGES = ("numpy", "pandas", "scipy", "lightgbm", "scikit-learn", "xgboost", "catboost")
NAMES = {"cube": "조건 자료", "macro": "시장 요소", "prices": "시세와 배당"}


def digest(arrays: dict[str, np.ndarray], *more) -> str:
    """배열의 이름, 모양, 값을 모두 넣은 지문. more는 배열이 아닌 것"""
    h = hashlib.sha256()
    for k in sorted(arrays):
        v = np.ascontiguousarray(arrays[k])
        h.update(f"{k}|{v.dtype.str}|{v.shape}|".encode())
        h.update(v.data if v.size else b"")
    h.update(json.dumps(more, sort_keys=True, ensure_ascii=False, default=str).encode())
    return h.hexdigest()


def inputs(c: Cube, macro: dict[str, np.ndarray], prices: Prices | None) -> dict[str, str]:
    """실험이 읽은 자료의 지문. 가상 계좌를 쓰지 않은 실험은 시세를 읽지 않는다."""
    out = {"cube": digest(c.parts, {k: c.info[k] for k in ("days", "symbols", "options") if k in c.info}), "macro": digest(macro)}
    if prices is not None:
        arrays = {f.name: v for f in fields(prices) if isinstance(v := getattr(prices, f.name), np.ndarray)}
        out["prices"] = digest(arrays, [str(d) for d in prices.days], [str(s) for s in prices.symbols], sorted((k, v) for k, v in prices.dividends.items()))
    return out


@cache
def code() -> dict:
    """처음 부를 때의 코드. 켜 둔 동안 파일이 바뀌어도 실제로 도는 것은 처음 읽은 코드다."""
    h = hashlib.sha256()
    for f in sorted((ROOT / "src" / "stockdash").rglob("*.py")):
        h.update(f.relative_to(ROOT).as_posix().encode() + b"\0" + f.read_bytes())
    try:
        changed = subprocess.run(["git", "status", "--porcelain", "--", "src", "config"], cwd=ROOT, capture_output=True, text=True, timeout=10, check=True).stdout.strip() != ""
    except (OSError, subprocess.SubprocessError):
        changed = None
    return {"commit": trials.commit(), "changed": changed, "source": h.hexdigest()}


def tools() -> dict:
    out = {"python": platform.python_version(), "machine": f"{platform.system()} {platform.machine()}", "threads": predictor.THREADS}
    for k in PACKAGES:
        try:
            out[k] = version(k)
        except PackageNotFoundError:
            pass
    return out


def costs(plan: Plan) -> dict:
    return {"fee": rules.FEE, "slippage": rules.SLIPPAGE * plan.slip, "round_trip": rules.COST, "rules": hashlib.sha256(rules.RULES_FILE.read_bytes()).hexdigest()}


def make(plan: Plan, as_of: str, made_at, read: dict[str, str], parts: dict, arrays: dict[str, np.ndarray]) -> dict:
    return {"code": code(), "inputs": read, "as_of": as_of, "made_at": made_at and str(made_at), "seed": plan.seed, "costs": costs(plan), "tools": tools(), "result": digest(arrays, parts)}
