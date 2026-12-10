# Phase 3: 핵심 기능별 AWS 서비스 연계 가이드

> **처음 배포한다면** [`AWS_SETUP_STEP_BY_STEP.md`](AWS_SETUP_STEP_BY_STEP.md) 하나만 위에서부터 따라 하세요. 이 문서는 세부 참고용입니다.

> **최종 구성 안내**: API 서버는 이제 Elastic Beanstalk(ALB + Auto Scaling 2~4대, AZ 2개)가 맡고, 이 문서의 "EC2"(NAT + Redis)는 API를 돌리지 않는 **golf-ops** EC2입니다. 전체 순서는 [`BEANSTALK_GUIDE.md`](BEANSTALK_GUIDE.md)를 먼저 보세요. 이 문서는 서버리스 리소스·Lambda·CloudWatch 세부 절차용입니다.

Phase 2 인프라(VPC, EC2+ALB, RDS, Secrets Manager, S3+CloudFront) 위에 4개 파이프라인을 붙입니다.
코드는 어댑터 구조라 **환경 변수만 바꾸면** 로컬 구현이 AWS 구현으로 교체되고, API(EC2)와 Lambda가 같은 `app/services.py`를 사용합니다.

> **비용 절감 구성 (기본값)**: NAT 게이트웨이와 ElastiCache를 만들지 않습니다. `golf-api` EC2 한 대가 API + **NAT 인스턴스** + **Redis**를 겸하고, S3·DynamoDB는 무료 게이트웨이 엔드포인트로 갑니다. 켜 둔 시간당 약 $0.13 → **약 $0.07**, 쉬는 날은 `demo_down.sh`로 **하루 약 $0.1**. (8·10절)

## 0. 전체 구조

```
                         ┌──────────── CloudFront ────────────┐
브라우저 ──HTTPS──▶       │  /*  → S3 웹 버킷                    │
   │                      │  /api/* → ALB → EC2 (FastAPI)       │
   │                      └─────────────────┬──────────────────┘
   │                                        │
   │  ① 티타임 조회 ───────────────────────▶ Redis (EC2 내, HIT) ──MISS──▶ RDS MySQL
   │
   │  ② 예약 요청 ─▶ EC2 ─▶ DynamoDB 조건부 쓰기(선점) ─▶ RDS LOCKED ─▶ SQS golf-booking-queue
   │                                                                     │ (실패 3회 → golf-booking-dlq)
   │                                                                     ▼
   │                                              Lambda booking_worker ─▶ RDS CONFIRMED ─▶ SNS ─▶ Lambda notify_worker (문자 전달 기록)
   │
   │  ③ 스코어카드 ─▶ S3 Presigned POST (scorecards/) ─▶ S3 이벤트 ─▶ Lambda score_ocr_worker
   │                                                       ─▶ Rekognition DetectText ─▶ RDS 점수 ─▶ SNS ─▶ notify_worker
   │
   │  ④ EventBridge Scheduler ─▶ Lambda batch_worker ─▶ 티타임 오픈 / 전날 리마인드(SNS) / 자동 노쇼
   │
   └─ CloudWatch: Lambda 로그·EMF 지표, SQS/ALB/RDS 지표 → 대시보드 golf-booking, 알람 → SNS golf-alerts → notify_worker (운영 알람 기록, 메일 없음)

네트워크 (NAT 게이트웨이 없음)
  프라이빗 서브넷: Lambda 4종, RDS
     ├─ S3·DynamoDB ──▶ 게이트웨이 엔드포인트 (무료, 인터넷 안 거침)
     ├─ RDS 3306 / Redis 6379(EC2 사설 IP) ──▶ VPC 내부
     └─ SNS·SQS·Rekognition·Secrets Manager ──▶ 0.0.0.0/0 → golf-api EC2(NAT 인스턴스) ──▶ 인터넷 게이트웨이
  퍼블릭 서브넷: ALB, golf-api EC2 (API + NAT + Redis)
```

