#!/bin/bash
# 비용 절감 구성: golf-ops EC2(t3.micro, 퍼블릭 서브넷) 한 대가 ① NAT 인스턴스 ② Redis 캐시를 겸합니다.
#   (API는 Elastic Beanstalk 인스턴스 2대 이상이 맡고, 이 서버는 API를 돌리지 않습니다)
#   - NAT 게이트웨이(약 $0.045/h + 데이터 요금) 대신: 프라이빗 서브넷의 Lambda → 이 EC2 → 인터넷(SNS·Rekognition·SQS·Secrets Manager API)
#   - ElastiCache(약 $0.017/h) 대신: 이 EC2의 Redis (Lambda가 캐시를 무효화할 수 있도록 VPC 안에서만 6379 공개, 비밀번호 필수)
# 실행 방법 (둘 중 하나):
#   a) EC2 시작 시 "고급 세부 정보 → 사용자 데이터"에 이 파일 내용 전체를 붙여 넣기 (권장)
#      → 결과는 EC2 Instance Connect에서  sudo tail -20 /var/log/cloud-init-output.log
#   b) EC2 Instance Connect에서 이 파일을 만들어  sudo bash setup_nat_redis.sh
# 재부팅·중지/시작 후에도 설정이 유지됩니다 (iptables 저장, sysctl 파일, systemd enable).
# 이 스크립트 다음에 CloudShell에서 deploy/aws/nat_instance_setup.sh 를 실행해 라우팅을 연결하세요.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "sudo로 실행하세요"; exit 1; }

# ---------- IMDSv2로 VPC 정보 조회 ----------
TOKEN=$(curl -fsS -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
md() { curl -fsS -H "X-aws-ec2-metadata-token: $TOKEN" "http://169.254.169.254/latest/meta-data/$1"; }
MAC=$(md mac)
VPC_CIDR=$(md "network/interfaces/macs/${MAC}/vpc-ipv4-cidr-block")
PRIVATE_IP=$(md local-ipv4)
IFACE=$(ip route show default | awk '/default/ {print $5; exit}')
echo "VPC CIDR=${VPC_CIDR}  사설 IP=${PRIVATE_IP}  인터페이스=${IFACE}"

# ---------- 1) NAT 인스턴스 ----------
echo "[1/2] NAT 설정 (IP 포워딩 + MASQUERADE)"
dnf install -y iptables-services >/dev/null
cat > /etc/sysctl.d/90-golf-nat.conf <<CONF
net.ipv4.ip_forward = 1
CONF
sysctl -p /etc/sysctl.d/90-golf-nat.conf

systemctl enable --now iptables
# iptables-services 기본 규칙은 SSH 외 INPUT/FORWARD를 REJECT 하므로 비웁니다.
# 접근 제어는 보안 그룹(golf-ec2-sg)이 담당합니다.
iptables -P INPUT ACCEPT
iptables -P FORWARD ACCEPT
iptables -F INPUT
iptables -F FORWARD
iptables -t nat -F POSTROUTING
iptables -t nat -A POSTROUTING -o "$IFACE" -s "$VPC_CIDR" -j MASQUERADE
service iptables save
iptables -t nat -S POSTROUTING

# ---------- 2) Redis (ElastiCache 대체) ----------
echo "[2/2] Redis 설치"
if dnf install -y redis6 >/dev/null 2>&1; then
  SVC=redis6; CONF=/etc/redis6/redis6.conf; CLI=redis6-cli
else
  dnf install -y valkey >/dev/null; SVC=valkey; CONF=/etc/valkey/valkey.conf; CLI=valkey-cli
fi

PASS_FILE=/etc/golf-redis.pass
if [ ! -s "$PASS_FILE" ]; then
  # URL에 그대로 넣을 수 있도록 16진수 문자만 (pipefail에서 SIGPIPE가 나지 않는 방식)
  openssl rand -hex 24 > "$PASS_FILE"
  chmod 600 "$PASS_FILE"
fi
REDIS_PASS=$(cat "$PASS_FILE")

# 부팅 시 네트워크보다 먼저 떠도 실패하지 않도록 0.0.0.0 바인드. 외부 접근은 보안 그룹(6379 ← golf-lambda-sg만)과 비밀번호로 차단
# 기존 설정 파일 끝에 덮어쓰기 블록 추가 (Redis는 같은 지시어가 여러 번이면 마지막 값을 사용)
sed -i '/^# >>> golf-booking/,/^# <<< golf-booking/d' "$CONF"
cat >> "$CONF" <<CONF
# >>> golf-booking
bind 0.0.0.0
protected-mode yes
requirepass ${REDIS_PASS}
maxmemory 64mb
maxmemory-policy allkeys-lru
save ""
appendonly no
# <<< golf-booking
CONF
systemctl enable "$SVC" >/dev/null
systemctl restart "$SVC"
sleep 1
"$CLI" -a "$REDIS_PASS" --no-auth-warning ping

REDIS_URL_EC2="redis://:${REDIS_PASS}@127.0.0.1:6379/0"
REDIS_URL_LAMBDA="redis://:${REDIS_PASS}@${PRIVATE_IP}:6379/0"

# API 환경 파일 갱신
ENV=/etc/golf-api.env
if [ -f "$ENV" ]; then
  sed -i '/^CACHE_BACKEND=/d;/^REDIS_URL=/d' "$ENV"
  printf 'CACHE_BACKEND=redis\nREDIS_URL=%s\n' "$REDIS_URL_EC2" >> "$ENV"
  systemctl restart golf-api || true
fi

cat <<OUT

===== 완료 =====
· Elastic Beanstalk(deploy/eb/eb.env의 REDIS_URL)과 Lambda 4종 환경 변수에 넣을 값:
    CACHE_BACKEND=redis
    REDIS_URL=${REDIS_URL_LAMBDA}
· 사설 IP(${PRIVATE_IP})는 중지/시작해도 바뀌지 않습니다 (퍼블릭 IP만 바뀜).
· 다음 단계 (CloudShell): bash deploy/aws/nat_instance_setup.sh <이 인스턴스 ID>
OUT
