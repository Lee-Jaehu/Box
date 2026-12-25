"""가짜 증권사·포털·DART 서버. 응답 모양은 각 공식 예제의 필드 이름을 따른다.

실제 응답으로 만든 것이 아니다. 실제 모양은 `stockdash doctor`가 확인한다.
"""

import io
import zipfile
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from fake_feeds import FakeFeeds

ACCOUNT = "73519264-01"
KEYS = {"kis_app_key": "APPKEY-SECRET-1", "kis_app_secret": "APPSECRET-SECRET-2",
        "data_go_kr_key": "DATAGO+SECRET/3==", "dart_key": "DARTSECRET4"}
HOLIDAYS = {date(2026, 12, 25), date(2026, 12, 31), date(2027, 1, 1)}


def ymd(d):
    return d.strftime("%Y%m%d")


def is_open(d):
    return d.weekday() < 5 and d not in HOLIDAYS


def days_between(a, b):
    return [a + timedelta(i) for i in range((b - a).days + 1)]


def master_line(symbol, name, market, group="ST", spac="N", halted="N", delisting="N", managed="N", warn="00",
                overheat="0", listed="20100101", preferred="0", sector="00130009"):
    size, at = {"KOSPI": (227, [0, 3, 29, 32, 60, 61, 62, 63, 105, 158]),
                "KOSDAQ": (221, [0, 3, 24, 27, 55, 56, 57, 58, 100, 153])}[market]
    tail = [" "] * size
    for pos, v in zip(at, [group, sector, spac, overheat, halted, delisting, managed, warn, listed, preferred], strict=True):
        tail[pos:pos + len(v)] = v
    return symbol.ljust(9).encode() + f"KR7{symbol}003".encode() + name.encode("cp949").ljust(40) \
        + "".join(tail).encode() + b"\n"


