#!/bin/bash
# Elastic Beanstalk 소스 번들(zip) 생성. 프로젝트 루트 기준.
# 사용: bash deploy/eb/build_bundle.sh [출력경로]   (기본 /tmp/golf-eb-<시각>.zip)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-/tmp/golf-eb-$(date +%Y%m%d-%H%M%S).zip}"
cd "$ROOT"
rm -f "$OUT"
# 화면(frontend)은 S3+CloudFront가 서빙하므로 번들에서 제외. Procfile·.ebextensions·.platform은 반드시 루트에.
zip -qr "$OUT" Procfile requirements.txt init_db.py app deploy/eb/initdb.sh .ebextensions .platform \
  -x "*/__pycache__/*" "*.pyc"
echo "$OUT"