| 파이프라인 | 코드 위치 | AWS 서비스 |
|---|---|---|
| ① 조회 캐시 | `app/adapters/cache.py`, `services.list_tee_times` | Redis (EC2 내, 시연 당일 ElastiCache로 교체 가능) |
| ② 동시성·비동기 확정 | `adapters/lock.py`, `adapters/message_queue.py`, `services.request_reservation`, `lambdas/booking_worker.py` | DynamoDB, SQS(+DLQ), Lambda, RDS, SNS |
| ③ OCR | `adapters/storage.py`(Presigned), `adapters/ocr.py`(파서), `lambdas/score_ocr_worker.py` | S3, Lambda, Rekognition, RDS, SNS |
| ④ 배치·관제 | `services.run_batch`, `lambdas/batch_worker.py`, `deploy/aws/cloudwatch_setup.sh` | EventBridge Scheduler, Lambda, CloudWatch |

Phase 3 누적 서비스: VPC, EC2, ALB, RDS, Secrets Manager, S3, CloudFront, **DynamoDB, SQS, Lambda, Rekognition, SNS, EventBridge, CloudWatch**, IAM(LabRole) = **15개** (시연 당일만 ElastiCache를 켜면 16개, 3-3 참고)

## 1. Learner Lab 제약과 대안

| 항목 | 권장 구성 | 막힐 때 대안 |
|---|---|---|
| Lambda → RDS·Redis | Lambda를 **프라이빗 서브넷**에 연결 (VPC 설정) | — |
| Lambda → SNS·Rekognition·Secrets Manager·SQS 호출 | **golf-api EC2를 NAT 인스턴스로 겸용** (추가 비용 0). S3·DynamoDB는 무료 게이트웨이 엔드포인트 | 라우팅·원본/대상 확인 변경이 막히면 시연 시간에만 NAT 게이트웨이(약 $0.045/h) 생성 후 즉시 삭제 |
| 캐시 | **EC2 안의 Redis** (비밀번호, 6379는 golf-lambda-sg에서만) | Redis 설치가 안 되면 `CACHE_BACKEND=local`. ElastiCache는 시연 당일 선택 (3-3) |
| EventBridge Scheduler | 실행 역할에 **LabRole** 선택 | 역할 오류가 나면 **EventBridge 규칙(일정)** 사용: 역할 없이 Lambda 리소스 정책으로 호출 (아래 4-4) |
| IAM | 모든 Lambda 실행 역할 = **LabRole** (기존 역할 사용) | 새 역할 생성 불가 |
| Lambda 동시성 | SQS 트리거 "최대 동시성" 2~5 | 예약 동시성 설정은 계정 한도 오류가 날 수 있어 사용하지 않음 |
| Rekognition | us-east-1, **영문·숫자**만 인식, 이미지당 최대 100단어 | 시연용 카드 `docs/sample_scorecard.png` (약 70단어) 사용 |
| SNS 문자(SMS) | 새 계정은 SMS 샌드박스(인증한 번호에만 발송), Learner Lab에서는 제한될 수 있음 | 메일·SMS 구독 없이 **SNS → Lambda notify_worker** 구독으로 전달을 기록. 실제 문자는 대행사 API를 notify_worker에 연결하면 됨 |

## 2. 사전 준비: NAT 인스턴스 + Redis (NAT 게이트웨이 없음)

**왜 이 구성인가**: VPC 안의 Lambda는 RDS·Redis에 닿아야 하지만, SNS·Rekognition 등 AWS API는 인터넷 경로가 필요합니다. NAT 게이트웨이(하루 약 $1.1 + 데이터)나 인터페이스 엔드포인트 4종(하루 약 $1.9) 대신 이미 퍼블릭 서브넷에 있는 EC2가 주소 변환을 맡습니다.

1. **EC2에서** (Instance Connect, 1회). 먼저 새 코드를 EC2에 받습니다 (CloudShell `bash deploy/scripts/deploy_backend.sh golf-deploy-<학번>`):
   ```bash
   sudo bash /opt/golf-booking/deploy/ec2/redeploy.sh        # 새 번들 받기 (setup_nat_redis.sh 포함)
   sudo bash /opt/golf-booking/deploy/ec2/setup_nat_redis.sh
   ```
   IP 포워딩 + MASQUERADE(iptables 저장), Redis 설치(비밀번호 자동 생성, 메모리 64MB, 디스크 저장 끔), `/etc/golf-api.env`에 `CACHE_BACKEND=redis`·`REDIS_URL` 반영. 마지막에 **Lambda용 `REDIS_URL`**(사설 IP)을 출력하니 복사해 두세요.
