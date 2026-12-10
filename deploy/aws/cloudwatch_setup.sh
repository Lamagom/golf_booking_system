#!/bin/bash
# CloudWatch 대시보드(golf-booking) + 알람 9개 생성. CloudShell에서 실행.
# 사용: bash deploy/aws/cloudwatch_setup.sh <ALB_차원값> <대상그룹_차원값> <RDS_식별자> <ALERT_TOPIC_ARN> [ElastiCache_클러스터ID]
#   5번째 인자는 시연 당일 ElastiCache를 만든 경우에만. 기본(EC2 내 Redis)이면 생략 → 캐시 HIT는 GolfBooking 사용자 지표 위젯으로 표시
#   ALB 차원값   : 로드 밸런서 ARN의 'app/golf-alb/xxxxxxxx' 부분
#   대상그룹 차원값: 대상 그룹 ARN의 'targetgroup/golf-api-tg/xxxxxxxx' 부분
set -euo pipefail
ALB="${1:?ALB 차원값 (app/golf-alb/...)}"
TG="${2:?대상 그룹 차원값 (targetgroup/golf-api-tg/...)}"
RDS="${3:?RDS 식별자 (예: golf-db)}"
TOPIC="${4:?알람 SNS 주제 ARN (golf-alerts)}"
CACHE="${5:-}"
CACHE_METRIC=""
CACHE_TITLE=""
if [ -n "$CACHE" ]; then
  CACHE_METRIC=',
        ["AWS/ElastiCache", "CacheHits", "CacheClusterId", "'"$CACHE"'", {"stat": "Sum", "label": "ElastiCache HIT", "yAxis": "right"}]'
  CACHE_TITLE=" / ElastiCache"
fi
REGION="${AWS_REGION:-us-east-1}"
export AWS_DEFAULT_REGION="$REGION"
NS="GolfBooking"
FN_B="golf-booking-worker"; FN_O="golf-score-ocr-worker"; FN_BA="golf-batch-worker"

cat > /tmp/golf-dashboard.json <<JSON
{
  "widgets": [
    {"type": "text", "x": 0, "y": 0, "width": 24, "height": 2, "properties": {"markdown":
      "# Yeonam CC 예약 시스템\\n예약 파이프라인: API → DynamoDB 선점 → SQS → Lambda booking_worker → RDS → SNS | OCR: S3 → Lambda → Rekognition | 배치: EventBridge → Lambda"}},
    {"type": "metric", "x": 0, "y": 2, "width": 8, "height": 6, "properties": {"title": "예약 처리량 (요청/확정/충돌/실패)",
      "region": "$REGION", "stat": "Sum", "period": 60, "view": "timeSeries", "metrics": [
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"BookingRequested\"', 'Sum', 60)", "id": "req", "label": "요청"}],
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"BookingConfirmed\"', 'Sum', 60)", "id": "ok", "label": "확정"}],
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"LockConflict\"', 'Sum', 60)", "id": "conf", "label": "잠금 충돌"}],
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"BookingFailed\"', 'Sum', 60)", "id": "fail", "label": "워커 실패"}]]}},
    {"type": "metric", "x": 8, "y": 2, "width": 8, "height": 6, "properties": {"title": "SQS 대기열 / DLQ",
      "region": "$REGION", "period": 60, "view": "timeSeries", "metrics": [
        ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", "golf-booking-queue", {"stat": "Maximum", "label": "대기 메시지"}],
        ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", "golf-booking-dlq", {"stat": "Maximum", "label": "DLQ", "color": "#d62728"}],
        ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", "golf-booking-queue", {"stat": "Maximum", "label": "가장 오래된 메시지(초)", "yAxis": "right"}]]}},
    {"type": "metric", "x": 16, "y": 2, "width": 8, "height": 6, "properties": {"title": "확정 지연 (ms, 요청→확정)",
      "region": "$REGION", "period": 60, "view": "timeSeries", "metrics": [
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"BookingConfirmLatency\"', 'p95', 60)", "id": "lat", "label": "p95"}]]}},
    {"type": "metric", "x": 0, "y": 8, "width": 8, "height": 6, "properties": {"title": "Lambda 호출 / 오류",
      "region": "$REGION", "stat": "Sum", "period": 60, "view": "timeSeries", "metrics": [
        ["AWS/Lambda", "Invocations", "FunctionName", "$FN_B", {"label": "booking 호출"}],
        ["AWS/Lambda", "Errors", "FunctionName", "$FN_B", {"label": "booking 오류"}],
        ["AWS/Lambda", "Invocations", "FunctionName", "$FN_O", {"label": "ocr 호출"}],
        ["AWS/Lambda", "Errors", "FunctionName", "$FN_O", {"label": "ocr 오류"}],
        ["AWS/Lambda", "Invocations", "FunctionName", "$FN_BA", {"label": "batch 호출"}],
        ["AWS/Lambda", "Errors", "FunctionName", "$FN_BA", {"label": "batch 오류"}]]}},
    {"type": "metric", "x": 8, "y": 8, "width": 8, "height": 6, "properties": {"title": "Lambda 실행 시간 p95 (ms)",
      "region": "$REGION", "stat": "p95", "period": 60, "view": "timeSeries", "metrics": [
        ["AWS/Lambda", "Duration", "FunctionName", "$FN_B"],
        ["AWS/Lambda", "Duration", "FunctionName", "$FN_O"],
        ["AWS/Lambda", "Duration", "FunctionName", "$FN_BA"]]}},
    {"type": "metric", "x": 16, "y": 8, "width": 8, "height": 6, "properties": {"title": "티타임 조회 캐시 (HIT/MISS)",
      "region": "$REGION", "period": 60, "view": "timeSeries", "metrics": [
        ["$NS", "TeeTimeCacheHit", "Service", "api", {"stat": "Sum", "id": "h", "label": "HIT"}],
        ["$NS", "TeeTimeCacheMiss", "Service", "api", {"stat": "Sum", "id": "m", "label": "MISS"}],
        [{"expression": "100*h/(h+m)", "label": "히트율(%)", "id": "rate", "yAxis": "right"}]]}},
    {"type": "metric", "x": 0, "y": 14, "width": 8, "height": 6, "properties": {"title": "OCR 결과 (Rekognition)",
      "region": "$REGION", "period": 300, "view": "timeSeries", "metrics": [
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"OcrParsed\"', 'Sum', 300)", "id": "p", "label": "성공"}],
        [{"expression": "SEARCH('{$NS,Service} MetricName=\"OcrFailed\"', 'Sum', 300)", "id": "f", "label": "실패"}]]}},
    {"type": "metric", "x": 8, "y": 14, "width": 8, "height": 6, "properties": {"title": "ALB 요청 / 5xx / 응답시간",
      "region": "$REGION", "period": 60, "view": "timeSeries", "metrics": [
        ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", "$ALB", {"stat": "Sum"}],
        ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "LoadBalancer", "$ALB", {"stat": "Sum", "color": "#d62728"}],
        ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", "$ALB", {"stat": "p95", "yAxis": "right"}]]}},
    {"type": "metric", "x": 16, "y": 14, "width": 8, "height": 6, "properties": {"title": "RDS / DynamoDB${CACHE_TITLE}",
      "region": "$REGION", "period": 300, "view": "timeSeries", "metrics": [
        ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", "$RDS", {"stat": "Average", "label": "RDS CPU %"}],
        ["AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", "$RDS", {"stat": "Maximum", "label": "RDS 연결 수", "yAxis": "right"}],
        ["AWS/DynamoDB", "ConditionalCheckFailedRequests", "TableName", "golf-teetime-locks", {"stat": "Sum", "label": "DynamoDB 조건 실패(=충돌 차단)", "yAxis": "right"}]${CACHE_METRIC}]}},
    {"type": "log", "x": 0, "y": 20, "width": 24, "height": 6, "properties": {"title": "워커 최근 처리 로그",
      "region": "$REGION", "view": "table", "query":
      "SOURCE '/aws/lambda/$FN_B' | SOURCE '/aws/lambda/$FN_O' | SOURCE '/aws/lambda/$FN_BA' | fields @timestamp, worker, topic, outcome, reservation_id, status, total_score, error | filter ispresent(worker) | sort @timestamp desc | limit 20"}}
  ]
}
JSON
aws cloudwatch put-dashboard --dashboard-name golf-booking --dashboard-body file:///tmp/golf-dashboard.json
echo "대시보드 생성: golf-booking"

