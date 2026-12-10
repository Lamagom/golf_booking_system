# 최종 구성 배포 가이드: Elastic Beanstalk (AZ 2개, ALB + Auto Scaling)

> **처음 배포한다면** [`AWS_SETUP_STEP_BY_STEP.md`](AWS_SETUP_STEP_BY_STEP.md) 하나만 위에서부터 따라 하세요. 이 문서는 세부 참고용입니다.

Phase 2의 "EC2 1대 + ALB"를 **Elastic Beanstalk 환경(ALB + Auto Scaling 2~4대, AZ 2개)**으로 바꾼 최종 구성입니다.
Phase 3의 서버리스 파이프라인(DynamoDB·SQS·Lambda·SNS·S3·Rekognition·EventBridge)은 그대로 씁니다.

![아키텍처](architecture/golf-aws-architecture.png)

다이어그램: 상세판 `golf-aws-architecture.png`(위) / 간략판 `golf-aws-architecture-simple.png`(발표 첫 장용, 큰 덩어리만, 서비스 18종은 그대로). 둘 다 `docs/architecture/`에 SVG도 있음 (PPT에서 확대해도 선명). 다시 그리기: `python docs/architecture/draw_architecture.py`

## 0. 왜 이 구성인가 (발표 한 줄 요약)

| 평가 항목 | 이 구성에서 보여 줄 것 |
|---|---|
| 서비스 수 | 18종: CloudFront, S3, Elastic Beanstalk, EC2, ELB(ALB), Auto Scaling, VPC, RDS, DynamoDB, SQS, Lambda, SNS, EventBridge, Rekognition, Secrets Manager, Systems Manager Parameter Store, IAM, CloudWatch |
| 적절성 | 웹 서버는 상태를 갖지 않고(로그인 토큰 서명 키는 Parameter Store, 데이터는 RDS·Redis·DynamoDB), 그래서 몇 대로 늘려도 결과가 같음 |
| 완성도 | 롤링 배포(1대씩 교체, 무중단), 헬스 체크, CPU 기반 자동 확장, CloudWatch 대시보드·알람 |
| 연계도 | 예약 1건이 CloudFront → ALB → EC2 → DynamoDB → RDS → SQS → Lambda → RDS → SNS 순서로 흐름 |
| 시연 | 동시 예약 10건이 두 서버로 나뉘어도 1건만 성공 / 서버 1대를 종료해도 서비스가 이어지고 Auto Scaling이 복구 |

## 1. 학교 AWS(Learner Lab) 사용법

1. AWS Academy → 과목 → **Modules → Launch AWS Academy Learner Lab** → **Start Lab**. 왼쪽 위 원이 초록색이 되면 **AWS** 클릭.
2. 콘솔 오른쪽 위 리전이 **버지니아 북부(us-east-1)**인지 확인합니다. (Learner Lab은 us-east-1·us-west-2만 허용)
3. 세션은 약 4시간입니다. 끝나면 EC2는 자동으로 멈추지만 **RDS·ALB는 계속 과금**될 수 있으니 작업 후 반드시 `demo_down.sh`(10절)를 실행하세요. 남은 크레딧은 Learner Lab 화면 위쪽에 보입니다.
4. IAM 역할을 새로 만들 수 없습니다. 서비스 역할은 **LabRole**, EC2 인스턴스 프로파일은 **LabInstanceProfile**만 씁니다 (스크립트가 자동 지정).
5. RDS Multi-AZ는 지원되지 않으므로 RDS는 단일 AZ입니다. (DB 서브넷 그룹은 AZ 2개가 필수라 프라이빗 서브넷 B도 만듭니다.)
6. 명령은 모두 **CloudShell**(콘솔 위쪽 `>_` 아이콘)에서 실행합니다. Actions → Upload file로 `golf-booking.zip`을 올린 뒤:
   ```bash
   unzip -o golf-booking.zip && cd golf-booking
   ```

## 2. 네트워크 · DB (Phase 2에서 이미 만들었다면 건너뜀)

