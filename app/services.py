"""예약 도메인 로직. FastAPI(EC2)와 Lambda 워커가 이 모듈을 함께 사용합니다.

예약 파이프라인 (Phase 3)
  API  : 티타임 검증 → [DynamoDB] 선점 잠금 → [RDS] AVAILABLE→LOCKED → [SQS] booking.requested 발행 → 202
  워커 : [SQS→Lambda booking_worker] LOCKED→CONFIRMED (RDS) → 잠금 해제 → [SNS] 확정 알림
         실패 시 SQS가 최대 3회 재시도 → DLQ. 확정되지 못한 LOCKED는 HOLD_MINUTES 후 자동 반환.
"""
import json
import logging
import os
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Iterable, Optional

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from .adapters import get_cache, get_lock, get_metrics, get_notifier, get_ocr, get_queue, get_storage
from .config import settings
from . import cloudtrace as trace
from . import phone as phones
from . import settlement as stl
from .models import (Caddie, Charge, ChargeCategory as CC, Course, DayType, GreenFeeRule, Notification, Reservation,
                     ReservationMember, ReservationStatus as RS, RoundPart, Scorecard, ScorecardStatus as SS, TeeTime,
                     TeeTimeStatus as TS)

if TYPE_CHECKING:  # Lambda 패키지에 pydantic을 넣지 않기 위해 타입 힌트용으로만 import
    from .schemas import ReservationRequest

log = logging.getLogger("golf.services")
SOURCE = os.getenv("AWS_LAMBDA_FUNCTION_NAME", "api")


class BookingError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "ERROR"):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


# ================================================================ 상태 전이 규칙
# AVAILABLE → LOCKED → CONFIRMED → CHECKED_IN → COMPLETED
#                          └→ NO_SHOW      (취소 시 티타임은 AVAILABLE로 복귀)
# 되돌리기(직원 실수 정정, 마감 전만): CHECKED_IN → CONFIRMED (내장 취소), COMPLETED → CHECKED_IN (퇴장 취소),
#                                      NO_SHOW → CONFIRMED (노쇼 취소, 위약금 전표 취소)
TEE_TIME_TRANSITIONS = {
    TS.AVAILABLE: {TS.LOCKED},
    TS.LOCKED: {TS.CONFIRMED, TS.AVAILABLE},
    TS.CONFIRMED: {TS.CHECKED_IN, TS.NO_SHOW, TS.AVAILABLE},
    TS.CHECKED_IN: {TS.COMPLETED, TS.CONFIRMED},
    TS.COMPLETED: {TS.CHECKED_IN},
    TS.NO_SHOW: {TS.CONFIRMED},
}
RESERVATION_TRANSITIONS = {
    RS.LOCKED: {RS.CONFIRMED, RS.CANCELLED},
    RS.CONFIRMED: {RS.CHECKED_IN, RS.NO_SHOW, RS.CANCELLED},
    RS.CHECKED_IN: {RS.COMPLETED, RS.CONFIRMED},
    RS.COMPLETED: {RS.CHECKED_IN},
    RS.NO_SHOW: {RS.CONFIRMED},
    RS.CANCELLED: set(),
}


def _move(obj: Any, new_status: str, rules: dict[str, set[str]], label: str) -> None:
    if new_status not in rules.get(obj.status, set()):
        raise BookingError(409, f"{label} 상태를 {obj.status}에서 {new_status}(으)로 바꿀 수 없습니다.",
                           "INVALID_TRANSITION")
    obj.status = new_status


def _move_tee_time(tt: TeeTime, new_status: str) -> None:
    _move(tt, new_status, TEE_TIME_TRANSITIONS, "티타임")
    tt.version += 1
    if new_status != TS.LOCKED:
        tt.hold_expires_at = None


def _move_reservation(r: Reservation, new_status: str) -> None:
    _move(r, new_status, RESERVATION_TRANSITIONS, "예약")


def hold_key(tee_time_id: int) -> str:
    return f"hold:tee_time:{tee_time_id}"


@contextmanager
def tee_time_mutex(tee_time_id: int):
    """짧은 상호 배제 잠금: 같은 티타임의 상태 변경을 한 번에 하나만 (확정·취소·체크인 등)."""
    lock = get_lock()
    key = f"mutex:tee_time:{tee_time_id}"
    token = lock.acquire(key, settings.LOCK_TTL_SECONDS)
    if token is None:
        raise BookingError(409, "다른 요청이 이 티타임을 처리 중입니다. 잠시 후 다시 시도하세요.", "BUSY")
    try:
        yield
    finally:
        lock.release(key, token)


def _release_hold(r: Reservation) -> None:
    if r.hold_token:
        try:
            get_lock().release(hold_key(r.tee_time_id), r.hold_token)
        except Exception:
            log.exception("선점 잠금 해제 실패 (TTL로 자동 만료됨)")


# ================================================================ 그린피 / 시간 계산
def day_type_of(d: date) -> str:
    return DayType.WEEKEND if d.weekday() >= 5 else DayType.WEEKDAY


def resolve_green_fee(rules: Iterable[GreenFeeRule], play_date: date, part_no: int, tee_off: str) -> GreenFeeRule:
    dt = day_type_of(play_date)
    for rule in rules:
        if rule.day_type == dt and rule.part_no == part_no and rule.time_from <= tee_off <= rule.time_to:
            return rule
    raise BookingError(400, f"그린피 규칙이 없습니다: {play_date} {dt} {part_no}부 {tee_off}")


def tee_off_slots(first_tee: str, last_tee: str, interval: int) -> list[str]:
    cur = datetime.strptime(first_tee, "%H:%M")
    last = datetime.strptime(last_tee, "%H:%M")
    slots = []
    while cur <= last:
        slots.append(cur.strftime("%H:%M"))
        cur += timedelta(minutes=interval)
    return slots


def fees_for(price_per_player: int, players: int) -> dict[str, int]:
    green = price_per_player * players
    cart, caddie = settings.CART_FEE_PER_TEAM, settings.CADDIE_FEE_PER_TEAM
    return {"green_fee": green, "cart_fee": cart, "caddie_fee": caddie, "total_price": green + cart + caddie}


def _starts_at(tt: TeeTime) -> datetime:
    return datetime.combine(tt.play_date, datetime.strptime(tt.tee_off, "%H:%M").time())


def cancel_penalty(r: Reservation, today: Optional[date] = None) -> dict[str, Any]:
    """예약 취소 위약금 (공정위 골프장 표준약관 기준). 확정(CONFIRMED) 예약에만 부과, 선점(LOCKED) 취소는 무료.
    기준 금액은 팀 그린피(1인 그린피 x 인원, 카트비 제외)."""
    play = r.tee_time.play_date
    days = (play - (today or date.today())).days
    weekend = day_type_of(play) == DayType.WEEKEND
    free_days = settings.CANCEL_FREE_DAYS_WEEKEND if weekend else settings.CANCEL_FREE_DAYS_WEEKDAY
    rate = 0.0
    if r.status == RS.CONFIRMED and days < free_days:
        rate = settings.CANCEL_PENALTY_RATES.get(max(days, 0), settings.CANCEL_PENALTY_RATE_EARLY)
    when = "당일" if days <= 0 else f"{days}일 전"
    return {"days_before": max(days, 0), "free_until": (play - timedelta(days=free_days)).isoformat(),
            "free_days": free_days, "day_type": "주말" if weekend else "주중", "rate": rate,
            "amount": int(r.green_fee * rate), "label": f"{when} 취소" + (f" · 그린피 {int(rate * 100)}%" if rate else " · 무료")}


# ================================================================ 캐시 (버전 키 무효화)
def _ver_key(play_date: date) -> str:
    return f"tt:ver:{play_date.isoformat()}"


def invalidate_tee_times(*dates: date) -> None:
    cache = get_cache()
    if dates:
        trace.emit("booking", "cache", f"{', '.join(sorted({d.isoformat() for d in dates}))} 버전 키 +1 → 조회 캐시 무효화")
    for d in {d for d in dates if d}:
        cache.incr(_ver_key(d))


# ================================================================ 직렬화
def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") if dt else None


def route_label(course: Course) -> str:
    """18홀 루트 표기. 예) 연코스 출발 → 암코스 = "연→암" """
    nxt = course.next_course
    if not nxt:
        return course.name
    return f"{course.name.removesuffix('코스')}→{nxt.name.removesuffix('코스')}"


def course_dict(c: Course) -> dict[str, Any]:
    return {"id": c.id, "code": c.code, "name": c.name, "holes": c.holes, "par": c.par,
            "next_course_id": c.next_course_id, "next_course_name": c.next_course.name if c.next_course else None,
            "route": route_label(c), "green_fee_adjust": c.green_fee_adjust}


