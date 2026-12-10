"""대기 예약 (예약이 찬 티타임에 줄 서기 → 취소가 나면 1순위에게 문자 + 일정 시간 우선 예약).

흐름 (AWS):
  고객/직원 취소 → API가 SQS에 reservation.cancelled 발행 → Lambda booking_worker가 받아
  ① 취소 문자(SNS) ② 이 모듈의 offer_next(): 대기 1순위를 OFFERED로 바꾸고 티타임에 우선권(offer_phone/offer_until)을
  기록 → SNS로 "자리가 났습니다" 문자 → notify_worker가 전달 기록.
  우선권 시간 안에 예약하지 않으면 expire_offers()(조회·배치 때 실행)가 다음 대기자에게 넘깁니다.

Lambda에서도 실행되므로 FastAPI에 의존하지 않습니다.
"""
import logging
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from . import cloudtrace as trace
from . import phone as phones
from .config import settings
from .models import (Reservation, ReservationStatus as RS, TeeTime, TeeTimeStatus as TS, Waitlist,
                     WaitlistStatus as WS)

log = logging.getLogger("golf.waitlist")
ACTIVE = (WS.WAITING, WS.OFFERED)
MIN_LEAD = timedelta(minutes=30)   # 티오프 30분 전까지만 우선권 제공 (그 뒤엔 현장·전화로)


def _err(status: int, message: str, code: str):
    from .services import BookingError
    return BookingError(status, message, code)


def offer_active(tt: TeeTime, now: Optional[datetime] = None) -> bool:
    return bool(tt.offer_phone and tt.offer_until and tt.offer_until > (now or datetime.now()))


def _tee(db: Session, tee_time_id: int) -> Optional[TeeTime]:
    return db.scalars(select(TeeTime).options(joinedload(TeeTime.course), joinedload(TeeTime.part))
                      .where(TeeTime.id == tee_time_id)).first()


def _position(db: Session, w: Waitlist) -> int:
    return db.scalar(select(func.count(Waitlist.id)).where(
        Waitlist.tee_time_id == w.tee_time_id, Waitlist.status.in_(ACTIVE), Waitlist.id <= w.id)) or 0


def entry_dict(db: Session, w: Waitlist) -> dict[str, Any]:
    from .services import route_label, _starts_at
    tt = w.tee_time
    now = datetime.now()
    return {"id": w.id, "tee_time_id": w.tee_time_id, "play_date": tt.play_date.isoformat(), "part_name": tt.part.name,
            "tee_off": tt.tee_off, "route": route_label(tt.course), "course_name": tt.course.name,
            "price_per_player": tt.price_per_player, "players": w.players, "status": w.status,
            "position": _position(db, w) if w.status in ACTIVE else None,
            "created_at": w.created_at.isoformat(timespec="seconds"),
            "offer_until": w.offer_until.isoformat(timespec="seconds") if w.offer_until else None,
            "can_book": w.status == WS.OFFERED and bool(w.offer_until and w.offer_until > now)
                        and _starts_at(tt) > now,
            "reservation_id": w.reservation_id}


# ---------------------------------------------------------------- 고객
def join(db: Session, phone: str, name: str, tee_time_id: int, players: int) -> dict[str, Any]:
    from .services import _starts_at
    phone = phones.normalize(phone)
    tt = _tee(db, tee_time_id)
    if tt is None:
        raise _err(404, "티타임을 찾을 수 없습니다.", "NOT_FOUND")
    if _starts_at(tt) - MIN_LEAD <= datetime.now():
        raise _err(400, "티오프 30분 전까지만 대기할 수 있습니다.", "PAST")
    if not settings.MIN_PLAYERS <= players <= tt.max_players:
        raise _err(400, f"1팀은 {settings.MIN_PLAYERS}~{tt.max_players}명입니다.", "PLAYERS")
    if tt.status == TS.AVAILABLE and not offer_active(tt):
        raise _err(409, "지금 바로 예약할 수 있는 티타임입니다. 대기 대신 예약하세요.", "BOOKABLE")
    mine = db.scalars(select(Waitlist).where(Waitlist.phone == phone, Waitlist.status.in_(ACTIVE))).all()
    if any(w.tee_time_id == tt.id for w in mine):
        raise _err(409, "이미 이 티타임에 대기 중입니다.", "DUPLICATE")
    if len(mine) >= settings.WAITLIST_PER_CUSTOMER:
        raise _err(409, f"대기는 한 사람당 {settings.WAITLIST_PER_CUSTOMER}건까지입니다.", "LIMIT_WAIT")
    own = db.scalar(select(func.count(Reservation.id)).where(
        Reservation.tee_time_id == tt.id, Reservation.phone == phone,
        Reservation.status.in_((RS.LOCKED, RS.CONFIRMED))))
    if own:
        raise _err(409, "이미 예약한 티타임입니다.", "DUPLICATE")
    queued = db.scalar(select(func.count(Waitlist.id)).where(Waitlist.tee_time_id == tt.id,
                                                             Waitlist.status.in_(ACTIVE))) or 0
    if queued >= settings.WAITLIST_PER_TEE:
        raise _err(409, f"이 티타임은 대기 {settings.WAITLIST_PER_TEE}팀이 이미 찼습니다.", "WAIT_FULL")
    w = Waitlist(tee_time_id=tt.id, phone=phone, customer_name=name[:50], players=players)
    db.add(w)
    db.commit()
    trace.emit("booking", "db", f"대기 예약 {queued + 1}순위 등록 ({name})", ref=f"티타임 #{tt.id} {tt.tee_off}")
    # 마침 비어 있는데 우선권이 끝난 상태라면 바로 제공
    if tt.status == TS.AVAILABLE:
        offer_next(db, tt.id)
    db.refresh(w)
    return entry_dict(db, w)


