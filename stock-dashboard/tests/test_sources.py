import json
import logging
import stat
from datetime import date

import httpx
import pytest
from fake import KEYS, days_between, is_open, master_line, ymd

from stockdash.config import RedactFilter, redact
from stockdash.dart import Dart
from stockdash.data_go import DataGo
from stockdash.http import ApiError, Http, LimitReached, NotReady
from stockdash.kis import Kis, parse_master, signed

D1, D2 = date(2026, 12, 21), date(2026, 12, 22)


# ───────────── 공공데이터 ─────────────
def test_official_reads_every_page_and_drops_konex(fake, settings, http_kw):
    for i in range(1500):
        fake.add(f"{i:05}0", f"종목{i}", "KOSPI" if i % 2 else "KOSDAQ", D1, D1)
    fake.add("999990", "코넥스사", "KONEX", D1, D1)
    rows = DataGo(settings, **http_kw).prices(D1)
    assert len(rows) == 1500 and len(fake.log) == 2
    assert {r["market"] for r in rows} == {"KOSPI", "KOSDAQ"}


def test_official_not_published_yet(fake, settings, http_kw):
    with pytest.raises(NotReady):
        DataGo(settings, **http_kw).prices(D1)


def test_official_short_pages_are_an_error(fake, settings, http_kw):
    body = {"response": {"header": {"resultCode": "00"}, "body": {"totalCount": 5, "items": ""}}}
    fake.fail_next = [httpx.Response(200, json=body)]
    with pytest.raises(ApiError, match="INCOMPLETE"):
        DataGo(settings, **http_kw).prices(D1)


def test_official_accepts_url_encoded_key(fake, settings, http_kw):
    from dataclasses import replace
    from urllib.parse import quote
    fake.add("005930", "가", "KOSPI", D1, D1)
    encoded = replace(settings, data_go_kr_key=quote(KEYS["data_go_kr_key"], safe=""))
    assert len(DataGo(encoded, **http_kw).prices(D1)) == 1


def test_official_xml_errors(fake, settings, http_kw):
    from dataclasses import replace
    with pytest.raises(ApiError, match="SERVICE_KEY_IS_NOT_REGISTERED"):
        DataGo(replace(settings, data_go_kr_key="wrong"), **http_kw).prices(D1)
    fake.fail_next = [httpx.Response(200, text="<r><returnAuthMsg>LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR</returnAuthMsg></r>")]
    with pytest.raises(LimitReached):
        DataGo(settings, **http_kw).prices(D1)


# ───────────── 한국투자증권 ─────────────
def test_token_is_shared_and_private(fake, settings, http_kw):
    a, b = Kis(settings, **http_kw), Kis(settings, **http_kw)
    a.token()
    b.token()
    assert fake.tokens == 1
    f = settings.state_dir / "kis_token_real.json"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_expired_token_is_renewed_once(fake, settings, http_kw):
    fake.add("005930", "가", "KOSPI", D1, D2)
    k = Kis(settings, **http_kw)
    k.token()
    fake.valid_token = "서버가 바꾼 토큰"
    assert len(k.daily_bars("005930", D1, D2)) == 2
    assert fake.tokens == 2


def test_rate_limit_and_timeout_are_retried(fake, settings, http_kw):
    fake.add("005930", "가", "KOSPI", D1, D2)
    k = Kis(settings, **http_kw)
    k.token()
    fake.fail_next = [httpx.Response(500, json={"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수를 초과"}),
                      httpx.ReadTimeout("느림")]
    assert len(k.daily_bars("005930", D1, D2)) == 2


def test_other_errors_are_not_retried(fake, settings, http_kw):
    k = Kis(settings, **http_kw)
    k.token()
    before = len(fake.log)
    fake.fail_next = [httpx.Response(500, json={"rt_cd": "1", "msg_cd": "OPSQ2001", "msg1": "잘못된 입력"})] * 2
    with pytest.raises(ApiError, match="OPSQ2001"):
        k.daily_bars("005930", D1, D2)
    assert len(fake.log) == before + 1


def test_order_urls_are_refused(settings, http_kw):
    with pytest.raises(ApiError, match="FORBIDDEN"):
        Kis(settings, **http_kw).call("/uapi/domestic-stock/v1/trading/order-cash", "TTTC0012U", {})


def test_only_the_exact_balance_url_is_allowed(settings, http_kw):
    kis = Kis(settings, **http_kw)
    for tail in ("order-cash", "order-rvsecncl", "inquire-balance/../order-cash", "inquire-balance?x=1"):
        with pytest.raises(ApiError, match="FORBIDDEN"):
            kis.call(f"/uapi/domestic-stock/v1/trading/{tail}", "TTTC0012U", {})


