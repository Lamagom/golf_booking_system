"""API 스모크 테스트 (표준 라이브러리만 사용). 로컬·AWS 공용.
    python tests/smoke_test.py                         # 기본 http://127.0.0.1:8000
    python tests/smoke_test.py https://dxxxx.cloudfront.net
    python tests/smoke_test.py <URL> --image docs/sample_scorecard.png   # OCR 이미지 지정
"""
import argparse
import json
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://127.0.0.1:8000")
ap.add_argument("--image", help="스코어카드 이미지 경로 (기본: 자동 생성 PNG)")
ap.add_argument("--timeout", type=int, default=60, help="비동기 처리 대기 최대 초")
args = ap.parse_args()
BASE = args.base.rstrip("/")
def new_phone():
    return f"010-{uuid.uuid4().int % 8000 + 2000}-{uuid.uuid4().int % 9000 + 1000}"


PHONE = new_phone()      # 대표 테스트 고객 휴대폰
PIN = "4321"             # 테스트 고객 예약 비밀번호
CUST = {}                # 휴대폰 → 고객 토큰 (X-Customer-Token)
OWNER = {}               # 예약 번호 → 휴대폰
PHONES = set()           # 이번 테스트에서 쓴 휴대폰 (알림 확인용)
mask = lambda p: p[:4] + "****" + p[-5:]
MEMBER_FEE = 23_000   # 정회원 정액 그린피
STAFF = {"MANAGER": ("manager", "1111"), "FRONT": ("front", "2222"), "POS": ("pos", "3333")}  # DEMO_STAFF 기본값
TOKENS = {}
ROLE = "MANAGER"   # /api/admin/* 호출 시 사용할 직원 권한
passed = 0


def call(method, path, body=None, raw=None, headers=None, full=False, role=None):
    data, hdrs = None, dict(headers or {})
    role = role or ROLE
    if path.startswith("/api/admin/") and role in TOKENS and "Authorization" not in hdrs:
        hdrs["Authorization"] = f"Bearer {TOKENS[role]}"
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    if raw is not None:
        data = raw
    url = path if path.startswith("http") else BASE + path
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            payload = res.read()
            parsed = json.loads(payload) if payload and "json" in res.headers.get("Content-Type", "") else None
            return (res.status, parsed, res.headers) if full else (res.status, parsed)
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            parsed = json.loads(payload or b"null")
        except ValueError:
            parsed = payload.decode(errors="replace")
        return (e.code, parsed, e.headers) if full else (e.code, parsed)


def check(name, cond, detail=""):
    global passed
    if not cond:
        print(f"[FAIL] {name} {detail}")
        sys.exit(1)
    passed += 1
    print(f"[ OK ] {name}")


def wait_for(fn, cond, label):
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        value = fn()
        if cond(value):
            return value
        time.sleep(0.5)
    print(f"[FAIL] 시간 초과: {label} 마지막 값={value}")
    sys.exit(1)


def find_available(day_offset=1, skip=0):
    for off in range(day_offset, day_offset + 10):
        d = (date.today() + timedelta(days=off)).isoformat()
        _, rows = call("GET", f"/api/tee-times?play_date={d}")
        free = [r for r in rows if r["bookable"]]
        if len(free) > skip:
            return free[skip]
    raise SystemExit("예약 가능한 티타임이 없습니다. init_db.py --reset 후 다시 실행하세요.")


def ccall(method, path, body=None, phone=PHONE, raw=None, headers=None):
    """고객 API: 휴대폰 번호별 고객 토큰을 X-Customer-Token으로."""
    hdrs = dict(headers or {})
    if CUST.get(phone):
        hdrs["X-Customer-Token"] = CUST[phone]
    return call(method, path, body, raw=raw, headers=hdrs)


def login_customer(phone, pin=PIN):
    st, lg = call("POST", "/api/customer/login", {"phone": phone, "pin": pin})
    if st == 200:
        CUST[phone] = lg["token"]
    return st, lg


def book(tt, players=4, name="테스터", phone=None, pin=PIN):
    """예약 요청: 휴대폰마다 다른 고객 (1인 한도에 걸리지 않게). 성공하면 고객 토큰 저장."""
    phone = phone or new_phone()
    PHONES.add(phone)
    st, r = call("POST", "/api/reservations",
                 {"tee_time_id": tt["id"], "customer_name": name, "phone": phone, "pin": pin, "players": players,
                  "companions": ["동반자A", "동반자B", "동반자C"][:players - 1]})
    if st == 202:
        CUST[phone], OWNER[r["id"]] = r["customer_token"], phone
    return st, r


def reservation(rid):
    return ccall("GET", f"/api/reservations/{rid}", phone=OWNER[rid])[1]


def book_and_confirm(tt, players=4, phone=None):
    st, r = book(tt, players, phone=phone)
    assert st == 202, (st, r)
    return wait_for(lambda: reservation(r["id"]), lambda x: x["status"] == "CONFIRMED", "비동기 확정")