alarm() {  # 이름 네임스페이스 지표 차원 통계 임계값 비교 기간(초) 평가횟수
  aws cloudwatch put-metric-alarm --alarm-name "$1" --namespace "$2" --metric-name "$3" --dimensions $4 \
    --statistic "$5" --threshold "$6" --comparison-operator "$7" --period "$8" --evaluation-periods "$9" \
    --treat-missing-data notBreaching --alarm-actions "$TOPIC" --ok-actions "$TOPIC"
  echo "알람: $1"
}
alarm golf-dlq-not-empty          AWS/SQS            ApproximateNumberOfMessagesVisible Name=QueueName,Value=golf-booking-dlq   Maximum 1  GreaterThanOrEqualToThreshold 60  1
alarm golf-queue-backlog          AWS/SQS            ApproximateAgeOfOldestMessage      Name=QueueName,Value=golf-booking-queue Maximum 120 GreaterThanThreshold        60  2
alarm golf-booking-worker-errors  AWS/Lambda         Errors   Name=FunctionName,Value=$FN_B  Sum 3 GreaterThanOrEqualToThreshold 300 1
alarm golf-ocr-worker-errors      AWS/Lambda         Errors   Name=FunctionName,Value=$FN_O  Sum 1 GreaterThanOrEqualToThreshold 300 1
alarm golf-batch-worker-errors    AWS/Lambda         Errors   Name=FunctionName,Value=$FN_BA Sum 1 GreaterThanOrEqualToThreshold 300 1
alarm golf-alb-5xx                AWS/ApplicationELB HTTPCode_Target_5XX_Count Name=LoadBalancer,Value=$ALB Sum 5 GreaterThanOrEqualToThreshold 300 1
alarm golf-alb-unhealthy-target   AWS/ApplicationELB UnHealthyHostCount "Name=LoadBalancer,Value=$ALB Name=TargetGroup,Value=$TG" Maximum 1 GreaterThanOrEqualToThreshold 60 2
alarm golf-api-latency-high       AWS/ApplicationELB TargetResponseTime Name=LoadBalancer,Value=$ALB Average 1 GreaterThanThreshold 300 2
alarm golf-rds-cpu-high           AWS/RDS            CPUUtilization Name=DBInstanceIdentifier,Value=$RDS Average 80 GreaterThanThreshold 300 3
echo "완료. 알람은 golf-alerts → Lambda notify_worker가 받아 운영시스템 알림 기록에 남깁니다 (deploy/aws/sns_to_lambda.sh)."
