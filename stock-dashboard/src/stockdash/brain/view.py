"""S10 영향 요인 화면과, 종목·예측 화면에 붙는 검증 상태. 저장한 시험 결과만 읽고 다시 계산하지 않는다."""

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .. import views
from ..model.features import MARKET
from ..model.rules import COST
from ..views import num
from . import catalog as cat
from . import data

RECENT = 60                    # 바뀐 것을 보여주는 날 수
AFTER = 20                     # 공시 뒤 평균을 보여주는 거래일 수
ODD = 2.0                      # 나머지 몫이 평소의 이 배수를 넘으면 그 종목만의 일을 의심한다
ROWS = ("SELECT h.id, h.kind, h.driver, h.target, h.horizon, h.cond, h.sign, h.channel, h.why, h.other, h.plausible, h.origin, h.status, h.reason, "
        "h.found_on, e.n, e.effect, e.p, e.q, e.later, e.later_se, e.later_n, e.fresh, e.fresh_n, e.whole, e.whole_se, e.direction, e.passed, "
        "e.grade, e.covered, w.state, w.score, w.recent, {more} FROM factor_hypo h JOIN factor_exam e ON e.hypo_id = h.id AND e.run_id = "
        "(SELECT max(id) FROM factor_run) LEFT JOIN factor_watch w ON w.hypo_id = h.id AND w.as_of = (SELECT max(as_of) FROM factor_watch) ")


# ───────────── 짧은 말 ─────────────
def pct(v: float, digits: int = 2, unit: str = "%") -> str:
    t = f"{abs(v) * 100:.{digits}f}"
    return ("" if float(t) == 0 else "+" if v > 0 else "−") + t + unit


def step_text(d: cat.Driver) -> str:
    return f"{d.step:g}%p" if d.diff else f"{d.step * 100:g}%"


def josa(word: str, with_final: str, without: str) -> str:
    """'WTI 원유가', '환율이'. 끝이 한글이 아니면(S&P500) 읽는 소리의 받침을 따른다."""
    c = ord(word[-1]) - 0xAC00
    final = c % 28 > 0 if 0 <= c < 11172 else word[-1] in "0136780LMNRlmnr"
    return word + (with_final if final else without)


def state_of(r: dict) -> str:
    """화면에 붙이는 한 단어. 확인된 것도 매일 점검에서 힘이 사라졌으면 '약해짐'이다."""
    if r["status"] == "확인" and r["state"] in ("약해짐", "지켜보기"):
        return "약해짐" if r["state"] == "약해짐" else "흔들림"
    return cat.SHOW[r["status"]]


def size_of(d: cat.Driver) -> float:
    """화면에서 묻는 크기를 시험에 쓴 단위로. 금리는 %p 그대로, 나머지는 로그 변화율이다."""
    return d.step if d.diff else math.log1p(d.step)


def _brief(r: dict) -> dict:
    return {"id": r["id"], "status": r["status"], "mark": state_of(r), "grade": r["grade"], "b": num(r["whole"], 6), "se": num(r["whole_se"], 6),
            "passed": r["passed"], "covered": _covered(r["covered"])}


def _covered(by: str | None) -> str | None:
    return None if by is None else cat.DRIVER[by].name if by in cat.DRIVER else "다른 정보들"