2. **CloudShell에서** (1회, 여러 번 실행해도 안전):
   ```bash
   bash deploy/aws/nat_instance_setup.sh <golf-api 인스턴스 ID>
   ```
   EC2 원본/대상 확인 끄기 → 프라이빗 라우팅 테이블 `0.0.0.0/0 → EC2 네트워크 인터페이스` → S3·DynamoDB 게이트웨이 엔드포인트 연결 → `golf-lambda-sg` 생성과 보안 그룹 규칙 추가 → 남은 NAT 게이트웨이·ElastiCache 경고.

   콘솔로 할 경우: EC2 → 인스턴스 → 작업 → 네트워킹 → **원본/대상 확인 변경 → 중지** / VPC → 라우팅 테이블(프라이빗 2개) → 라우팅 편집 → `0.0.0.0/0` 대상 **인스턴스 → golf-api** / VPC → 엔드포인트 → `com.amazonaws.us-east-1.dynamodb`(Gateway) → 프라이빗 라우팅 테이블 선택.
3. **보안 그룹** (스크립트가 만드는 결과)

| 보안 그룹 | 인바운드 | 아웃바운드 |
|---|---|---|
| `golf-lambda-sg` (신규) | 없음 | 전체 허용 (EC2 경유 AWS API, RDS 3306, Redis 6379) |
| `golf-ec2-sg` (수정) | 8000 ← `golf-alb-sg` (Phase 2), **443·6379 ← `golf-lambda-sg`** | Phase 2 그대로 (443 → 0.0.0.0/0이 NAT 출구 역할) |
| `golf-rds-sg` (수정) | 3306 ← `golf-ec2-sg`, **`golf-lambda-sg`** | 기본 |

**보안상 절충과 판단**

| 항목 | 내용 |
|---|---|
| RDS 노출 | 그대로 **프라이빗**. (대안이던 "Lambda를 VPC 밖에 두기"는 Lambda IP가 고정되지 않아 RDS를 퍼블릭으로 열고 3306을 인터넷에 허용해야 하므로 채택하지 않음) |
| NAT 인스턴스 | EC2가 꺼지면 Lambda의 SNS·Rekognition 호출이 실패. API도 같은 EC2라 어차피 서비스 중단 상태이므로 시연 범위에서는 영향 없음. 포워딩은 `golf-lambda-sg`의 443만 허용 |
| Redis | 퍼블릭에 열지 않음(6379 ← `golf-lambda-sg`만), 비밀번호 필수, VPC 내부 평문 통신. 캐시 데이터는 공개 정보(티타임 목록)뿐 |
| 단일 장애점 | EC2 1대에 API·NAT·Redis 집중. 운영 확장 시 NAT 게이트웨이·ElastiCache로 **환경 변수와 라우팅만 교체** (코드 변경 없음) |

## 3. 리소스 생성

### 3-1. 한 번에 만들기 (CloudShell, 권장)
```bash
cd ~/golf-booking
bash deploy/aws/phase3_resources.sh golf-scorecards-<학번> https://<CloudFront 도메인>
```
DynamoDB 테이블(TTL), SQS DLQ + 메인 큐(재드라이브 3회, 가시성 20초), SNS 주제 2개(golf-notifications, golf-alerts, 구독은 4-5에서 Lambda로), 스코어카드 S3 버킷 + CORS를 만들고 환경 변수 값을 출력합니다. 메일 구독은 없으므로 확인할 메일도 없습니다.