`docs/PHASE2_AWS_GUIDE.md`의 다음 절만 따라 하면 됩니다.

- **3-1 VPC**: `golf`, 10.0.0.0/16, AZ 2개, 퍼블릭 2 · 프라이빗 2, NAT 게이트웨이 없음, S3 게이트웨이 엔드포인트, 퍼블릭 서브넷 2개에 퍼블릭 IP 자동 할당
- **3-2 보안 그룹**: 이번 구성에서는 `golf-rds-sg`만 만들면 됩니다 (인바운드 규칙은 비워 두면 스크립트가 채움). ALB·앱 서버 보안 그룹은 Beanstalk와 `eb_setup.sh`가 만듭니다.
- **3-3 RDS MySQL**: `golf-db`, db.t3.micro, 단일 AZ, 퍼블릭 액세스 아니요, 초기 DB `golfdb`
- **3-4 Secrets Manager**: `golf/rds/mysql`
- **3-8 S3 웹 버킷**: `golf-web-<학번>` + `bash deploy/scripts/deploy_frontend.sh golf-web-<학번>`

> Phase 2의 `golf-api` EC2와 `golf-alb`·`golf-api-tg`가 이미 있다면: EC2는 3절의 golf-ops로 재사용하고(아래 3-2), ALB·대상 그룹은 6절에서 CloudFront 오리진을 바꾼 뒤 삭제하세요. 남겨 두면 ALB 요금이 이중으로 나갑니다.

## 3. golf-ops EC2 (NAT 인스턴스 + Redis)

VPC 안의 Lambda가 인터넷(SNS·Rekognition 등)에 나가는 출구이자, API 서버 여러 대가 함께 쓰는 Redis 캐시입니다. NAT 게이트웨이·ElastiCache 대신 t3.micro 1대로 비용을 줄입니다.

### 3-1. 새로 만들 때
1. EC2 → 인스턴스 시작: 이름 `golf-ops`, **Amazon Linux 2023**, **t3.micro**, 키 페어 vockey
2. 네트워크: VPC `golf-vpc`, **퍼블릭 서브넷 A**, 퍼블릭 IP 자동 할당 활성화, 보안 그룹 새로 만들기 `golf-ops-sg` (인바운드 없음)
3. 고급 세부 정보: IAM 인스턴스 프로파일 **LabInstanceProfile**, 사용자 데이터에 `deploy/ec2/setup_nat_redis.sh` 내용 전체 붙여 넣기 → 시작
4. 3분 뒤 EC2 Instance Connect로 접속해 확인하고, 마지막 줄의 **Redis 주소**(`redis://:비밀번호@10.0.x.x:6379/0`)를 복사합니다.
   ```bash
   sudo tail -20 /var/log/cloud-init-output.log
   ```

### 3-2. Phase 2의 golf-api EC2를 재사용할 때
```bash
# EC2 Instance Connect
sudo systemctl disable --now golf-api            # API는 이제 Beanstalk가 맡음
sudo bash /opt/golf-booking/deploy/ec2/setup_nat_redis.sh   # 이미 실행했다면 생략
```
이 경우 `golf-ops-sg` 자리에 기존 `golf-ec2-sg`를 쓰면 됩니다.

### 3-3. 라우팅 연결 (CloudShell, 1회)
```bash
bash deploy/aws/nat_instance_setup.sh <golf-ops 인스턴스 ID>
```
원본/대상 확인 끄기, 프라이빗 라우팅 `0.0.0.0/0 → golf-ops`, S3·DynamoDB 게이트웨이 엔드포인트, `golf-lambda-sg` 생성과 규칙 추가를 합니다.

## 4. 서버리스 리소스 + Lambda (Phase 3과 동일)

```bash
bash deploy/aws/phase3_resources.sh golf-scorecards-<학번> https://<CloudFront 도메인>
```
출력되는 큐 URL·주제 ARN을 메모합니다. 메일 구독은 없습니다. CloudFront를 아직 만들지 않았다면 두 번째 인자는 나중 값으로 다시 실행하면 됩니다.

