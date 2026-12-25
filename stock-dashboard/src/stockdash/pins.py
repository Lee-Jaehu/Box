"""관심종목. 화면에서 바꿀 수 있는 목록은 이것 하나다."""

from . import us, views

MOST = 30


class Full(ValueError):
    pass


def load(conn) -> list[dict]:
    """나중에 넣은 것이 앞에 온다."""
    return conn.execute("SELECT symbol, name, us FROM pin ORDER BY at DESC, symbol").fetchall()


def add(conn, symbol: str, abroad: bool) -> list[dict] | None:
    """맨 앞에 넣는다. 이미 있으면 맨 앞으로 옮긴다. 화면에서 볼 수 없는 종목이면 None"""
    name = _us_name(conn, symbol) if abroad else views.name_of(conn, symbol)
    if name is None:
        return None
    with conn.transaction():
        conn.execute("LOCK TABLE pin IN SHARE ROW EXCLUSIVE MODE")     # 두 창에서 함께 넣어도 30개를 넘지 않게
        n = conn.execute("SELECT count(*) AS n FROM pin WHERE NOT (us = %s AND symbol = %s)", (abroad, symbol)).fetchone()["n"]
        if n >= MOST:
            raise Full(f"관심종목은 {MOST}개까지 넣을 수 있어요. 하나를 빼고 다시 넣어 주세요")
        conn.execute("INSERT INTO pin (symbol, us, name) VALUES (%s, %s, %s) ON CONFLICT (us, symbol) "
                     "DO UPDATE SET name = EXCLUDED.name, at = clock_timestamp()", (symbol, abroad, name))
    return load(conn)


def drop(conn, symbol: str, abroad: bool) -> list[dict]:
    conn.execute("DELETE FROM pin WHERE us = %s AND symbol = %s", (abroad, symbol))
    return load(conn)


def _us_name(conn, symbol: str) -> str | None:
    """미국 주식은 가졌던 종목만 화면에 있다."""
    if h := us.held(conn).get(symbol):
        return h["name"]
    return symbol if conn.execute("SELECT 1 FROM us_bars WHERE symbol = %s", (symbol,)).fetchone() else None
