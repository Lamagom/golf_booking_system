"""직원 로그인과 권한 (운영시스템 전용, Lambda는 사용하지 않음).

토큰 = base64(직원ID.권한.만료시각.이름) + HMAC-SHA256 서명. 서버에 세션을 저장하지 않아 EC2를 늘려도 그대로 동작
(AUTH_SECRET 또는 Parameter Store의 같은 키를 모든 서버가 사용).
  MANAGER(지배인): 전체 + 결제 취소(환불)·일 마감·티 오픈·배치
  FRONT(프런트)  : 체크인·팀원·배정·티 이동·조인·전표·수납
  POS(그늘집)    : 현황판·락커 조회·전표 추가
"""
import base64
import hashlib
import hmac
import logging
import secrets
import time
from functools import lru_cache
from typing import Any, Optional

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import Staff
from .passwords import verify_pin
from .services import BookingError

log = logging.getLogger("golf.auth")
ALL = ("MANAGER", "FRONT", "POS")
FRONT = ("MANAGER", "FRONT")
MANAGER = ("MANAGER",)


@lru_cache(maxsize=1)
def secret() -> bytes:
    """토큰 서명 키. 여러 서버가 같은 키를 쓰도록 Parameter Store(SecureString)에서 읽음."""
    if settings.AUTH_SECRET:
        return settings.AUTH_SECRET.encode()
    if settings.AUTH_SECRET_PARAM:
        import boto3  # 로컬에서는 불필요
        ssm = boto3.client("ssm", region_name=settings.AWS_REGION)
        value = ssm.get_parameter(Name=settings.AUTH_SECRET_PARAM, WithDecryption=True)["Parameter"]["Value"]
        log.info("로그인 서명 키: Parameter Store %s", settings.AUTH_SECRET_PARAM)
        return value.encode()
    log.warning("AUTH_SECRET/AUTH_SECRET_PARAM 미설정: 서버별 임의 키 사용 (서버 1대, 재시작 시 재로그인)")
    return secrets.token_hex(32).encode()


def _sign(body: str) -> str:
    return hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()


def issue_token(staff: Staff) -> str:
    exp = int(time.time()) + settings.AUTH_TTL_HOURS * 3600
    body = base64.urlsafe_b64encode(f"{staff.id}|{staff.role}|{exp}|{staff.name}".encode()).decode()
    return f"{body}.{_sign(body)}"


def read_token(token: str) -> dict[str, Any]:
    body, _, sig = token.partition(".")
    if not body or not hmac.compare_digest(_sign(body), sig):
        raise BookingError(401, "로그인이 필요합니다.", "AUTH")
    try:
        sid, role, exp, name = base64.urlsafe_b64decode(body.encode()).decode().split("|", 3)
    except ValueError:
        raise BookingError(401, "로그인이 필요합니다.", "AUTH")
    if int(exp) < time.time():
        raise BookingError(401, "로그인 시간이 만료되었습니다. 다시 로그인하세요.", "AUTH_EXPIRED")
    return {"id": int(sid), "role": role, "name": name, "role_label": _label(role)}


def _label(role: str) -> str:
    return {"MANAGER": "지배인", "FRONT": "프런트", "POS": "그늘집·식당"}.get(role, role)


def login(db: Session, login_id: str, pin: str) -> dict[str, Any]:
    staff = db.scalars(select(Staff).where(Staff.login_id == login_id.strip(), Staff.active.is_(True))).first()
    if staff is None or not verify_pin(pin, staff.pin_hash):
        raise BookingError(401, "아이디 또는 PIN이 올바르지 않습니다.", "LOGIN")
    return {"token": issue_token(staff), "staff": {"id": staff.id, "login_id": staff.login_id, "name": staff.name,
                                                    "role": staff.role, "role_label": _label(staff.role)},
            "expires_in": settings.AUTH_TTL_HOURS * 3600}


def require(*roles: str):
    """FastAPI 의존성: Authorization: Bearer <token> 확인 후 권한 검사. STAFF_AUTH=false면 지배인으로 간주."""
    allowed = roles or ALL

    def dep(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
        if not settings.STAFF_AUTH:
            return {"id": 0, "role": "MANAGER", "name": "시스템", "role_label": "지배인"}
        if not authorization or not authorization.lower().startswith("bearer "):
            raise BookingError(401, "로그인이 필요합니다.", "AUTH")
        staff = read_token(authorization[7:].strip())
        if staff["role"] not in allowed:
            raise BookingError(403, f"{staff['role_label']} 권한으로는 할 수 없는 작업입니다.", "FORBIDDEN")
        return staff
    return Depends(dep)
