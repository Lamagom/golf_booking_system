# 배포 기록 (AWS Academy Learner Lab, 2026-12-10)

- 방식: AWS CloudShell에서 `python3 deploy/aws/mini_deploy.py` 한 번 (약 17분, 07:15~07:32)
- 구성: **최소 비용 구성** (서버 1대, 로드밸런서·2AZ·NAT 게이트웨이 없음), 켜 둔 동안 **시간당 약 $0.05**
- 주소: http://yeonam-golf-242269.us-east-1.elasticbeanstalk.com
  - 운영시스템 `/` (`front`/`2222`, `manager`/`1111`), 클라우드 흐름 `/cloud.html`, 고객 예약 `/booking.html`, 태블릿 POS `/pos.html` (`pos`/`3333`)
- 리전: 미국 동부(버지니아 북부) us-east-1, 계정 <ACCOUNT_ID>

## 1. 검증 결과 (실제 AWS, CloudShell에서 실행)

| 검사 | 결과 |
|---|---|
| `tests/smoke_test.py` (예약·위약금·체크인·정산·POS·되돌리기·마감·권한·알림·스코어카드 OCR) | **58/58 통과** |
| `load_test.py` (10명 동시 예약) | 성공 1건 / 거절 9건, 중복 0건, **LOCKED → CONFIRMED 0.5초**, DLQ 0건 |
| 클라우드 흐름 기록 (`/api/admin/cloud-events`) | EC2 → Redis·DynamoDB·RDS·SQS·S3, Lambda booking_worker → RDS·DynamoDB·SNS, Lambda notify_worker, Lambda score_ocr_worker → S3·Rekognition·RDS·SNS 모두 기록됨 |

Lambda가 SNS·Rekognition을 부른 기록이 있으므로 golf-ops NAT 인스턴스 경로도 정상입니다.

## 2. 만든 리소스와 이유, 콘솔에서 보는 곳

| 서비스 | 리소스 | 왜 | 콘솔에서 보는 곳 |
|---|---|---|---|
| VPC | 기본 VPC + 프라이빗 서브넷 2개(`golf-priv-a/b`, 172.31.128.0/24·129.0/24) + 라우팅 테이블 `golf-private-rt` | RDS·Lambda를 인터넷에서 격리 | VPC → 서브넷 / 라우팅 테이블 |
| VPC | 게이트웨이 엔드포인트 S3·DynamoDB (무료) | 프라이빗 Lambda → S3·DynamoDB 직통 (NAT 안 거침) | VPC → 엔드포인트 |
| EC2 (보안 그룹) | `golf-app-sg`(80 공개), `golf-ops-sg`(443·6379 ← Lambda, 6379 ← 앱), `golf-rds-sg`(3306 ← 앱·Lambda), `golf-lambda-sg` | 필요한 연결만 허용 | EC2 → 보안 그룹 |
| Elastic Beanstalk | 앱 `golf-booking`, 환경 `golf-api-prod` (단일 인스턴스 t3.micro, AL2023 Python 3.11) | API + 화면 제공, 배포·로그·상태를 한 번에 | Elastic Beanstalk → 환경 → 상태 / 로그 |
| EC2 | `golf-ops` t3.micro (NAT 인스턴스 + Redis) | NAT 게이트웨이($0.045/h)·ElastiCache 대신 한 대로 | EC2 → 인스턴스 |
| RDS | `golf-db` MySQL db.t3.micro, 20GB, 단일 AZ, 백업 없음, 비공개 | 예약·정산 원장 (Lambda도 같은 DB 사용) | RDS → 데이터베이스 → golf-db → 모니터링 |
| Secrets Manager | `golf/rds/mysql` | DB 접속 정보를 코드 밖에 보관 | Secrets Manager |
| Systems Manager | Parameter Store `/golf/auth-secret` | 직원 로그인 서명 키 | Systems Manager → 파라미터 스토어 |
| DynamoDB | `golf-teetime-locks` (온디맨드, TTL `expires_at`) | 티타임 선점 잠금 | DynamoDB → 테이블 → 항목 탐색 |
| SQS | `golf-booking-queue` (가시성 20초, 3회 실패 → DLQ), `golf-booking-dlq` | 확정 요청 버퍼, 실패 격리 | SQS → 대기열 |
| SNS | `golf-notifications`, `golf-alerts` → Lambda notify_worker 구독 | 고객 문자·운영 알람 발행 | SNS → 주제 → 구독 |
| S3 | `golf-scorecards-<ACCOUNT_ID>` (CORS: 서비스 주소만, 이벤트 → OCR Lambda), `golf-deploy-<ACCOUNT_ID>` (코드 번들) | 스코어카드 직접 업로드, 배포 파일 | S3 → 버킷 |
| Lambda | `golf-booking-worker`(SQS), `golf-score-ocr-worker`(S3), `golf-batch-worker`(EventBridge), `golf-notify-worker`(SNS) - Python 3.11, LabRole, 프라이빗 서브넷 | 이벤트가 올 때만 실행 | Lambda → 함수 → 모니터링 → CloudWatch 로그 |
| Rekognition | (리소스 없음, API 호출) | 스코어카드 글자 인식 | Lambda score_ocr_worker 로그 |
| EventBridge Scheduler | `golf-open-tee-times`(매일 00:10), `golf-remind-tomorrow`(18:00), `golf-auto-no-show`(30분마다), 서울 시간 | 정기 배치 | EventBridge → Scheduler → 일정 |
| CloudWatch | 대시보드 `golf-booking`, 경보 `golf-dlq-not-empty`·`golf-booking-worker-errors` → SNS golf-alerts, EB 로그(3일 보관) | 관제, 이상 알림 | CloudWatch → 대시보드 / 경보 / Live Tail |
| IAM | 새로 만들지 않음. LabRole, LabInstanceProfile 사용 | Learner Lab 제약 | - |

