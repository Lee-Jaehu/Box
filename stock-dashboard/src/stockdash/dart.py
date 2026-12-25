"""OpenDART 공시검색, 원문, 정기보고서의 주요 계정."""

import html
import io
import re
import zipfile
from datetime import date, timedelta

import httpx

from .config import Settings
from .http import ApiError, Http, LimitReached, check_status
from .parse import to_date, ymd

MAX_DOCUMENT = 20_000_000              # 바이트. 압축을 풀기 전에 본다
ACCOUNT_FIELDS = ("rcept_no", "corp_code", "stock_code", "bsns_year", "reprt_code", "fs_div", "account_nm", "thstrm_amount", "frmtrm_amount")


def _check(res: httpx.Response) -> None:
    check_status(res)
    body = res.json()
    status = body.get("status")
    if status == "020":
        raise LimitReached("020", "OpenDART 호출 한도를 넘었습니다")
    if status not in ("000", "013"):  # 013은 조회된 자료 없음
        raise ApiError(str(status), str(body.get("message")), retry=status in ("800", "900"))


class Dart:
    def __init__(self, settings: Settings, **http_kw):
        self._key = settings.need("dart_key")
        self.http = Http("https://opendart.fss.or.kr", per_second=5, timeout=15, secrets=settings.secrets, **http_kw)

    def disclosures(self, start: date, end: date) -> list[dict]:
        """코스피·코스닥 상장사의 공시. 회사를 정하지 않으면 한 번에 3개월까지만 조회된다."""
        if end - start > timedelta(days=89):
            raise ValueError("한 번에 90일까지만 조회합니다")
        found: dict[str, dict] = {}
        for corp_cls in ("Y", "K"):
            page, pages, total, seen = 1, 1, 0, set()
            while page <= pages:
                # 정정 전 공시도 그날 알 수 있던 정보이므로 최종본만 고르지 않는다 (last_reprt_at=N)
                body = self.http.request("GET", "/api/list.json", _check, params={
                    "crtfc_key": self._key, "bgn_de": ymd(start), "end_de": ymd(end), "corp_cls": corp_cls,
                    "last_reprt_at": "N", "sort": "date", "sort_mth": "asc", "page_no": page, "page_count": 100,
                }).json()
                if body["status"] == "013":
                    break
                pages, total = int(body["total_page"]), int(body["total_count"])
                for r in body["list"]:
                    seen.add(r["rcept_no"])
                    if (row := _row(r)):
                        found[r["rcept_no"]] = row
                page += 1
            if len(seen) < total:
                raise ApiError("INCOMPLETE", f"{start}~{end} 공시 {total}건 중 {len(seen)}건만 받았습니다")
        return list(found.values())

    def fresh(self, day: date, known: set[str]) -> list[dict]:
        """그날의 공시 가운데 아직 모르는 것. 새것부터 보다가 아는 공시를 만나면 멈춘다. 장중에 1분마다 부른다."""
        found = []
        for corp_cls in ("Y", "K"):
            page, pages = 1, 1
            while page <= pages:
                body = self.http.request("GET", "/api/list.json", _check, params={
                    "crtfc_key": self._key, "bgn_de": ymd(day), "end_de": ymd(day), "corp_cls": corp_cls,
                    "last_reprt_at": "N", "sort": "date", "sort_mth": "desc", "page_no": page, "page_count": 100}).json()
                if body["status"] == "013":
                    break
                pages = int(body["total_page"])
                rows = [r for r in body["list"] if r["rcept_no"] not in known]
                found += [row for r in rows if (row := _row(r))]
                if len(rows) < len(body["list"]):
                    break
                page += 1
        return found

    def accounts(self, corp_codes: list[str], year: int, code: str) -> list[dict]:
        """여러 회사의 정기보고서 주요 계정. 은행·보험·증권사는 주지 않는다.

        응답의 칸 이름은 공식 문서로 확인하지 못했다. 하나라도 없으면 짐작하지 않고 멈춘다.
        """
        body = self.http.request("GET", "/api/fnlttMultiAcnt.json", _check, params={
            "crtfc_key": self._key, "corp_code": ",".join(corp_codes), "bsns_year": str(year), "reprt_code": code}).json()
        rows = body.get("list", []) if body["status"] == "000" else []
        for r in rows:
            if missing := [k for k in ACCOUNT_FIELDS if k not in r]:
                raise ApiError("FIELDS", f"주요 계정 응답에 없는 칸이 있습니다: {', '.join(missing)}")
        return rows

    def corp_codes(self) -> dict[str, str]:
        """종목 코드 → 회사 고유번호. 상장폐지된 회사도 종목 코드가 남아 있는 것은 들어 있다."""
        res = self.http.request("GET", "/api/corpCode.xml", _check_file, params={"crtfc_key": self._key})
        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            text = z.read(z.namelist()[0]).decode("utf-8")
        found = {}
        for item in re.findall(r"<list>(.*?)</list>", text, re.DOTALL):
            cell = {k: v.strip() for k, v in re.findall(r"<(corp_code|stock_code)>(.*?)</\1>", item, re.DOTALL)}
            if cell.get("stock_code"):
                found[cell["stock_code"]] = cell["corp_code"]
        if not found:
            raise ApiError("EMPTY", "회사 고유번호 파일에 종목 코드가 없습니다")
        return found

    def document(self, rcept_no: str) -> str:
        """공시 원문의 글. 표와 글에서 꾸밈을 뺀다. 저장하지 않고 이유를 찾을 때만 읽는다."""
        res = self.http.request("GET", "/api/document.xml", _check_file, params={"crtfc_key": self._key, "rcept_no": rcept_no})
        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            info = max(z.infolist(), key=lambda i: i.file_size)      # 첨부가 함께 오면 가장 큰 것이 본문이다
            if info.file_size > MAX_DOCUMENT:
                raise ApiError("TOO_BIG", "공시 원문이 너무 깁니다")
            raw = z.read(info)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp949", "replace")
        text = re.sub(r"(?is)<(style|script|summary|company-name|document-name)\b.*?</\1>", " ", text)
        text = re.sub(r"(?i)</(p|tr|title|table)>|<br\s*/?>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        return "\n".join(x for line in text.splitlines() if (x := " ".join(line.split())))


def _row(r: dict) -> dict | None:
    """종목 코드가 없는 회사의 공시는 뺀다."""
    if not (r.get("stock_code") or "").strip():
        return None
    return {"rcept_no": r["rcept_no"], "symbol": r["stock_code"].strip(), "corp_code": r["corp_code"],
            "report_nm": r["report_nm"].strip(), "rcept_dt": to_date(r["rcept_dt"])}


def _check_file(res: httpx.Response) -> None:
    """원문은 압축 파일로 오고, 오류는 XML 글로 온다."""
    check_status(res)
    if not res.content.startswith(b"PK"):
        code = re.search(r"<status>(\d+)</status>", res.text)
        if code and code[1] == "020":
            raise LimitReached("020", "OpenDART 호출 한도를 넘었습니다")
        raise ApiError(code[1] if code else "NOT_ZIP", "파일을 받지 못했습니다", retry=bool(code) and code[1] in ("800", "900"))