Lambda 4종은 `docs/PHASE3_AWS_GUIDE.md` 4장 그대로 만듭니다 (빌드: `bash deploy/scripts/build_lambda.sh golf-deploy-<학번>`, VPC = 프라이빗 서브넷 2개 + `golf-lambda-sg`, 환경 변수의 `REDIS_URL`은 3-1에서 복사한 값). 마지막으로 SNS를 알림 Lambda에 연결합니다:
```bash
bash deploy/aws/sns_to_lambda.sh golf-notify-worker
```

## 5. Elastic Beanstalk 환경 만들기

```bash
cp deploy/eb/eb.env.example deploy/eb/eb.env
vi deploy/eb/eb.env          # CHANGE-ME, VPC·서브넷·보안 그룹 ID, 큐 URL, REDIS_URL 등
INIT_DB_RESET=true bash deploy/eb/eb_setup.sh     # 처음 1회: 환경 생성 + DB 초기화 (약 10~15분)
```

| eb.env 항목 | 어디서 확인 |
|---|---|
| `VPC_ID`, `PUBLIC_SUBNETS` | VPC → 서브넷: `golf-subnet-public1-us-east-1a`, `...public2-us-east-1b`의 ID를 쉼표로 |
| `RDS_SG_ID` / `OPS_SG_ID` | VPC → 보안 그룹: `golf-rds-sg` / `golf-ops-sg`(재사용 시 `golf-ec2-sg`) |
| `SQS_*`, `SNS_TOPIC_ARN`, `S3_BUCKET` | 4절 `phase3_resources.sh` 출력 |
| `REDIS_URL` | 3-1의 Redis 주소 |
| `CNAME_PREFIX` | 원하는 이름 (예: `yeonam-golf-<학번>`). 주소가 `<이름>.us-east-1.elasticbeanstalk.com`으로 고정되어 환경을 다시 만들어도 CloudFront 설정이 그대로 |
| `CORS_ORIGINS` | 6절의 CloudFront 주소 (화면과 API가 같은 주소라 비워도 동작, 직접 호출 대비) |

스크립트가 하는 일:
1. 앱 서버 보안 그룹 `golf-app-sg` 생성, RDS 3306 · Redis 6379를 이 그룹에만 허용
2. Parameter Store `/golf/auth-secret`(SecureString)에 로그인 서명 키 생성 → 서버 몇 대든 같은 키로 로그인 토큰 확인
3. 코드 번들(zip)을 S3에 올리고 애플리케이션 버전 등록
4. 환경 생성: Amazon Linux 2023 + Python 3.11, **ALB**, Auto Scaling **최소 2 · 최대 4**(AZ 2개에 분산), CPU 60% 넘으면 확장, 헬스 체크 `/api/health`, 서비스 역할 LabRole, 인스턴스 프로파일 LabInstanceProfile, 앱 로그 → CloudWatch Logs
5. 배포 중 **리더 인스턴스 1대에서만** `deploy/eb/initdb.sh`가 DB 테이블·더미 데이터·직원 계정을 만듭니다 (`INIT_DB_RESET=true`일 때만 전체 재생성)

완료되면 출력된 주소로 확인합니다. 두 번 이상 부르면 `served_by`가 서로 다른 AZ로 바뀝니다.
```bash
curl -s http://<CNAME>/api/health      # "db_connected": true, "served_by": {"label": "i-0abc... (us-east-1a)"}
```

**코드 수정 후 재배포**: 같은 명령 `bash deploy/eb/eb_setup.sh` (INIT_DB_RESET 없이) → 1대씩 교체하는 롤링 배포라 무중단입니다.

## 6. CloudFront 연결

