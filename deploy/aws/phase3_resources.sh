#!/bin/bash
# Phase 3 기본 리소스를 CLI로 한 번에 생성 (CloudShell). 콘솔로 만들어도 됩니다 (docs/PHASE3_AWS_GUIDE.md).
# 사용: bash deploy/aws/phase3_resources.sh <스코어카드버킷> <CloudFront도메인(https://...)>
#   (메일 구독은 만들지 않습니다. SNS 주제 2개는 Lambda notify_worker가 구독: deploy/aws/sns_to_lambda.sh)
set -euo pipefail
BUCKET="${1:?스코어카드 버킷 이름}"
ORIGIN="${2:?CloudFront 도메인 (예: https://d123.cloudfront.net, 아직 없으면 https://example.com 후 나중에 다시 실행)}"
REGION="${AWS_REGION:-us-east-1}"
export AWS_DEFAULT_REGION="$REGION"

echo "1) DynamoDB 선점 잠금 테이블 (온디맨드, TTL=expires_at)"
aws dynamodb create-table --table-name golf-teetime-locks --billing-mode PAY_PER_REQUEST \
  --attribute-definitions AttributeName=lock_key,AttributeType=S \
  --key-schema AttributeName=lock_key,KeyType=HASH >/dev/null 2>&1 || echo "   (이미 있음)"
aws dynamodb wait table-exists --table-name golf-teetime-locks
aws dynamodb update-time-to-live --table-name golf-teetime-locks \
  --time-to-live-specification "Enabled=true,AttributeName=expires_at" >/dev/null 2>&1 || true

echo "2) SQS DLQ + 메인 큐 (maxReceiveCount=3, 가시성 제한 시간 20초 ≥ booking_worker 제한 시간 15초, DLQ까지 약 1분)"
DLQ_URL=$(aws sqs create-queue --queue-name golf-booking-dlq --query QueueUrl --output text 2>/dev/null \
  || aws sqs get-queue-url --queue-name golf-booking-dlq --query QueueUrl --output text)
aws sqs set-queue-attributes --queue-url "$DLQ_URL" --attributes MessageRetentionPeriod=1209600
DLQ_ARN=$(aws sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names QueueArn --query Attributes.QueueArn --output text)
cat > /tmp/golf-queue-attrs.json <<JSON
{"VisibilityTimeout": "20", "ReceiveMessageWaitTimeSeconds": "10",
 "RedrivePolicy": "{\"deadLetterTargetArn\":\"${DLQ_ARN}\",\"maxReceiveCount\":\"3\"}"}
JSON
QUEUE_URL=$(aws sqs create-queue --queue-name golf-booking-queue --query QueueUrl --output text 2>/dev/null \
  || aws sqs get-queue-url --queue-name golf-booking-queue --query QueueUrl --output text)
aws sqs set-queue-attributes --queue-url "$QUEUE_URL" --attributes file:///tmp/golf-queue-attrs.json

echo "3) SNS 주제 2개: golf-notifications(고객 문자 알림), golf-alerts(CloudWatch 알람). 구독은 Lambda 생성 후"
TOPIC_ARN=$(aws sns create-topic --name golf-notifications --query TopicArn --output text)
ALERT_ARN=$(aws sns create-topic --name golf-alerts --query TopicArn --output text)

echo "4) 스코어카드 S3 버킷 (비공개) + CORS (브라우저 Presigned POST 허용)"
aws s3api create-bucket --bucket "$BUCKET" >/dev/null 2>&1 || echo "   (이미 있음)"
sed "s#https://CHANGE-ME.cloudfront.net#${ORIGIN}#" "$(dirname "$0")/s3-scorecards-cors.json" > /tmp/golf-cors.json
aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration file:///tmp/golf-cors.json

cat <<OUT

===== 생성 완료: 아래 값을 deploy/eb/eb.env 와 Lambda 환경 변수에 넣으세요 =====
S3_BUCKET=${BUCKET}
SQS_QUEUE_URL=${QUEUE_URL}
SQS_DLQ_URL=${DLQ_URL}
SNS_TOPIC_ARN=${TOPIC_ARN}
ALERT_TOPIC_ARN=${ALERT_ARN}   (CloudWatch 알람용)
LOCK_TABLE=golf-teetime-locks
다음: Lambda 4종 생성 후  bash deploy/aws/sns_to_lambda.sh golf-notify-worker
OUT
