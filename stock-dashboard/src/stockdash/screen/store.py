"""조건검색 화면이 쓰는 것. 시험한 조건은 모두 세고, 가린 기간은 저장할 때 한 번만 열고, 그 뒤는 날마다 적은 종목으로만 채점한다."""

import threading
from collections import OrderedDict

import numpy as np
from psycopg.types.json import Jsonb

from ..model.rules import COST
from . import exam, fields
from .exam import Cube

SHELF = 16                     # 기억해 두는 정보의 수. 하나에 8MB쯤이다
BASE = ("t", "col", "close", "low", "open", "shut", "kospi", "kospi_open", "u:path", "u:win", "r:UP", "r:SIDE", "r:DOWN", "r:VOL_HI", "r:VOL_LO", "f:mcap")
SHOWN = 30                     # 화면에 보이는 시험한 조건의 수
ROWS = 200                     # 한 번에 보내는 종목 수


class Locked(Exception):
    """예측 모델의 실험을 등록하기 전. 같은 기간의 성적을 먼저 보면 실험을 고치게 된다."""


class Shelf:
    """가장 새 묶음의 배열을 기억한다. 조건에 쓰는 정보만 읽는다."""

    def __init__(self):
        self._lock, self._set, self._parts = threading.Lock(), None, OrderedDict()

    def head(self, conn) -> dict | None:
        with self._lock:
            return self._head(conn)

    def _head(self, conn) -> dict | None:
        now = conn.execute("SELECT as_of, at FROM screen_set ORDER BY as_of DESC LIMIT 1").fetchone()
        if now and (self._set is None or self._set["at"] != now["at"]):
            self._set = conn.execute("SELECT as_of, at, info FROM screen_set WHERE as_of = %s", (now["as_of"],)).fetchone()
            self._parts.clear()
        return now and self._set

    def cube(self, conn, conds: list[dict], more: tuple[str, ...] = ()) -> Cube:
        with self._lock:
            head, out = self._head(conn), {}
            for k in dict.fromkeys([*BASE, *more, *(f"f:{c['f']}" for c in conds)]):
                if k not in self._parts:
                    if k not in head["info"]["parts"]:
                        raise fields.BadCondition(f"{fields.FIELD[k[2:]].name}: 수집한 자료 없음")
                    kind, shape = head["info"]["parts"][k]
                    row = conn.execute("SELECT body FROM screen_part WHERE as_of = %s AND part = %s", (head["as_of"], k), binary=True).fetchone()
                    self._parts[k] = np.frombuffer(row["body"], dtype=kind).reshape(shape)
                self._parts.move_to_end(k)
                out[k] = self._parts[k]
            for k in [k for k in self._parts if k not in BASE][:-SHELF]:
                del self._parts[k]
            return Cube(head["info"], out)


# ───────────── 1. 종목 찾기 ─────────────
def match(conn, shelf: Shelf, conds: list[dict]) -> dict:
    c = shelf.cube(conn, conds)
    rows = exam.matching(c, conds)
    key = fields.key(conds)
    seen = conn.execute("SELECT (SELECT count(*) FROM screen_test WHERE hash = %s) AS tested, (SELECT id FROM screen_saved WHERE hash = %s) AS saved", (key, key)).fetchone()
    return {"as_of": c.day(-1), "conds": conds, "text": [fields.text(x) for x in conds], "key": key, "tested": seen["tested"] > 0, "saved": seen["saved"],
            "columns": [{"f": k, "name": fields.FIELD[k].name, "unit": fields.FIELD[k].unit, "kind": fields.FIELD[k].kind} for k in dict.fromkeys(x["f"] for x in conds)],
            "total": len(rows), "of": int((c.parts["t"] == c.T - 1).sum()), "rows": rows[:ROWS]}


# ───────────── 2. 시험과 저장 ─────────────
def locked(conn) -> bool:
    return not conn.execute("SELECT EXISTS (SELECT 1 FROM trial_log) AS x").fetchone()["x"]


def tested(conn) -> int:
    return conn.execute("SELECT count(*) AS n FROM screen_test").fetchone()["n"]