- **새로 만들 때**: `docs/PHASE2_AWS_GUIDE.md` 3-9 절차에서 3번의 오리진 도메인만 ALB 대신 **`<CNAME_PREFIX>.us-east-1.elasticbeanstalk.com`**(HTTP only, 80)으로 입력합니다. 동작 `/api/*`, `/uploads/*`는 이 오리진, 캐시 정책 CachingDisabled, 원본 요청 정책 AllViewerExceptHostHeader.
- **이미 있을 때**: CloudFront → 배포 → 오리진 탭 → 기존 ALB 오리진 **편집** → 도메인을 Beanstalk 주소로 바꾸고 저장 (반영 3~5분). 그다음 Phase 2의 `golf-alb`·`golf-api-tg` 삭제.
- 확인: `https://<CF>/api/health` 를 새로 고칠 때마다 `served_by`가 두 서버를 오갑니다. 운영시스템 화면 탭 바 오른쪽의 "처리 서버"에도 표시됩니다.

## 7. CloudWatch 대시보드 · 알람

```bash
bash deploy/eb/eb_cloudwatch.sh golf-db <golf-alerts 주제 ARN>
```
Beanstalk가 만든 ALB·대상 그룹·Auto Scaling 그룹을 찾아 대시보드 `golf-booking`과 알람을 만들고, Auto Scaling 그룹 지표(서비스 중 인스턴스 수)를 켭니다.

## 8. 클라우드 검증 체크리스트

- [ ] Beanstalk 콘솔: 환경 상태 **Ok(녹색)**, 인스턴스 2대가 **서로 다른 AZ**
- [ ] `https://<CF>/api/health`: `db_connected: true`, adapters가 s3·dynamodb·redis·sqs·rekognition·sns·cloudwatch
- [ ] 여러 번 새로 고침 시 `served_by` 두 가지 (AZ a, b)
- [ ] `python tests/smoke_test.py https://<CF> --image docs/sample_scorecard.png` → 66개 통과
- [ ] `python load_test.py https://<CF>` → 성공 1건, 마지막 줄 "처리 서버 분포"에 서버 2대
- [ ] 운영시스템 `manager/1111` 로그인 후 여러 화면을 오가도 로그아웃되지 않음 (서버가 바뀌어도 토큰 유효)
- [ ] 운영시스템 시스템 탭 알림 기록: 예약 확정 문자가 **"전달됨 · notify_worker"** (SNS → Lambda 경로)
- [ ] CloudWatch 대시보드에 ALB 요청 수·대상 2개 healthy·Lambda 지표
- [ ] 6절 이후 Phase 2 ALB·대상 그룹 삭제됨 (`demo_down.sh` 마지막 점검에 경고가 없어야 함)

## 9. 시연: 장애 조치 (1분, 발표 가산점용)

1. 터미널: `python failover_watch.py https://<CF>` → 0.5초마다 응답한 서버(AZ)가 번갈아 표시됨
2. EC2 콘솔 → `golf-api-prod` 인스턴스 1대 선택 → **인스턴스 종료**
3. 화면: 몇 초 안에 응답이 남은 AZ 한 곳으로만 모임 (오류 0~1건). 운영시스템에서 예약·결제를 계속 진행해 보여 줌
4. 2~4분 뒤 Auto Scaling이 새 인스턴스를 띄우고 헬스 체크를 통과하면 **새 서버** 표시와 함께 다시 2대로 분산
5. Ctrl+C → 마지막 집계(서버별 응답 수, 실패 수)를 보여 주며 마무리

멘트: "서버는 상태를 갖지 않고, 데이터는 RDS·Redis·DynamoDB에, 로그인 서명 키는 Parameter Store에 있어서 어느 서버가 받아도 같은 결과입니다. 서버 한 대가 죽어도 ALB가 건강한 서버로만 보내고, Auto Scaling이 원래 대수로 되돌립니다."

> 실시간으로 4분을 기다리기 어렵다면 종료 직후 장면과 복구 장면만 미리 녹화해 두고 영상으로 보여 주세요.

## 10. 켜기 · 끄기 (크레딧 절약)

준비: `cp deploy/aws/demo.env.example deploy/aws/demo.env` 후 golf-ops 인스턴스 ID, CloudFront 배포 ID 입력.

