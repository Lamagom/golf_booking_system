"""FastAPI 진입점. 실행: uvicorn app.main:app --reload"""
import logging
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session


from . import auth, cloudtrace, customers, frontdesk, services, waitlist
from .adapters import get_lock, get_queue
from .config import FRONTEND_DIR, UPLOAD_DIR, mask_url, settings
from .database import DATABASE_URL, SessionLocal, engine, get_db, ping
from .schemas import (AdminCancelRequest, AssignRequest, BatchRequest, ChargeRequest, CheckInRequest, CloseRequest,
                      CustomerLogin, CustomerPinReset, LoginRequest, WaitlistRequest,
                      MemberAdd, MemberUpdate, MoveRequest, OpenTeeTimesRequest, PaymentRequest, PhoneBookingRequest,
                      ReservationRequest, ScorecardUploadRequest, SplitRequest)
from .instance import served_by
from .seed import init_db
from .models import Charge, Payment
from .services import BookingError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("golf")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log.info("DB 연결 대상: %s", mask_url(DATABASE_URL))
    log.info("어댑터: %s", services.backends())
    if settings.SEED_ON_STARTUP:
        result = init_db(reset=False, seed_if_empty=True)
        if result["seeded"]:
            log.info("더미 데이터 생성: %s", result)
    else:
        log.info("SEED_ON_STARTUP=false: DB 초기화는 배포 시 리더 인스턴스가 수행 (deploy/eb/initdb.sh)")
    if settings.STAFF_AUTH:
        auth.secret()  # 시작할 때 서명 키를 읽어 설정 오류를 바로 드러냄
    log.info("처리 서버: %s", served_by()["label"])
    services.register_local_consumers(SessionLocal)  # 로컬 큐일 때만 (AWS는 Lambda가 소비)
    get_queue().start()
    yield
    get_queue().stop()


app = FastAPI(title=f"{settings.CLUB_NAME} 골프장 운영 API", version="4.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["X-Cache", "X-Response-Time-ms", "X-Served-By"])


@app.exception_handler(BookingError)
async def booking_error_handler(_request: Request, exc: BookingError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code})


@app.middleware("http")
async def timing(request: Request, call_next):
    start = time.perf_counter()
    buf: list = []                       # 이 요청이 남긴 클라우드 흐름 기록 (응답 후 한 번에 저장)
    token = cloudtrace._buf.set(buf)
    try:
        response = await call_next(request)
    finally:
        cloudtrace._buf.reset(token)
        if buf:
            await run_in_threadpool(cloudtrace._write, buf)
    response.headers["X-Response-Time-ms"] = f"{(time.perf_counter() - start) * 1000:.1f}"
    response.headers["X-Served-By"] = served_by()["label"]   # ALB가 어느 AZ의 서버로 보냈는지
    return response


# ------------------------------------------------------------------ 공통
@app.get("/api/health")
def health():
    """ALB 대상 그룹 헬스 체크 경로. DB 연결까지 확인하며 실패 시 503."""
    try:
        ping()
        db_ok = True
    except Exception:
        log.exception("DB ping 실패")
        db_ok = False
    body = {"status": "ok" if db_ok else "degraded", "env": settings.APP_ENV, "database": engine.dialect.name,
            "db_connected": db_ok, "adapters": services.backends(), "served_by": served_by()}
    return body if db_ok else JSONResponse(status_code=503, content=body)


@app.get("/api/meta")
def get_meta(db: Session = Depends(get_db)):
    """기준정보: 코스(연·암·공·대, 18홀 루트), 부(1~3부), 시간대별 그린피, 운영 정책, POS 메뉴, 파이프라인 구성."""
    return services.get_meta(db)


