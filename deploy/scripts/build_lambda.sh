#!/bin/bash
# Lambda 4종 공용 배포 패키지(zip)를 만들어 배포 버킷에 올립니다. AWS CloudShell에서 프로젝트 루트 기준 실행.
# 사용: bash deploy/scripts/build_lambda.sh <DEPLOY_BUCKET> [REGION]
# 결과: s3://<DEPLOY_BUCKET>/lambda/golf-lambda.zip  (핸들러만 다르게 4개 함수에서 사용)
set -euo pipefail
BUCKET="${1:?배포 버킷 이름을 입력하세요}"
REGION="${2:-us-east-1}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD="$(mktemp -d)"

# Lambda(Amazon Linux, x86_64, Python 3.11)용 바이너리 휠을 받아 설치
python3 -m pip install --quiet --upgrade pip
python3 -m pip install --quiet --target "$BUILD" \
  --platform manylinux2014_x86_64 --implementation cp --python-version 3.11 --only-binary=:all: \
  -r "$ROOT/lambdas/requirements.txt"

# 애플리케이션 코드 (FastAPI 관련 모듈은 import하지 않으므로 함께 넣어도 무방)
cp -r "$ROOT/app" "$ROOT/lambdas" "$BUILD/"
find "$BUILD" -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -f "$BUILD/lambdas/requirements.txt"

( cd "$BUILD" && zip -qr /tmp/golf-lambda.zip . )
ls -lh /tmp/golf-lambda.zip
aws s3 cp /tmp/golf-lambda.zip "s3://${BUCKET}/lambda/golf-lambda.zip" --region "$REGION"
echo "업로드 완료: s3://${BUCKET}/lambda/golf-lambda.zip"
echo "함수 코드 갱신 (이미 만든 경우):"
for fn in booking_worker score_ocr_worker batch_worker notify_worker; do
  echo "  aws lambda update-function-code --function-name golf-${fn//_/-} --s3-bucket ${BUCKET} --s3-key lambda/golf-lambda.zip"
done
rm -rf "$BUILD"
