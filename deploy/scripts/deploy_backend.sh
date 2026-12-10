#!/bin/bash
# 백엔드 번들(zip)을 배포 버킷에 업로드합니다. AWS CloudShell에서 프로젝트 루트 기준으로 실행.
# 사용: bash deploy/scripts/deploy_backend.sh <DEPLOY_BUCKET> [REGION]
set -euo pipefail
BUCKET="${1:?배포 버킷 이름을 입력하세요}"
REGION="${2:-us-east-1}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

if ! aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "버킷 생성: $BUCKET"
  if [ "$REGION" = "us-east-1" ]; then
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGION"
  else
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" --create-bucket-configuration LocationConstraint="$REGION"
  fi
fi

rm -f /tmp/golf-booking.zip
zip -qr /tmp/golf-booking.zip app frontend deploy tests init_db.py requirements.txt -x "*/__pycache__/*" "*.pyc"
aws s3 cp /tmp/golf-booking.zip "s3://${BUCKET}/releases/golf-booking.zip" --region "$REGION"
echo "업로드 완료: s3://${BUCKET}/releases/golf-booking.zip"
echo "EC2가 이미 실행 중이면 EC2에서: sudo bash /opt/golf-booking/deploy/ec2/redeploy.sh"