def cancel_fee(res):
    """공정위 표준약관: 주중 3일·주말 4일 전까지 무료, 이후 10% / 전날 20% / 당일 30% (팀 그린피 기준)."""
    d = date.fromisoformat(res["play_date"])
    days = (d - date.today()).days
    free = 4 if d.weekday() >= 5 else 3
    rate = 0 if days >= free else {0: 0.3, 1: 0.2}.get(max(days, 0), 0.1)
    return int(res["green_fee"] * rate)


def make_png(w=64, h=48):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes([200, 230, 210] * w) for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def multipart(fields, file_field, filename, content, ctype):
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in fields.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                 f'Content-Type: {ctype}\r\n\r\n'.encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


print(f"대상 서버: {BASE}")
st, health = call("GET", "/api/health")
check(f"헬스 체크 (DB={health.get('database')}, 어댑터={health.get('adapters')})", st == 200 and health["status"] == "ok", health)
st, bad = call("GET", "/api/admin/tee-sheet")
st2, bad2 = call("POST", "/api/admin/login", {"login_id": "front", "pin": "0000"})
check(f"직원 로그인 없이 운영 API 차단 (401) · 잘못된 PIN 거부 ({st2})", st == 401 and st2 == 401, (bad, bad2))
for role, (login_id, pin) in STAFF.items():
    st, lg = call("POST", "/api/admin/login", {"login_id": login_id, "pin": pin})
    if st != 200:
        raise SystemExit(f"직원 로그인 실패 ({login_id}): {lg}")
    TOKENS[role] = lg["token"]
check(f"직원 로그인 3개 권한 ({', '.join(TOKENS)})", len(TOKENS) == 3)
st, meta = call("GET", "/api/meta")
check(f"기준정보: 4코스 18홀 루트({', '.join(c['route'] for c in meta['courses'])}), 1~3부, 7분 간격, POS 메뉴",
      st == 200 and [c["code"] for c in meta["courses"]] == ["YEON", "AM", "GONG", "DAE"]
      and meta["courses"][0]["route"] == "연→암" and len(meta["parts"]) == 3
      and meta["policy"]["tee_interval_minutes"] == 7 and len(meta["pos"]["menu"]) > 0)

# 0) 캐시 히트/미스
d1 = (date.today() + timedelta(days=2)).isoformat()
_, _, h1 = call("GET", f"/api/tee-times?play_date={d1}&part_no=3", full=True)
_, _, h2 = call("GET", f"/api/tee-times?play_date={d1}&part_no=3", full=True)
check(f"티타임 조회 캐시 (1차 {h1.get('X-Cache')} {h1.get('X-Response-Time-ms')}ms → 2차 {h2.get('X-Cache')} "
      f"{h2.get('X-Response-Time-ms')}ms)", h2.get("X-Cache") == "HIT")

# 1) 예약 요청 → 비동기 확정
tt = find_available()
st, r = book(tt, phone=PHONE)
check(f"예약 요청 202 + LOCKED (잠금={r.get('pipeline', {}).get('lock')}, 큐={r.get('pipeline', {}).get('queue')})",
      st == 202 and r["status"] == "LOCKED", r)
check("요금 계산 (그린피×인원 + 카트비 + 캐디피)",
      r["green_fee"] == tt["price_per_player"] * 4 and r["total_price"] == r["green_fee"] + r["cart_fee"] + r["caddie_fee"])
other = new_phone()
st, dup = book(tt, phone=other)
check(f"같은 티타임 중복 요청 차단 (409, {dup.get('code')})", st == 409, dup)
t0 = time.time()
c = wait_for(lambda: reservation(r["id"]), lambda x: x["status"] == "CONFIRMED", "비동기 확정")
check(f"워커가 LOCKED → CONFIRMED 확정 ({time.time() - t0:.1f}초)", c["status"] == "CONFIRMED")
_, _, h3 = call("GET", f"/api/tee-times?play_date={tt['play_date']}", full=True)
_, rows = call("GET", f"/api/tee-times?play_date={tt['play_date']}")
check("상태 변경 후 캐시 무효화 (최신 상태 반영)",
      next(t for t in rows if t["id"] == tt["id"])["status"] == "CONFIRMED", h3.get("X-Cache"))
st_n, _ = call("GET", f"/api/reservations/{r['id']}")
login_customer(other)
st, bad = ccall("POST", f"/api/reservations/{r['id']}/cancel", phone=other)
check(f"고객 토큰 없이 조회 차단 ({st_n}) · 다른 고객이 취소 시도 차단 ({st})", st_n == 401 and st == 403, bad)

