"""DB 테이블 생성, 기준정보(코스·부·그린피·캐디) 등록, 더미 운영 데이터 생성.

연암 CC (운영 방식은 경남 창녕 힐마루CC의 공개 정보를 따름, 이름은 가상):
  힐마루CC처럼 36홀(18홀 2개, 각 파72)을 9홀 단위 4곳에서 동시 출발시키되, 9홀 코스 이름은 연·암·공·대로 붙였습니다.
  18홀 루트: 연→암, 암→연(연암 18홀), 공→대, 대→공(공대 18홀).
  연·암은 회원제 코스로 공개된 비회원 요금을 그대로 받고, 공·대는 1인 2만 원 낮습니다(사용자 지정).

요금 출처 표기: [공개] 회원권 거래 사이트에 게시된 힐마루CC 요금 / [추정] 공개 자료가 없어 비슷한 영남권 골프장 관행으로 정함.
취소 위약금(주중 3일·주말 4일 전까지 무료, 이후 10%/전날 20%/당일 30%)은 공정위 골프장 이용 표준약관(2022) 기준 (config.py).
노쇼 위약금 그린피 50%는 [추정].
1인 예약 한도(같은 날 1팀·주말 월 2팀·남은 예약 4팀)와 대기 예약(티당 3팀·우선권 30분)은 [추정] 국내 골프장 흔한 규칙 (config.py).
"""
import logging
import random
from datetime import date, datetime, timedelta

from sqlalchemy import func, inspect, select

from . import settlement as stl
from .config import settings
from .database import Base, SessionLocal, engine
from .models import (Caddie, Charge, ChargeCategory as CC, Course, Customer, DayType, GreenFeeRule, Payment, Reservation,
                     ReservationStatus as RS, RoundPart, Staff, TeeTime, TeeTimeStatus as TS)
from .passwords import hash_pin
from .services import build_members, fees_for, resolve_green_fee, tee_off_slots

log = logging.getLogger("golf.seed")

# (코드, 이름, 정렬, 후반 코스 코드, 1인 그린피 가감)
# 연·암(회원제) = 요금표 그대로, 공·대 = 1인 2만 원 낮음 → 연·암이 공·대보다 2만 원 비쌈. 정회원 정액 23,000원은 코스와 무관.
COURSES = [("YEON", "연코스", 1, "AM", 0), ("AM", "암코스", 2, "YEON", 0),
           ("GONG", "공코스", 3, "DAE", -20_000), ("DAE", "대코스", 4, "GONG", -20_000)]
PARTS = [(1, "1부", "06:00", "07:59"), (2, "2부", "11:30", "13:29"), (3, "3부(야간)", "17:30", "18:59")]
# (부, 시작, 종료, 라벨, 주중 1인, 주말 1인) — 18홀 비회원, 연·암 코스 기준
# [공개] 비회원 주중 208,000 / 주말 258,000 → 1부 정상·2부 프라임에 적용. 나머지 시간대 할인 폭은 [추정]
FEE_TABLE = [
    (1, "06:00", "06:29", "1부 새벽", 188_000, 238_000),
    (1, "06:30", "07:59", "1부 정상", 208_000, 258_000),
    (2, "11:30", "12:29", "2부 프라임", 208_000, 258_000),
    (2, "12:30", "13:29", "2부 후반", 198_000, 248_000),
    (3, "17:30", "18:59", "3부 야간", 158_000, 198_000),
]
PAST_DAYS, FUTURE_DAYS = 7, 7
ROUND_HOURS = 5  # 18홀 라운드 + 식사 소요 시간 (시드 데이터의 완료 판정용)
SURNAMES = "김이박최정강조윤장임한오서신권황안송류홍"
GIVEN = ["민준", "서연", "도윤", "지우", "하준", "서윤", "예준", "지민", "시우", "하은", "주원", "수아", "지호",
         "지유", "준서", "채원", "현우", "다은", "건우", "예린", "우진", "소율", "선우", "가은", "유준", "윤서"]
CADDIE_COUNT = 48
POS_STAFF = {"SNACK_OUT": "박그늘", "SNACK_IN": "박그늘", "RESTAURANT": "최식당", "PRO_SHOP": "정프로숍"}
MEMBER_TYPE_ODDS = (["GUEST", "MEMBER", "FAMILY", "LOCAL"], [0.82, 0.1, 0.03, 0.05])
DEMO_PHONE = "010-1234-5678"   # 시연용 고객 휴대폰 (고객 화면에서 이 번호로 조회)


def _name(rng: random.Random) -> str:
    return rng.choice(SURNAMES) + rng.choice(GIVEN)


