"""발표용 전체 구성으로 올리기 / 다시 최소 구성으로 내리기 (mini_deploy.py 로 만든 환경 위에서).

  python3 deploy/aws/full_up.py          # EB를 로드밸런서(ALB) + 서버 2대(2AZ)로, CloudFront https 주소 생성
  python3 deploy/aws/full_up.py --down   # EB를 서버 1대(로드밸런서 없음)로 되돌림. CloudFront는 남김(안 쓰면 거의 0원)
  python3 deploy/aws/full_up.py --status # 지금 구성과 주소만 보기

비용(us-east-1, 대략): 최소 구성 $0.05/h → 전체 구성 $0.10/h (ALB 약 $0.023/h + t3.micro 1대 추가 $0.010/h + 공인 IP).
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


def up():
    if env_type() == "LoadBalanced":
        log("EB는 이미 로드밸런서 구성")
    else:
        log("EB를 ALB + 서버 2대(us-east-1a·1b)로 바꾸는 중 (10~15분). 이 동안 주소가 잠깐 끊길 수 있음")
        eb.update_environment(EnvironmentName=ENV, OptionSettings=[
            o("aws:elasticbeanstalk:environment", "EnvironmentType", "LoadBalanced"),
            o("aws:elasticbeanstalk:environment", "LoadBalancerType", "application"),
            o("aws:ec2:vpc", "Subnets", f"{S['pub_a']},{S['pub_b']}"),
            o("aws:ec2:vpc", "ELBSubnets", f"{S['pub_a']},{S['pub_b']}"),
            o("aws:ec2:vpc", "ELBScheme", "public"),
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
        ])
        wait_ready("EB 전체 구성")
    cname = env()["CNAME"]
    if not S.get("cf_id"):
        r = cf.create_distribution(DistributionConfig={
            "CallerReference": f"golf-{int(time.time())}", "Comment": "Yeonam CC golf booking (https in front of Elastic Beanstalk)",
            "Enabled": True, "PriceClass": "PriceClass_100", "HttpVersion": "http2", "IsIPV6Enabled": True,
            "Origins": {"Quantity": 1, "Items": [{
                "Id": "eb", "DomainName": cname,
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
    for _ in range(90):
        st = cf.get_distribution(Id=S["cf_id"])["Distribution"]["Status"]
        if st == "Deployed":
            break
        time.sleep(10)
    log(f"CloudFront 상태: {st}")
    status()


def down():
    if env_type() != "LoadBalanced":
        log("EB는 이미 서버 1대 구성")
    else:
        log("EB를 서버 1대(로드밸런서 없음)로 되돌리는 중 (5~10분)")
        eb.update_environment(EnvironmentName=ENV, OptionSettings=[
            o("aws:elasticbeanstalk:environment", "EnvironmentType", "SingleInstance"),
            o("aws:ec2:vpc", "Subnets", S["pub_a"]),
            o("aws:elasticbeanstalk:command", "DeploymentPolicy", "AllAtOnce"),
        ])
        wait_ready("EB 최소 구성")
    if S.get("cf_id"):
        # 단일 인스턴스도 같은 EB 주소(CNAME)를 쓰므로 CloudFront는 그대로 동작
        log(f"CloudFront는 유지: https://{S['cf_domain']} (요청이 없으면 비용 거의 0)")
    status()


def status():
    e = env()
    n = len(eb.describe_environment_resources(EnvironmentName=ENV)["EnvironmentResources"]["Instances"])
    print()
    print(f"  구성: {env_type()} · 서버 {n}대 · {e['Status']}/{e['Health']}")
    print(f"  http : http://{e['CNAME']}/")
    if S.get("cf_domain"):
        print(f"  https: https://{S['cf_domain']}/   (발표 슬라이드 /present/ · 흐름 /cloud.html · 고객 /booking.html)")
    print(f"  점검 : python3 deploy/aws/preflight.py" + (f" --url https://{S['cf_domain']}" if S.get("cf_domain") else ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--down", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    status() if a.status else down() if a.down else up()