| 시점 | 명령 | 하는 일 |
|---|---|---|
| 작업·리허설 시작 | `bash deploy/aws/demo_up.sh` | RDS·golf-ops 시작 → 앱 서버 2대로 복구 → 녹색 대기 → 일정·알람 켜기 → CloudFront 헬스 체크 4회 (처리 서버 표시) |
| 작업 끝 (당일 다시 씀) | `bash deploy/aws/demo_down.sh` | 일정·알람 끄기 → 앱 서버 0대 → golf-ops·RDS 중지 (ALB는 남음, 약 $0.02/h) |
| 며칠 이상 쉼 | `bash deploy/aws/demo_down.sh --terminate` | 위 + Beanstalk 환경 종료 (ALB까지 삭제). 다시 켤 때 `demo_up.sh --recreate` (약 10분 추가, 주소는 그대로) |
| 시연 전날 데이터 날짜 맞추기 | `INIT_DB_RESET=true bash deploy/eb/eb_setup.sh` | 오늘 기준 더미 데이터로 전체 재생성 |

**대략 비용 (켜 둔 동안)**: 앱 서버 t3.micro 2대 + golf-ops 1대 약 $0.031/h, ALB 약 $0.023/h, RDS db.t3.micro 약 $0.017/h, 퍼블릭 IPv4 약 $0.005/h × 5개 → **시간당 약 $0.10** (하루 8시간 약 $0.8). 서버리스 서비스는 시연 수준에서 거의 0원.

## 11. 문제 해결

| 증상 | 확인 |
|---|---|
| 환경 생성이 "Severe"/빨간색 | Beanstalk 콘솔 → 로그 → 마지막 100줄 요청. `eb-engine.log`에 initdb 오류가 있으면 RDS 보안 그룹(3306 ← golf-app-sg)과 `DB_SECRET_ID` 확인 |
| `/api/health`가 502 | 앱이 시작하지 못함: 로그의 `web.stdout.log`. Secrets Manager·Parameter Store 권한은 LabRole에 포함되어 있음 |
| 로그인 후 자꾸 로그아웃 | 환경 속성에 `AUTH_SECRET_PARAM=/golf/auth-secret`가 있는지, SSM 파라미터가 있는지 |
| 캐시 오류 로그 (redis) | golf-ops가 켜져 있는지, `golf-ops-sg` 인바운드 6379 ← golf-app-sg |
| 예약이 LOCKED에서 안 넘어감 | Lambda 쪽 문제: golf-ops(NAT) 켜짐, Lambda 로그 `Task timed out` 여부 (Phase 3 9절) |
| `create-environment`가 권한 오류 | 리전이 us-east-1인지, 서비스 역할이 LabRole인지. Learner Lab 세션이 만료됐다면 Start Lab 후 CloudShell 새로 열기 |
| 서버가 1대만 보임 | Auto Scaling 최소 2 확인, 퍼블릭 서브넷 2개가 서로 다른 AZ인지 |

## 12. 역할 분담

- **이미 준비됨**: 코드, 배포 스크립트, 다이어그램(PNG·SVG), 이 가이드, 시연 대본(`PHASE4_DEMO_PACKAGE.md`), 모의 AWS 검증 (서버 2대 13/13, 스모크 66/66)
- **직접 할 일**: Learner Lab에서 1~7절 실행 → 8절 체크 → 시연 영상 녹화(9절 포함) → 발표 자료에 다이어그램 삽입

## 부록: 로컬에서 서버 2대 검증 (개발자용)

```bash
# moto_server -p 5055, redis-server, MySQL/MariaDB 가 떠 있는 상태에서
python tests/multi_server_e2e.py --mysql-user admin --mysql-password '...'
```
initdb.sh(리더만 초기화) → 서버 A/B 기동 → A에서 받은 토큰으로 B 호출 → 프록시(ALB 흉내) 경유 스모크 66개 → 동시 예약 10건 분산 → B 종료 시 무중단 → B 재기동 후 재분산, 13개 항목을 확인합니다.