# 1-1) 예약 비밀번호 · 실패 잠금 · 프런트 재설정 · 1인 한도
st, nopin = call("POST", "/api/reservations", {"tee_time_id": tt["id"], "customer_name": "x", "phone": new_phone(), "players": 4})
st2, wrong = book(find_available(skip=1), phone=PHONE, pin="0000")
check(f"비밀번호 없이 예약 차단 ({st}) · 이미 있는 번호를 틀린 비밀번호로 예약 차단 ({st2})",
      st == 400 and nopin["code"] == "PIN_REQUIRED" and st2 == 401 and wrong["code"] == "PIN_WRONG", (nopin, wrong))
lk = new_phone()
st, ps = call("POST", "/api/admin/customers/pin", {"phone": lk, "pin": "5555", "name": "잠금테스트"}, role="FRONT")
codes_ = [call("POST", "/api/customer/login", {"phone": lk, "pin": "0000"})[1]["code"] for _ in range(5)]
st_ok, locked = call("POST", "/api/customer/login", {"phone": lk, "pin": "5555"})
call("POST", "/api/admin/customers/pin", {"phone": lk, "pin": "6666"}, role="FRONT")
st_again, lg = call("POST", "/api/customer/login", {"phone": lk, "pin": "6666"})
check(f"비밀번호 5번 틀리면 잠금 ({codes_[-1]}, 맞는 번호도 {st_ok}) → 프런트 재설정 후 로그인 ({st_again})",
      st == 200 and codes_[:4] == ["PIN_WRONG"] * 4 and codes_[4] == "PIN_LOCKED" and st_ok == 423 and st_again == 200, codes_)
_, rows = call("GET", f"/api/tee-times?play_date={c['play_date']}")
same_day = next(t for t in rows if t["bookable"])
st, lim = ccall("POST", "/api/reservations", {"tee_time_id": same_day["id"], "customer_name": "테스터", "players": 4})
check(f"1인 한도: 같은 날 두 번째 팀 차단 ({lim.get('code')}, 고객 토큰으로 예약)", st == 409 and lim["code"] == "LIMIT_DAY", lim)

# 2) 취소 → 재판매
st, x = ccall("POST", f"/api/reservations/{r['id']}/cancel")
fee = cancel_fee(c)
check(f"예약 취소 CONFIRMED → CANCELLED (기한 지난 취소 위약금 {x.get('penalty', 0):,}원 = {c['cancel_penalty']['label']})",
      st == 200 and x["status"] == "CANCELLED" and x["penalty"] == fee == c["cancel_penalty"]["amount"] and fee > 0, x)
_, rows = call("GET", f"/api/tee-times?play_date={tt['play_date']}")
check("취소된 티타임 AVAILABLE 복귀", next(t for t in rows if t["id"] == tt["id"])["status"] == "AVAILABLE")

# 2-1) 취소 위약금: 기한 전 무료 / 위약금은 이용일 미수금으로 수납 / 면제는 지배인만
far = book_and_confirm(find_available(day_offset=5))
st, xf = ccall("POST", f"/api/reservations/{far['id']}/cancel", phone=OWNER[far["id"]])
check(f"무료 취소 기한 전 취소는 위약금 없음 ({far['play_date']}, 기한 {far['cancel_penalty']['free_until']})",
      st == 200 and xf["status"] == "CANCELLED" and xf["penalty"] == 0 and far["cancel_penalty"]["amount"] == 0, xf)
_, det = call("GET", f"/api/admin/reservations/{r['id']}/detail")
_, day = call("GET", f"/api/admin/settlement/daily?play_date={c['play_date']}")
recv = [x for x in day["receivables"] if x["reservation_id"] == r["id"]]
st, det = call("POST", f"/api/admin/reservations/{r['id']}/payments", {"method": "CASH"}, role="FRONT")
check(f"취소 위약금 = 이용일 미수금 ({day['teams']['late_cancel']}팀) → 프런트 수납 → 잔액 0",
      det["status"] == "CANCELLED" and recv and recv[0]["balance"] == fee and st == 201
      and det["settlement"]["balance"] == 0, (recv, det.get("settlement")))
rw = book_and_confirm(find_available(skip=5))
st_f, bad = call("POST", f"/api/admin/reservations/{rw['id']}/cancel", {"waive_penalty": True}, role="FRONT")
st, xw = call("POST", f"/api/admin/reservations/{rw['id']}/cancel", {"waive_penalty": True})
check(f"위약금 면제 취소는 지배인만 (프런트 {st_f}, 사유 {xw.get('cancel_reason')})",
      st_f == 403 and st == 200 and xw["penalty"] == 0 and xw["cancel_reason"] == "ADMIN_WAIVED", (bad, xw))

# 2-2) 대기 예약: 찬 티에 대기 → 취소 → (큐 → 워커) 1순위 우선권 + 문자 → 다른 고객 차단 → 양보 → 2순위 예약
wa = book_and_confirm(find_available(day_offset=2))
wb, wc = new_phone(), new_phone()
for p_ in (wb, wc):
    PHONES.add(p_)
    call("POST", "/api/admin/customers/pin", {"phone": p_, "pin": PIN}, role="FRONT")
    login_customer(p_)
