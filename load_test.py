"""동시 예약 충돌 시연 스크립트 (표준 라이브러리만 사용, Windows/Mac 공용).

같은 티타임에 N명이 '동시에' 예약을 누르면 1건만 선점에 성공하고 나머지는 거절되는 것을 보여 준 뒤,
성공한 1건이 SQS → Lambda → RDS 확정(CONFIRMED)까지 가는 과정을 실시간으로 추적합니다.

사용 예)
  python load_test.py                                   # 로컬 http://127.0.0.1:8000, 내일 첫 빈 티타임, 10명
  python load_test.py https://dxxxx.cloudfront.net      # AWS (CloudFront)
  python load_test.py https://dxxxx.cloudfront.net -n 20 --date 2026-12-20
  python load_test.py <URL> --dlq                       # 장애 주입: 성공 건이 워커에서 실패 → 재시도 → DLQ
"""
import argparse
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

os.system("")  # Windows 터미널 ANSI 색상 활성화
G, R, Y, C, B, D, X = "\033[92m", "\033[91m", "\033[93m", "\033[96m", "\033[1m", "\033[2m", "\033[0m"
REASON = {
    "LOCK_CONFLICT": "DynamoDB 조건부 쓰기 실패 (이미 선점됨)",
    "ALREADY_BOOKED": "RDS 상태 확인: 이미 예약됨",
    "DB_CONFLICT": "RDS 조건부 UPDATE 실패 (버전 충돌)",
    "BUSY": "다른 요청 처리 중",
    "LIMIT_DAY": "1인 한도: 같은 날 이미 예약 있음",
    "LIMIT_TOTAL": "1인 한도: 남은 예약 수 초과",
    "WAITLIST_OFFERED": "대기자 우선 예약 시간",
}

ap = argparse.ArgumentParser(description="동시 예약 충돌 시연")
ap.add_argument("base", nargs="?", default="http://127.0.0.1:8000")
ap.add_argument("-n", "--requests", type=int, default=10, help="동시 요청 수 (기본 10)")
ap.add_argument("--date", help="라운드 날짜 YYYY-MM-DD (기본: 내일)")
ap.add_argument("--tee-time-id", type=int, help="티타임 ID 직접 지정")
ap.add_argument("--dlq", action="store_true", help="장애 주입 (예약자명 DLQ-TEST)")
ap.add_argument("--watch", type=int, default=90, help="확정 추적 최대 초 (기본 90)")
args = ap.parse_args()
BASE = args.base.rstrip("/")


