"""프런트·POS·정산 (골프장 ERP 운영 화면용 API 로직).

  예약 현황판(티시트) → 팀 상세(팀원·락커·캐디·카트) → 그늘집/식당 POS 전표 → 개인별·일괄·1/N 결제 → 퇴장 → 일 마감
"""
import json
import random
import re
from datetime import date, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from . import settlement as stl
from .config import settings
from .models import (AuditLog, Caddie, Customer, Charge, ChargeCategory as CC, Course, DailyClosing, Payment, PaymentMethod, Reservation,
                     ReservationMember, ReservationStatus as RS, TeeTime, TeeTimeStatus as TS)
from . import cloudtrace as trace
from . import phone as phones
from . import waitlist
from .adapters import get_queue, get_storage
from .services import (BookingError, _iso, _move_reservation, _move_tee_time, _starts_at, assign_locker, check_in,
                       fees_for, green_fee_charge,
                       invalidate_tee_times, post_cart_fee, release_expired_holds, reservation_dict, route_label,
                       settlement_of, tee_time_dict, tee_time_mutex)

AUTO = (CC.GREEN_FEE, CC.CART_FEE)                # 체크인 시 자동 발행 전표
Staff = Optional[dict[str, Any]]


def _by(staff: Staff) -> Optional[str]:
    return (staff or {}).get("name")

ACTIVE = (RS.LOCKED, RS.CONFIRMED, RS.CHECKED_IN, RS.COMPLETED, RS.NO_SHOW)
POS_OPEN = (RS.CHECKED_IN,)                       # 전표 추가 가능 상태 (라운드 중)
PAYABLE = (RS.CHECKED_IN, RS.COMPLETED, RS.NO_SHOW)
# 기한 지난 취소로 위약금 전표가 남은 예약 (취소 상태지만 수납 대상)
LIVE_PENALTY = Reservation.charges.any(and_(Charge.category == CC.PENALTY, Charge.voided.is_(False)))


def _payable(r: Reservation) -> bool:
    return r.status in PAYABLE or (r.status == RS.CANCELLED
                                   and any(c.category == CC.PENALTY and not c.voided for c in r.charges))


def _load(db: Session, reservation_id: int) -> Reservation:
    r = db.scalars(
        select(Reservation)
        .options(joinedload(Reservation.tee_time).joinedload(TeeTime.course),
                 joinedload(Reservation.tee_time).joinedload(TeeTime.part),
                 joinedload(Reservation.caddie),
                 selectinload(Reservation.members), selectinload(Reservation.charges),
                 selectinload(Reservation.payments))
        .where(Reservation.id == reservation_id)
    ).first()
    if r is None:
        raise BookingError(404, "예약을 찾을 수 없습니다.", "NOT_FOUND")
    return r


def _closed(db: Session, d: date) -> Optional[DailyClosing]:
    return db.get(DailyClosing, d)


def _ensure_open_day(db: Session, r: Reservation) -> None:
    if _closed(db, r.tee_time.play_date):
        raise BookingError(409, f"{r.tee_time.play_date} 영업일은 마감되어 전표·수납을 변경할 수 없습니다.", "CLOSED")


# ================================================================ 예약 현황판 (티시트)
def tee_sheet(db: Session, play_date: date) -> dict[str, Any]:
    release_expired_holds(db)
    courses = db.scalars(select(Course).order_by(Course.sort_order)).all()
    tts = db.scalars(select(TeeTime).options(joinedload(TeeTime.course), joinedload(TeeTime.part))
                     .where(TeeTime.play_date == play_date).order_by(TeeTime.part_no, TeeTime.tee_off)).all()
    res = db.scalars(
        select(Reservation).join(TeeTime)
        .options(joinedload(Reservation.caddie), selectinload(Reservation.members),
                 selectinload(Reservation.charges), selectinload(Reservation.payments))
        .where(TeeTime.play_date == play_date, Reservation.status.in_(ACTIVE))
    ).all()
    by_tt = {r.tee_time_id: r for r in res}
    waits = waitlist.counts_by_tee(db, [t.id for t in tts])
    rows: dict[tuple, dict] = {}
    counts = {"slots": len(tts), "booked": 0, "checked_in": 0, "completed": 0, "no_show": 0, "players": 0,
              "unsettled": 0}
    for tt in tts:
        row = rows.setdefault((tt.part_no, tt.tee_off), {"part_no": tt.part_no, "part_name": tt.part.name,
                                                          "tee_off": tt.tee_off, "cells": {}})
        cell = {"tee_time_id": tt.id, "status": tt.status, "fee_label": tt.fee_label,
                "price_per_player": tt.price_per_player, "is_past": _starts_at(tt) <= datetime.now(),
                "waitlist": waits.get(tt.id, 0),
                "offered_until": _iso(tt.offer_until) if waitlist.offer_active(tt) else None}
        r = by_tt.get(tt.id)
        if r:
            bill = settlement_of(r) if r.status in PAYABLE else None
            cell.update({"reservation_id": r.id, "reservation_status": r.status, "booker": r.customer_name,
                         "players": r.players, "members": [m.name for m in r.members],
                         "caddie": r.caddie.name if r.caddie else None, "cart_no": r.cart_no,
                         "balance": bill["balance"] if bill else None,
                         "arrived": sum(1 for m in r.members if m.checked_in_at),
                         "joins": sum(1 for m in r.members if m.is_join),
                         "joinable": r.status in (RS.CONFIRMED, RS.CHECKED_IN) and r.players < tt.max_players})
            counts["booked"] += 1
            counts["players"] += r.players
            if r.status == RS.CHECKED_IN:
                counts["checked_in"] += 1
            elif r.status == RS.COMPLETED:
                counts["completed"] += 1
            elif r.status == RS.NO_SHOW:
                counts["no_show"] += 1
            if bill and bill["balance"] > 0:
                counts["unsettled"] += 1
        row["cells"][tt.course.code] = cell
    closing = _closed(db, play_date)
    return {"play_date": play_date.isoformat(),
            "courses": [{"code": c.code, "name": c.name, "route": route_label(c)} for c in courses],
            "rows": list(rows.values()), "counts": counts,
            "closed": bool(closing), "closed_at": _iso(closing.closed_at) if closing else None}