# ───────────── S10 첫 화면 ─────────────
def overview(conn) -> dict:
    last = conn.execute("SELECT * FROM factor_run ORDER BY id DESC LIMIT 1").fetchone()
    out = {"run": None, "watch_day": conn.execute("SELECT max(as_of) AS d FROM factor_watch").fetchone()["d"], "counts": {}, "note": None,
           "changes": [], "drivers": [], "targets": [], "cells": [], "info": [], "pairs": [], "events": [], "special": [], "proposals": proposals(conn),
           "natural": [], "ablation": None}
    if last is None:
        return out
    info = last["info"]
    rows = conn.execute(ROWS.format(more="e.detail->'ablation' AS ablation, e.detail->'day' AS day, e.detail->'net' AS net")).fetchall()
    used = {r["driver"]: r["share"] for r in weights(conn)}
    seen = {r["driver"] for r in rows if r["kind"] == "SENS"}
    beta = {r["grp"]: r["b"] for r in conn.execute("SELECT grp, avg(market) AS b FROM factor_stock WHERE run_id = %s AND grp IS NOT NULL GROUP BY 1",
                                                   (last["id"],))}
    cells = [r for r in rows if r["kind"] == "SENS" and r["horizon"] == 0 and not r["cond"]]
    strong = {t: max((abs(r["whole"] / r["whole_se"]) for r in cells if r["target"] == t and r["status"] == "확인"), default=0) for t in {r["target"] for r in cells}}
    base = [r for r in rows if not r["cond"]]
    return out | {
        "run": {"as_of": last["as_of"], "first": last["first"], "split": last["split"], "fit_days": last["fit_days"], "tested": last["tested"],
                "passed": last["passed"], "by_chance": info["by_chance"], "missing": [_missing(n) for n in info["missing"]]},
        "counts": {"확인": sum(r["status"] == "확인" for r in rows), "약해짐": sum(state_of(r) == "약해짐" for r in rows),
                   "관찰": sum(r["status"] == "관찰" for r in rows), "보류": sum(r["status"] == "보류" for r in rows), "제안": len(out["proposals"])},
        "note": told(conn, last), "changes": changes(conn),
        "drivers": [{"id": d.id, "name": d.name, "step": d.step, "diff": d.diff, "bucket": d.bucket, **info["moves"].get(d.id, {})} for d in cat.DRIVERS if d.id in seen],
        "targets": [{"name": t, "beta": 1.0 if t == cat.KOSPI else num(beta.get(t), 3)} for t in
                    sorted(strong, key=lambda t: (t != cat.KOSPI, -strong[t], t))],
        "cells": [{"d": r["driver"], "t": r["target"], **_brief(r)} for r in cells],
        "info": _info(base, used),
        "pairs": [{"name": cat.name_of("PAIR", r["driver"]), **_brief(r)} for r in base if r["kind"] == "PAIR" and (r["passed"] or r["status"] != "후보")],
        "events": [{"name": v[0], "n": max((r["n"] + r["later_n"] for r in base if r["driver"] == k), default=0),
                    "h": {str(r["horizon"]): _brief(r) for r in base if r["kind"] == "EVENT" and r["driver"] == k}} for k, v in cat.EVENTS.items()
                   if any(r["kind"] == "EVENT" and r["driver"] == k for r in base)],
        "special": [{"name": cat.label(r["id"]), "origin": r["origin"], **_brief(r)} for r in rows if r["cond"]],
        "natural": info["natural"], "ablation": info["ablation"]}


def told(conn, last: dict) -> str | None:
    """이번 시험에서 달라진 것. 첫 시험은 견줄 것이 없어 적지 않는다."""
    rows = conn.execute("SELECT hypo_id, now FROM factor_log WHERE as_of = %s AND as_of > (SELECT min(as_of) FROM factor_run) AND now IN ('확인','관찰','보류') ORDER BY id", (last["as_of"],)).fetchall()
    out = []
    for now, name in (("확인", "새로 확인"), ("보류", "보류로 변경"), ("관찰", "새로 관찰")):
        if ids := [r["hypo_id"] for r in rows if r["now"] == now]:
            out.append(f"{name} {len(ids)}건({' / '.join(cat.label(i) for i in ids[:2])}{' 외' if len(ids) > 2 else ''})")
    return " · ".join(out) or None


def _missing(n: str) -> str:
    return cat.DRIVER[n].name if n in cat.DRIVER else cat.PRED_LABEL[n]


def _info(rows: list[dict], used: dict[str, float]) -> list[dict]:
    """종목 정보마다 네 기간의 IC. 모델이 쓰는 5거래일의 상태를 대표로 쓴다."""
    out = {}
    for r in (r for r in rows if r["kind"] == "PRED"):
        x = out.setdefault(r["driver"], {"driver": r["driver"], "name": cat.PRED_LABEL[r["driver"]], "how": cat.PRED_HOW[r["driver"]],
                                         "used": r["driver"] in cat.INPUTS, "share": num(used.get(r["driver"]), 4), "h": {}, "drop": None, "net": None})
        x["h"][str(r["horizon"])] = _brief(r)
        if r["horizon"] == 5:
            x |= {"drop": r["ablation"], "net": r["net"]}
    return sorted(out.values(), key=lambda x: -abs((m := x["h"].get("5")) and m["b"] / m["se"] or 0))


def changes(conn, limit: int = 14) -> list[dict]:
    """상태가 바뀐 것. 처음 시험에서 한꺼번에 정해진 것은 빼고, 눈여겨볼 상태만 남긴다."""
    rows = conn.execute(
        "SELECT l.hypo_id, l.was, l.now, l.reason, l.as_of, l.at, h.target FROM factor_log l JOIN factor_hypo h ON h.id = l.hypo_id WHERE l.as_of > (SELECT min(as_of) FROM factor_run) "
        "AND l.as_of >= (SELECT max(as_of) FROM factor_run) - %s AND l.now <> '가설' AND l.was <> '제안' ORDER BY l.id DESC LIMIT %s", (RECENT, limit)).fetchall()
    faded = conn.execute(
        "SELECT w.hypo_id, w.as_of, w.at, h.target FROM factor_watch w JOIN factor_hypo h ON h.id = w.hypo_id WHERE h.status = '확인' AND w.state = '약해짐' "
        "AND w.as_of = (SELECT max(as_of) FROM factor_watch)").fetchall()
    return [{"id": r["hypo_id"], "name": cat.label(r["hypo_id"]), "was": "확인", "now": "약해짐", "as_of": r["as_of"], "at": r["at"], "target": r["target"],
             "reason": "일일 점검의 약화 점수 1 초과. 다음 월간 검증에서 상태 확정"} for r in faded] + \
        [{"id": r["hypo_id"], "name": cat.label(r["hypo_id"]), "was": cat.SHOW[r["was"]], "now": cat.SHOW[r["now"]], "as_of": r["as_of"], "at": r["at"], "target": r["target"],
          "reason": r["reason"]} for r in rows]


