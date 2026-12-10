"""모의 AWS 통합 테스트 (개발자용). 실제 AWS 없이 Phase 3 전체 경로를 한 번에 검증합니다.

  API(FastAPI, AWS 모드) ─ DynamoDB 잠금 / SQS / S3 Presigned / SNS / CloudWatch  → moto 서버
                        ─ Redis 캐시                                                → 로컬 redis-server
                        ─ RDS(MySQL) 접속 정보는 Secrets Manager에서 로드          → 로컬 MySQL/MariaDB
  Lambda 3종은 이 스크립트가 SQS 폴링·S3 이벤트를 흉내 내며 실제 handler 함수를 호출합니다.
  Rekognition은 moto가 실제 OCR을 하지 않으므로, 시연용 카드와 같은 내용의 응답으로 대체(stub)합니다.

준비: pip install "moto[server]" redis  /  moto_server -p 5055  /  redis-server  /  MySQL(golfdb, admin 계정)
실행: python tests/aws_local_e2e.py --mysql-user admin --mysql-password '...'
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--moto", default="http://127.0.0.1:5055")
ap.add_argument("--mysql-host", default="127.0.0.1")
ap.add_argument("--mysql-user", default="admin")
ap.add_argument("--mysql-password", default="P@ss:w/rd#1")
ap.add_argument("--redis", default="redis://127.0.0.1:6379/0")
ap.add_argument("--port", type=int, default=8020)
args = ap.parse_args()

REGION = "us-east-1"
ENV = {
    "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_REGION": REGION,
    "AWS_DEFAULT_REGION": REGION, "AWS_ENDPOINT_URL": args.moto, "NO_PROXY": "127.0.0.1,localhost",
    "no_proxy": "127.0.0.1,localhost", "APP_ENV": "aws-mock", "DB_SECRET_ID": "golf/rds/mysql", "DB_NAME": "golfdb",
    "STORAGE_BACKEND": "s3", "QUEUE_BACKEND": "sqs", "LOCK_BACKEND": "dynamodb", "CACHE_BACKEND": "redis",
    "OCR_BACKEND": "rekognition", "NOTIFIER_BACKEND": "sns", "METRICS_BACKEND": "cloudwatch",
    "S3_BUCKET": "golf-scorecards-test", "LOCK_TABLE": "golf-teetime-locks", "REDIS_URL": args.redis,
    "SERVE_FRONTEND": "false", "TZ": os.environ.get("TZ", "Asia/Seoul"),
}
os.environ.update(ENV)
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
    os.environ.pop(k, None)

import boto3  # noqa: E402


def step(msg):
    print(f"\n=== {msg}")


# ---------------------------------------------------------------- 1. 모의 리소스 생성
step("모의 AWS 리소스 생성 (Secrets Manager, DynamoDB, SQS+DLQ, S3, SNS)")
sm = boto3.client("secretsmanager")
secret = {"username": args.mysql_user, "password": args.mysql_password, "engine": "mysql",
          "host": args.mysql_host, "port": 3306, "dbInstanceIdentifier": "golf-db"}
try:
    sm.create_secret(Name="golf/rds/mysql", SecretString=json.dumps(secret))
except sm.exceptions.ResourceExistsException:
    sm.put_secret_value(SecretId="golf/rds/mysql", SecretString=json.dumps(secret))

ddb = boto3.client("dynamodb")
if "golf-teetime-locks" not in ddb.list_tables()["TableNames"]:
    ddb.create_table(TableName="golf-teetime-locks", BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "lock_key", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "lock_key", "KeyType": "HASH"}])
    ddb.update_time_to_live(TableName="golf-teetime-locks",
                            TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"})

sqs = boto3.client("sqs")
dlq_url = sqs.create_queue(QueueName="golf-booking-dlq")["QueueUrl"]
dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
queue_url = sqs.create_queue(QueueName="golf-booking-queue", Attributes={
    "VisibilityTimeout": "3",
    "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"})})["QueueUrl"]
for _url in (queue_url, dlq_url):
    try:
        sqs.purge_queue(QueueUrl=_url)
    except sqs.exceptions.PurgeQueueInProgress:  # 60초 안에 다시 실행한 경우
        pass

s3 = boto3.client("s3")
s3.create_bucket(Bucket="golf-scorecards-test")
sns = boto3.client("sns")
topic_arn = sns.create_topic(Name="golf-notifications")["TopicArn"]
alert_arn = sns.create_topic(Name="golf-alerts")["TopicArn"]
# SNS → Lambda(notify_worker) 구독 흉내: moto는 Lambda를 호출하지 않으므로 SNS → SQS 탭 큐로 받아 handler에 전달
tap_url = sqs.create_queue(QueueName="golf-sns-tap")["QueueUrl"]
tap_arn = sqs.get_queue_attributes(QueueUrl=tap_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
for arn in (topic_arn, alert_arn):
    sns.subscribe(TopicArn=arn, Protocol="sqs", Endpoint=tap_arn)
os.environ.update({"SQS_QUEUE_URL": queue_url, "SQS_DLQ_URL": dlq_url, "SNS_TOPIC_ARN": topic_arn})
print("queue:", queue_url, "\ndlq:", dlq_url, "\ntopic:", topic_arn)

# ---------------------------------------------------------------- 2. DB 초기화 + API 기동
step("RDS(MySQL) 초기화 + API 서버 기동 (AWS 모드)")
subprocess.run([sys.executable, "init_db.py", "--reset"], cwd=ROOT, env=os.environ.copy(), check=True)
api = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(args.port)], cwd=ROOT,
                       env=os.environ.copy(), stdout=open("/tmp/e2e-api.log", "w"), stderr=subprocess.STDOUT)
base = f"http://127.0.0.1:{args.port}"
for _ in range(60):
    try:
        with urllib.request.urlopen(base + "/api/health", timeout=2) as r:
            print(r.read().decode())
            break
    except Exception:
        time.sleep(0.5)

# ---------------------------------------------------------------- 3. Lambda 이벤트 소스 흉내
os.environ["METRICS_BACKEND"] = "emf"
os.environ["AWS_LAMBDA_FUNCTION_NAME"] = "lambda-emulator"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from lambdas import batch_worker, booking_worker, notify_worker, score_ocr_worker  # noqa: E402
from app.adapters import get_ocr  # noqa: E402
from scorecard_fixture import fake_detections  # noqa: E402

get_ocr().client.detect_text = lambda **kw: {"TextDetections": fake_detections()}  # Rekognition stub
stop = threading.Event()
stats = {"sqs_batches": 0, "sqs_failures": 0, "s3_events": 0, "sns_deliveries": 0}


def sqs_poller():
    """Lambda 이벤트 소스 매핑 흉내: 받기 → handler → 성공 건만 삭제 (실패 건은 재시도 → 3회 후 DLQ)."""
    while not stop.is_set():
        res = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10, WaitTimeSeconds=1,
                                  AttributeNames=["All"], MessageAttributeNames=["All"])
        msgs = res.get("Messages", [])
        if not msgs:
            continue
        event = {"Records": [{
            "messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"],
            "attributes": m.get("Attributes", {}),
            "messageAttributes": {k: {"stringValue": v.get("StringValue"), "dataType": v.get("DataType")}
                                  for k, v in m.get("MessageAttributes", {}).items()},
            "eventSource": "aws:sqs"} for m in msgs]}
        out = booking_worker.handler(event, None)
        failed = {f["itemIdentifier"] for f in out["batchItemFailures"]}
        stats["sqs_batches"] += 1
        stats["sqs_failures"] += len(failed)
        for m in msgs:
            if m["MessageId"] not in failed:
                sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=m["ReceiptHandle"])


def s3_poller():
    """S3 ObjectCreated 알림 흉내: scorecards/ 접두사의 새 객체마다 score_ocr_worker 호출."""
    seen = set()
    while not stop.is_set():
        for obj in s3.list_objects_v2(Bucket="golf-scorecards-test", Prefix="scorecards/").get("Contents", []):
            if obj["Key"] in seen:
                continue
            seen.add(obj["Key"])
            score_ocr_worker.handler({"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Post",
                                                  "s3": {"bucket": {"name": "golf-scorecards-test"},
                                                         "object": {"key": obj["Key"], "size": obj["Size"]}}}]}, None)
            stats["s3_events"] += 1
        time.sleep(0.5)


def sns_poller():
    """SNS → Lambda 구독 흉내: 탭 큐의 SNS 봉투를 Lambda SNS 이벤트 형식으로 바꿔 notify_worker 호출."""
    while not stop.is_set():
        for m in sqs.receive_message(QueueUrl=tap_url, MaxNumberOfMessages=10, WaitTimeSeconds=1).get("Messages", []):
            env = json.loads(m["Body"])
            event = {"Records": [{"EventSource": "aws:sns", "Sns": {
                "MessageId": env.get("MessageId"), "TopicArn": env.get("TopicArn"), "Subject": env.get("Subject"),
                "Message": env.get("Message"), "MessageAttributes": env.get("MessageAttributes", {})}}]}
            try:
                notify_worker.handler(event, None)
                stats["sns_deliveries"] += 1
                sqs.delete_message(QueueUrl=tap_url, ReceiptHandle=m["ReceiptHandle"])
            except LookupError:
                pass  # 기록 커밋 전이면 다음 수신 때 재시도 (SNS 재시도와 같은 효과)


threads = [threading.Thread(target=fn, daemon=True) for fn in (sqs_poller, s3_poller, sns_poller)]
for t in threads:
    t.start()

# ---------------------------------------------------------------- 4. 스모크 테스트 (AWS 모드)
ok = True
try:
    step("스모크 테스트 (DynamoDB·SQS·Lambda·S3·Rekognition·SNS·Redis·MySQL 경로)")
    r = subprocess.run([sys.executable, "tests/smoke_test.py", base, "--image", "docs/sample_scorecard.png",
                        "--timeout", "40"], cwd=ROOT, env=os.environ.copy())
    ok = r.returncode == 0

    step("DLQ 시나리오: 장애 주입 예약 → 3회 재시도 → DLQ")
    req = urllib.request.Request(base + "/api/tee-times?play_date=" + time.strftime("%Y-%m-%d", time.localtime(time.time() + 6 * 86400)))
    rows = json.loads(urllib.request.urlopen(req).read())
    tt = next(x for x in rows if x["bookable"])
    body = json.dumps({"tee_time_id": tt["id"], "customer_name": "DLQ-TEST",
                       "phone": f"010-0000-{int(time.time()) % 10000:04d}", "pin": "1234", "players": 4}).encode()
    urllib.request.urlopen(urllib.request.Request(base + "/api/reservations", data=body, method="POST",
                                                  headers={"Content-Type": "application/json"}))
    for _ in range(60):
        depth = int(sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["ApproximateNumberOfMessages"])
                    ["Attributes"]["ApproximateNumberOfMessages"])
        if depth:
            break
        time.sleep(1)
    print(f"DLQ 메시지 수: {depth}  (워커 실패 누계 {stats['sqs_failures']})")
    ok = ok and depth >= 1

    step("batch_worker (EventBridge 입력 {'task':'all'})")
    print(json.dumps(batch_worker.handler({"task": "all"}, None), ensure_ascii=False)[:600])

    step("관리자 파이프라인 상태 / DynamoDB 잠금 잔여 / SNS 발송 기록")
    login = urllib.request.Request(base + "/api/admin/login", data=json.dumps({"login_id": "manager", "pin": "1111"}).encode(),
                                   headers={"Content-Type": "application/json"})
    auth = {"Authorization": "Bearer " + json.loads(urllib.request.urlopen(login).read())["token"]}
    get = lambda path: json.loads(urllib.request.urlopen(urllib.request.Request(base + path, headers=auth)).read())
    system = get("/api/admin/system")
    print(json.dumps({k: system[k] for k in ("backends", "queue", "cache")}, ensure_ascii=False))
    locks = ddb.scan(TableName="golf-teetime-locks")["Items"]
    print("DynamoDB 남은 선점 잠금:", [i["lock_key"]["S"] for i in locks])
    notes = get("/api/admin/notifications?limit=100")
    sns_count = sum(1 for n in notes if n["channel"] == "sns")
    print(f"SNS 발행 {sns_count}건 (출처: {sorted({n['source'] for n in notes})})")

    step("SNS → notify_worker: 고객 문자 '전달됨' 표시 + CloudWatch 알람 기록 (메일 없음)")
    alarm = {"AlarmName": "golf-dlq-not-empty", "NewStateValue": "ALARM", "NewStateReason": "DLQ >= 1 (e2e)"}
    sns.publish(TopicArn=alert_arn, Subject="ALARM: golf-dlq-not-empty", Message=json.dumps(alarm))
    for _ in range(20):
        notes = get("/api/admin/notifications?limit=100")
        pending = [n for n in notes if n["channel"] == "sns" and not n["delivered_at"]]
        alarms = [n for n in notes if n["source"] == "cloudwatch"]
        if not pending and alarms:
            break
        time.sleep(1)
    delivered = sum(1 for n in notes if n["channel"] == "sns" and n["delivered_at"])
    print(f"전달됨 {delivered}건 / 대기 {len(pending)}건 / 운영 알람 {len(alarms)}건 "
          f"({alarms[0]['message'] if alarms else '-'}) / notify_worker 호출 {stats['sns_deliveries']}회")
    ok = ok and delivered > 0 and not pending and len(alarms) >= 1
    print("이벤트 소스 통계:", stats)
    ok = ok and sns_count > 0

    step("클라우드 흐름 패널: API 서버와 Lambda가 남긴 단계 기록 (/api/admin/cloud-events)")
    flow = get("/api/admin/cloud-events?limit=500")
    events = flow["events"]
    by = lambda node, **kw: [e for e in events if e["node"] == node and all(e[k] == v for k, v in kw.items())]
    checks = {
        "DynamoDB 선점 성공/거절": by("lock", service="DynamoDB"),
        "SQS 확정 요청 발행": by("queue", service="SQS"),
        "Lambda booking_worker 수신 (Lambda가 기록)": [e for e in by("worker.booking") if e["origin"].startswith("Lambda")],
        "RDS 확정": [e for e in by("db", service="RDS MySQL") if "CONFIRMED" in e["action"]],
        "SNS 발행": by("notifier", service="SNS"),
        "Lambda notify_worker 전달 기록": by("worker.notify"),
        "S3 업로드 URL·객체 생성": by("storage", service="S3"),
        "Rekognition 인식": by("ocr", service="Rekognition"),
        "SQS DLQ 격리": by("queue", status="error"),
        "배치 (batch_worker)": by("worker.batch"),
        "CloudWatch 경보": by("alarm"),
        "Redis 캐시 HIT/MISS": by("cache", service="Redis"),
    }
    for name, rows in checks.items():
        print(f"  [{'OK' if rows else 'NG'}] {name}: {len(rows)}건" + (f"  예) {rows[-1]['origin']} | {rows[-1]['action']}" if rows else ""))
    print("  라벨:", flow["labels"])
    ok = ok and all(checks.values())
finally:
    stop.set()
    api.terminate()

print("\n결과:", "성공" if ok else "실패")
sys.exit(0 if ok else 1)
