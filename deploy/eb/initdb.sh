#!/bin/bash
# Elastic Beanstalk 배포 때 리더 인스턴스 1대에서만 실행 (.ebextensions container_commands, leader_only)
#   - 테이블이 없으면 만들고, 비어 있으면 기준정보·더미 데이터·시연 직원 계정 생성
#   - 환경 속성 INIT_DB_RESET=true 로 한 번 배포하면 전체 재생성 (시연 전날 데이터 날짜 맞추기). 끝나면 false로!
set -euo pipefail
GET_CONFIG=${EB_GET_CONFIG:-/opt/elasticbeanstalk/bin/get-config}   # 로컬 검증 때만 바꿈
eval "$("$GET_CONFIG" environment | python3 -c '
import json, shlex, sys
for k, v in json.load(sys.stdin).items():
    print(f"export {k}={shlex.quote(str(v))}")')"
# 앱 가상환경 (AL2023 Python 플랫폼: /var/app/venv/staging-*/)
if [ -z "${VIRTUAL_ENV:-}" ] && ls -d /var/app/venv/*/ >/dev/null 2>&1; then
  VENV=$(ls -d /var/app/venv/*/ | head -1)
  source "${VENV}bin/activate"
fi
if [ "${INIT_DB_RESET:-false}" = "true" ]; then
  echo "[initdb] INIT_DB_RESET=true → 전체 재생성"
  python3 init_db.py --reset
else
  python3 init_db.py
fi