st_b, eb = ccall("POST", "/api/waitlist", {"tee_time_id": wa["tee_time_id"], "players": 4}, phone=wb)
st_c, ec = ccall("POST", "/api/waitlist", {"tee_time_id": wa["tee_time_id"], "players": 4}, phone=wc)
st_x, ex = ccall("POST", "/api/waitlist", {"tee_time_id": find_available(day_offset=2)["id"], "players": 4}, phone=wb)
st_l, el = ccall("POST", "/api/waitlist", {"tee_time_id": wa["tee_time_id"], "players": 4}, phone=OWNER[wa["id"]])
check(f"찬 티타임에 대기 1·2순위 등록 (빈 티는 예약 안내 {ex.get('code')}, 같은 날 예약 있으면 {el.get('code')})",
      st_b == 201 and st_c == 201 and eb["position"] == 1 and ec["position"] == 2 and st_x == 409
      and st_l == 409 and el.get("code") == "LIMIT_DAY", (eb, ec, ex, el))
ccall("POST", f"/api/reservations/{wa['id']}/cancel", phone=OWNER[wa["id"]])
mine_b = wait_for(lambda: ccall("GET", "/api/waitlist", phone=wb)[1], lambda rows: rows and rows[0]["status"] == "OFFERED",
                  "대기 1순위 우선권")
_, rows = call("GET", f"/api/tee-times?play_date={wa['play_date']}")
tee = next(t for t in rows if t["id"] == wa["tee_time_id"])
st_o, other_try = book(tee)
check(f"취소 → 1순위에게 우선권 ({mine_b[0]['offer_until'][11:16]}까지), 다른 고객 예약 차단 ({other_try.get('code')})",
      mine_b[0]["can_book"] and not tee["bookable"] and tee["offered_until"] and st_o == 409
      and other_try["code"] == "WAITLIST_OFFERED", (mine_b, tee, other_try))
ccall("POST", f"/api/waitlist/{mine_b[0]['id']}/cancel", phone=wb)
mine_c = wait_for(lambda: ccall("GET", "/api/waitlist", phone=wc)[1], lambda rows: rows and rows[0]["status"] == "OFFERED",
                  "대기 2순위 우선권")
st, rc = ccall("POST", "/api/reservations", {"tee_time_id": wa["tee_time_id"], "customer_name": "대기2순위", "players": 4},
               phone=wc)
if st == 202:
    OWNER[rc["id"]] = wc
fin = ccall("GET", "/api/waitlist", phone=wc)[1]
check(f"1순위가 양보 → 2순위 우선권 → 고객 토큰으로 예약 (예약 #{rc.get('id')}, 대기 {fin[0]['status']})",
      st == 202 and fin[0]["status"] == "BOOKED" and fin[0]["reservation_id"] == rc["id"], (rc, fin))

# 3) 체크인 → POS 전표 → 조인 → 개인·1/N 결제 → 퇴장
r2 = book_and_confirm(find_available(skip=1), players=3)
st, bad = call("POST", f"/api/admin/reservations/{r2['id']}/complete")
check("잘못된 전이 차단 CONFIRMED → COMPLETED (409)", st == 409, bad)
st, det = call("GET", f"/api/admin/reservations/{r2['id']}/detail")
first = det["members"][0]
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/members/{first['id']}/arrive")
check(f"대표 먼저 도착 → 팀 내장 + 대표만 락커 배정 ({[m['locker_no'] for m in det['members']]})",
      st == 200 and det["status"] == "CHECKED_IN" and det["members"][0]["locker_no"]
      and not det["members"][1]["locker_no"] and det["arrived"] == 1, det.get("members"))
for m in det["members"][1:]:
    st, det = call("POST", f"/api/admin/reservations/{r2['id']}/members/{m['id']}/arrive")
mem = det["members"]
check(f"동반자 개별 도착 → 락커 {[m['locker_no'] for m in mem]}, 캐디 {(det.get('caddie') or {}).get('name')}, 카트 {det['cart_no']}",
      st == 200 and all(m["locker_no"] for m in mem) and mem[1]["name"] == "동반자A" and det["caddie"] and det["cart_no"]
      and det["settlement"]["total"] == r2["green_fee"] + r2["cart_fee"])
st, sheet = call("GET", f"/api/admin/tee-sheet?play_date={r2['play_date']}")
cell = next((c for row in sheet["rows"] for c in row["cells"].values() if c.get("reservation_id") == r2["id"]), None)
check("예약현황판 칸에 팀 요약 (대표·인원·도착·미정산·조인 가능)", st == 200 and cell and cell["players"] == 3
      and cell["balance"] > 0 and cell["arrived"] == 3 and cell["joinable"], cell)
