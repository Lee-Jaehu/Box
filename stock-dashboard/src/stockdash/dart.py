"""OpenDART 공시검색."""

from datetime import date, timedelta

import httpx

from .config import Settings
from .http import ApiError, Http, LimitReached, check_status
from .parse import to_date, ymd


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
                    if (r.get("stock_code") or "").strip():
                        found[r["rcept_no"]] = {
                            "rcept_no": r["rcept_no"], "symbol": r["stock_code"].strip(),
                            "corp_code": r["corp_code"], "report_nm": r["report_nm"].strip(),
                            "rcept_dt": to_date(r["rcept_dt"]),
                        }
                page += 1
            if len(seen) < total:
                raise ApiError("INCOMPLETE", f"{start}~{end} 공시 {total}건 중 {len(seen)}건만 받았습니다")
        return list(found.values())