class FakeServers:
    """bars[symbol][날짜] = (종가, 전일대비). 시가·고가·저가는 종가와 같게 둔다."""

    def __init__(self):
        self.bars: dict[str, dict[date, tuple[int, int]]] = {}
        self.info: dict[str, tuple[str, str]] = {}      # symbol -> (이름, 시장)
        self.shares: dict[tuple[str, date], int] = {}
        self.published = date(2100, 1, 1)               # 이 날까지 공식 시세가 올라와 있다
        self.schedules: dict[str, list[list[dict]]] = {}  # 주소 끝 -> 쪽 목록
        self.filings: list[dict] = []
        self.documents: dict[str, str] = {}             # 접수번호 -> 원문 XML
        self.reports: list[dict] = []                   # 재무 자료. report()로 넣는다
        self.companies = {"00126380": "005930", "00000001": ""}         # 회사 고유번호 -> 종목 코드. 상장하지 않은 회사는 빈칸이다
        for i, code in enumerate(("11013", "11012", "11014", "11011"), 1):
            self.report("00126380", "005930", 2024, code, f"202{4 + i // 4}0{(5, 8, 9, 3)[i - 1]}10000001", 700 * i)
        self.moves = {"0001": 0.01, "1001": 0.005, "0013": 0.02}  # 지수·업종 코드 -> 오늘 움직인 비율
        self.minutes: dict[tuple[str, date], dict[str, int | tuple]] = {}  # (종목, 날) -> 시각(HHMMSS) -> 가격 또는 (가격, 고가, 저가, 그 1분의 거래량)
        self.master = {"KOSPI": b"", "KOSDAQ": b""}
        self.kis_close_override: dict[tuple[str, date], int] = {}
        self.fail_next: list = []                       # 앞에서부터 하나씩 대신 돌려줄 응답·예외
        self.log: list[httpx.Request] = []
        self.tokens = 0
        self.valid_token = None
        self.volume = 100_000
        self.held: list[dict] = []                      # 잔고 종목. hold()로 넣는다
        self.cash = 1_000_000
        self.traded = (0, 0)                            # 오늘 산 금액, 판 금액
        self.quotes: dict[str, tuple] = {}              # symbol -> (현재가, 기준가) 또는 (현재가, 기준가, 고가, 저가, 거래대금)
        self.us: list[dict] = []                        # 미국 주식. hold_us()로 넣는다
        self.us_account = ACCOUNT
        self.us_page = 0
        self.feeds = FakeFeeds(is_open)
        self.us_bars: dict[tuple[str, str], dict[date, tuple]] = {}  # (거래소, 종목) -> 날짜 -> 시고저종, 거래량

    def add(self, symbol, name, market, start, end, price=10_000):
        self.info[symbol] = (name, market)
        self.bars[symbol] = {d: (price, 0) for d in days_between(start, end) if is_open(d)}

    def hold(self, symbol, qty, avg, price, name="가상", bought_today=0):
        self.held.append({"pdno": symbol, "prdt_name": name, "hldg_qty": str(qty), "pchs_avg_pric": f"{avg:.4f}",
                          "pchs_amt": str(qty * avg), "prpr": str(price), "evlu_amt": str(qty * price),
                          "evlu_pfls_amt": str(qty * (price - avg)), "thdt_buyqty": str(bought_today)})

    def hold_us(self, symbol, qty, avg, price, kind="02", rate=1400, bought_rate=1300):
        self.us.append({"kind": kind, "row": {
            "pdno": symbol, "prdt_name": f"가상 {symbol}", "ccld_qty_smtl1": f"{qty:.8f}", "cblc_qty13": f"{qty:.8f}",
            "ovrs_now_pric1": f"{price:.4f}", "avg_unpr3": f"{avg:.4f}", "frcr_pchs_amt": f"{qty * avg:.6f}",
            "frcr_evlu_amt2": f"{qty * price:.6f}", "bass_exrt": f"{rate:.4f}", "buy_crcy_cd": "USD",
            "pchs_rmnd_wcrc_amt": f"{qty * avg * bought_rate:.0f}"}})

    def us_balance(self, q, req):
        """연속조회 키가 없는 주소라, 이어 보기 표시만으로 다음 쪽을 준다."""
        assert q["CANO"] + "-" + q["ACNT_PRDT_CD"] == self.us_account and req.headers["tr_id"] == "CTRP6504R"
        self.us_page = self.us_page + 1 if req.headers["tr_cont"] == "N" else 0
        rows = [h["row"] for h in self.us if h["kind"] == q["INQR_DVSN_CD"]]
        a = self.us_page * 2
        return {"output1": rows[a:a + 2], "output2": [], "output3": {}}, a + 2 < len(rows)

    def dailyprice(self, q, req):
        """기준일까지 최근 것부터 100건. 다른 거래소로 물으면 빈 값이 온다."""
        assert req.headers["tr_id"] == "HHDFS76240000" and (q["GUBN"], q["MODP"]) == ("0", "1")
        rows = sorted(self.us_bars.get((q["EXCD"], q["SYMB"]), {}).items(), reverse=True)
        out = [{"xymd": ymd(d), **dict(zip(("open", "high", "low", "clos", "tvol"), map(str, b), strict=True))}
               for d, b in rows if not q["BYMD"] or ymd(d) <= q["BYMD"]]
        return {"output1": {"rsym": "", "zdiv": "", "nrec": ""}, "output2": out[:100]}

    def balance(self, q, req):
        assert q["CANO"] + "-" + q["ACNT_PRDT_CD"] == ACCOUNT
        start = int(q["CTX_AREA_NK100"] or 0)
        assert (req.headers["tr_cont"] == "N") == (start > 0)
        page, more = self.held[start:start + 2], start + 2 < len(self.held)
        stock = sum(int(h["evlu_amt"]) for h in self.held)
        out2 = {"tot_evlu_amt": str(stock + self.cash), "scts_evlu_amt": str(stock),
                "prvs_rcdl_excc_amt": str(self.cash), "pchs_amt_smtl_amt": str(sum(int(h["pchs_amt"]) for h in self.held)),
                "thdt_buy_amt": str(self.traded[0]), "thdt_sll_amt": str(self.traded[1]), "thdt_tlex_amt": "0"}
        return {"output1": page, "output2": [out2], "ctx_area_fk100": q["CANO"], "ctx_area_nk100": str(start + 2)}, more

    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.log.append(req)
        if self.fail_next:
            item = self.fail_next.pop(0)
            if isinstance(item, Exception):
                raise item
            if item is not None:
                return item
        u = urlparse(str(req.url))
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        if u.hostname == "apis.data.go.kr":
            return self.data_go(q)
        if u.hostname == "opendart.fss.or.kr":
            return {"document.xml": self.document, "corpCode.xml": self.corps, "fnlttMultiAcnt.json": self.accounts, "list.json": self.dart}[u.path.split("/")[-1]](q)
        if u.hostname == "new.real.download.dws.co.kr":
            market = u.path.split("/")[-1].split("_")[0].upper()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(f"{market.lower()}_code.mst", self.feeds.symbol_file() if market == "FRGN" else self.master[market])
            return httpx.Response(200, content=buf.getvalue())
        if u.hostname == "home.treasury.gov":
            return httpx.Response(200, text=self.feeds.treasury(q))
        if u.path == "/oauth2/tokenP":
            self.tokens += 1
            self.valid_token = f"TOKENSECRET{self.tokens}"
            return httpx.Response(200, json={"access_token": self.valid_token, "token_type": "Bearer",
                                             "access_token_token_expired": "2099-01-01 00:00:00"})
        if req.headers["authorization"] != f"Bearer {self.valid_token}":
            return httpx.Response(500, json={"rt_cd": "1", "msg_cd": "EGW00123", "msg1": "기간이 만료된 token 입니다."})
        return self.kis(u.path, q, req)

    def data_go(self, q):
        if q["serviceKey"] != KEYS["data_go_kr_key"]:
            return httpx.Response(200, text="<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
                                            "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>")
        day = date.fromisoformat(f"{q['basDt'][:4]}-{q['basDt'][4:6]}-{q['basDt'][6:]}")
        items = [{"basDt": q["basDt"], "srtnCd": s, "isinCd": f"KR7{s}003", "itmsNm": self.info[s][0],
                  "mrktCtg": self.info[s][1], "clpr": str(b[day][0]), "vs": str(b[day][1]), "fltRt": "0",
                  "mkp": str(b[day][0]), "hipr": str(b[day][0]), "lopr": str(b[day][0]), "trqu": str(self.volume),
                  "trPrc": str(b[day][0] * self.volume), "lstgStCnt": str(self.shares.get((s, day), 1_000_000)),
                  "mrktTotAmt": "0"} for s, b in self.bars.items() if day in b and day <= self.published]
        n, p = int(q["numOfRows"]), int(q["pageNo"])
        page = items[(p - 1) * n:p * n]
        return httpx.Response(200, json={"response": {
            "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
            "body": {"numOfRows": n, "pageNo": p, "totalCount": len(items), "items": {"item": page} if page else ""}}})

    def document(self, q):
        if (text := self.documents.get(q["rcept_no"])) is None:
            return httpx.Response(200, text="<?xml version='1.0'?><result><status>014</status><message>파일이 없습니다</message></result>")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(f"{q['rcept_no']}.xml", text)
        return httpx.Response(200, content=buf.getvalue())

    def report(self, corp, symbol, year, code, no, sales, op=None, net=None, assets=1000, debt=400, was=(0.8, 0.5, 0.5), fs="CFS", part=None):
        """사업연도 처음부터의 누적으로 넣는다. 반기와 3분기에는 석 달 치(part)가 amount 칸에, 누적이 add 칸에 온다."""
        op, net = sales // 10 if op is None else op, sales // 20 if net is None else net
        half = code in ("11012", "11014")
        self.reports = [r for r in self.reports if (r["corp_code"], r["bsns_year"], r["reprt_code"], r["fs_div"]) != (corp, str(year), code, fs)]
        head = {"rcept_no": no, "corp_code": corp, "stock_code": symbol, "bsns_year": str(year), "reprt_code": code, "fs_div": fs, "currency": "KRW"}
        for name, v, w in (("매출액", sales, was[0]), ("영업이익", op, was[1]), ("당기순이익(손실)", net, was[2])):
            three = lambda x: f"{round(x * (part or 1 / {'11012': 2, '11014': 3}[code])):,}" if half else f"{round(x):,}"
            self.reports.append(head | {"sj_div": "IS", "account_nm": name, "thstrm_amount": three(v), "frmtrm_amount": three(v * w)}
                                | ({"thstrm_add_amount": f"{v:,}", "frmtrm_add_amount": f"{round(v * w):,}"} if half else {}))
        for name, v in (("자산총계", assets), ("부채총계", debt), ("자본총계", assets - debt)):
            self.reports.append(head | {"sj_div": "BS", "account_nm": name, "thstrm_amount": f"{v:,}", "frmtrm_amount": f"{v:,}"})

    def accounts(self, q):
        corps = q["corp_code"].split(",")
        assert len(corps) <= 100
        rows = [r for r in self.reports if r["corp_code"] in corps and r["bsns_year"] == q["bsns_year"] and r["reprt_code"] == q["reprt_code"]]
        return httpx.Response(200, json={"status": "000", "message": "정상", "list": rows} if rows else {"status": "013", "message": "조회된 데이타가 없습니다."})

    def corps(self, q):
        text = "".join(f"<list><corp_code>{c}</corp_code><corp_name>가상</corp_name><stock_code>{s or ' '}</stock_code></list>" for c, s in self.companies.items())
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("CORPCODE.xml", f'<?xml version="1.0" encoding="UTF-8"?><result>{text}</result>')
        return httpx.Response(200, content=buf.getvalue())

    def sectors(self, q):
        """시장의 종합 지수는 output1, 업종 지수는 output2. 전일 대비는 부호 없이 오고 부호 칸이 따로 있다."""
        def cell(code):
            now, r = 1000 * (1 + self.moves[code]), self.moves[code]
            return {"bstp_nmix_prpr": f"{now:.6f}", "bstp_nmix_prdy_vrss": f"{abs(now - 1000):.6f}", "prdy_vrss_sign": "2" if r > 0 else "5" if r < 0 else "3"}
        head = q["FID_INPUT_ISCD"]
        assert (head, q["FID_MRKT_CLS_CODE"]) in (("0001", "K"), ("1001", "Q"))
        return {"output1": cell(head), "output2": [{"bstp_cls_code": c, "hts_kor_isnm": c, **cell(c)} for c in self.moves if c[0] == head[0]]}

    def minute_bars(self, q):
        day = date.fromisoformat(f"{q['FID_INPUT_DATE_1'][:4]}-{q['FID_INPUT_DATE_1'][4:6]}-{q['FID_INPUT_DATE_1'][6:]}")
        rows = [(t, p) for t, p in sorted(self.minutes.get((q["FID_INPUT_ISCD"], day), {}).items(), reverse=True) if t <= q["FID_INPUT_HOUR_1"]]
        return {"output1": {}, "output2": [{"stck_bsop_date": ymd(day), "stck_cntg_hour": t} | (dict(zip(("stck_prpr", "stck_hgpr", "stck_lwpr", "cntg_vol"), map(str, p), strict=True))
                                                                                                             if isinstance(p, tuple) else {"stck_prpr": str(p)}) for t, p in rows[:120]] or [{}]}

    def dart(self, q):
        rows = [f for f in self.filings if f["corp_cls"] == q["corp_cls"] and q["bgn_de"] <= f["rcept_dt"] <= q["end_de"]]
        rows.sort(key=lambda f: f["rcept_no"], reverse=q["sort_mth"] == "desc")
        n, p = int(q["page_count"]), int(q["page_no"])
        if not rows:
            return httpx.Response(200, json={"status": "013", "message": "조회된 데이타가 없습니다."})
        return httpx.Response(200, json={"status": "000", "message": "정상", "page_no": p, "page_count": n,
                                         "total_count": len(rows), "total_page": -(-len(rows) // n),
                                         "list": rows[(p - 1) * n:p * n]})

    def kis(self, path, q, req):
        ok = {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다."}
        name = path.split("/")[-1]
        a, b = q.get("FID_INPUT_DATE_1", ""), q.get("FID_INPUT_DATE_2", "")
        if name == "inquire-daily-itemchartprice":
            s, out = q["FID_INPUT_ISCD"], []
            flat = {d: (10_000, 0) for d in days_between(date(2026, 12, 1), date(2027, 1, 29)) if is_open(d)}
            for d, (c, diff) in sorted(self.bars.get(s, flat).items(), reverse=True):
                if a <= ymd(d) <= b:
                    c = self.kis_close_override.get((s, d), c)
                    out.append({"stck_bsop_date": ymd(d), "stck_clpr": str(c), "stck_oprc": str(c), "stck_hgpr": str(c),
                                "stck_lwpr": str(c), "acml_vol": str(self.volume), "acml_tr_pbmn": str(c * self.volume),
                                "flng_cls_code": "00", "prtt_rate": "0.00", "mod_yn": "N",
                                "prdy_vrss_sign": "2" if diff > 0 else "5" if diff < 0 else "3", "prdy_vrss": str(diff)})
            return httpx.Response(200, json={**ok, "output1": {}, "output2": out[:100] or [{}]})
        if name == "inquire-balance":
            body, more = self.balance(q, req)
            return httpx.Response(200, json={**ok, **body}, headers={"tr_cont": "M" if more else "D"})
        if name == "inquire-present-balance":
            body, more = self.us_balance(q, req)
            return httpx.Response(200, json={**ok, **body}, headers={"tr_cont": "M" if more else "D"})
        if name == "dailyprice":
            return httpx.Response(200, json={**ok, **self.dailyprice(q, req)})
        if name == "intstock-multprice":
            out = []
            for s in [v for k, v in q.items() if k.startswith("FID_INPUT_ISCD_")]:
                p, b, *more = self.quotes.get(s, (0, 0))  # 없는 종목은 0으로 온다
                high, low, value = more or (max(p, b), min(p, b), 1000 * p)
                out.append({"inter_shrn_iscd": s if p else "", "inter2_prpr": str(p), "inter2_sdpr": str(b),
                            "inter2_oprc": str(b), "inter2_hgpr": str(high), "inter2_lwpr": str(low),
                            "acml_vol": "1000", "acml_tr_pbmn": str(value)})
            return httpx.Response(200, json={**ok, "output": out})
        if name == "inquire-index-category-price":
            return httpx.Response(200, json={**ok, **self.sectors(q)})
        if name == "inquire-time-dailychartprice":
            return httpx.Response(200, json={**ok, **self.minute_bars(q)})
        if name == "inquire-time-indexchartprice":
            v = self.feeds.codes.get(q["FID_INPUT_ISCD"]) if q["FID_COND_MRKT_DIV_CODE"] == "X" else None
            return httpx.Response(200, json={**ok, "output1": {"ovrs_nmix_prpr": str(v or "")}, "output2": []})
        if name == "inquire-daily-indexchartprice":
            out = [{"stck_bsop_date": ymd(d), "bstp_nmix_prpr": "3000.12", "bstp_nmix_oprc": "2990.00"}
                   for d in reversed(days_between(date(2026, 1, 1), date(2027, 1, 31))) if is_open(d) and a <= ymd(d) <= b]
            return httpx.Response(200, json={**ok, "output1": {}, "output2": out[:50]})  # 한도가 더 작아도 돼야 한다
        if name == "chk-holiday":
            start = date.fromisoformat(f"{q['BASS_DT'][:4]}-{q['BASS_DT'][4:6]}-{q['BASS_DT'][6:]}")
            page = int(q["CTX_AREA_NK"] or 0)
            out = [{"bass_dt": ymd(d), "opnd_yn": "Y" if is_open(d) else "N"}
                   for d in days_between(start + timedelta(25 * page), start + timedelta(25 * page + 24))]
            return httpx.Response(200, json={**ok, "output": out, "ctx_area_nk": str(page + 1), "ctx_area_fk": "x"},
                                  headers={"tr_cont": "M"})
        if (body := self.feeds.kis(name, q, req)) is not None:
            return httpx.Response(200, json={**ok, **body})
        pages = self.schedules.get(name, [[]])
        i = sum(1 for r in self.log if r.url.path == path and dict(r.url.params) == dict(req.url.params)) - 1
        i = 0 if req.headers["tr_cont"] == "" else min(i, len(pages) - 1)
        return httpx.Response(200, json={**ok, "output1": pages[i]},
                              headers={"tr_cont": "M" if i < len(pages) - 1 else "D"})
