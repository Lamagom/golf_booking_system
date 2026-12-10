"""Learner Lab 최소 비용 구성 한 번에 배포 (서버 1대, 로드밸런서·2AZ·NAT 게이트웨이 없음).

구성 (시간당 약 $0.05):
  Elastic Beanstalk 단일 인스턴스 t3.micro (API + 화면)  ─ 퍼블릭 서브넷
  RDS MySQL db.t3.micro 단일 AZ                           ─ 프라이빗 서브넷
  golf-ops EC2 t3.micro = NAT 인스턴스 + Redis            ─ 퍼블릭 서브넷
  DynamoDB · SQS(+DLQ) · SNS 2개 · S3 2개 · Lambda 4종 · Rekognition · EventBridge Scheduler
  Secrets Manager(DB 접속 정보) · Parameter Store(로그인 키) · CloudWatch(대시보드·DLQ 알람·로그)

사용 (자격 증명은 환경 변수나 ~/.aws/credentials):
  python deploy/aws/mini_deploy.py            # 없는 것만 만들고, 있으면 건너뜀 (여러 번 실행해도 안전)
  python deploy/aws/mini_deploy.py --code     # 코드만 다시 배포 (EB 새 버전 + Lambda 4종)
삭제: python deploy/aws/mini_teardown.py
상태(비밀번호 포함)는 프로젝트 밖 ~/.golf-mini-state.json 에만 저장합니다.
"""
import argparse
import io
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "us-east-1"
ROOT = Path(__file__).resolve().parents[2]
STATE_FILE = Path.home() / ".golf-mini-state.json"
TAG = [{"Key": "Project", "Value": "golf-booking"}]
FUNCS = {  # 함수 이름: (핸들러, 제한 시간 초)
    "golf-booking-worker": ("lambdas.booking_worker.handler", 15),
    "golf-score-ocr-worker": ("lambdas.score_ocr_worker.handler", 30),
    "golf-batch-worker": ("lambdas.batch_worker.handler", 60),
    "golf-notify-worker": ("lambdas.notify_worker.handler", 15),
}

S = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
sess = boto3.Session(region_name=REGION)
ec2, rds, sm, ssm = (sess.client(x) for x in ("ec2", "rds", "secretsmanager", "ssm"))
ddb, sqs, sns, s3 = (sess.client(x) for x in ("dynamodb", "sqs", "sns", "s3"))
lam, eb, cw, sch, sts = (sess.client(x) for x in ("lambda", "elasticbeanstalk", "cloudwatch", "scheduler", "sts"))


def save():
    STATE_FILE.write_text(json.dumps(S, indent=1))
    os.chmod(STATE_FILE, 0o600)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ------------------------------------------------------------------ 네트워크
def network():
    acct = sts.get_caller_identity()["Account"]
    S["account"] = acct
    vpc = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"][0]
    S["vpc"] = vpc["VpcId"]
    subs = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [S["vpc"]]}, {"Name": "default-for-az", "Values": ["true"]}])["Subnets"]
    pub = {s["AvailabilityZone"]: s["SubnetId"] for s in subs}
    S["pub_a"], S["pub_b"] = pub["us-east-1a"], pub["us-east-1b"]
    # 프라이빗 서브넷 2개 (Lambda·RDS용) + 라우팅 테이블
    for key, az, cidr in (("priv_a", "us-east-1a", "172.31.128.0/24"), ("priv_b", "us-east-1b", "172.31.129.0/24")):
        if key in S:
            continue
        found = ec2.describe_subnets(Filters=[{"Name": "cidr-block", "Values": [cidr]}, {"Name": "vpc-id", "Values": [S["vpc"]]}])["Subnets"]
        S[key] = found[0]["SubnetId"] if found else ec2.create_subnet(
            VpcId=S["vpc"], CidrBlock=cidr, AvailabilityZone=az,
            TagSpecifications=[{"ResourceType": "subnet", "Tags": [{"Key": "Name", "Value": f"golf-{key.replace('_', '-')}"}, *TAG]}])["Subnet"]["SubnetId"]
        log(f"프라이빗 서브넷 {key}: {S[key]}")
    if "priv_rt" not in S:
        S["priv_rt"] = ec2.create_route_table(VpcId=S["vpc"], TagSpecifications=[
            {"ResourceType": "route-table", "Tags": [{"Key": "Name", "Value": "golf-private-rt"}, *TAG]}])["RouteTable"]["RouteTableId"]
        for k in ("priv_a", "priv_b"):
            ec2.associate_route_table(RouteTableId=S["priv_rt"], SubnetId=S[k])
        log(f"프라이빗 라우팅 테이블: {S['priv_rt']}")
    save()