def test_index_walks_back_until_start(fake, settings, http_kw):
    start, end = date(2026, 1, 5), date(2026, 12, 23)
    got = [r["trade_date"] for r in Kis(settings, **http_kw).index_bars("KOSPI", start, end)]
    assert got == [d for d in days_between(start, end) if is_open(d)]


def test_schedule_paging(fake, settings, http_kw):
    fake.schedules["bonus-issue"] = [[{"sht_cd": "000010"}], [{"sht_cd": "000020"}], [{"sht_cd": "000030"}]]
    rows = Kis(settings, **http_kw).schedules("BONUS", D1, D2)
    assert [r["sht_cd"] for r in rows] == ["000010", "000020", "000030"]


def test_schedule_repeating_page_is_an_error(fake, settings, http_kw):
    fake.schedules["bonus-issue"] = [[{"sht_cd": "000010"}]] * 3
    with pytest.raises(ApiError, match="PAGING"):
        Kis(settings, **http_kw).schedules("BONUS", D1, D2)


@pytest.mark.parametrize("diff,sign,want", [("500", "5", -500), ("-500", "5", -500), ("500", "2", 500), ("0", "3", 0)])
def test_sign_code_decides_direction(diff, sign, want):
    assert signed(diff, sign) == want


# ───────────── 종목 파일 ─────────────
@pytest.mark.parametrize("market", ["KOSPI", "KOSDAQ"])
def test_master_fields(market):
    raw = (master_line("005930", "가상전자", market)
           + master_line("005935", "가상전자우", market, preferred="1")
           + master_line("123450", "가상스팩1호", market, spac="Y", listed="20260301")
           + master_line("222220", "멈춘회사", market, halted="Y", managed="Y", warn="02", overheat="2"))
    a, pref, spac, halt = parse_master(raw, market)
    assert (a["name"], a["group_code"], a["is_halted"], a["is_preferred"]) == ("가상전자", "ST", False, False)
    assert pref["is_preferred"] and spac["is_spac"] and spac["listed_on"] == date(2026, 3, 1)
    assert halt["is_halted"] and halt["is_managed"] and not halt["is_delisting"]
    assert a["sector"] == "0009"
    big, none = parse_master(master_line("005930", "가상", market, sector="00130000") + master_line("005930", "가상", market, sector="00000000"), market)
    assert (big["sector"], none["sector"]) == ("0013", None)      # 중분류가 없으면 대분류
    assert (halt["warn_code"], halt["overheat_code"]) == ("02", "2")


def test_master_shifted_by_one_byte_is_refused():
    line = master_line("005930", "가상전자", "KOSPI")
    with pytest.raises(ApiError, match="MASTER_FORMAT"):
        parse_master(line[:-1] + b" \n", "KOSPI")


# ───────────── OpenDART ─────────────
def test_dart_pages_and_unlisted(fake, settings, http_kw):
    fake.filings = [{"rcept_no": f"2026122100{i:04}", "corp_cls": "Y" if i % 2 else "K", "corp_code": f"{i:08}",
                     "stock_code": "" if i == 0 else f"{i:06}", "report_nm": "주요사항보고서", "rcept_dt": ymd(D1)}
                    for i in range(250)]
    rows = Dart(settings, **http_kw).disclosures(D1, D1)
    assert len(rows) == 249
    assert Dart(settings, **http_kw).disclosures(D2, D2) == []


# ───────────── 간격과 비밀값 ─────────────
def test_calls_are_spaced():
    waits, t = [], [0.0]
    def sleep(s):
        waits.append(round(s, 3))
        t[0] += s
    h = Http("https://x", per_second=10, timeout=5, secrets=[], sleep=sleep, clock=lambda: t[0],
             transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    for _ in range(4):
        h.request("GET", "/", lambda r: None)
    assert waits == [0.1, 0.1, 0.1]


def test_errors_never_contain_keys(fake, settings, http_kw):
    secret = KEYS["data_go_kr_key"]
    fake.fail_next = [httpx.ConnectError(f"cannot reach ?serviceKey={secret}")] * 9
    with pytest.raises(ApiError) as e:
        DataGo(settings, **http_kw).prices(D1)
    assert secret not in str(e.value) and e.value.__suppress_context__
    fake.fail_next = [httpx.Response(400, text=f"bad key {secret}")]
    with pytest.raises(ApiError) as e:
        DataGo(settings, **http_kw).prices(D1)
    assert secret not in str(e.value)


def test_redact_patterns():
    text = redact("?serviceKey=abc%2B&x=1 crtfc_key=zzz Bearer eyJ.a.b 계좌 12345678-01 " + json.dumps({"appkey": "PS1"}))
    for leaked in ("abc", "zzz", "eyJ", "12345678", "PS1"):
        assert leaked not in text
    assert "x=1" in text
    r = logging.LogRecord("n", 20, "", 0, "키 %s", ("TOP",), None)
    RedactFilter(["TOP"]).filter(r)
    assert r.getMessage() == "키 ***"
