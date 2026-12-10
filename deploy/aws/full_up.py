"""발표용 전체 구성으로 올리기 / 다시 최소 구성으로 내리기 (mini_deploy.py 로 만든 환경 위에서).

  python3 deploy/aws/full_up.py          # ALB + 서버 2대(2AZ) 환경 golf-api-full 을 만들고 같은 주소로 맞바꿈, CloudFront https 주소 생성
  python3 deploy/aws/full_up.py --down   # 주소를 서버 1대 환경으로 되돌리고 golf-api-full 삭제. CloudFront는 남김(안 쓰면 거의 0원)
  주의: 전체 구성 중에는 mini_deploy.py --code 가 서버 1대 환경(golf-api-prod)에만 배포됩니다. 코드를 바꾸면 --down 후 배포하세요.
  python3 deploy/aws/full_up.py --status # 지금 구성과 주소만 보기

비용(us-east-1, 대략): 최소 구성 $0.05/h → 전체 구성 $0.10/h (ALB 약 $0.023/h + t3.micro 2대 추가(대기 중인 1대 환경 포함 3대) $0.021/h + 공인 IP).
상태는 mini_deploy.py 와 같은 ~/.golf-mini-state.json 에 저장합니다 (cf_id, cf_domain).
"""
import argparse
import json
import os
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "us-east-1"
STATE_FILE = Path.home() / ".golf-mini-state.json"
if not STATE_FILE.exists():
    raise SystemExit("~/.golf-mini-state.json 이 없습니다. 먼저 mini_deploy.py 로 배포하세요.")
S = json.loads(STATE_FILE.read_text())
sess = boto3.Session(region_name=REGION)
eb, s3, cf, elb = (sess.client(x) for x in ("elasticbeanstalk", "s3", "cloudfront", "elbv2"))
ENV = "golf-api-prod"
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"          # AWS 관리형 캐시 정책
ALL_VIEWER_EXCEPT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"    # AWS 관리형 오리진 요청 정책


def save():
    STATE_FILE.write_text(json.dumps(S, indent=1))
    os.chmod(STATE_FILE, 0o600)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def o(n, k, v):
    return {"Namespace": n, "OptionName": k, "Value": str(v)}


def env():
    return eb.describe_environments(ApplicationName="golf-booking", EnvironmentNames=[ENV])["Environments"][0]


def wait_ready(what):
    time.sleep(20)
    for _ in range(150):
        e = env()
        if e["Status"] == "Ready":
            log(f"{what}: Ready / {e['Health']}")
            return e
        time.sleep(10)
    raise SystemExit(f"{what}: 25분 안에 Ready가 안 됨 (EB 콘솔 > 이벤트 확인)")


def env_type():
    cfg = eb.describe_configuration_settings(ApplicationName="golf-booking", EnvironmentName=ENV)["ConfigurationSettings"][0]
    for x in cfg["OptionSettings"]:
        if x["Namespace"] == "aws:elasticbeanstalk:environment" and x["OptionName"] == "EnvironmentType":
            return x.get("Value")