def _only_one(conn) -> None:
    """두 창에서 동시에 눌러도 수를 잘못 세지 않게 한다. 거래가 끝나면 풀린다."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('stockdash:screen_test'))")


def _count(conn, c: Cube, conds: list[dict]) -> tuple[dict, dict | None]:
    """성적을 내면서 센다. 같은 조건을 다시 보는 것은 세지 않는다."""
    got = exam.opened(c, conds)
    b = exam.best(got["rows"])
    found = [b[k] for k in ("h", "n", "b", "se", "p")] if b else [None, max(r["n"] for r in got["rows"]), None, None, None]
    conn.execute("INSERT INTO screen_test (hash, conds, as_of, h, n, b, se, p) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                 (fields.key(conds), Jsonb(conds), c.day(-1), *found))
    return got, b


def test(conn, shelf: Shelf, conds: list[dict]) -> dict:
    if locked(conn):
        raise Locked
    c = shelf.cube(conn, conds)
    with conn.transaction():
        _only_one(conn)
        got, b = _count(conn, c, conds)
        n = tested(conn)
    return {"open": got, "h": b and b["h"], "tests": n, "level": exam.level(n), "passed": bool(b and b["p"] < exam.level(n))}


def save(conn, shelf: Shelf, name: str, conds: list[dict]) -> int:
    """가린 기간을 연다. 되돌릴 수 없다. 이미 저장한 조건이면 이름만 바꾸고 다시 보인다."""
    if locked(conn):
        raise Locked
    c = shelf.cube(conn, conds)
    with conn.transaction():
        _only_one(conn)
        old = conn.execute("SELECT id FROM screen_saved WHERE hash = %s", (fields.key(conds),)).fetchone()
        if old:
            edit(conn, old["id"], name, False)
            return old["id"]
        got, b = _count(conn, c, conds)
        later = exam.sealed(c, conds)
        h = b["h"] if b else 20
        s = next(r for r in later["rows"] if r["h"] == h)
        seq = conn.execute("SELECT count(*) + 1 AS n FROM screen_saved").fetchone()["n"]
        return conn.execute(
            "INSERT INTO screen_saved (hash, name, conds, as_of, seal_from, tests, seq, h, n, b, p, seal_n, seal_b, seal_p, body) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (fields.key(conds), name, Jsonb(conds), c.day(-1), c.day(c.seal), tested(conn), seq, h, b["n"] if b else max(r["n"] for r in got["rows"]),
             b and b["b"], b and b["p"], s["n"], s.get("b"), s.get("p"), Jsonb({"open": got, "seal": later}))).fetchone()["id"]


def edit(conn, id_: int, name: str | None, hidden: bool | None) -> bool:
    return conn.execute("UPDATE screen_saved SET name = coalesce(%s, name), hidden = coalesce(%s, hidden) WHERE id = %s", (name, hidden, id_)).rowcount > 0


# ───────────── 3. 화면 ─────────────
def overview(conn, shelf: Shelf) -> dict:
    head = shelf.head(conn)
    n = tested(conn)
    cover = head["info"]["cover"] if head else {}
    options = head["info"]["options"] if head else {}
    saved = conn.execute("SELECT * FROM screen_saved WHERE NOT hidden ORDER BY id DESC").fetchall()
    count = conn.execute("SELECT count(*) AS n, count(*) FILTER (WHERE hidden) AS hidden FROM screen_saved").fetchone()
    past = conn.execute("SELECT t.conds, t.h, t.n, t.b, t.p, t.as_of, s.id AS saved FROM screen_test t LEFT JOIN screen_saved s USING (hash) ORDER BY t.at DESC LIMIT %s", (SHOWN,)).fetchall()
    return {
        "as_of": head and head["as_of"], "from": head and head["info"]["days"][0], "seal_from": head and head["info"]["days"][max(0, len(head["info"]["days"]) - exam.SEALED)],
        "locked": locked(conn), "tests": n, "level": exam.level(max(n, 1)), "opened": count["n"], "hidden": count["hidden"],
        "rules": {"sealed": exam.SEALED, "gap": exam.GAP, "least": exam.LEAST, "cost": COST, "judged": exam.JUDGED, "level": exam.LEVEL},
        "fields": [{"id": f.id, "group": f.group, "name": f.name, "how": f.how, "start": f.start or (options.get(f.id) or [""])[0] if f.kind == "pick" else f.start,
                    "unit": f.unit, "kind": f.kind, "op": f.op, "options": options.get(f.id, f.options), "cover": cover.get(f.id)} for f in fields.FIELDS],
        "saved": [_saved(conn, shelf, s) for s in saved],
        "past": [{**r, "text": [fields.text(x) for x in r["conds"]]} for r in past]}


def _saved(conn, shelf: Shelf, s: dict) -> dict:
    now = live(conn, shelf, s)
    return {k: s[k] for k in ("id", "name", "conds", "as_of", "seal_from", "tests", "seq", "h", "n", "b", "p", "seal_n", "seal_b", "seal_p")} | {
        "text": [fields.text(x) for x in s["conds"]], "open": s["body"]["open"], "seal": s["body"]["seal"], "live": now, "state": state_of(s, now),
        "level": exam.level(s["tests"]), "seal_level": exam.LEVEL / s["seq"]}


def live(conn, shelf: Shelf, s: dict) -> dict | None:
    """저장한 뒤의 성적. 그 뒤로 새 거래일이 없으면 None"""
    rows = conn.execute("SELECT trade_date, symbols FROM screen_hit WHERE saved_id = %s ORDER BY trade_date", (s["id"],)).fetchall()
    try:
        c = shelf.cube(conn, s["conds"])
    except fields.BadCondition:          # 자료가 끊긴 정보를 쓰는 조건
        return None
    at = {d: t for t, d in enumerate(c.info["days"])}
    if not rows or str(s["as_of"]) not in at:
        return None
    where = {x: i for i, x in enumerate(c.info["symbols"])}
    own = [(at[str(r["trade_date"])], [where[x] for x in r["symbols"] if x in where]) for r in rows if str(r["trade_date"]) in at]
    return exam.since_saved(c, s["conds"], at[str(s["as_of"])], own) | {"days": len(own), "now": len(own[-1][1])}


def state_of(s: dict, now: dict | None) -> str:
    """확인한 조건도 저장한 뒤 30건이 넘게 쌓여 방향이 뒤집히면 '약화'다."""
    r = next((r for r in now["rows"] if r["h"] == s["h"]), None) if now else None
    return "약화" if s["verdict"] == "확인" and r and r["n"] >= exam.LEAST and r["b"] * s["b"] <= 0 else s["verdict"]
