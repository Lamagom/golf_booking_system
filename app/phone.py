"""휴대폰 번호 정규화·가리기 (고객 식별은 이메일 대신 휴대폰 번호). 외부 의존성 없음 (Lambda 공용)."""
import re
from typing import Optional

PHONE_PATTERN = r"^0\d{1,2}-?\d{3,4}-?\d{4}$"


def digits(value: Optional[str]) -> str:
    return re.sub(r"\D", "", value or "")


def normalize(value: Optional[str]) -> Optional[str]:
    """'01012345678' / '010-1234-5678' → '010-1234-5678'. 형식이 아니면 None."""
    d = digits(value)
    if not re.fullmatch(r"0\d{8,10}", d):
        return None
    if d.startswith("02"):
        return f"02-{d[2:-4]}-{d[-4:]}"
    return f"{d[:3]}-{d[3:-4]}-{d[-4:]}"


def mask(value: Optional[str]) -> str:
    """알림 기록·화면용: '010-****-5678'."""
    n = normalize(value)
    if not n:
        return "연락처 없음"
    head, _mid, tail = n.split("-")
    return f"{head}-****-{tail}"