def sg(name, desc):
    found = ec2.describe_security_groups(Filters=[{"Name": "vpc-id", "Values": [S["vpc"]]}, {"Name": "group-name", "Values": [name]}])["SecurityGroups"]
    if found:
        return found[0]["GroupId"]
    gid = ec2.create_security_group(GroupName=name, Description=desc, VpcId=S["vpc"],
                                    TagSpecifications=[{"ResourceType": "security-group", "Tags": [{"Key": "Name", "Value": name}, *TAG]}])["GroupId"]
    log(f"보안 그룹 {name}: {gid}")
    return gid


def allow(target, port, src=None, cidr=None, desc=""):
    perm = {"IpProtocol": "tcp", "FromPort": port, "ToPort": port}
    if src:
        perm["UserIdGroupPairs"] = [{"GroupId": src, "Description": desc}]
    else:
        perm["IpRanges"] = [{"CidrIp": cidr, "Description": desc}]
    try:
        ec2.authorize_security_group_ingress(GroupId=target, IpPermissions=[perm])
    except ClientError as e:
        if "Duplicate" not in str(e):
            raise


def security_groups():
    S["sg_app"] = sg("golf-app-sg", "Yeonam CC API server (Elastic Beanstalk single instance)")
    S["sg_lambda"] = sg("golf-lambda-sg", "golf Lambda workers (outbound only)")
    S["sg_ops"] = sg("golf-ops-sg", "golf-ops NAT instance + Redis")
    S["sg_rds"] = sg("golf-rds-sg", "golf RDS MySQL")
    allow(S["sg_app"], 80, cidr="0.0.0.0/0", desc="web")
    allow(S["sg_ops"], 443, S["sg_lambda"], desc="Lambda to AWS APIs via NAT")
    allow(S["sg_ops"], 6379, S["sg_lambda"], desc="Lambda to Redis")
    allow(S["sg_ops"], 6379, S["sg_app"], desc="API to Redis")
    allow(S["sg_rds"], 3306, S["sg_app"], desc="API to RDS")
    allow(S["sg_rds"], 3306, S["sg_lambda"], desc="Lambda to RDS")
    save()


# ------------------------------------------------------------------ RDS
def rds_start():
    try:
        rds.create_db_subnet_group(DBSubnetGroupName="golf-db-subnets", DBSubnetGroupDescription="golf private subnets",
                                   SubnetIds=[S["priv_a"], S["priv_b"]], Tags=TAG)
    except ClientError as e:
        if "AlreadyExists" not in str(e):
            raise
    if "db_password" not in S:
        S["db_password"] = secrets.token_hex(16)
        save()
    try:
        rds.create_db_instance(DBInstanceIdentifier="golf-db", Engine="mysql", DBInstanceClass="db.t3.micro",
                               AllocatedStorage=20, StorageType="gp2", MasterUsername="admin",
                               MasterUserPassword=S["db_password"], DBName="golfdb",
                               VpcSecurityGroupIds=[S["sg_rds"]], DBSubnetGroupName="golf-db-subnets",
                               AvailabilityZone="us-east-1a", MultiAZ=False, PubliclyAccessible=False,
                               BackupRetentionPeriod=0, DeletionProtection=False, Tags=TAG)
        log("RDS golf-db 생성 시작 (약 8~10분)")
    except ClientError as e:
        if "AlreadyExists" not in str(e):
            raise
        log("RDS golf-db 이미 있음")


