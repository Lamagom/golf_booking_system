"""다중 서버 모의 검증 (개발자용): Elastic Beanstalk에서 API 서버 2대가 ALB 뒤에 있는 상황을 로컬에서 재현.

  프록시(라운드 로빈, ALB 흉내) ─┬─ API 서버 A (SERVED_BY "i-web-a (us-east-1a)")
                                 └─ API 서버 B (SERVED_BY "i-web-b (us-east-1b)")
  두 서버가 같은 MySQL(RDS) · Redis · 모의 AWS(DynamoDB/SQS/S3/SNS/SSM)를 공유합니다.

검증 항목
  1. deploy/eb/initdb.sh (리더 1대에서만 DB 초기화) 동작, 서버는 SEED_ON_STARTUP=false로 기동
  2. 로그인 서명 키를 Parameter Store(/golf/auth-secret)에서 공유 → A에서 받은 토큰이 B에서도 통과
  3. 스모크 테스트 전체를 프록시 경유로 실행 (요청이 A/B로 번갈아 감)
  4. 동시 예약 10건이 두 서버로 나뉘어도 1건만 성공 (DynamoDB 조건부 쓰기)
  5. 장애 조치: B를 종료 → 프록시가 A로만 보냄(무중단) → B 재기동 후 다시 분산

준비는 aws_local_e2e.py와 같음 (moto_server -p 5055, redis-server, MySQL/MariaDB).
실행: python tests/multi_server_e2e.py --mysql-user admin --mysql-password '...'
"""
import argparse
import http.client
import http.server
import itertools
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--moto", default="http://127.0.0.1:5055")
ap.add_argument("--mysql-host", default="127.0.0.1")
ap.add_argument("--mysql-user", default="admin")
ap.add_argument("--mysql-password", default="P@ss:w/rd#1")
ap.add_argument("--redis", default="redis://127.0.0.1:6379/0")
ap.add_argument("--port", type=int, default=8030, help="프록시(ALB 흉내) 포트, 서버는 +1, +2")
args = ap.parse_args()

REGION = "us-east-1"
PARAM = "/golf/auth-secret"
ENV = {
    "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_REGION": REGION,
    "AWS_DEFAULT_REGION": REGION, "AWS_ENDPOINT_URL": args.moto, "NO_PROXY": "127.0.0.1,localhost",
    "no_proxy": "127.0.0.1,localhost", "APP_ENV": "aws-mock", "DB_SECRET_ID": "golf/rds/mysql", "DB_NAME": "golfdb",
    "STORAGE_BACKEND": "s3", "QUEUE_BACKEND": "sqs", "LOCK_BACKEND": "dynamodb", "CACHE_BACKEND": "redis",
    "OCR_BACKEND": "rekognition", "NOTIFIER_BACKEND": "sns", "METRICS_BACKEND": "cloudwatch",
    "S3_BUCKET": "golf-scorecards-test", "LOCK_TABLE": "golf-teetime-locks", "REDIS_URL": args.redis,
    "SERVE_FRONTEND": "false", "TZ": os.environ.get("TZ", "Asia/Seoul"),
    "SEED_ON_STARTUP": "false", "AUTH_SECRET_PARAM": PARAM, "STAFF_AUTH": "true",
}
os.environ.update(ENV)
os.environ.pop("AUTH_SECRET", None)
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
    os.environ.pop(k, None)

import boto3  # noqa: E402

G, R, C, B, X = "\033[92m", "\033[91m", "\033[96m", "\033[1m", "\033[0m"
results: list[tuple[str, bool, str]] = []


def step(msg):
    print(f"\n{B}=== {msg}{X}")


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"  {G + 'PASS' if ok else R + 'FAIL'}{X} {name}  {detail}")


# ---------------------------------------------------------------- 1. 모의 리소스
step("모의 AWS 리소스 (Secrets Manager, SSM Parameter Store, DynamoDB, SQS+DLQ, S3, SNS)")
sm = boto3.client("secretsmanager")
secret = {"username": args.mysql_user, "password": args.mysql_password, "engine": "mysql",
          "host": args.mysql_host, "port": 3306, "dbInstanceIdentifier": "golf-db"}
