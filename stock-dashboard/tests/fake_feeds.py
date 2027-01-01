"""가짜 서버 가운데 분석엔진 자료 부분. 응답 칸의 이름은 공식 예제를 따르고, 값은 날짜로 지어낸다."""

from datetime import date, datetime, timedelta

PAGE = {"investor": 30, "short": 100, "credit": 30, "loan": 100}
NAMES = {"investor-trade-by-stock-daily": "investor", "daily-short-sale": "short", "daily-credit-balance": "credit",
         "daily-loan-trans": "loan"}


def ymd(d):
    return d.strftime("%Y%m%d")


def weekdays(a, b):
    return [d for i in range((b - a).days + 1) if (d := a + timedelta(i)).weekday() < 5]


class FakeFeeds:
    def __init__(self, is_open):
        self.is_open = is_open
        self.today = date(2026, 12, 28)              # 자료가 올라와 있는 마지막 날
        self.span: dict[str, tuple[date, date]] = {}  # 종목 → (상장일, 마지막 거래일). 없으면 줄곧 거래
        self.first: dict = {}                        # 종류 또는 (종류, 종목) → 자료가 시작되는 날. None이면 없음
        self.lag = {"investor": 0, "short": 0, "credit": 0, "loan": 1}
        self.fix: dict[tuple[str, str, date], dict] = {}  # (종류, 종목, 날) → 덮어쓸 칸
        self.estimates = {"005930": "3022313"}       # 종목 → 매출액
        self.etfs = {"069500": 100_000_000}          # 종목 → 유통 주수
        self.news = [(datetime(2026, 12, 23, 9, 0), "가상 제목", ["005930"])]  # (시각, 제목, 종목)
        self.news_from: datetime | None = None       # 이보다 앞의 제목은 서버에 없다
        self.codes = {"FX@KRW": 1450, "FX@JPY": 156, "SPX": 6900, "COMP": 23000, "SOX": 7000, "VIX": 16, "WTIF": 60,
                      "Y0101": 3, "Y0106": 4, "LMECOC": 9000, "NYGOLD": 4000}
        self.kinds = {"FX@KRW": "X", "FX@JPY": "X", "Y0101": "I", "Y0106": "I", "NYGOLD": "S"}  # 없으면 N
        self.macro_first = date(2019, 1, 2)
        self.broken: set[str] = set()                # 실패할 주소 끝

    def days(self, kind, symbol):
        a, b = self.span.get(symbol, (date(2019, 1, 2), date(2100, 1, 1)))
        first = self.first.get((kind, symbol), self.first.get(kind, a))
        if first is None:
            return []
        days = [d for d in weekdays(max(a, first), min(b, self.today)) if self.is_open(d)]
        return days[:-self.lag[kind]] if self.lag[kind] else days

    def flow(self, kind, q):
        symbol = q.get("FID_INPUT_ISCD") or q["MKSC_SHRN_ISCD"]
        days, rows = self.days(kind, symbol), []
        for d in days:
            n = d.toordinal() % 97 + 1
            if kind == "investor":
                r = {"stck_bsop_date": ymd(d), "acml_vol": "100000", **{f"{k}_ntby_qty": str(n) for k in (
                    "scrt", "ivtr", "bank", "insu", "fund")}, "pe_fund_ntby_vol": "0", "etc_corp_ntby_vol": "0",
                     "frgn_ntby_qty": str(n * 10), "orgn_ntby_qty": str(-n * 4), "prsn_ntby_qty": str(-n * 6),
                     **{f"{k}_ntby_tr_pbmn": str(n) for k in ("frgn", "orgn", "prsn", "fund")}}
                asked = d
            elif kind == "short":
                r, asked = {"stck_bsop_date": ymd(d), "acml_vol": "100000", "ssts_cntg_qty": str(n * 20),
                            "ssts_tr_pbmn": str(n * 200_000)}, d
            elif kind == "credit":
                asked = [x for x in weekdays(d, d + timedelta(days=12)) if self.is_open(x)][2]  # 이틀 뒤 결제
                r = {"deal_date": ymd(d), "stlm_date": ymd(asked), "whol_loan_new_stcn": str(n), "whol_loan_rdmp_stcn": "1",
                     "whol_loan_rmnd_stcn": str(n * 100), "whol_loan_rmnd_amt": str(n), "whol_loan_rmnd_rate": "1.25",
                     "whol_stln_rmnd_stcn": "0"}
            else:
                r, asked = {"bsop_date": ymd(d), "new_stcn": str(n), "rdmp_stcn": "1", "rmnd_stcn": str(n * 1000),
                            "rmnd_amt": str(n)}, d
            rows.append((asked, {**r, **self.fix.get((kind, symbol, d), {})}))
        lo = q.get("FID_INPUT_DATE_1") if kind == "short" else q.get("START_DATE", "")
        hi = q.get("FID_INPUT_DATE_2") or q.get("END_DATE") or q["FID_INPUT_DATE_1"]
        rows = [r for asked, r in reversed(rows) if lo <= ymd(asked) <= hi]
        return {"output1" if kind == "loan" else "output" if kind == "credit" else "output2": rows[:PAGE[kind]] or [{}]}

    def kis(self, name, q, req):
        """주소 끝 이름으로 답한다. 모르는 주소면 None."""
        if name in self.broken:
            return {"rt_cd": "1", "msg_cd": "OPSQ0001", "msg1": "가짜 실패"}
        if name in NAMES:
            return self.flow(NAMES[name], q)
        if name == "estimate-perform":
            sales = self.estimates.get(q["SHT_CD"])
            row = {f"data{i}": f"{sales}.0" if sales else "" for i in range(1, 6)}
            return {"output1": {"sht_cd": q["SHT_CD"], "estdate": "20261201"}, "output2": [row], "output3": [row],
                    "output4": [{"dt": "2026.12E"}]}
        if name == "inquire-price":
            assert req.headers["tr_id"] == "FHPST02400000"
            return {"output": {"etf_crcl_stcn": str(self.etfs.get(q["FID_INPUT_ISCD"], 0)), "nav": "10010.5",
                               "etf_ntas_ttam": "500", "stck_prpr": "10000"}}
        if name == "news-title":
            at = q["FID_INPUT_DATE_1"][2:] + q["FID_INPUT_HOUR_1"][4:]
            rows = sorted(((t, title, s) for t, title, s in self.news if (not at or f"{t:%Y%m%d%H%M%S}" <= at)
                           and (not self.news_from or t >= self.news_from)), reverse=True)[:40]
            return {"output": [{"cntt_usiq_srno": f"S{t:%Y%m%d%H%M%S}{title}", "news_ofer_entp_code": "2",
                                "data_dt": f"{t:%Y%m%d}", "data_tm": f"{t:%H%M%S}", "hts_pbnt_titl_cntt": title,
                                "dorg": "가상통신", **{f"iscd{i}": s for i, s in enumerate(syms, 1)}} for t, title, syms in rows]}
        if name == "inquire-daily-chartprice":
            code = q["FID_INPUT_ISCD"]
            base = self.codes.get(code) if q["FID_COND_MRKT_DIV_CODE"] == self.kinds.get(code, "N") else None
            days = [d for d in weekdays(self.macro_first, self.today - timedelta(days=1))
                    if q["FID_INPUT_DATE_1"] <= ymd(d) <= q["FID_INPUT_DATE_2"]] if base else []
            return {"output1": {}, "output2": [{"stck_bsop_date": ymd(d), "ovrs_nmix_prpr": f"{base + d.day / 100:.2f}"}
                                               for d in reversed(days)][:100] or [{}]}
        if name == "mktfunds":
            days = [d for d in weekdays(date(2019, 6, 3), self.today) if self.is_open(d)][:-2]
            days = [d for d in days if ymd(d) <= q["FID_INPUT_DATE_1"]][-30:]
            return {"output": [{"bsop_date": ymd(d), "cust_dpmn_amt": "851234", "crdt_loan_rmnd": "231234", "uncl_amt": "9000",
                                "sttp_amt": "0"} for d in reversed(days)]}
        if name == "comp-interest":
            return {"output1": [], "output2": [{"bcdt_code": "0101", "hts_kor_isnm": "국고채 3년", "bond_mnrt_prpr": "2.91",
                                                "stck_bsop_date": ymd(self.today)}]}
        return None

    def treasury(self, q):
        if "treasury" in self.broken:
            return "<html>점검 중</html"
        p = q.get("field_tdr_date_value") or q["field_tdr_date_value_month"]
        days = [d for d in weekdays(self.macro_first, self.today - timedelta(days=1)) if ymd(d).startswith(p)]
        # 실질금리는 0 아래도, 딱 0도 있었다
        cells = {"daily_treasury_yield_curve": "<d:BC_2YEAR m:type='Edm.Double'>3.51</d:BC_2YEAR>"
                 "<d:BC_10YEAR m:type='Edm.Double'>4.12</d:BC_10YEAR><d:BC_30YEAR m:type='Edm.Double'>4.70</d:BC_30YEAR>",
                 "daily_treasury_real_yield_curve": "<d:TC_10YEAR m:type='Edm.Double'>0.00</d:TC_10YEAR>"}[q["data"]]
        entries = "".join(f"<entry><content type='application/xml'><m:properties><d:NEW_DATE m:type='Edm.DateTime'>"
                          f"{d}T00:00:00</d:NEW_DATE>{cells}</m:properties></content></entry>" for d in days)
        return ("<?xml version='1.0' encoding='utf-8'?><feed xmlns='http://www.w3.org/2005/Atom' "
                "xmlns:d='http://schemas.microsoft.com/ado/2007/08/dataservices' "
                f"xmlns:m='http://schemas.microsoft.com/ado/2007/08/dataservices/metadata'>{entries}</feed>")

    def symbol_file(self):
        rows = [("X", "FX@KRW", "KRW/USD", "원/달러"), ("M", "SOX", "PHLX SEMICONDUCTOR", "필라델피아 반도체"),
                ("C", "WTIX", "WTI CRUDE", "WTI 원유")]
        return b"\n".join(c.encode() + s.ljust(10).encode() + e.ljust(39).encode() + k.encode("cp949").ljust(40) + b" " * 14
                          for c, s, e, k in rows)