def tee_time_dict(tt: TeeTime) -> dict[str, Any]:
    is_past = _starts_at(tt) <= datetime.now()
    offered = bool(tt.offer_phone and tt.offer_until and tt.offer_until > datetime.now())
    return {
        "id": tt.id, "course_id": tt.course_id, "course_code": tt.course.code, "course_name": tt.course.name,
        "route": route_label(tt.course),
        "play_date": tt.play_date.isoformat(), "day_type": day_type_of(tt.play_date),
        "part_no": tt.part_no, "part_name": tt.part.name, "tee_off": tt.tee_off, "max_players": tt.max_players,
        "fee_label": tt.fee_label, "price_per_player": tt.price_per_player,
        "team_price": tt.price_per_player * settings.TEAM_SIZE, "status": tt.status,
        "hold_expires_at": _iso(tt.hold_expires_at), "is_past": is_past,
        "bookable": tt.status == TS.AVAILABLE and not is_past and not offered,
        # 대기 예약: 우선권 제공 중이면 대기 1순위 고객만 예약 가능, 찬 티타임은 대기 신청 가능
        "offered_until": _iso(tt.offer_until) if offered else None,
        "waitlist_open": (offered or tt.status in (TS.LOCKED, TS.CONFIRMED))
                         and _starts_at(tt) - timedelta(minutes=30) > datetime.now(),
    }


def reservation_dict(r: Reservation) -> dict[str, Any]:
    tt = r.tee_time
    return {
        "id": r.id, "tee_time_id": r.tee_time_id, "course_code": tt.course.code, "course_name": tt.course.name,
        "route": route_label(tt.course), "play_date": tt.play_date.isoformat(), "part_no": tt.part_no, "part_name": tt.part.name,
        "tee_off": tt.tee_off, "fee_label": tt.fee_label, "customer_name": r.customer_name, "phone": r.phone,
        "players": r.players, "green_fee": r.green_fee, "cart_fee": r.cart_fee, "caddie_fee": r.caddie_fee,
        "total_price": r.total_price, "status": r.status, "created_at": _iso(r.created_at),
        "hold_expires_at": _iso(r.hold_expires_at), "confirmed_at": _iso(r.confirmed_at),
        "checked_in_at": _iso(r.checked_in_at), "completed_at": _iso(r.completed_at),
        "no_show_at": _iso(r.no_show_at), "cancelled_at": _iso(r.cancelled_at), "cancel_reason": r.cancel_reason,
        "cancellable": r.status in (RS.LOCKED, RS.CONFIRMED) and _starts_at(tt) > datetime.now(),
        "cancel_penalty": cancel_penalty(r) if r.status in (RS.LOCKED, RS.CONFIRMED) else None,
        "cart_no": r.cart_no, "caddie_id": r.caddie_id, "caddie_name": r.caddie.name if r.caddie else None,
        "member_names": [m.name for m in r.members],
    }


def scorecard_dict(s: Scorecard) -> dict[str, Any]:
    url = None
    if s.ocr_status not in (SS.UPLOADING,):
        try:
            url = get_storage().get_url(s.storage_key)
        except Exception:
            url = None
    return {
        "id": s.id, "reservation_id": s.reservation_id, "phone": s.phone, "file_url": url,
        "storage_key": s.storage_key, "original_name": s.original_name, "size_bytes": s.size_bytes,
        "ocr_status": s.ocr_status, "total_score": s.total_score,
        "parsed": json.loads(s.parsed_json) if s.parsed_json else None,
        "created_at": _iso(s.created_at), "processed_at": _iso(s.processed_at),
    }


# ================================================================ 기준정보 조회
def get_meta(db: Session) -> dict[str, Any]:
    courses = db.scalars(select(Course).order_by(Course.sort_order)).all()
    parts = db.scalars(select(RoundPart).order_by(RoundPart.part_no)).all()
    rules = db.scalars(select(GreenFeeRule).order_by(GreenFeeRule.day_type.desc(), GreenFeeRule.part_no,
                                                     GreenFeeRule.time_from)).all()
    return {
        "club": {"name": settings.CLUB_NAME, "name_en": settings.CLUB_NAME_EN},
        "courses": [course_dict(c) for c in courses],
        "parts": [{"part_no": p.part_no, "name": p.name, "first_tee": p.first_tee, "last_tee": p.last_tee}
                  for p in parts],
        "green_fee_rules": [{"day_type": r.day_type, "part_no": r.part_no, "time_from": r.time_from,
                             "time_to": r.time_to, "label": r.label, "price_per_player": r.price_per_player}
                            for r in rules],
        "policy": {
            "tee_interval_minutes": settings.TEE_INTERVAL_MINUTES, "team_size": settings.TEAM_SIZE,
            "min_players": settings.MIN_PLAYERS, "cart_fee_per_team": settings.CART_FEE_PER_TEAM,
            "caddie_fee_per_team": settings.CADDIE_FEE_PER_TEAM, "hold_minutes": settings.HOLD_MINUTES,
            "no_show_penalty_rate": settings.NO_SHOW_PENALTY_RATE, "demo_mode": settings.DEMO_MODE,
            "limits": {"per_day": settings.LIMIT_PER_DAY, "weekend_per_month": settings.LIMIT_WEEKEND_PER_MONTH,
                       "active_total": settings.LIMIT_ACTIVE_TOTAL},
            "waitlist": {"per_tee": settings.WAITLIST_PER_TEE, "per_customer": settings.WAITLIST_PER_CUSTOMER,
                         "offer_minutes": settings.WAITLIST_OFFER_MINUTES},
            "pin": {"max_fails": settings.PIN_MAX_FAILS, "lock_minutes": settings.PIN_LOCK_MINUTES},
            "cancel_free_days": {"WEEKDAY": settings.CANCEL_FREE_DAYS_WEEKDAY,
                                 "WEEKEND": settings.CANCEL_FREE_DAYS_WEEKEND},
            "cancel_penalty_rates": {"early": settings.CANCEL_PENALTY_RATE_EARLY, "day_before": settings.CANCEL_PENALTY_RATES[1],
                                     "same_day": settings.CANCEL_PENALTY_RATES[0]},
            "max_upload_mb": settings.MAX_UPLOAD_MB, "cart_count": settings.CART_COUNT,
        },
        "pos": {"menu": stl.MENU, "outlets": stl.OUTLETS, "categories": stl.CATEGORY_LABEL,
                "methods": stl.METHOD_LABEL, "installments": stl.INSTALLMENTS,
                "cash_receipt_types": stl.CASH_RECEIPT_TYPES},
        "member_types": {k: v["label"] for k, v in stl.MEMBER_TYPES.items()},
        "member_type_rates": {k: v["rate"] for k, v in stl.MEMBER_TYPES.items()},
        "member_type_fixed": {k: v["fixed"] for k, v in stl.MEMBER_TYPES.items() if v.get("fixed") is not None},
        "roles": stl.ROLES,
        "pipeline": backends(),
    }


def backends() -> dict[str, str]:
    return {"storage": settings.STORAGE_BACKEND, "lock": settings.LOCK_BACKEND, "cache": settings.CACHE_BACKEND,
            "queue": settings.QUEUE_BACKEND, "ocr": settings.OCR_BACKEND, "notifier": settings.NOTIFIER_BACKEND,
            "metrics": settings.METRICS_BACKEND}


# ================================================================ 티타임 / 예약 조회
def release_expired_holds(db: Session) -> int:
    """확정되지 못하고 HOLD_MINUTES가 지난 LOCKED 예약을 취소하고 티타임을 되돌림 (워커 장애·DLQ 대비)."""
    now = datetime.now()
    expired = db.scalars(
        select(Reservation).options(joinedload(Reservation.tee_time))
        .where(Reservation.status == RS.LOCKED, Reservation.hold_expires_at < now)
    ).all()
    dates = []
    for r in expired:
        _move_reservation(r, RS.CANCELLED)
        r.cancelled_at = now
        r.cancel_reason = "HOLD_EXPIRED"
        if r.tee_time.status == TS.LOCKED:
            _move_tee_time(r.tee_time, TS.AVAILABLE)
        dates.append(r.tee_time.play_date)
    if expired:
        db.commit()
        for r in expired:
            _release_hold(r)
        invalidate_tee_times(*dates)
        get_metrics().put("HoldExpired", len(expired))
        trace.emit("booking", "db", f"만료된 선점 {len(expired)}건 취소 → 티타임 반환 (LOCKED → AVAILABLE)",
                   ref=", ".join(f"예약 #{r.id}" for r in expired[:3]), status="reject")
    from . import waitlist
    for tid in {r.tee_time_id for r in expired}:
        waitlist.offer_next(db, tid)          # 풀린 티를 대기 1순위에게
    waitlist.expire_offers(db)                # 우선권 시간이 지난 대기 → 다음 대기자
    return len(expired)


