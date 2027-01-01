"""변동 원인 시험이 함께 쓰는 작은 시장. 시장·업종·환율을 따라가는 정도를 심어 두고 되찾는지 본다."""

from datetime import date, datetime, time, timedelta

import numpy as np
from fake import is_open
from psycopg.types.json import Jsonb

from stockdash import account, cal, db, pins
from stockdash.brain import run
from stockdash.config import KST, load_hours

DAY = date(2026, 12, 29)               # 화요일
A, B, C = "000010", "000020", "000030"
NAMES = {A: "가상전자", B: "가상반도체", C: "가상식품"}
TRUE = {A: {"market": 1.3, "sector": 0.7, "fx": -0.5, "sd": 0.015}, B: {"market": 0.9, "sector": 1.1, "fx": 0, "sd": 0.02}, C: {"market": 0.6, "sector": 0, "fx": 0, "sd": 0.01}}


def at(hhmm, day=DAY):
    return datetime.combine(day, time.fromisoformat(hhmm), KST)


def fill(conn, settings, days=300):
    """A와 B는 업종 0013, C는 업종 지수가 없는 종목. A만 환율과 확인된 관계가 있다."""
    rng = np.random.default_rng(7)
    cal.save_days(conn, {d: is_open(d) for i in range(days * 7 // 5 + 80) if (d := DAY + timedelta(40) - timedelta(i))}, load_hours(settings.hours_file), "시험")
    past = cal.open_days(conn, DAY - timedelta(days=days * 7 // 5), DAY - timedelta(days=1))
    T = len(past)
    m, s, fx = rng.normal(0, 0.01, T), rng.normal(0, 0.008, T), rng.normal(0, 0.004, T)
    kospi, kosdaq, won = 3000 * np.cumprod(1 + m), 900 * np.cumprod(1 + rng.normal(0, 0.01, T)), 1450 * np.exp(np.cumsum(fx))
    sector = 1000 * np.cumprod(1 + 1.1 * m + s)
    db.save_index(conn, [{"source": "KIS", "trade_date": d, "index_code": code, "open": c, "close": round(float(c), 4)}
                         for code, v in (("KOSPI", kospi), ("KOSDAQ", kosdaq)) for d, c in zip(past, v, strict=True)])
    rows = []
    for sym, t in TRUE.items():
        r = t["market"] * m + t["sector"] * s + t["fx"] * fx + rng.normal(0, t["sd"], T)
        c = np.round(50_000 * np.cumprod(1 + r))
        rows += [{"source": "DATA_GO_KR", "trade_date": d, "symbol": sym, "name": NAMES[sym], "market": "KOSPI", "open": c[i], "high": c[i], "low": c[i], "close": c[i],
                  "diff": c[i] - (c[i - 1] if i else c[i]), "volume": 1000, "value": 10**9, "shares": 10**6, "ex_code": None} for i, d in enumerate(past)]
    db.save_prices(conn, rows)
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO sector_daily (code, trade_date, close) VALUES ('0013', %s, %s)", [(d, float(c)) for d, c in zip(past, sector, strict=True)])
        cur.executemany("INSERT INTO macro_raw (series, obs_date, value, name, source, revision, payload_hash) VALUES ('USDKRW', %s, %s, '원·달러 환율', 'kis', 1, %s)",
                        [(d, round(float(v), 4), str(d)) for d, v in zip(past, won, strict=True)])
        cur.executemany("INSERT INTO security_master (as_of, symbol, isin, name, market, group_code, is_spac, is_preferred, is_halted, is_delisting, is_managed, warn_code, overheat_code, "
                        "sector) VALUES (%s, %s, 'x', %s, 'KOSPI', 'ST', false, false, false, false, false, '00', '0', %s)", [(DAY, k, n, None if k == C else "0013") for k, n in NAMES.items()])
    run.register(conn)
    conn.execute("INSERT INTO factor_run (as_of, first, split, fit_days, tested, passed, info, code_commit) VALUES (%s, %s, %s, 200, 1, 1, '{}', 'x')", (past[-2], past[0], past[-40]))
    conn.execute("INSERT INTO factor_stock (run_id, symbol, grp, n, market, rest_sd, betas) VALUES (1, %s, '반도체', 500, 1.3, 0.015, %s)", (A, Jsonb({"USDKRW": [-0.5, 0.05]})))
    shape = np.linspace(0.2, 1, 79)
    conn.execute("INSERT INTO move_shape (as_of, share, rows, days) VALUES (%s, %s, 1800, 60)", (past[-1], [float(x) for x in shape]))
    account.save_now(conn, {"holdings": [{"symbol": A, "name": NAMES[A], "qty": 1, "avg": 1, "cost": 1, "price": 1, "value": 1, "pnl": 0, "bought_today": 0}],
                            "total": 1, "stock": 1, "cash": 0, "cost": 1}, at("08:00"))
    pins.add(conn, B, False)
    return {"last": {k: float(conn.execute("SELECT close FROM price_raw WHERE symbol = %s ORDER BY trade_date DESC LIMIT 1", (k,)).fetchone()["close"]) for k in NAMES}, "won": round(float(won[-1]), 4)}


def quote(conn, now, base, **moves):
    """지금 가격을 적는다. moves는 종목 이름 앞글자 → 전일 종가에서 움직인 비율"""
    from stockdash.watch import save_quotes
    rows = [{"symbol": s, "price": round(base["last"][s] * (1 + r)), "base": base["last"][s], "open": 1, "high": 1, "low": 1, "volume": 100, "value": 100}
            for k, r in moves.items() if (s := {"a": A, "b": B, "c": C}[k])]
    save_quotes(conn, rows, now.date(), now)
