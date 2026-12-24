"""PostgreSQL 저장. 원본은 추가만 하고, 값이 달라졌을 때만 새 개정을 넣는다."""

from contextlib import contextmanager
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import ROOT
from .parse import payload_hash

PRICE_COLS = ("source", "trade_date", "symbol", "name", "market", "open", "high", "low", "close", "diff",
              "volume", "value", "shares", "ex_code")
INDEX_COLS = ("source", "trade_date", "index_code", "open", "close")
MASTER_COLS = ("symbol", "isin", "name", "market", "group_code", "is_spac", "is_preferred", "is_halted",
               "is_delisting", "is_managed", "warn_code", "overheat_code", "listed_on")


def connect(dsn: str) -> psycopg.Connection:
    # 자동 준비문을 끈다. 조건 값을 모르는 실행 계획으로 바뀌면 시세 조회가 0.4초에서 25초로 느려진다
    return psycopg.connect(dsn, autocommit=True, row_factory=dict_row, prepare_threshold=None,
                           options="-c timezone=Asia/Seoul")


def init_schema(conn, path: Path = ROOT / "db" / "schema.sql") -> None:
    if conn.execute("SELECT to_regclass('price_raw') AS t").fetchone()["t"]:
        raise RuntimeError("이미 만들어진 DB입니다")
    with conn.transaction():
        conn.execute(path.read_text(encoding="utf-8"))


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


def _save_revisions(conn, table: str, cols: tuple, key: tuple, rows: list[dict]) -> int:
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
        return cur.rowcount


def save_prices(conn, rows: list[dict]) -> int:
    return _save_revisions(conn, "price_raw", PRICE_COLS, ("source", "trade_date", "symbol"), rows)


def save_index(conn, rows: list[dict]) -> int:
    return _save_revisions(conn, "index_raw", INDEX_COLS, ("source", "trade_date", "index_code"), rows)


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


def save_disclosures(conn, rows: list[dict]) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO disclosure (rcept_no, symbol, corp_code, report_nm, rcept_dt, usable_from) "
            "VALUES (%(rcept_no)s, %(symbol)s, %(corp_code)s, %(report_nm)s, %(rcept_dt)s, %(usable_from)s) "
            "ON CONFLICT DO NOTHING", rows)
        return cur.rowcount


def alert(conn, level: str, message: str) -> None:
    conn.execute("INSERT INTO alert_log (level, message) VALUES (%s, %s)", (level, message))