비밀번호(RDS, Redis)는 CloudShell 홈의 `~/.golf-mini-state.json`(권한 600)과 Secrets Manager에만 있고, 프로젝트 파일에는 없습니다.

## 3. 시간당 비용 (켜 둔 동안)

| 항목 | 시간당 |
|---|---|
| EB 인스턴스 t3.micro + 퍼블릭 IP | 약 $0.015 |
| golf-ops t3.micro + 퍼블릭 IP | 약 $0.015 |
| RDS db.t3.micro + 20GB | 약 $0.020 |
| Lambda·SQS·SNS·DynamoDB·S3·Rekognition·EventBridge·CloudWatch | 시연 규모에서 거의 0 (Secrets Manager 월 $0.40 일할) |
| **합계** | **약 $0.05 (하루 켜 두면 약 $1.2)** |

## 4. 다시 배포·끄기·삭제 (CloudShell, `~/golf-booking` 폴더)

| 할 일 | 명령 |
|---|---|
| 코드만 다시 올리기 (새 zip 업로드·압축 해제 후) | `python3 deploy/aws/mini_deploy.py --code` |
| 데모 데이터 날짜를 오늘 기준으로 다시 만들기 | `INIT_DB_RESET=true python3 deploy/aws/mini_deploy.py` 후, 다음 배포는 그냥 실행 |
| 지울 목록 미리 보기 | `python3 deploy/aws/mini_teardown.py` |
| **전부 삭제** (약 10~15분) | `python3 deploy/aws/mini_teardown.py --yes` |
| 삭제 후 다시 만들기 | `python3 deploy/aws/mini_deploy.py` (약 17분) |

Learner Lab 세션이 끝나면 EC2는 멈추지만 RDS는 남아 과금될 수 있습니다. 오늘 확인이 끝나면 삭제하고, 17일 리허설 때 다시 만드는 계획입니다.

## 5. 배포 중 있었던 일

| 시각 | 문제 | 조치 |
|---|---|---|
| 07:23 | EB 환경 생성 실패: `.ebextensions`의 헬스 기반 롤링 업데이트는 단일 인스턴스에서 불가 | CloudShell에서 해당 블록 삭제 후 재실행 → 성공. `mini_deploy.py`가 번들을 만들 때 로드밸런서 전용 설정을 자동으로 빼도록 수정 |
| - | `pip install --user` 오류 (CloudShell 가상 환경) | 안내에서 `--user` 제거 (기본 boto3로 충분) |

## 6. 이 구성에서 시연이 안 되는 것