@app.get("/api/tee-times")
def get_tee_times(response: Response, play_date: date = Query(default_factory=date.today),
                  course_id: Optional[int] = None, part_no: Optional[int] = Query(default=None, ge=1, le=3),
                  db: Session = Depends(get_db)):
    """티타임 조회 (캐시 적용). 응답 헤더 X-Cache: HIT | MISS"""
    rows, hit = services.list_tee_times(db, play_date, course_id, part_no)
    response.headers["X-Cache"] = "HIT" if hit else "MISS"
    return rows


# ------------------------------------------------------------------ 고객: 로그인 (휴대폰 번호 + 예약 비밀번호)
def customer(x_customer_token: Optional[str] = Header(default=None)) -> dict:
    """고객 본인 확인: X-Customer-Token (POST /api/customer/login 또는 예약 응답으로 받음, 기본 60분)."""
    return customers.read_token(x_customer_token)


@app.post("/api/customer/login")
def customer_login(body: CustomerLogin, db: Session = Depends(get_db)):
    """휴대폰 번호 + 예약 비밀번호 → 고객 토큰. 5번 틀리면 10분 잠금."""
    return customers.login(db, body.phone, body.pin)


# ------------------------------------------------------------------ 고객: 예약
@app.post("/api/reservations", status_code=202)
def request_reservation(body: ReservationRequest, db: Session = Depends(get_db),
                        x_customer_token: Optional[str] = Header(default=None)):
    """예약 요청: 본인 확인(비밀번호 또는 고객 토큰) → 1인 한도 → 선점 잠금 → LOCKED → 확정 메시지 발행.
    202 응답 후 워커가 CONFIRMED로 확정. 응답의 customer_token으로 진행 상태·취소를 확인합니다."""
    if x_customer_token:
        c = customers.by_token(db, x_customer_token)
    else:
        if not body.phone or not body.pin:
            raise BookingError(400, "휴대폰 번호와 예약 비밀번호(숫자 4자리)를 입력하세요.", "PIN_REQUIRED")
        c = customers.for_booking(db, body.phone, body.pin, body.customer_name)
    body.phone = c.phone
    # 같은 고객의 동시 요청을 한 줄로 세워 한도 검사가 새지 않게 (DynamoDB 조건부 쓰기, 로컬은 메모리 잠금)
    lock, key = get_lock(), f"customer:{c.phone}"
    token = lock.acquire(key, 10)
    if token is None:
        raise BookingError(409, "같은 번호로 다른 예약을 처리하는 중입니다. 잠시 후 다시 시도하세요.", "BUSY")
    try:
        customers.check_limits(db, c.phone, body.tee_time_id)
        data = services.request_reservation(db, body)
    finally:
        lock.release(key, token)
    return {**data, "customer_token": customers.issue_token(c)["token"]}


@app.get("/api/reservations/{reservation_id}")
def get_reservation(reservation_id: int, db: Session = Depends(get_db), me: dict = Depends(customer)):
    """예약 상태 조회 (비동기 확정 진행 확인용 폴링). 본인 예약만."""
    return services.get_reservation(db, reservation_id, me["phone"])


@app.post("/api/reservations/{reservation_id}/confirm")
def confirm_reservation(reservation_id: int, db: Session = Depends(get_db), me: dict = Depends(customer)):
    """수동 확정 (워커 장애 시 대체 경로): LOCKED → CONFIRMED."""
    return services.confirm_reservation(db, reservation_id, me["phone"])


@app.post("/api/reservations/{reservation_id}/cancel")
def cancel_reservation(reservation_id: int, db: Session = Depends(get_db), me: dict = Depends(customer)):
    """예약 취소: LOCKED/CONFIRMED → CANCELLED (기한이 지나면 위약금). 빈 티는 대기 1순위에게."""
    return services.cancel_reservation(db, reservation_id, me["phone"])


@app.get("/api/reservations")
def my_reservations(db: Session = Depends(get_db), me: dict = Depends(customer)):
    return services.list_reservations(db, phone=me["phone"])


