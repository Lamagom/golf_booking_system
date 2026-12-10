#!/bin/bash
# NAT 게이트웨이 없이 VPC Lambda가 AWS API를 호출하도록 라우팅을 연결합니다. (CloudShell)
# 전제: golf-ops EC2에서 deploy/ec2/setup_nat_redis.sh 를 먼저 실행 (IP 포워딩·MASQUERADE·Redis)
# 사용: bash deploy/aws/nat_instance_setup.sh <golf-ops 인스턴스 ID>
# 하는 일 (여러 번 실행해도 안전):
#   1) EC2 원본/대상 확인(source/dest check) 끄기  ← NAT 인스턴스 필수 설정
#   2) 프라이빗 라우팅 테이블에 0.0.0.0/0 → EC2 네트워크 인터페이스 (기존 NAT 게이트웨이 경로는 교체)
#   3) S3·DynamoDB 게이트웨이 엔드포인트(무료)를 프라이빗 라우팅 테이블에 연결 → 이 트래픽은 NAT를 거치지 않음
#   4) golf-lambda-sg 생성(없으면), golf-ops 보안 그룹 인바운드 443·6379 ← golf-lambda-sg, golf-rds-sg 3306 ← golf-lambda-sg
#   5) 남아 있는 NAT 게이트웨이·ElastiCache 경고 출력
set -euo pipefail
INSTANCE_ID="${1:?golf-ops 인스턴스 ID (i-...)}"
REGION="${AWS_REGION:-us-east-1}"
export AWS_DEFAULT_REGION="$REGION"

read -r VPC_ID ENI_ID EC2_SG < <(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].[VpcId, NetworkInterfaces[0].NetworkInterfaceId, SecurityGroups[0].GroupId]' --output text)
echo "VPC=${VPC_ID}  ENI=${ENI_ID}  EC2 보안 그룹=${EC2_SG}"

echo "1) 원본/대상 확인 끄기"
aws ec2 modify-instance-attribute --instance-id "$INSTANCE_ID" --no-source-dest-check

echo "2) 프라이빗 라우팅 테이블 → EC2(NAT)"
# 서브넷이 연결돼 있고 인터넷 게이트웨이 경로가 없는 테이블 = 프라이빗
PRIVATE_RTBS=$(aws ec2 describe-route-tables --filters "Name=vpc-id,Values=${VPC_ID}" \
  --query "RouteTables[?length(Associations[?SubnetId]) > \`0\` && length(Routes[?starts_with(GatewayId || '', 'igw-')]) == \`0\`].RouteTableId" \
  --output text)
[ -n "$PRIVATE_RTBS" ] || { echo "프라이빗 라우팅 테이블을 찾지 못했습니다"; exit 1; }
for RTB in $PRIVATE_RTBS; do
  if aws ec2 replace-route --route-table-id "$RTB" --destination-cidr-block 0.0.0.0/0 \
       --network-interface-id "$ENI_ID" >/dev/null 2>&1; then
    echo "   ${RTB}: 기존 0.0.0.0/0 경로를 EC2로 교체"
  else
    aws ec2 create-route --route-table-id "$RTB" --destination-cidr-block 0.0.0.0/0 \
      --network-interface-id "$ENI_ID" >/dev/null
    echo "   ${RTB}: 0.0.0.0/0 → ${ENI_ID} 추가"
  fi
done

echo "3) 게이트웨이 엔드포인트 (S3, DynamoDB, 무료)"
for SVC in s3 dynamodb; do
  NAME="com.amazonaws.${REGION}.${SVC}"
  EP=$(aws ec2 describe-vpc-endpoints --filters "Name=vpc-id,Values=${VPC_ID}" "Name=service-name,Values=${NAME}" \
       "Name=vpc-endpoint-type,Values=Gateway" --query 'VpcEndpoints[0].VpcEndpointId' --output text)
  if [ "$EP" = "None" ] || [ -z "$EP" ]; then
    aws ec2 create-vpc-endpoint --vpc-id "$VPC_ID" --vpc-endpoint-type Gateway --service-name "$NAME" \
      --route-table-ids $PRIVATE_RTBS >/dev/null
    echo "   ${SVC}: 생성"
  else
    aws ec2 modify-vpc-endpoint --vpc-endpoint-id "$EP" --add-route-table-ids $PRIVATE_RTBS >/dev/null 2>&1 || true
    echo "   ${SVC}: ${EP} (프라이빗 라우팅 테이블 연결 확인)"
  fi
done

echo "4) 보안 그룹"
LAMBDA_SG=$(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=golf-lambda-sg" \
  --query 'SecurityGroups[0].GroupId' --output text)
if [ "$LAMBDA_SG" = "None" ] || [ -z "$LAMBDA_SG" ]; then
  LAMBDA_SG=$(aws ec2 create-security-group --vpc-id "$VPC_ID" --group-name golf-lambda-sg \
    --description "golf Lambda workers (outbound only)" --query GroupId --output text)
  echo "   golf-lambda-sg 생성: ${LAMBDA_SG}"
fi
allow() {  # allow <대상SG> <포트> <설명>
  aws ec2 authorize-security-group-ingress --group-id "$1" \
    --ip-permissions "IpProtocol=tcp,FromPort=$2,ToPort=$2,UserIdGroupPairs=[{GroupId=${LAMBDA_SG},Description=\"$3\"}]" \
    >/dev/null 2>&1 && echo "   $1: TCP $2 ← golf-lambda-sg ($3)" || echo "   $1: TCP $2 규칙 이미 있음"
}
allow "$EC2_SG" 443 "Lambda to AWS APIs via NAT instance"
allow "$EC2_SG" 6379 "Lambda to Redis on EC2"
RDS_SG=$(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=golf-rds-sg" \
  --query 'SecurityGroups[0].GroupId' --output text)
if [ "$RDS_SG" != "None" ] && [ -n "$RDS_SG" ]; then allow "$RDS_SG" 3306 "Lambda to RDS"; fi

echo "5) 과금 리소스 점검"
NATS=$(aws ec2 describe-nat-gateways --filter "Name=vpc-id,Values=${VPC_ID}" "Name=state,Values=available,pending" \
  --query 'NatGateways[].NatGatewayId' --output text)
if [ -n "$NATS" ]; then
  echo "   ⚠ NAT 게이트웨이가 남아 있습니다(시간당 과금): ${NATS}"
  echo "     삭제: aws ec2 delete-nat-gateway --nat-gateway-id <ID>  → 이후 탄력적 IP 해제: aws ec2 release-address --allocation-id <ID>"
else
  echo "   NAT 게이트웨이 없음"
fi
CACHES=$(aws elasticache describe-cache-clusters --query 'CacheClusters[].CacheClusterId' --output text 2>/dev/null || true)
[ -n "$CACHES" ] && echo "   ⚠ ElastiCache 클러스터가 있습니다(시간당 과금): ${CACHES}" || echo "   ElastiCache 없음"

cat <<OUT

===== 완료 =====
Lambda 4종 → 구성 → VPC: 프라이빗 서브넷 2개 + 보안 그룹 ${LAMBDA_SG} (golf-lambda-sg)
확인: booking_worker 테스트 이벤트 실행 → 로그에 Task timed out 이 없어야 합니다.
주의: golf-ops EC2가 꺼져 있으면 Lambda의 SNS·Rekognition 호출이 실패합니다 (demo_up.sh가 함께 켭니다).
OUT