try:
    sm.create_secret(Name="golf/rds/mysql", SecretString=json.dumps(secret))
except sm.exceptions.ResourceExistsException:
    sm.put_secret_value(SecretId="golf/rds/mysql", SecretString=json.dumps(secret))

ssm = boto3.client("ssm")
ssm.put_parameter(Name=PARAM, Type="SecureString", Value=os.urandom(32).hex(), Overwrite=True)

ddb = boto3.client("dynamodb")
if "golf-teetime-locks" not in ddb.list_tables()["TableNames"]:
    ddb.create_table(TableName="golf-teetime-locks", BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "lock_key", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "lock_key", "KeyType": "HASH"}])
for item in ddb.scan(TableName="golf-teetime-locks").get("Items", []):
    ddb.delete_item(TableName="golf-teetime-locks", Key={"lock_key": item["lock_key"]})

sqs = boto3.client("sqs")
dlq_url = sqs.create_queue(QueueName="golf-booking-dlq")["QueueUrl"]
dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
queue_url = sqs.create_queue(QueueName="golf-booking-queue", Attributes={
    "VisibilityTimeout": "3",
    "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"})})["QueueUrl"]
for url in (queue_url, dlq_url):
    try:
        sqs.purge_queue(QueueUrl=url)
    except sqs.exceptions.PurgeQueueInProgress:
        pass
s3 = boto3.client("s3")
s3.create_bucket(Bucket="golf-scorecards-test")
topic_arn = boto3.client("sns").create_topic(Name="golf-notifications")["TopicArn"]
os.environ.update({"SQS_QUEUE_URL": queue_url, "SQS_DLQ_URL": dlq_url, "SNS_TOPIC_ARN": topic_arn})
print("  SSM:", PARAM, "/ queue:", queue_url)

# ---------------------------------------------------------------- 2. initdb.sh (leader_only 흉내)
step("deploy/eb/initdb.sh: 리더 1대에서만 DB 초기화 (EB get-config 흉내)")
tmp = Path(tempfile.mkdtemp(prefix="golf-eb-"))
eb_env = {k: os.environ[k] for k in list(ENV) + ["SQS_QUEUE_URL", "SQS_DLQ_URL", "SNS_TOPIC_ARN"]}


def run_initdb(reset: bool) -> subprocess.CompletedProcess:
    cfg = tmp / "env.json"
    cfg.write_text(json.dumps({**eb_env, "INIT_DB_RESET": "true" if reset else "false"}))
    fake = tmp / "get-config"
    fake.write_text(f"#!/bin/sh\ncat {cfg}\n")
    fake.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "EB_GET_CONFIG": str(fake),
           "VIRTUAL_ENV": sys.prefix}   # 실제 EB에서는 get-config 값만으로 환경을 만듦
    return subprocess.run(["bash", "deploy/eb/initdb.sh"], cwd=ROOT, env=env, capture_output=True, text=True)


r1 = run_initdb(reset=True)
print("  " + (r1.stdout.strip().splitlines() or ["(출력 없음)"])[-1])
check("initdb.sh INIT_DB_RESET=true", r1.returncode == 0, r1.stderr.strip()[-300:] if r1.returncode else "")
r2 = run_initdb(reset=False)
check("initdb.sh 재배포(기존 데이터 유지)", r2.returncode == 0, (r2.stdout.strip().splitlines() or [""])[-1])

# ---------------------------------------------------------------- 3. 서버 2대 + 프록시
step("API 서버 2대 기동 (SEED_ON_STARTUP=false, 서명 키는 Parameter Store)")
SERVERS = {"A": (args.port + 1, "i-web-a (us-east-1a)"), "B": (args.port + 2, "i-web-b (us-east-1b)")}
procs: dict[str, subprocess.Popen] = {}


