"""mini_deploy.py 로 만든 리소스를 전부 삭제합니다 (크레딧 0으로 되돌리기).

사용: python deploy/aws/mini_teardown.py          → 삭제 목록만 출력 (아무것도 지우지 않음)
      python deploy/aws/mini_teardown.py --yes    → 실제 삭제 (약 10분, RDS·EB 종료 대기)
순서: EventBridge 일정 → CloudWatch → Lambda(+트리거) → EB 환경·앱 → RDS → golf-ops EC2 → SQS·SNS·DynamoDB
      → S3 버킷 2개(내용 포함) → Secrets Manager·Parameter Store → 엔드포인트·라우팅·서브넷·보안 그룹
기본 VPC와 그 퍼블릭 서브넷은 원래 있던 것이라 건드리지 않습니다.
"""
import json
import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "us-east-1"
STATE_FILE = Path.home() / ".golf-mini-state.json"
YES = "--yes" in sys.argv
S = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
sess = boto3.Session(region_name=REGION)
c = {n: sess.client(n) for n in ("ec2", "rds", "secretsmanager", "ssm", "dynamodb", "sqs", "sns", "s3", "lambda",
                                  "elasticbeanstalk", "cloudwatch", "scheduler", "sts")}
acct = c["sts"].get_caller_identity()["Account"]
BUCKETS = [f"golf-deploy-{acct}", f"golf-scorecards-{acct}"]


def step(msg, fn, *a, **kw):
    if not YES:
        print("  [삭제 예정]", msg)
        return
    try:
        fn(*a, **kw)
        print("  [삭제]", msg)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        print("  [건너뜀]", msg, f"({code})")


def empty_bucket(b):
    s3 = boto3.resource("s3", region_name=REGION).Bucket(b)
    s3.object_versions.delete()
    s3.objects.all().delete()
    s3.delete()