st, found = call("GET", f"/api/admin/search?q={mem[1]['locker_no']}&play_date={r2['play_date']}", role="POS")
st2, found2 = call("GET", f"/api/admin/search?q=%23{r2['id']}&play_date={r2['play_date']}")
check(f"통합 검색 (락커 {mem[1]['locker_no']} → #{found[0]['reservation_id'] if found else '-'}, 예약번호)",
      st == 200 and found and found[0]["reservation_id"] == r2["id"] and found2 and found2[0]["reservation_id"] == r2["id"],
      (found, found2))
st, lk = call("GET", f"/api/admin/lockers/{mem[1]['locker_no']}?play_date={r2['play_date']}", role="POS")
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/charges", {"member_id": lk["member_id"], "menu_code": "M01", "qty": 2},
               role="POS")
st2, det = call("POST", f"/api/admin/reservations/{r2['id']}/charges", {"menu_code": "M02", "qty": 3}, role="POS")
bill = det["settlement"]
check(f"그늘집 POS(그늘집 권한): 락커 {lk['locker_no']}번 개인 전표 + 팀 공동 전표 (팀 합계 {bill['total']:,}원)",
      st == 201 and st2 == 201 and bill["total"] == r2["green_fee"] + r2["cart_fee"] + 18000 + 24000
      and bill["members"][1]["due"] > bill["members"][2]["due"] and det["charges"][-1]["created_by"] == "박그늘", bill)
st, bad = call("POST", f"/api/admin/reservations/{r2['id']}/payments", {"member_id": mem[1]["id"], "method": "CASH"},
               role="POS")
check("그늘집 권한으로 수납 시도 차단 (403)", st == 403, bad)
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/payments",
               {"member_id": mem[1]["id"], "method": "CASH", "cash_receipt_type": "INCOME",
                "cash_receipt_no": "010-1234-5678"}, role="FRONT")
paid1 = det["settlement"]["members"][1]["paid"]
check(f"개인 결제 (동반자 본인 몫 {paid1:,}원 현금, 현금영수증 {det['payments'][-1]['cash_receipt']})",
      st == 201 and det["settlement"]["members"][1]["balance"] == 0 and det["payments"][-1]["cash_receipt"]
      and det["payments"][-1]["created_by"] == "이프런트", det["settlement"])
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/members",
               {"name": "조인손님", "phone": "010-9999-0000", "member_type": "MEMBER", "is_join": True})
join = det["members"][-1]
gf = det["tee_time"]["price_per_player"]
join_due = next(m for m in det["settlement"]["members"] if m["member_id"] == join["id"])["due"]
check(f"현장 조인 1명 추가 (3→4명, 정회원 그린피 {join_due - det['cart_fee'] // 4:,}원, 카트비 1/4 재계산)",
      st == 201 and det["players"] == 4 and join["locker_no"] and join["is_join"]
      and join_due == MEMBER_FEE + det["cart_fee"] // 4, det["settlement"])
st, bad = call("POST", f"/api/admin/reservations/{r2['id']}/complete")
check(f"미정산 잔액이 있으면 퇴장 차단 (409 {bad.get('code')})", st == 409 and bad.get("code") == "UNSETTLED", bad)
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/payments/split", {"method": "CARD"})
rows = {m["member_id"]: m for m in det["settlement"]["members"]}
split = [p for p in det["payments"] if (p["memo"] or "").startswith("1/N")]
check(f"1/N 분할은 미납 일행끼리만 ({len(split)}명, 이미 낸 동반자 결제 {rows[mem[1]['id']]['paid']:,}원 그대로, 조인 제외)",
      st == 201 and len(split) == 2 and rows[mem[1]["id"]]["paid"] == paid1 and rows[join["id"]]["balance"] > 0
      and all(p["approval_no"] for p in split), det["settlement"])
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/payments",
               {"member_id": join["id"], "method": "CARD", "installment": 3, "approval_no": "12345678"})
p = det["payments"][-1]
check(f"조인 손님 카드 결제 (승인 {p['approval_no']}, {p['installment']}개월) → 팀 잔액 0",
      st == 201 and p["approval_no"] == "12345678" and p["installment"] == 3 and det["settlement"]["balance"] == 0)
st, rc = call("GET", f"/api/admin/reservations/{r2['id']}/receipt?member_id={mem[1]['id']}")
check(f"개인 영수증 ({rc.get('head', {}).get('name')} {rc.get('head', {}).get('due', 0):,}원, 공동분 포함)",
      st == 200 and rc["head"]["paid"] == paid1 and rc["shared_lines"] and rc["vat"] > 0, rc)