def call(method, path, body=None, token=None, customer=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if customer:
        headers["X-Customer-Token"] = customer
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status, json.loads(res.read() or b"null"), res.headers
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null"), e.headers
        except ValueError:
            return e.code, {"detail": "응답 해석 실패"}, e.headers


def pick_tee_time():
    if args.tee_time_id:
        return {"id": args.tee_time_id, "play_date": "-", "part_name": "-", "tee_off": "-", "course_code": "-"}
    start = date.fromisoformat(args.date) if args.date else date.today() + timedelta(days=1)
    for off in range(0, 10):
        d = (start + timedelta(days=off)).isoformat()
        st, rows, _ = call("GET", f"/api/tee-times?play_date={d}")
        free = [r for r in rows or [] if r.get("bookable")]
        if free:
            return free[len(free) // 2]
    sys.exit(f"{R}예약 가능한 티타임이 없습니다.{X}")


print(f"{B}⛳ 동시 예약 충돌 시연{X}  대상: {C}{BASE}{X}")
st, health, _ = call("GET", "/api/health")
if st != 200:
    sys.exit(f"{R}서버 연결 실패: {st} {health}{X}")
pipe = health.get("adapters", {})
AWS_LOCK, AWS_QUEUE = pipe.get("lock") == "dynamodb", pipe.get("queue") == "sqs"
if not AWS_LOCK:
    REASON["LOCK_CONFLICT"] = "선점 잠금 충돌 (로컬 잠금, AWS에서는 DynamoDB)"
print(f"{D}구성: 잠금={pipe.get('lock')} · 큐={pipe.get('queue')} · DB={health.get('database')} · 알림={pipe.get('notifier')}{X}")

tt = pick_tee_time()
print(f"\n대상 티타임 #{tt['id']}  {tt['play_date']} {tt['part_name']} {tt.get('route', tt['course_code'])} 코스 {B}{tt['tee_off']}{X}")
print(f"{args.requests}명이 동시에 예약 버튼을 누릅니다...\n")

barrier = threading.Barrier(args.requests)
RUN = random.randint(7000, 7999)
results = [None] * args.requests


def worker(i):
    name = "DLQ-TEST" if args.dlq else f"고객{i + 1:02d}"
    # 실행마다 다른 번호 (1인 하루 1팀 한도에 이전 실행 기록이 걸리지 않게), 처음 예약이라 비밀번호가 새로 정해짐
    body = {"tee_time_id": tt["id"], "customer_name": name, "phone": f"010-{RUN:04d}-{i + 1:04d}", "pin": "1234", "players": 4}
    barrier.wait()  # 모든 스레드가 준비되면 동시에 출발
    t0 = time.perf_counter()
    st, data, headers = call("POST", "/api/reservations", body)
    results[i] = {"i": i, "status": st, "data": data or {}, "ms": (time.perf_counter() - t0) * 1000,
                  "server": (headers.get("X-Served-By") if headers else None) or "-"}


threads = [threading.Thread(target=worker, args=(i,)) for i in range(args.requests)]
for t in threads:
    t.start()
for t in threads:
    t.join()

print(f"{B}{'요청':<6}{'고객':<10}{'HTTP':<6}{'결과':<14}{'응답(ms)':>9}  사유{X}")
print("─" * 78)
winner = None
for r in sorted(results, key=lambda x: x["ms"]):
    d = r["data"]
    if r["status"] == 202:
        winner = d
        print(f"#{r['i'] + 1:<5}고객{r['i'] + 1:02d}    {G}{r['status']:<6}✅ 선점 성공{X}   {r['ms']:>8.0f}  "
              f"예약 #{d.get('id')} {d.get('status')} → 확정 메시지 전송({d.get('pipeline', {}).get('queue')})")
    else:
        code = d.get("code", "")
        print(f"#{r['i'] + 1:<5}고객{r['i'] + 1:02d}    {R}{r['status']:<6}⛔ 거절{X}       {r['ms']:>8.0f}  "
              f"{REASON.get(code, d.get('detail', ''))} {D}[{code}]{X}")
ok = sum(1 for r in results if r["status"] == 202)
rejected = sum(1 for r in results if r["status"] == 409)
others = args.requests - ok - rejected
print("─" * 78)
color = G if ok == 1 else R
print(f"{B}결과: {color}성공 {ok}건{X}{B} / 거절 {rejected}건{X}" + (f" / 기타 {others}건" if others else "")
      + f"   {D}(중복 예약 0건 = {'통과' if ok == 1 else '실패'}){X}")
servers = {}
for r in results:
    servers[r["server"]] = servers.get(r["server"], 0) + 1
print(f"{D}처리 서버 분포 (Elastic Beanstalk 인스턴스): "
      + ", ".join(f"{k} {v}건" for k, v in sorted(servers.items())) + X)
if len(servers) > 1:
    print(f"{G}서버 {len(servers)}대가 나눠 받았는데도 1건만 성공 → 잠금이 서버 밖(DynamoDB·RDS)에 있어 정확합니다.{X}")

if not winner:
    sys.exit(1)

print(f"\n{B}성공한 예약 #{winner['id']}의 비동기 확정 추적{X} (API는 202로 즉시 응답, 워커가 확정)")
t0, last = time.time(), None
ctoken = winner.get("customer_token")   # 예약 응답에 들어 있는 고객 토큰으로 진행 상태 조회
while time.time() - t0 < args.watch:
    st, cur, _ = call("GET", f"/api/reservations/{winner['id']}", customer=ctoken)
    status = (cur or {}).get("status")
    if status != last:
        mark = {"LOCKED": Y + ("🔒 LOCKED (DynamoDB 선점 + RDS 임시 확보, SQS 대기)" if AWS_QUEUE
                               else "🔒 LOCKED (선점 + DB 임시 확보, 로컬 큐 대기)"),
                "CONFIRMED": G + ("✅ CONFIRMED (Lambda booking_worker가 RDS에 확정 저장, SNS 확정 문자 발행)" if AWS_QUEUE
                                  else "✅ CONFIRMED (로컬 워커가 확정, 알림 로그 기록)"),
                "CANCELLED": R + "❌ CANCELLED"}.get(status, status)
        print(f"  {datetime.now():%H:%M:%S}  +{time.time() - t0:5.1f}s  {mark}{X}")
        last = status
    if status in ("CONFIRMED", "CANCELLED"):
        break
    time.sleep(0.5)
else:
    print(f"  {Y}{args.watch}초 안에 확정되지 않았습니다." +
          (" (장애 주입: SQS 재시도 3회 후 DLQ로 이동 → CloudWatch 알람 확인)" if args.dlq else "") + X)

st, login, _ = call("POST", "/api/admin/login", {"login_id": "manager", "pin": "1111"})   # 시연 지배인 계정
st, sysinfo, _ = call("GET", "/api/admin/system", token=login.get("token") if st == 200 else None)
if st == 200:
    q = sysinfo.get("queue", {})
    dlq = q.get("dlq") if isinstance(q.get("dlq"), int) else 0
    print(f"\n{D}큐 상태: {json.dumps(q.get('queue', {k: q.get(k) for k in ('pending', 'processed')}), ensure_ascii=False)} · DLQ {dlq}건{X}")
sys.exit(0 if ok == 1 else 1)
