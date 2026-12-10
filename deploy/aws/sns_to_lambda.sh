#!/bin/bash
# SNS 주제 2개(golf-notifications, golf-alerts)를 Lambda notify_worker에 구독시킵니다. (CloudShell, 메일 구독 없음)
# 사용: bash deploy/aws/sns_to_lambda.sh [함수 이름, 기본 golf-notify-worker]
# 콘솔로 할 경우: Lambda → golf-notify-worker → 트리거 추가 → SNS → 주제 선택 (두 주제 각각)
# 하는 일 (여러 번 실행해도 안전): Lambda 호출 권한(add-permission) → SNS 구독(protocol lambda)
set -euo pipefail
FN="${1:-golf-notify-worker}"
export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"
FN_ARN=$(aws lambda get-function --function-name "$FN" --query Configuration.FunctionArn --output text)
for TOPIC in golf-notifications golf-alerts; do
  ARN=$(aws sns create-topic --name "$TOPIC" --query TopicArn --output text)   # 있으면 기존 ARN 반환
  aws lambda add-permission --function-name "$FN" --statement-id "sns-${TOPIC}" --action lambda:InvokeFunction \
    --principal sns.amazonaws.com --source-arn "$ARN" >/dev/null 2>&1 || true
  EXIST=$(aws sns list-subscriptions-by-topic --topic-arn "$ARN" \
    --query "Subscriptions[?Endpoint=='${FN_ARN}'] | length(@)" --output text)
  if [ "$EXIST" = "0" ]; then
    aws sns subscribe --topic-arn "$ARN" --protocol lambda --notification-endpoint "$FN_ARN" >/dev/null
    echo "구독: ${TOPIC} → ${FN}"
  else
    echo "이미 구독됨: ${TOPIC} → ${FN}"
  fi
done
echo "확인: 운영시스템 → 시스템 탭 → 알림 기록에 '전달됨'이 붙으면 SNS → Lambda 경로가 동작하는 것입니다."
