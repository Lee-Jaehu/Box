"""화면이 부르는 API. 이 프로그램은 증권사 키를 읽지 않고 증권사에 접속하지 않는다.

화면이 바꿀 수 있는 것은 관심종목(pin) 하나다. DB 계정도 그만큼만 쓸 수 있게 나눈다(deploy/web_role.sql).
"""

import logging
import os
import re
from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import brief, db, forecast_view, health, model_view, pins, scorecard, us, views
from .brain import live
from .brain import view as factor_view
from .config import KST, ROOT, Settings
from .costs import load_costs

log = logging.getLogger("stockdash")
DIST = ROOT / "web" / "dist"
SYMBOL = r"^[0-9A-Z]{6}$"
US_SYMBOL = r"^[0-9A-Z./-]{1,16}$"      # BRK/B 같은 종목이 있어 주소가 아니라 조건으로 받는다
TOUCH = ("INSERT INTO quote_watch (symbol, touched_at) VALUES (%s, now()) "
         "ON CONFLICT (symbol) DO UPDATE SET touched_at = EXCLUDED.touched_at")

Days = Annotated[int, Query(ge=20, le=250)]


class Pin(BaseModel):
    symbol: str
    us: bool = False


def by_screen(x_stockdash: Annotated[str | None, Header()] = None) -> None:
    """다른 사이트가 내 브라우저를 시켜 목록을 바꾸지 못하게 한다. 이 머리글을 붙이려면 브라우저가 먼저 허락을 묻는데, 우리는 답하지 않는다."""
    if x_stockdash != "1":
        raise HTTPException(403, "대시보드 화면에서만 변경 가능")


