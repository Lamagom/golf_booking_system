#!/bin/bash
# 프론트엔드를 S3에 올리고 CloudFront 캐시를 무효화합니다. AWS CloudShell에서 프로젝트 루트 기준으로 실행.
# 사용: bash deploy/scripts/deploy_frontend.sh <WEB_BUCKET> [CLOUDFRONT_DISTRIBUTION_ID] [API_BASE]
#   API_BASE를 비워 두면 같은 CloudFront 도메인의 /api/* 로 호출 (권장)
#   S3 웹사이트 주소로 직접 접속해 시연할 때만 API_BASE=http://<ALB DNS> 지정 (이때 CORS_ORIGINS 필요)
set -euo pipefail
BUCKET="${1:?웹 버킷 이름을 입력하세요}"
DIST_ID="${2:-}"
API_BASE="${3:-}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

TMP="$(mktemp -d)"
cp -r "$ROOT/frontend/." "$TMP/"
if [ -n "$API_BASE" ]; then
  sed -i "s#window.API_BASE = \"\";#window.API_BASE = \"${API_BASE%/}\";#" "$TMP/assets/config.js"
  echo "API_BASE = ${API_BASE%/}"
fi

aws s3 sync "$TMP" "s3://${BUCKET}" --delete --cache-control "no-cache"
echo "S3 업로드 완료: s3://${BUCKET}"

if [ -n "$DIST_ID" ]; then
  aws cloudfront create-invalidation --distribution-id "$DIST_ID" --paths "/*" --query "Invalidation.Id" --output text
  echo "CloudFront 무효화 요청 완료 (1~2분 소요)"
fi
rm -rf "$TMP"
