"""공공데이터포털 금융위원회 주식시세. 공식 시세이고 학습과 채점의 정답이다."""

import re
from datetime import date
from urllib.parse import unquote

import httpx

from .config import DATA_GO_PRICE_URLS, Settings
from .http import ApiError, Http, LimitReached, NotReady, check_status
from .parse import to_date, to_int, to_num, ymd

PAGE_SIZE = 1000
MARKETS = {"KOSPI", "KOSDAQ"}  # KONEX는 버린다


def _check(res: httpx.Response) -> None:
    # 키 오류와 한도 초과는 resultType=json이어도 XML이나 평문으로 온다
    text = res.text
    if "LIMITED_NUMBER_OF_SERVICE_REQUESTS" in text or "API rate limit" in text:
        raise LimitReached("LIMIT", "공공데이터포털 하루 호출 한도를 넘었습니다")
    if not text.lstrip().startswith("{"):
        # errMsg는 늘 'SERVICE ERROR'라 진짜 이유가 든 returnAuthMsg를 먼저 읽는다
        reason = next((m for tag in ("returnAuthMsg", "resultMsg", "errMsg")
                       if (m := re.search(rf"<{tag}>([^<]+)", text))), None)
        if reason:
            raise ApiError("DATA_GO_KR", reason.group(1))
        check_status(res)
        raise ApiError("DATA_GO_KR", text[:200])
    check_status(res)
    header = res.json().get("response", {}).get("header", {})
    if header.get("resultCode") != "00":
        raise ApiError(str(header.get("resultCode")), str(header.get("resultMsg")))


class DataGo:
    def __init__(self, settings: Settings, **http_kw):
        # 포털은 인코딩된 키와 원래 키를 함께 준다. 어느 쪽을 넣어도 되게 원래 키로 맞춘다
        self._key = unquote(settings.need("data_go_kr_key"))
        self._url = DATA_GO_PRICE_URLS[settings.data_go_version]
        self.http = Http(per_second=10, timeout=30, secrets=[*settings.secrets, self._key], **http_kw)

    def _page(self, params: dict) -> dict:
        res = self.http.request("GET", self._url, _check,
                                params={"serviceKey": self._key, "resultType": "json", **params})
        return res.json()["response"]["body"]

    def prices(self, day: date) -> list[dict]:
        """하루치 전 종목. 페이지를 끝까지 읽어 전체 건수와 맞을 때만 돌려준다."""
        rows, page, total = [], 1, None
        while total is None or len(rows) < total:
            body = self._page({"basDt": ymd(day), "numOfRows": PAGE_SIZE, "pageNo": page})
            total = int(body["totalCount"])
            if total == 0:
                raise NotReady(f"{day} 공식 시세가 아직 없습니다")
            items = body.get("items") or {}
            batch = items.get("item", []) if isinstance(items, dict) else items
            batch = [batch] if isinstance(batch, dict) else batch
            if not batch:
                raise ApiError("INCOMPLETE", f"{day}: {total}건 중 {len(rows)}건만 받았습니다")
            rows += batch
            page += 1
        if len(rows) != total:
            raise ApiError("INCOMPLETE", f"{day}: 전체 {total}건인데 {len(rows)}건을 받았습니다")
        if wrong := [r for r in rows if to_date(r["basDt"]) != day]:
            raise ApiError("WRONG_DATE", f"{day}을 요청했는데 {wrong[0]['basDt']} 자료가 왔습니다")
        return [self._row(r) for r in rows if r["mrktCtg"] in MARKETS]

    @staticmethod
    def _row(r: dict) -> dict:
        code = r["srtnCd"].strip()
        return {
            "source": "DATA_GO_KR", "trade_date": to_date(r["basDt"]),
            "symbol": code[1:] if len(code) == 7 and code[0] == "A" else code,
            "name": r["itmsNm"].strip(), "market": r["mrktCtg"],
            "open": to_num(r["mkp"]), "high": to_num(r["hipr"]), "low": to_num(r["lopr"]),
            "close": to_num(r["clpr"]), "diff": to_num(r["vs"]),
            "volume": to_int(r["trqu"]), "value": to_int(r["trPrc"]), "shares": to_int(r["lstgStCnt"]),
            "ex_code": None,
        }
