"""요청 바디 스키마 (Pydantic v2)."""
from datetime import date
from typing import Optional

from pydantic import BaseModel, Field

from .phone import PHONE_PATTERN


class ReservationRequest(BaseModel):
    tee_time_id: int
    customer_name: str = Field(min_length=1, max_length=50)
    phone: Optional[str] = Field(default=None, pattern=PHONE_PATTERN, max_length=20)   # 예약자 휴대폰
    pin: Optional[str] = Field(default=None, pattern=r"^\d{4}$")   # 예약 비밀번호 (처음이면 이 값으로 설정)
    players: int = Field(default=4, ge=1, le=4)  # 실제 최소 인원은 settings.MIN_PLAYERS로 검사
    companions: list[str] = Field(default_factory=list, max_length=3)  # 동반자 이름 (모르면 비워 두고 체크인 때 입력)
    # 고객 로그인(X-Customer-Token) 상태로 예약하면 phone·pin 대신 토큰으로 본인 확인 (대기 우선권 예약 등)


class PhoneBody(BaseModel):
    phone: str = Field(pattern=PHONE_PATTERN, max_length=20)


class CustomerLogin(BaseModel):
    phone: str = Field(pattern=PHONE_PATTERN, max_length=20)
    pin: str = Field(pattern=r"^\d{4}$")


class CustomerPinReset(BaseModel):          # 프런트: 본인 확인 후 비밀번호 설정
    phone: str = Field(pattern=PHONE_PATTERN, max_length=20)
    pin: str = Field(pattern=r"^\d{4}$")
    name: Optional[str] = Field(default=None, max_length=50)
    reservation_id: Optional[int] = None     # 팀 상세에서 눌렀으면 그 팀 처리 기록에도 남김


class WaitlistRequest(BaseModel):
    tee_time_id: int
    players: int = Field(default=4, ge=1, le=4)


class OpenTeeTimesRequest(BaseModel):
    play_date: date
    course_id: Optional[int] = None                          # None이면 4개 코스(연·암·공·대) 전체
    parts: list[int] = Field(default_factory=lambda: [1, 2, 3], min_length=1)  # 오픈할 부


class ScorecardUploadRequest(BaseModel):
    phone: Optional[str] = Field(default=None, max_length=20)   # 무시 (본인은 고객 토큰으로 확인)
    reservation_id: Optional[int] = None
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(max_length=50)
    size: int = Field(gt=0)


class BatchRequest(BaseModel):
    days_ahead: Optional[int] = Field(default=None, ge=1, le=60)  # open_tee_times 전용


class MemberUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=50)
    phone: Optional[str] = Field(default=None, max_length=20)
    member_type: Optional[str] = Field(default=None, max_length=10)   # GUEST / MEMBER / FAMILY / LOCAL
    is_join: Optional[bool] = None


class MemberAdd(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    phone: Optional[str] = Field(default=None, max_length=20)
    member_type: str = Field(default="GUEST", max_length=10)
    is_join: bool = False                    # 조인(다른 일행): 개별 정산
    arrive: Optional[bool] = None            # 라운드 중 추가면 기본 도착 처리(락커 배정)


class CheckInRequest(BaseModel):
    member_ids: Optional[list[int]] = None   # 먼저 도착한 팀원만 (없으면 전원)


class MoveRequest(BaseModel):
    tee_time_id: int


class PhoneBookingRequest(BaseModel):
    tee_time_id: int
    customer_name: str = Field(min_length=1, max_length=50)
    phone: Optional[str] = Field(default=None, max_length=20)
    players: int = Field(default=4, ge=1, le=4)
    companions: list[str] = Field(default_factory=list, max_length=3)
    member_types: list[str] = Field(default_factory=list, max_length=4)   # 순번별 회원 구분


class LoginRequest(BaseModel):
    login_id: str = Field(min_length=1, max_length=30)
    pin: str = Field(min_length=4, max_length=12)


class AssignRequest(BaseModel):
    caddie_id: Optional[int] = None
    cart_no: Optional[int] = None


class ChargeRequest(BaseModel):
    member_id: Optional[int] = None          # 없으면 팀 공동 (인원수로 분배)
    menu_code: Optional[str] = None          # POS 메뉴 코드 (meta.pos.menu)
    item: Optional[str] = Field(default=None, max_length=60)
    qty: int = Field(default=1, ge=1, le=99)
    unit_price: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    outlet: Optional[str] = None
    category: Optional[str] = None


class PaymentRequest(BaseModel):
    member_id: Optional[int] = None          # 없으면 대표 일괄 결제
    method: str = "CARD"
    amount: Optional[int] = Field(default=None, gt=0, le=100_000_000)  # 없으면 잔액 전액
    memo: Optional[str] = Field(default=None, max_length=100)
    approval_no: Optional[str] = Field(default=None, max_length=20)     # 카드 승인번호 (없으면 모의 VAN 승인)
    installment: int = Field(default=0, ge=0, le=36)                     # 할부 개월 (0 = 일시불)
    cash_receipt_type: Optional[str] = None                              # NONE / INCOME(소득공제) / EXPENSE(지출증빙)
    cash_receipt_no: Optional[str] = Field(default=None, max_length=20)


class SplitRequest(BaseModel):
    method: str = "CARD"
    member_ids: Optional[list[int]] = None   # 없으면 잔액이 남은 팀원끼리
    mode: str = Field(default="even", pattern="^(even|own)$")   # even = 1/N 균등, own = 각자 잔액


class CloseRequest(BaseModel):
    play_date: date


class AdminCancelRequest(BaseModel):
    waive_penalty: bool = False   # 위약금 면제 (지배인: 우천·골프장 사정 등)
