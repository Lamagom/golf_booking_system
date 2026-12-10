"""ORM 모델. 골프장 ERP의 기준정보(코스·부·그린피)와 운영 데이터(티타임·예약·스코어카드)를 분리합니다.
MySQL 호환을 위해 문자열 길이를 명시하고 금액은 정수(원)로 저장합니다."""
from datetime import date, datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class TeeTimeStatus:
    AVAILABLE = "AVAILABLE"      # 예약 가능
    LOCKED = "LOCKED"            # 예약 처리 중 (임시 확보)
    CONFIRMED = "CONFIRMED"      # 예약 확정
    CHECKED_IN = "CHECKED_IN"    # 내장 체크인 (프런트 도착)
    COMPLETED = "COMPLETED"      # 라운드 완료 (정산)
    NO_SHOW = "NO_SHOW"          # 노쇼


class ReservationStatus:
    LOCKED = "LOCKED"
    CONFIRMED = "CONFIRMED"
    CHECKED_IN = "CHECKED_IN"
    COMPLETED = "COMPLETED"
    NO_SHOW = "NO_SHOW"
    CANCELLED = "CANCELLED"


class DayType:
    WEEKDAY = "WEEKDAY"
    WEEKEND = "WEEKEND"


# ------------------------------------------------------------------ 기준정보
class Course(Base):
    """9홀 코스 4개(연·암·공·대). 18홀 라운드 = 출발 코스 9홀 + 짝 코스(next_course) 9홀.
    예) 연 → 암, 암 → 연, 공 → 대, 대 → 공. 네 코스의 1번 홀에서 동시에 티오프합니다."""
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)   # YEON / AM / GONG / DAE
    name: Mapped[str] = mapped_column(String(50), nullable=False)                # 연 / 암 / 공 / 대
    holes: Mapped[int] = mapped_column(Integer, default=9, nullable=False)
    par: Mapped[int] = mapped_column(Integer, default=36, nullable=False)
    next_course_id: Mapped[Optional[int]] = mapped_column(ForeignKey("courses.id"), nullable=True)  # 후반 9홀
    green_fee_adjust: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 루트별 그린피 가감(1인)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    tee_times: Mapped[list["TeeTime"]] = relationship(back_populates="course")
    next_course: Mapped[Optional["Course"]] = relationship(remote_side="Course.id", lazy="joined", join_depth=1)


class RoundPart(Base):
    """부(部) 운영 시간대: 1부(오전), 2부(오후), 3부(야간)."""
    __tablename__ = "round_parts"

    part_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    first_tee: Mapped[str] = mapped_column(String(5), nullable=False)  # 첫 티오프 "HH:MM"
    last_tee: Mapped[str] = mapped_column(String(5), nullable=False)   # 마지막 티오프 "HH:MM"