### 3-2. 콘솔로 만들 경우
- **DynamoDB** → 테이블 생성: `golf-teetime-locks`, 파티션 키 `lock_key`(문자열), 용량 **온디맨드** → 생성 후 추가 설정 → TTL 켜기, 속성 `expires_at`
- **SQS** → 대기열 생성(표준) `golf-booking-dlq` (보존 14일) → `golf-booking-queue`: 표시 제한 시간 **20초**, 수신 대기 10초, 배달 못한 편지 대기열 활성화 → `golf-booking-dlq`, 최대 수신 수 **3**
- **SNS** → 주제(표준) `golf-notifications`, `golf-alerts` (구독은 4-5에서 Lambda notify_worker로, 메일 구독 없음)
- **S3** → 버킷 `golf-scorecards-<학번>` (퍼블릭 차단 유지) → 권한 → CORS: `deploy/aws/s3-scorecards-cors.json` (AllowedOrigins를 CloudFront 도메인으로)

### 3-3. 캐시: EC2 안의 Redis (기본) / ElastiCache (시연 당일 선택)
- **기본**: 2절의 `setup_nat_redis.sh`로 끝납니다. 확인: EC2에서 `redis6-cli -a "$(sudo cat /etc/golf-redis.pass)" --no-auth-warning keys 'tt:*'`
- **시연 당일 ElastiCache (선택, 서비스 수 +1, 약 $0.017/h)**: 발표 1~2시간 전에만 만들고 끝나면 삭제
  1. ElastiCache → 서브넷 그룹 `golf-cache-subnet`(프라이빗 2개) → Redis OSS **자체 캐시 설계 → 클러스터 캐시**, 클러스터 모드 끔, `golf-cache`, **cache.t3.micro**, 복제본 0, 다중 AZ 끔, 전송 중 암호화 끔, 백업 끔
  2. 보안 그룹 `golf-cache-sg`: 6379 ← `golf-ec2-sg`, `golf-lambda-sg`
  3. `/etc/golf-api.env`와 Lambda 4종의 `REDIS_URL=redis://<기본 엔드포인트>:6379/0` → `sudo systemctl restart golf-api`
  4. 대시보드에 지표 추가: `cloudwatch_setup.sh ... golf-cache-001` (5번째 인자)
  5. 발표 후: `REDIS_URL`을 EC2 Redis 값으로 되돌리고 클러스터 삭제

### 3-4. EC2(API) 설정 갱신
```bash
# CloudShell: 새 코드 업로드
bash deploy/scripts/deploy_backend.sh golf-deploy-<학번>
# EC2 Instance Connect
sudo vi /etc/golf-api.env          # deploy/ec2/golf-api.phase3.env.example 값 추가
sudo bash /opt/golf-booking/deploy/ec2/redeploy.sh
curl -s localhost:8000/api/health   # adapters: s3 / dynamodb / redis / sqs / rekognition / sns / cloudwatch
# (setup_nat_redis.sh를 이미 실행했다면 CACHE_BACKEND·REDIS_URL은 들어가 있습니다)
```
프론트엔드도 다시 올립니다: `bash deploy/scripts/deploy_frontend.sh golf-web-<학번> <배포ID>`

> **DB 구조 변경 (4코스·정산 버전)**: 코스 4개, 팀원·전표·결제·캐디·일마감 테이블이 추가되어 이전 RDS 데이터와 호환되지 않습니다. 앱이 "DB 구조가 이전 버전입니다" 로그와 함께 시작하지 않으면 EC2에서 한 번 초기화하세요 (더미 데이터 재생성):
> ```bash
> sudo bash -c 'set -a; source /etc/golf-api.env; set +a; cd /opt/golf-booking && .venv/bin/python init_db.py --reset'
> sudo systemctl restart golf-api
> ```
> Lambda도 새 zip으로 바꿔야 합니다 (4-0 빌드 → 함수 3개 코드 업로드). 운영시스템은 `https://<CF>/`, 고객 예약은 `https://<CF>/booking.html` 입니다.

## 4. Lambda 4종 생성과 트리거 연결

### 4-0. 패키지 빌드 (CloudShell)
```bash
bash deploy/scripts/build_lambda.sh golf-deploy-<학번>
# → s3://golf-deploy-<학번>/lambda/golf-lambda.zip (약 9MB, 4개 함수 공용)
```