def cors(origins):
    s3.put_bucket_cors(Bucket=S["score_bucket"], CORSConfiguration={"CORSRules": [{
        "AllowedOrigins": origins, "AllowedMethods": ["POST", "GET", "HEAD"], "AllowedHeaders": ["*"],
        "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 3000}]})


FULL = "golf-api-full"


def full_env():
    es = eb.describe_environments(ApplicationName="golf-booking", EnvironmentNames=[FULL], IncludeDeleted=False)["Environments"]
    es = [e for e in es if e["Status"] not in ("Terminated", "Terminating")]
    return es[0] if es else None


def wait_env(name, what):
    time.sleep(20)
    for _ in range(150):
        e = eb.describe_environments(ApplicationName="golf-booking", EnvironmentNames=[name])["Environments"][0]
        if e["Status"] == "Ready":
            log(f"{what}: Ready / {e['Health']}")
            return e
        time.sleep(10)
    raise SystemExit(f"{what}: 25분 안에 Ready가 안 됨 (EB 콘솔 > 이벤트 확인)")


def up():
    # 단일 인스턴스 환경은 로드밸런서 종류(ALB)를 나중에 바꿀 수 없어서,
    # ALB 환경 golf-api-full 을 새로 만들고 주소(CNAME)를 맞바꿉니다 (블루/그린 전환과 같은 방식).
    prod = env()
    main_cname = f"{S['cname_prefix']}.{REGION}.elasticbeanstalk.com"
    if not full_env():
        cfg = eb.describe_configuration_settings(ApplicationName="golf-booking", EnvironmentName=ENV)["ConfigurationSettings"][0]
        env_vars = [x for x in cfg["OptionSettings"] if x["Namespace"] == "aws:elasticbeanstalk:application:environment"]
        env_vars = [{"Namespace": x["Namespace"], "OptionName": x["OptionName"], "Value": x.get("Value", "")} for x in env_vars]
        infra = [
            o("aws:elasticbeanstalk:environment", "EnvironmentType", "LoadBalanced"),
            o("aws:elasticbeanstalk:environment", "LoadBalancerType", "application"),
            o("aws:elasticbeanstalk:environment", "ServiceRole", "LabRole"),
            o("aws:autoscaling:launchconfiguration", "IamInstanceProfile", "LabInstanceProfile"),
            o("aws:autoscaling:launchconfiguration", "SecurityGroups", S["sg_app"]),
            o("aws:autoscaling:launchconfiguration", "DisableIMDSv1", "true"),
            o("aws:ec2:instances", "InstanceTypes", "t3.micro"),
            o("aws:ec2:vpc", "VPCId", S["vpc"]),
            o("aws:ec2:vpc", "Subnets", f"{S['pub_a']},{S['pub_b']}"),
            o("aws:ec2:vpc", "ELBSubnets", f"{S['pub_a']},{S['pub_b']}"),
            o("aws:ec2:vpc", "ELBScheme", "public"),
            o("aws:ec2:vpc", "AssociatePublicIpAddress", "true"),
            o("aws:autoscaling:asg", "MinSize", 2),
            o("aws:autoscaling:asg", "MaxSize", 4),
            o("aws:autoscaling:asg", "Availability Zones", "Any 2"),
            o("aws:elasticbeanstalk:environment:process:default", "HealthCheckPath", "/api/health"),
            o("aws:elasticbeanstalk:environment:process:default", "HealthCheckInterval", 10),
            o("aws:elasticbeanstalk:environment:process:default", "HealthyThresholdCount", 2),
            o("aws:elasticbeanstalk:environment:process:default", "UnhealthyThresholdCount", 2),
            o("aws:elasticbeanstalk:environment:process:default", "DeregistrationDelay", 5),
            o("aws:elasticbeanstalk:command", "DeploymentPolicy", "Rolling"),
            o("aws:elasticbeanstalk:command", "BatchSizeType", "Fixed"),
            o("aws:elasticbeanstalk:command", "BatchSize", 1),
            o("aws:elasticbeanstalk:healthreporting:system", "SystemType", "basic"),
            o("aws:elasticbeanstalk:cloudwatch:logs", "StreamLogs", "true"),
            o("aws:elasticbeanstalk:cloudwatch:logs", "RetentionInDays", "3"),
        ]
        eb.create_environment(ApplicationName="golf-booking", EnvironmentName=FULL, CNAMEPrefix=f"{S['cname_prefix']}-full",
                              SolutionStackName=prod["SolutionStackName"], VersionLabel=prod["VersionLabel"],
                              OptionSettings=infra + env_vars, Tags=[{"Key": "Project", "Value": "golf-booking"}])
        log(f"ALB 환경 {FULL} 생성 중 (서버 2대 us-east-1a·1b, 같은 코드 {prod['VersionLabel']}, 8~12분)")
    full = wait_env(FULL, "ALB 환경")
    if full["CNAME"] != main_cname:
        eb.swap_environment_cnames(SourceEnvironmentName=ENV, DestinationEnvironmentName=FULL)
        log(f"주소 맞바꿈: {main_cname} → ALB 환경 (DNS 반영 1~2분)")
        wait_env(FULL, "주소 전환")
    S["full_mode"] = True
    save()
    if not S.get("cf_id"):
        r = cf.create_distribution(DistributionConfig={
            "CallerReference": f"golf-{int(time.time())}", "Comment": "Yeonam CC golf booking (https in front of Elastic Beanstalk)",
            "Enabled": True, "PriceClass": "PriceClass_100", "HttpVersion": "http2", "IsIPV6Enabled": True,
            "Origins": {"Quantity": 1, "Items": [{
                "Id": "eb", "DomainName": main_cname,
                "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only",
                                       "OriginReadTimeout": 30, "OriginKeepaliveTimeout": 5}}]},
            "DefaultCacheBehavior": {
                "TargetOriginId": "eb", "ViewerProtocolPolicy": "redirect-to-https", "Compress": True,
                "AllowedMethods": {"Quantity": 7, "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
                                   "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
                "CachePolicyId": CACHING_DISABLED, "OriginRequestPolicyId": ALL_VIEWER_EXCEPT_HOST},
        })
        S["cf_id"], S["cf_domain"] = r["Distribution"]["Id"], r["Distribution"]["DomainName"]
        save()
        log(f"CloudFront 생성: https://{S['cf_domain']} (전 세계 배포 5~10분)")
    cors([S["site"], f"https://{S['cf_domain']}"])
    log("S3 스코어카드 버킷 CORS에 CloudFront 주소 추가")
    st = "?"
    for _ in range(90):
        st = cf.get_distribution(Id=S["cf_id"])["Distribution"]["Status"]
        if st == "Deployed":
            break
        time.sleep(10)
    log(f"CloudFront 상태: {st}")
    status()


def down():
    main_cname = f"{S['cname_prefix']}.{REGION}.elasticbeanstalk.com"
    full = full_env()
    if full:
        if full["CNAME"] == main_cname:
            eb.swap_environment_cnames(SourceEnvironmentName=ENV, DestinationEnvironmentName=FULL)
            log(f"주소를 서버 1대 환경으로 되돌림: {main_cname}")
            wait_env(ENV, "주소 전환")
            time.sleep(90)   # DNS TTL(60초) 지나서 지우기
        eb.terminate_environment(EnvironmentName=FULL)
        log(f"ALB 환경 {FULL} 삭제 시작 (ALB·서버 2대 정리, 5분)")
    else:
        log("ALB 환경 없음 (이미 최소 구성)")
    S["full_mode"] = False
    save()
    if S.get("cf_id"):
        log(f"CloudFront는 유지: https://{S['cf_domain']} (같은 EB 주소를 보므로 그대로 동작, 요청 없으면 거의 0원)")
    status()


def status():
    print()
    for name in (ENV, FULL):
        es = [e for e in eb.describe_environments(ApplicationName="golf-booking", EnvironmentNames=[name])["Environments"]
              if e["Status"] not in ("Terminated", "Terminating")]
        if es:
            e = es[0]
            n = len(eb.describe_environment_resources(EnvironmentName=name)["EnvironmentResources"]["Instances"])
            print(f"  {name}: 서버 {n}대 · {e['Status']}/{e['Health']} · http://{e['CNAME']}/")
    if S.get("cf_domain"):
        print(f"  https: https://{S['cf_domain']}/   (발표 슬라이드 /present/ · 흐름 /cloud.html · 고객 /booking.html)")
    print(f"  점검 : python3 deploy/aws/preflight.py" + (f" --url https://{S['cf_domain']}" if S.get("cf_domain") else ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--down", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    status() if a.status else down() if a.down else up()