class GreenFeeRule(Base):
    """시간대별 차등 그린피 (요일 구분 × 부 × 시간 구간 → 1인 요금)."""
    __tablename__ = "green_fee_rules"
    __table_args__ = (Index("ix_fee_rule_lookup", "day_type", "part_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day_type: Mapped[str] = mapped_column(String(10), nullable=False)   # WEEKDAY / WEEKEND
    part_no: Mapped[int] = mapped_column(ForeignKey("round_parts.part_no"), nullable=False)
    time_from: Mapped[str] = mapped_column(String(5), nullable=False)   # 포함
    time_to: Mapped[str] = mapped_column(String(5), nullable=False)     # 포함
    label: Mapped[str] = mapped_column(String(30), nullable=False)
    price_per_player: Mapped[int] = mapped_column(Integer, nullable=False)


class Caddie(Base):
    """캐디 기준정보. 체크인 시 해당 시간에 라운드 중이 아닌 캐디를 순번대로 배정합니다."""
    __tablename__ = "caddies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    caddie_no: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)   # 캐디 번호
    name: Mapped[str] = mapped_column(String(30), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# ------------------------------------------------------------------ 운영 데이터
class TeeTime(Base):
    __tablename__ = "tee_times"
    __table_args__ = (
        UniqueConstraint("course_id", "play_date", "tee_off", name="uq_tee_time_slot"),
        Index("ix_tee_times_date_course_part", "play_date", "course_id", "part_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id"), nullable=False)
    play_date: Mapped[date] = mapped_column(Date, nullable=False)
    part_no: Mapped[int] = mapped_column(ForeignKey("round_parts.part_no"), nullable=False)
    tee_off: Mapped[str] = mapped_column(String(5), nullable=False)  # 티오프 "HH:MM"
    max_players: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    fee_label: Mapped[str] = mapped_column(String(30), nullable=False)
    price_per_player: Mapped[int] = mapped_column(Integer, nullable=False)  # 오픈 시점 그린피 확정 저장
    status: Mapped[str] = mapped_column(String(20), default=TeeTimeStatus.AVAILABLE, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 낙관적 잠금용
    hold_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 대기 예약: 취소로 빈 티를 대기 1순위 고객에게 offer_until까지 우선 제공 (그동안 다른 고객은 예약 불가)
    offer_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    offer_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    course: Mapped[Course] = relationship(back_populates="tee_times")
    part: Mapped[RoundPart] = relationship()
    reservations: Mapped[list["Reservation"]] = relationship(back_populates="tee_time")


class Reservation(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tee_time_id: Mapped[int] = mapped_column(ForeignKey("tee_times.id"), nullable=False, index=True)
    customer_name: Mapped[str] = mapped_column(String(50), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)   # 예약자 휴대폰 (고객 식별)
    players: Mapped[int] = mapped_column(Integer, nullable=False)
    green_fee: Mapped[int] = mapped_column(Integer, nullable=False)     # 그린피 합계 (1인 요금 × 인원)
    cart_fee: Mapped[int] = mapped_column(Integer, nullable=False)      # 카트비 (팀당)
    caddie_fee: Mapped[int] = mapped_column(Integer, nullable=False)    # 캐디피 (팀당, 현장 지급)
    total_price: Mapped[int] = mapped_column(Integer, nullable=False)   # 고객 예상 결제액
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    hold_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    checked_in_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    no_show_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    hold_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)   # DynamoDB 선점 잠금 토큰
    reminded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 전날 리마인드 발송 시각
    caddie_id: Mapped[Optional[int]] = mapped_column(ForeignKey("caddies.id"), nullable=True)  # 체크인 시 배정
    cart_no: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)                     # 체크인 시 배정

    tee_time: Mapped[TeeTime] = relationship(back_populates="reservations")
    caddie: Mapped[Optional["Caddie"]] = relationship()
    members: Mapped[list["ReservationMember"]] = relationship(
        back_populates="reservation", order_by="ReservationMember.seq", cascade="all, delete-orphan")
    charges: Mapped[list["Charge"]] = relationship(back_populates="reservation", order_by="Charge.id",
                                                   cascade="all, delete-orphan")
    payments: Mapped[list["Payment"]] = relationship(back_populates="reservation", order_by="Payment.id",
                                                     cascade="all, delete-orphan")


# ------------------------------------------------------------------ 팀원 · 정산 (프런트/그늘집 POS)
class ReservationMember(Base):
    """팀 구성원 (내장객). seq 1 = 예약자(대표). 체크인 시 락커 번호를 배정하고 부대 매출을 락커 번호로 답니다."""
    __tablename__ = "reservation_members"
    __table_args__ = (UniqueConstraint("reservation_id", "seq", name="uq_member_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    is_booker: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    locker_no: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    checked_in_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 개인 도착(내장) 시각
    member_type: Mapped[str] = mapped_column(String(10), default="GUEST", nullable=False)  # GUEST/MEMBER/FAMILY/LOCAL
    is_join: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # 조인(다른 일행) → 개별 정산

    reservation: Mapped[Reservation] = relationship(back_populates="members")


class ChargeCategory:
    GREEN_FEE = "GREEN_FEE"    # 그린피 (1인)
    CART_FEE = "CART_FEE"      # 카트비 (팀 요금을 인원수로 나눠 부과)
    FNB = "FNB"                # 식음료 (그늘집·클럽하우스)
    PRO_SHOP = "PRO_SHOP"      # 프로숍 (공·장갑 등)
    RENTAL = "RENTAL"          # 대여 (클럽·우산 등)
    PENALTY = "PENALTY"        # 위약금 (노쇼 / 기한 지난 예약 취소)
    ETC = "ETC"


class Charge(Base):
    """매출 전표. member_id가 없으면 팀 공동 부과(정산 시 인원수로 균등 분배)."""
    __tablename__ = "charges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"), nullable=False, index=True)
    member_id: Mapped[Optional[int]] = mapped_column(ForeignKey("reservation_members.id"), nullable=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    outlet: Mapped[str] = mapped_column(String(20), nullable=False)       # FRONT / SNACK_OUT / SNACK_IN / ...
    item: Mapped[str] = mapped_column(String(60), nullable=False)
    qty: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    unit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    voided: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)   # 처리 직원 (자동 발행은 비움)

    reservation: Mapped[Reservation] = relationship(back_populates="charges")
    member: Mapped[Optional[ReservationMember]] = relationship()


class PaymentMethod:
    CARD = "CARD"
    CASH = "CASH"
    TRANSFER = "TRANSFER"


class Payment(Base):
    """수납. member_id가 있으면 개인 결제, 없으면 대표 일괄 결제(남은 잔액에 순서대로 충당)."""
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"), nullable=False, index=True)
    member_id: Mapped[Optional[int]] = mapped_column(ForeignKey("reservation_members.id"), nullable=True)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    memo: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    approval_no: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)   # 카드 승인번호 (VAN)
    installment: Mapped[int] = mapped_column(Integer, default=0, nullable=False)     # 할부 개월 (0 = 일시불)
    cash_receipt: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)   # 현금영수증 (구분:번호)
    voided: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)

    reservation: Mapped[Reservation] = relationship(back_populates="payments")
    member: Mapped[Optional[ReservationMember]] = relationship()


