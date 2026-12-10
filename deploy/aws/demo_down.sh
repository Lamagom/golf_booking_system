#!/bin/bash
# 시연·작업이 끝나면 과금 리소스를 멈춥니다. (CloudShell)
# 사용: bash deploy/aws/demo_down.sh              → 일정·알람 끄기, 앱 서버 0대, ops EC2·RDS 중지 (ALB는 유지)
#       bash deploy/aws/demo_down.sh --terminate  → 위 + Beanstalk 환경 종료 (ALB까지 삭제, 며칠 이상 쉴 때)
# 되돌리기: bash deploy/aws/demo_up.sh [--recreate]
set -euo pipefail
cd "$(dirname "$0")"
[ -f demo.env ] || { echo "deploy/aws/demo.env 가 없습니다 (demo.env.example 복사 후 수정)"; exit 1; }
source demo.env
source demo_common.sh
TERMINATE=false; [ "${1:-}" = "--terminate" ] && TERMINATE=true
export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"

echo "1) 배치 일정 끄기 (꺼진 DB로 Lambda가 반복 실패하지 않도록)"
for S in $SCHEDULES; do set_schedule_state "$S" DISABLED; done
for R in $RULES; do aws events disable-rule --name "$R" && echo "   규칙 $R → DISABLED"; done

echo "2) 알람 작업 끄기"
ALARMS=$(aws cloudwatch describe-alarms --alarm-name-prefix "$ALARM_PREFIX" --query 'MetricAlarms[].AlarmName' --output text 2>/dev/null || echo "")
[ -n "$ALARMS" ] && aws cloudwatch disable-alarm-actions --alarm-names $ALARMS && echo "   $(echo $ALARMS | wc -w)개" || echo "   (알람 없음 또는 조회 실패, 건너뜀)"

if $TERMINATE; then
  echo "3) Beanstalk 환경 종료: $EB_ENV (ALB·ASG·인스턴스 삭제, 애플리케이션·코드 버전은 유지)"
  [ "$(eb_status)" != "None" ] && aws elasticbeanstalk terminate-environment --environment-name "$EB_ENV" >/dev/null \
    && echo "   종료 요청. 다시 켤 때: bash deploy/aws/demo_up.sh --recreate (같은 CNAME으로 재생성 → CloudFront 그대로)" \
    || echo "   이미 없음"
else
  echo "3) 앱 서버 0대: $EB_ENV 의 Auto Scaling 그룹 (ALB는 유지, 약 \$0.03/h)"
  ASG=$(eb_asg)
  if [ "$ASG" != "None" ]; then
    aws autoscaling update-auto-scaling-group --auto-scaling-group-name "$ASG" --min-size 0 --max-size 0 --desired-capacity 0
    echo "   $ASG → 0대 (콘솔 상태가 회색/빨강으로 보이는 것은 정상)"
  else
    echo "   환경 없음 (건너뜀)"
  fi
fi

echo "4) ops EC2 중지 (NAT + Redis): $OPS_INSTANCE_ID"
aws ec2 stop-instances --instance-ids "$OPS_INSTANCE_ID" >/dev/null || true

echo "5) RDS 중지: $DB_ID (AWS 정책상 7일 뒤 자동 시작됨 → 다시 실행하세요)"
STATE=$(aws rds describe-db-instances --db-instance-identifier "$DB_ID" --query 'DBInstances[0].DBInstanceStatus' --output text)
if [ "$STATE" = "available" ]; then aws rds stop-db-instance --db-instance-identifier "$DB_ID" >/dev/null; echo "   중지 요청"; else echo "   현재 상태 $STATE (건너뜀)"; fi

echo "6) 남은 시간당 과금 리소스 점검"
NATS=$(aws ec2 describe-nat-gateways --filter "Name=state,Values=available,pending" --query 'NatGateways[].NatGatewayId' --output text)
[ -n "$NATS" ] && echo "   ⚠ NAT 게이트웨이: $NATS → aws ec2 delete-nat-gateway --nat-gateway-id <ID>"
CACHES=$(aws elasticache describe-cache-clusters --query 'CacheClusters[].CacheClusterId' --output text 2>/dev/null || true)
[ -n "$CACHES" ] && echo "   ⚠ ElastiCache: $CACHES → 콘솔에서 삭제"
EIPS=$(aws ec2 describe-addresses --query 'Addresses[?AssociationId==null].AllocationId' --output text)
[ -n "$EIPS" ] && echo "   ⚠ 연결 안 된 탄력적 IP: $EIPS → aws ec2 release-address --allocation-id <ID>"
RUNNING=$(aws ec2 describe-instances --filters "Name=instance-state-name,Values=running,pending" --query 'Reservations[].Instances[].InstanceId' --output text)
[ -n "$RUNNING" ] && echo "   · 아직 실행 중인 EC2: $RUNNING (종료되는 중이면 무시)"

cat <<OUT

===== 중지 완료 =====
멈춘 동안 남는 비용: ALB(유지 시 하루 약 \$0.6) + EBS·RDS 스토리지·Secrets Manager (하루 약 \$0.1)
며칠 쉴 때는 --terminate 로 ALB까지 지우세요. Lambda·SQS·SNS·DynamoDB·S3·CloudFront는 쓰지 않으면 거의 0입니다.
OUT