def rds_wait_and_secret():
    log("RDS 사용 가능 대기...")
    rds.get_waiter("db_instance_available").wait(DBInstanceIdentifier="golf-db", WaiterConfig={"Delay": 20, "MaxAttempts": 60})
    ep = rds.describe_db_instances(DBInstanceIdentifier="golf-db")["DBInstances"][0]["Endpoint"]["Address"]
    S["db_host"] = ep
    secret = json.dumps({"username": "admin", "password": S["db_password"], "engine": "mysql", "host": ep,
                         "port": 3306, "dbname": "golfdb", "dbInstanceIdentifier": "golf-db"})
    try:
        sm.create_secret(Name="golf/rds/mysql", SecretString=secret, Tags=TAG)
    except ClientError as e:
        if "ResourceExists" not in str(e):
            raise
        sm.put_secret_value(SecretId="golf/rds/mysql", SecretString=secret)
    log(f"RDS 준비: {ep} / Secrets Manager golf/rds/mysql")
    save()


# ------------------------------------------------------------------ golf-ops (NAT + Redis)
def ops():
    if "ops_id" in S:
        st = ec2.describe_instances(InstanceIds=[S["ops_id"]])["Reservations"][0]["Instances"][0]["State"]["Name"]
        if st not in ("terminated", "shutting-down"):
            return
    if "redis_pass" not in S:
        S["redis_pass"] = secrets.token_hex(24)
    ami = ssm.get_parameter(Name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64")["Parameter"]["Value"]
    script = (ROOT / "deploy/ec2/setup_nat_redis.sh").read_text()
    user_data = script.replace("set -euo pipefail\n",
                               f"set -euo pipefail\necho '{S['redis_pass']}' > /etc/golf-redis.pass; chmod 600 /etc/golf-redis.pass\n", 1)
    r = ec2.run_instances(ImageId=ami, InstanceType="t3.micro", MinCount=1, MaxCount=1, UserData=user_data,
                          IamInstanceProfile={"Name": "LabInstanceProfile"},
                          NetworkInterfaces=[{"DeviceIndex": 0, "SubnetId": S["pub_a"], "Groups": [S["sg_ops"]],
                                              "AssociatePublicIpAddress": True}],
                          MetadataOptions={"HttpTokens": "required"},
                          TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": "golf-ops"}, *TAG]}])
    inst = r["Instances"][0]
    S["ops_id"], S["ops_ip"], S["ops_eni"] = inst["InstanceId"], inst["PrivateIpAddress"], inst["NetworkInterfaces"][0]["NetworkInterfaceId"]
    save()
    log(f"golf-ops EC2 {S['ops_id']} ({S['ops_ip']}) 시작, NAT·Redis 설치는 부팅 시 자동")
    ec2.get_waiter("instance_running").wait(InstanceIds=[S["ops_id"]])
    ec2.modify_instance_attribute(InstanceId=S["ops_id"], SourceDestCheck={"Value": False})
    try:
        ec2.create_route(RouteTableId=S["priv_rt"], DestinationCidrBlock="0.0.0.0/0", NetworkInterfaceId=S["ops_eni"])
    except ClientError:
        ec2.replace_route(RouteTableId=S["priv_rt"], DestinationCidrBlock="0.0.0.0/0", NetworkInterfaceId=S["ops_eni"])
    for svc in ("s3", "dynamodb"):
        name = f"com.amazonaws.{REGION}.{svc}"
        eps = ec2.describe_vpc_endpoints(Filters=[{"Name": "vpc-id", "Values": [S["vpc"]]}, {"Name": "service-name", "Values": [name]}])["VpcEndpoints"]
        if not eps:
            ec2.create_vpc_endpoint(VpcId=S["vpc"], VpcEndpointType="Gateway", ServiceName=name, RouteTableIds=[S["priv_rt"]],
                                    TagSpecifications=[{"ResourceType": "vpc-endpoint", "Tags": [{"Key": "Name", "Value": f"golf-{svc}"}, *TAG]}])
    log("프라이빗 라우팅: 0.0.0.0/0 → golf-ops, S3·DynamoDB 게이트웨이 엔드포인트")


# ------------------------------------------------------------------ 서버리스 리소스
def serverless():
    acct = S["account"]
    S["deploy_bucket"] = f"golf-deploy-{acct}"
    S["score_bucket"] = f"golf-scorecards-{acct}"
    S["cname_prefix"] = f"yeonam-golf-{acct[-6:]}"
    S["site"] = f"http://{S['cname_prefix']}.{REGION}.elasticbeanstalk.com"
    try:
        ddb.create_table(TableName="golf-teetime-locks", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "lock_key", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "lock_key", "KeyType": "HASH"}], Tags=TAG)
        ddb.get_waiter("table_exists").wait(TableName="golf-teetime-locks")
        ddb.update_time_to_live(TableName="golf-teetime-locks", TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"})
    except ClientError as e:
        if "ResourceInUse" not in str(e):
            raise
    S["dlq_url"] = sqs.create_queue(QueueName="golf-booking-dlq", Attributes={"MessageRetentionPeriod": "1209600"})["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=S["dlq_url"], AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    S["queue_url"] = sqs.create_queue(QueueName="golf-booking-queue")["QueueUrl"]
    sqs.set_queue_attributes(QueueUrl=S["queue_url"], Attributes={
        "VisibilityTimeout": "20", "ReceiveMessageWaitTimeSeconds": "10",
        "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"})})
    S["queue_arn"] = sqs.get_queue_attributes(QueueUrl=S["queue_url"], AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    S["topic_arn"] = sns.create_topic(Name="golf-notifications", Tags=TAG)["TopicArn"]
    S["alert_arn"] = sns.create_topic(Name="golf-alerts", Tags=TAG)["TopicArn"]
    for b in (S["deploy_bucket"], S["score_bucket"]):
        try:
            s3.create_bucket(Bucket=b)
        except ClientError as e:
            if "BucketAlreadyOwnedByYou" not in str(e):
                raise
    s3.put_bucket_cors(Bucket=S["score_bucket"], CORSConfiguration={"CORSRules": [{
        "AllowedOrigins": [S["site"]], "AllowedMethods": ["POST", "GET", "HEAD"], "AllowedHeaders": ["*"],
        "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 3000}]})
    try:
        ssm.get_parameter(Name="/golf/auth-secret")
    except ClientError:
        ssm.put_parameter(Name="/golf/auth-secret", Type="SecureString", Value=secrets.token_hex(32))
    log("DynamoDB·SQS(+DLQ)·SNS 2개·S3 2개·Parameter Store 준비")
    save()


def app_env(for_lambda: bool) -> dict:
    env = {
        "APP_ENV": "aws", "AWS_REGION_NAME": REGION, "DB_SECRET_ID": "golf/rds/mysql", "DB_NAME": "golfdb",
        "STORAGE_BACKEND": "s3", "S3_BUCKET": S["score_bucket"], "LOCK_BACKEND": "dynamodb", "LOCK_TABLE": "golf-teetime-locks",
        "QUEUE_BACKEND": "sqs", "SQS_QUEUE_URL": S["queue_url"], "SQS_DLQ_URL": S["dlq_url"],
        "CACHE_BACKEND": "redis", "REDIS_URL": f"redis://:{S['redis_pass']}@{S['ops_ip']}:6379/0",
        "OCR_BACKEND": "rekognition", "NOTIFIER_BACKEND": "sns", "SNS_TOPIC_ARN": S["topic_arn"],
        "METRICS_BACKEND": "emf" if for_lambda else "cloudwatch", "METRICS_NAMESPACE": "GolfBooking", "TZ": "Asia/Seoul",
    }
    env.pop("AWS_REGION_NAME")
    if not for_lambda:
        env.update({"AWS_REGION": REGION, "CORS_ORIGINS": S["site"], "AUTH_SECRET_PARAM": "/golf/auth-secret",
                    "SERVE_FRONTEND": "true", "INIT_DB_RESET": os.getenv("INIT_DB_RESET", "false")})
    return env


# ------------------------------------------------------------------ Lambda 4종
def build_lambda_zip() -> str:
    build = Path(tempfile.mkdtemp())
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(build),
                    "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.11",
                    "--only-binary=:all:", "-r", str(ROOT / "lambdas/requirements.txt")], check=True)
    out = Path(tempfile.gettempdir()) / "golf-lambda.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in build.rglob("*"):                       # 의존 패키지 (Lambda용 리눅스 휠)
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, p.relative_to(build))
        for d in ("app", "lambdas"):                       # 앱 코드 (API와 같은 services.py를 공유)
            for p in (ROOT / d).rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts and p.name != "requirements.txt":
                    z.write(p, p.relative_to(ROOT))
    s3.upload_file(str(out), S["deploy_bucket"], "lambda/golf-lambda.zip")
    log(f"Lambda 패키지 업로드: s3://{S['deploy_bucket']}/lambda/golf-lambda.zip ({out.stat().st_size // 1024}KB)")
    return "lambda/golf-lambda.zip"


def lambdas(code_only=False):
    key = build_lambda_zip()
    role = f"arn:aws:iam::{S['account']}:role/LabRole"
    env = {"Variables": app_env(True)}
    vpc = {"SubnetIds": [S["priv_a"], S["priv_b"]], "SecurityGroupIds": [S["sg_lambda"]]}
    for fn, (handler, timeout) in FUNCS.items():
        try:
            lam.get_function(FunctionName=fn)
            lam.update_function_code(FunctionName=fn, S3Bucket=S["deploy_bucket"], S3Key=key)
            lam.get_waiter("function_updated_v2").wait(FunctionName=fn)
            if not code_only:
                lam.update_function_configuration(FunctionName=fn, Environment=env, VpcConfig=vpc, Timeout=timeout)
                lam.get_waiter("function_updated_v2").wait(FunctionName=fn)
            log(f"Lambda {fn} 코드 갱신")
        except lam.exceptions.ResourceNotFoundException:
            lam.create_function(FunctionName=fn, Runtime="python3.11", Role=role, Handler=handler,
                                Code={"S3Bucket": S["deploy_bucket"], "S3Key": key}, Timeout=timeout, MemorySize=256,
                                Environment=env, VpcConfig=vpc, Tags={"Project": "golf-booking"})
            log(f"Lambda {fn} 생성 (VPC 연결이라 1~2분)")
    for fn in FUNCS:
        lam.get_waiter("function_active_v2").wait(FunctionName=fn)
    if code_only:
        return
    # SQS → booking_worker
    if not lam.list_event_source_mappings(FunctionName="golf-booking-worker", EventSourceArn=S["queue_arn"])["EventSourceMappings"]:
        lam.create_event_source_mapping(FunctionName="golf-booking-worker", EventSourceArn=S["queue_arn"], BatchSize=10,
                                        FunctionResponseTypes=["ReportBatchItemFailures"])
    # S3 → score_ocr_worker
    ocr_arn = lam.get_function(FunctionName="golf-score-ocr-worker")["Configuration"]["FunctionArn"]
    try:
        lam.add_permission(FunctionName="golf-score-ocr-worker", StatementId="s3-scorecards", Action="lambda:InvokeFunction",
                           Principal="s3.amazonaws.com", SourceArn=f"arn:aws:s3:::{S['score_bucket']}", SourceAccount=S["account"])
    except lam.exceptions.ResourceConflictException:
        pass
    s3.put_bucket_notification_configuration(Bucket=S["score_bucket"], NotificationConfiguration={"LambdaFunctionConfigurations": [{
        "LambdaFunctionArn": ocr_arn, "Events": ["s3:ObjectCreated:*"],
        "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "scorecards/"}]}}}]})
    # SNS 2개 → notify_worker
    nfy_arn = lam.get_function(FunctionName="golf-notify-worker")["Configuration"]["FunctionArn"]
    for t, arn in (("golf-notifications", S["topic_arn"]), ("golf-alerts", S["alert_arn"])):
        try:
            lam.add_permission(FunctionName="golf-notify-worker", StatementId=f"sns-{t}", Action="lambda:InvokeFunction",
                               Principal="sns.amazonaws.com", SourceArn=arn)
        except lam.exceptions.ResourceConflictException:
            pass
        subs = sns.list_subscriptions_by_topic(TopicArn=arn)["Subscriptions"]
        if not any(x["Endpoint"] == nfy_arn for x in subs):
            sns.subscribe(TopicArn=arn, Protocol="lambda", Endpoint=nfy_arn)
    # EventBridge Scheduler → batch_worker
    batch_arn = lam.get_function(FunctionName="golf-batch-worker")["Configuration"]["FunctionArn"]
    for name, expr, task in (("golf-open-tee-times", "cron(10 0 * * ? *)", {"task": "open_tee_times", "days_ahead": 14}),
                             ("golf-remind-tomorrow", "cron(0 18 * * ? *)", {"task": "remind_tomorrow"}),
                             ("golf-auto-no-show", "rate(30 minutes)", {"task": "auto_no_show"})):
        args = dict(Name=name, ScheduleExpression=expr, ScheduleExpressionTimezone="Asia/Seoul",
                    FlexibleTimeWindow={"Mode": "OFF"}, State="ENABLED",
                    Target={"Arn": batch_arn, "RoleArn": role, "Input": json.dumps(task)})
        try:
            sch.create_schedule(**args)
        except ClientError as e:
            if "ConflictException" not in str(e):
                log(f"⚠ Scheduler {name} 생성 실패: {e}")
    log("트리거: SQS→booking, S3→ocr, SNS 2개→notify, EventBridge Scheduler 3개→batch")
    save()


# ------------------------------------------------------------------ Elastic Beanstalk (단일 인스턴스)
def eb_bundle() -> str:
    version = time.strftime("v%Y%m%d-%H%M%S")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in ("Procfile", "requirements.txt", "init_db.py", "deploy/eb/initdb.sh"):
            z.write(ROOT / rel, rel)
        for d in ("app", ".platform", "frontend"):
            for p in (ROOT / d).rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts:
                    z.write(p, p.relative_to(ROOT))
        # 단일 인스턴스용 .ebextensions: 헬스 기반 롤링 업데이트(로드밸런서 전용) 블록 제거, 배포는 한 번에
        for p in (ROOT / ".ebextensions").glob("*.config"):
            text = re.sub(r"  aws:(autoscaling:updatepolicy:rollingupdate|elasticbeanstalk:environment:process:default"
                          r"|autoscaling:trigger):\n(    .*\n)+", "", p.read_text())
            text = text.replace("DeploymentPolicy: Rolling", "DeploymentPolicy: AllAtOnce")
            z.writestr(str(p.relative_to(ROOT)), text)
    s3.put_object(Bucket=S["deploy_bucket"], Key=f"eb/{version}.zip", Body=buf.getvalue())
    try:
        eb.create_application(ApplicationName="golf-booking", Description="Yeonam CC golf operations")
    except ClientError as e:
        if "already exists" not in str(e):
            raise
    eb.create_application_version(ApplicationName="golf-booking", VersionLabel=version, Process=True,
                                  SourceBundle={"S3Bucket": S["deploy_bucket"], "S3Key": f"eb/{version}.zip"})
    for _ in range(60):
        st = eb.describe_application_versions(ApplicationName="golf-booking", VersionLabels=[version])["ApplicationVersions"][0]["Status"]
        if st == "PROCESSED":
            break
        if st == "FAILED":
            raise SystemExit("EB 번들 검사 실패")
        time.sleep(3)
    log(f"EB 코드 버전 {version}")
    return version


def beanstalk():
    version = eb_bundle()
    ns = "aws:elasticbeanstalk:application:environment"
    env_opts = [{"Namespace": ns, "OptionName": k, "Value": v} for k, v in app_env(False).items()]
    envs = eb.describe_environments(ApplicationName="golf-booking", EnvironmentNames=["golf-api-prod"], IncludeDeleted=False)["Environments"]
    live = [e for e in envs if e["Status"] not in ("Terminated", "Terminating")]
    if live:
        eb.update_environment(EnvironmentName="golf-api-prod", VersionLabel=version, OptionSettings=env_opts)
        log("EB 새 버전 배포 중 (3~5분)")
    else:
        if not eb.check_dns_availability(CNAMEPrefix=S["cname_prefix"])["Available"]:
            raise SystemExit(f"EB 주소 {S['cname_prefix']} 를 이미 다른 곳에서 사용 중")
        stacks = eb.list_available_solution_stacks()["SolutionStacks"]
        stack = next(s for s in stacks if "Amazon Linux 2023" in s and "Python 3.11" in s)
        o = lambda n, k, v: {"Namespace": n, "OptionName": k, "Value": str(v)}
        infra = [
            o("aws:elasticbeanstalk:environment", "EnvironmentType", "SingleInstance"),
            o("aws:elasticbeanstalk:environment", "ServiceRole", "LabRole"),
            o("aws:autoscaling:launchconfiguration", "IamInstanceProfile", "LabInstanceProfile"),
            o("aws:autoscaling:launchconfiguration", "SecurityGroups", S["sg_app"]),
            o("aws:autoscaling:launchconfiguration", "DisableIMDSv1", "true"),
            o("aws:ec2:instances", "InstanceTypes", "t3.micro"),
            o("aws:ec2:vpc", "VPCId", S["vpc"]),
            o("aws:ec2:vpc", "Subnets", S["pub_a"]),
            o("aws:ec2:vpc", "AssociatePublicIpAddress", "true"),
            o("aws:elasticbeanstalk:command", "DeploymentPolicy", "AllAtOnce"),
            o("aws:autoscaling:updatepolicy:rollingupdate", "RollingUpdateEnabled", "false"),
            o("aws:elasticbeanstalk:healthreporting:system", "SystemType", "basic"),
            o("aws:elasticbeanstalk:cloudwatch:logs", "StreamLogs", "true"),
            o("aws:elasticbeanstalk:cloudwatch:logs", "RetentionInDays", "3"),
        ]
        eb.create_environment(ApplicationName="golf-booking", EnvironmentName="golf-api-prod", CNAMEPrefix=S["cname_prefix"],
                              SolutionStackName=stack, VersionLabel=version, OptionSettings=infra + env_opts, Tags=TAG)
        log(f"EB 환경 golf-api-prod 생성 시작 ({stack}, 5~8분)")
    for _ in range(120):
        e = eb.describe_environments(ApplicationName="golf-booking", EnvironmentNames=["golf-api-prod"])["Environments"][0]
        if e["Status"] == "Ready":
            log(f"EB 준비: {e['Status']} / 상태 {e['Health']} / http://{e['CNAME']}")
            break
        time.sleep(10)
    else:
        log("⚠ EB가 20분 안에 Ready가 되지 않음 (콘솔 이벤트 확인)")
    save()


# ------------------------------------------------------------------ CloudWatch
def cloudwatch():
    cw.put_metric_alarm(AlarmName="golf-dlq-not-empty", Namespace="AWS/SQS", MetricName="ApproximateNumberOfMessagesVisible",
                        Dimensions=[{"Name": "QueueName", "Value": "golf-booking-dlq"}], Statistic="Maximum", Period=60,
                        EvaluationPeriods=1, Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
                        AlarmActions=[S["alert_arn"]], OKActions=[S["alert_arn"]], TreatMissingData="notBreaching",
                        AlarmDescription="SQS DLQ에 실패 메시지가 쌓임 → SNS golf-alerts → notify_worker")
    cw.put_metric_alarm(AlarmName="golf-booking-worker-errors", Namespace="AWS/Lambda", MetricName="Errors",
                        Dimensions=[{"Name": "FunctionName", "Value": "golf-booking-worker"}], Statistic="Sum", Period=60,
                        EvaluationPeriods=1, Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
                        AlarmActions=[S["alert_arn"]], TreatMissingData="notBreaching")
    ns = "GolfBooking"
    q = lambda m, label: [{"expression": f"SEARCH('{{{ns},Service}} MetricName=\"{m}\"', 'Sum', 60)", "id": m.lower(), "label": label}]
    widgets = [
        {"type": "metric", "x": 0, "y": 0, "width": 12, "height": 6, "properties": {"title": "예약 처리량 (요청/확정/잠금 충돌/실패)", "region": REGION,
         "view": "timeSeries", "period": 60, "metrics": [q("BookingRequested", "요청"), q("BookingConfirmed", "확정"), q("LockConflict", "잠금 충돌"), q("BookingFailed", "워커 실패")]}},
        {"type": "metric", "x": 12, "y": 0, "width": 12, "height": 6, "properties": {"title": "SQS 대기열 / DLQ", "region": REGION, "view": "timeSeries", "period": 60, "metrics": [
            ["AWS/SQS", "NumberOfMessagesSent", "QueueName", "golf-booking-queue", {"stat": "Sum", "label": "보낸 메시지"}],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", "golf-booking-dlq", {"stat": "Maximum", "label": "DLQ", "color": "#d62728"}]]}},
        {"type": "metric", "x": 0, "y": 6, "width": 12, "height": 6, "properties": {"title": "Lambda 호출 수", "region": REGION, "view": "timeSeries", "period": 60, "stat": "Sum",
         "metrics": [["AWS/Lambda", "Invocations", "FunctionName", f] for f in FUNCS]}},
        {"type": "metric", "x": 12, "y": 6, "width": 12, "height": 6, "properties": {"title": "티타임 조회 캐시 HIT / MISS · OCR", "region": REGION, "view": "timeSeries", "period": 60,
         "metrics": [q("TeeTimeCacheHit", "캐시 HIT"), q("TeeTimeCacheMiss", "캐시 MISS"), q("OcrParsed", "OCR 성공")]}},
        {"type": "alarm", "x": 0, "y": 12, "width": 24, "height": 3, "properties": {"title": "경보", "alarms": [
            f"arn:aws:cloudwatch:{REGION}:{S['account']}:alarm:golf-dlq-not-empty",
            f"arn:aws:cloudwatch:{REGION}:{S['account']}:alarm:golf-booking-worker-errors"]}},
    ]
    cw.put_dashboard(DashboardName="golf-booking", DashboardBody=json.dumps({"widgets": widgets}))
    log("CloudWatch 대시보드 golf-booking + 경보 2개 (→ SNS golf-alerts)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", action="store_true", help="코드만 다시 배포")
    a = ap.parse_args()
    if a.code:
        lambdas(code_only=True)
        beanstalk()
        return
    network()
    security_groups()
    rds_start()
    ops()
    serverless()
    rds_wait_and_secret()
    lambdas()
    beanstalk()
    cloudwatch()
    print(f"\n===== 완료 =====\n운영시스템: {S['site']}/  (front/2222)\n클라우드 흐름: {S['site']}/cloud.html\n고객 예약: {S['site']}/booking.html")


if __name__ == "__main__":
    main()