class Staff(Base):
    """직원 계정. role: MANAGER(지배인, 전체) / FRONT(프런트) / POS(그늘집·식당). PIN은 PBKDF2 해시로 저장."""
    __tablename__ = "staff"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    login_id: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(30), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    pin_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class DailyClosing(Base):
    """일 마감. 마감된 영업일(라운드 날짜)에는 전표·수납을 더 추가할 수 없습니다."""
    __tablename__ = "daily_closings"

    play_date: Mapped[date] = mapped_column(Date, primary_key=True)
    closed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)


class ScorecardStatus:
    UPLOADING = "UPLOADING"        # Presigned URL 발급, 업로드 대기
    PROCESSING = "PROCESSING"      # S3 업로드 완료, OCR 진행 중
    PARSED = "PARSED"              # 18홀 인식 성공
    PARSED_PARTIAL = "PARSED_PARTIAL"
    PARSED_DUMMY = "PARSED_DUMMY"  # 로컬 더미
    FAILED = "FAILED"


class Scorecard(Base):
    __tablename__ = "scorecards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reservation_id: Mapped[Optional[int]] = mapped_column(ForeignKey("reservations.id"), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)   # 올린 고객 휴대폰
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    file_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)  # 미사용(호환), URL은 조회 시 생성
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    ocr_status: Mapped[str] = mapped_column(String(20), nullable=False)
    total_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    parsed_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Notification(Base):
    """발송 알림 기록. API와 Lambda가 같은 테이블에 남겨 관리자 화면에서 함께 확인합니다."""
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)   # local-log / sns
    source: Mapped[str] = mapped_column(String(50), nullable=False)    # api / booking_worker / ...
    event: Mapped[str] = mapped_column(String(50), nullable=False)
    recipient: Mapped[str] = mapped_column(String(120), nullable=False)   # 가린 휴대폰 번호 (010-****-5678) / 운영팀
    subject: Mapped[str] = mapped_column(String(120), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)   # SNS → notify_worker 수신 시각
    delivered_by: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)      # notify_worker / local
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False, index=True)


