"""예측할 종목 고르기. D일에 쓸 목록을 D−1일까지의 자료로만 만든다."""

from datetime import date

import pandas as pd

from .prices import load_prices

MIN_DAYS = 130                 # 상장 뒤 거래일
MIN_VALUE = 2_000_000_000      # 20일 평균 거래대금 (원)
MIN_CLOSE = 1_000
VALUE_DAYS = 20

REASON_TEXT = {
    "종류": "보통주만 예측해요", "거래일": "상장한 지 얼마 안 돼 예측하지 않아요",
    "거래대금": "거래대금이 적어 예측하지 않아요", "가격": "1,000원 미만이라 예측하지 않아요",
    "거래제한": "거래정지, 정리매매, 관리종목은 예측하지 않아요", "권리확인": "가격 조정을 확인하고 있어요",
    "마지막날없음": "어제 거래 자료가 없어 예측하지 않아요",
}


def is_common_by_rule(symbol: str, name: str) -> bool:
    """종목 파일이 없는 과거 날짜용. 보통주 코드는 0으로 끝나고, 9로 시작하면 외국 회사다."""
    return (symbol.endswith("0") and not symbol.startswith("9") and "스팩" not in name
            and not name.endswith("리츠") and "부동산투자회사" not in name and "인프라" not in name)


def select(conn, last_day: date, symbols: list[str] | None = None) -> pd.DataFrame:
    """last_day(D−1)까지 본 종목별 판정. reasons가 비어 있으면 대상이다."""
    days = [r["trade_date"] for r in conn.execute(
        "SELECT trade_date FROM trading_calendar WHERE is_open AND trade_date <= %s ORDER BY 1 DESC LIMIT %s",
        (last_day, MIN_DAYS + 20)).fetchall()]
    # 130일을 넘는지만 보면 되므로 전체를 읽지 않는다
    df = load_prices(conn, last_day, since=days[-1], symbols=symbols)
    recent = df[df["trade_date"] >= pd.Timestamp(days[:VALUE_DAYS][-1])]
    last = df.groupby("symbol").tail(1).set_index("symbol")
    names = df.dropna(subset=["name"]).groupby("symbol")["name"].last()
    out = pd.DataFrame({
        "name": names.reindex(last.index).fillna(""), "close": last["close"], "last_date": last["trade_date"],
        "days": df.groupby("symbol").size().reindex(last.index).fillna(0).astype(int),
        # 거래가 없던 날도 0원으로 쳐서 항상 20으로 나눈다
        "avg_value": (recent.groupby("symbol")["value"].sum() / VALUE_DAYS).reindex(last.index).fillna(0.0),
    })
    # last_day까지 받은 종목 파일만 쓴다. 다음 날 아침 파일은 D−1에 알 수 없던 정보다
    snap = conn.execute("SELECT max(as_of) AS d FROM security_master WHERE as_of <= %s", (last_day,)).fetchone()["d"]
    if snap and (last_day - snap).days > 7:
        snap = None
    master = {r["symbol"]: r for r in conn.execute("SELECT * FROM security_master WHERE as_of = %s", (snap,))}
    pending = {r["symbol"] for r in conn.execute(
        "SELECT symbol FROM corp_action_now WHERE status = 'DETECTED' AND ex_date BETWEEN %s AND %s",
        (days[min(MIN_DAYS, len(days)) - 1], last_day))}

    def reasons(symbol, r) -> list[str]:
        m, found = master.get(symbol), []
        common = (m["group_code"] == "ST" and not m["is_spac"] and not m["is_preferred"]) if m \
            else is_common_by_rule(symbol, r["name"])
        checks = [("종류", common), ("마지막날없음", r["last_date"] == pd.Timestamp(last_day)),
                  ("거래일", r["days"] >= MIN_DAYS), ("거래대금", r["avg_value"] >= MIN_VALUE),
                  ("가격", r["close"] >= MIN_CLOSE), ("권리확인", symbol not in pending),
                  ("거래제한", not (m and (m["is_halted"] or m["is_delisting"] or m["is_managed"])))]
        found += [name for name, ok in checks if not ok]
        return found

    out["reasons"] = [reasons(s, r) for s, r in out.iterrows()]
    out["eligible"] = out["reasons"].str.len() == 0
    out.attrs["master_as_of"] = snap  # 없으면 거래 제한 조건을 뺀 판정이다
    return out.reset_index()