def start(name):
    port, label = SERVERS[name]
    env = {**os.environ, "SERVED_BY": label}
    procs[name] = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                                   cwd=ROOT, env=env, stdout=open(f"/tmp/multi-{name}.log", "w"),
                                   stderr=subprocess.STDOUT)
    for _ in range(80):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as res:
                return json.loads(res.read())
        except Exception:
            time.sleep(0.25)
    raise SystemExit(f"서버 {name} 기동 실패 (/tmp/multi-{name}.log)")


for n in SERVERS:
    h = start(n)
    print(f"  서버 {n}: 포트 {SERVERS[n][0]}  served_by={h['served_by']['label']}  db={h['db_connected']}")


class Balancer:
    """ALB 흉내: 라운드 로빈, 연결이 안 되는 대상은 건너뜀 (헬스 체크 실패 대상 제외와 같은 효과)."""

    def __init__(self):
        self.cycle = itertools.cycle(list(SERVERS))
        self.lock = threading.Lock()
        self.hits = Counter()

    def forward(self, method, path, headers, body):
        last = None
        for _ in range(len(SERVERS)):
            with self.lock:
                name = next(self.cycle)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", SERVERS[name][0], timeout=60)
                conn.request(method, path, body=body, headers=headers)
                res = conn.getresponse()
                data = res.read()
                self.hits[name] += 1
                return res.status, res.getheaders(), data
            except (ConnectionError, OSError) as exc:
                last = exc
        return 502, [("Content-Type", "text/plain")], f"bad gateway: {last}".encode()


LB = Balancer()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _proxy(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        status, res_headers, data = LB.forward(self.command, self.path, headers, body)
        self.send_response(status)
        for k, v in res_headers:
            if k.lower() not in ("transfer-encoding", "connection", "content-length", "date", "server"):
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _proxy

    def log_message(self, *a):
        pass


class ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


proxy = ThreadingServer(("127.0.0.1", args.port), Handler)
threading.Thread(target=proxy.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{args.port}"
print(f"  프록시(ALB 흉내): {BASE}")

# ---------------------------------------------------------------- 4. Lambda 이벤트 소스 흉내
os.environ["METRICS_BACKEND"] = "emf"
os.environ["AWS_LAMBDA_FUNCTION_NAME"] = "lambda-emulator"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from lambdas import booking_worker, score_ocr_worker  # noqa: E402
from app.adapters import get_ocr  # noqa: E402
from scorecard_fixture import fake_detections  # noqa: E402

get_ocr().client.detect_text = lambda **kw: {"TextDetections": fake_detections()}  # Rekognition stub
stop = threading.Event()


def sqs_poller():
    while not stop.is_set():
        msgs = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10, WaitTimeSeconds=1,
                                   AttributeNames=["All"], MessageAttributeNames=["All"]).get("Messages", [])
        if not msgs:
            continue
        event = {"Records": [{
            "messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"],
            "attributes": m.get("Attributes", {}),
            "messageAttributes": {k: {"stringValue": v.get("StringValue"), "dataType": v.get("DataType")}
                                  for k, v in m.get("MessageAttributes", {}).items()},
            "eventSource": "aws:sqs"} for m in msgs]}
        failed = {f["itemIdentifier"] for f in booking_worker.handler(event, None)["batchItemFailures"]}
        for m in msgs:
            if m["MessageId"] not in failed:
                sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=m["ReceiptHandle"])


def s3_poller():
    seen = set()
    while not stop.is_set():
        for obj in s3.list_objects_v2(Bucket="golf-scorecards-test", Prefix="scorecards/").get("Contents", []):
            if obj["Key"] not in seen:
                seen.add(obj["Key"])
                score_ocr_worker.handler({"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Post",
                                                      "s3": {"bucket": {"name": "golf-scorecards-test"},
                                                             "object": {"key": obj["Key"], "size": obj["Size"]}}}]}, None)
        time.sleep(0.5)


for fn in (sqs_poller, s3_poller):
    threading.Thread(target=fn, daemon=True).start()