def proposals(conn) -> list[dict]:
    return [{"id": r["id"], "name": cat.label(r["id"]), "sign": r["sign"], "channel": r["channel"], "why": r["why"], "other": r["other"]}
            for r in conn.execute("SELECT * FROM factor_hypo WHERE status = '제안' ORDER BY created_at DESC, id")]


# ───────────── S10 하나 자세히 ─────────────
def detail(conn, hypo_id: str) -> dict | None:
    r = conn.execute(ROWS.format(more="e.detail") + "WHERE h.id = %s", (hypo_id,)).fetchone()
    if r is None:
        return None
    past = conn.execute("SELECT r.as_of, e.whole AS b, e.whole_se AS se, e.later, e.passed, e.grade FROM factor_exam e JOIN factor_run r ON r.id = e.run_id "
                        "WHERE e.hypo_id = %s ORDER BY r.id", (hypo_id,)).fetchall()
    path = conn.execute("SELECT path FROM factor_watch WHERE hypo_id = %s ORDER BY as_of DESC LIMIT 1", (hypo_id,)).fetchone()
    kin = conn.execute(ROWS.format(more="NULL AS x") + "WHERE h.kind IN (%s, 'PAIR') AND h.cond IS NULL", (r["kind"],)).fetchall()
    d = cat.DRIVER.get(r["driver"]) if r["kind"] == "SENS" else None
    return {**_brief(r), "kind": r["kind"], "driver": r["driver"], "target": r["target"], "h": r["horizon"], "cond": r["cond"], "name": cat.label(r["id"]),
            "kind_name": cat.KINDS[r["kind"]], "step": d.step if d else None, "diff": d.diff if d else None,
            "driver_name": cat.name_of(r["kind"], r["driver"]), "how": cat.PRED_HOW.get(r["driver"]), "why": r["why"], "other": r["other"], "channel": r["channel"],
            "plausible": r["plausible"], "by_ai": bool(r["why"] or r["other"]) and r["origin"] in ("SCAN", "AI"), "status_help": cat.STATUS_HELP[r["status"]],
            "reason": r["reason"], "n": r["n"] + r["later_n"], "p": r["p"], "q": r["q"], "fit": num(r["effect"], 6), "later": num(r["later"], 6),
            "score": num(r["score"], 3), "watch": r["state"], "recent": r["recent"], "path": path["path"] if path else [], "history": past,
            "checks": ladder(conn, r), "answers": answers(r, kin), "stocks": _stocks(conn, r), "detail": r["detail"]}


def _stocks(conn, r: dict) -> list[dict]:
    """그 업종에서 민감도가 큰 종목과 작은 종목. 업종 평균 쪽으로 당긴 값이다."""
    if r["kind"] != "SENS" or r["horizon"] or r["cond"] or r["target"] == cat.KOSPI:
        return []
    rows = conn.execute("SELECT symbol, (betas->%s->>0)::float8 AS b, (betas->%s->>1)::float8 AS se FROM factor_stock WHERE run_id = "
                        "(SELECT max(id) FROM factor_run) AND grp = %s AND betas ? %s ORDER BY 2 DESC",
                        (r["driver"], r["driver"], r["target"], r["driver"])).fetchall()
    pick = rows if len(rows) <= 10 else rows[:5] + rows[-5:]
    return [x | {"name": views.name_of(conn, x["symbol"]) or x["symbol"]} for x in pick]


def ladder(conn, r: dict) -> list[dict]:
    """원인에 얼마나 가까운가. 위로 갈수록 강한 증거다. ok가 None이면 하지 않은 시험이다."""
    d = r["detail"]
    rest = d.get("partial") or d.get("adds") or d.get("within")
    out = [{"name": "우연 가능성 낮음", "ok": r["passed"]},
           {"name": "유사 요인 제외 후에도 유지", "ok": None if rest is None else rest["b"] * r["direction"] > 2 * rest["se"] and not r["covered"]},
           {"name": "임의 날짜에서는 미발생", "ok": None if d.get("fake") is None else d["fake"] <= 0.05}]
    nat = None
    if r["kind"] == "PRED" and r["driver"].startswith("short_"):
        found = conn.execute("SELECT info->'natural' AS n FROM factor_run ORDER BY id DESC LIMIT 1").fetchone()["n"]
        nat = any(x["p"] < 0.05 for x in found) if found else None
    return [*out, {"name": "제도 변경 전후에도 확인", "ok": nat}]