st, done = call("POST", f"/api/admin/reservations/{r2['id']}/complete")
check("퇴장(라운드 완료) CHECKED_IN → COMPLETED", st == 200 and done["status"] == "COMPLETED", done)
st, ds = call("GET", f"/api/admin/settlement/daily?play_date={r2['play_date']}")
check(f"일 정산 (매출 {ds.get('sales_total', 0):,} / 수납 {ds.get('collected_total', 0):,})",
      st == 200 and ds["teams"]["completed"] >= 1 and ds["collected_total"] > 0, ds.get("teams"))

# 3-1) 전화 예약(정회원) → 티 이동 → 현장 불참(4→3)
tt_a, tt_b = find_available(skip=5), find_available(skip=6)
st, pb = call("POST", "/api/admin/reservations", {"tee_time_id": tt_a["id"], "customer_name": "전화손님", "phone": "010-5555-7777",
                                                   "players": 4, "member_types": ["MEMBER"]}, role="FRONT")
check(f"전화 예약 (연락처, 접수 {st})", st == 202 and pb["status"] == "LOCKED", pb)
rid = pb["id"]
wait_for(lambda: call("GET", f"/api/admin/reservations/{rid}/detail")[1], lambda d: d["status"] == "CONFIRMED", "전화 예약 확정")
st, found = call("GET", f"/api/admin/search?q=5555-7777&play_date={tt_a['play_date']}")
check("연락처 뒷자리로 검색", st == 200 and any(f["reservation_id"] == rid for f in found), found)
st, mv = call("POST", f"/api/admin/reservations/{rid}/move", {"tee_time_id": tt_b["id"]}, role="FRONT")
_, rows = call("GET", f"/api/tee-times?play_date={tt_a['play_date']}")
check(f"티 이동 ({tt_a['tee_off']} → {mv.get('tee_off')}) · 원래 티 다시 판매 가능",
      st == 200 and mv["tee_time_id"] == tt_b["id"] and next(t for t in rows if t["id"] == tt_a["id"])["status"] == "AVAILABLE", mv)
st, ci = call("POST", f"/api/admin/reservations/{rid}/check-in")
det = call("GET", f"/api/admin/reservations/{rid}/detail")[1]
st, det = call("DELETE", f"/api/admin/reservations/{rid}/members/{det['members'][-1]['id']}")
booker = det["settlement"]["members"][0]
check(f"현장 불참 4→3명 (카트비 1/3 재계산, 정회원 대표 그린피 {booker['due'] - det['cart_fee'] // 3 - det['cart_fee'] % 3:,}원)",
      st == 200 and det["players"] == 3 and len(det["members"]) == 3
      and det["settlement"]["total"] == MEMBER_FEE + 2 * tt_b["price_per_player"] + det["cart_fee"],
      det["settlement"])
st, det = call("POST", f"/api/admin/reservations/{rid}/payments/split", {"method": "CARD", "mode": "own"})
own = [p for p in det["payments"] if (p["memo"] or "").startswith("각자")]
check(f"미납자 각자 잔액 일괄 결제 (정회원 {own[0]['amount'] if own else 0:,}원 / 비회원 {own[1]['amount'] if len(own) > 1 else 0:,}원)",
      st == 201 and len(own) == 3 and det["settlement"]["balance"] == 0
      and all(m["paid"] == m["due"] for m in det["settlement"]["members"]), det["settlement"])
st, bad = call("DELETE", f"/api/admin/reservations/{rid}/members/{det['members'][-1]['id']}")
check("최소 인원(3명) 미만으로 줄이기 차단", st == 409 and bad.get("code") == "MIN_PLAYERS", bad)
st, bad = call("POST", f"/api/admin/payments/{done.get('id', 0)}/void", role="FRONT")
check("결제 취소(환불)는 지배인 권한만 (프런트 403)", st == 403, bad)

# 3-2) 되돌리기: 도착 취소 → 내장 취소 (부대 매출이 있으면 차단) / 퇴장 취소 → 결제 취소(환불)
r4 = book_and_confirm(find_available(skip=7), players=3)
st, det = call("POST", f"/api/admin/reservations/{r4['id']}/check-in")
det = call("GET", f"/api/admin/reservations/{r4['id']}/detail")[1]
m1, m2 = det["members"][1], det["members"][2]
st, det = call("POST", f"/api/admin/reservations/{r4['id']}/members/{m1['id']}/cancel-arrival", role="FRONT")
st_c, _ = call("POST", f"/api/admin/reservations/{r4['id']}/charges", {"member_id": m2["id"], "menu_code": "M01", "qty": 1},
               role="POS")
st_b, bad = call("POST", f"/api/admin/reservations/{r4['id']}/undo-check-in", role="FRONT")
check(f"도착 취소 (락커 반납, 도착 {det.get('arrived')}/3) + 부대 매출 있으면 내장 취소 차단 ({bad.get('code')})",
      st == 200 and det["status"] == "CHECKED_IN" and det["members"][1]["locker_no"] is None and det["arrived"] == 2
      and st_c == 201 and st_b == 409 and bad.get("code") == "HAS_RECORDS", (det.get("members"), bad))
