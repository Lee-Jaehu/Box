"""PostgreSQL 저장. 원본은 추가만 하고, 값이 달라졌을 때만 새 개정을 넣는다."""

from contextlib import contextmanager
from datetime import date, datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import ROOT
from .parse import payload_hash

PRICE_COLS = ("source", "trade_date", "symbol", "name", "market", "open", "high", "low", "close", "diff",
              "volume", "value", "shares", "ex_code")
INDEX_COLS = ("source", "trade_date", "index_code", "open", "close")
MASTER_COLS = ("symbol", "isin", "name", "market", "group_code", "is_spac", "is_preferred", "is_halted",
               "is_delisting", "is_managed", "warn_code", "overheat_code", "listed_on", "sector")


def connect(dsn: str) -> psycopg.Connection:
    # 자동 준비문을 끈다. 조건 값을 모르는 실행 계획으로 바뀌면 시세 조회가 0.4초에서 25초로 느려진다
    return psycopg.connect(dsn, autocommit=True, row_factory=dict_row, prepare_threshold=None,
                           options="-c timezone=Asia/Seoul")


# (파일, 그 파일이 만드는 표). 표가 있으면 이미 적용한 것이다
SCHEMAS = [("schema.sql", "price_raw"), ("002_screens.sql", "account_now"),
           ("003_model.sql", "model_check"), ("004_observe.sql", "prediction_run"),
           ("005_us.sql", "us_daily"), ("006_us_bars.sql", "us_bars"),
           ("007_collect.sql", "collect_state"), ("008_factors.sql", "factor_hypo"), ("009_brief.sql", "brief"), ("010_moves.sql", "move"),
           ("011_screen.sql", "screen_test"), ("012_surge.sql", "surge_scan"), ("013_spot.sql", "spot_day"), ("014_paper.sql", "paper_run"),
           ("015_simulation.sql", "sim_run"), ("016_sim_ai.sql", "sim_idea"), ("017_ai_saving.sql", "agent_gate"),
           ("018_login.sql", "passkey"), ("019_approval.sql", "approval_check"),
           ("020_paper_guard.sql", "paper_holding")]


def init_schema(conn) -> list[str]:
    """아직 없는 표만 만든다. 이미 쌓은 자료는 건드리지 않는다."""
    done = []
    for name, table in SCHEMAS:
        if not conn.execute("SELECT to_regclass(%s) AS t", (table,)).fetchone()["t"]:
            with conn.transaction():
                conn.execute((ROOT / "db" / name).read_text(encoding="utf-8"))
            done.append(name)
    return done


def demo_now(conn) -> str | None:
    """예시 자료로 채운 DB면 그 자료의 고정 시각을 돌려준다."""
    row = conn.execute("SELECT value FROM app_meta WHERE key = 'demo_now'").fetchone()
    return row["value"] if row else None


@contextmanager
def lock(conn, name: str):
    """같은 작업이 두 번 동시에 돌지 않게 한다. 연결이 끊기면 저절로 풀린다."""
    got = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS ok", (f"stockdash:{name}",)).fetchone()["ok"]
    if not got:
        raise RuntimeError(f"{name} 작업이 이미 돌고 있습니다")
    try:
        yield
    finally:
        if not conn.closed:
            conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"stockdash:{name}",))


def save_revisions(conn, table: str, cols: tuple, key: tuple, rows: list[dict]) -> int:
    """마지막 개정과 값이 다른 행만 넣는다. 정정이 원래 값으로 되돌아온 경우도 새 개정으로 남는다."""
    if not rows:
        return 0
    data = [(*(r[c] for c in cols), payload_hash({c: r[c] for c in cols})) for r in rows]
    on = " AND ".join(f"t.{k} = n.{k}" for k in key)
    names = ", ".join(cols)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(f"CREATE TEMP TABLE incoming (LIKE {table}) ON COMMIT DROP")
        for col in ("id", "revision", "received_at"):
            cur.execute(f"ALTER TABLE incoming DROP COLUMN IF EXISTS {col}")
        with cur.copy(f"COPY incoming ({names}, payload_hash) FROM STDIN") as copy:
            for d in data:
                copy.write_row(d)
        cur.execute(f"""
            INSERT INTO {table} ({names}, payload_hash, revision)
            SELECT {", ".join(f"n.{c}" for c in cols)}, n.payload_hash, coalesce(l.revision, 0) + 1
            FROM incoming n LEFT JOIN LATERAL (
              SELECT revision, payload_hash FROM {table} t WHERE {on} ORDER BY revision DESC LIMIT 1) l ON true
            WHERE l.payload_hash IS DISTINCT FROM n.payload_hash""")
        saved = cur.rowcount
        cur.execute("DROP TABLE incoming")  # 바깥 거래 안에서 여러 번 불러도 되게 바로 지운다
        return saved


def save_prices(conn, rows: list[dict]) -> int:
    return save_revisions(conn, "price_raw", PRICE_COLS, ("source", "trade_date", "symbol"), rows)


def save_index(conn, rows: list[dict]) -> int:
    return save_revisions(conn, "index_raw", INDEX_COLS, ("source", "trade_date", "index_code"), rows)


def save_master(conn, as_of: date, rows: list[dict]) -> int:
    """하루의 첫 파일만 저장한다. 장 시작 전 07:30에 받은 상태가 그날의 기준이다."""
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO security_master (as_of, {', '.join(MASTER_COLS)}) "
            f"VALUES (%s, {', '.join(['%s'] * len(MASTER_COLS))}) ON CONFLICT DO NOTHING",
            [(as_of, *(r[c] for c in MASTER_COLS)) for r in rows])
        return cur.rowcount


def save_schedules(conn, rows: list[dict]) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO corp_schedule (symbol, kind, ex_date, payload, payload_hash) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT DO NOTHING",
            [(r["symbol"], r["kind"], r["ex_date"], Jsonb(r["payload"]), payload_hash(r["payload"])) for r in rows])
        return cur.rowcount


def save_dividends(conn, rows: list[dict]) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO cash_dividend (symbol, record_date, ex_date, pay_date, amount, payload, payload_hash) VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT DO NOTHING",
            [(r["symbol"], r["record_date"], r["ex_date"], r["pay_date"], r["amount"], Jsonb(r["payload"]), payload_hash(r["payload"]))
             for r in rows])
        return cur.rowcount if rows else 0


def save_disclosures(conn, rows: list[dict], at: datetime | None = None) -> int:
    """at은 우리가 받은 시각. 공시 목록에는 시각이 없어, 장중에는 이것을 알려진 시각으로 쓴다."""
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO disclosure (rcept_no, symbol, corp_code, report_nm, rcept_dt, usable_from, received_at) "
            "VALUES (%(rcept_no)s, %(symbol)s, %(corp_code)s, %(report_nm)s, %(rcept_dt)s, %(usable_from)s, coalesce(%(at)s, now())) "
            "ON CONFLICT DO NOTHING", [{"at": at, **r} for r in rows])
        return cur.rowcount


def save_breadth(conn, day: date, b: dict) -> None:
    conn.execute("INSERT INTO breadth_daily (trade_date, universe, above20, surge, plunge) "
                 "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (trade_date) DO UPDATE SET universe = EXCLUDED.universe, "
                 "above20 = EXCLUDED.above20, surge = EXCLUDED.surge, plunge = EXCLUDED.plunge, at = now()",
                 (day, b["universe"], b["above20"], b["surge"], b["plunge"]))


def alert(conn, level: str, message: str) -> None:
    conn.execute("INSERT INTO alert_log (level, message) VALUES (%s, %s)", (level, message))