# ───────────── 열다섯 가지 검증 항목 ─────────────
def answers(r: dict, kin: list[dict]) -> list[dict]:
    """문장은 모두 시험 결과에서 정해진 틀로 만든다. good이 None이면 이 자료로는 답할 수 없다는 뜻이다."""
    d, k, s, b = r["detail"], r["kind"], r["direction"], r["whole"]
    t, h, name = b / r["whole_se"], r["horizon"], cat.name_of(r["kind"], r["driver"])
    drv = cat.DRIVER.get(r["driver"]) if k == "SENS" else None
    size = size_of(drv) if drv else 1
    sig = lambda x: x is not None and abs(x["b"]) > 2 * x["se"]
    sure = lambda x: x["b"] * s > 2 * x["se"]
    whom = "코스피" if r["target"] == cat.KOSPI else f"{r['target']} 업종"
    than = "" if r["target"] == cat.KOSPI else "시장 대비 "
    out = []

    def say(q, text, good=None):
        out.append({"q": q, "a": text, "good": good})

    if not d:                          # 기준을 넘지 못했고 등록된 가설도 아니라 자세한 값을 남기지 않았다
        say("영향 여부", f"근거 부족. 시험 횟수를 반영한 p {r['q']:.2f}, 기준 0.10 미만", False)
        return out
    faded = state_of(r) == "약해짐"
    say("영향 여부", "과거에는 유의했으나 최근 자료에서 약화" if faded and r["passed"]
        else f"유의함. 시험 횟수를 반영한 p {_p(r['q'])}" if r["passed"]
        else f"근거 부족. 시험 횟수를 반영한 p {r['q']:.2f}, 기준 0.10 미만과 최근 250거래일 같은 방향", r["passed"] and not faded)

    up = "상승" if b > 0 else "하락"
    if k == "SENS":
        say("방향", f"{name} 상승 시 {whom} {than}{up}" + _written(r), _agree(r))
        say("크기", f"{name} {step_text(drv)} 상승 시 {than}{pct(b * size)} (오차 ±{abs(r['whole_se'] * size * 196):.2f}%p)" +
            (f". 시장과 다른 업종 변동의 {d['r2'] * 100:.0f}% 설명" if than and d.get("r2") is not None else ""))
    elif k == "EVENT":
        say("방향", f"{name} 후 {'당일과 익일' if h == 0 else f'{h}거래일간'} {than}{up}" + _written(r), _agree(r))
        say("크기", f"평균 {pct(b)} (오차 ±{r['whole_se'] * 196:.2f}%p, {r['n'] + r['later_n']:,}건)")
    else:
        say("방향", (f"{josa(name, '이', '가')} 클수록 이후 상대 {'강세' if b > 0 else '약세'}" if k == "PRED" else
                      f"두 값이 {'함께 클 때' if b > 0 else '엇갈릴 때'} 이후 상대 강세") + _written(r), _agree(r))
        gap = d["bins"][9]["b"] - d["bins"][0]["b"] if k == "PRED" and d["bins"][0] and d["bins"][9] else None
        say("크기", f"IC {b:.3f}".replace("-", "−") + (f". 상위 10%와 하위 10%의 {h}거래일 수익률 차이 {pct(gap)}p" if gap is not None else ""))

    # 시점, 지속, 선행
    if k == "SENS":
        lags = {x["h"]: x for x in d["lags"]}
        best = max(lags.values(), key=lambda x: abs(x["b"] / x["se"]), default=None)
        if best:
            say("시점", "당일 반영" if best["h"] == 0 else f"{best['h']}거래일에 걸쳐 반영")
        end = lags.get(20)
        if end and 0 in lags:
            keep = end["b"] / lags[0]["b"] if lags[0]["b"] else 0
            say("지속 기간", f"20거래일 후에도 초기 크기의 {keep * 100:.0f}% 유지" if sure(end) else
                "20거래일 후 유지 여부 미확인 (오차 큼)", sure(end))
        ahead = next((x for x in kin if x["driver"] == r["driver"] and x["target"] == r["target"] and x["horizon"] == 5), None)
        if ahead:
            say("선행성", "이후 5거래일도 같은 방향" if ahead["passed"] else
                "이후 5거래일 예측력 없음. 당일 변동의 설명에만 사용 가능", ahead["passed"])
    elif k == "PRED":
        own = sorted((x for x in kin if x["kind"] == "PRED" and x["driver"] == r["driver"]), key=lambda x: x["horizon"])
        ok = [x["horizon"] for x in own if x["passed"]]
        best = max(own, key=lambda x: abs(x["whole"] / x["whole_se"]))
        say("시점", f"{best['horizon']}거래일 후 수익률과 관계가 가장 뚜렷함")
        say("지속 기간", f"{', '.join(map(str, ok))}거래일에서 기준 통과" if ok else "기준을 통과한 기간 없음", bool(ok))
        say("선행성", "전일까지의 값과 익일 시가 이후 수익률의 관계로, 사전에 확인 가능한 정보" if r["passed"] else "근거 부족", r["passed"])
    elif k == "EVENT":
        long = next((x for x in kin if x["driver"] == r["driver"] and x["horizon"] == AFTER), None)
        if long:
            say("시점", f"당일과 익일 {pct(d['day']['b'] if d.get('day') else b)}, 이후 {AFTER}거래일 {pct(long['whole'])}")
            say("지속 기간", "20거래일까지 같은 방향 지속" if long["passed"] and long["whole"] * s > 0 else "당일 반응 이후 지속 근거 부족", long["passed"])
            say("선행성", "공시 익일 이후에도 추가 변동" if long["passed"] else "당일과 익일에 대부분 반영. 공시 확인 후 매수 시 효과 없음", long["passed"])
    say("인과관계", _cause(r))

    if k == "SENS":
        same = [x for x in kin if x["driver"] == r["driver"] and x["horizon"] == h and x["target"] != cat.KOSPI]
        hit = [x["target"] for x in same if x["passed"]]
        say("업종별 차이", f"{len(same)}개 업종 중 {len(hit)}개 기준 통과" + (f": {', '.join(hit[:6])}{' 등' if len(hit) > 6 else ''}" if hit else ""))
        if d.get("stocks"):
            say("종목별 차이", f"{d['stocks']['n']}개 종목의 80%가 {pct(d['stocks']['lo'] * size)}~{pct(d['stocks']['hi'] * size)}. 개별 종목 값은 오차 큼")
    elif d.get("groups"):
        good = sum(x["b"] * s > 0 for x in d["groups"])
        say("업종별 차이", f"{len(d['groups'])}개 업종 중 {good}개 같은 방향", good >= 0.7 * len(d["groups"]))
        say("종목별 차이", "종목별 표본 부족으로 미측정")
    if d.get("regimes"):
        on = sorted(d["regimes"], key=lambda x: x["b"] * s)
        weak, strong = on[0], on[-1]
        say("시장 상황별 차이", f"{cat.REGIMES[strong['id']]} 최대, {cat.REGIMES[weak['id']]} 최소" +
            (" (방향 반대)" if weak["b"] * s < 0 else ""), weak["b"] * s > 0)
    pair = [x for x in kin if x["kind"] == "PAIR" and r["driver"] in x["driver"].split("*") and x["passed"]]
    if k == "PRED":
        say("요인 결합", f"{', '.join(cat.name_of('PAIR', x['driver']) for x in pair[:3])} 결합 시 예측력 증가" if pair else
            "주요 정보 간 결합 효과 없음")
    else:
        say("요인 결합", "미검증 (종목 정보 간 결합만 검증)")
    if k == "EVENT":
        say("규모별 차이", "공시 금액별 구분 미검증. 계약·증자 규모에 따라 다를 수 있음")
    if k == "SENS":
        bend = d["bend"] < 0.05 and d["small"] and d["big"]
        say("변동 폭별 차이", f"{step_text(drv)}당 변동이 큰 날 {pct(d['big']['b'] * size)}, 작은 날 {pct(d['small']['b'] * size)}" if bend else
            "변동 폭에 따른 차이 없음")
    elif k == "PRED" and all(d["bins"]):
        v = [x["b"] for x in d["bins"]]
        rises = sum((v[i + 1] - v[i]) * s > 0 for i in range(9))
        say("구간별 차이", "값이 커질수록 일정하게 변화" if rises >= 7 else "일부 구간에서만 차이", rises >= 7)
    if (e := d.get("before")):
        early = sig(e) and e["b"] * s > 0
        days = "5거래일" if k == "SENS" else "20거래일"
        say("사전 반영", f"{days} 전부터 {pct(e['b'] * size)} 선반영. 사전 유출 또는 역방향 관계 가능성" if early else
            f"직전 {days}간 사전 변동 없음", not early)
    elif k in ("PRED", "PAIR"):
        say("사전 반영", "익일 시가 매수 이후 수익률 기준. 시가까지 반영된 부분 제외")
    years = d.get("years", [])
    good = sum(y["b"] * s > 0 for y in years)
    say("반복성", f"{len(years)}개 연도 중 {good}개 같은 방향, 이후 자료(최근 250거래일) {'같은' if (r['later'] or 0) * s > 0 else '반대'} 방향",
        good >= 0.8 * len(years) and (r["later"] or 0) * s > 0)
    if k == "PRED" and d.get("net"):
        e = d["net"]
        say("투자 활용", f"상위 10%를 {h}거래일마다 교체 시 비용 {COST * 100:.2f}% 차감 후 평균 {pct(e['b'])} (오차 ±{e['se'] * 196:.2f}%p)" +
            ("" if e["b"] > 2 * e["se"] else ". 비용 초과 수익 근거 부족"), e["b"] > 2 * e["se"])
    elif k == "SENS" and h == 0:
        say("투자 활용", "당일 동시 변동으로 확인 후 매수 시 효과 없음. 변동 원인과 요인 집중도 확인용")
    elif k == "EVENT":
        say("투자 활용", f"매매 비용 {COST * 100:.2f}% 대비 " + ("변동 폭이 큼" if abs(b) > COST + 2 * r["whole_se"] else "초과 근거 부족"), abs(b) > COST + 2 * r["whole_se"])
    if abs(t) < 1:
        out[1]["good"] = None
    return out


