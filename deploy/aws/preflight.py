"""발표 전 점검 (preflight): 배포된 리소스가 모두 켜져 있고 앱이 실제로 응답하는지 한 번에 확인.

CloudShell에서 (mini_deploy.py 를 실행했던 곳, ~/.golf-mini-state.json 필요):
  python3 deploy/aws/preflight.py              # 점검만 (아무것도 바꾸지 않음, 읽기 전용)
  python3 deploy/aws/preflight.py --ocr        # Rekognition 실제 호출 1회 포함 (약 $0.001)
  python3 deploy/aws/preflight.py --url http://<주소>   # 앱 주소를 직접 지정 (CloudFront 등)

결과: 항목마다 OK / WARN / FAIL 과 고치는 방법. 마지막 줄이 "발표 준비 완료"면 시연 시작.
읽기 전용이라 여러 번 실행해도 비용·데이터 변화 없음 (--ocr 제외).
"""
import argparse
import json
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

import boto3

REGION = "us-east-1"
STATE_FILE = Path.home() / ".golf-mini-state.json"
FUNCS = ("golf-booking-worker", "golf-score-ocr-worker", "golf-batch-worker", "golf-notify-worker")
SCHEDULES = ("golf-open-tee-times", "golf-remind-tomorrow", "golf-auto-no-show")
EB_APP, EB_ENV = "golf-booking", "golf-api-prod"
EXPECT_ADAPTERS = {"storage": "s3", "lock": "dynamodb", "queue": "sqs", "notifier": "sns", "cache": "redis", "ocr": "rekognition"}

RESULTS: list[tuple[str, str, str, str]] = []   # (상태, 항목, 내용, 고치는 법)


def rec(status: str, item: str, detail: str = "", fix: str = "") -> None:
    RESULTS.append((status, item, detail, fix))
    mark = {"OK": "\033[32mOK  \033[0m", "WARN": "\033[33mWARN\033[0m", "FAIL": "\033[31mFAIL\033[0m"}[status]
    print(f" {mark} {item:<28} {detail}", flush=True)
    if fix and status != "OK":
        print(f"      -> {fix}", flush=True)


def check(item: str, fix: str = ""):
    """예외가 나도 다음 항목을 계속 점검하도록 감싸는 데코레이터."""
    def deco(fn):
        def run(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:  # noqa: BLE001
                rec("FAIL", item, f"{type(e).__name__}: {str(e)[:140]}", fix)
                return None
        return run
    return deco


def http_get(url: str, timeout: float = 10.0) -> tuple[int, bytes, float]:
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "golf-preflight"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), (time.perf_counter() - t0) * 1000
    except urllib.error.HTTPError as e:
        return e.code, e.read(), (time.perf_counter() - t0) * 1000