### 4-1. 공통 생성 절차 (Lambda → 함수 생성 → 새로 작성)
- 런타임 **Python 3.11**, 아키텍처 **x86_64**
- 실행 역할: **기존 역할 사용 → LabRole**
- 생성 후 코드 → 업로드 → **Amazon S3 위치**: `https://golf-deploy-<학번>.s3.amazonaws.com/lambda/golf-lambda.zip`
- 런타임 설정 → 핸들러 수정 (아래 표)
- 구성 → **VPC**: `golf-vpc`, **프라이빗 서브넷 2개**, 보안 그룹 `golf-lambda-sg` (인터넷은 2절의 EC2 NAT 경유)
- 구성 → **환경 변수**: `deploy/aws/lambda-env.example.json`의 값 (함수 3개 동일, `REDIS_URL`은 `setup_nat_redis.sh`가 출력한 사설 IP 주소)
- 구성 → 모니터링 → CloudWatch Logs 보존 기간 1주 (로그 그룹에서 설정)

| 함수 이름 | 핸들러 | 메모리 | 제한 시간 | 트리거 |
|---|---|---|---|---|
| `golf-booking-worker` | `lambdas.booking_worker.handler` | 256MB | **15초** | SQS `golf-booking-queue` |
| `golf-score-ocr-worker` | `lambdas.score_ocr_worker.handler` | 512MB | 60초 | S3 `golf-scorecards-<학번>` |
| `golf-batch-worker` | `lambdas.batch_worker.handler` | 256MB | 120초 | EventBridge Scheduler |
| `golf-notify-worker` | `lambdas.notify_worker.handler` | 128MB | 15초 | SNS `golf-notifications`, `golf-alerts` |

### 4-2. booking_worker ← SQS
1. 함수 → 트리거 추가 → **SQS** → `golf-booking-queue`
2. 배치 크기 10, 배치 창 0, **배치 항목 실패 보고(ReportBatchItemFailures) 체크**, 최대 동시성 2~5
3. 큐의 표시 제한 시간(20초)이 함수 제한 시간(15초)보다 커야 트리거가 만들어집니다.
4. 테스트: 함수 → 테스트 → `docs/events/sqs_booking_requested.json` (reservation_id를 실제 LOCKED 예약 번호로)

### 4-3. score_ocr_worker ← S3
1. 함수 → 트리거 추가 → **S3** → 버킷 `golf-scorecards-<학번>`
2. 이벤트 유형 **모든 객체 생성 이벤트**, 접두사 **`scorecards/`**
3. 재귀 호출 경고 확인 체크 (함수는 같은 버킷에 쓰지 않음)
4. 테스트: `aws s3 cp docs/sample_scorecard.png s3://golf-scorecards-<학번>/scorecards/demo-$(date +%s).png` → 함수 로그에 `"status": "PARSED", "total_score": 81`

### 4-4. batch_worker ← EventBridge Scheduler
EventBridge → 일정 → 일정 생성 (4개). 시간대 **Asia/Seoul**, 유연한 시간 창 끔, 대상 **AWS Lambda Invoke** → `golf-batch-worker`, 페이로드는 아래 JSON, 권한 → **기존 역할 사용: LabRole**

| 일정 이름 | 일정 | 페이로드 |
|---|---|---|
| `golf-open-tee-times` | cron `10 0 * * ? *` (매일 00:10) | `{"task":"open_tee_times","days_ahead":14}` |
| `golf-remind-tomorrow` | cron `0 18 * * ? *` (매일 18:00) | `{"task":"remind_tomorrow"}` |
| `golf-auto-no-show` | rate `30 minutes` | `{"task":"auto_no_show"}` |
| `golf-release-holds` (선택) | rate `5 minutes` | `{"task":"release_holds"}` |

**역할 오류가 나는 경우 대안 (EventBridge 규칙)**: EventBridge → 규칙 → 규칙 생성 → 유형 "일정" → (UTC 기준) `cron(10 15 * * ? *)`=KST 00:10, `cron(0 9 * * ? *)`=KST 18:00, `rate(30 minutes)` → 대상 Lambda `golf-batch-worker` → 추가 설정 "상수(JSON 텍스트)"에 위 페이로드. 규칙은 Lambda 리소스 정책이 자동 추가되어 역할이 필요 없습니다.