def schema_outdated() -> bool:
    """이전 버전 DB인지 확인: 정산 테이블·코스 짝 컬럼·휴대폰 식별·알림 전달 컬럼이 없거나 코스 코드가 다르면 True."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "courses" not in tables:
        return False
    cols = {c["name"] for c in insp.get_columns("courses")}
    if "next_course_id" not in cols or not {"charges", "payments", "caddies", "staff"} <= tables:
        return True
    member_cols = {c["name"] for c in insp.get_columns("reservation_members")}
    pay_cols = {c["name"] for c in insp.get_columns("payments")}
    res_cols = {c["name"] for c in insp.get_columns("reservations")}
    noti_cols = {c["name"] for c in insp.get_columns("notifications")} if "notifications" in tables else set()
    if "member_type" not in member_cols or "approval_no" not in pay_cols or "phone" not in res_cols \
            or "delivered_at" not in noti_cols:
        return True
    with engine.connect() as conn:
        rows = {(row[0], row[1]) for row in conn.exec_driver_sql("SELECT code, green_fee_adjust FROM courses")}
    return bool(rows) and rows != {(c[0], c[4]) for c in COURSES}


# 기존 테이블에 나중에 추가한 열 (재배포 때 데이터를 지우지 않고 ALTER TABLE ADD COLUMN, SQLite·MySQL 공통)
NEW_COLUMNS = [("tee_times", "offer_phone", "VARCHAR(20)"), ("tee_times", "offer_until", "DATETIME")]


def migrate_columns() -> list[str]:
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    added = []
    with engine.begin() as conn:
        for table, col, ddl in NEW_COLUMNS:
            if table in tables and col not in {c["name"] for c in insp.get_columns(table)}:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl} NULL")
                added.append(f"{table}.{col}")
    if added:
        log.info("DB 열 추가: %s", ", ".join(added))
    return added


def create_tables(reset: bool = False) -> None:
    if reset:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)   # 새 테이블(customers, waitlist, audit_logs)은 여기서 생성
    migrate_columns()


def seed_master(db) -> tuple[list[Course], list[RoundPart], list[GreenFeeRule]]:
    courses = {c: Course(code=c, name=n, holes=9, par=36, sort_order=o, green_fee_adjust=adj)
               for c, n, o, _nx, adj in COURSES}
    db.add_all(courses.values())
    parts = [RoundPart(part_no=p, name=n, first_tee=f, last_tee=l) for p, n, f, l in PARTS]
    db.add_all(parts)
    db.flush()  # 짝 코스·그린피 규칙의 FK보다 먼저 저장
    for c, _n, _o, nx, _adj in COURSES:
        courses[c].next_course_id = courses[nx].id
    rules = []
    for part_no, t_from, t_to, label, weekday, weekend in FEE_TABLE:
        rules.append(GreenFeeRule(day_type=DayType.WEEKDAY, part_no=part_no, time_from=t_from, time_to=t_to,
                                  label=label, price_per_player=weekday))
        rules.append(GreenFeeRule(day_type=DayType.WEEKEND, part_no=part_no, time_from=t_from, time_to=t_to,
                                  label=label, price_per_player=weekend))
    db.add_all(rules)
    rng = random.Random(7)
    db.add_all([Caddie(caddie_no=i, name=_name(rng)) for i in range(1, CADDIE_COUNT + 1)])
    db.flush()
    ordered = sorted(courses.values(), key=lambda c: c.sort_order)
    return ordered, parts, rules


def _post_round(r: Reservation, tt: TeeTime, members, rng: random.Random, at: datetime) -> None:
    """체크인 전표(그린피·카트비) + 그늘집·식당 부대 매출."""
    for m, cart in zip(members, stl.split_even(r.cart_fee, len(members))):
        price = stl.member_green_fee(tt.price_per_player, m.member_type)
        kind = "" if m.member_type == "GUEST" else f" ({stl.MEMBER_TYPES[m.member_type]['label']})"
        r.charges.append(Charge(member=m, category=CC.GREEN_FEE, outlet="FRONT", item=f"그린피 {tt.fee_label}{kind}",
                                qty=1, unit_price=price, amount=price, created_at=at))
        r.charges.append(Charge(member=m, category=CC.CART_FEE, outlet="FRONT", item=f"카트비 (1/{len(members)})",
                                qty=1, unit_price=cart, amount=cart, created_at=at))
    menu = stl.MENU
    for m in members:
        for outlet, prob in (("SNACK_OUT", 0.65), ("SNACK_IN", 0.55), ("RESTAURANT", 0.45), ("PRO_SHOP", 0.08)):
            if rng.random() < prob:
                item = rng.choice([x for x in menu if x["outlet"] == outlet])
                qty = rng.choice([1, 1, 1, 2])
                r.charges.append(Charge(member=m, category=item["category"], outlet=outlet, item=item["name"],
                                        qty=qty, unit_price=item["price"], amount=qty * item["price"],
                                        created_at=at + timedelta(hours=1 + rng.random() * 3),
                                        created_by=POS_STAFF.get(outlet)))
    if rng.random() < 0.3:  # 팀 공동 주문 (예: 막걸리 한 상) → 인원수로 분배
        item = rng.choice([x for x in menu if x["outlet"] in ("SNACK_OUT", "SNACK_IN") and x["category"] == "FNB"])
        r.charges.append(Charge(member=None, category=CC.FNB, outlet=item["outlet"], item=item["name"] + " (팀)",
                                qty=4, unit_price=item["price"], amount=4 * item["price"],
                                created_at=at + timedelta(hours=2), created_by=POS_STAFF.get(item["outlet"])))


def _pay(member, method: str, amount: int, at: datetime, rng: random.Random, memo=None) -> Payment:
    """시드 결제: 카드는 모의 승인번호·할부, 현금은 일부 현금영수증."""
    extra = {}
    if method == "CARD":
        extra = {"approval_no": f"{rng.randrange(10 ** 8):08d}",
                 "installment": rng.choices([0, 2, 3, 6], [0.85, 0.05, 0.07, 0.03])[0]}
    elif rng.random() < 0.5:
        extra = {"cash_receipt": f"소득공제:010-{rng.randint(1000, 9999)}-{rng.randint(1000, 9999)}"}
    return Payment(member=member, method=method, amount=amount, memo=memo, created_at=at, created_by="이프런트",
                   **extra)


def _settle(r: Reservation, members, rng: random.Random, at: datetime, full: bool = True) -> None:
    """퇴장 정산: 개인별 55% / 대표 일괄 25% / 1/N 20% (현장 관행 비율을 가정)."""
    keys = list(range(len(members)))
    idx = {id(m): i for i, m in enumerate(members)}
    charges = [(idx.get(id(c.member)) if c.member is not None else None, c.amount) for c in r.charges]
    bill = stl.compute(keys, charges, [])
    method = lambda: rng.choices(["CARD", "CASH", "TRANSFER"], [0.85, 0.1, 0.05])[0]
    roll = rng.random()
    if not full:  # 라운드 중: 일부만 선결제
        if rng.random() < 0.3:
            r.payments.append(_pay(members[0], "CARD", bill["members"][0]["due"] // 2, at, rng, "선결제"))
        return
    if roll < 0.55:
        for m, row in zip(members, bill["members"]):
            r.payments.append(_pay(m, method(), row["due"], at, rng))
    elif roll < 0.8:
        r.payments.append(_pay(None, "CARD", bill["total"], at, rng, "대표 일괄"))
    else:
        mt = method()
        for m, amt in zip(members, stl.split_even(bill["total"], len(members))):
            r.payments.append(_pay(m, mt, amt, at, rng, f"1/N 분할 ({len(members)}명)"))


def seed(db) -> dict:
    rng = random.Random(42)
    today = date.today()
    now = datetime.now()
    courses, parts, rules = seed_master(db)
    caddies = db.scalars(select(Caddie).order_by(Caddie.caddie_no)).all()

    counts = {"courses": len(courses), "parts": len(parts), "fee_rules": len(rules), "caddies": len(caddies),
              "tee_times": 0, "reservations": 0}
    for offset in range(-PAST_DAYS, FUTURE_DAYS + 1):
        d = today + timedelta(days=offset)
        locker = settings.LOCKER_START
        team_no = 0
        for part in parts:
            book_rate = {1: 0.6, 2: 0.5, 3: 0.35}[part.part_no]
            for slot in tee_off_slots(part.first_tee, part.last_tee, settings.TEE_INTERVAL_MINUTES):
                for course in courses:
                    rule = resolve_green_fee(rules, d, part.part_no, slot)
                    tt = TeeTime(course=course, play_date=d, part_no=part.part_no, tee_off=slot,
                                 max_players=settings.TEAM_SIZE, fee_label=rule.label,
                                 price_per_player=rule.price_per_player + course.green_fee_adjust,
                                 status=TS.AVAILABLE)
                    db.add(tt)
                    counts["tee_times"] += 1

                    starts = datetime.combine(d, datetime.strptime(slot, "%H:%M").time())
                    rate = book_rate if starts <= now else book_rate * 0.6
                    roll = rng.random()
                    if roll >= rate + 0.06:
                        continue
                    players = rng.choice([4, 4, 4, 4, 3])
                    booker = _name(rng)
                    phone = (DEMO_PHONE if rng.random() < 0.08
                             else f"010-{rng.randint(2000, 9999)}-{rng.randint(1000, 9999)}")
                    created = starts - timedelta(days=rng.randint(1, 14), hours=rng.randint(0, 12))
                    r = Reservation(tee_time=tt, customer_name=booker, phone=phone, players=players,
                                    created_at=created, confirmed_at=created + timedelta(minutes=2),
                                    status=RS.CONFIRMED, **fees_for(tt.price_per_player, players))
                    companions = [_name(rng) for _ in range(players - 1)] if rng.random() < 0.7 else []
                    r.members = build_members(booker, companions, players, phone)
                    for m in r.members:
                        m.member_type = rng.choices(*MEMBER_TYPE_ODDS)[0]
                    tt.version = 1
                    if roll >= rate:  # 취소된 예약 → 티타임은 다시 판매 가능
                        r.status, r.cancelled_at, r.cancel_reason = RS.CANCELLED, created + timedelta(hours=6), "CUSTOMER"
                    elif starts <= now:
                        if rng.random() < 0.07:
                            r.status, tt.status, r.no_show_at = RS.NO_SHOW, TS.NO_SHOW, starts + timedelta(minutes=20)
                            penalty = int(r.green_fee * settings.NO_SHOW_PENALTY_RATE)
                            r.charges.append(Charge(member=r.members[0], category=CC.PENALTY, outlet="FRONT",
                                                    item="노쇼 위약금 (그린피 50%)", qty=1, unit_price=penalty,
                                                    amount=penalty, created_at=r.no_show_at))
                            if rng.random() < 0.6:  # 나머지는 미수금
                                r.payments.append(_pay(r.members[0], "TRANSFER", penalty, r.no_show_at + timedelta(days=1),
                                                   rng, "위약금 입금"))
                        else:
                            check_at = starts - timedelta(minutes=40)
                            r.checked_in_at = check_at
                            team_no += 1
                            r.cart_no = (team_no - 1) % settings.CART_COUNT + 1
                            r.caddie = caddies[(team_no - 1) % len(caddies)]
                            for m in r.members:
                                m.locker_no, m.checked_in_at = locker, check_at
                                locker += 1
                            _post_round(r, tt, r.members, rng, check_at)
                            if starts + timedelta(hours=ROUND_HOURS) <= now:
                                r.status, tt.status = RS.COMPLETED, TS.COMPLETED
                                r.completed_at = starts + timedelta(hours=ROUND_HOURS)
                                _settle(r, r.members, rng, r.completed_at)
                            else:
                                r.status, tt.status = RS.CHECKED_IN, TS.CHECKED_IN
                                _settle(r, r.members, rng, check_at, full=False)
                    else:
                        tt.status = TS.CONFIRMED
                    db.add(r)
                    counts["reservations"] += 1
    db.commit()
    return counts


def seed_staff(db) -> int:
    """DEMO_STAFF(아이디:이름:권한:PIN) 계정이 없으면 등록. 기존 계정은 건드리지 않음."""
    added = 0
    for spec in filter(None, (x.strip() for x in settings.DEMO_STAFF.split(","))):
        login_id, name, role, pin = spec.split(":")
        if db.scalars(select(Staff).where(Staff.login_id == login_id)).first() is None:
            db.add(Staff(login_id=login_id, name=name, role=role, pin_hash=hash_pin(pin)))
            added += 1
    db.commit()
    return added


def seed_demo_customer(db) -> bool:
    """시연 고객(010-1234-5678)의 온라인 예약 비밀번호. 이미 있으면 건드리지 않음."""
    if db.scalars(select(Customer).where(Customer.phone == DEMO_PHONE)).first():
        return False
    db.add(Customer(phone=DEMO_PHONE, name="홍길동", pin_hash=hash_pin(settings.DEMO_CUSTOMER_PIN),
                    pin_set_at=datetime.now()))
    db.commit()
    return True


def init_db(reset: bool = False, seed_if_empty: bool = True) -> dict:
    if not reset and schema_outdated():
        if engine.dialect.name == "sqlite":
            log.warning("이전 버전 DB를 발견해 새 구조(연·암·공·대 4출발, 휴대폰 식별)로 다시 만듭니다.")
            reset = True
        else:
            raise RuntimeError("DB 구조가 이전 버전입니다. 'INIT_DB_RESET=true bash deploy/eb/eb_setup.sh'로 한 번 "
                               "배포하거나 'init_db.py --reset'으로 다시 만드세요 (docs/BEANSTALK_GUIDE.md 10절).")
    create_tables(reset=reset)
    with SessionLocal() as db:
        staff = seed_staff(db)
        seed_demo_customer(db)
        empty = db.scalar(select(func.count(Course.id))) == 0
        if empty and seed_if_empty:
            return {"seeded": True, "staff": staff, **seed(db)}
    return {"seeded": False, "staff": staff}
