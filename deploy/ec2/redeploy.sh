#!/bin/bash
# EC2에서 코드 갱신: 배포 버킷의 최신 번들을 받아 재시작합니다.
# 사용: sudo bash /opt/golf-booking/deploy/ec2/redeploy.sh
set -euo pipefail
source /etc/golf-api.env
APP_DIR=/opt/golf-booking
aws s3 cp "s3://${DEPLOY_BUCKET}/releases/golf-booking.zip" /tmp/golf-booking.zip --region "$AWS_REGION"
rm -rf "$APP_DIR/app" "$APP_DIR/frontend"
unzip -o /tmp/golf-booking.zip -d "$APP_DIR"
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
chown -R golf:golf "$APP_DIR"
cp "$APP_DIR/deploy/ec2/golf-api.service" /etc/systemd/system/golf-api.service
systemctl daemon-reload
systemctl restart golf-api
sleep 5
curl -fsS http://127.0.0.1:8000/api/health && echo " <- 재배포 완료"