def _p(q: float) -> str:
    return "0.001 미만" if q < 0.001 else f"{q:.3f}"


def _written(r: dict) -> str:
    return "" if r["sign"] is None else ". 사전 가설과 일치" if _agree(r) else ". 사전 가설과 반대"


def _agree(r: dict) -> bool | None:
    return None if r["sign"] is None else r["whole"] * r["sign"] > 0


def _cause(r: dict) -> str:
    d = r["detail"]
    rest = d.get("partial") or d.get("adds")
    if rest is not None and rest["b"] * r["direction"] > 2 * rest["se"] and not r["covered"]:
        return "미확정. 다른 요인을 제외해도 관계 유지, 동반 변동까지만 확인"
    if r["covered"]:
        return f"미확정. {josa(_covered(r['covered']), '과', '와')} 중복되어 고유 효과 없음"
    return "미확정. 동반 변동까지만 확인"


# ───────────── 예측 모델의 입력 ─────────────
def weights(conn) -> list[dict]:
    """지금 쓰는 방법이 정보마다 두는 비중. 마지막 실험 판정에 남은 값이다."""
    v = conn.execute("SELECT verdict->>'shown' AS no FROM trial_verdict ORDER BY id DESC LIMIT 1").fetchone()
    if not v or v["no"] is None:
        return []
    r = conn.execute("SELECT metrics->'influence' AS x FROM trial_result WHERE trial_no = %s", (int(v["no"]),)).fetchone()
    return [{"driver": x["name"], "share": x["share"]} for x in (r["x"] if r else None) or []]