# ================================================================ 팀 상세
def reservation_detail(db: Session, reservation_id: int) -> dict[str, Any]:
    r = _load(db, reservation_id)
    data = reservation_dict(r)
    data["tee_time"] = tee_time_dict(r.tee_time)
    data["caddie"] = {"id": r.caddie.id, "no": r.caddie.caddie_no, "name": r.caddie.name} if r.caddie else None
    data["caddie_fee_note"] = (f"캐디피 {settings.CADDIE_FEE_PER_TEAM:,}원은 캐디에게 현장 직접 지급 "
                               f"(1인 {settings.CADDIE_FEE_PER_TEAM // max(1, r.players):,}원, 골프장 정산 제외)")
    members = {m.id: m for m in r.members}
    data["members"] = [{"id": m.id, "seq": m.seq, "name": m.name, "phone": m.phone, "is_booker": m.is_booker,
                        "locker_no": m.locker_no, "checked_in_at": _iso(m.checked_in_at),
                        "member_type": m.member_type, "member_type_label": stl.MEMBER_TYPES.get(
                            m.member_type, {}).get("label", m.member_type), "is_join": m.is_join}
                       for m in r.members]
    who = lambda mid: (f"{members[mid].name}" + (f" (락커 {members[mid].locker_no})" if members[mid].locker_no else "")
                       if mid in members else "팀 공동")
    data["charges"] = [{"id": c.id, "member_id": c.member_id, "member": who(c.member_id), "category": c.category,
                        "category_label": stl.CATEGORY_LABEL.get(c.category, c.category), "outlet": c.outlet,
                        "outlet_label": stl.OUTLETS.get(c.outlet, c.outlet), "item": c.item, "qty": c.qty,
                        "unit_price": c.unit_price, "amount": c.amount, "voided": c.voided,
                        "auto": c.category in AUTO, "created_by": c.created_by,
                        "created_at": _iso(c.created_at)} for c in r.charges]
    data["payments"] = [{"id": p.id, "member_id": p.member_id,
                         "member": who(p.member_id) if p.member_id else "대표 일괄", "method": p.method,
                         "method_label": stl.METHOD_LABEL.get(p.method, p.method), "amount": p.amount,
                         "memo": p.memo, "voided": p.voided, "created_at": _iso(p.created_at),
                         "approval_no": p.approval_no, "installment": p.installment,
                         "cash_receipt": p.cash_receipt, "created_by": p.created_by} for p in r.payments]
    data["settlement"] = settlement_of(r)
    data["pos_open"] = r.status in POS_OPEN
    data["payable"] = _payable(r)
    data["day_closed"] = bool(_closed(db, r.tee_time.play_date))
    data["max_players"] = r.tee_time.max_players
    data["can_add_member"] = r.status in (RS.CONFIRMED, RS.CHECKED_IN) and r.players < r.tee_time.max_players
    data["can_move"] = r.status in (RS.CONFIRMED, RS.CHECKED_IN) and not data["day_closed"]
    data["arrived"] = sum(1 for m in r.members if m.checked_in_at)
    data["history"] = audit_list(db, reservation_id=r.id, limit=20)          # 이 팀에 대한 직원 작업 기록
    c = db.scalars(select(Customer).where(Customer.phone == phones.normalize(r.phone))).first() if r.phone else None
    data["online_pin"] = {"has_pin": bool(c and c.pin_hash),
                          "locked": bool(c and c.locked_until and c.locked_until > datetime.now())}
    return data


def _member(r: Reservation, member_id: int) -> ReservationMember:
    m = next((m for m in r.members if m.id == member_id), None)
    if m is None:
        raise BookingError(404, "팀원을 찾을 수 없습니다.", "NOT_FOUND")
    return m


def _check_member_type(member_type: Optional[str]) -> Optional[str]:
    if member_type is not None and member_type not in stl.MEMBER_TYPES:
        raise BookingError(400, f"회원 구분은 {', '.join(stl.MEMBER_TYPES)} 중 하나입니다.", "MEMBER_TYPE")
    return member_type


def _reprice_green_fee(r: Reservation, m: ReservationMember) -> None:
    """라운드 중 회원 구분·티 변경 시 그 팀원의 그린피 전표를 취소하고 다시 발행."""
    if r.status != RS.CHECKED_IN:
        return
    for c in r.charges:
        if c.member_id == m.id and c.category == CC.GREEN_FEE and not c.voided:
            c.voided = True
    r.charges.append(green_fee_charge(r, m))


def update_member(db: Session, reservation_id: int, member_id: int, name: Optional[str], phone: Optional[str],
                  member_type: Optional[str] = None, is_join: Optional[bool] = None) -> dict[str, Any]:
    r = _load(db, reservation_id)
    m = _member(r, member_id)
    if name is not None and name.strip():
        m.name = name.strip()[:50]
        if m.is_booker:
            r.customer_name = m.name
    if phone is not None:
        m.phone = phone.strip()[:20] or None
    if is_join is not None and not m.is_booker:
        m.is_join = bool(is_join)
    if _check_member_type(member_type) and member_type != m.member_type:
        if r.status == RS.CHECKED_IN:
            _ensure_open_day(db, r)
        m.member_type = member_type
        _reprice_green_fee(r, m)
    db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    return reservation_detail(db, reservation_id)


def _refresh_fees(r: Reservation) -> None:
    r.players = len(r.members)
    for k, v in fees_for(r.tee_time.price_per_player, r.players).items():
        setattr(r, k, v)