def list_tee_times(db: Session, play_date: date, course_id: Optional[int],
                   part_no: Optional[int]) -> tuple[list[dict], bool]:
    """티타임 목록. 캐시 히트면 (목록, True). 미스면 DB 조회 후 TEE_TIME_CACHE_TTL초 저장."""
    cache, metrics = get_cache(), get_metrics()
    t = trace.Timer()
    ref = f"{play_date.isoformat()} 티타임 조회"
    version = cache.raw_get(_ver_key(play_date)) or "0"
    key = f"tt:list:{play_date.isoformat()}:v{version}:c{course_id or 'all'}:p{part_no or 'all'}"
    cached = cache.get(key)
    if cached is not None:
        metrics.put("TeeTimeCacheHit")
        trace.emit("query", "cache", "캐시 HIT → DB를 읽지 않고 바로 응답", ref=ref, t=t)
        return json.loads(cached), True

    metrics.put("TeeTimeCacheMiss")
    trace.emit("query", "cache", "캐시 MISS → DB 조회로", ref=ref, t=t, status="reject")
    t = trace.Timer()
    release_expired_holds(db)
    stmt = (select(TeeTime).join(TeeTime.course)
            .options(joinedload(TeeTime.course), joinedload(TeeTime.part))
            .where(TeeTime.play_date == play_date)
            .order_by(TeeTime.part_no, Course.sort_order, TeeTime.tee_off))
    if course_id:
        stmt = stmt.where(TeeTime.course_id == course_id)
    if part_no:
        stmt = stmt.where(TeeTime.part_no == part_no)
    rows = [tee_time_dict(t) for t in db.scalars(stmt).all()]
    version = cache.raw_get(_ver_key(play_date)) or "0"  # 만료 처리로 버전이 바뀌었을 수 있음
    key = f"tt:list:{play_date.isoformat()}:v{version}:c{course_id or 'all'}:p{part_no or 'all'}"
    trace.emit("query", "db", f"티타임 {len(rows)}개 조회", ref=ref, t=t)
    cache.set(key, json.dumps(rows, ensure_ascii=False), settings.TEE_TIME_CACHE_TTL)
    trace.emit("query", "cache", f"결과 저장 (TTL {settings.TEE_TIME_CACHE_TTL}초) → 다음 조회는 HIT", ref=ref)
    return rows, False


def _get_reservation(db: Session, reservation_id: int) -> Reservation:
    r = db.scalars(
        select(Reservation)
        .options(joinedload(Reservation.tee_time).joinedload(TeeTime.course),
                 joinedload(Reservation.tee_time).joinedload(TeeTime.part))
        .where(Reservation.id == reservation_id)
    ).first()
    if r is None:
        raise BookingError(404, "예약을 찾을 수 없습니다.", "NOT_FOUND")
    return r


def _check_owner(r: Reservation, phone: str) -> None:
    if not r.phone or phones.digits(r.phone) != phones.digits(phone):
        raise BookingError(403, "예약자 휴대폰 번호가 일치하지 않습니다.", "FORBIDDEN")


def get_reservation(db: Session, reservation_id: int, phone: str) -> dict[str, Any]:
    r = _get_reservation(db, reservation_id)
    _check_owner(r, phone)
    return reservation_dict(r)


def list_reservations(db: Session, phone: Optional[str] = None, play_date: Optional[date] = None,
                      status: Optional[str] = None, limit: int = 500) -> list[dict[str, Any]]:
    release_expired_holds(db)
    stmt = (select(Reservation).join(Reservation.tee_time)
            .options(joinedload(Reservation.tee_time).joinedload(TeeTime.course),
                     joinedload(Reservation.tee_time).joinedload(TeeTime.part),
                     joinedload(Reservation.caddie), selectinload(Reservation.members)))
    if phone:
        stmt = stmt.where(Reservation.phone == (phones.normalize(phone) or "-"))
    if play_date:
        stmt = stmt.where(TeeTime.play_date == play_date)
    if status:
        stmt = stmt.where(Reservation.status == status)
    if phone:
        stmt = stmt.order_by(TeeTime.play_date.desc(), TeeTime.tee_off, Reservation.id.desc())
    else:
        stmt = stmt.order_by(TeeTime.play_date, TeeTime.tee_off, TeeTime.course_id, Reservation.id.desc())
    return [reservation_dict(r) for r in db.scalars(stmt.limit(limit)).unique().all()]


# ================================================================ 팀원
def build_members(booker: str, companions: list[str], players: int,
                  phone: Optional[str] = None) -> list[ReservationMember]:
    """예약 인원만큼 팀원 생성. 동반자 이름을 모르면 '동반자N'으로 두고 체크인 때 프런트에서 수정."""
    names = [booker] + [c.strip() for c in companions if c and c.strip()][:players - 1]
    names += [f"동반자{i}" for i in range(len(names), players)]
    return [ReservationMember(seq=i + 1, name=n[:50], is_booker=i == 0, phone=phone if i == 0 else None)
            for i, n in enumerate(names)]


def settlement_of(r: Reservation) -> dict[str, Any]:
    members = list(r.members)
    data = stl.compute([m.id for m in members],
                       [(c.member_id, c.amount) for c in r.charges if not c.voided],
                       [(p.member_id, p.amount) for p in r.payments if not p.voided],
                       solo_keys=[m.id for m in members if m.is_join])
    by_id = {m.id: m for m in members}
    for row in data["members"]:
        m = by_id[row.pop("key")]
        row.update({"member_id": m.id, "seq": m.seq, "name": m.name, "locker_no": m.locker_no,
                    "is_booker": m.is_booker, "is_join": m.is_join})
    return data


def green_fee_charge(r: Reservation, m: ReservationMember) -> Charge:
    """회원 구분을 적용한 1인 그린피 전표."""
    tt = r.tee_time
    price = stl.member_green_fee(tt.price_per_player, m.member_type)
    kind = stl.MEMBER_TYPES.get(m.member_type, {}).get("label", "비회원")
    label = f"그린피 {tt.fee_label}" + ("" if m.member_type in (None, "GUEST") else f" ({kind})")
    return Charge(member=m, category=CC.GREEN_FEE, outlet="FRONT", item=label, qty=1, unit_price=price,
                  amount=price)


def post_cart_fee(r: Reservation) -> None:
    """카트비를 현재 인원수로 1/N 발행 (인원 변경 시 기존 카트비 전표는 취소 후 다시 발행)."""
    for c in r.charges:
        if c.category == CC.CART_FEE and not c.voided:
            c.voided = True
    members = list(r.members)
    for m, cart in zip(members, stl.split_even(r.cart_fee, len(members))):
        r.charges.append(Charge(member=m, category=CC.CART_FEE, outlet="FRONT", item=f"카트비 (1/{len(members)})",
                                qty=1, unit_price=cart, amount=cart))


def _post_round_charges(r: Reservation) -> None:
    """체크인 시 그린피(1인, 회원 구분 적용)·카트비(인원 분할) 전표 자동 발행."""
    for m in r.members:
        r.charges.append(green_fee_charge(r, m))
    post_cart_fee(r)


def assign_locker(db: Session, r: Reservation, m: ReservationMember) -> None:
    """개인 도착 처리: 당일 다음 락커 번호 배정."""
    if m.locker_no is None:
        db.flush()
        d = r.tee_time.play_date
        max_locker = db.scalar(select(func.max(ReservationMember.locker_no)).join(Reservation)
                               .join(TeeTime).where(TeeTime.play_date == d)) or (settings.LOCKER_START - 1)
        m.locker_no = max_locker + 1
    m.checked_in_at = m.checked_in_at or datetime.now()


def _assign_check_in(db: Session, r: Reservation, member_ids: Optional[list[int]] = None) -> None:
    """락커 번호(도착한 팀원)·카트·캐디 배정 + 기본 전표 발행. member_ids 없으면 팀 전원 도착."""
    d = r.tee_time.play_date
    for m in r.members:
        if member_ids is None or m.id in member_ids:
            assign_locker(db, r, m)
    busy = db.execute(select(Reservation.cart_no, Reservation.caddie_id).join(TeeTime)
                      .where(TeeTime.play_date == d, Reservation.status == RS.CHECKED_IN)).all()
    busy_carts = {c for c, _ in busy if c}
    busy_caddies = {k for _, k in busy if k}
    if r.cart_no is None:
        r.cart_no = next((n for n in range(1, settings.CART_COUNT + 1) if n not in busy_carts), None)
    if r.caddie_id is None:
        used_today = dict(db.execute(select(Reservation.caddie_id, func.count(Reservation.id)).join(TeeTime)
                                     .where(TeeTime.play_date == d, Reservation.caddie_id.is_not(None))
                                     .group_by(Reservation.caddie_id)).all())
        free = [c for c in db.scalars(select(Caddie).where(Caddie.active.is_(True)).order_by(Caddie.caddie_no))
                if c.id not in busy_caddies]
        free.sort(key=lambda c: (used_today.get(c.id, 0), c.caddie_no))  # 오늘 덜 나간 캐디부터 (순번제)
        r.caddie_id = free[0].id if free else None
    if not any(c.category == CC.GREEN_FEE and not c.voided for c in r.charges):
        _post_round_charges(r)


def _post_penalty(r: Reservation) -> None:
    amount = int(r.green_fee * settings.NO_SHOW_PENALTY_RATE)
    booker = next((m for m in r.members if m.is_booker), None)
    r.charges.append(Charge(member=booker, category=CC.PENALTY, outlet="FRONT",
                            item=f"노쇼 위약금 (그린피 {int(settings.NO_SHOW_PENALTY_RATE * 100)}%)",
                            qty=1, unit_price=amount, amount=amount))


def _post_cancel_penalty(r: Reservation, pen: dict[str, Any]) -> None:
    """기한이 지난 취소: 위약금 전표를 남겨 이용 예정일 정산의 미수금으로 관리 (프런트에서 수납)."""
    if pen["amount"] <= 0:
        return
    booker = next((m for m in r.members if m.is_booker), None)
    r.charges.append(Charge(member=booker, category=CC.PENALTY, outlet="FRONT",
                            item=f"취소 위약금 ({pen['label']})", qty=1, unit_price=pen["amount"], amount=pen["amount"]))