def inputs(conn) -> dict[str, dict]:
    """모델 입력 → 검증 상태. 시장 전체 값은 그날 모든 종목이 같아 이 시험을 할 수 없다."""
    rows = conn.execute(ROWS.format(more="NULL AS x") + "WHERE h.kind = 'PRED' AND h.horizon = 5 AND h.cond IS NULL AND h.driver = ANY(%s)",
                        (cat.INPUTS,)).fetchall()
    return {r["driver"]: {"mark": state_of(r), "id": r["id"]} for r in rows} | ({n: {"mark": "시장 값", "id": None} for n in MARKET} if rows else {})


def leaning(conn) -> dict | None:
    """예측이 기대는 비중 가운데 확인된 것과 약해진 것의 몫"""
    state, w = inputs(conn), weights(conn)
    if not state or not w:
        return None
    total = sum(x["share"] for x in w) or 1
    part = lambda *marks: sum(x["share"] for x in w if state.get(x["driver"], {}).get("mark") in marks) / total
    return {"confirmed": num(part("확인", "흔들림"), 4), "weak": num(part("약해짐"), 4), "unproven": num(part("근거 부족"), 4), "market": num(part("시장 값"), 4),
            "weak_names": [cat.PRED_LABEL[x["driver"]] for x in w if state.get(x["driver"], {}).get("mark") == "약해짐"][:3]}


def todo(conn, add) -> None:
    """S1 '확인할 것'. 사람이 정해야 하는 것과, 예측이 기대는 정보가 크게 약해진 것만 알린다."""
    if (n := conn.execute("SELECT count(*) AS n FROM factor_hypo WHERE status = '제안'").fetchone()["n"]):
        add("AI 제안 가설 검토 대기", f"{n}건", "tests")
    if (x := leaning(conn)) and x["weak"] >= 0.2:
        add("예측 근거 약화", f"비중의 {x['weak'] * 100:.0f}%가 최근 자료에서 유의하지 않음 · {', '.join(x['weak_names'])}", "tests")