- 서버 장애 → 자동 복구 장면(`DEMO_10MIN_LIVE.md` ⑥): 로드밸런서와 서버 2대가 필요. 17일 리허설 때 전체 구성(`AWS_SETUP_STEP_BY_STEP.md`)으로 녹화하거나, 이 장면은 생략.
- HTTPS·CloudFront: 이 구성은 http 주소. 발표에는 문제 없음.

## 7. 12-10 밤: 실사용 보강 → 코드 재배포 필요

추가: 고객 예약 비밀번호(5회 잠금)·1인 예약 한도·대기 예약(취소 시 1순위 30분 우선권 + 문자)·직원 작업 기록·일 마감 보고서(S3 `reports/daily/`)·발표 전 점검 `deploy/aws/preflight.py`.

```bash
cd ~/golf-booking            # 새 zip을 풀어 둔 폴더
python3 deploy/aws/mini_deploy.py --code
python3 deploy/aws/preflight.py
```
- DB 리셋 불필요: 새 표(customers, waitlist, audit_logs)와 tee_times 새 칸 2개는 배포 때 `init_db.py`가 자동 추가 (MariaDB에서 기존 데이터 1,373건 유지 확인).
- 고객 API가 바뀌어(휴대폰 번호만으로 조회·취소 불가) 슬라이드 LIVE 버튼도 새 코드가 필요. `/present/`는 위 명령으로 같이 올라감.
- 시연 고객: `010-1234-5678` / 예약 비밀번호 `1234` (배포 때 자동 생성).
- 검증(모의 AWS): 스모크 66/66, `aws_local_e2e.py` 성공, 서버 2대 13/13, 동시 예약 1/10.

## 8. 12-10 23:00~24:00 KST: 재배포, 전체 구성 녹화, 다시 최소 구성

- **서버가 응답하지 않던 원인**: Lab이 꺼지는 순간 EB가 서버를 교체했고, 새 서버의 설치(eb-engine)가 끝나기 전에 Lab이 멈췄습니다. EB는 Green인데 80 포트가 `Connection refused`였습니다. 해결: EB 서버를 terminate → Auto Scaling이 새 서버를 띄움(5~8분, 주소 유지).
- **Lab을 다시 켤 때마다** `python3 deploy/aws/preflight.py`부터 실행합니다. `SQS → booking_worker 트리거 Disabled`가 나오면 아래 명령으로 다시 켭니다.
  ```bash
  for u in $(aws lambda list-event-source-mappings --function-name golf-booking-worker --query 'EventSourceMappings[].UUID' --output text); do aws lambda update-event-source-mapping --uuid $u --enabled; done
  ```
- **CloudShell에 코드 받기**(zip 업로드 대신): `curl -sL -o ~/gb.zip https://codeload.github.com/Lamagom/golf_booking_system/zip/main` → 풀어서 `~/new/golf-booking`.
- **전체 구성(ALB + 서버 2대, 2AZ)**: `python3 deploy/aws/full_up.py`. 단일 인스턴스 환경은 ALB로 바꿀 수 없어서 `golf-api-full`(ALB) 환경을 새로 만들고 주소(CNAME)를 맞바꿉니다(약 10분). 되돌리기: `python3 deploy/aws/full_up.py --down`. 비용은 켜 둔 동안 약 $0.12/h(최소 구성 $0.05/h).
- **CloudFront는 Learner Lab 권한이 없어 만들 수 없습니다**(`cloudfront:CreateDistribution` AccessDenied). 발표는 http 주소를 그대로 씁니다.
- **시연 영상**: `deploy/aws/record_demo.py`로 CloudShell 안의 화면 없는 브라우저가 LIVE ①~⑤ → 서버 1대 강제 종료 → DLQ 경보를 자막과 함께 녹화했습니다(6분 9초). 결과: 동시 예약 성공 1·거절 9(서버 2대가 나눠 받음), 서버 종료 직후 몇 초 연결 실패 → 남은 1대가 처리 → Auto Scaling이 us-east-1b에 새 서버를 띄워 다시 2대로 분산, DLQ → CloudWatch 경보 ALARM → SNS → λ notify_worker 기록.
- 녹화 후 `--down`으로 최소 구성으로 되돌렸습니다. 점검 결과 "발표 준비 완료"(경고: DLQ 1건, 시연용으로 넣은 실패 메시지).