# ------------------------------------------------------------------ 고객: 대기 예약
@app.post("/api/waitlist", status_code=201)
def join_waitlist(body: WaitlistRequest, db: Session = Depends(get_db), x_customer_token: Optional[str] = Header(default=None)):
    """예약이 찬 티타임에 대기. 취소가 나면 1순위에게 문자 + 우선 예약 시간."""
    c = customers.by_token(db, x_customer_token)
    customers.check_limits(db, c.phone, body.tee_time_id)  # 예약 못 할 대기는 처음부터 막음
    return waitlist.join(db, c.phone, c.name, body.tee_time_id, body.players)


@app.get("/api/waitlist")
def my_waitlist(db: Session = Depends(get_db), me: dict = Depends(customer)):
    return waitlist.list_for(db, me["phone"])


@app.post("/api/waitlist/{waitlist_id}/cancel")
def cancel_waitlist(waitlist_id: int, db: Session = Depends(get_db), me: dict = Depends(customer)):
    return waitlist.cancel(db, me["phone"], waitlist_id)


# ------------------------------------------------------------------ 고객: 스코어카드
@app.post("/api/scorecards/upload-url", status_code=201)
def scorecard_upload_url(body: ScorecardUploadRequest, db: Session = Depends(get_db), me: dict = Depends(customer)):
    """S3 Presigned POST 발급. 브라우저가 S3에 직접 업로드 → S3 이벤트 → score_ocr_worker."""
    return services.create_scorecard_upload(db, me["phone"], body.reservation_id, body.filename,
                                            body.content_type, body.size)