**시연용 단축 테스트**: 함수 → 테스트 → `{"task":"all"}` 또는 일정을 `rate(1 minute)`로 잠시 바꾼 뒤 로그 확인 → 원복.

### 4-5. notify_worker ← SNS (메일 대신)
고객 알림(문자 형식)과 CloudWatch 알람을 메일 없이 처리합니다. API·워커가 RDS에 알림 기록을 남기고 SNS에 발행하면, 이 함수가 받아 기록을 **"전달됨"**으로 바꿉니다. 알람은 새 기록으로 추가합니다.
```bash
bash deploy/aws/sns_to_lambda.sh golf-notify-worker     # 두 주제 구독 + 호출 권한 (여러 번 실행해도 안전)
```
콘솔로 할 경우: 함수 → 트리거 추가 → **SNS** → `golf-notifications` / 한 번 더 → `golf-alerts`.
테스트: 함수 → 테스트 → `docs/events/sns_cloudwatch_alarm.json` → 운영시스템 시스템 탭 알림 기록에 `golf-dlq-not-empty` 운영 알람이 생김.

## 5. CloudWatch 대시보드와 알람

```bash
bash deploy/aws/cloudwatch_setup.sh app/golf-alb/<ID> targetgroup/golf-api-tg/<ID> golf-db <golf-alerts ARN>
```
(시연 당일 ElastiCache를 만든 경우에만 마지막에 `golf-cache-001` 추가)
(ALB·대상 그룹 차원값은 각 ARN의 `app/...`, `targetgroup/...` 부분)

**대시보드 `golf-booking` 위젯**: 예약 처리량(요청/확정/충돌/실패), SQS 대기·DLQ·가장 오래된 메시지, 확정 지연 p95, Lambda 호출·오류·실행시간, 캐시 HIT/MISS·히트율, OCR 성공/실패, ALB 요청·5xx·응답시간, RDS CPU·연결·DynamoDB 조건 실패(ElastiCache 사용 시 HIT 추가), 워커 최근 로그(Logs Insights)

| 알람 | 지표 | 기준 | 의미 / 조치 |
|---|---|---|---|
| golf-dlq-not-empty | SQS DLQ 표시 메시지 | ≥ 1 (1분) | 확정 실패 예약 발생 → 로그 확인 후 재처리(DLQ 재드라이브) |
| golf-queue-backlog | 가장 오래된 메시지 나이 | > 120초 (2회) | 워커 지연·동시성 부족 → 최대 동시성 상향 |
| golf-booking-worker-errors | Lambda Errors | ≥ 3 / 5분 | DB 연결, 권한 문제 |
| golf-ocr-worker-errors | Lambda Errors | ≥ 1 / 5분 | Rekognition 권한·이미지 형식 |
| golf-batch-worker-errors | Lambda Errors | ≥ 1 / 5분 | 배치 실패 → 수동 실행 |
| golf-alb-5xx | 대상 5xx | ≥ 5 / 5분 | API 오류 |
| golf-alb-unhealthy-target | UnHealthyHostCount | ≥ 1 (2분) | EC2/DB 장애 (`/api/health` 503) |
| golf-api-latency-high | TargetResponseTime 평균 | > 1초 (2회) | 캐시 미동작·DB 부하 |
| golf-rds-cpu-high | RDS CPU | > 80% (15분) | 인스턴스 상향 검토 |

사용자 지표(`GolfBooking` 네임스페이스): API는 PutMetricData(백그라운드 묶음 전송), Lambda는 EMF(로그 → 지표 자동 변환, 별도 권한 불필요).
`BookingRequested, BookingConfirmed, BookingConfirmLatency, LockConflict, BookingFailed, TeeTimeCacheHit, TeeTimeCacheMiss, HoldExpired, OcrParsed, OcrFailed, OcrTotalScore, NotificationSent, BatchTeeTimesOpened, BatchRemindersSent, BatchAutoNoShow`