det = call("GET", f"/api/admin/reservations/{r4['id']}/detail")[1]
pos_charge = next(c for c in det["charges"] if not c["auto"] and not c["voided"])
call("POST", f"/api/admin/charges/{pos_charge['id']}/void", role="FRONT")
st, det = call("POST", f"/api/admin/reservations/{r4['id']}/undo-check-in", role="FRONT")
_, rows = call("GET", f"/api/tee-times?play_date={r4['play_date']}")
check("내장 취소 CHECKED_IN → CONFIRMED (락커·카트·캐디 반납, 기본 요금 전표 삭제, 티 '확정' 복귀)",
      st == 200 and det["status"] == "CONFIRMED" and not det["cart_no"] and not det["caddie"]
      and not any(m["locker_no"] for m in det["members"]) and not any(c["auto"] for c in det["charges"])
      and det["settlement"]["total"] == 0
      and next(t for t in rows if t["id"] == r4["tee_time_id"])["status"] == "CONFIRMED", det)
st_f, _ = call("POST", f"/api/admin/reservations/{r2['id']}/undo-complete", role="FRONT")
st, det = call("POST", f"/api/admin/reservations/{r2['id']}/undo-complete")
pay = next(p for p in det["payments"] if not p["voided"])
st_v, det = call("POST", f"/api/admin/payments/{pay['id']}/void")
check(f"퇴장 취소(지배인만, 프런트 {st_f}) → 결제 취소(환불) {pay['amount']:,}원 → 잔액 생김",
      st == 200 and st_f == 403 and st_v == 200 and det["status"] == "CHECKED_IN" and det["settlement"]["balance"] == pay["amount"],
      det.get("settlement"))

# 4) 노쇼
r3 = book_and_confirm(find_available(skip=2))
st, ns = call("POST", f"/api/admin/reservations/{r3['id']}/no-show")
check("노쇼 처리 CONFIRMED → NO_SHOW (+위약금)", st == 200 and ns["status"] == "NO_SHOW" and ns["penalty"] > 0, ns)
st_f, _ = call("POST", f"/api/admin/reservations/{r3['id']}/undo-no-show", role="FRONT")
st, un = call("POST", f"/api/admin/reservations/{r3['id']}/undo-no-show")
pen = [x for x in un.get("charges", []) if x["category"] == "PENALTY"]
check(f"노쇼 취소(지배인만, 프런트 {st_f}) → CONFIRMED, 위약금 전표는 취소 표시로 남음",
      st_f == 403 and st == 200 and un["status"] == "CONFIRMED" and pen and all(x["voided"] for x in pen)
      and un["settlement"]["total"] == 0, un.get("settlement"))
st, ns = call("POST", f"/api/admin/reservations/{r3['id']}/no-show")
check("다시 노쇼 처리 가능 (새 위약금)", st == 200 and ns["status"] == "NO_SHOW" and ns["penalty"] > 0, ns)
_, det3 = call("GET", f"/api/admin/reservations/{r3['id']}/detail")
acts = [h["action"] for h in det3["history"]]
st_f, _ = call("GET", "/api/admin/audit", role="FRONT")
st, logs = call("GET", "/api/admin/audit?limit=200")
names = {x["staff"] for x in logs}
check(f"직원 작업 기록: 팀 상세에 {', '.join(h['label'] for h in det3['history'][:3])} · 전체 기록은 지배인만 (프런트 {st_f})",
      acts[:3] == ["NO_SHOW", "UNDO_NO_SHOW", "NO_SHOW"] and st_f == 403 and st == 200
      and {"VOID_PAYMENT", "UNDO_COMPLETE", "CANCEL_WAIVED", "CUSTOMER_PIN"} <= {x["action"] for x in logs}
      and "김지배" in names, acts)

# 5) 인원 검증
st, bad = book(find_available(skip=3), players=2)
check("최소 인원 미만 예약 차단 (400)", st == 400, bad)

# 6) 동시 예약
tt5 = find_available(skip=4)
with ThreadPoolExecutor(max_workers=30) as pool:
    results = list(pool.map(lambda _: book(tt5), range(30)))
codes = [s for s, _ in results]
reasons = sorted({b.get("code") for s, b in results if s == 409})
check(f"동시 예약 30건 중 1건만 성공 (202={codes.count(202)}, 409={codes.count(409)}, 사유={reasons})",
      codes.count(202) == 1 and codes.count(409) == 29, codes)

# 7) 스코어카드: Presigned 업로드 → 이벤트 → OCR
img = Path(args.image).read_bytes() if args.image else make_png()
ctype = "image/jpeg" if args.image and args.image.lower().endswith((".jpg", ".jpeg")) else "image/png"
P2 = OWNER[r2["id"]]
st, up = ccall("POST", "/api/scorecards/upload-url", {"reservation_id": r2["id"], "filename": "card.png",
                                                     "content_type": ctype, "size": len(img)}, phone=P2)