# ───────────── S7 종목 ─────────────
def stock(conn, symbol: str) -> dict:
    """마지막 거래일의 움직임을 시장, 확인된 요소, 나머지로 나누고 이 종목의 민감도를 보여준다."""
    out = {"status": "NONE", "as_of": None, "group": None, "market": None, "day": None, "drivers": [], "events": []}
    r = conn.execute("SELECT s.*, r.as_of FROM factor_stock s JOIN factor_run r ON r.id = s.run_id WHERE run_id = (SELECT max(id) FROM factor_run) AND symbol = %s",
                     (symbol,)).fetchone()
    if r is None:
        return out | {"status": "OUT" if conn.execute("SELECT 1 FROM factor_run LIMIT 1").fetchone() else "NONE"}
    return out | {"status": "OK", "as_of": r["as_of"], "group": r["grp"], "market": {"beta": num(r["market"], 3)}, "day": _day(conn, symbol, r),
                  "events": after(conn, symbol), "drivers": sensitivity(conn, r)}


def sensitivity(conn, r: dict) -> list[dict]:
    """요소마다 step만큼 움직인 날의 평균 반응. 시장을 거친 몫과 이 종목만의 몫을 더한 값이다. r은 factor_stock의 한 줄"""
    cell = {x["driver"]: x for x in conn.execute(ROWS.format(more="NULL AS x") + "WHERE h.kind = 'SENS' AND h.horizon = 0 AND h.cond IS NULL AND h.target = %s",
                                                 (r["grp"],))}
    kospi = {x["driver"]: x for x in conn.execute(ROWS.format(more="NULL AS x") + "WHERE h.kind = 'SENS' AND h.horizon = 0 AND h.cond IS NULL AND h.target = %s "
                                                  "AND h.status = '확인' AND e.covered IS NULL", (cat.KOSPI,))}
    out = []
    for k in dict.fromkeys([*r["betas"], *kospi]):
        d, own, m = cat.DRIVER[k], r["betas"].get(k), kospi.get(k)
        b = (own[0] if own else 0) + (r["market"] * m["whole"] if m else 0)
        se = ((own[1] if own else 0) ** 2 + (r["market"] * m["whole_se"] if m else 0) ** 2) ** 0.5
        out.append({"id": k, "name": d.name, "step": d.step, "diff": d.diff, "effect": num(b * size_of(d), 6), "err": num(1.96 * se * size_of(d), 6),
                    "via_market": num(r["market"] * m["whole"] * size_of(d), 6) if m else 0, "own": num(own[0] * size_of(d), 6) if own else 0,
                    "mark": state_of(cell[k]) if own and k in cell else state_of(m) if m else "확인",
                    "hypo": cell[k]["id"] if own and k in cell else m["id"] if m else None})
    return sorted(out, key=lambda x: -abs(x["effect"]))


def _day(conn, symbol: str, r: dict) -> dict | None:
    """수익률 = 시장 몫 + 요소마다의 몫 + 나머지. 더하면 실제 움직임과 같다."""
    df, _ = views.history(conn, [symbol], 5)
    df = df[~df["live"]]
    if df.empty or not df["base"].iloc[-1] > 0:
        return None
    last, d = df.iloc[-1], df["trade_date"].iloc[-1].date()
    market = conn.execute("SELECT market FROM price_raw WHERE symbol = %s AND market IS NOT NULL ORDER BY trade_date DESC LIMIT 1", (symbol,)).fetchone()
    name = "코스닥" if market and market["market"] == "KOSDAQ" else "코스피"
    k = views.index_closes(conn, "KOSDAQ" if name == "코스닥" else "KOSPI", 5)
    if d not in k.index or len(k) < 2 or (at := list(k.index).index(d)) < 1:
        return None
    moved, index = float(last["close"] / last["base"] - 1), float(k.iloc[at] / k.iloc[at - 1] - 1)
    x = moves(conn, d)
    parts = [{"id": n, "name": cat.DRIVER[n].name, "move": num(x[n], 6), "diff": cat.DRIVER[n].diff, "effect": num(b * x[n], 6)}
             for n, (b, _) in r["betas"].items() if x.get(n) is not None]
    by_market = r["market"] * index
    group = _group_move(conn, r, d, x)
    rest = moved - by_market - sum(p["effect"] for p in parts) - (group or 0)
    return {"d": d, "ret": num(moved, 6), "market": {"name": name, "move": num(index, 6), "effect": num(by_market, 6)}, "parts": parts, "group": num(group, 6), "rest": num(rest, 6),
            "missing": [cat.DRIVER[n].name for n in r["betas"] if x.get(n) is None], "odd": abs(rest) > ODD * r["rest_sd"], "usual": num(r["rest_sd"], 6)}


