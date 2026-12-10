"""고객 온라인 본인 확인 (비회원 예약 비밀번호) + 1인 예약 한도. API 서버 전용 (Lambda는 사용하지 않음).

- 휴대폰 번호만으로는 남의 예약을 보거나 취소할 수 있으므로, 처음 온라인 예약할 때 숫자 4자리 비밀번호를 정합니다.
- 조회·취소·대기·스코어카드는 휴대폰 번호 + 비밀번호로 받은 고객 토큰(X-Customer-Token, 기본 60분)으로만 가능.
- 비밀번호 연속 실패 PIN_MAX_FAILS번 → PIN_LOCK_MINUTES분 잠금 (DB에 기록 → 서버 여러 대에서도 공유).
- 비밀번호를 잊으면 프런트가 본인 확인 후 다시 정해 줌 (운영시스템 팀 상세, 작업 기록에 남음).
- 1인 한도: 같은 날 1팀, 같은 달 주말 2팀, 남은 예약 전체 4팀 (직원 전화 예약은 예외).
"""
import base64
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import auth
from . import cloudtrace as trace
from . import phone as phones
from .config import settings
from .models import Customer, Reservation, ReservationStatus as RS, TeeTime
from .passwords import hash_pin, verify_pin
from .services import BookingError, day_type_of

ROLE = "CUSTOMER"
LIVE = (RS.LOCKED, RS.CONFIRMED)


def _norm(phone: Optional[str]) -> str:
    p = phones.normalize(phone)
    if not p:
        raise BookingError(400, "휴대폰 번호 형식이 올바르지 않습니다. (010-1234-5678)", "PHONE")
    return p


def _check_pin_format(pin: Optional[str]) -> str:
    if not pin or len(pin) != 4 or not pin.isdigit():
        raise BookingError(400, "예약 비밀번호는 숫자 4자리입니다.", "PIN_FORMAT")
    return pin


def _get(db: Session, phone: str) -> Optional[Customer]:
    return db.scalars(select(Customer).where(Customer.phone == phone)).first()