check(f"Presigned 업로드 URL 발급 (local={up.get('upload', {}).get('local')})", st == 201 and up["upload"]["url"], up)
body, hdr = multipart(up["upload"]["fields"], "file", "card.png", img, ctype)
st, _ = call("POST", up["upload"]["url"], raw=body, headers=hdr)
check(f"스토리지 직접 업로드 ({st})", st in (200, 201, 204))
sid = up["scorecard"]["id"]
sc = wait_for(lambda: ccall("GET", f"/api/scorecards/{sid}", phone=P2)[1],
              lambda s: s["ocr_status"] not in ("UPLOADING", "PROCESSING"), "OCR 처리")
check(f"업로드 이벤트 → OCR → DB 기록 (상태 {sc['ocr_status']}, 총 {sc['total_score']}타, "
      f"엔진 {(sc['parsed'] or {}).get('engine')})", sc["ocr_status"] != "FAILED", sc)
st, bad = ccall("POST", "/api/scorecards/upload-url", {"filename": "a.gif", "content_type": "image/gif", "size": 10},
                phone=P2)
check("지원하지 않는 형식 거부 (400)", st == 400, bad)

# 8) 통계
st, stats = call("GET", "/api/admin/stats")
t = stats["totals"]
check(f"매출 통계 (4개 루트·부·날짜별, 식음료 {t.get('fnb_revenue', 0):,}원 포함)", st == 200
      and len(stats["by_course"]) == 4 and len(stats["by_part"]) == 3 and t["revenue"] > 0 and t["fnb_revenue"] > 0
      and t["no_show"] >= 1, t)

# 9) 티타임 오픈
for off in range(20, 400):
    d = (date.today() + timedelta(days=off)).isoformat()
    if not call("GET", f"/api/tee-times?play_date={d}")[1]:
        break
st, op = call("POST", "/api/admin/tee-times/open", {"play_date": d, "parts": [1, 2, 3]})
check(f"티타임 오픈 생성 ({op.get('created')}팀)", st == 201 and op["created"] > 0, op)
st, op2 = call("POST", "/api/admin/tee-times/open", {"play_date": d, "parts": [1, 2, 3]})
check("중복 오픈 시 기존 티타임 유지", st == 201 and op2["created"] == 0 and op2["skipped_existing"] == op["created"])
_, rows = call("GET", f"/api/tee-times?play_date={d}&part_no=1")
times = sorted({r["tee_off"] for r in rows})
check(f"1부 티오프 7분 간격 ({times[0]}, {times[1]}, {times[2]} ...)", times[:3] == ["06:00", "06:07", "06:14"])
st, cl = call("POST", "/api/admin/settlement/close", {"play_date": d})
st2, cl2 = call("POST", "/api/admin/settlement/close", {"play_date": d})
check("일 마감 + 중복 마감 차단", st == 200 and cl["closed"] and st2 == 409, (cl, cl2))
st_f, _ = call("POST", "/api/admin/settlement/reopen", {"play_date": d}, role="FRONT")
st, ro = call("POST", "/api/admin/settlement/reopen", {"play_date": d})
st2, cl = call("POST", "/api/admin/settlement/close", {"play_date": d})
check(f"일 마감 취소(지배인만, 프런트 {st_f}) → 다시 마감", st_f == 403 and st == 200 and not ro["closed"]
      and st2 == 200 and cl["closed"], ro)
rep_ = cl.get("report") or {}
st_j, rj = call("GET", rep_.get("json", {}).get("url", "/none"))
st_c, _ = call("GET", rep_.get("csv", {}).get("url", "/none"))
check(f"일 마감 보고서 저장 ({rep_.get('json', {}).get('key', '-').rsplit('/', 1)[-1]}, JSON {st_j} · CSV {st_c})",
      st_j == 200 and st_c == 200 and rj and "lines" in rj and rj["play_date"] == d, rep_)

# 10) 배치 (batch_worker와 같은 함수)
st, b = call("POST", "/api/admin/batch/all")
tasks = ", ".join(x["task"] for x in b.get("results", []))
check(f"배치 수동 실행 ({tasks})", st == 200 and len(b["results"]) == 4, b)

# 11) 알림 기록
time.sleep(1)
_, notes = call("GET", "/api/admin/notifications?limit=300")
masked = {mask(p) for p in PHONES}
mine = [n for n in notes if n["to"] in masked]
events = {n["event"] for n in mine}
check(f"문자 알림 기록 ({', '.join(sorted(events))}, 받는 번호 예: {mask(PHONE)})",
      {"reservation.confirmed", "reservation.cancelled", "reservation.no_show", "reservation.no_show_cancelled",
       "waitlist.offered"} <= events and all("@" not in n["to"] for n in notes), events)

print(f"\n전체 {passed}개 검사 통과")