def _group_move(conn, r: dict, day: date, x: dict) -> float | None:
    """같은 업종의 다른 종목들이 시장과 요소로 설명되지 않게 함께 움직인 몫. 비교할 종목이 다섯보다 적으면 None"""
    if not r["grp"]:
        return None
    kin = {k["symbol"]: k for k in conn.execute("SELECT symbol, market, betas FROM factor_stock WHERE run_id = %s AND grp = %s AND symbol <> %s",
                                                (r["run_id"], r["grp"], r["symbol"]))}
    index = {}
    for name in ("KOSPI", "KOSDAQ"):
        k = views.index_closes(conn, name, 5)
        index[name] = float(k[day] / k.shift(1)[day] - 1) if day in k.index[1:] else None
    left = []
    for p in conn.execute("SELECT DISTINCT ON (symbol) symbol, market, close::float8, diff::float8 FROM price_raw WHERE trade_date = %s AND symbol = ANY(%s) "
                          "ORDER BY symbol, source = 'DATA_GO_KR' DESC, revision DESC", (day, list(kin))):
        base, k = p["close"] - (p["diff"] or 0), kin[p["symbol"]]
        if p["diff"] is not None and base > 0 and index.get(p["market"]) is not None:
            left.append(p["close"] / base - 1 - k["market"] * index[p["market"]] - sum(b * x[n] for n, (b, _) in k["betas"].items() if x.get(n) is not None))
    return float(np.median(left)) if len(left) >= 5 else None


def moves(conn, day: date) -> dict[str, float | None]:
    """그 거래일에 맞춘 시장 요소의 하루 변화. 아직 받지 못한 값은 None"""
    days = [x["d"] for x in conn.execute("SELECT trade_date AS d FROM trading_calendar WHERE is_open AND trade_date <= %s ORDER BY 1 DESC LIMIT 12", (day,))][::-1]
    if len(days) < 2:
        return {}
    got = data.drivers(conn, pd.DatetimeIndex(pd.to_datetime(days)))
    last = conn.execute("SELECT series, max(obs_date) AS d FROM macro_latest WHERE obs_date BETWEEN %s AND %s GROUP BY 1", (day - timedelta(days=20), day)).fetchall()
    fresh = {r["series"]: r["d"] for r in last}
    out = {}
    for k, v in got.items():
        d = cat.DRIVER[k]
        new = max((fresh[s] for s in d.series if s in fresh), default=None)
        ready = new is not None and (new >= day if not d.before else True)      # 오늘 값이 아직이면 '변화 없음'이 아니라 모르는 것이다
        out[k] = float(v[-1]) if ready and np.isfinite(v[-1]) else None
    two = [float(r["v"]) for r in conn.execute(
        "SELECT sum(value) AS v FROM (SELECT DISTINCT ON (symbol, trade_date) trade_date, value FROM price_raw WHERE trade_date = ANY(%s) "
        "ORDER BY symbol, trade_date, source = 'DATA_GO_KR' DESC, revision DESC) x GROUP BY trade_date ORDER BY trade_date", (days[-2:],))]
    out["TURNOVER"] = float(np.log(two[1] / two[0])) if len(two) == 2 and min(two) > 0 else None
    return out


def after(conn, symbol: str) -> list[dict]:
    """최근 40거래일의 공시와, 같은 공시 뒤에 다른 종목들이 평균으로 움직인 크기"""
    rows = conn.execute(ROWS.format(more="NULL AS x") + "WHERE h.kind = 'EVENT' AND h.horizon IN (0, %s) AND h.cond IS NULL", (AFTER,)).fetchall()
    known, first = ({x["driver"]: x for x in rows if x["horizon"] == h} for h in (AFTER, 0))
    since = conn.execute("SELECT min(d) AS d FROM (SELECT trade_date AS d FROM trading_calendar WHERE is_open AND trade_date <= "
                         "(SELECT max(trade_date) FROM price_raw) ORDER BY 1 DESC LIMIT 40) x").fetchone()["d"]
    out = []
    for kind, (name, pattern) in cat.EVENTS.items():
        for r in conn.execute("SELECT DISTINCT rcept_dt AS d FROM disclosure WHERE symbol = %s AND rcept_dt >= %s AND report_nm ~ %s "
                              "AND report_nm !~ '정정|철회|취소|해지'", (symbol, since, pattern)):
            if (x := known.get(kind)):
                out.append({"d": r["d"], "name": name, "day": num(first[kind]["whole"], 6) if kind in first else None, "after": {"b": num(x["whole"], 6), "se": num(x["whole_se"], 6)}, "passed": x["passed"],
                            "n": x["n"] + x["later_n"], "id": x["id"]})
    return sorted(out, key=lambda x: x["d"], reverse=True)[:4]
