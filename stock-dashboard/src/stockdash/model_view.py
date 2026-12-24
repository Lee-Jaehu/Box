"""S8 예측 모델 화면의 자료. 기록해 둔 결과만 읽고 다시 계산하지 않는다."""

from . import scorecard
from .brain import view as factor_view
from .model.features import HOW, KIND_TEXT, LABELS

TOP = 6


def model(conn) -> dict:
    checks = {r["kind"]: r for r in conn.execute("SELECT DISTINCT ON (kind) * FROM model_check ORDER BY kind, id DESC")}
    # 일별 수익은 화면에 쓰지 않으므로 빼고 읽는다
    rows = conn.execute("SELECT l.trial_no, l.recipe, l.hypothesis, r.metrics - 'returns' AS m FROM trial_log l "
                        "LEFT JOIN trial_result r USING (trial_no) ORDER BY trial_no").fetchall()
    last = conn.execute("SELECT * FROM trial_verdict ORDER BY id DESC LIMIT 1").fetchone()
    # 실험을 더 등록했으면 앞의 판정은 지난 것이다
    v = last["verdict"] if last and len(last["trials"]) == len(rows) else None
    done = sum(r["m"] is not None for r in rows)
    out = {
        "status": "NONE" if not rows else "RUNNING" if v is None else "PASSED" if v["winner"] else "FAILED",
        "checks": [{"id": k, "ok": checks[k]["passed"] if k in checks else None} for k in ("LEAK", "SHUFFLE", "REPEAT", "RULE")],
        "registered": len(rows), "done": done, "need": None, "curve": [], "pbo": None, "shown": None,
        # 하나씩 끝날 때마다 성적을 보면 기준을 바꾸고 싶어진다. 여섯 개가 모두 끝난 뒤에만 보여준다
        "trials": [{"no": r["trial_no"], "name": KIND_TEXT[r["recipe"]["model"]], "info": r["recipe"]["info"],
                    "done": r["m"] is not None, "ic": r["m"]["ic"] if v else None,
                    "sharpe": v["trials"][str(r["trial_no"])]["sharpe"] if v else None,
                    "passed": v["trials"][str(r["trial_no"])]["passed"] if v else None} for r in rows],
        "range": None, "live": _live(conn), "models": _models(conn), "retrain_failed": _retrain(checks.get("RETRAIN"))}
    if v:
        m = next(r["m"] for r in rows if r["trial_no"] == v["shown"])
        share, marks = m["influence"], factor_view.inputs(conn)
        out |= {"need": v["need"], "curve": v["curve"], "pbo": v["pbo"], "shown": {
            "no": v["shown"], "sharpe": v["trials"][str(v["shown"])]["sharpe"], "checks": v["trials"][str(v["shown"])]["checks"],
            "ic": m["ic"], "ic_t": m["ic_t"], "brier_gain": 1 - m["brier"] / m["brier_base"], "first": m["first"],
            "last": m["last"], "trips": m["trips"], "trip_mean": m["trip_mean"], "win_rate": m["win_rate"],
            "hold_mean": m["hold_mean"], "folds": m["folds"], "months": m["months"], "deciles": m["deciles"],
            "influence": [{"label": LABELS[x["name"]], "how": HOW[x["name"]], "share": x["share"], **(marks.get(x["name"]) or {"mark": None, "id": None})}
                          for x in share[:TOP]], "leaning": factor_view.leaning(conn),
            "rest": {"count": len(share) - TOP, "share": sum(x["share"] for x in share[TOP:])}}}
        if "RANGE" in checks:
            d = checks["RANGE"]["detail"]
            out["range"] = {"ok": checks["RANGE"]["passed"], "cover": d["cover"], "better": d["loss"] < d["loss_simple"]}
    return out


def _live(conn) -> dict | None:
    """쓰기 시작한 뒤의 성적과 마지막 예측의 이상한 입력"""
    v = scorecard.versions(conn)
    if not v:
        return None
    last = conn.execute("SELECT trade_date, odd_inputs, detail FROM prediction_run WHERE version = %s ORDER BY trade_date DESC LIMIT 1",
                        (v[0]["version"],)).fetchone()
    return {**scorecard.monitor(conn, v[0]["version"]), "odd_date": last["trade_date"],
            "odd": [{"label": LABELS[n], "psi": last["detail"]["psi"].get(n)} for n in last["odd_inputs"]]}


def _models(conn) -> list[dict]:
    return conn.execute("SELECT model_id AS id, fit_from, fit_to, valid_from, valid_to, tech_checks AS checks "
                        "FROM model_artifact ORDER BY valid_from DESC, created_at DESC LIMIT 8").fetchall()


def _retrain(check) -> dict | None:
    """마지막 학습이 점검에 떨어졌으면 그 내용"""
    if check is None or check["passed"]:
        return None
    return {"id": check["detail"]["model_id"], "failed": [c["id"] for c in check["detail"]["checks"] if not c["ok"]]}