## 6. 파이프라인별 독립 테스트

| # | 방법 | 기대 결과 |
|---|---|---|
| ① 캐시 | `curl -si https://<CF>/api/tee-times?play_date=<내일> \| grep -i x-cache` 두 번 | 1회 MISS → 2회 HIT, 응답 시간 감소. EC2에서 `redis6-cli -a "$(sudo cat /etc/golf-redis.pass)" --no-auth-warning keys 'tt:*'` |
| ① 무효화 | 예약 후 같은 날짜 재조회 | 버전 키 증가로 MISS → 최신 상태 |
| ② 동시성 | `python load_test.py https://<CF>` | 1건 202, 나머지 409 `LOCK_CONFLICT`. DynamoDB 지표 ConditionalCheckFailedRequests 증가 |
| ② 비동기 확정 | 위 결과의 추적 출력 | 1~3초 안에 LOCKED → CONFIRMED, 알림 기록에 확정 문자 "전달됨", `golf-booking-worker` 로그 `"outcome": "ok"` |
| ② DLQ | `python load_test.py https://<CF> --dlq` | 약 1분 뒤 DLQ 1건, 알람 golf-dlq-not-empty → SNS → notify_worker → 알림 기록에 운영 알람. 예약은 5분 뒤 HOLD_EXPIRED로 자동 반환 |
| ③ OCR | 웹에서 시연용 카드 업로드 또는 `aws s3 cp` | 수 초 내 PARSED 81타, 관리자 알림 로그 `scorecard.parsed` (sns, golf-score-ocr-worker) |
| ④ 배치 | Lambda 테스트 `{"task":"all"}` 또는 관리자 화면 [전체 실행] | 오픈 팀 수·리마인드 건수·자동 노쇼 건수 출력, 로그 그룹에 기록 |
| 통합 | `python tests/smoke_test.py https://<CF> --image docs/sample_scorecard.png` | 66개 통과 |

## 7. 로컬 검증 결과 (개발 중 확인)

- 로컬 모드(SQLite, 메모리 잠금·큐·캐시): `tests/smoke_test.py` 27개 통과, `load_test.py` 10건 중 1건 성공
- 모의 AWS 모드(`tests/aws_local_e2e.py`): moto(Secrets Manager·DynamoDB·SQS·S3·SNS·CloudWatch) + Redis + MariaDB에서 실제 Lambda 핸들러를 호출해 27개 통과, 장애 주입 메시지가 3회 재시도 후 DLQ로 이동, SNS 발송 42건 기록. Rekognition은 시연용 카드와 같은 내용의 응답으로 대체해 파서를 검증(81타, 18홀)
- Lambda 패키지: Python 3.11에서 zip만으로 import·핸들러 실행 확인 (FastAPI/pydantic 미포함)
- 실제 AWS 계정에서는 아직 실행하지 않았습니다. Rekognition 실제 인식률은 카드 사진 품질에 따라 다릅니다.

## 8. 비용 (us-east-1)

| 상태 | 구성 | 시간당 | 하루 |
|---|---|---|---|
| 켜 둠 (기본) | EC2 t3.micro $0.0104 + RDS db.t3.micro $0.017 + ALB $0.0225 + 퍼블릭 IPv4 3개 $0.015 | **약 $0.07** | 약 $1.6 |
| 켜 둠 (이전 구성) | 위 + NAT 게이트웨이 $0.045 + ElastiCache $0.017 | 약 $0.13 | 약 $3.1 |
| `demo_down.sh` | EC2·RDS 중지, ALB 유지 | 약 $0.03 | 약 $0.9 |
| `demo_down.sh --alb` | EC2·RDS 중지, ALB 삭제 | 저장 비용만 | **약 $0.1** |

Lambda·SQS·SNS·DynamoDB 온디맨드·S3·CloudFront·Rekognition(이미지당 약 $0.001)은 시연 규모에서 거의 0. CloudWatch 알람 9개는 한 달 약 $0.9.
예) 준비 3일(하루 4시간씩 켜기) + 발표 당일 3시간 + 나머지 2주 꺼 두기 ≈ $1 + $0.2 + $1.4 ≈ **$3 내외**.