def list_for(db: Session, phone: str) -> list[dict[str, Any]]:
    expire_offers(db)
    rows = db.scalars(select(Waitlist).options(joinedload(Waitlist.tee_time).joinedload(TeeTime.course),
                                               joinedload(Waitlist.tee_time).joinedload(TeeTime.part))
                      .where(Waitlist.phone == phones.normalize(phone))
                      .order_by(Waitlist.id.desc()).limit(30)).all()
    return [entry_dict(db, w) for w in rows]


def cancel(db: Session, phone: str, waitlist_id: int) -> dict[str, Any]:
    w = db.get(Waitlist, waitlist_id)
    if w is None or w.phone != phones.normalize(phone):
        raise _err(404, "대기 내역을 찾을 수 없습니다.", "NOT_FOUND")
    if w.status not in ACTIVE:
        raise _err(409, "이미 끝난 대기입니다.", "INVALID_STATE")
    was_offered = w.status == WS.OFFERED
    w.status = WS.CANCELLED
    tt = w.tee_time
    if was_offered and tt.offer_phone == w.phone:
        tt.offer_phone, tt.offer_until = None, None
    db.commit()
    if was_offered:
        _invalidate(tt)
        offer_next(db, tt.id)
    return entry_dict(db, w)


# ---------------------------------------------------------------- 자리 제공 (워커·API 공용)
def _invalidate(tt: TeeTime) -> None:
    from .services import invalidate_tee_times
    invalidate_tee_times(tt.play_date)


def offer_next(db: Session, tee_time_id: int, publish: bool = True) -> Optional[dict[str, Any]]:
    """비어 있는(AVAILABLE) 티타임을 대기 1순위에게 제공. publish=False면 (워커 안에서) 바로 SNS 알림."""
    from .services import _starts_at, route_label
    tt = _tee(db, tee_time_id)
    now = datetime.now()
    if tt is None or tt.status != TS.AVAILABLE or offer_active(tt, now):
        return None
    latest = _starts_at(tt) - MIN_LEAD
    nxt = db.scalars(select(Waitlist).where(Waitlist.tee_time_id == tt.id, Waitlist.status == WS.WAITING)
                     .order_by(Waitlist.id).limit(1)).first()
    if nxt is None or latest <= now + timedelta(minutes=5):
        if tt.offer_phone:
            tt.offer_phone, tt.offer_until = None, None
            db.commit()
            _invalidate(tt)
        return None
    until = min(now + timedelta(minutes=settings.WAITLIST_OFFER_MINUTES), latest)
    nxt.status, nxt.offered_at, nxt.offer_until = WS.OFFERED, now, until
    tt.offer_phone, tt.offer_until = nxt.phone, until
    db.commit()
    _invalidate(tt)
    payload = {"id": nxt.id, "waitlist_id": nxt.id, "tee_time_id": tt.id, "phone": nxt.phone,
               "customer_name": nxt.customer_name, "players": nxt.players, "play_date": tt.play_date.isoformat(),
               "part_name": tt.part.name, "tee_off": tt.tee_off, "route": route_label(tt.course),
               "course_name": tt.course.name, "offer_until": until.isoformat(timespec="minutes"),
               "minutes": int((until - now).total_seconds() // 60)}
    trace.emit("booking", "db", f"대기 1순위 {nxt.customer_name}에게 {payload['minutes']}분 우선 예약권 부여",
               ref=f"티타임 #{tt.id} {tt.tee_off}")
    log.info("대기 제공: 티타임 #%s → 대기 #%s (%s분)", tt.id, nxt.id, payload["minutes"])
    if publish:
        from .adapters import get_queue
        get_queue().publish("waitlist.offered", payload)
    else:
        from .services import notify
        notify(db, "waitlist.offered", payload)
    return payload


def expire_offers(db: Session) -> int:
    """우선권 시간이 지난 제공을 만료시키고 다음 대기자에게 넘김 (조회·배치·예약 때 호출)."""
    now = datetime.now()
    rows = db.scalars(select(Waitlist).options(joinedload(Waitlist.tee_time))
                      .where(Waitlist.status == WS.OFFERED, Waitlist.offer_until <= now)).all()
    if not rows:
        return 0
    tees = set()
    for w in rows:
        w.status = WS.EXPIRED
        tt = w.tee_time
        if tt.offer_phone == w.phone:
            tt.offer_phone, tt.offer_until = None, None
        tees.add(tt.id)
    db.commit()
    for tid in tees:
        tt = db.get(TeeTime, tid)
        _invalidate(tt)
        offer_next(db, tid)
    return len(rows)


def mark_booked(db: Session, tee_time_id: int, phone: Optional[str], reservation_id: int) -> None:
    """대기 고객이 예약에 성공하면 그 대기를 BOOKED로 (같은 트랜잭션, 커밋은 호출한 쪽)."""
    if not phone:
        return
    for w in db.scalars(select(Waitlist).where(Waitlist.tee_time_id == tee_time_id, Waitlist.phone == phone,
                                               Waitlist.status.in_(ACTIVE))).all():
        w.status, w.reservation_id = WS.BOOKED, reservation_id


def counts_by_tee(db: Session, tee_ids: list[int]) -> dict[int, int]:
    if not tee_ids:
        return {}
    rows = db.execute(select(Waitlist.tee_time_id, func.count(Waitlist.id))
                      .where(Waitlist.tee_time_id.in_(tee_ids), Waitlist.status.in_(ACTIVE))
                      .group_by(Waitlist.tee_time_id)).all()
    return {tid: n for tid, n in rows}
