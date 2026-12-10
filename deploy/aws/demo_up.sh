#!/bin/bash
# 시연·작업 전에 리소스를 다시 켭니다. (CloudShell, 약 5~10분)
# 사용: bash deploy/aws/demo_up.sh             → RDS·ops EC2 시작, 앱 서버 EB_MIN대, 일정·알람 켜기, 헬스 체크
#       bash deploy/aws/demo_up.sh --recreate  → --terminate 로 지웠던 Beanstalk 환경을 다시 생성 (약 10분 추가)
set -euo pipefail
cd "$(dirname "$0")"
[ -f demo.env ] || { echo "deploy/aws/demo.env 가 없습니다 (demo.env.example 복사 후 수정)"; exit 1; }
source demo.env
source demo_common.sh
RECREATE=false; [ "${1:-}" = "--recreate" ] && RECREATE=true
export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"
WAIT="${WAIT:-true}"   # 테스트용: WAIT=false 이면 대기 생략

echo "1) RDS 시작: $DB_ID"
STATE=$(aws rds describe-db-instances --db-instance-identifier "$DB_ID" --query 'DBInstances[0].DBInstanceStatus' --output text)
[ "$STATE" = "stopped" ] && aws rds start-db-instance --db-instance-identifier "$DB_ID" >/dev/null && echo "   시작 요청" || echo "   현재 상태 $STATE"

echo "2) ops EC2 시작 (NAT + Redis): $OPS_INSTANCE_ID"
aws ec2 start-instances --instance-ids "$OPS_INSTANCE_ID" >/dev/null
if $WAIT; then
  aws ec2 wait instance-running --instance-ids "$OPS_INSTANCE_ID"
  echo "   RDS 사용 가능 대기 (보통 3~7분)..."
  aws rds wait db-instance-available --db-instance-identifier "$DB_ID"
fi

echo "3) 앱 서버 (Elastic Beanstalk: $EB_ENV)"
if [ "$(eb_status)" = "None" ]; then
  if $RECREATE; then
    (cd ../.. && WAIT=$WAIT bash deploy/eb/eb_setup.sh)
  else
    echo "   ⚠ 환경이 없습니다. bash deploy/aws/demo_up.sh --recreate 로 다시 만드세요."; exit 1
  fi
else
  ASG=$(eb_asg)
  aws autoscaling update-auto-scaling-group --auto-scaling-group-name "$ASG" \
    --min-size "$EB_MIN" --max-size "$EB_MAX" --desired-capacity "$EB_MIN"
  echo "   $ASG → ${EB_MIN}대 (최대 ${EB_MAX})"
  if $WAIT; then
    echo "   인스턴스 정상 대기..."
    for _ in $(seq 1 60); do
      H=$(aws elasticbeanstalk describe-environments --environment-names "$EB_ENV" \
          --query "Environments[?Status!='Terminated'] | [0].Health" --output text)
      N=$(aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "$ASG" \
          --query "length(AutoScalingGroups[0].Instances[?LifecycleState=='InService'])" --output text)
      echo "   InService ${N}/${EB_MIN} · 상태 ${H}"
      [ "$N" -ge "$EB_MIN" ] && [ "$H" = "Green" ] && break
      sleep 15
    done
  fi
fi

echo "4) 배치 일정·알람 켜기"
for S in $SCHEDULES; do set_schedule_state "$S" ENABLED; done
for R in $RULES; do aws events enable-rule --name "$R" && echo "   규칙 $R → ENABLED"; done
ALARMS=$(aws cloudwatch describe-alarms --alarm-name-prefix "$ALARM_PREFIX" --query 'MetricAlarms[].AlarmName' --output text 2>/dev/null || echo "")
[ -n "$ALARMS" ] && aws cloudwatch enable-alarm-actions --alarm-names $ALARMS && echo "   알람 $(echo $ALARMS | wc -w)개 켬" || echo "   (알람 없음 또는 조회 실패, 건너뜀)"

echo "5) 확인"
if [ -n "${CF_DISTRIBUTION_ID:-}" ]; then
  CF_DOMAIN=$(aws cloudfront get-distribution --id "$CF_DISTRIBUTION_ID" --query 'Distribution.DomainName' --output text)
  if $WAIT; then
    for i in 1 2 3 4; do   # 여러 번 불러 AZ 2개의 서버가 번갈아 응답하는지 확인
      R=$(curl -fsS -m 10 "https://${CF_DOMAIN}/api/health" || true)
      if [ -n "$R" ]; then echo "$R" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("   ", d["status"], "·", d["served_by"]["label"])'
      else echo "    응답 없음 (CloudFront 반영 중이면 잠시 후 다시 확인)"; fi
    done
  else
    echo "   https://${CF_DOMAIN}/api/health 를 직접 확인하세요"
  fi
fi
echo "===== 켜기 완료. 끝나면 bash deploy/aws/demo_down.sh ====="