## 10. 켜기·끄기 순서 (CloudShell)

최종 구성(Elastic Beanstalk)에 맞춰 바뀌었습니다. **`docs/BEANSTALK_GUIDE.md` 10절**을 따르세요.

| 시점 | 명령 |
|---|---|
| 작업·리허설 시작 | `bash deploy/aws/demo_up.sh` (Beanstalk 환경을 지웠다면 `--recreate`) |
| 작업 끝 (당일 다시 씀) | `bash deploy/aws/demo_down.sh` (앱 서버 0대, golf-ops·RDS 중지) |
| 며칠 이상 쉼 | `bash deploy/aws/demo_down.sh --terminate` (Beanstalk 환경 종료, ALB 삭제) |

- **Learner Lab 세션 종료**: EC2는 자동으로 멈추지만 RDS·ALB는 계속 과금될 수 있으니 세션을 끝내기 전에 `demo_down.sh`를 실행하세요.
- **RDS 7일 자동 시작**: 중지한 RDS는 7일 뒤 AWS가 자동으로 켭니다. 일주일 이상 쉬면 중간에 `demo_down.sh`를 한 번 더 실행하세요.
- **최종 정리 (학기 끝)**: Beanstalk 환경 종료·애플리케이션 삭제 → Lambda 4종 → EventBridge 일정 → SQS 2개 → SNS 주제 2개 → DynamoDB 테이블 → CloudFront 배포 사용 중지 후 삭제 → golf-ops EC2 종료 → RDS 삭제(최종 스냅샷 없음) → Secrets Manager 시크릿 · Parameter Store `/golf/auth-secret` → S3 버킷(웹·스코어카드·배포·Beanstalk가 만든 `elasticbeanstalk-us-east-1-...`) 비우고 삭제 → CloudWatch 대시보드·알람·로그 그룹 → VPC 삭제(엔드포인트 포함).

## 9. 문제 해결

| 증상 | 확인 |
|---|---|
| 예약이 LOCKED에서 멈춤 | booking_worker 로그, SQS 트리거 활성 상태, Lambda가 EC2(NAT) 경유로 Secrets Manager에 닿는지 (타임아웃이면 아래 NAT 행) |
| Lambda가 AWS API 호출에서 타임아웃 | golf-api EC2 실행 중인지, 원본/대상 확인 **중지**인지, 프라이빗 라우팅 `0.0.0.0/0 → golf-api`가 blackhole이 아닌지, ec2-sg 443 ← lambda-sg, EC2에서 `sudo iptables -t nat -S`에 MASQUERADE와 `sysctl net.ipv4.ip_forward`=1 |
| Lambda `Task timed out` (콜드 스타트) | Secrets Manager·RDS 연결 실패 → lambda-sg 아웃바운드, rds-sg 인바운드 3306 ← lambda-sg |
| `AccessDenied` (Rekognition/SNS 등) | 실행 역할이 LabRole인지 |
| 업로드 시 브라우저 CORS 오류 | 스코어카드 버킷 CORS의 AllowedOrigins = CloudFront 도메인 |
| 업로드 후 PROCESSING에서 멈춤 | S3 트리거 접두사 `scorecards/`, score_ocr_worker 로그 |
| OCR FAILED / PARTIAL | 영문 카드인지, 100단어 이하인지, 결과 JSON의 `lines`로 인식 텍스트 확인 |
| X-Cache가 항상 MISS | `CACHE_BACKEND=redis`, `REDIS_URL`의 비밀번호, `systemctl status redis6`. Lambda 쪽 무효화가 안 되면 ec2-sg 6379 ← lambda-sg |
| demo_up 후 CloudFront 502 | ALB를 재생성했다면 배포 상태가 "배포됨"이 될 때까지 3~5분 대기, 대상 그룹 healthy 확인 |
| SQS 트리거 생성 오류 | 큐 표시 제한 시간 ≥ 함수 제한 시간 |
| Scheduler 생성 시 역할 오류 | 4-4의 EventBridge 규칙 대안 사용 |
