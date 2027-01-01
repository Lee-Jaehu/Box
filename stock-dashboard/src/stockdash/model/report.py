"""명령줄에 결과를 글로 보여준다."""

from . import features, trials

CHECK_TEXT = {"LEAK": "미래 정보가 섞이지 않음", "SHUFFLE": "가짜 정답은 맞히지 못함", "REPEAT": "두 번 학습해도 같음",
              "RULE": "확률 50% 이상 종목 수", "RANGE": "가격 범위 모델이 단순한 범위보다 나음"}
JUDGE_TEXT = {"ic": "예측력 (IC, t ≥ 2)", "brier": "확률이 평소 확률보다 정확", "folds": "구간 60% 이상에서 IC 양수",
              "dsr": "DSR ≥ 0.95", "loss": "나머지 절반에서 손해 볼 확률 ≤ 5%", "trips": "왕복 100건 이상", "slip2": "슬리피지 두 배에서도 평균 이익"}
TECH_TEXT = {"input": "입력 누락 없음", "repeat": "두 번 학습해도 같음", "file": "파일 확인", "like": "이전 모델과 비슷한 순위"}


def _line(ok: bool, text: str, detail="") -> None:
    print(f"[{'통과' if ok else '실패'}] {text}{f' - {detail}' if detail else ''}")


def show_checks(checks: dict[str, dict]) -> bool:
    for kind, c in checks.items():
        d, text = c["detail"], ""
        if kind == "LEAK":
            text = ", ".join(f"{k}: {' '.join(v)}" for k, v in d["changed"].items() if v)
        elif kind == "SHUFFLE":
            text = f"IC {d['ic']:+.4f}, t {d['t']:+.1f}"
        elif kind == "RULE":
            text = ", ".join(f"{k} 하루 {n:.1f}개" for k, n in d["per_day"].items())
        _line(c["passed"], CHECK_TEXT[kind], text)
    if not checks["RULE"]["passed"]:
        print(f"확률 50% 이상이 하루 {trials.MANY_SIGNALS}개 이상입니다. 등록하기 전에 어느 매매 규칙을 쓸지 정하세요")
    return all(c["passed"] for c in checks.values())


def show_trials(conn) -> bool:
    rows, v = trials.registered(conn), trials.verdict(conn)
    if not rows:
        print("등록한 실험이 없습니다")
        return False
    judged = v is not None and len(v["trials"]) == len(rows)
    for r in rows:
        m, name = r["metrics"], f"{features.KIND_TEXT[r['recipe']['model']]}, 정보 {r['recipe']['info']}"
        print(f"{r['trial_no']}번 {name}: " + ("아직 실행 전" if not m else "끝남" if not judged else
                                             f"IC {m['ic']:+.4f} (t {m['ic_t']:.1f}), 왕복 {m['trips']}건"))
    if not judged:
        print("아직 판정하지 않았습니다. 성적은 모두 끝난 뒤에 보여줍니다")
        return False
    j = v["verdict"]
    s = j["trials"][str(j["shown"])]
    print(f"\n{'합격' if j['winner'] else '합격한 실험이 없습니다. 가장 나았던 실험'}: {j['shown']}번 "
          f"(연 샤프 {s['sharpe']:.2f}, 필요 {j['need']:.2f})")
    for c in s["checks"]:
        _line(c["ok"], JUDGE_TEXT[c["id"]], "" if c["value"] is None else f"{c['value']:.4g}")
    print(f"참고: 고른 실험이 나머지 절반에서 중간 아래로 갈 확률(PBO) {j['pbo']:.1%}")
    m = next(r["metrics"] for r in rows if r["trial_no"] == j["shown"])
    if m["trip_mean"] is not None:
        print(f"참고: 왕복 평균 {m['trip_mean']:+.3%}, 상장폐지를 0원으로 보면 {m['trip_mean_zero']:+.3%}")
    if m.get("unsettled"):
        print(f"참고: 시세가 끊겼지만 상장폐지로 확인하지 못한 {m['unsettled']}종목은 마지막 종가로 평가했습니다")
    return True


def show_train(result: dict) -> bool:
    for c in result["checks"]:
        _line(c["ok"], TECH_TEXT[c["id"]], c.get("detail") or "")
    print(f"{result['model_id']} " + ("저장했습니다" if result["passed"] else "점검에 떨어져 모델을 바꾸지 않았습니다"))
    return result["passed"]