@app.post("/api/local-s3/upload", status_code=204)
def local_s3_upload(key: str = Form(...), content_type: str = Form(..., alias="Content-Type"),
                    file: UploadFile = File(...), db: Session = Depends(get_db)):
    """로컬 전용 S3 흉내: Presigned POST와 같은 폼 형식으로 받아 저장하고 업로드 이벤트를 발행."""
    if settings.STORAGE_BACKEND != "local":
        raise BookingError(404, "로컬 스토리지 모드가 아닙니다.", "NOT_LOCAL")
    data = file.file.read(settings.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    services.local_upload_received(db, key, content_type, data)
    return Response(status_code=204)


@app.post("/api/scorecards", status_code=201)
def upload_scorecard(reservation_id: Optional[int] = Form(None), file: UploadFile = File(...),
                     db: Session = Depends(get_db), me: dict = Depends(customer)):
    """서버 경유 업로드 (호환용, 동기 처리)."""
    data = file.file.read(settings.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    return services.upload_scorecard(db, me["phone"], reservation_id, file.filename or "scorecard",
                                     file.content_type or "", data)


@app.get("/api/scorecards/{scorecard_id}")
def get_scorecard(scorecard_id: int, db: Session = Depends(get_db), me: dict = Depends(customer)):
    return services.get_scorecard(db, scorecard_id, me["phone"])


@app.get("/api/scorecards")
def my_scorecards(db: Session = Depends(get_db), me: dict = Depends(customer)):
    return services.list_scorecards(db, me["phone"])


# ------------------------------------------------------------------ 직원 로그인
# 권한: ALL = 지배인·프런트·그늘집 / FRONT = 지배인·프런트 / MANAGER = 지배인 (app/auth.py)
@app.post("/api/admin/login")
def admin_login(body: LoginRequest, db: Session = Depends(get_db)):
    """직원 로그인 → Bearer 토큰 (기본 12시간)."""
    return auth.login(db, body.login_id, body.pin)


@app.get("/api/admin/me")
def admin_me(staff: dict = auth.require(*auth.ALL)):
    return staff


# ------------------------------------------------------------------ 관리자
@app.post("/api/admin/tee-times/open", status_code=201)
def open_tee_times(body: OpenTeeTimesRequest, db: Session = Depends(get_db), _s: dict = auth.require(*auth.MANAGER)):
    return services.open_tee_times(db, body)


@app.get("/api/admin/reservations")
def admin_reservations(play_date: Optional[date] = None, status: Optional[str] = None,
                       db: Session = Depends(get_db), _s: dict = auth.require(*auth.ALL)):
    return services.list_reservations(db, play_date=play_date, status=status or None)


@app.post("/api/admin/reservations", status_code=202)
def admin_phone_booking(body: PhoneBookingRequest, db: Session = Depends(get_db),
                        _s: dict = auth.require(*auth.FRONT)):
    """전화·현장 예약 (회원 구분 지정). 고객 웹과 같은 선점 잠금 → 큐 → 워커 확정."""
    return frontdesk.phone_booking(db, body.tee_time_id, body.customer_name, body.phone, body.players,
                                   body.companions, body.member_types)


@app.post("/api/admin/reservations/{reservation_id}/check-in")
def admin_check_in(reservation_id: int, body: Optional[CheckInRequest] = None, db: Session = Depends(get_db),
                   _s: dict = auth.require(*auth.FRONT)):
    """내장 체크인: CONFIRMED → CHECKED_IN. member_ids를 주면 먼저 온 팀원만 락커 배정."""
    return services.check_in(db, reservation_id, body.member_ids if body else None)


@app.post("/api/admin/reservations/{reservation_id}/complete")
def admin_complete(reservation_id: int, db: Session = Depends(get_db), _s: dict = auth.require(*auth.FRONT)):
    """라운드 완료(퇴장): CHECKED_IN → COMPLETED (팀 잔액 0 필요)."""
    return services.complete_round(db, reservation_id)


@app.post("/api/admin/reservations/{reservation_id}/undo-check-in")
def admin_undo_check_in(reservation_id: int, db: Session = Depends(get_db), staff: dict = auth.require(*auth.FRONT)):
    """내장 취소: CHECKED_IN → CONFIRMED (락커·카트·캐디 반납, 자동 전표 삭제). 부대 매출·결제가 있으면 거절."""
    frontdesk.undo_check_in(db, reservation_id)
    frontdesk.audit(db, staff, "UNDO_CHECK_IN", reservation_id, detail="락커·카트·캐디 반납, 그린피·카트비 전표 삭제")
    return frontdesk.reservation_detail(db, reservation_id)


@app.post("/api/admin/reservations/{reservation_id}/undo-complete")
def admin_undo_complete(reservation_id: int, db: Session = Depends(get_db), staff: dict = auth.require(*auth.MANAGER)):
    """퇴장 취소(지배인): COMPLETED → CHECKED_IN. 일 마감 전만."""
    frontdesk.undo_complete(db, reservation_id)
    frontdesk.audit(db, staff, "UNDO_COMPLETE", reservation_id, detail="퇴장 → 라운드 중")
    return frontdesk.reservation_detail(db, reservation_id)


@app.post("/api/admin/reservations/{reservation_id}/no-show")
def admin_no_show(reservation_id: int, db: Session = Depends(get_db), staff: dict = auth.require(*auth.FRONT)):
    data = services.mark_no_show(db, reservation_id)
    frontdesk.audit(db, staff, "NO_SHOW", reservation_id, amount=data.get("penalty"), detail="노쇼 위약금 부과")
    return data


@app.post("/api/admin/reservations/{reservation_id}/undo-no-show")
def admin_undo_no_show(reservation_id: int, db: Session = Depends(get_db), staff: dict = auth.require(*auth.MANAGER)):
    """노쇼 취소(지배인): NO_SHOW → CONFIRMED, 위약금 전표 취소. 늦게 온 팀은 이어서 체크인."""
    data = frontdesk.undo_no_show(db, reservation_id)
    waived = sum(c["amount"] for c in data["charges"] if c["category"] == "PENALTY" and c["voided"])
    frontdesk.audit(db, staff, "UNDO_NO_SHOW", reservation_id, amount=waived, detail="노쇼 위약금 전표 취소")
    return frontdesk.reservation_detail(db, reservation_id)


@app.post("/api/admin/reservations/{reservation_id}/cancel")
def admin_cancel(reservation_id: int, body: Optional[AdminCancelRequest] = None, db: Session = Depends(get_db),
                 staff: dict = auth.require(*auth.FRONT)):
    """예약 취소. 무료 취소 기한이 지난 확정 예약은 위약금 전표가 남음. 위약금 면제는 지배인만."""
    waive = bool(body and body.waive_penalty)
    if waive and staff["role"] != "MANAGER":
        raise BookingError(403, "위약금 면제는 지배인 권한입니다.", "FORBIDDEN")
    preview = services.cancel_penalty(services._get_reservation(db, reservation_id))
    data = services.cancel_reservation(db, reservation_id, None, by_admin=True, waive=waive)
    if waive and preview["amount"]:
        frontdesk.audit(db, staff, "CANCEL_WAIVED", reservation_id, amount=preview["amount"],
                        detail=f"{preview['label']} 위약금 면제")
    else:
        frontdesk.audit(db, staff, "CANCEL", reservation_id, amount=data.get("penalty") or None,
                        detail=preview["label"] if data.get("penalty") else "위약금 없음")
    return data


@app.post("/api/admin/reservations/{reservation_id}/move")
def admin_move(reservation_id: int, body: MoveRequest, db: Session = Depends(get_db),
               staff: dict = auth.require(*auth.FRONT)):
    """티 이동: 빈 티로 옮기고 원래 티는 다시 판매 가능 (대기가 있으면 대기 1순위에게)."""
    before = services._get_reservation(db, reservation_id).tee_time.tee_off
    data = frontdesk.move_tee(db, reservation_id, body.tee_time_id)
    frontdesk.audit(db, staff, "MOVE_TEE", reservation_id, detail=f"{before} → {data['tee_off']} {data['route']}")
    return frontdesk.reservation_detail(db, reservation_id)


# ------------------------------------------------------------------ 관리자: 프런트·POS·정산
@app.get("/api/admin/search")
def admin_search(q: str = Query(min_length=1, max_length=40), play_date: date = Query(default_factory=date.today),
                 db: Session = Depends(get_db), _s: dict = auth.require(*auth.ALL)):
    """통합 검색: 이름 · 연락처(4자리 이상) · 락커 번호(영업일) · 예약번호(#123)."""
    return frontdesk.search(db, q, play_date)


@app.get("/api/admin/tee-sheet")
def admin_tee_sheet(play_date: date = Query(default_factory=date.today), db: Session = Depends(get_db),
                    _s: dict = auth.require(*auth.ALL)):
    """예약 현황판: 시간 × 4개 루트 격자, 칸마다 팀 요약(대표·인원·도착·캐디·카트·미정산·조인 가능)."""
    return frontdesk.tee_sheet(db, play_date)


@app.get("/api/admin/reservations/{reservation_id}/detail")
def admin_reservation_detail(reservation_id: int, db: Session = Depends(get_db), _s: dict = auth.require(*auth.ALL)):
    """팀 상세: 팀원·락커·캐디·카트, 매출 전표, 결제, 개인별 정산표."""
    return frontdesk.reservation_detail(db, reservation_id)


@app.put("/api/admin/reservations/{reservation_id}/members/{member_id}")
def admin_update_member(reservation_id: int, member_id: int, body: MemberUpdate, db: Session = Depends(get_db),
                        _s: dict = auth.require(*auth.FRONT)):
    """팀원 이름·연락처·회원 구분·조인 여부 수정 (라운드 중 회원 구분 변경 시 그린피 재계산)."""
    return frontdesk.update_member(db, reservation_id, member_id, body.name, body.phone, body.member_type,
                                   body.is_join)


@app.post("/api/admin/reservations/{reservation_id}/members", status_code=201)
def admin_add_member(reservation_id: int, body: MemberAdd, db: Session = Depends(get_db),
                     _s: dict = auth.require(*auth.FRONT)):
    """현장 인원 추가 · 조인 등록 (그린피·카트비 1/N 재계산)."""
    return frontdesk.add_member(db, reservation_id, body.name, body.phone, body.member_type, body.is_join,
                                body.arrive)


@app.delete("/api/admin/reservations/{reservation_id}/members/{member_id}")
def admin_remove_member(reservation_id: int, member_id: int, db: Session = Depends(get_db),
                        _s: dict = auth.require(*auth.FRONT)):
    """현장 불참 처리 (최소 인원 이상, 부대 매출·결제가 없는 동반자만)."""
    return frontdesk.remove_member(db, reservation_id, member_id)


@app.post("/api/admin/reservations/{reservation_id}/members/{member_id}/arrive")
def admin_arrive(reservation_id: int, member_id: int, db: Session = Depends(get_db),
                 _s: dict = auth.require(*auth.FRONT)):
    """팀원 개별 도착 (첫 도착이면 팀 체크인, 이후는 락커만 배정)."""
    return frontdesk.arrive_member(db, reservation_id, member_id)


@app.post("/api/admin/reservations/{reservation_id}/members/{member_id}/cancel-arrival")
def admin_cancel_arrival(reservation_id: int, member_id: int, db: Session = Depends(get_db),
                         staff: dict = auth.require(*auth.FRONT)):
    """팀원 도착 취소 (락커 반납). 마지막 도착자면 팀 내장 취소."""
    data = frontdesk.cancel_arrival(db, reservation_id, member_id)
    name = next((m["name"] for m in data["members"] if m["id"] == member_id), str(member_id))
    frontdesk.audit(db, staff, "CANCEL_ARRIVAL", reservation_id, detail=f"{name} 도착 취소 (락커 반납)")
    return frontdesk.reservation_detail(db, reservation_id)


@app.post("/api/admin/reservations/{reservation_id}/assign")
def admin_assign(reservation_id: int, body: AssignRequest, db: Session = Depends(get_db),
                 _s: dict = auth.require(*auth.FRONT)):
    """캐디·카트 수동 배정 (체크인 시 자동 배정됨)."""
    return frontdesk.assign_resources(db, reservation_id, body.caddie_id, body.cart_no)


@app.get("/api/admin/caddies")
def admin_caddies(play_date: date = Query(default_factory=date.today), db: Session = Depends(get_db),
                  _s: dict = auth.require(*auth.ALL)):
    return frontdesk.list_caddies(db, play_date)


@app.get("/api/admin/lockers/{locker_no}")
def admin_find_locker(locker_no: int, play_date: date = Query(default_factory=date.today),
                      db: Session = Depends(get_db), _s: dict = auth.require(*auth.ALL)):
    """POS: 락커 번호 → 내장객·팀 조회."""
    return frontdesk.find_locker(db, play_date, locker_no)


@app.post("/api/admin/reservations/{reservation_id}/charges", status_code=201)
def admin_add_charge(reservation_id: int, body: ChargeRequest, db: Session = Depends(get_db),
                     staff: dict = auth.require(*auth.ALL)):
    """POS 전표 (그늘집·식당·프로숍). member_id 없으면 팀 공동."""
    return frontdesk.add_charge(db, reservation_id, body.member_id, body.menu_code, body.item, body.qty,
                                body.unit_price, body.outlet, body.category, staff)


@app.post("/api/admin/charges/{charge_id}/void")
def admin_void_charge(charge_id: int, db: Session = Depends(get_db), staff: dict = auth.require(*auth.ALL)):
    """전표 취소 (그늘집 권한은 본인 입력 전표만)."""
    c = db.get(Charge, charge_id)
    info = (c.reservation_id, c.amount, c.item) if c else None
    data = frontdesk.void_charge(db, charge_id, staff)
    if info:
        frontdesk.audit(db, staff, "VOID_CHARGE", info[0], amount=info[1], detail=info[2])
    return frontdesk.reservation_detail(db, data["id"])


@app.post("/api/admin/reservations/{reservation_id}/payments", status_code=201)
def admin_add_payment(reservation_id: int, body: PaymentRequest, db: Session = Depends(get_db),
                      staff: dict = auth.require(*auth.FRONT)):
    """수납: member_id 있으면 개인 결제, 없으면 대표 일괄. amount 없으면 잔액 전액.
    카드: 승인번호·할부 / 현금·이체: 현금영수증."""
    return frontdesk.add_payment(db, reservation_id, body.member_id, body.method, body.amount, body.memo,
                                 body.approval_no, body.installment, body.cash_receipt_type, body.cash_receipt_no,
                                 staff)


@app.post("/api/admin/reservations/{reservation_id}/payments/split", status_code=201)
def admin_split_payment(reservation_id: int, body: SplitRequest, db: Session = Depends(get_db),
                        staff: dict = auth.require(*auth.FRONT)):
    """1/N 분할 결제: 잔액이 남은 팀원끼리 균등 분할 (mode=own이면 각자 잔액을 한 번에)."""
    return frontdesk.split_payment(db, reservation_id, body.method, body.member_ids, staff, body.mode)


@app.post("/api/admin/payments/{payment_id}/void")
def admin_void_payment(payment_id: int, db: Session = Depends(get_db), staff: dict = auth.require(*auth.MANAGER)):
    """결제 취소(환불): 지배인 권한."""
    p = db.get(Payment, payment_id)
    info = (p.reservation_id, p.amount, p.method, p.approval_no) if p else None
    data = frontdesk.void_payment(db, payment_id)
    if info:
        frontdesk.audit(db, staff, "VOID_PAYMENT", info[0], amount=info[1],
                        detail=f"{info[2]}" + (f" 승인 {info[3]}" if info[3] else ""))
    return frontdesk.reservation_detail(db, data["id"])


@app.get("/api/admin/reservations/{reservation_id}/receipt")
def admin_receipt(reservation_id: int, member_id: Optional[int] = None, db: Session = Depends(get_db),
                  _s: dict = auth.require(*auth.FRONT)):
    """영수증 데이터 (member_id 있으면 개인, 없으면 팀)."""
    return frontdesk.receipt(db, reservation_id, member_id)


@app.get("/api/admin/settlement/daily")
def admin_daily_settlement(play_date: date = Query(default_factory=date.today), db: Session = Depends(get_db),
                           _s: dict = auth.require(*auth.FRONT)):
    """일 정산: 분류·영업장·결제수단별 합계, 라운드 중 팀, 미수금."""
    return frontdesk.daily_settlement(db, play_date)


@app.post("/api/admin/settlement/close")
def admin_close_day(body: CloseRequest, db: Session = Depends(get_db), staff: dict = auth.require(*auth.MANAGER)):
    """일 마감 (라운드 중인 팀이 없어야 함, 지배인 권한). 마감 후 해당 영업일 전표·수납 잠금, 보고서는 S3에 저장."""
    data = frontdesk.close_day(db, body.play_date)
    frontdesk.audit(db, staff, "CLOSE_DAY", play_date=body.play_date, amount=data["sales_total"],
                    detail=f"매출 {data['sales_total']:,} · 수납 {data['collected_total']:,} · 미수 {data['outstanding']:,}")
    return data


@app.post("/api/admin/settlement/reopen")
def admin_reopen_day(body: CloseRequest, db: Session = Depends(get_db), staff: dict = auth.require(*auth.MANAGER)):
    """일 마감 취소 (지배인): 마감 후 발견한 오류를 고칠 수 있게 마감을 풂. 고친 뒤 다시 마감."""
    data = frontdesk.reopen_day(db, body.play_date)
    frontdesk.audit(db, staff, "REOPEN_DAY", play_date=body.play_date, detail="마감 취소 (수정 후 재마감 필요)")
    return data


@app.get("/api/admin/audit")
def admin_audit(play_date: Optional[date] = None, reservation_id: Optional[int] = None,
                limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db),
                _s: dict = auth.require(*auth.MANAGER)):
    """직원 작업 기록 (지배인): 환불·취소·면제·마감 등 돈과 상태를 되돌린 작업."""
    return frontdesk.audit_list(db, play_date, reservation_id, limit)


@app.post("/api/admin/customers/pin")
def admin_customer_pin(body: CustomerPinReset, db: Session = Depends(get_db), staff: dict = auth.require(*auth.FRONT)):
    """고객 예약 비밀번호 설정·재설정 (프런트가 본인 확인 후). 잠금도 풀림."""
    data = customers.set_pin_by_staff(db, body.phone, body.pin, body.name)
    frontdesk.audit(db, staff, "CUSTOMER_PIN", reservation_id=body.reservation_id, detail=f"{data['phone']} 비밀번호 {'설정' if data['created'] else '재설정'}")
    return data


@app.get("/api/admin/stats")
def admin_stats(date_from: Optional[date] = None, date_to: Optional[date] = None, db: Session = Depends(get_db),
                _s: dict = auth.require(*auth.MANAGER)):
    today = date.today()
    return services.sales_stats(db, date_from or today - timedelta(days=7), date_to or today + timedelta(days=7))


@app.get("/api/admin/notifications")
def admin_notifications(limit: int = Query(default=30, ge=1, le=500), db: Session = Depends(get_db),
                        _s: dict = auth.require(*auth.ALL)):
    return services.list_notifications(db, limit)


@app.get("/api/admin/cloud-events")
def admin_cloud_events(after: int = Query(default=0, ge=0), limit: int = Query(default=150, ge=1, le=500),
                       db: Session = Depends(get_db), _s: dict = auth.require(*auth.ALL)):
    """클라우드 흐름 패널: API 서버·Lambda가 남긴 단계별 기록. after(마지막 id) 이후만 받아 1초마다 이어 붙임."""
    return {**cloudtrace.list_events(db, after, limit), "served_by": served_by()["label"],
            "backends": services.backends(), "region": settings.AWS_REGION, "env": settings.APP_ENV}


@app.delete("/api/admin/cloud-events")
def admin_cloud_events_clear(db: Session = Depends(get_db), _s: dict = auth.require(*auth.FRONT)):
    """시연 시작 전 기록 비우기 (지배인·프런트)."""
    return {"deleted": cloudtrace.clear(db)}


@app.get("/api/admin/system")
def admin_system(db: Session = Depends(get_db), _s: dict = auth.require(*auth.ALL)):
    """파이프라인 상태: 어댑터 구성, 큐/DLQ 깊이, 캐시 히트율, 지표 누계."""
    return {**services.system_status(db), "served_by": served_by()}


@app.post("/api/admin/batch/{task}")
def admin_batch(task: str, body: Optional[BatchRequest] = None, db: Session = Depends(get_db),
                _s: dict = auth.require(*auth.MANAGER)):
    """배치 수동 실행 (batch_worker Lambda와 같은 함수). task: open_tee_times | remind_tomorrow |
    auto_no_show | release_holds | all"""
    kwargs = {"days_ahead": body.days_ahead} if task == "open_tee_times" and body and body.days_ahead else {}
    return services.run_batch(db, task, **kwargs)


# ------------------------------------------------------------------ 정적 파일
# /uploads: 로컬 스토리지 모드의 스코어카드 이미지 (S3 모드에서는 Presigned GET URL 사용)
# /       : 프론트엔드 (AWS에서는 S3+CloudFront가 서빙, EC2에서는 SERVE_FRONTEND=false)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
if settings.SERVE_FRONTEND and FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