def add_member(db: Session, reservation_id: int, name: str, phone: Optional[str], member_type: Optional[str],
               is_join: bool, arrive: Optional[bool] = None) -> dict[str, Any]:
    """현장 인원 추가 (3→4명) 또는 조인 등록. 라운드 중이면 그린피·카트비(1/N)를 다시 계산."""
    with tee_time_mutex(_load(db, reservation_id).tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        if r.status not in (RS.CONFIRMED, RS.CHECKED_IN):
            raise BookingError(409, "확정·내장 상태의 팀에만 인원을 추가할 수 있습니다.", "INVALID_STATE")
        if len(r.members) >= r.tee_time.max_players:
            raise BookingError(409, f"1팀은 최대 {r.tee_time.max_players}명입니다.", "TEAM_FULL")
        if r.status == RS.CHECKED_IN:
            _ensure_open_day(db, r)
        name = (name or "").strip()
        if not name:
            raise BookingError(400, "이름을 입력하세요.", "NAME")
        seq = max((x.seq for x in r.members), default=0) + 1
        m = ReservationMember(seq=seq, name=name[:50], phone=(phone or "").strip()[:20] or None,
                              member_type=_check_member_type(member_type) or "GUEST", is_join=bool(is_join))
        r.members.append(m)
        _refresh_fees(r)
        if r.status == RS.CHECKED_IN:
            r.charges.append(green_fee_charge(r, m))
            post_cart_fee(r)
            if arrive is None or arrive:
                assign_locker(db, r, m)
        db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    return reservation_detail(db, reservation_id)


def remove_member(db: Session, reservation_id: int, member_id: int) -> dict[str, Any]:
    """현장 불참 (4→3명). 부대 매출·결제가 없는 동반자만 뺄 수 있고, 자동 전표는 다시 계산."""
    with tee_time_mutex(_load(db, reservation_id).tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        m = _member(r, member_id)
        if r.status not in (RS.CONFIRMED, RS.CHECKED_IN):
            raise BookingError(409, "확정·내장 상태의 팀에서만 인원을 뺄 수 있습니다.", "INVALID_STATE")
        if m.is_booker:
            raise BookingError(400, "대표(예약자)는 뺄 수 없습니다. 대표를 바꾸려면 이름을 수정하세요.", "BOOKER")
        if len(r.members) - 1 < settings.MIN_PLAYERS:
            raise BookingError(409, f"최소 {settings.MIN_PLAYERS}명 미만으로 줄일 수 없습니다. (결원은 예약 취소 후 재예약)",
                               "MIN_PLAYERS")
        if r.status == RS.CHECKED_IN:
            _ensure_open_day(db, r)
        if any(c.member_id == m.id and c.category not in AUTO for c in r.charges) or \
                any(p.member_id == m.id for p in r.payments):
            raise BookingError(409, f"{m.name}님 앞으로 부대 매출이나 결제 기록이 있어 뺄 수 없습니다.", "HAS_RECORDS")
        for c in [c for c in r.charges if c.member_id == m.id]:
            r.charges.remove(c)                       # 자동 발행 전표(그린피·카트비)만 남아 있음
        r.members.remove(m)
        db.flush()
        _refresh_fees(r)
        if r.status == RS.CHECKED_IN:
            post_cart_fee(r)
        db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    return reservation_detail(db, reservation_id)


def arrive_member(db: Session, reservation_id: int, member_id: int) -> dict[str, Any]:
    """팀원 개별 도착: 첫 도착이면 팀을 내장(체크인) 처리하고, 이후 도착자는 락커만 배정."""
    r = _load(db, reservation_id)
    m = _member(r, member_id)
    if r.status == RS.CONFIRMED:
        check_in(db, reservation_id, member_ids=[member_id])
        return reservation_detail(db, reservation_id)
    if r.status != RS.CHECKED_IN:
        raise BookingError(409, "확정·내장 상태의 팀만 도착 처리할 수 있습니다.", "INVALID_STATE")
    if m.checked_in_at:
        raise BookingError(409, f"{m.name}님은 이미 도착 처리되었습니다 (락커 {m.locker_no}).", "ARRIVED")
    with tee_time_mutex(r.tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        assign_locker(db, r, _member(r, member_id))
        db.commit()
    return reservation_detail(db, reservation_id)


def _records_of(r: Reservation, member_id: Optional[int] = None) -> tuple[list[Charge], list[Payment]]:
    """살아 있는 부대 매출 전표(자동 발행 제외)와 결제. member_id를 주면 그 팀원 것만."""
    charges = [c for c in r.charges if not c.voided and c.category not in AUTO
               and (member_id is None or c.member_id == member_id)]
    payments = [p for p in r.payments if not p.voided and (member_id is None or p.member_id == member_id)]
    return charges, payments


def undo_check_in(db: Session, reservation_id: int) -> dict[str, Any]:
    """내장 취소 (잘못 누른 체크인 되돌리기): CHECKED_IN → CONFIRMED.
    락커·카트·캐디를 반납하고 자동 발행 전표(그린피·카트비)를 지웁니다. 부대 매출이나 결제가 남아 있으면 먼저 취소해야 합니다."""
    r = _load(db, reservation_id)
    with tee_time_mutex(r.tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        if r.status != RS.CHECKED_IN:
            raise BookingError(409, "내장(라운드 중) 상태의 팀만 내장 취소할 수 있습니다.", "INVALID_STATE")
        _ensure_open_day(db, r)
        charges, payments = _records_of(r)
        if charges or payments:
            raise BookingError(409, f"부대 매출 {len(charges)}건·결제 {len(payments)}건이 남아 있어 내장 취소할 수 없습니다. "
                                    "전표와 결제를 먼저 취소하세요.", "HAS_RECORDS")
        for c in [c for c in r.charges if c.category in AUTO]:
            r.charges.remove(c)
        for m in r.members:
            m.locker_no, m.checked_in_at = None, None
        r.cart_no, r.caddie, r.checked_in_at = None, None, None
        _move_reservation(r, RS.CONFIRMED)
        _move_tee_time(r.tee_time, TS.CONFIRMED)
        db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    return reservation_detail(db, reservation_id)


def cancel_arrival(db: Session, reservation_id: int, member_id: int) -> dict[str, Any]:
    """팀원 도착 취소: 락커를 반납하고 '도착 전'으로 되돌림. 마지막 도착자였다면 팀 전체 내장 취소.
    (그린피·카트비는 팀 인원 기준이라 그대로. 끝내 안 오면 ✕ 불참 처리)"""
    r = _load(db, reservation_id)
    m = _member(r, member_id)
    if r.status != RS.CHECKED_IN:
        raise BookingError(409, "내장(라운드 중) 상태의 팀만 도착 취소할 수 있습니다.", "INVALID_STATE")
    if not m.checked_in_at:
        raise BookingError(409, f"{m.name}님은 아직 도착 처리되지 않았습니다.", "NOT_ARRIVED")
    _ensure_open_day(db, r)
    if not any(x.checked_in_at for x in r.members if x.id != m.id):
        return undo_check_in(db, reservation_id)
    charges, payments = _records_of(r, m.id)
    if charges or payments:
        raise BookingError(409, f"{m.name}님 앞으로 부대 매출 {len(charges)}건·결제 {len(payments)}건이 있어 도착 취소할 수 없습니다. "
                                "먼저 취소하세요.", "HAS_RECORDS")
    with tee_time_mutex(r.tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        m = _member(r, member_id)
        m.locker_no, m.checked_in_at = None, None
        db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    return reservation_detail(db, reservation_id)


def undo_complete(db: Session, reservation_id: int) -> dict[str, Any]:
    """퇴장 취소 (지배인): COMPLETED → CHECKED_IN. 퇴장 후 결제를 고치거나 환불할 때 먼저 실행. 일 마감 전만 가능."""
    r = _load(db, reservation_id)
    with tee_time_mutex(r.tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        if r.status != RS.COMPLETED:
            raise BookingError(409, "퇴장(라운드 완료) 상태의 팀만 퇴장 취소할 수 있습니다.", "INVALID_STATE")
        _ensure_open_day(db, r)
        _move_reservation(r, RS.CHECKED_IN)
        _move_tee_time(r.tee_time, TS.CHECKED_IN)
        r.completed_at = None
        db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    return reservation_detail(db, reservation_id)


def undo_no_show(db: Session, reservation_id: int) -> dict[str, Any]:
    """노쇼 취소 (지배인): NO_SHOW → CONFIRMED. 위약금 전표는 지우지 않고 '취소' 표시로 남김(기록 보존).
    늦게 도착한 팀은 이어서 체크인. 위약금을 이미 받았다면 결제를 먼저 취소(환불)해야 합니다. 일 마감 전만 가능."""
    r = _load(db, reservation_id)
    with tee_time_mutex(r.tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        if r.status != RS.NO_SHOW:
            raise BookingError(409, "노쇼 상태의 팀만 노쇼 취소할 수 있습니다.", "INVALID_STATE")
        _ensure_open_day(db, r)
        _, payments = _records_of(r)
        if payments:
            raise BookingError(409, f"위약금 결제 {len(payments)}건이 있어 노쇼 취소할 수 없습니다. 결제를 먼저 취소(환불)하세요.",
                               "HAS_RECORDS")
        for c in r.charges:
            if c.category == CC.PENALTY:
                c.voided = True
        _move_reservation(r, RS.CONFIRMED)
        _move_tee_time(r.tee_time, TS.CONFIRMED)
        r.no_show_at = None
        db.commit()
    invalidate_tee_times(r.tee_time.play_date)
    data = reservation_detail(db, reservation_id)
    get_queue().publish("reservation.no_show_cancelled", reservation_dict(_load(db, reservation_id)))
    return data


def move_tee(db: Session, reservation_id: int, target_id: int) -> dict[str, Any]:
    """티 이동: 확정·내장 팀을 빈 티로 옮김. 원래 티는 다시 판매 가능(AVAILABLE), 요금이 다르면 그린피 재계산."""
    r = _load(db, reservation_id)
    if r.status not in (RS.CONFIRMED, RS.CHECKED_IN):
        raise BookingError(409, "확정·내장 상태의 팀만 티를 옮길 수 있습니다.", "INVALID_STATE")
    target = db.scalars(select(TeeTime).options(joinedload(TeeTime.course), joinedload(TeeTime.part))
                        .where(TeeTime.id == target_id)).first()
    if target is None:
        raise BookingError(404, "옮길 티타임을 찾을 수 없습니다.", "NOT_FOUND")
    if target.id == r.tee_time_id:
        raise BookingError(400, "같은 티입니다.", "SAME")
    if r.status == RS.CHECKED_IN and target.play_date != r.tee_time.play_date:
        raise BookingError(409, "내장한 팀은 같은 날짜 안에서만 옮길 수 있습니다.", "OTHER_DAY")
    if not settings.DEMO_MODE and _starts_at(target) <= datetime.now():
        raise BookingError(400, "이미 지난 티로는 옮길 수 없습니다.", "PAST")
    for d in {r.tee_time.play_date, target.play_date}:
        if _closed(db, d):
            raise BookingError(409, f"{d} 영업일은 마감되었습니다.", "CLOSED")
    old_date, old_id = r.tee_time.play_date, r.tee_time_id
    with tee_time_mutex(target.id):
        db.rollback()
        release_expired_holds(db)
        r = _load(db, reservation_id)
        target = db.get(TeeTime, target_id)
        if target.status != TS.AVAILABLE:
            raise BookingError(409, "빈 티로만 옮길 수 있습니다.", "NOT_AVAILABLE")
        if waitlist.offer_active(target) and target.offer_phone != r.phone:
            raise BookingError(409, f"대기 고객에게 우선 예약권을 준 티입니다 ({target.offer_until:%H:%M}까지).",
                               "WAITLIST_OFFERED")
        moved = db.execute(update(TeeTime).where(TeeTime.id == target.id, TeeTime.status == TS.AVAILABLE,
                                                 TeeTime.version == target.version)
                           .values(status=r.status, version=TeeTime.version + 1, hold_expires_at=None)
                           .execution_options(synchronize_session=False))
        if moved.rowcount != 1:
            db.rollback()
            raise BookingError(409, "동시에 다른 예약이 먼저 들어왔습니다.", "DB_CONFLICT")
        old = r.tee_time
        old.status, old.version, old.hold_expires_at = TS.AVAILABLE, old.version + 1, None
        old_price = old.price_per_player
        r.tee_time_id = target.id
        db.flush()
        db.expire(r, ["tee_time"])
        _refresh_fees(r)
        if r.status == RS.CHECKED_IN and r.tee_time.price_per_player != old_price:
            for m in r.members:
                _reprice_green_fee(r, m)
        db.commit()
    invalidate_tee_times(old_date, target.play_date)
    waitlist.offer_next(db, old_id)          # 비게 된 원래 티 → 대기 1순위에게
    return reservation_detail(db, reservation_id)


def search(db: Session, q: str, play_date: date, limit: int = 20) -> list[dict[str, Any]]:
    """통합 검색: 이름·연락처(뒷자리 4자리 이상)·락커 번호(영업일)·예약번호(#123)."""
    q = (q or "").strip()
    if not q:
        return []
    stmt = (select(ReservationMember, Reservation).join(Reservation).join(TeeTime)
            .where(or_(Reservation.status != RS.CANCELLED, LIVE_PENALTY),
                   TeeTime.play_date.between(play_date - timedelta(days=7), play_date + timedelta(days=60))))
    digits = re.sub(r"\D", "", q)
    if q.startswith("#") and digits:                               # 예약번호
        stmt = stmt.where(Reservation.id == int(digits))
    elif digits and digits == q:                                   # 숫자만: 락커(영업일)·예약번호·전화 뒷자리
        conds = [and_(ReservationMember.locker_no == int(digits), TeeTime.play_date == play_date),
                 Reservation.id == int(digits)]
        if len(digits) >= 4:
            conds.append(func.replace(ReservationMember.phone, "-", "").contains(digits))
        stmt = stmt.where(or_(*conds))
    elif digits and len(digits) >= 4 and not re.sub(r"[\d\s-]", "", q):   # 010-1234-5678 형식
        stmt = stmt.where(func.replace(ReservationMember.phone, "-", "").contains(digits))
    else:                                                          # 이름
        stmt = stmt.where(or_(ReservationMember.name.contains(q), Reservation.customer_name.contains(q)))
    rows = db.execute(stmt.options(joinedload(Reservation.tee_time).joinedload(TeeTime.course),
                                   joinedload(Reservation.tee_time).joinedload(TeeTime.part))
                      .limit(300)).all()
    out: dict[int, dict] = {}
    for m, r in rows:
        item = out.setdefault(r.id, {
            "reservation_id": r.id, "play_date": r.tee_time.play_date.isoformat(), "part_name": r.tee_time.part.name,
            "tee_off": r.tee_time.tee_off, "route": route_label(r.tee_time.course), "booker": r.customer_name,
            "players": r.players, "status": r.status, "matched": [],
            "_order": (abs((r.tee_time.play_date - play_date).days), r.tee_time.tee_off)})
        item["matched"].append(m.name + (f" (락커 {m.locker_no})" if m.locker_no else "")
                               + (f" {m.phone}" if m.phone and digits and len(digits) >= 4 else ""))
    result = sorted(out.values(), key=lambda x: x["_order"])[:limit]
    for x in result:
        x.pop("_order")
    return result


def assign_resources(db: Session, reservation_id: int, caddie_id: Optional[int],
                     cart_no: Optional[int]) -> dict[str, Any]:
    """캐디·카트 수동 변경 (배정표)."""
    r = _load(db, reservation_id)
    if r.status not in (RS.CONFIRMED, RS.CHECKED_IN):
        raise BookingError(409, "확정·내장 상태의 팀만 캐디/카트를 배정할 수 있습니다.", "INVALID_STATE")
    if caddie_id is not None:
        if db.get(Caddie, caddie_id) is None:
            raise BookingError(404, "캐디를 찾을 수 없습니다.", "NOT_FOUND")
        r.caddie_id = caddie_id
    if cart_no is not None:
        if not 1 <= cart_no <= settings.CART_COUNT:
            raise BookingError(400, f"카트 번호는 1~{settings.CART_COUNT}입니다.", "CART")
        r.cart_no = cart_no
    db.commit()
    return reservation_detail(db, reservation_id)


def list_caddies(db: Session, play_date: date) -> list[dict[str, Any]]:
    """캐디 배정 현황 (당일 라운드 수, 현재 라운드 중인 팀)."""
    rows = db.execute(select(Reservation.caddie_id, Reservation.id, Reservation.status, TeeTime.tee_off)
                      .join(TeeTime).where(TeeTime.play_date == play_date, Reservation.caddie_id.is_not(None),
                                           Reservation.status.in_(ACTIVE))).all()
    out = []
    for c in db.scalars(select(Caddie).order_by(Caddie.caddie_no)).all():
        mine = [x for x in rows if x[0] == c.id]
        on = next((x for x in mine if x[2] == RS.CHECKED_IN), None)
        out.append({"id": c.id, "no": c.caddie_no, "name": c.name, "active": c.active, "rounds_today": len(mine),
                    "on_course": {"reservation_id": on[1], "tee_off": on[3]} if on else None})
    return out


# ================================================================ POS 전표
def add_charge(db: Session, reservation_id: int, member_id: Optional[int], menu_code: Optional[str],
               item: Optional[str], qty: int, unit_price: Optional[int], outlet: Optional[str],
               category: Optional[str], staff: Staff = None) -> dict[str, Any]:
    r = _load(db, reservation_id)
    _ensure_open_day(db, r)
    if r.status not in POS_OPEN:
        raise BookingError(409, "전표는 내장(체크인)한 팀에만 달 수 있습니다.", "POS_CLOSED")
    if member_id is not None and member_id not in {m.id for m in r.members}:
        raise BookingError(400, "이 팀의 팀원이 아닙니다.", "MEMBER")
    if menu_code:
        menu = stl.MENU_BY_CODE.get(menu_code)
        if menu is None:
            raise BookingError(400, f"메뉴 코드가 없습니다: {menu_code}", "MENU")
        item, outlet, category = menu["name"], menu["outlet"], menu["category"]
        unit_price = unit_price or menu["price"]
    if not item or unit_price is None:
        raise BookingError(400, "품목과 단가를 입력하세요.", "ITEM")
    category = category or CC.FNB
    if category not in stl.CATEGORY_LABEL or category in (CC.GREEN_FEE, CC.CART_FEE, CC.PENALTY):
        raise BookingError(400, "POS에서 달 수 없는 분류입니다.", "CATEGORY")
    outlet = outlet or "SNACK_OUT"
    if outlet not in stl.OUTLETS:
        raise BookingError(400, "영업장 코드가 올바르지 않습니다.", "OUTLET")
    if qty < 1 or unit_price < 0:
        raise BookingError(400, "수량·단가가 올바르지 않습니다.", "AMOUNT")
    r.charges.append(Charge(member_id=member_id, category=category, outlet=outlet, item=item[:60], qty=qty,
                            unit_price=unit_price, amount=qty * unit_price, created_by=_by(staff)))
    db.commit()
    return reservation_detail(db, reservation_id)


def void_charge(db: Session, charge_id: int, staff: Staff = None) -> dict[str, Any]:
    """전표 취소. 그늘집(POS) 권한은 본인이 단 부대 매출 전표만 취소 가능."""
    c = db.get(Charge, charge_id)
    if c is None:
        raise BookingError(404, "전표를 찾을 수 없습니다.", "NOT_FOUND")
    if staff and staff.get("role") == "POS" and (c.category in AUTO or c.created_by != staff.get("name")):
        raise BookingError(403, "그늘집 권한은 본인이 입력한 전표만 취소할 수 있습니다. 프런트에 요청하세요.", "FORBIDDEN")
    r = _load(db, c.reservation_id)
    _ensure_open_day(db, r)
    if r.status == RS.COMPLETED:
        raise BookingError(409, "퇴장(라운드 완료)한 팀의 전표는 취소할 수 없습니다.", "LOCKED")
    c.voided = True
    db.commit()
    return reservation_detail(db, r.id)


# ================================================================ 수납 (개인·일괄·1/N)
def _check_method(method: str) -> str:
    method = (method or "").upper()
    if method not in stl.METHOD_LABEL:
        raise BookingError(400, "결제 수단은 CARD / CASH / TRANSFER 입니다.", "METHOD")
    return method


def _payment_extras(method: str, approval_no: Optional[str], installment: Optional[int],
                    cash_receipt_type: Optional[str], cash_receipt_no: Optional[str]) -> dict[str, Any]:
    """카드: 승인번호(없으면 모의 VAN 승인)·할부 / 현금·이체: 현금영수증(소득공제·지출증빙)."""
    extra: dict[str, Any] = {"installment": 0, "approval_no": None, "cash_receipt": None}
    if method == "CARD":
        inst = int(installment or 0)
        if inst not in stl.INSTALLMENTS:
            raise BookingError(400, f"할부는 {', '.join(map(str, stl.INSTALLMENTS))}개월만 가능합니다 (0=일시불).",
                               "INSTALLMENT")
        extra["installment"] = inst
        approval = re.sub(r"\D", "", approval_no or "")[:12]
        extra["approval_no"] = approval or f"{random.randint(0, 99_999_999):08d}"   # 로컬: 모의 VAN 승인
    else:
        kind = (cash_receipt_type or "NONE").upper()
        if kind not in stl.CASH_RECEIPT_TYPES:
            raise BookingError(400, "현금영수증 구분은 NONE / INCOME / EXPENSE 입니다.", "CASH_RECEIPT")
        if kind != "NONE":
            no = re.sub(r"[^\d-]", "", cash_receipt_no or "")
            if len(re.sub(r"\D", "", no)) < 10:
                raise BookingError(400, "현금영수증 번호(휴대폰·사업자번호)를 입력하세요.", "CASH_RECEIPT")
            extra["cash_receipt"] = f"{stl.CASH_RECEIPT_TYPES[kind]}:{no}"
    return extra


def add_payment(db: Session, reservation_id: int, member_id: Optional[int], method: str,
                amount: Optional[int], memo: Optional[str] = None, approval_no: Optional[str] = None,
                installment: Optional[int] = None, cash_receipt_type: Optional[str] = None,
                cash_receipt_no: Optional[str] = None, staff: Staff = None) -> dict[str, Any]:
    """member_id 지정 = 개인 결제(기본 금액: 그 팀원 잔액), 미지정 = 대표 일괄 결제(기본: 일행 잔액, 조인 제외)."""
    method = _check_method(method)
    extra = _payment_extras(method, approval_no, installment, cash_receipt_type, cash_receipt_no)
    with tee_time_mutex(_load(db, reservation_id).tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        _ensure_open_day(db, r)
        if not _payable(r):
            raise BookingError(409, "내장·퇴장·노쇼(또는 위약금이 남은 취소) 상태에서만 수납할 수 있습니다.", "NOT_PAYABLE")
        bill = settlement_of(r)
        if member_id is not None:
            row = next((m for m in bill["members"] if m["member_id"] == member_id), None)
            if row is None:
                raise BookingError(400, "이 팀의 팀원이 아닙니다.", "MEMBER")
            default = row["balance"]
        else:
            default = sum(m["balance"] for m in bill["members"] if not m["is_join"]) or bill["balance"]
        amount = default if amount is None else int(amount)
        if amount <= 0:
            raise BookingError(400, "결제할 잔액이 없습니다.", "NOTHING_DUE")
        if amount > bill["balance"]:
            raise BookingError(400, f"팀 잔액({bill['balance']:,}원)보다 많이 받을 수 없습니다.", "OVERPAY")
        r.payments.append(Payment(member_id=member_id, method=method, amount=amount,
                                  memo=(memo or "")[:100] or None, created_by=_by(staff), **extra))
        db.commit()
    return reservation_detail(db, reservation_id)


def split_payment(db: Session, reservation_id: int, method: str, member_ids: Optional[list[int]] = None,
                  staff: Staff = None, mode: str = "even") -> dict[str, Any]:
    """1/N 분할: 아직 잔액이 남은 팀원끼리만 남은 잔액을 균등하게 나눔 (이미 낸 팀원은 제외, 조인 팀원은 기본 제외).
    member_ids를 주면 그 팀원들끼리 나눔. 나머지 원 단위는 첫 번째 사람.
    mode="own": 균등 분할 대신 미납 팀원이 각자 자기 잔액을 한 번에 결제 (회원·비회원 요금이 섞인 팀)."""
    method = _check_method(method)
    extra = _payment_extras(method, None, 0, None, None)
    with tee_time_mutex(_load(db, reservation_id).tee_time_id):
        db.rollback()
        r = _load(db, reservation_id)
        _ensure_open_day(db, r)
        if not _payable(r):
            raise BookingError(409, "내장·퇴장·노쇼(또는 위약금이 남은 취소) 상태에서만 수납할 수 있습니다.", "NOT_PAYABLE")
        bill = settlement_of(r)
        if bill["balance"] <= 0:
            raise BookingError(400, "결제할 잔액이 없습니다.", "NOTHING_DUE")
        rows = bill["members"]
        if member_ids:
            payers = [m for m in rows if m["member_id"] in set(member_ids)]
            if len(payers) != len(set(member_ids)):
                raise BookingError(400, "이 팀의 팀원이 아닙니다.", "MEMBER")
            total = min(bill["balance"], sum(m["balance"] for m in rows if not m["is_join"]) or bill["balance"])
        else:
            payers = [m for m in rows if m["balance"] > 0 and not m["is_join"]] or \
                     [m for m in rows if m["balance"] > 0]
            total = sum(m["balance"] for m in payers)
        if not payers or total <= 0:
            raise BookingError(400, "나눠 낼 잔액이 없습니다.", "NOTHING_DUE")
        n = len(payers)
        amounts = [m["balance"] for m in payers] if mode == "own" else stl.split_even(total, n)
        memo = f"각자 결제 ({n}명)" if mode == "own" else f"1/N 분할 ({n}명)"
        for m, amt in zip(payers, amounts):
            if amt > 0:
                approval = f"{random.randint(0, 99_999_999):08d}" if method == "CARD" else None
                r.payments.append(Payment(member_id=m["member_id"], method=method, amount=amt, memo=memo,
                                          created_by=_by(staff), installment=0, approval_no=approval))
        db.commit()
    return reservation_detail(db, reservation_id)


def receipt(db: Session, reservation_id: int, member_id: Optional[int] = None) -> dict[str, Any]:
    """영수증 데이터 (개인 또는 팀). 출력 양식은 화면에서 인쇄."""
    d = reservation_detail(db, reservation_id)
    s = d["settlement"]
    if member_id is not None:
        row = next((m for m in s["members"] if m["member_id"] == member_id), None)
        if row is None:
            raise BookingError(404, "팀원을 찾을 수 없습니다.", "NOT_FOUND")
        n_party = sum(1 for m in s["members"] if not m["is_join"]) or 1
        lines = [c for c in d["charges"] if not c["voided"] and c["member_id"] == member_id]
        shared = [dict(c, item=f"{c['item']} (팀 공동 1/{n_party})", amount=None) for c in d["charges"]
                  if not c["voided"] and c["member_id"] is None] if row["shared"] else []
        pays = [p for p in d["payments"] if not p["voided"] and p["member_id"] == member_id]
        head = {"name": row["name"], "locker_no": row["locker_no"], "due": row["due"], "shared": row["shared"],
                "paid": row["paid"], "covered_by_team": row["covered_by_team"], "balance": row["balance"]}
    else:
        lines = [c for c in d["charges"] if not c["voided"]]
        shared = []
        pays = [p for p in d["payments"] if not p["voided"]]
        head = {"name": f"{d['customer_name']} 팀 ({d['players']}명)", "locker_no": None, "due": s["total"],
                "shared": 0, "paid": s["paid"], "covered_by_team": 0, "balance": s["balance"]}
    vat = round(head["due"] / 11)
    return {"club": settings.CLUB_NAME, "reservation_id": d["id"], "play_date": d["play_date"],
            "tee_off": d["tee_off"], "route": d["route"], "part_name": d["part_name"], "printed_at": _iso(datetime.now()),
            "member_id": member_id, "head": head, "lines": lines, "shared_lines": shared, "payments": pays,
            "supply": head["due"] - vat, "vat": vat, "caddie_fee_note": d["caddie_fee_note"]}


def void_payment(db: Session, payment_id: int) -> dict[str, Any]:
    p = db.get(Payment, payment_id)
    if p is None:
        raise BookingError(404, "결제를 찾을 수 없습니다.", "NOT_FOUND")
    r = _load(db, p.reservation_id)
    _ensure_open_day(db, r)
    if r.status == RS.COMPLETED:
        raise BookingError(409, "퇴장(라운드 완료)한 팀의 결제는 먼저 [퇴장 취소](지배인) 후 취소할 수 있습니다.", "LOCKED")
    p.voided = True
    db.commit()
    return reservation_detail(db, r.id)


# ================================================================ 일 마감 정산
def daily_settlement(db: Session, play_date: date, with_lines: bool = False) -> dict[str, Any]:
    res = db.scalars(
        select(Reservation).join(TeeTime)
        .options(joinedload(Reservation.tee_time).joinedload(TeeTime.course),
                 joinedload(Reservation.tee_time).joinedload(TeeTime.part),
                 selectinload(Reservation.members), selectinload(Reservation.charges),
                 selectinload(Reservation.payments))
        .where(TeeTime.play_date == play_date,
               or_(Reservation.status.in_(PAYABLE), and_(Reservation.status == RS.CANCELLED, LIVE_PENALTY)))
        .order_by(TeeTime.tee_off)
    ).all()
    by_cat = {k: 0 for k in stl.CATEGORY_LABEL}
    by_outlet = {k: 0 for k in stl.OUTLETS}
    by_method = {k: 0 for k in stl.METHOD_LABEL}
    teams = {"checked_in": 0, "completed": 0, "no_show": 0, "late_cancel": 0, "players": 0}
    receivables, still_playing, lines = [], [], []
    pay_count = {"individual": 0, "team": 0, "split": 0}
    for r in res:
        teams[{"CHECKED_IN": "checked_in", "COMPLETED": "completed", "NO_SHOW": "no_show",
               "CANCELLED": "late_cancel"}[r.status]] += 1
        if r.status not in (RS.NO_SHOW, RS.CANCELLED):
            teams["players"] += r.players
        for c in r.charges:
            if not c.voided:
                by_cat[c.category] = by_cat.get(c.category, 0) + c.amount
                if c.category in (CC.FNB, CC.PRO_SHOP, CC.RENTAL, CC.ETC):
                    by_outlet[c.outlet] = by_outlet.get(c.outlet, 0) + c.amount
        for p in r.payments:
            if not p.voided:
                by_method[p.method] = by_method.get(p.method, 0) + p.amount
                key = ("split" if (p.memo or "").startswith("1/N")
                       else ("individual" if p.member_id else "team"))
                pay_count[key] += 1
        bill = settlement_of(r)
        item = {"reservation_id": r.id, "tee_off": r.tee_time.tee_off, "part_name": r.tee_time.part.name,
                "route": route_label(r.tee_time.course), "booker": r.customer_name, "status": r.status,
                "total": bill["total"], "paid": bill["paid"], "balance": bill["balance"]}
        lines.append({**item, "players": r.players})
        if r.status == RS.CHECKED_IN:
            still_playing.append(item)
        elif bill["balance"] > 0:
            receivables.append(item)
    sales = sum(by_cat.values())
    collected = sum(by_method.values())
    closing = _closed(db, play_date)
    report = None
    if closing:
        keys = json.loads(closing.summary_json or "{}").get("report") or {}
        if keys:
            storage = get_storage()
            report = {k: {"key": v, "url": storage.get_url(v)} for k, v in keys.items()}
    return {
        **({"lines": lines} if with_lines else {}), "report": report,
        "play_date": play_date.isoformat(), "teams": teams,
        "sales_total": sales, "collected_total": collected, "outstanding": sales - collected,
        "by_category": [{"category": k, "label": stl.CATEGORY_LABEL[k], "amount": v} for k, v in by_cat.items()],
        "by_outlet": [{"outlet": k, "label": stl.OUTLETS[k], "amount": v} for k, v in by_outlet.items() if v],
        "by_method": [{"method": k, "label": stl.METHOD_LABEL[k], "amount": v} for k, v in by_method.items()],
        "payment_types": pay_count,
        "caddie_fee_excluded": (teams["checked_in"] + teams["completed"]) * settings.CADDIE_FEE_PER_TEAM,
        "still_playing": still_playing, "receivables": receivables,
        "closed": bool(closing), "closed_at": _iso(closing.closed_at) if closing else None,
        "closable": not closing and not still_playing,
    }


def close_day(db: Session, play_date: date) -> dict[str, Any]:
    if _closed(db, play_date):
        raise BookingError(409, f"{play_date}은(는) 이미 마감되었습니다.", "ALREADY_CLOSED")
    summary = daily_settlement(db, play_date)
    if summary["still_playing"]:
        raise BookingError(409, f"라운드 중인 팀 {len(summary['still_playing'])}팀이 있어 마감할 수 없습니다. "
                                "퇴장 정산을 먼저 완료하세요.", "STILL_PLAYING")
    closed_at = datetime.now()
    summary_keys = ("teams", "sales_total", "collected_total", "outstanding", "by_category", "by_method")
    closing = DailyClosing(play_date=play_date, closed_at=closed_at,
                           summary_json=json.dumps({k: summary[k] for k in summary_keys}, ensure_ascii=False))
    db.add(closing)
    db.commit()
    # 마감 보고서를 스토리지(AWS: S3, 로컬: uploads/)에 남김 - 회계 보관용. 실패해도 마감은 유지
    try:
        keys = save_daily_report(db, play_date, closed_at)
        closing.summary_json = json.dumps({**{k: summary[k] for k in summary_keys}, "report": keys}, ensure_ascii=False)
        db.commit()
    except Exception:   # noqa: BLE001
        import logging
        logging.getLogger("golf.frontdesk").exception("일 마감 보고서 저장 실패")
    return daily_settlement(db, play_date)


def save_daily_report(db: Session, play_date: date, closed_at: datetime) -> dict[str, str]:
    """일 마감 보고서 JSON(요약+팀별) + CSV(엑셀용, UTF-8 BOM). 키에 임의 문자열을 붙여 추측할 수 없게 함."""
    import csv
    import io
    import uuid
    data = daily_settlement(db, play_date, with_lines=True)
    data.pop("report", None)
    data["closed_at"] = closed_at.isoformat(timespec="seconds")
    base = f"{settings.REPORT_PREFIX}/{play_date:%Y/%m/%d}/settlement-{closed_at:%H%M%S}-{uuid.uuid4().hex[:8]}"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["예약번호", "티오프", "루트", "대표자", "상태", "인원", "청구", "수납", "잔액"])
    for x in data["lines"]:
        w.writerow([x["reservation_id"], x["tee_off"], x["route"], x["booker"], x["status"], x["players"],
                    x["total"], x["paid"], x["balance"]])
    w.writerow([])
    w.writerow(["합계", "", "", "", "", data["teams"]["players"], data["sales_total"], data["collected_total"],
                data["outstanding"]])
    storage = get_storage()
    t = trace.Timer()
    storage.save(base + ".json", json.dumps(data, ensure_ascii=False, indent=1, default=str).encode(), "application/json")
    storage.save(base + ".csv", ("\ufeff" + buf.getvalue()).encode(), "text/csv; charset=utf-8")
    trace.emit("ops", "storage", f"일 마감 보고서 저장 ({len(data['lines'])}팀) → {base}.json/.csv", ref=str(play_date), t=t)
    return {"json": base + ".json", "csv": base + ".csv"}


def reopen_day(db: Session, play_date: date) -> dict[str, Any]:
    """일 마감 취소 (지배인): 마감을 풀어 그날 전표·수납을 다시 고칠 수 있게 함. 고친 뒤 다시 마감하면 요약이 새로 저장됩니다."""
    closing = _closed(db, play_date)
    if closing is None:
        raise BookingError(409, f"{play_date}은(는) 마감되지 않았습니다.", "NOT_CLOSED")
    db.delete(closing)
    db.commit()
    invalidate_tee_times(play_date)
    return daily_settlement(db, play_date)


def find_locker(db: Session, play_date: date, locker_no: int) -> dict[str, Any]:
    """POS: 락커 번호로 내장객 조회 (그늘집·식당에서 락커 키로 계산을 다는 방식)."""
    row = db.execute(select(ReservationMember, Reservation).join(Reservation).join(TeeTime)
                     .where(TeeTime.play_date == play_date, ReservationMember.locker_no == locker_no)
                     .order_by(Reservation.id.desc())).first()
    if row is None:
        raise BookingError(404, f"{play_date} 락커 {locker_no}번 내장객이 없습니다.", "NOT_FOUND")
    m, r = row
    return {"member_id": m.id, "name": m.name, "locker_no": m.locker_no, "reservation_id": r.id,
            "status": r.status, "booker": r.customer_name, "pos_open": r.status in POS_OPEN}


def phone_booking(db: Session, tee_time_id: int, customer_name: str, phone: Optional[str], players: int,
                  companions: list[str], member_types: list[str]) -> dict[str, Any]:
    """전화·현장 예약: 연락처로 접수 (없으면 비워 둠, 확정 문자는 생략). 고객 웹과 같은 잠금·큐 경로."""
    from types import SimpleNamespace
    from .services import request_reservation
    for t in member_types:
        _check_member_type(t)
    req = SimpleNamespace(tee_time_id=tee_time_id, customer_name=customer_name,
                          players=players, companions=companions, phone=phone)
    data = request_reservation(db, req)
    if any(t and t != "GUEST" for t in member_types):
        r = _load(db, data["id"])
        for m, t in zip(r.members, member_types):
            if t:
                m.member_type = t
        db.commit()
    return data


# ================================================================ 직원 작업 기록 (감사 로그)
AUDIT_LABEL = {
    "CANCEL": "예약 취소(직원)", "CANCEL_WAIVED": "예약 취소 · 위약금 면제", "NO_SHOW": "노쇼 처리",
    "UNDO_NO_SHOW": "노쇼 취소", "UNDO_CHECK_IN": "내장 취소", "CANCEL_ARRIVAL": "도착 취소",
    "UNDO_COMPLETE": "퇴장 취소", "VOID_CHARGE": "전표 취소", "VOID_PAYMENT": "결제 취소(환불)",
    "CLOSE_DAY": "일 마감", "REOPEN_DAY": "일 마감 취소", "CUSTOMER_PIN": "고객 비밀번호 설정",
    "MOVE_TEE": "티 이동",
}


def audit(db: Session, staff: Staff, action: str, reservation_id: Optional[int] = None,
          play_date: Optional[date] = None, amount: Optional[int] = None, detail: str = "") -> None:
    """작업이 끝난 뒤 한 줄 기록. 기록 실패가 업무를 막지는 않음 (로그만)."""
    try:
        if reservation_id and play_date is None:
            play_date = db.scalar(select(TeeTime.play_date).join(Reservation, Reservation.tee_time_id == TeeTime.id)
                                  .where(Reservation.id == reservation_id))
        db.add(AuditLog(at=datetime.now(), staff_name=(staff or {}).get("name") or "시스템",
                        staff_role=(staff or {}).get("role") or "-", action=action, reservation_id=reservation_id,
                        play_date=play_date, amount=amount, detail=(detail or "")[:255]))
        db.commit()
    except Exception:   # noqa: BLE001
        db.rollback()
        import logging
        logging.getLogger("golf.audit").exception("작업 기록 실패: %s #%s", action, reservation_id)


def audit_list(db: Session, play_date: Optional[date] = None, reservation_id: Optional[int] = None,
               limit: int = 100) -> list[dict[str, Any]]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if play_date:
        stmt = stmt.where(or_(AuditLog.play_date == play_date, func.date(AuditLog.at) == play_date))
    if reservation_id:
        stmt = stmt.where(AuditLog.reservation_id == reservation_id)
    return [{"id": a.id, "at": _iso(a.at), "staff": a.staff_name, "role": a.staff_role, "action": a.action,
             "label": AUDIT_LABEL.get(a.action, a.action), "reservation_id": a.reservation_id,
             "play_date": a.play_date.isoformat() if a.play_date else None, "amount": a.amount, "detail": a.detail}
            for a in db.scalars(stmt).all()]
