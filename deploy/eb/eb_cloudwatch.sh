#!/bin/bash
# Beanstalk가 만든 ALB·대상 그룹을 찾아 CloudWatch 대시보드·알람을 만듭니다. (CloudShell, 프로젝트 루트)
# 사용: bash deploy/eb/eb_cloudwatch.sh <RDS_식별자> <ALERT_TOPIC_ARN>
#   + Auto Scaling 그룹 지표 수집을 켜서 콘솔에서 '서비스 중 인스턴스 수' 변화를 볼 수 있게 합니다 (장애 조치 시연).
set -euo pipefail
cd "$(dirname "$0")/../.."
source deploy/eb/eb.env
export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"
RDS="${1:?RDS 식별자 (예: golf-db)}"
TOPIC="${2:?알람 SNS 주제 ARN (golf-alerts)}"
read -r ALB_ARN ASG < <(aws elasticbeanstalk describe-environment-resources --environment-name "$EB_ENV" \
  --query 'EnvironmentResources.[LoadBalancers[0].Name, AutoScalingGroups[0].Name]' --output text)
TG_ARN=$(aws elbv2 describe-target-groups --load-balancer-arn "$ALB_ARN" --query 'TargetGroups[0].TargetGroupArn' --output text)
echo "ALB: ${ALB_ARN#*:loadbalancer/}  /  대상 그룹: ${TG_ARN##*:}  /  ASG: $ASG"
aws autoscaling enable-metrics-collection --auto-scaling-group-name "$ASG" --granularity 1Minute
bash deploy/aws/cloudwatch_setup.sh "${ALB_ARN#*:loadbalancer/}" "${TG_ARN##*:}" "$RDS" "$TOPIC"
