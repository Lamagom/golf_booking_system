#!/bin/bash
# Elastic Beanstalk 환경 생성 또는 새 버전 배포 (AWS CloudShell, 프로젝트 루트에서).
#   처음: 애플리케이션·버전·환경 생성 (ALB + Auto Scaling 2~4대, AZ 2개, LabRole/LabInstanceProfile) 약 10분
#   이후: 같은 명령 = 새 코드 버전을 롤링 배포 (1대씩 교체 → 무중단)
# 사용: bash deploy/eb/eb_setup.sh
#       INIT_DB_RESET=true bash deploy/eb/eb_setup.sh   → 이번 배포 때만 DB 전체 재생성 (시연 전날 더미 날짜 맞추기)
set -euo pipefail
cd "$(dirname "$0")/../.."
[ -f deploy/eb/eb.env ] || { echo "deploy/eb/eb.env 가 없습니다 (eb.env.example 복사 후 수정)"; exit 1; }
source deploy/eb/eb.env
export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"
VERSION="v$(date +%Y%m%d-%H%M%S)"
WAIT="${WAIT:-true}"

echo "1) 앱 서버 보안 그룹 golf-app-sg (ALB → 80만 허용, RDS 3306·Redis 6379 접근 허용)"
APP_SG=$(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=golf-app-sg" \
  --query 'SecurityGroups[0].GroupId' --output text)
if [ "$APP_SG" = "None" ]; then
  APP_SG=$(aws ec2 create-security-group --group-name golf-app-sg --vpc-id "$VPC_ID" \
    --description "Yeonam CC API servers (Elastic Beanstalk)" --query GroupId --output text)
  echo "   생성: $APP_SG"
fi
allow() {  # allow <대상 SG> <포트> <설명>
  aws ec2 authorize-security-group-ingress --group-id "$1" \
    --ip-permissions "IpProtocol=tcp,FromPort=$2,ToPort=$2,UserIdGroupPairs=[{GroupId=${APP_SG},Description=\"$3\"}]" \
    >/dev/null 2>&1 && echo "   $1:$2 ← golf-app-sg" || echo "   $1:$2 이미 허용됨"
}
allow "$RDS_SG_ID" 3306 "API to RDS"
allow "$OPS_SG_ID" 6379 "API to Redis on ops"

echo "2) 로그인 서명 키 (Parameter Store SecureString: ${AUTH_SECRET_PARAM})"
if aws ssm get-parameter --name "$AUTH_SECRET_PARAM" >/dev/null 2>&1; then
  echo "   이미 있음"
else
  aws ssm put-parameter --name "$AUTH_SECRET_PARAM" --type SecureString --value "$(openssl rand -hex 32)" >/dev/null
  echo "   생성"
fi

echo "3) 소스 번들 업로드 → s3://${DEPLOY_BUCKET}/eb/${VERSION}.zip"
aws s3api head-bucket --bucket "$DEPLOY_BUCKET" >/dev/null 2>&1 || aws s3 mb "s3://${DEPLOY_BUCKET}" >/dev/null
BUNDLE=$(bash deploy/eb/build_bundle.sh "/tmp/golf-eb-${VERSION}.zip")
aws s3 cp "$BUNDLE" "s3://${DEPLOY_BUCKET}/eb/${VERSION}.zip" >/dev/null

echo "4) 애플리케이션·버전: ${EB_APP} / ${VERSION}"
if [ "$(aws elasticbeanstalk describe-applications --application-names "$EB_APP" --query 'length(Applications)' --output text)" = "0" ]; then
  aws elasticbeanstalk create-application --application-name "$EB_APP" \
    --description "Yeonam CC golf operations API" >/dev/null
fi
aws elasticbeanstalk create-application-version --application-name "$EB_APP" --version-label "$VERSION" \
  --source-bundle "S3Bucket=${DEPLOY_BUCKET},S3Key=eb/${VERSION}.zip" --process >/dev/null
for _ in $(seq 1 30); do   # --process: 번들 검사가 끝나야 배포 가능
  VS=$(aws elasticbeanstalk describe-application-versions --application-name "$EB_APP" --version-labels "$VERSION" \
    --query 'ApplicationVersions[0].Status' --output text)
  [ "$VS" = "PROCESSED" ] && break
  [ "$VS" = "FAILED" ] && { echo "   ⚠ 번들 검사 실패 (zip 루트에 Procfile·.ebextensions가 있는지 확인)"; exit 1; }
  sleep 2
done

# 환경 속성 (앱 설정) = Phase 3 어댑터를 모두 AWS로
ENV_OPTS=$(python3 - <<PY
import json, os
ns = "aws:elasticbeanstalk:application:environment"
env = {
  "AWS_REGION": "${AWS_DEFAULT_REGION}", "DB_SECRET_ID": "${DB_SECRET_ID}", "DB_NAME": "${DB_NAME}",
  "STORAGE_BACKEND": "s3", "S3_BUCKET": "${S3_BUCKET}", "LOCK_BACKEND": "dynamodb", "LOCK_TABLE": "${LOCK_TABLE}",
  "QUEUE_BACKEND": "sqs", "SQS_QUEUE_URL": "${SQS_QUEUE_URL}", "SQS_DLQ_URL": "${SQS_DLQ_URL}",
  "CACHE_BACKEND": "redis", "REDIS_URL": "${REDIS_URL}", "OCR_BACKEND": "rekognition",
  "NOTIFIER_BACKEND": "sns", "SNS_TOPIC_ARN": "${SNS_TOPIC_ARN}", "METRICS_BACKEND": "cloudwatch",
  "CORS_ORIGINS": "${CORS_ORIGINS}", "AUTH_SECRET_PARAM": "${AUTH_SECRET_PARAM}", "INIT_DB_RESET": "${INIT_DB_RESET:-false}",
}
if "${DB_HOST}":
    env["DB_HOST"] = "${DB_HOST}"
print(json.dumps([{"Namespace": ns, "OptionName": k, "Value": v} for k, v in env.items()]))
PY
)

STATUS=$(aws elasticbeanstalk describe-environments --application-name "$EB_APP" --environment-names "$EB_ENV" \
  --query "Environments[?Status!='Terminated'] | [0].Status" --output text)
if [ "$STATUS" = "None" ]; then
  STACK=$(aws elasticbeanstalk list-available-solution-stacks \
    --query "SolutionStacks[?contains(@, 'Amazon Linux 2023') && contains(@, 'Python 3.11')] | [0]" --output text)
  [ "$STACK" = "None" ] && STACK=$(aws elasticbeanstalk list-available-solution-stacks \
    --query "SolutionStacks[?contains(@, 'Amazon Linux 2023') && contains(@, 'Python')] | [0]" --output text)
  echo "5) 환경 생성: ${EB_ENV} (${STACK}) — 약 10분"
  INFRA=$(python3 - <<PY
import json
o = lambda ns, k, v: {"Namespace": ns, "OptionName": k, "Value": str(v)}
print(json.dumps([
  o("aws:elasticbeanstalk:environment", "EnvironmentType", "LoadBalanced"),
  o("aws:elasticbeanstalk:environment", "LoadBalancerType", "application"),
  o("aws:elasticbeanstalk:environment", "ServiceRole", "LabRole"),            # Learner Lab: 서비스 역할 = LabRole
  o("aws:autoscaling:launchconfiguration", "IamInstanceProfile", "LabInstanceProfile"),
  o("aws:autoscaling:launchconfiguration", "SecurityGroups", "${APP_SG}"),
  o("aws:autoscaling:launchconfiguration", "DisableIMDSv1", "true"),
  o("aws:ec2:instances", "InstanceTypes", "${INSTANCE_TYPE}"),
  o("aws:ec2:vpc", "VPCId", "${VPC_ID}"),
  o("aws:ec2:vpc", "Subnets", "${PUBLIC_SUBNETS}"),                         # 인스턴스: AZ 2개
  o("aws:ec2:vpc", "ELBSubnets", "${PUBLIC_SUBNETS}"),                      # ALB: AZ 2개
  o("aws:ec2:vpc", "AssociatePublicIpAddress", "true"),
  o("aws:ec2:vpc", "ELBScheme", "public"),
  o("aws:autoscaling:asg", "MinSize", "${MIN_SIZE}"),
  o("aws:autoscaling:asg", "MaxSize", "${MAX_SIZE}"),
  o("aws:autoscaling:asg", "Availability Zones", "Any 2"),
  o("aws:elasticbeanstalk:healthreporting:system", "SystemType", "basic"),
  o("aws:elasticbeanstalk:cloudwatch:logs", "StreamLogs", "true"),           # 앱 로그 → CloudWatch Logs
  o("aws:elasticbeanstalk:cloudwatch:logs", "RetentionInDays", "3"),
]))
PY
)
  OPTS=$(python3 -c "import json,sys; print(json.dumps(json.loads(sys.argv[1]) + json.loads(sys.argv[2])))" "$INFRA" "$ENV_OPTS")
  aws elasticbeanstalk create-environment --application-name "$EB_APP" --environment-name "$EB_ENV" \
    --cname-prefix "$CNAME_PREFIX" --solution-stack-name "$STACK" --version-label "$VERSION" \
    --option-settings "$OPTS" >/dev/null
  $WAIT && aws elasticbeanstalk wait environment-exists --application-name "$EB_APP" --environment-names "$EB_ENV"
else
  echo "5) 새 버전 롤링 배포: ${EB_ENV} (현재 ${STATUS}) — 1대씩 교체"
  aws elasticbeanstalk update-environment --application-name "$EB_APP" --environment-name "$EB_ENV" \
    --version-label "$VERSION" --option-settings "$ENV_OPTS" >/dev/null
  $WAIT && aws elasticbeanstalk wait environment-updated --application-name "$EB_APP" --environment-names "$EB_ENV"
fi

read -r CNAME HEALTH < <(aws elasticbeanstalk describe-environments --application-name "$EB_APP" --environment-names "$EB_ENV" \
  --query "Environments[?Status!='Terminated'] | [0].[CNAME,Health]" --output text)
echo
echo "===== 완료: ${EB_ENV} (상태 ${HEALTH}) ====="
echo "· API 주소: http://${CNAME}/api/health"
echo "· CloudFront: 오리진 도메인을 ${CNAME} (HTTP 전용) 으로, 동작 /api/* → 이 오리진 (docs/BEANSTALK_GUIDE.md 6단계)"
echo "· 로그: Beanstalk 콘솔 → ${EB_ENV} → 로그 / CloudWatch Logs /aws/elasticbeanstalk/${EB_ENV}/"