# ================================================================ 예약 요청 (API)
def request_reservation(db: Session, req: "ReservationRequest") -> dict[str, Any]:
    """① 검증 → ② DynamoDB 선점 잠금 → ③ RDS AVAILABLE→LOCKED → ④ SQS 발행. 확정은 워커가 수행."""
    metrics = get_metrics()
    metrics.put("BookingRequested")
    tt = db.scalars(select(TeeTime).options(joinedload(TeeTime.course), joinedload(TeeTime.part))
                    .where(TeeTime.id == req.tee_time_id)).first()
    if tt is None:
        raise BookingError(404, "티타임을 찾을 수 없습니다.", "NOT_FOUND")
    if _starts_at(tt) <= datetime.now():
        raise BookingError(400, "이미 지난 티타임은 예약할 수 없습니다.", "PAST")
    if not settings.MIN_PLAYERS <= req.players <= tt.max_players:
        raise BookingError(400, f"1팀은 {settings.MIN_PLAYERS}~{tt.max_players}명으로 예약할 수 있습니다.",
                           "PLAYERS")

    # ② 선점 잠금: 여러 서버·요청 중 1건만 통과 (DynamoDB 조건부 쓰기)
    lock = get_lock()
    t = trace.Timer()
    tt_ref = f"티타임 #{tt.id} {tt.tee_off}"
    token = lock.acquire(hold_key(tt.id), settings.HOLD_MINUTES * 60)
    if token is None:
        metrics.put("LockConflict")
        trace.emit("booking", "lock", f"조건부 쓰기 거절: 이미 선점됨 ({req.customer_name})", ref=tt_ref,
                   status="reject", t=t)
        raise BookingError(409, "다른 고객이 먼저 선점한 티타임입니다. (선점 잠금 충돌)", "LOCK_CONFLICT")
    trace.emit("booking", "lock", f"조건부 쓰기 성공: {req.customer_name} 선점 (TTL {settings.HOLD_MINUTES}분)",
               ref=tt_ref, t=t)
    t = trace.Timer()

    try:
        with tee_time_mutex(tt.id):
            db.rollback()  # 새 트랜잭션에서 최신 상태 확인 (MySQL REPEATABLE READ 대비)
            release_expired_holds(db)
            tt = db.scalars(select(TeeTime).options(joinedload(TeeTime.course), joinedload(TeeTime.part))
                            .where(TeeTime.id == req.tee_time_id)).first()
            if tt.status != TS.AVAILABLE:
                trace.emit("booking", "db", "상태 확인 거절: 이미 예약된 티타임", ref=tt_ref, status="reject")
                raise BookingError(409, "이미 예약된 티타임입니다.", "ALREADY_BOOKED")
            phone = phones.normalize(getattr(req, "phone", None))
            if tt.offer_phone and tt.offer_until and tt.offer_until > datetime.now() and tt.offer_phone != phone:
                trace.emit("booking", "db", "거절: 대기 1순위 고객에게 우선 예약권 제공 중", ref=tt_ref, status="reject")
                raise BookingError(409, f"대기 고객에게 우선 예약 기회를 드리는 중입니다 ({tt.offer_until:%H:%M}까지). "
                                        "그 뒤에 다시 확인하세요.", "WAITLIST_OFFERED")
            hold_until = datetime.now() + timedelta(minutes=settings.HOLD_MINUTES)
            # ③ DB 2차 방어: 조건부 UPDATE (버전 비교)
            result = db.execute(
                update(TeeTime)
                .where(TeeTime.id == tt.id, TeeTime.status == TS.AVAILABLE, TeeTime.version == tt.version)
                .values(status=TS.LOCKED, version=TeeTime.version + 1, hold_expires_at=hold_until,
                        offer_phone=None, offer_until=None)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                db.rollback()
                trace.emit("booking", "db", "조건부 UPDATE 거절 (버전 충돌)", ref=tt_ref, status="reject")
                raise BookingError(409, "동시에 다른 예약이 먼저 처리되었습니다. (DB 조건부 업데이트)", "DB_CONFLICT")
            r = Reservation(tee_time_id=tt.id, customer_name=req.customer_name.strip(), phone=phone,
                            players=req.players, status=RS.LOCKED, hold_expires_at=hold_until, hold_token=token,
                            **fees_for(tt.price_per_player, req.players))
            r.members = build_members(r.customer_name, getattr(req, "companions", None) or [], req.players, phone)
            db.add(r)
            db.flush()
            from . import waitlist
            waitlist.mark_booked(db, tt.id, phone, r.id)   # 대기에서 온 예약이면 대기 완료
            db.commit()
            new_id, play_date = r.id, tt.play_date
            trace.emit("booking", "db", f"예약 #{new_id} 저장, 티타임 AVAILABLE → LOCKED (조건부 UPDATE)",
                       ref=f"예약 #{new_id}", t=t)
    except Exception:
        lock.release(hold_key(req.tee_time_id), token)
        raise

    invalidate_tee_times(play_date)
    # ④ 비동기 확정 요청
    try:
        t = trace.Timer()
        message_id = get_queue().publish("booking.requested", {
            "reservation_id": new_id, "tee_time_id": req.tee_time_id,
            "requested_at": datetime.now().isoformat(timespec="milliseconds")})
        trace.emit("booking", "queue", "확정 요청 메시지 발행 → API는 202로 바로 응답", ref=f"예약 #{new_id}", t=t)
    except Exception as exc:
        log.exception("큐 발행 실패")
        cancel_reservation(db, new_id, None, by_admin=True, reason="QUEUE_ERROR", publish=False)
        raise BookingError(503, f"예약 대기열 전송에 실패해 예약을 취소했습니다: {exc}", "QUEUE_ERROR")
    db.expire_all()
    data = reservation_dict(_get_reservation(db, new_id))
    data["pipeline"] = {"lock": settings.LOCK_BACKEND, "queue": settings.QUEUE_BACKEND, "message_id": message_id}
    return data


# ================================================================ 상태 전이 공통
def _transition(db: Session, reservation_id: int, new_res: str, new_tee: str, stamp_field: Optional[str],
                event: Optional[str], extra: Optional[dict] = None, precheck=None, apply=None) -> dict[str, Any]:
    """뮤텍스 → 최신 상태 재조회 → 상태 전이 → 커밋 → 캐시 무효화 → 알림 이벤트 발행."""
    r = _get_reservation(db, reservation_id)
    with tee_time_mutex(r.tee_time_id):
        db.rollback()
        r = _get_reservation(db, reservation_id)
        if precheck:
            precheck(r)
        was_locked = r.status == RS.LOCKED
        _move_reservation(r, new_res)
        _move_tee_time(r.tee_time, new_tee)
        if stamp_field:
            setattr(r, stamp_field, datetime.now())
        for k, v in (extra or {}).items():
            setattr(r, k, v)
        r.hold_expires_at = None
        if apply:
            apply(db, r)  # 같은 트랜잭션에서 배정·전표 발행
        db.commit()
        if was_locked:
            _release_hold(r)
    invalidate_tee_times(r.tee_time.play_date)
    fresh = _get_reservation(db, reservation_id)
    data = reservation_dict(fresh)
    if new_res in (RS.NO_SHOW, RS.CANCELLED):
        data["penalty"] = sum(c.amount for c in fresh.charges if c.category == CC.PENALTY and not c.voided)
    if new_res in (RS.CHECKED_IN, RS.COMPLETED, RS.NO_SHOW):
        bill = settlement_of(fresh)
        data["settlement"] = {"total": bill["total"], "paid": bill["paid"], "balance": bill["balance"]}
    if event:
        get_queue().publish(event, data)  # 알림은 소비자(로컬 워커 / booking_worker Lambda)가 발송
        trace.emit("booking", "queue", f"'{SUBJECTS.get(event, ('', event))[1]}' 알림 메시지 발행", ref=f"예약 #{reservation_id}")
    return data


def confirm_reservation(db: Session, reservation_id: int, phone: str) -> dict[str, Any]:
    """수동 확정 (워커 장애 시 대체 경로): LOCKED → CONFIRMED."""
    def check(r: Reservation):
        _check_owner(r, phone)
        if r.status == RS.CANCELLED and r.cancel_reason == "HOLD_EXPIRED":
            raise BookingError(409, f"확정 가능 시간({settings.HOLD_MINUTES}분)이 지나 자동 취소되었습니다.",
                               "HOLD_EXPIRED")
    release_expired_holds(db)
    return _transition(db, reservation_id, RS.CONFIRMED, TS.CONFIRMED, "confirmed_at",
                       "reservation.confirmed", precheck=check)


def cancel_reservation(db: Session, reservation_id: int, phone: Optional[str], by_admin: bool = False,
                       reason: Optional[str] = None, publish: bool = True, waive: bool = False) -> dict[str, Any]:
    """예약 취소. 확정 예약을 무료 취소 기한(주중 3일·주말 4일 전) 뒤에 취소하면 위약금 전표가 남습니다.
    waive=True(지배인: 우천·골프장 사정 등)면 위약금 없이 취소."""
    pen: dict[str, Any] = {}

    def check(r: Reservation):
        if not by_admin:
            _check_owner(r, phone or "")
            if _starts_at(r.tee_time) <= datetime.now():
                raise BookingError(400, "이미 시작된 티타임은 취소할 수 없습니다.", "STARTED")
        pen.update(cancel_penalty(r))
        if waive and pen["amount"]:
            pen.update(amount=0, label=pen["label"] + " (위약금 면제)")

    base = reason or ("ADMIN" if by_admin else "CUSTOMER")
    return _transition(db, reservation_id, RS.CANCELLED, TS.AVAILABLE, "cancelled_at",
                       "reservation.cancelled" if publish else None,
                       extra={"cancel_reason": base + ("_WAIVED" if waive else "")}, precheck=check,
                       apply=lambda _db, r: _post_cancel_penalty(r, pen))


def check_in(db: Session, reservation_id: int, member_ids: Optional[list[int]] = None) -> dict[str, Any]:
    """팀 내장. member_ids를 주면 그 팀원만 도착 처리(락커 배정), 나머지는 도착할 때 개별 처리."""
    def check(r: Reservation):
        if not settings.DEMO_MODE and r.tee_time.play_date != date.today():
            raise BookingError(400, "체크인은 라운드 당일에만 가능합니다.", "NOT_TODAY")
    return _transition(db, reservation_id, RS.CHECKED_IN, TS.CHECKED_IN, "checked_in_at",
                       "reservation.checked_in", precheck=check,
                       apply=lambda _db, r: _assign_check_in(_db, r, member_ids))


def complete_round(db: Session, reservation_id: int) -> dict[str, Any]:
    """라운드 종료(퇴장): 팀 잔액이 0이어야 합니다 (프런트 정산 완료 후)."""
    def check(r: Reservation):
        bill = settlement_of(r)
        if bill["balance"] > 0:
            raise BookingError(409, f"미정산 잔액 {bill['balance']:,}원이 있어 퇴장(라운드 완료) 처리할 수 없습니다. "
                                    "정산을 먼저 완료하세요.", "UNSETTLED")
    return _transition(db, reservation_id, RS.COMPLETED, TS.COMPLETED, "completed_at", "reservation.completed",
                       precheck=check)


def mark_no_show(db: Session, reservation_id: int, auto: bool = False) -> dict[str, Any]:
    def check(r: Reservation):
        if not auto and not settings.DEMO_MODE and _starts_at(r.tee_time) > datetime.now():
            raise BookingError(400, "티오프 시각 전에는 노쇼 처리할 수 없습니다.", "TOO_EARLY")
    return _transition(db, reservation_id, RS.NO_SHOW, TS.NO_SHOW, "no_show_at", "reservation.no_show",
                       precheck=check, apply=lambda _db, r: _post_penalty(r))


# ================================================================ 워커: 예약 확정 (booking_worker)
def process_booking_requested(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """SQS 메시지 1건 처리. 멱등: 이미 확정/취소된 예약이면 건너뜀. 예외를 던지면 SQS가 재시도 → DLQ."""
    rid = int(payload["reservation_id"])
    r = _get_reservation(db, rid)
    if settings.ALLOW_FAILURE_INJECTION and "DLQ-TEST" in r.customer_name.upper():
        get_metrics().put("BookingFailed")
        raise RuntimeError(f"[장애 주입] 예약 #{rid} 처리 실패 (재시도 후 DLQ로 이동)")
    if r.status != RS.LOCKED:
        _release_hold(r)
        return {"reservation_id": rid, "skipped": True, "status": r.status}
    t = trace.Timer()
    data = _transition(db, rid, RS.CONFIRMED, TS.CONFIRMED, "confirmed_at", None)
    latency = None
    try:
        latency = (datetime.now() - datetime.fromisoformat(payload["requested_at"])).total_seconds() * 1000
    except (KeyError, ValueError):
        pass
    trace.emit("booking", "db", "예약 확정 LOCKED → CONFIRMED" + (f" (예약 요청부터 {latency / 1000:.1f}초)" if latency and latency >= 1000
                                                           else f" (예약 요청부터 {latency:.0f}ms)" if latency is not None else ""),
               ref=f"예약 #{rid}", t=t)
    trace.emit("booking", "lock", "선점 잠금 해제 (확정 완료)", ref=f"예약 #{rid}")
    notify(db, "reservation.confirmed", data)
    m = get_metrics()
    m.put("BookingConfirmed")
    if latency is not None:
        m.put("BookingConfirmLatency", latency, "Milliseconds")
    return data


# ================================================================ 알림 (SNS)
SUBJECTS = {
    "reservation.confirmed": (f"[{settings.CLUB_NAME_EN}] Booking Confirmed", "예약 확정"),
    "reservation.cancelled": (f"[{settings.CLUB_NAME_EN}] Booking Cancelled", "예약 취소"),
    "reservation.checked_in": (f"[{settings.CLUB_NAME_EN}] Checked In", "내장 체크인"),
    "reservation.completed": (f"[{settings.CLUB_NAME_EN}] Round Completed", "라운드 완료"),
    "reservation.no_show": (f"[{settings.CLUB_NAME_EN}] No-Show Notice", "노쇼 처리"),
    "reservation.no_show_cancelled": (f"[{settings.CLUB_NAME_EN}] No-Show Cancelled", "노쇼 취소"),
    "waitlist.offered": (f"[{settings.CLUB_NAME_EN}] Waitlist Tee Time Available", "대기 자리 남"),
    "reservation.reminder": (f"[{settings.CLUB_NAME_EN}] Tee Time Reminder", "전날 리마인드"),
    "scorecard.parsed": (f"[{settings.CLUB_NAME_EN}] Scorecard Result", "스코어카드 분석"),
}


def _slot(p: dict) -> str:
    return f"{settings.CLUB_NAME} {p['play_date']} {p['part_name']} {p['tee_off']} {p.get('route') or p['course_name']} 코스"


def _message(event: str, p: dict[str, Any]) -> str:
    if event == "reservation.confirmed":
        return (f"{p['customer_name']}님, {_slot(p)} {p['players']}명 예약(#{p['id']})이 확정되었습니다.\n"
                f"예상 결제액 {p['total_price']:,}원 (그린피 {p['green_fee']:,} + 카트비 {p['cart_fee']:,} "
                f"+ 캐디피 {p['caddie_fee']:,})")
    if event == "reservation.cancelled":
        fee = p.get("penalty") or 0
        return (f"{_slot(p)} 예약(#{p['id']})이 취소되었습니다. (사유: {p['cancel_reason']})"
                + (f" 취소 기한이 지나 위약금 {fee:,}원이 부과됩니다." if fee else ""))
    if event == "reservation.checked_in":
        return f"{_slot(p)} 내장 체크인되었습니다. 즐거운 라운드 되세요."
    if event == "reservation.completed":
        paid = (p.get("settlement") or {}).get("paid")
        return (f"{_slot(p)} 라운드가 완료되었습니다." + (f" 정산 금액 {paid:,}원." if paid else "")
                + " 스코어카드 사진을 올리면 자동으로 점수가 기록됩니다.")
    if event == "reservation.no_show":
        return f"{_slot(p)} 예약(#{p['id']})이 노쇼 처리되어 위약금 {p.get('penalty', 0):,}원이 부과됩니다."
    if event == "waitlist.offered":
        return (f"{p['customer_name']}님, 대기하신 {_slot(p)} 자리가 났습니다. {p['offer_until'][11:16]}까지 "
                f"예약 화면 '내 예약 > 대기'에서 먼저 예약하실 수 있습니다. 시간이 지나면 다음 대기자에게 넘어갑니다.")
    if event == "reservation.no_show_cancelled":
        return f"{_slot(p)} 예약(#{p['id']})의 노쇼 처리가 취소되어 위약금이 부과되지 않습니다."
    if event == "reservation.reminder":
        return f"{p['customer_name']}님, 내일 {_slot(p)} 라운드가 예정되어 있습니다. 티오프 40분 전까지 도착해 주세요."
    if event == "scorecard.parsed":
        score = p.get("total_score")
        return (f"스코어카드(#{p['id']}) 분석 결과: " + (f"총 {score}타" if score is not None else "점수 인식 실패")
                + f" · 상태 {p.get('ocr_status')}")
    return json.dumps(p, ensure_ascii=False, default=str)


def notify(db: Session, event: str, payload: dict[str, Any]) -> dict[str, Any]:
    """고객 알림(문자 형식). 기록 먼저 저장 → SNS 발행(알림 ID 첨부) → notify_worker Lambda가 받아 '전달됨' 표시.
    로컬 어댑터는 발행 즉시 전달된 것으로 기록합니다."""
    subject, _label = SUBJECTS.get(event, (f"[{settings.CLUB_NAME_EN}] Notice", event))
    to = phones.mask(payload.get("phone"))
    message = _message(event, payload)
    notifier = get_notifier()
    n = Notification(channel=notifier.channel, source=SOURCE, event=event, recipient=to[:120],
                     subject=subject[:120], message=message)
    db.add(n)
    db.commit()
    t = trace.Timer()
    result = notifier.send(to, subject, message, notification_id=n.id)
    flow = "score" if event.startswith("scorecard") else ("ops" if event == "reservation.reminder" else "booking")
    pid = payload.get("id")
    ref = (f"스코어카드 #{pid}" if event.startswith("scorecard") else f"예약 #{pid}") if pid else f"알림 #{n.id}"
    trace.emit(flow, "notifier", f"'{_label}' 문자 발행 (알림 #{n.id}) → {to}", ref=ref, t=t)
    n.provider_message_id = result.get("message_id")
    if notifier.channel == "local-log":
        n.delivered_at, n.delivered_by = datetime.now(), "local"
    db.commit()
    get_metrics().put("NotificationSent")
    return {**result, "notification_id": n.id}


def mark_notification_delivered(db: Session, notification_id: int, provider_message_id: Optional[str],
                                by: str = "notify_worker") -> dict[str, Any]:
    """SNS → notify_worker: 고객 알림이 구독자(Lambda)에 도착했음을 기록. 멱등 (이미 표시됐으면 그대로)."""
    n = db.get(Notification, notification_id)
    if n is None:
        raise LookupError(f"알림 #{notification_id} 없음 (발행 직후라면 재시도)")
    if n.delivered_at is None:
        n.delivered_at, n.delivered_by = datetime.now(), by
        n.provider_message_id = n.provider_message_id or provider_message_id
        db.commit()
        get_metrics().put("NotificationDelivered")
        flow = "score" if n.event.startswith("scorecard") else ("ops" if n.event == "reservation.reminder" else "booking")
        lag = (n.delivered_at - n.created_at).total_seconds()
        if n.event != "reservation.reminder":   # 리마인드는 배치가 한 줄로 요약
            m = re.search(r"(예약|스코어카드)\(#(\d+)\)", n.message or "")
            trace.emit(flow, "worker.notify", f"알림 #{n.id} 수신 → '전달됨' 기록 (발행 후 {lag:.1f}초)",
                       ref=f"{m.group(1)} #{m.group(2)}" if m else f"알림 #{n.id}")
    return {"notification_id": n.id, "event": n.event, "to": n.recipient, "delivered_at": _iso(n.delivered_at)}


def record_alarm(db: Session, subject: str, message: str, provider_message_id: Optional[str],
                 by: str = "notify_worker") -> dict[str, Any]:
    """SNS golf-alerts(CloudWatch 알람) → notify_worker: 운영 알람을 알림 기록에 남김 (메일 대신 화면으로 확인)."""
    try:
        body = json.loads(message)
        name, state = body.get("AlarmName", subject), body.get("NewStateValue", "?")
        text = f"[{state}] {name}: {body.get('NewStateReason', '')}"[:1000]
    except (TypeError, ValueError):
        name, state, text = subject or "alarm", "INFO", message
    n = Notification(channel="sns", source="cloudwatch", event=f"alarm.{str(state).lower()}", recipient="운영팀",
                     subject=(name or "alarm")[:120], message=text, provider_message_id=provider_message_id,
                     delivered_at=datetime.now(), delivered_by=by)
    db.add(n)
    db.commit()
    trace.emit("ops", "alarm", f"CloudWatch 경보 {state}: {name}", ref=f"알림 #{n.id}",
               status="error" if str(state).upper() == "ALARM" else "ok", service="CloudWatch 경보")
    trace.emit("ops", "worker.notify", "SNS(golf-alerts)로 수신 → 운영 알람 기록", ref=f"알림 #{n.id}")
    return {"notification_id": n.id, "event": n.event, "subject": n.subject}


def list_notifications(db: Session, limit: int = 30) -> list[dict[str, Any]]:
    rows = db.scalars(select(Notification).order_by(Notification.id.desc()).limit(limit)).all()
    return [{"id": n.id, "channel": n.channel, "source": n.source, "event": n.event, "to": n.recipient,
             "subject": n.subject, "message": n.message, "provider_message_id": n.provider_message_id,
             "sent_at": _iso(n.created_at), "delivered_at": _iso(n.delivered_at), "delivered_by": n.delivered_by}
            for n in rows]


# ================================================================ 이벤트 디스패처 (로컬 워커 / booking_worker 공용)
def consume_message(session_factory, topic: str, payload: dict[str, Any],
                    receive_count: Optional[int] = None) -> dict[str, Any]:
    """큐 메시지 1건 처리 (로컬 워커 / booking_worker Lambda 공용) + 클라우드 흐름 기록.
    예외는 그대로 던져 큐(SQS)가 재시도하고, 3번째 실패면 DLQ로 옮겨집니다."""
    from .adapters.message_queue import MAX_RECEIVE_COUNT
    rid = payload.get("reservation_id") or payload.get("id")
    ref = f"예약 #{rid}" if rid and topic != "scorecard.uploaded" else None
    with trace.collect():
        if topic != "scorecard.uploaded":   # 스코어카드는 OCR 워커가 직접 기록
            tries = f" ({receive_count}번째 시도)" if receive_count and receive_count > 1 else ""
            trace.emit("booking", "worker.booking", f"{trace.label('queue')} 메시지 수신: {topic}{tries}", ref=ref)
        try:
            with session_factory() as db:
                return handle_event(db, topic, payload)
        except Exception as exc:
            final = receive_count is not None and receive_count >= MAX_RECEIVE_COUNT
            trace.emit("booking", "worker.booking",
                       f"처리 실패 ({receive_count or '?'}/{MAX_RECEIVE_COUNT}): {str(exc)[:120]} → "
                       + ("DLQ로 이동" if final else "메시지가 큐에 남아 다시 전달됨"), ref=ref, status="error")
            if final:
                trace.emit("booking", "queue", f"{MAX_RECEIVE_COUNT}번 실패 → DLQ로 격리 (티타임은 {settings.HOLD_MINUTES}분 뒤 자동 반환)",
                           ref=ref, status="error", service=f"{trace.label('queue')} DLQ")
            raise


def handle_event(db: Session, topic: str, payload: dict[str, Any]) -> dict[str, Any]:
    if topic == "booking.requested":
        return process_booking_requested(db, payload)
    if topic in SUBJECTS:
        notify(db, topic, payload)
        if topic == "reservation.cancelled" and payload.get("tee_time_id"):
            from . import waitlist
            offered = waitlist.offer_next(db, payload["tee_time_id"], publish=False)   # 빈 티 → 대기 1순위
            return {"notified": topic, "waitlist_offered": bool(offered)}
        return {"notified": topic}
    if topic == "scorecard.uploaded":  # 로컬에서 S3 이벤트를 흉내 낸 메시지
        return process_scorecard_object(db, payload["key"])
    log.warning("알 수 없는 토픽: %s", topic)
    return {"ignored": topic}


# ================================================================ 관리자: 티타임 오픈
@dataclass
class OpenSpec:
    play_date: date
    course_id: Optional[int] = None
    parts: list[int] = field(default_factory=lambda: [1, 2, 3])


def open_tee_times(db: Session, req: Any) -> dict[str, Any]:
    if req.play_date < date.today():
        raise BookingError(400, "지난 날짜에는 티타임을 열 수 없습니다.", "PAST")
    if req.course_id:
        course = db.get(Course, req.course_id)
        if course is None:
            raise BookingError(404, "코스를 찾을 수 없습니다.", "NOT_FOUND")
        courses = [course]
    else:
        courses = list(db.scalars(select(Course).order_by(Course.sort_order)).all())
    parts = db.scalars(select(RoundPart).where(RoundPart.part_no.in_(req.parts)).order_by(RoundPart.part_no)).all()
    if not parts:
        raise BookingError(400, "오픈할 부(1~3부)를 선택하세요.", "PARTS")
    rules = db.scalars(select(GreenFeeRule)).all()

    created, skipped = 0, 0
    detail = []
    for course in courses:
        existing = set(db.scalars(select(TeeTime.tee_off).where(
            TeeTime.course_id == course.id, TeeTime.play_date == req.play_date)).all())
        for part in parts:
            slots = tee_off_slots(part.first_tee, part.last_tee, settings.TEE_INTERVAL_MINUTES)
            made = 0
            for slot in slots:
                if slot in existing:
                    skipped += 1
                    continue
                rule = resolve_green_fee(rules, req.play_date, part.part_no, slot)
                db.add(TeeTime(course_id=course.id, play_date=req.play_date, part_no=part.part_no, tee_off=slot,
                               max_players=settings.TEAM_SIZE, fee_label=rule.label,
                               price_per_player=rule.price_per_player + course.green_fee_adjust,
                               status=TS.AVAILABLE))
                made += 1
            created += made
            detail.append({"course": route_label(course), "part": part.name, "created": made,
                           "first": slots[0] if slots else None, "last": slots[-1] if slots else None})
    db.commit()
    invalidate_tee_times(req.play_date)
    return {"play_date": req.play_date.isoformat(), "day_type": day_type_of(req.play_date),
            "interval_minutes": settings.TEE_INTERVAL_MINUTES, "created": created,
            "skipped_existing": skipped, "detail": detail}


# ================================================================ 배치 (batch_worker / 관리자 수동 실행)
def batch_open_tee_times(db: Session, days_ahead: Optional[int] = None) -> dict[str, Any]:
    days = days_ahead or settings.OPEN_DAYS_AHEAD
    total, opened = 0, []
    for off in range(1, days + 1):
        d = date.today() + timedelta(days=off)
        res = open_tee_times(db, OpenSpec(play_date=d))
        if res["created"]:
            opened.append(d.isoformat())
        total += res["created"]
    get_metrics().put("BatchTeeTimesOpened", total)
    return {"task": "open_tee_times", "days_ahead": days, "created": total, "opened_dates": opened}


def batch_remind_tomorrow(db: Session) -> dict[str, Any]:
    tomorrow = date.today() + timedelta(days=1)
    rows = db.scalars(
        select(Reservation).join(Reservation.tee_time)
        .options(joinedload(Reservation.tee_time).joinedload(TeeTime.course),
                 joinedload(Reservation.tee_time).joinedload(TeeTime.part))
        .where(TeeTime.play_date == tomorrow, Reservation.status == RS.CONFIRMED, Reservation.reminded_at.is_(None))
    ).unique().all()
    for r in rows:
        notify(db, "reservation.reminder", reservation_dict(r))
        r.reminded_at = datetime.now()
        db.commit()
    get_metrics().put("BatchRemindersSent", len(rows))
    return {"task": "remind_tomorrow", "play_date": tomorrow.isoformat(), "sent": len(rows)}


def batch_auto_no_show(db: Session) -> dict[str, Any]:
    """티오프 + NO_SHOW_GRACE_MINUTES가 지나도 체크인하지 않은 확정 예약 → NO_SHOW.
    지배인이 노쇼 취소한 예약(취소된 위약금 전표가 있음)은 다시 노쇼 처리하지 않습니다."""
    now = datetime.now()
    candidates = db.scalars(
        select(Reservation).join(Reservation.tee_time)
        .options(joinedload(Reservation.tee_time), selectinload(Reservation.charges))
        .where(Reservation.status == RS.CONFIRMED, TeeTime.play_date <= now.date())
    ).unique().all()
    grace = timedelta(minutes=settings.NO_SHOW_GRACE_MINUTES)
    targets = [r.id for r in candidates if _starts_at(r.tee_time) + grace <= now
               and not any(c.category == CC.PENALTY for c in r.charges)]
    done = []
    for rid in targets:
        try:
            mark_no_show(db, rid, auto=True)
            done.append(rid)
        except BookingError as exc:
            log.warning("자동 노쇼 건너뜀 #%s: %s", rid, exc.message)
    get_metrics().put("BatchAutoNoShow", len(done))
    return {"task": "auto_no_show", "grace_minutes": settings.NO_SHOW_GRACE_MINUTES, "no_show": len(done),
            "reservation_ids": done[:50]}


def batch_release_holds(db: Session) -> dict[str, Any]:
    from . import waitlist
    released = release_expired_holds(db)        # 만료 선점 반환 + 대기 우선권 만료 처리까지 함께
    return {"task": "release_holds", "released": released, "waitlist_expired": waitlist.expire_offers(db)}


BATCH_TASKS = {
    "open_tee_times": batch_open_tee_times,
    "remind_tomorrow": batch_remind_tomorrow,
    "auto_no_show": batch_auto_no_show,
    "release_holds": batch_release_holds,
}


def _batch_summary(result: dict[str, Any]) -> str:
    names = {"created": "새 티타임", "sent": "리마인드 문자", "no_show": "자동 노쇼", "released": "만료 선점 반환",
             "waitlist_expired": "대기 우선권 만료"}
    return ", ".join(f"{names[k]} {v}건" for k, v in result.items() if k in names) or "완료"


def run_batch(db: Session, task: str, **kwargs) -> dict[str, Any]:
    if task != "all" and task not in BATCH_TASKS:
        raise BookingError(400, f"알 수 없는 배치 작업: {task} (가능: {', '.join(BATCH_TASKS)}, all)", "TASK")
    trace.emit("ops", "scheduler", f"배치 '{task}' 호출" + (" (EventBridge 일정 또는 수동 테스트)" if trace.in_lambda()
                                                            else " (운영시스템 수동 실행)"),
               service="EventBridge Scheduler" if trace.in_lambda() else "수동 실행", force=True)
    tasks = BATCH_TASKS.items() if task == "all" else [(task, BATCH_TASKS[task])]
    results = []
    for name, fn in tasks:
        t = trace.Timer()
        with trace.quiet():   # 리마인드 문자 수십 건 등은 요약 한 줄로
            r = fn(db, **(kwargs if name == task else {}))
        trace.emit("ops", "worker.batch", f"{name}: {_batch_summary(r)}", t=t, force=True,
                   service=None if trace.in_lambda() else "배치 (API 서버에서 같은 함수)")
        if r.get("sent"):
            trace.emit("ops", "notifier", f"'전날 리마인드' 문자 {r['sent']}건 발행", force=True)
        results.append(r)
    return {"task": "all", "results": results} if task == "all" else results[0]


# ================================================================ 관리자: 통계
def _bucket() -> dict[str, Any]:
    return {"slots": 0, "locked": 0, "confirmed": 0, "checked_in": 0, "completed": 0, "no_show": 0,
            "cancelled": 0, "players": 0, "realized_revenue": 0, "fnb_revenue": 0, "other_revenue": 0,
            "expected_revenue": 0, "no_show_penalty": 0}


def sales_stats(db: Session, date_from: date, date_to: date) -> dict[str, Any]:
    """매출 = 내장·완료·노쇼 팀(+기한 지난 취소의 위약금)의 매출 전표 합계(그린피·카트비 / 식음료 / 프로숍·대여 / 위약금).
    확정(CONFIRMED) 예약은 그린피+카트비를 예상 매출로 집계. 캐디피는 캐디 직접 수령이라 제외."""
    if date_from > date_to:
        raise BookingError(400, "시작일이 종료일보다 늦습니다.", "RANGE")
    rate = settings.NO_SHOW_PENALTY_RATE
    rows = db.execute(
        select(Course.code, TeeTime.part_no, TeeTime.play_date, Reservation.status,
               func.count(Reservation.id),
               func.coalesce(func.sum(Reservation.green_fee), 0),
               func.coalesce(func.sum(Reservation.cart_fee), 0),
               func.coalesce(func.sum(Reservation.players), 0))
        .select_from(Reservation).join(TeeTime, Reservation.tee_time_id == TeeTime.id)
        .join(Course, TeeTime.course_id == Course.id)
        .where(TeeTime.play_date.between(date_from, date_to))
        .group_by(Course.code, TeeTime.part_no, TeeTime.play_date, Reservation.status)
    ).all()
    slot_rows = db.execute(
        select(Course.code, TeeTime.part_no, TeeTime.play_date, func.count(TeeTime.id))
        .join(Course, TeeTime.course_id == Course.id)
        .where(TeeTime.play_date.between(date_from, date_to))
        .group_by(Course.code, TeeTime.part_no, TeeTime.play_date)
    ).all()
    charge_rows = db.execute(
        select(Course.code, TeeTime.part_no, TeeTime.play_date, Charge.category,
               func.coalesce(func.sum(Charge.amount), 0))
        .select_from(Charge).join(Reservation, Charge.reservation_id == Reservation.id)
        .join(TeeTime, Reservation.tee_time_id == TeeTime.id).join(Course, TeeTime.course_id == Course.id)
        .where(TeeTime.play_date.between(date_from, date_to), Charge.voided.is_(False),
               Reservation.status.in_([RS.CHECKED_IN, RS.COMPLETED, RS.NO_SHOW, RS.CANCELLED]))
        .group_by(Course.code, TeeTime.part_no, TeeTime.play_date, Charge.category)
    ).all()
    part_names = {p.part_no: p.name for p in db.scalars(select(RoundPart)).all()}
    courses = db.scalars(select(Course).order_by(Course.sort_order)).all()
    order = {c.code: c.sort_order for c in courses}
    routes = {c.code: route_label(c) for c in courses}

    by_course: dict[str, dict] = {}
    by_part: dict[int, dict] = {}
    by_date: dict[str, dict] = {}
    totals = _bucket()

    def buckets(code: str, part_no: int, d: date):
        return (by_course.setdefault(code, _bucket()), by_part.setdefault(part_no, _bucket()),
                by_date.setdefault(d.isoformat(), _bucket()), totals)

    for code, part_no, d, cnt in slot_rows:
        for b in buckets(code, part_no, d):
            b["slots"] += cnt
    for code, part_no, d, status, cnt, green, cart, players in rows:
        green, cart, players = int(green), int(cart), int(players)
        for b in buckets(code, part_no, d):
            if status == RS.LOCKED:
                b["locked"] += cnt
            elif status == RS.CONFIRMED:
                b["confirmed"] += cnt
                b["players"] += players
                b["expected_revenue"] += green + cart
            elif status in (RS.CHECKED_IN, RS.COMPLETED):
                b["checked_in" if status == RS.CHECKED_IN else "completed"] += cnt
                b["players"] += players
            elif status == RS.NO_SHOW:
                b["no_show"] += cnt
            elif status == RS.CANCELLED:
                b["cancelled"] += cnt
    for code, part_no, d, category, amount in charge_rows:
        for b in buckets(code, part_no, d):
            b[stl.REVENUE_GROUPS.get(category, "other_revenue")] += int(amount)

    def finish(b: dict[str, Any]) -> dict[str, Any]:
        b["revenue"] = b["realized_revenue"] + b["fnb_revenue"] + b["other_revenue"] + b["no_show_penalty"]
        sold = b["confirmed"] + b["checked_in"] + b["completed"] + b["no_show"]
        b["sold_teams"] = sold
        b["occupancy_rate"] = round(sold / b["slots"] * 100, 1) if b["slots"] else 0.0
        b["no_show_rate"] = round(b["no_show"] / sold * 100, 1) if sold else 0.0
        return b

    return {
        "date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "no_show_penalty_rate": rate,
        "totals": finish(totals),
        "by_course": [{"course_code": k, "route": routes.get(k, k), **finish(v)}
                      for k, v in sorted(by_course.items(), key=lambda x: order.get(x[0], 99))],
        "by_part": [{"part_no": k, "part_name": part_names.get(k, f"{k}부"), **finish(v)}
                    for k, v in sorted(by_part.items())],
        "by_date": [{"play_date": k, **finish(v)} for k, v in sorted(by_date.items())],
    }


# ================================================================ 스코어카드 (S3 → Lambda → Rekognition)
def _validate_upload(content_type: str, size: Optional[int]) -> str:
    ext = settings.ALLOWED_IMAGE_TYPES.get(content_type)
    if ext is None:
        raise BookingError(400, "JPG 또는 PNG 이미지만 업로드할 수 있습니다.", "FILE_TYPE")
    if size is not None and size <= 0:
        raise BookingError(400, "빈 파일입니다.", "EMPTY")
    if size is not None and size > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise BookingError(413, f"파일 크기는 {settings.MAX_UPLOAD_MB}MB 이하여야 합니다.", "TOO_LARGE")
    return ext


def create_scorecard_upload(db: Session, phone: str, reservation_id: Optional[int], filename: str,
                            content_type: str, size: Optional[int]) -> dict[str, Any]:
    """① Presigned POST 발급 + UPLOADING 레코드 생성. 브라우저는 S3에 직접 올리고, S3 이벤트가 OCR을 시작."""
    ext = _validate_upload(content_type, size)
    if reservation_id:
        _check_owner(_get_reservation(db, reservation_id), phone)
    key = f"scorecards/{date.today():%Y%m%d}-{uuid.uuid4().hex}{ext}"
    s = Scorecard(reservation_id=reservation_id, phone=phones.normalize(phone), storage_key=key, original_name=filename[:255],
                  content_type=content_type, size_bytes=size or 0, ocr_status=SS.UPLOADING)
    db.add(s)
    db.commit()
    upload = get_storage().presign_upload(key, content_type, settings.MAX_UPLOAD_MB * 1024 * 1024,
                                          settings.PRESIGN_EXPIRES)
    trace.emit("score", "storage", f"업로드 URL 발급 (Presigned POST, {settings.MAX_UPLOAD_MB}MB·이미지만) → 브라우저가 직접 업로드",
               ref=f"스코어카드 #{s.id}")
    return {"scorecard": scorecard_dict(s), "upload": upload}


def local_upload_received(db: Session, key: str, content_type: str, data: bytes) -> dict[str, Any]:
    """로컬 전용: S3 업로드 + 'ObjectCreated' 이벤트를 흉내 냄."""
    _validate_upload(content_type, len(data))
    if not key.startswith("scorecards/"):
        raise BookingError(400, "잘못된 업로드 키입니다.", "KEY")
    get_storage().save(key, data, content_type)
    trace.emit("score", "storage", f"객체 생성 {key.rsplit('/', 1)[-1]} ({len(data) // 1024}KB) → 생성 이벤트")
    get_queue().publish("scorecard.uploaded", {"bucket": "local", "key": key})
    return {"key": key, "size": len(data)}


def process_scorecard_object(db: Session, key: str, size: Optional[int] = None) -> dict[str, Any]:
    """② S3 ObjectCreated 처리 (score_ocr_worker): 이미지 읽기 → OCR → RDS 기록 → SNS 알림."""
    metrics = get_metrics()
    s = db.scalars(select(Scorecard).where(Scorecard.storage_key == key)).first()
    if s is None:  # S3 콘솔에서 직접 올린 경우 등 → 레코드를 새로 만듦
        ctype = "image/png" if key.lower().endswith(".png") else "image/jpeg"
        s = Scorecard(phone=None, storage_key=key, original_name=key.rsplit("/", 1)[-1][:255],
                      content_type=ctype, size_bytes=size or 0, ocr_status=SS.PROCESSING)
        db.add(s)
    s.ocr_status = SS.PROCESSING
    db.commit()
    ref = f"스코어카드 #{s.id}"
    trace.emit("score", "worker.ocr", f"객체 생성 이벤트 수신: {key.rsplit('/', 1)[-1]}", ref=ref)
    try:
        data = get_storage().read(key)
        _validate_upload(s.content_type, len(data))
        t = trace.Timer()
        parsed = get_ocr().parse_scorecard(data, s.original_name)
        trace.emit("score", "ocr", ("글자 인식: " + (f"단어 {parsed['word_count']}개, " if parsed.get("word_count") else "") + f"홀 {len(parsed.get('holes') or [])}개 → "
                   f"{parsed.get('status')}" + (f", 총 {parsed.get('total_score')}타" if parsed.get('total_score') else "")),
                   ref=ref, t=t, status="ok" if parsed.get("status") in (SS.PARSED, SS.PARSED_DUMMY) else "reject")
        s.size_bytes = len(data)
        s.ocr_status = parsed.get("status", SS.FAILED)
        s.total_score = parsed.get("total_score")
        s.parsed_json = json.dumps(parsed, ensure_ascii=False)
        metrics.put("OcrParsed" if s.ocr_status != SS.FAILED else "OcrFailed")
        if s.total_score:
            metrics.put("OcrTotalScore", s.total_score, "None")
    except Exception as exc:
        log.exception("스코어카드 처리 실패: %s", key)
        s.ocr_status = SS.FAILED
        s.parsed_json = json.dumps({"error": str(exc)}, ensure_ascii=False)
        metrics.put("OcrFailed")
        trace.emit("score", "ocr", f"처리 실패: {exc}", ref=ref, status="error")
    s.processed_at = datetime.now()
    db.commit()
    trace.emit("score", "db", f"점수 저장 ({s.ocr_status}" + (f", {s.total_score}타)" if s.total_score else ")"), ref=ref)
    result = scorecard_dict(s)
    if s.phone:
        notify(db, "scorecard.parsed", result)
    return result


def upload_scorecard(db: Session, phone: str, reservation_id: Optional[int], filename: str,
                     content_type: str, data: bytes) -> dict[str, Any]:
    """서버 경유 업로드 (호환용): 저장 후 즉시 같은 OCR 처리 함수를 호출."""
    created = create_scorecard_upload(db, phone, reservation_id, filename, content_type, len(data))
    key = created["scorecard"]["storage_key"]
    get_storage().save(key, data, content_type)
    return process_scorecard_object(db, key, len(data))


def get_scorecard(db: Session, scorecard_id: int, phone: str) -> dict[str, Any]:
    s = db.get(Scorecard, scorecard_id)
    if s is None or not s.phone or phones.digits(s.phone) != phones.digits(phone):
        raise BookingError(404, "스코어카드를 찾을 수 없습니다.", "NOT_FOUND")
    return scorecard_dict(s)


def list_scorecards(db: Session, phone: str) -> list[dict[str, Any]]:
    rows = db.scalars(select(Scorecard).where(Scorecard.phone == (phones.normalize(phone) or "-"))
                      .order_by(Scorecard.id.desc()).limit(20)).all()
    return [scorecard_dict(s) for s in rows]


# ================================================================ 관리자: 파이프라인 상태
def system_status(db: Session) -> dict[str, Any]:
    info: dict[str, Any] = {"source": SOURCE, "backends": backends()}
    for name, fn in (("queue", lambda: get_queue().stats()), ("cache", lambda: get_cache().stats()),
                     ("metrics", lambda: get_metrics().snapshot())):
        try:
            info[name] = fn()
        except Exception as exc:
            info[name] = {"error": str(exc)}
    info["locked_reservations"] = db.scalar(select(func.count(Reservation.id)).where(Reservation.status == RS.LOCKED))
    info["scorecards_processing"] = db.scalar(select(func.count(Scorecard.id)).where(
        Scorecard.ocr_status.in_([SS.UPLOADING, SS.PROCESSING])))
    return info


# ================================================================ 로컬 큐 소비자 등록 (AWS에서는 Lambda가 담당)
_handlers_registered = False


def register_local_consumers(session_factory) -> None:
    global _handlers_registered
    if _handlers_registered or settings.QUEUE_BACKEND != "local":
        return
    _handlers_registered = True
    queue = get_queue()

    from .adapters.message_queue import CURRENT

    def make(topic: str):
        def handler(payload: dict[str, Any]) -> None:
            consume_message(session_factory, topic, payload, getattr(CURRENT, "receive_count", None))
        return handler

    for topic in ["booking.requested", "scorecard.uploaded", *SUBJECTS.keys()]:
        queue.subscribe(topic, make(topic))
