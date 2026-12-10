#!/bin/bash
# EC2 사용자 데이터 (Amazon Linux 2023). 인스턴스 최초 부팅 시 1회 실행됩니다.
# 전제: 인스턴스 프로파일 = LabInstanceProfile, 배포 버킷에 releases/golf-booking.zip 업로드 완료
set -euxo pipefail
exec > >(tee /var/log/golf-user-data.log) 2>&1

# ===================== 수정할 값 =====================
REGION="us-east-1"
DEPLOY_BUCKET="golf-deploy-CHANGE-ME"            # 백엔드 번들 버킷
DB_SECRET_ID="golf/rds/mysql"                     # Secrets Manager 시크릿 이름
DB_NAME="golfdb"                                  # RDS 생성 시 '초기 데이터베이스 이름'
CORS_ORIGINS="https://CHANGE-ME.cloudfront.net"   # CloudFront 도메인 (생성 후 /etc/golf-api.env에서 수정 가능)
# ====================================================

APP_DIR=/opt/golf-booking

timedatectl set-timezone Asia/Seoul                # 티타임은 한국 시간 기준
dnf install -y python3.11 python3.11-pip unzip mariadb105

id golf >/dev/null 2>&1 || useradd --system --create-home --shell /sbin/nologin golf
mkdir -p "$APP_DIR" /var/lib/golf/uploads

aws s3 cp "s3://${DEPLOY_BUCKET}/releases/golf-booking.zip" /tmp/golf-booking.zip --region "$REGION"
unzip -o /tmp/golf-booking.zip -d "$APP_DIR"

python3.11 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

cat > /etc/golf-api.env <<ENV
APP_ENV=aws
AWS_REGION=${REGION}
DEPLOY_BUCKET=${DEPLOY_BUCKET}
DB_SECRET_ID=${DB_SECRET_ID}
DB_NAME=${DB_NAME}
CORS_ORIGINS=${CORS_ORIGINS}
SERVE_FRONTEND=false
UPLOAD_DIR=/var/lib/golf/uploads
TZ=Asia/Seoul
AUTH_SECRET=$(openssl rand -hex 32)
ENV
chmod 640 /etc/golf-api.env

chown -R golf:golf "$APP_DIR" /var/lib/golf
cp "$APP_DIR/deploy/ec2/golf-api.service" /etc/systemd/system/golf-api.service
systemctl daemon-reload
systemctl enable --now golf-api

sleep 10
curl -fsS http://127.0.0.1:8000/api/health || (journalctl -u golf-api --no-pager -n 50; exit 1)