def call(base, path, token=None, data=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                                 method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, json.loads(res.read() or b"null"), res.headers.get("X-Served-By")
    except urllib.error.HTTPError as e:
        return e.code, None, e.headers.get("X-Served-By")


try:
    # ------------------------------------------------------------ 5. 토큰 공유
    step("로그인 서명 키 공유: 서버 A에서 로그인 → 서버 B에서 관리자 API 호출")
    A = f"http://127.0.0.1:{SERVERS['A'][0]}"
    Bsrv = f"http://127.0.0.1:{SERVERS['B'][0]}"
    st, body, who = call(A, "/api/admin/login", data={"login_id": "manager", "pin": "1111"})
    token = body["token"] if st == 200 else ""
    check("A에서 로그인", st == 200, f"served_by={who}")
    st, me, who = call(Bsrv, "/api/admin/me", token)
    check("A 토큰으로 B 호출", st == 200 and me and me.get("role") == "MANAGER", f"status={st} served_by={who}")
    st, _, _ = call(Bsrv, "/api/admin/me", token[:-2] + ("00" if not token.endswith("00") else "11"))
    check("위조 토큰은 B에서도 거부", st == 401, f"status={st}")

    # ------------------------------------------------------------ 6. 스모크 테스트 (프록시 경유)
    step("스모크 테스트 전체를 프록시 경유로 실행 (요청이 A/B로 분산)")
    before = Counter(LB.hits)
    r = subprocess.run([sys.executable, "tests/smoke_test.py", BASE, "--image", "docs/sample_scorecard.png",
                        "--timeout", "40"], cwd=ROOT, env=os.environ.copy(), capture_output=True, text=True)
    tail = [ln for ln in r.stdout.splitlines() if ln.strip()][-3:]
    print("  " + "\n  ".join(tail))
    hits = {k: LB.hits[k] - before[k] for k in SERVERS}
    check("스모크 테스트 (프록시 경유)", r.returncode == 0, f"요청 분산 {hits}")
    check("두 서버 모두 요청 처리", all(v > 0 for v in hits.values()))

    # ------------------------------------------------------------ 7. 동시 예약 (서버 2대)
    step("동시 예약 10건 (서버 2대로 나뉘어도 1건만 성공)")
    r = subprocess.run([sys.executable, "load_test.py", BASE, "-n", "10", "--watch", "30"], cwd=ROOT,
                       env=os.environ.copy(), capture_output=True, text=True)
    out = r.stdout
    print("  " + "\n  ".join(ln for ln in out.splitlines() if ln.strip())[-1800:].replace("\n", "\n  ")[-1800:])
    check("load_test 종료코드", r.returncode == 0)
    check("두 서버가 동시 요청을 나눠 받음", "i-web-a" in out and "i-web-b" in out)

    # ------------------------------------------------------------ 8. 장애 조치
    step("장애 조치: 서버 B 종료 → A가 계속 응답 → B 재기동(ASG 교체 흉내) 후 다시 분산")
    procs["B"].terminate()
    procs["B"].wait(timeout=10)
    seen, errors = Counter(), 0
    for _ in range(10):
        st, body, who = call(BASE, "/api/health")
        seen[who] += 1
        errors += st != 200
    check("B 종료 중 10회 요청 무중단", errors == 0 and set(seen) == {SERVERS["A"][1]}, dict(seen))
    st, me, _ = call(BASE, "/api/admin/me", token)
    check("B 종료 중에도 로그인 유지", st == 200)
    start("B")
    seen = Counter(call(BASE, "/api/health")[2] for _ in range(10))
    check("B 복구 후 다시 분산", len(seen) == 2, dict(seen))
    st, me, who = call(Bsrv, "/api/admin/me", token)
    check("새로 뜬 B도 같은 토큰 인정", st == 200, f"served_by={who}")
finally:
    stop.set()
    proxy.shutdown()
    for p in procs.values():
        p.terminate()

passed = sum(ok for _, ok, _ in results)
print(f"\n{B}결과: {passed}/{len(results)} 통과{X}")
sys.exit(0 if passed == len(results) else 1)