def _verify(db: Session, c: Customer, pin: str) -> None:
    now = datetime.now()
    if c.locked_until and c.locked_until > now:
        mins = max(1, int((c.locked_until - now).total_seconds() // 60) + 1)
        raise BookingError(423, f"비밀번호를 {settings.PIN_MAX_FAILS}번 틀려 {mins}분 동안 잠겼습니다. "
                                "잊으셨다면 골프장 프런트로 연락하세요.", "PIN_LOCKED")
    if verify_pin(pin, c.pin_hash or ""):
        if c.failed_count or c.locked_until:
            c.failed_count, c.locked_until = 0, None
            db.commit()
        return
    c.failed_count += 1
    left = settings.PIN_MAX_FAILS - c.failed_count
    if left <= 0:
        c.failed_count, c.locked_until = 0, now + timedelta(minutes=settings.PIN_LOCK_MINUTES)
        db.commit()
        trace.emit("booking", "db", f"비밀번호 {settings.PIN_MAX_FAILS}회 실패 → {settings.PIN_LOCK_MINUTES}분 잠금",
                   ref=phones.mask(c.phone), status="reject")
        raise BookingError(423, f"비밀번호를 {settings.PIN_MAX_FAILS}번 틀려 {settings.PIN_LOCK_MINUTES}분 동안 잠겼습니다.",
                           "PIN_LOCKED")
    db.commit()
    raise BookingError(401, f"휴대폰 번호 또는 예약 비밀번호가 맞지 않습니다. (남은 시도 {left}번)", "PIN_WRONG")


# ---------------------------------------------------------------- 토큰
def issue_token(c: Customer) -> dict[str, Any]:
    exp = int(time.time()) + settings.CUSTOMER_TOKEN_MINUTES * 60
    body = base64.urlsafe_b64encode(f"{c.id}|{ROLE}|{exp}|{c.phone}".encode()).decode()
    return {"token": f"{body}.{auth._sign(body)}", "name": c.name, "phone": c.phone,
            "masked": phones.mask(c.phone), "expires_in": settings.CUSTOMER_TOKEN_MINUTES * 60}


def read_token(token: Optional[str]) -> dict[str, Any]:
    if not token:
        raise BookingError(401, "휴대폰 번호와 예약 비밀번호로 먼저 로그인하세요.", "CUSTOMER_AUTH")
    try:
        info = auth.read_token(token)
    except BookingError as exc:
        raise BookingError(401, "고객 로그인이 만료되었습니다. 다시 로그인하세요." if exc.code == "AUTH_EXPIRED"
                           else "휴대폰 번호와 예약 비밀번호로 먼저 로그인하세요.", "CUSTOMER_AUTH")
    if info["role"] != ROLE:
        raise BookingError(401, "고객 로그인이 필요합니다.", "CUSTOMER_AUTH")
    return {"id": info["id"], "phone": info["name"]}


# ---------------------------------------------------------------- 로그인·예약 시 확인
def login(db: Session, phone: str, pin: str) -> dict[str, Any]:
    phone, pin = _norm(phone), _check_pin_format(pin)
    c = _get(db, phone)
    if c is None or not c.pin_hash:
        raise BookingError(404, "이 번호로 정한 예약 비밀번호가 없습니다. 처음 온라인 예약할 때 정하거나, "
                                "전화로 예약하셨다면 골프장 프런트에 비밀번호 설정을 요청하세요.", "NO_PIN")
    _verify(db, c, pin)
    return issue_token(c)


def for_booking(db: Session, phone: str, pin: Optional[str], name: str) -> Customer:
    """예약 요청 때 본인 확인. 처음인 번호면 이 비밀번호로 고객을 만들고, 이미 있으면 비밀번호를 확인."""
    phone, pin = _norm(phone), _check_pin_format(pin)
    c = _get(db, phone)
    if c is not None and c.pin_hash:
        _verify(db, c, pin)
        return c
    try:
        if c is None:
            c = Customer(phone=phone, name=name.strip()[:50] or "고객")
            db.add(c)
        c.pin_hash, c.pin_set_at = hash_pin(pin), datetime.now()
        db.commit()
    except IntegrityError:            # 같은 번호로 동시에 처음 예약한 경우: 먼저 만든 쪽 비밀번호로 확인
        db.rollback()
        c = _get(db, phone)
        _verify(db, c, pin)
    return c


def by_token(db: Session, token: Optional[str]) -> Customer:
    info = read_token(token)
    c = db.get(Customer, info["id"])
    if c is None or c.phone != info["phone"]:
        raise BookingError(401, "고객 로그인이 필요합니다.", "CUSTOMER_AUTH")
    return c


def set_pin_by_staff(db: Session, phone: str, pin: str, name: Optional[str] = None) -> dict[str, Any]:
    """프런트: 본인 확인 후 비밀번호 설정·재설정 (잠금도 해제)."""
    phone, pin = _norm(phone), _check_pin_format(pin)
    c = _get(db, phone)
    created = c is None
    if created:
        booker = db.scalars(select(Reservation.customer_name).where(Reservation.phone == phone)
                            .order_by(Reservation.id.desc()).limit(1)).first()
        c = Customer(phone=phone, name=(name or booker or "고객")[:50])
        db.add(c)
    c.pin_hash, c.pin_set_at, c.failed_count, c.locked_until = hash_pin(pin), datetime.now(), 0, None
    db.commit()
    return {"phone": phones.mask(phone), "created": created, "name": c.name}


def status_of(db: Session, phone: Optional[str]) -> dict[str, Any]:
    """운영시스템 팀 상세에 표시: 온라인 비밀번호 유무·잠금 여부."""
    p = phones.normalize(phone)
    c = _get(db, p) if p else None
    return {"has_pin": bool(c and c.pin_hash),
            "locked": bool(c and c.locked_until and c.locked_until > datetime.now())}


# ---------------------------------------------------------------- 1인 예약 한도
def check_limits(db: Session, phone: str, tee_time_id: int) -> None:
    tt = db.get(TeeTime, tee_time_id)
    if tt is None:
        return
    rows = db.execute(select(TeeTime.play_date).join(Reservation, Reservation.tee_time_id == TeeTime.id)
                      .where(Reservation.phone == phone, Reservation.status.in_(LIVE),
                             TeeTime.play_date >= date.today())).scalars().all()
    if sum(1 for d in rows if d == tt.play_date) >= settings.LIMIT_PER_DAY:
        raise BookingError(409, f"같은 날은 {settings.LIMIT_PER_DAY}팀까지 예약할 수 있습니다. "
                                "추가 팀은 골프장으로 전화 주세요.", "LIMIT_DAY")
    if day_type_of(tt.play_date) == "WEEKEND":
        same = [d for d in rows if day_type_of(d) == "WEEKEND" and (d.year, d.month) == (tt.play_date.year, tt.play_date.month)]
        if len(same) >= settings.LIMIT_WEEKEND_PER_MONTH:
            raise BookingError(409, f"주말 예약은 한 달에 {settings.LIMIT_WEEKEND_PER_MONTH}팀까지입니다.", "LIMIT_WEEKEND")
    if len(rows) >= settings.LIMIT_ACTIVE_TOTAL:
        raise BookingError(409, f"남은 예약이 {settings.LIMIT_ACTIVE_TOTAL}팀이면 더 예약할 수 없습니다. "
                                "라운드를 마치거나 취소한 뒤 예약하세요.", "LIMIT_TOTAL")


def active_count(db: Session, phone: str) -> int:
    return db.scalar(select(func.count(Reservation.id)).join(TeeTime, Reservation.tee_time_id == TeeTime.id)
                     .where(Reservation.phone == phone, Reservation.status.in_(LIVE),
                            TeeTime.play_date >= date.today())) or 0