class CloudEvent(Base):
    """'클라우드 흐름' 패널 기록: API 서버와 Lambda가 처리 단계마다 남기는 이벤트 (같은 RDS를 공유하므로 한 화면에 모임)."""
    __tablename__ = "cloud_events"
    __table_args__ = {"sqlite_autoincrement": True}   # 비운 뒤에도 id가 다시 1부터 시작하지 않게 (패널이 id로 이어 받음)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)   # 발생 시각 (epoch ms)
    flow: Mapped[str] = mapped_column(String(20), nullable=False)      # query / booking / score / ops
    node: Mapped[str] = mapped_column(String(30), nullable=False)      # api / cache / lock / db / queue / ...
    service: Mapped[str] = mapped_column(String(40), nullable=False)   # 화면 표시용 서비스 이름 (DynamoDB, SQS ...)
    action: Mapped[str] = mapped_column(String(255), nullable=False)
    ref: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)      # 예약 #12, 스코어카드 #3 ...
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="ok")   # ok / reject / error
    origin: Mapped[str] = mapped_column(String(80), nullable=False)    # 처리한 곳: EC2 인스턴스(AZ) 또는 Lambda 이름
    ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 이 단계에 걸린 시간


class Customer(Base):
    """온라인 예약 고객 (비회원 예약 비밀번호). 휴대폰 번호 1개 = 고객 1명.
    비밀번호(숫자 4자리)는 처음 온라인 예약할 때 정하고, 잊으면 프런트에서 본인 확인 후 다시 정함.
    연속 실패 PIN_MAX_FAILS번이면 PIN_LOCK_MINUTES분 잠금 (서버 여러 대여도 DB에 기록되어 공유)."""
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    pin_hash: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    pin_set_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class WaitlistStatus:
    WAITING = "WAITING"        # 대기 중
    OFFERED = "OFFERED"        # 자리가 나서 우선 예약 기회 제공 중 (offer_until까지)
    BOOKED = "BOOKED"          # 대기 → 예약 완료
    EXPIRED = "EXPIRED"        # 제공 시간 안에 예약하지 않음 → 다음 대기자에게
    CANCELLED = "CANCELLED"    # 고객이 대기 취소


class Waitlist(Base):
    """대기 예약. 예약이 찬 티타임에 대기 → 취소가 나면 1순위에게 문자 + 일정 시간 우선 예약."""
    __tablename__ = "waitlist"
    __table_args__ = (Index("ix_waitlist_tee_status", "tee_time_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tee_time_id: Mapped[int] = mapped_column(ForeignKey("tee_times.id"), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    customer_name: Mapped[str] = mapped_column(String(50), nullable=False)
    players: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default=WaitlistStatus.WAITING, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    offered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    offer_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    reservation_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # 대기에서 예약된 번호

    tee_time: Mapped[TeeTime] = relationship()


class AuditLog(Base):
    """직원 작업 기록: 돈·상태를 되돌리는 작업(환불, 전표·예약 취소, 내장·퇴장·노쇼 취소, 위약금 면제, 일 마감/취소,
    고객 비밀번호 재설정)을 누가 언제 했는지 남김. 수정·삭제 API는 없음."""
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False, index=True)
    staff_name: Mapped[str] = mapped_column(String(30), nullable=False)
    staff_role: Mapped[str] = mapped_column(String(10), nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    reservation_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    play_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    amount: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    detail: Mapped[str] = mapped_column(String(255), nullable=False, default="")