def create_app(settings: Settings, connect=None, dist=DIST) -> FastAPI:
    connect = connect or (lambda: db.connect(settings.dsn))
    app = FastAPI(title="stockdash", docs_url=None, redoc_url=None, openapi_url=None)
    # 다른 사이트가 내 브라우저를 통해 이 주소를 읽지 못하게 접속 이름을 제한한다. CORS도 열지 않는다
    hosts = [h.strip() for h in os.environ.get("STOCKDASH_HOSTS", "").split(",") if h.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *hosts])
    costs = load_costs(settings.costs_file)

    def conn() -> Iterator[psycopg.Connection]:
        with connect() as c:
            yield c

    Conn = Annotated[psycopg.Connection, Depends(conn)]

    def clock(c) -> tuple[datetime, bool]:
        demo = db.demo_now(c)
        return (datetime.fromisoformat(demo), True) if demo else (datetime.now(KST), False)

    @app.exception_handler(psycopg.OperationalError)
    def no_db(_: Request, e: Exception):
        log.error("DB 연결 실패: %s", type(e).__name__)
        return JSONResponse({"detail": "데이터베이스 연결 실패"}, 503)

    @app.exception_handler(psycopg.errors.UndefinedTable)
    def no_table(_: Request, __: Exception):
        return JSONResponse({"detail": "데이터베이스 초기화 필요"}, 503)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        res = await call_next(request)
        if request.url.path.startswith("/api/"):
            res.headers["Cache-Control"] = "no-store"
        res.headers["X-Frame-Options"] = "DENY"
        res.headers["X-Content-Type-Options"] = "nosniff"
        return res

    @app.get("/api/state")
    def state(c: Conn):
        now, demo = clock(c)
        return views.state(c, now, demo)

    @app.get("/api/sources")
    def sources(c: Conn):
        return health.sources(c, clock(c)[0])

    @app.get("/api/summary")
    def summary(c: Conn):
        return {"market": views.market(c), "account": views.holdings(c, costs), "performance": views.performance(c),
                "signals": forecast_view.brief(c, clock(c)[0]), "us": us.view(c)}

    @app.get("/api/brief")
    def morning(c: Conn, day: Annotated[date | None, Query(alias="date")] = None):
        return brief.view(c, clock(c)[0], day)

    def with_change(c, rows: list[dict]) -> list[dict]:
        at = views.changes(c, [r["symbol"] for r in rows if not r["us"]])
        return [r | {"change": None if r["us"] else at.get(r["symbol"])} for r in rows]

    @app.get("/api/pins")
    def pinned(c: Conn):
        return with_change(c, pins.load(c))

    @app.post("/api/pins", dependencies=[Depends(by_screen)])
    def pin(c: Conn, p: Pin):
        if not re.fullmatch(US_SYMBOL if p.us else SYMBOL, p.symbol):
            raise HTTPException(404, "종목을 찾을 수 없음")
        try:
            rows = pins.add(c, p.symbol, p.us)
        except pins.Full as e:
            raise HTTPException(409, str(e)) from None
        if rows is None:
            raise HTTPException(404, "미국 주식은 보유 종목만 추가 가능" if p.us else "종목을 찾을 수 없음")
        return with_change(c, rows)

    @app.delete("/api/pins", dependencies=[Depends(by_screen)])
    def unpin(c: Conn, symbol: Annotated[str, Query(max_length=16)], abroad: Annotated[bool, Query(alias="us")] = False):
        return with_change(c, pins.drop(c, symbol, abroad))

    @app.get("/api/signals")
    def signals(c: Conn, day: Annotated[date | None, Query(alias="date")] = None):
        out = forecast_view.signals(c, clock(c)[0], day)
        if out["current"]:                    # 모델이 고른 종목의 현재가를 watch가 받아 오게 한다
            with c.cursor() as cur:
                cur.executemany(TOUCH, [(r["symbol"],) for r in out["rows"] if r["candidate"]])
        return out

    @app.get("/api/scorecard")
    def score(c: Conn, version: Annotated[str | None, Query(max_length=20)] = None):
        return scorecard.card(c, clock(c)[0], version)

    @app.get("/api/positions")
    def positions(c: Conn):
        account = views.holdings(c, costs)
        exp = forecast_view.expected(c, clock(c)[0], [r["symbol"] for r in account["rows"]]) if account else {}
        return {"account": account, "performance": views.performance(c), "expected": exp, "us": us.view(c),
                "costs": {"fee": costs.fee, "tax": costs.tax, "slippage": costs.slippage}}

    @app.get("/api/symbols")
    def symbols(c: Conn, q: Annotated[str, Query(max_length=30)] = ""):
        return views.search(c, q)

    @app.get("/api/symbols/{symbol}/chart")
    def chart(c: Conn, symbol: str, days: Days = 60):
        if not re.fullmatch(SYMBOL, symbol) or (out := views.chart(c, symbol, days, clock(c)[0])) is None:
            raise HTTPException(404, "종목을 찾을 수 없음")
        c.execute(TOUCH, (symbol,))
        return out | {"forecast": forecast_view.stock(c, clock(c)[0], symbol, out.pop("closes"))}

    @app.get("/api/symbols/{symbol}/factors")
    def stock_factors(c: Conn, symbol: str):
        if not re.fullmatch(SYMBOL, symbol):
            raise HTTPException(404, "종목을 찾을 수 없음")
        return factor_view.stock(c, symbol)

    @app.get("/api/brain/movers")
    def movers(c: Conn):
        return live.movers(c, clock(c)[0])

    @app.get("/api/brain/{symbol}")
    def why_moving(c: Conn, symbol: str):
        if not re.fullmatch(SYMBOL, symbol) or (out := live.stock(c, clock(c)[0], symbol)) is None:
            raise HTTPException(404, "종목을 찾을 수 없음")
        c.execute(TOUCH, (symbol,))           # 화면에서 보는 동안에는 이 종목도 1분마다 나눈다
        return out

    @app.get("/api/factors")
    def factors(c: Conn):
        return factor_view.overview(c)

    @app.get("/api/factors/one")
    def factor(c: Conn, hypo: Annotated[str, Query(alias="id", max_length=80)]):
        if (out := factor_view.detail(c, hypo)) is None:
            raise HTTPException(404, "검증 결과 없음")
        return out

    @app.get("/api/us/chart")
    def us_chart(c: Conn, symbol: Annotated[str, Query(pattern=US_SYMBOL)], days: Days = 60):
        if (out := views.us_chart(c, symbol, days, clock(c)[0])) is None:
            raise HTTPException(404, "미국 주식은 보유 종목만 조회 가능")
        return out | {"forecast": forecast_view.EMPTY}

    @app.get("/api/market")
    def market(c: Conn, days: Days = 60):
        return views.market(c, days)

    @app.get("/api/model")
    def model(c: Conn):
        return model_view.model(c)

    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True))
    else:
        @app.get("/", response_class=HTMLResponse)
        def not_built():
            return "<meta charset=utf-8><p>화면 파일이 없습니다. <code>cd web &amp;&amp; npm ci &amp;&amp; " \
                   "npm run build</code>를 실행한 뒤 다시 시작하세요.</p>"
    return app
