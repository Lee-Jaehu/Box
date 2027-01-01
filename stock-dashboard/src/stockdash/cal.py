"""거래일 달력. 개장·마감 시각은 config/market_hours.toml에서만 읽는다."""

from datetime import date, datetime, time

from .config import KST


class CalendarGap(Exception):
    """달력에 없는 날짜를 물었다. 추측하지 않고 멈춘다."""


def _at(day: date, hhmm: str) -> datetime:
    return datetime.combine(day, time.fromisoformat(hhmm), KST)


def save_days(conn, days: dict[date, bool], hours: dict, source: str) -> int:
    special = {o["date"]: o for o in hours.get("override", [])}
    rows = []
    for day, is_open in days.items():
        h = special.get(day, hours["regular"])
        src = f"{source}, 시각: {h['source']}" if day in special else source
        rows.append((day, is_open, _at(day, h["open"]) if is_open else None,
                     _at(day, h["close"]) if is_open else None, src))
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO trading_calendar (trade_date, is_open, open_at, close_at, source) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (trade_date) DO UPDATE SET is_open = EXCLUDED.is_open, open_at = EXCLUDED.open_at, "
            "close_at = EXCLUDED.close_at, source = EXCLUDED.source, checked_at = now()", rows)
    return len(rows)


def get(conn, day: date) -> dict:
    row = conn.execute("SELECT * FROM trading_calendar WHERE trade_date = %s", (day,)).fetchone()
    if row is None:
        raise CalendarGap(f"{day}이 달력에 없습니다. 먼저 달력을 받으세요")
    return row


def _neighbor(conn, day: date, forward: bool) -> date:
    # 사이에 빠진 날이 있으면 '다음 거래일'이 틀릴 수 있으므로 날짜가 이어지는지도 확인한다
    op, agg = (">", "min") if forward else ("<", "max")
    found = conn.execute(f"SELECT {agg}(trade_date) AS d FROM trading_calendar WHERE is_open AND trade_date {op} %s",
                         (day,)).fetchone()["d"]
    if found is None:
        raise CalendarGap(f"{day} {'뒤' if forward else '앞'}의 거래일이 달력에 없습니다")
    lo, hi = sorted((day, found))
    n = conn.execute("SELECT count(*) AS n FROM trading_calendar WHERE trade_date > %s AND trade_date < %s",
                     (lo, hi)).fetchone()["n"]
    if n != (hi - lo).days - 1:
        raise CalendarGap(f"{lo}과 {hi} 사이에 달력에 없는 날이 있습니다")
    return found


def next_open(conn, day: date) -> date:
    return _neighbor(conn, day, True)


def prev_open(conn, day: date) -> date:
    return _neighbor(conn, day, False)


def open_days(conn, start: date, end: date) -> list[date]:
    rows = conn.execute("SELECT trade_date FROM trading_calendar WHERE is_open AND trade_date BETWEEN %s AND %s "
                        "ORDER BY 1", (start, end)).fetchall()
    return [r["trade_date"] for r in rows]


def warnings(conn, today: date) -> list[str]:
    """사람이 시각을 넣어야 하는 날이 비어 있으면 알려준다."""
    found = []
    first = conn.execute("SELECT trade_date, source FROM trading_calendar WHERE is_open AND trade_date >= %s "
                         "AND trade_date = (SELECT min(trade_date) FROM trading_calendar WHERE is_open AND "
                         "date_trunc('year', trade_date) = date_trunc('year', %s::date + 31))",
                         (today, today)).fetchone()
    if first and "시각:" not in first["source"]:
        found.append(f"{first['trade_date']}은 새해 첫 거래일입니다. 개장 시각을 market_hours.toml에 넣어 주세요")
    if today.month in (10, 11):
        n = conn.execute("SELECT count(*) AS n FROM trading_calendar WHERE source LIKE '%%시각:%%' AND "
                         "date_trunc('month', trade_date) = %s", (date(today.year, 11, 1),)).fetchone()["n"]
        if n == 0:
            found.append("수능일 개장 시각이 없습니다. KRX 공지를 확인해 market_hours.toml에 넣어 주세요")
    return found
