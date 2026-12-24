"""응답 글자를 값으로 바꾼다. 읽지 못하면 조용히 넘기지 않고 None 또는 오류로 드러낸다."""

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


def ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def to_date(text: str | None) -> date | None:
    """'20250102', '2025/01/02', '2025/01/02 ~ 2025/01/10'(앞 날짜)를 읽는다."""
    digits = re.sub(r"\D", "", text or "")[:8]
    try:
        return datetime.strptime(digits, "%Y%m%d").date()
    except ValueError:
        return None


def to_num(text) -> Decimal | None:
    try:
        return Decimal(str(text).replace(",", "").strip())
    except InvalidOperation:
        return None


def to_int(text) -> int | None:
    n = to_num(text)
    return None if n is None else int(n)


def payload_hash(row: dict) -> str:
    canon = {k: format(v.normalize(), "f") if isinstance(v, Decimal) else str(v) for k, v in row.items() if v is not None}
    return hashlib.sha256(json.dumps(canon, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