def tiny_png() -> bytes:
    """Rekognition 호출용 8x8 흰색 PNG (외부 파일 없이)."""
    w = h = 8
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * w for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def main() -> int:
    ap = argparse.ArgumentParser(description="발표 전 AWS 점검 (읽기 전용)")
    ap.add_argument("--url", help="앱 주소 (기본: EB 환경 주소)")
    ap.add_argument("--ocr", action="store_true", help="Rekognition DetectText 실제 호출 1회")
    a = ap.parse_args()

    S = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    if not S:
        print(f"! {STATE_FILE} 가 없습니다. mini_deploy.py 를 실행한 CloudShell 에서 실행하세요. (계속 점검합니다)")
    sess = boto3.Session(region_name=REGION)
    c = {n: sess.client(n) for n in ("sts", "elasticbeanstalk", "ec2", "rds", "secretsmanager", "ssm", "dynamodb",
                                       "sqs", "sns", "s3", "lambda", "scheduler", "cloudwatch", "rekognition")}
    print(f"\n연암 CC 발표 전 점검 ({time.strftime('%Y-%m-%d %H:%M:%S')}, {REGION})\n")

    # 1. 자격 증명 (Lab 세션이 살아 있는지)
    @check("자격 증명 (Lab 세션)", "Learner Lab 이 Start 상태인지, CloudShell 을 새로 열었는지 확인")
    def creds():
        acc = c["sts"].get_caller_identity()["Account"]
        if S.get("account") and S["account"] != acc:
            rec("WARN", "자격 증명 (Lab 세션)", f"계정 {acc} (상태 파일은 {S['account']})", "다른 계정이면 상태 파일이 맞는지 확인")
        else:
            rec("OK", "자격 증명 (Lab 세션)", f"계정 {acc[:4]}********")
    creds()

    # 2. Elastic Beanstalk
    eb_info: dict = {}

    @check("Elastic Beanstalk 환경", "Lab 재시작 직후면 5분 기다린 뒤 다시 점검")
    def eb():
        envs = c["elasticbeanstalk"].describe_environments(ApplicationName=EB_APP, EnvironmentNames=[EB_ENV],
                                                           IncludeDeleted=False)["Environments"]
        if not envs:
            return rec("FAIL", "Elastic Beanstalk 환경", "golf-api-prod 없음", "python3 deploy/aws/mini_deploy.py")
        e = envs[0]
        eb_info.update(e)
        ok = e["Status"] == "Ready" and e.get("Health") == "Green"
        rec("OK" if ok else ("WARN" if e["Status"] == "Ready" else "FAIL"), "Elastic Beanstalk 환경",
            f"{e['Status']} / {e.get('Health')} · 버전 {e.get('VersionLabel')} · {e.get('CNAME')}",
            "Updating 이면 끝날 때까지 대기, Red 면 EB 콘솔 > 로그 확인")
        res = c["elasticbeanstalk"].describe_environment_resources(EnvironmentName=EB_ENV)["EnvironmentResources"]
        ids = [i["Id"] for i in res.get("Instances", [])]
        eb_info["instances"] = ids
        if not ids:
            return rec("FAIL", "EB 서버(EC2)", "인스턴스 없음", "EB 콘솔에서 환경 재빌드 또는 mini_deploy.py --code")
        st = c["ec2"].describe_instance_status(InstanceIds=ids, IncludeAllInstances=True)["InstanceStatuses"]
        desc = ", ".join(f"{s['InstanceId']} {s['InstanceState']['Name']}/{s.get('InstanceStatus', {}).get('Status', '-')}" for s in st)
        good = all(s["InstanceState"]["Name"] == "running" for s in st)
        rec("OK" if good else "FAIL", "EB 서버(EC2)", desc, "running 이 아니면 5분 대기 후 재점검")
    eb()

    # 3. 앱 실제 응답 (EB 가 Green 이어도 80 포트가 죽어 있던 12-10 장애를 잡는 항목)
    base = (a.url or (f"http://{eb_info['CNAME']}" if eb_info.get("CNAME") else "")).rstrip("/")

    @check("앱 응답 /api/health", "")
    def health():
        if not base:
            return rec("FAIL", "앱 응답 /api/health", "주소를 모름", "--url http://<EB 주소> 로 지정")
        try:
            code, body, ms = http_get(base + "/api/health")
        except Exception as e:  # noqa: BLE001
            ids = " ".join(eb_info.get("instances", [])) or "<EB 인스턴스 ID>"
            return rec("FAIL", "앱 응답 /api/health", f"{base} 접속 실패 ({str(e)[:80]})",
                       f"EB 가 Green 인데 접속이 안 되면 서버 설치가 덜 된 것: aws ec2 terminate-instances --instance-ids {ids}"
                       " 실행 후 5~8분 뒤 다시 점검 (주소는 그대로)")
        if code != 200:
            return rec("FAIL", "앱 응답 /api/health", f"HTTP {code}", "EB 콘솔 > 로그 > 마지막 100줄 확인")
        h = json.loads(body)
        rec("OK" if h.get("db_connected") else "FAIL", "앱 응답 /api/health",
            f"{h.get('status')} · DB {h.get('database')} 연결 {h.get('db_connected')} · {ms:.0f}ms · 서버 {h.get('served_by', {}).get('label', '-')}",
            "DB 연결 False 면 RDS 상태·보안 그룹 확인")
        ad = h.get("adapters", {})
        wrong = {k: ad.get(k) for k, v in EXPECT_ADAPTERS.items() if ad.get(k) != v}
        rec("WARN" if wrong else "OK", "AWS 어댑터 사용", ", ".join(f"{k}={v}" for k, v in ad.items()),
            f"로컬 어댑터로 동작 중: {wrong} -> EB 환경 변수 확인 후 mini_deploy.py --code")
    health()

    @check("화면 / 슬라이드", "mini_deploy.py --code 로 화면 파일 다시 배포")
    def pages():
        if not base:
            return
        bad = []
        for path in ("/", "/booking.html", "/cloud.html", "/present/", "/api/meta"):
            code, _, _ = http_get(base + path)
            if code != 200:
                bad.append(f"{path}={code}")
        rec("FAIL" if bad else "OK", "화면 / 슬라이드", "운영·고객·클라우드 흐름·발표 슬라이드·meta 모두 200" if not bad else ", ".join(bad),
            "mini_deploy.py --code 로 다시 배포")
    pages()

    # 4. golf-ops (NAT + Redis)
    @check("golf-ops EC2 (NAT·Redis)", "EC2 콘솔에서 golf-ops 시작(Start)")
    def ops():
        if not S.get("ops_id"):
            return rec("WARN", "golf-ops EC2 (NAT·Redis)", "상태 파일에 ops_id 없음")
        st = c["ec2"].describe_instance_status(InstanceIds=[S["ops_id"]], IncludeAllInstances=True)["InstanceStatuses"][0]
        state, chk = st["InstanceState"]["Name"], st.get("InstanceStatus", {}).get("Status", "-")
        rec("OK" if state == "running" and chk in ("ok", "initializing") else "FAIL", "golf-ops EC2 (NAT·Redis)",
            f"{S['ops_id']} {state} / 상태검사 {chk}",
            "멈춰 있으면 Lambda 가 인터넷(SNS·Rekognition)과 Redis 를 못 씀: EC2 콘솔에서 Start")
    ops()

    # 5. RDS · 비밀값
    @check("RDS MySQL (golf-db)", "RDS 콘솔에서 golf-db 상태 확인 (Lab 재시작 직후면 starting 대기)")
    def rds():
        d = c["rds"].describe_db_instances(DBInstanceIdentifier="golf-db")["DBInstances"][0]
        rec("OK" if d["DBInstanceStatus"] == "available" else "FAIL", "RDS MySQL (golf-db)",
            f"{d['DBInstanceStatus']} · {d['DBInstanceClass']} · Multi-AZ {d['MultiAZ']}",
            "stopped 면 RDS 콘솔 > 작업 > 시작, starting 이면 5분 대기")
    rds()

    @check("Secrets Manager / SSM", "mini_deploy.py 다시 실행 (없는 것만 만듦)")
    def secrets():
        c["secretsmanager"].describe_secret(SecretId="golf/rds/mysql")
        c["ssm"].get_parameter(Name="/golf/auth-secret", WithDecryption=False)
        rec("OK", "Secrets Manager / SSM", "golf/rds/mysql · /golf/auth-secret 있음")
    secrets()

    # 6. 서버리스·메시징
    @check("DynamoDB 잠금 테이블", "mini_deploy.py 다시 실행")
    def ddb():
        t = c["dynamodb"].describe_table(TableName="golf-teetime-locks")["Table"]
        rec("OK" if t["TableStatus"] == "ACTIVE" else "FAIL", "DynamoDB 잠금 테이블",
            f"golf-teetime-locks {t['TableStatus']} · 항목 약 {t.get('ItemCount', 0)}개")
    ddb()

    @check("SQS 큐 / DLQ", "mini_deploy.py 다시 실행")
    def sqs():
        attrs = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
        q = c["sqs"].get_queue_attributes(QueueUrl=S["queue_url"], AttributeNames=attrs)["Attributes"]
        d = c["sqs"].get_queue_attributes(QueueUrl=S["dlq_url"], AttributeNames=attrs)["Attributes"]
        waiting, dlq = int(q["ApproximateNumberOfMessages"]), int(d["ApproximateNumberOfMessages"])
        rec("OK" if waiting < 10 else "WARN", "SQS 예약 큐", f"대기 {waiting} · 처리 중 {q['ApproximateNumberOfMessagesNotVisible']}",
            "쌓여 있으면 booking-worker 트리거(이벤트 소스 매핑) 확인")
        rec("OK" if dlq == 0 else "WARN", "SQS DLQ", f"실패 메시지 {dlq}개",
            "시연 전 비우려면: aws sqs purge-queue --queue-url " + S["dlq_url"] + " (DLQ 장면을 먼저 보여 줄 거면 그대로)")
    sqs()

    @check("SNS → notify_worker", "python3 deploy/aws/mini_deploy.py --code (구독 다시 연결)")
    def sns():
        bad = []
        for key in ("topic_arn", "alert_arn"):
            subs = c["sns"].list_subscriptions_by_topic(TopicArn=S[key])["Subscriptions"]
            if not any(x["Protocol"] == "lambda" and "golf-notify-worker" in x["Endpoint"] for x in subs):
                bad.append(S[key].split(":")[-1])
        rec("FAIL" if bad else "OK", "SNS → notify_worker", "golf-notifications · golf-alerts 구독 정상" if not bad else f"구독 없음: {bad}")
    sns()

    @check("S3 버킷", "mini_deploy.py 다시 실행")
    def s3():
        for key in ("deploy_bucket", "score_bucket"):
            c["s3"].head_bucket(Bucket=S[key])
        n = c["s3"].get_bucket_notification_configuration(Bucket=S["score_bucket"]).get("LambdaFunctionConfigurations", [])
        ok = any("golf-score-ocr-worker" in x["LambdaFunctionArn"] for x in n)
        rec("OK" if ok else "FAIL", "S3 버킷", f"배포·스코어카드 버킷 있음 · 업로드→OCR 트리거 {'연결' if ok else '없음'}")
    s3()

    @check("Lambda 4종", "python3 deploy/aws/mini_deploy.py --code")
    def lam():
        bad = []
        for fn in FUNCS:
            cfg = c["lambda"].get_function_configuration(FunctionName=fn)
            if cfg.get("State") != "Active" or cfg.get("LastUpdateStatus", "Successful") != "Successful":
                bad.append(f"{fn}={cfg.get('State')}/{cfg.get('LastUpdateStatus')}")
        rec("FAIL" if bad else "OK", "Lambda 4종", "booking · score_ocr · batch · notify 모두 Active" if not bad else ", ".join(bad))
        m = c["lambda"].list_event_source_mappings(FunctionName="golf-booking-worker")["EventSourceMappings"]
        st = [x["State"] for x in m]
        rec("OK" if "Enabled" in st else "FAIL", "SQS → booking_worker 트리거", f"{st or '없음'}",
            "Disabled 면 Lambda 콘솔 > golf-booking-worker > 구성 > 트리거 > 활성화")
    lam()

    @check("EventBridge Scheduler", "mini_deploy.py 다시 실행")
    def sch():
        states = {}
        for name in SCHEDULES:
            try:
                states[name] = c["scheduler"].get_schedule(Name=name)["State"]
            except c["scheduler"].exceptions.ResourceNotFoundException:
                states[name] = "없음"
        bad = {k: v for k, v in states.items() if v != "ENABLED"}
        rec("WARN" if bad else "OK", "EventBridge Scheduler", "티오픈·전날 안내·자동 노쇼 3개 ENABLED" if not bad else str(bad))
    sch()

    @check("CloudWatch 알람·대시보드", "mini_deploy.py 다시 실행")
    def cw():
        al = c["cloudwatch"].describe_alarms(AlarmNamePrefix="golf-")["MetricAlarms"]
        firing = [x["AlarmName"] for x in al if x["StateValue"] == "ALARM"]
        c["cloudwatch"].get_dashboard(DashboardName="golf-booking")
        rec("WARN" if firing or not al else "OK", "CloudWatch 알람·대시보드",
            f"알람 {len(al)}개 · 울리는 중 {firing or '없음'} · 대시보드 golf-booking 있음",
            "DLQ 알람이 울리면 위 DLQ 항목 참고")
    cw()

    if a.ocr:
        @check("Rekognition DetectText", "Lab 리전(us-east-1) 확인")
        def rek():
            r = c["rekognition"].detect_text(Image={"Bytes": tiny_png()})
            rec("OK", "Rekognition DetectText", f"호출 성공 (응답 텍스트 {len(r.get('TextDetections', []))}개)")
        rek()

    fails = [r for r in RESULTS if r[0] == "FAIL"]
    warns = [r for r in RESULTS if r[0] == "WARN"]
    print()
    if fails:
        print(f"\033[31m발표 전 고칠 것 {len(fails)}개\033[0m (경고 {len(warns)}개). 위 '->' 안내대로 고친 뒤 다시 실행하세요.")
        return 1
    print(f"\033[32m발표 준비 완료\033[0m · 점검 {len(RESULTS)}개, 경고 {len(warns)}개 · 앱 주소 {base or '-'}")
    if base:
        print(f"  운영시스템 {base}/   발표 슬라이드 {base}/present/   클라우드 흐름 {base}/cloud.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