def main():
    print("삭제 대상 (Project=golf-booking)" + ("" if YES else "  ← 미리 보기, 실제 삭제는 --yes"))
    for n in ("golf-open-tee-times", "golf-remind-tomorrow", "golf-auto-no-show"):
        step(f"EventBridge 일정 {n}", c["scheduler"].delete_schedule, Name=n)
    step("CloudWatch 경보 2개", c["cloudwatch"].delete_alarms, AlarmNames=["golf-dlq-not-empty", "golf-booking-worker-errors"])
    step("CloudWatch 대시보드 golf-booking", c["cloudwatch"].delete_dashboards, DashboardNames=["golf-booking"])
    for fn in ("golf-booking-worker", "golf-score-ocr-worker", "golf-batch-worker", "golf-notify-worker"):
        if YES:
            try:
                for m in c["lambda"].list_event_source_mappings(FunctionName=fn)["EventSourceMappings"]:
                    c["lambda"].delete_event_source_mapping(UUID=m["UUID"])
            except ClientError:
                pass
        step(f"Lambda {fn}", c["lambda"].delete_function, FunctionName=fn)
    step("Elastic Beanstalk 환경 golf-api-prod (인스턴스·탄력적 IP 포함)", c["elasticbeanstalk"].terminate_environment,
         EnvironmentName="golf-api-prod")
    step("RDS golf-db (최종 스냅샷 없음)", c["rds"].delete_db_instance, DBInstanceIdentifier="golf-db",
         SkipFinalSnapshot=True, DeleteAutomatedBackups=True)
    ops = [i["InstanceId"] for r in c["ec2"].describe_instances(Filters=[
        {"Name": "tag:Name", "Values": ["golf-ops"]}, {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}])["Reservations"]
        for i in r["Instances"]]
    if ops:
        step(f"EC2 golf-ops {ops}", c["ec2"].terminate_instances, InstanceIds=ops)
    for q in ("golf-booking-queue", "golf-booking-dlq"):
        try:
            url = c["sqs"].get_queue_url(QueueName=q)["QueueUrl"]
            step(f"SQS {q}", c["sqs"].delete_queue, QueueUrl=url)
        except ClientError:
            pass
    for t in c["sns"].list_topics()["Topics"]:
        if t["TopicArn"].rsplit(":", 1)[-1] in ("golf-notifications", "golf-alerts"):
            step(f"SNS {t['TopicArn'].rsplit(':', 1)[-1]}", c["sns"].delete_topic, TopicArn=t["TopicArn"])
    step("DynamoDB golf-teetime-locks", c["dynamodb"].delete_table, TableName="golf-teetime-locks")
    for b in BUCKETS:
        step(f"S3 {b} (내용 포함)", empty_bucket, b)
    step("Secrets Manager golf/rds/mysql (즉시)", c["secretsmanager"].delete_secret, SecretId="golf/rds/mysql",
         ForceDeleteWithoutRecovery=True)
    step("Parameter Store /golf/auth-secret", c["ssm"].delete_parameter, Name="/golf/auth-secret")
    if not YES:
        print("  [삭제 예정] EB 애플리케이션, RDS 서브넷 그룹, 엔드포인트, 프라이빗 라우팅·서브넷, 보안 그룹 4개 (위 삭제가 끝난 뒤)")
        return

    print("EB 환경·RDS·EC2 종료 대기 (최대 15분)...")
    try:
        c["rds"].get_waiter("db_instance_deleted").wait(DBInstanceIdentifier="golf-db", WaiterConfig={"Delay": 20, "MaxAttempts": 45})
    except Exception:
        pass
    for _ in range(60):
        envs = c["elasticbeanstalk"].describe_environments(ApplicationName="golf-booking", EnvironmentNames=["golf-api-prod"])["Environments"] \
            if c["elasticbeanstalk"].describe_applications(ApplicationNames=["golf-booking"])["Applications"] else []
        if all(e["Status"] == "Terminated" for e in envs):
            break
        time.sleep(15)
    if ops:
        c["ec2"].get_waiter("instance_terminated").wait(InstanceIds=ops)
    step("EB 애플리케이션 golf-booking (코드 버전 포함)", c["elasticbeanstalk"].delete_application,
         ApplicationName="golf-booking", TerminateEnvByForce=True)
    step("RDS 서브넷 그룹", c["rds"].delete_db_subnet_group, DBSubnetGroupName="golf-db-subnets")

    ec2 = c["ec2"]
    vpc = S.get("vpc") or ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"][0]["VpcId"]
    eps = [e["VpcEndpointId"] for e in ec2.describe_vpc_endpoints(Filters=[{"Name": "vpc-id", "Values": [vpc]},
                                                                         {"Name": "tag:Project", "Values": ["golf-booking"]}])["VpcEndpoints"]]
    if eps:
        step(f"VPC 엔드포인트 {eps}", ec2.delete_vpc_endpoints, VpcEndpointIds=eps)
    # Lambda가 만든 ENI는 함수 삭제 후 몇 분 뒤 풀림 → 서브넷·보안 그룹 삭제 재시도
    for attempt in range(20):
        left = []
        for rt in ec2.describe_route_tables(Filters=[{"Name": "tag:Name", "Values": ["golf-private-rt"]}])["RouteTables"]:
            for a in rt["Associations"]:
                if not a.get("Main"):
                    try:
                        ec2.disassociate_route_table(AssociationId=a["RouteTableAssociationId"])
                    except ClientError:
                        pass
            try:
                ec2.delete_route_table(RouteTableId=rt["RouteTableId"]); print("  [삭제] 라우팅 테이블 golf-private-rt")
            except ClientError:
                left.append("rt")
        for sn in ec2.describe_subnets(Filters=[{"Name": "tag:Project", "Values": ["golf-booking"]}])["Subnets"]:
            try:
                ec2.delete_subnet(SubnetId=sn["SubnetId"]); print("  [삭제] 서브넷", sn["SubnetId"])
            except ClientError:
                left.append(sn["SubnetId"])
        for g in ec2.describe_security_groups(Filters=[{"Name": "vpc-id", "Values": [vpc]},
                                                       {"Name": "group-name", "Values": ["golf-app-sg", "golf-lambda-sg", "golf-ops-sg", "golf-rds-sg"]}])["SecurityGroups"]:
            if g.get("IpPermissions"):
                try:
                    ec2.revoke_security_group_ingress(GroupId=g["GroupId"], IpPermissions=g["IpPermissions"])
                except ClientError:
                    pass
        for g in ec2.describe_security_groups(Filters=[{"Name": "vpc-id", "Values": [vpc]},
                                                       {"Name": "group-name", "Values": ["golf-app-sg", "golf-lambda-sg", "golf-ops-sg", "golf-rds-sg"]}])["SecurityGroups"]:
            try:
                ec2.delete_security_group(GroupId=g["GroupId"]); print("  [삭제] 보안 그룹", g["GroupName"])
            except ClientError:
                left.append(g["GroupName"])
        if not left:
            break
        print(f"  Lambda 네트워크 인터페이스 해제 대기... 남은 것 {left}")
        time.sleep(30)
    if STATE_FILE.exists():
        STATE_FILE.unlink()
    print("완료. 과금 리소스가 남지 않았는지 콘솔 → 결제 및 비용 관리 또는 Learner Lab 남은 크레딧에서 확인하세요.")


if __name__ == "__main__":
    main()
