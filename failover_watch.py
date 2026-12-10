"""장애 조치(Failover) 시연: 0.5초마다 /api/health를 불러 어느 서버(AZ)가 응답하는지 실시간 표시.
발표 중 EC2 콘솔에서 Beanstalk 인스턴스 1대를 '종료'하면, 응답이 남은 AZ로 넘어가고
Auto Scaling이 새 인스턴스를 띄워 다시 2대로 돌아오는 과정을 보여 줍니다.

    python failover_watch.py https://dxxxx.cloudfront.net            # Ctrl+C로 종료
    python failover_watch.py https://dxxxx.cloudfront.net --seconds 600
"""
import argparse
import json
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://127.0.0.1:8000")
ap.add_argument("--seconds", type=int, default=900, help="최대 관찰 시간 (기본 15분)")
ap.add_argument("--interval", type=float, default=0.5)
args = ap.parse_args()
URL = args.base.rstrip("/") + "/api/health"
G, R, Y, D, X = "\033[92m", "\033[91m", "\033[93m", "\033[2m", "\033[0m"

seen, fails, last = Counter(), 0, None
start = time.time()
print(f"관찰 대상: {URL}  (Ctrl+C 종료)\n")
try:
    while time.time() - start < args.seconds:
        t0 = time.perf_counter()
        try:
            req = urllib.request.Request(URL, headers={"Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=5) as res:
                body = json.loads(res.read())
                who = (body.get("served_by") or {}).get("label") or res.headers.get("X-Served-By", "?")
                ok = res.status == 200 and body.get("db_connected")
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            who, ok = f"오류: {getattr(exc, 'code', '') or exc}", False
        ms = (time.perf_counter() - t0) * 1000
        seen[who] += 1
        fails += 0 if ok else 1
        mark = f"{G}●{X}" if ok else f"{R}✖{X}"
        new = f" {Y}← 새 서버{X}" if ok and seen[who] == 1 and last is not None else ""
        print(f"{datetime.now():%H:%M:%S} {mark} {who:<40} {ms:6.0f}ms{new}")
        last = who
        time.sleep(args.interval)
except KeyboardInterrupt:
    pass
total = sum(seen.values())
print(f"\n{D}요청 {total}건 · 실패 {fails}건 ({fails / max(1, total) * 100:.1f}%){X}")
for who, n in seen.most_common():
    print(f"  {who}: {n}건")
