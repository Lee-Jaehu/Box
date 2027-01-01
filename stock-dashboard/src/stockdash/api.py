"""화면이 부르는 API. 이 프로그램은 증권사 키를 읽지 않고 증권사에 접속하지 않는다.

VPN으로 온 요청은 로그인해야 한다(login.py). 화면이 바꿀 수 있는 것은 관심종목(pin), 조건 검색의 기록, 모의투자와 시뮬레이션의 요청 줄(paper_ask, sim_ask), 실계좌 주문의 승인(approval), 로그인과 알림 받을 곳뿐이다. 주문은 요청을 읽은 주문 프로그램이 모의 계좌에만 낸다. 승인은 기록과 확인에만 쓰고, 실계좌로 주문을 보내는 프로그램은 없다. DB 계정도 그만큼만 쓸 수 있게 나눈다(deploy/web_role.sql).
"""

import logging
import re
from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import approve, brief, db, forecast_view, health, login, model_view, pins, push, scorecard, us, views
from .brain import live, scenario, usage
from .brain import view as factor_view
from .config import KST, ROOT, Settings
from .costs import load_costs
from .screen import fields as screen_fields
from .screen import store as screen
from .simulation import store as lab
from .simulation import view as lab_view
from .simulation.config import BadPlan
from .surge import spot_view
from .surge import view as surge
from .trade import view as paper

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


class Cond(BaseModel):
    f: str
    op: str
    v: float | str | list[str]


class Conds(BaseModel):
    conds: list[Cond]


class Named(Conds):
    name: str


class Ask(BaseModel):
    kind: str
    body: dict = {}
    note: str | None = None


class Give(BaseModel):
    symbol: str = Field(pattern=SYMBOL)
    side: Literal["BUY", "SELL"]
    max_qty: int = Field(ge=1, le=10_000_000)
    price_bound: int | None = None


class Gives(BaseModel):
    day: date
    items: list[Give] = Field(min_length=1, max_length=20)


class Move(BaseModel):
    id: str = Field(max_length=20)
    size: float


class Wish(BaseModel):
    days: int
    moves: list[Move] = Field(max_length=20)


class Code(BaseModel):
    code: str = Field(max_length=20)


class NewKey(Code):
    name: str = Field(max_length=60)
    credential: dict


class Where(BaseModel):
    endpoint: str | None = Field(None, max_length=1000)


class Sub(BaseModel):
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(max_length=120)
    auth: str = Field(max_length=40)
    kinds: list[str] = Field(max_length=20)


class Edit(BaseModel):
    name: str | None = None
    hidden: bool | None = None


def by_screen(x_stockdash: Annotated[str | None, Header()] = None) -> None:
    """다른 사이트가 내 브라우저를 시켜 목록을 바꾸지 못하게 한다. 이 머리글을 붙이려면 브라우저가 먼저 허락을 묻는데, 우리는 답하지 않는다."""
    if x_stockdash != "1":
        raise HTTPException(403, "대시보드 화면에서만 변경 가능")


def create_app(settings: Settings, connect=None, dist=DIST) -> FastAPI:
    connect = connect or (lambda: db.connect(settings.dsn))

    def conn() -> Iterator[psycopg.Connection]:
        with connect() as c:
            yield c

    Conn = Annotated[psycopg.Connection, Depends(conn)]

    def guard(c: Conn, request: Request) -> None:
        login.guard(c, request)

    # 앱 전체에 걸어 두므로 새로 더한 주소도 저절로 로그인을 거친다
    app = FastAPI(title="stockdash", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(guard)])
    # 다른 사이트가 내 브라우저를 통해 이 주소를 읽지 못하게 접속 이름을 제한한다. CORS도 열지 않는다
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *login.hosts()])
    costs, shelf, box = load_costs(settings.costs_file), screen.Shelf(), login.Challenges()

    def clock(c) -> tuple[datetime, bool]:
        demo = db.demo_now(c)
        return (datetime.fromisoformat(demo), True) if demo else (datetime.now(KST), False)

    @app.exception_handler(psycopg.OperationalError)
    def no_db(_: Request, e: Exception):
        log.error("DB 연결 실패: %s", type(e).__name__)
        return JSONResponse({"detail": "데이터베이스 연결 실패"}, 503)

    @app.exception_handler(screen_fields.BadCondition)
    def bad_condition(_: Request, e: Exception):
        return JSONResponse({"detail": str(e)}, 422)

    @app.exception_handler(screen.Locked)
    def not_yet(_: Request, __: Exception):
        return JSONResponse({"detail": "예측 모델 실험 등록 후 공개"}, 409)

    @app.exception_handler(psycopg.errors.UndefinedTable)
    def no_table(_: Request, __: Exception):
        return JSONResponse({"detail": "데이터베이스 초기화 필요"}, 503)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        res = await call_next(request)
        # 홈 화면에 둔 앱이 옛 index.html을 쥐고 있으면 새로 빌드한 뒤 없어진 파일을 불러 빈 화면이 된다. 이름에 내용이 든 assets만 오래 둔다
        res.headers["Cache-Control"] = ("no-store" if request.url.path.startswith("/api/") else
                                        "public, max-age=31536000, immutable" if request.url.path.startswith("/assets/") and res.status_code == 200 else "no-cache")
        res.headers["X-Frame-Options"] = "DENY"
        res.headers["X-Content-Type-Options"] = "nosniff"
        return res

    # ───────────── 로그인. 앞의 여섯은 로그인하지 않아도 열린다(login.OPEN) ─────────────
    @app.get("/api/login")
    def who(c: Conn, request: Request):
        return login.look(c, request)

    @app.post("/api/login/ask", dependencies=[Depends(by_screen)])
    def login_ask(request: Request):
        return login.ask(request, box)

    @app.post("/api/login", dependencies=[Depends(by_screen)])
    def login_enter(c: Conn, request: Request, response: Response, credential: dict):
        login.enter(c, request, response, box, credential)
        return {"ok": True}

    @app.delete("/api/login", dependencies=[Depends(by_screen)])
    def login_leave(c: Conn, request: Request, response: Response):
        login.leave(c, request, response)
        return {"ok": True}

    @app.post("/api/login/enroll/ask", dependencies=[Depends(by_screen)])
    def enroll_ask(c: Conn, request: Request, a: Code):
        return login.enroll_ask(c, request, box, a.code)

    @app.post("/api/login/enroll", dependencies=[Depends(by_screen)])
    def enroll(c: Conn, request: Request, response: Response, a: NewKey):
        login.enroll(c, request, response, box, a.code, a.name, a.credential)
        return {"ok": True}

    @app.get("/api/devices")
    def devices(c: Conn):
        return {"rows": login.devices(c), "hosts": login.hosts()}

    @app.post("/api/devices/code", dependencies=[Depends(by_screen), Depends(login.only_here)])
    def device_code(c: Conn):
        return {"code": login.new_code(c), "minutes": login.CODE.seconds // 60}

    @app.delete("/api/devices/{number}", dependencies=[Depends(by_screen), Depends(login.only_here)])
    def device_drop(number: int, c: Conn):
        login.remove(c, number)
        return {"rows": login.devices(c), "hosts": login.hosts()}

    # ───────────── 알림 ─────────────
    @app.post("/api/push/look", dependencies=[Depends(by_screen)])
    def push_look(c: Conn, a: Where):
        return push.look(c, datetime.now(KST), a.endpoint)

    @app.post("/api/push", dependencies=[Depends(by_screen)])
    def push_save(c: Conn, request: Request, a: Sub):
        me = login.session(c, request)
        try:
            push.save(c, a.endpoint, a.p256dh, a.auth, a.kinds, me and me["id"])
        except push.BadSub as e:
            raise HTTPException(400, str(e)) from None
        return push.look(c, datetime.now(KST), a.endpoint)

    @app.post("/api/push/test", dependencies=[Depends(by_screen)])
    def push_test(c: Conn, a: Where):
        if not push.test(c, a.endpoint or ""):
            raise HTTPException(404, "알림이 꺼진 브라우저")
        return {"ok": True}

    @app.delete("/api/push", dependencies=[Depends(by_screen)])
    def push_drop(c: Conn, a: Where):
        push.drop(c, a.endpoint or "")
        return {"ok": True}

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

    def conditions(c, body: Conds) -> list[dict]:
        if (head := shelf.head(c)) is None:
            raise HTTPException(409, "조건 검색 자료 없음")
        return screen_fields.clean([x.model_dump() for x in body.conds], head["info"]["options"])

    def named(text: str) -> str:
        if not 1 <= len(text := " ".join(text.split())) <= 40:
            raise HTTPException(422, "이름은 1~40자")
        return text

    @app.get("/api/screen")
    def screens(c: Conn):
        return screen.overview(c, shelf)

    @app.post("/api/screen/match", dependencies=[Depends(by_screen)])
    def match(c: Conn, body: Conds):
        out = screen.match(c, shelf, conditions(c, body))
        now = views.changes(c, [r["symbol"] for r in out["rows"]])
        return out | {"rows": [r | {"change": now.get(r["symbol"])} for r in out["rows"]]}

    @app.post("/api/screen/test", dependencies=[Depends(by_screen)])
    def test_condition(c: Conn, body: Conds):
        return screen.test(c, shelf, conditions(c, body))

    @app.post("/api/screen/saved", dependencies=[Depends(by_screen)])
    def save_condition(c: Conn, body: Named):
        return {"id": screen.save(c, shelf, named(body.name), conditions(c, body))}

    @app.post("/api/screen/saved/{id_}", dependencies=[Depends(by_screen)])
    def edit_condition(c: Conn, id_: int, body: Edit):
        if not screen.edit(c, id_, None if body.name is None else named(body.name), body.hidden):
            raise HTTPException(404, "저장한 조건 없음")
        return {"id": id_}

    @app.get("/api/scenario")
    def scenarios(c: Conn):
        return scenario.page(c, shelf)

    @app.post("/api/scenario", dependencies=[Depends(by_screen)])
    def what_if(c: Conn, body: Wish):
        try:
            return scenario.answer(scenario.load(c, shelf), body.days, [m.model_dump() for m in body.moves])
        except scenario.NoData:
            raise HTTPException(409, "시세 자료 없음") from None
        except scenario.BadScenario as e:
            raise HTTPException(422, str(e)) from None

    @app.get("/api/ai")
    def ai(c: Conn):
        return usage.page(c, clock(c)[0])

    @app.get("/api/paper")
    def paper_page(c: Conn):
        return paper.page(c, clock(c)[0])

    # ───────────── 실계좌 주문 승인. 승인은 5분 안에 패스키로 확인한 화면만, 취소는 로그인만으로 ─────────────
    def approve_page(c, request: Request) -> dict:
        me, (now, demo) = login.confirmed(c, request), clock(c)
        return approve.page(c, approve_clock(c, now)) | {"demo": demo, "confirmed": me and me["until"], "passkey": login.look(c, request)["known"]}

    def approve_clock(c, now: datetime) -> datetime:
        demo = db.demo_now(c)                       # 예시 자료의 시각에는 승인 시간이 지나 있어, 이 화면만 그날 개장 전의 시각을 쓴다
        return now.replace(hour=8, minute=40, second=0) if demo else now

    @app.get("/api/approvals")
    def approvals(c: Conn, request: Request):
        return approve_page(c, request)

    @app.post("/api/approvals", dependencies=[Depends(by_screen)])
    def approvals_give(c: Conn, request: Request, a: Gives):
        if (me := login.confirmed(c, request)) is None:
            raise HTTPException(403, "패스키 확인 필요")
        try:
            approve.grant(c, approve_clock(c, clock(c)[0]), me["name"], a.day, [i.model_dump() for i in a.items])
        except approve.Refused as e:
            raise HTTPException(e.code, str(e)) from None
        return approve_page(c, request)

    @app.delete("/api/approvals/{number}", dependencies=[Depends(by_screen)])
    def approvals_drop(number: int, c: Conn, request: Request):
        try:
            approve.revoke(c, approve_clock(c, clock(c)[0]), number)
        except approve.Refused as e:
            raise HTTPException(e.code, str(e)) from None
        return approve_page(c, request)

    @app.post("/api/paper/asks", dependencies=[Depends(by_screen)])
    def paper_ask(c: Conn, a: Ask):
        try:
            return {"id": paper.request(c, a.kind, a.body, a.note)}
        except paper.Refused as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/api/sim")
    def sims(c: Conn):
        return lab_view.overview(c)

    @app.post("/api/sim/check", dependencies=[Depends(by_screen)])
    def sim_check(c: Conn, body: dict):
        try:
            return lab_view.check(c, body)
        except BadPlan as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/sim/asks", dependencies=[Depends(by_screen)])
    def sim_ask(c: Conn, a: Ask):
        try:
            return {"id": lab.ask(c, a.kind, a.body)}
        except BadPlan as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/api/sim/runs/{run}")
    def sim_run(run: int, c: Conn):
        if (out := lab_view.detail(c, run)) is None:
            raise HTTPException(404, "실험 없음")
        return out

    @app.get("/api/sim/runs/{run}/symbols/{symbol}")
    def sim_symbol(run: int, symbol: str, c: Conn):
        if not re.fullmatch(SYMBOL, symbol) or (out := lab_view.history(c, run, symbol)) is None:
            raise HTTPException(404, "예측 기록 없음")
        return out

    @app.get("/api/surge")
    def surges(c: Conn):
        out = surge.overview(c, shelf, clock(c)[0])
        now = views.changes(c, [r["symbol"] for r in out["rows"]])
        return out | {"rows": [r | {"change": now.get(r["symbol"])} for r in out["rows"]]}

    @app.get("/api/surge/spot")
    def surge_spot(c: Conn):
        return spot_view.overview(c, shelf, clock(c)[0])

    @app.get("/api/surge/study")
    def surge_study(c: Conn):
        return surge.research(c)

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
