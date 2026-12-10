# Phase 4: 5분 시연 시나리오 & 발표 검증 패키지

> 12-10 갱신: 발표가 10분이고 "클라우드가 실시간으로 어떻게 바뀌는지"가 요구사항이라, 최신 대본은 [`DEMO_10MIN_LIVE.md`](DEMO_10MIN_LIVE.md) (클라우드 흐름 창 포함). 이 문서의 준비 목록, 플랜 B, Q&A는 그대로 유효합니다.

## 1. 시연 전 준비

### 전날
- [ ] Learner Lab 시작 → CloudShell `bash deploy/aws/demo_up.sh` (Beanstalk 환경을 지웠다면 `--recreate`, 10분 추가) → `https://<CF>/api/health`가 `db_connected: true`, adapters의 cache가 `redis`, 새로 고칠 때마다 `served_by`가 AZ 두 곳
- [ ] 데이터 날짜 맞추기 (오늘 기준 -7~+7일 더미): `INIT_DB_RESET=true bash deploy/eb/eb_setup.sh` (롤링 배포, 약 5~8분)
- [ ] Lambda 테스트 1회로 EC2 경유(NAT) 인터넷 확인: booking_worker 로그에 `Task timed out` 없음
- [ ] 리허설이 끝나면 `bash deploy/aws/demo_down.sh` (발표 전날 밤에도 꺼 둠)
- [ ] SNS 구독 2건(golf-notifications, golf-alerts → Lambda `golf-notify-worker`) 확인: `bash deploy/aws/sns_to_lambda.sh` 결과가 "이미 구독됨"
- [ ] `python tests/smoke_test.py https://<CF> --image docs/sample_scorecard.png` 66개 통과
- [ ] 전체 시연을 한 번 녹화해 **백업 영상** 확보 (실시간 장애 시 영상으로 전환)

### 30분 전
- [ ] (30분 전 이전) `bash deploy/aws/demo_up.sh` 완료, Beanstalk 환경 **녹색**, 인스턴스 2대가 서로 다른 AZ
- [ ] 이전 캐시 제거 (golf-ops EC2 Instance Connect): `redis6-cli -a "$(sudo cat /etc/golf-redis.pass)" --no-auth-warning FLUSHDB`
- [ ] Lambda 4종 **콜드 스타트 미리 깨우기**: 각 함수 테스트 1회 (`docs/events/batch_all.json` 등)
- [ ] 브라우저 탭 순서대로 열기

| 탭 | 화면 |
|---|---|
| 1 | 고객 예약 화면 `https://<CF>/booking.html` ("내 예약 · 대기"에서 시연 고객 `010-1234-5678` / `1234`로 로그인해 둠) |
| 2 | 운영시스템(메인) `https://<CF>/` → `front` / `2222` 로그인 → 예약현황판 탭, 영업일자 = 오늘 |
| 2-1 | (선택) 태블릿 POS `https://<CF>/pos.html` → `pos` / `3333` 로그인 (휴대폰·태블릿으로 열면 더 실감남) |
| 3 | 터미널: `python load_test.py https://<CF>` 입력만 해 둠 |
| 4 | 운영시스템 → 시스템 탭 → 알림 기록 (SNS → notify_worker "전달됨" 확인용) |
| 5 | DynamoDB `golf-teetime-locks` 항목 탐색 / SQS `golf-booking-queue` 모니터링 |
| 6 | Lambda `golf-booking-worker` → 모니터링 → CloudWatch Logs **Live Tail** |
| 7 | CloudWatch 대시보드 `golf-booking` (자동 새로고침 10초) |
| 8 | EventBridge Scheduler 목록 / Lambda `golf-batch-worker` 테스트 탭 |
| 9 | 시연용 카드 이미지 `docs/sample_scorecard.png` (휴대폰으로 찍은 사진도 가능) |
| 10 | 터미널 2: `python failover_watch.py https://<CF>` 실행해 둠 (응답 서버가 번갈아 표시) |
| 11 | EC2 콘솔 → 인스턴스, 필터 `golf-api-prod` (종료할 1대를 미리 선택해 둠) |

## 2. 5분 타임라인 대본

| 시간 | 화면 | 동작 | 멘트 |
|---|---|---|---|
| **0:00~1:00** | 아키텍처 슬라이드 | 다이어그램을 왼쪽→오른쪽으로 가리킴 | "연암 CC 골프장 운영시스템입니다. 경남 창녕 힐마루CC의 운영 방식을 참고해, 36홀을 연·암·공·대 9홀 코스 네 곳에서 동시에 출발시키고, 1·2·3부, 7분 간격 티오프, 시간대·루트별 그린피, 체크인 시 락커·캐디·카트 배정, 그늘집 POS, 개인별 정산과 일 마감까지 직원이 쓰는 흐름으로 만들었습니다. 정적 화면은 S3와 CloudFront, API는 Elastic Beanstalk가 만든 ALB와 Auto Scaling 그룹으로 두 가용 영역에 서버를 2대 이상 띄웠고, 원장은 RDS MySQL이며 접속 정보는 Secrets Manager에서 읽습니다. 핵심은 네 가지 파이프라인입니다. 조회는 Redis 캐시로 빠르게, 예약은 DynamoDB로 선점하고 SQS와 Lambda로 비동기 확정, 스코어카드는 S3 업로드만으로 Rekognition이 점수를 읽고, 운영은 EventBridge 배치와 CloudWatch로 자동화했습니다. 총 18개 서비스를 LabRole 하나로 연결했고, NAT 게이트웨이 대신 작은 EC2 한 대가 NAT와 Redis를 겸하게 해 비용을 줄였습니다." (시연 당일 ElastiCache를 켰다면 "19개", "조회는 ElastiCache로") |
| **1:00~1:20** | 탭1 고객 화면 | 내일 날짜 조회 → 제목 옆 **캐시 MISS** → [조회] 한 번 더 → **캐시 HIT**, 응답 ms 감소 | "티타임 조회는 Redis에 30초 캐시됩니다. 첫 조회는 MISS로 RDS를 읽고, 다시 조회하면 HIT로 바로 응답합니다. 예약이 생기면 날짜별 버전 키만 올려서 즉시 무효화합니다." |
| **1:20~1:50** | 탭3 터미널 | `python load_test.py https://<CF>` 실행 | "같은 티타임에 10명이 동시에 예약 버튼을 누르는 상황입니다. 초록색 1건만 선점에 성공했고, 나머지 9건은 DynamoDB 조건부 쓰기에서 거절됐습니다. 아래 처리 서버 분포를 보면 요청이 두 AZ의 서버로 나뉘었는데도 한 건만 성공했습니다. 잠금이 서버 밖 DynamoDB에 있기 때문이고, RDS의 조건부 업데이트가 2차 방어선입니다." |
| **1:50~2:15** | 터미널 아래쪽 → 탭6 Live Tail → 탭5 SQS/DynamoDB | 추적 출력 LOCKED → CONFIRMED 시간 확인, Live Tail에 `booking_worker ... "outcome": "ok"` | "API는 202로 바로 응답하고, 확정은 SQS 메시지를 받은 Lambda booking_worker가 RDS에 저장합니다. 약 1~2초 걸렸습니다. 처리 후 DynamoDB 선점 잠금은 해제됩니다." |
| **2:15~2:30** | 탭4 알림 기록 | 맨 위 확정 문자의 "전달됨 · notify_worker" 표시 | "확정과 동시에 고객 휴대폰으로 보낼 확정 문자가 SNS에 발행되고, SNS를 구독한 알림 Lambda가 받아 전달됨으로 기록했습니다. 번호는 가려서 남기고, 그린피·카트비·캐디피가 나뉘어 안내됩니다. 실제 문자는 이 Lambda에 문자 대행사 API만 붙이면 됩니다." |
| **2:30~3:30** | 탭1 스코어카드 → 탭6 | 시연용 카드 업로드 → 진행 단계 4개가 순서대로 ✅ → 18홀 점수표, 총 81타, 신뢰도 표시 → 알림 기록 | "라운드가 끝나면 스코어카드 사진만 올립니다. 브라우저가 Presigned URL로 S3에 직접 올리기 때문에 서버는 파일을 거치지 않습니다. S3 이벤트가 Lambda를 깨우고, Rekognition DetectText가 글자를 읽어 HOLE·PAR·SCORE 행을 구분해 18홀 점수를 RDS에 기록했습니다. 결과 문자도 기록됐습니다." |
| **3:30~3:40** | 탭11 EC2 콘솔 → 탭10 터미널 2 | 미리 선택한 인스턴스 **종료** → failover_watch 응답이 한 AZ로 모이는 것 확인 | "지금 서버 한 대를 강제로 종료했습니다. ALB가 헬스 체크로 감지해 남은 AZ의 서버로만 보냅니다. 이 상태에서 직원 업무를 계속해 보겠습니다." |
| **3:40~4:05** | 탭2 운영시스템 | (화면 오른쪽 위 "처리 서버"가 한 곳으로 고정된 것을 가리키며) `/` 키 → 방금 예약한 이름 입력 → Enter로 팀 상세 → 대표 [도착] (락커 배정, 팀 내장) → 나머지 [도착] → 탭 2-1 태블릿 POS에서 락커 번호 + 생맥주 → 동반자 1명 [결제] 카드 3개월 → [1/N 분할] (이미 낸 사람 제외) → 🧾 영수증 → [퇴장] | "직원이 쓰는 운영 화면입니다. 이름이나 전화 뒷자리, 락커 번호로 바로 팀을 찾고, 도착한 사람부터 락커를 줍니다. 그늘집은 태블릿에서 락커 번호만 누르면 계산이 달립니다. 퇴장할 때는 각자 카드로 내거나, 이미 낸 사람을 빼고 남은 사람끼리 1/N로 나눕니다. 직원 권한별로 할 수 있는 일이 나뉘어 있고, 환불과 일 마감은 지배인만 합니다." |
| **4:05~4:15** | 탭8 batch_worker 테스트 | `{"task":"all"}` 실행 → 결과 JSON (오픈 팀 수, 리마인드, 자동 노쇼) | "운영 배치는 EventBridge Scheduler가 매일 0시 10분 14일 뒤 티타임을 열고, 18시에 내일 고객에게 리마인드를, 30분마다 체크인하지 않은 팀을 자동 노쇼 처리합니다. 지금은 같은 Lambda를 수동으로 실행해 보겠습니다." |
| **4:15~4:35** | 탭7 대시보드 → 탭11 EC2 콘솔 | 예약 처리량 스파이크, 잠금 충돌 9, 정상 대상 2→1, 새 인스턴스 Pending/Running | "방금 시연한 동시 요청 10건, 잠금 충돌 9건, Lambda 호출이 CloudWatch에 찍혔고, 정상 서버 수가 1로 떨어졌습니다. 그 사이 Auto Scaling이 이미 새 인스턴스를 띄우고 있어 몇 분 뒤 다시 2대가 됩니다. 서버가 상태를 갖지 않아서 서버가 몇 대든, 어느 서버가 받든 결과가 같습니다." |
| **4:35~5:00** | 마무리 슬라이드 | — | "정리하면, 조회는 캐시로 빠르게, 예약은 잠금과 큐로 정확하게, 부가 작업은 이벤트로 느슨하게 연결했습니다. 모든 AWS 연동은 어댑터로 분리돼 환경 변수만 바꾸면 로컬과 AWS가 같은 코드로 돌아갑니다. 트래픽이 늘면 Auto Scaling이 서버를 4대까지 늘리고 Lambda는 동시성만 올리면 되며, 다음 단계로 고객용 Cognito 로그인과 실제 카드 단말기(VAN) 연동을 붙일 수 있습니다. 감사합니다." |

**시간이 남으면 (선택, 30초)**: `python load_test.py https://<CF> --dlq` → 1분 뒤 DLQ 1건, 운영시스템 시스템(AWS) 탭 DLQ 빨간 표시, 알림 기록에 CloudWatch 운영 알람(SNS → notify_worker) → "실패한 메시지는 3번 재시도 후 DLQ로 격리되고, 잡혀 있던 티타임은 5분 뒤 자동 반환됩니다."

### 플랜 B (실시간 장애 시)
| 상황 | 대처 |
|---|---|
| 확정이 3초 넘게 LOCKED | Lambda 콜드 스타트. "VPC Lambda 첫 실행은 몇 초 걸립니다"라고 말하고 Live Tail로 넘어감. 20초 넘으면 고객 화면의 [수동 확정] 버튼 |
| "전달 대기"가 오래감 | notify_worker 콜드 스타트(VPC) 몇 초. 30초 넘으면 SNS 구독 확인(`sns_to_lambda.sh`), Lambda 로그 확인. 발행 자체는 `sns` 배지로 확인됨 |
| OCR 결과가 PARTIAL | 사진 대신 `docs/sample_scorecard.png` 원본 업로드 |
| 네트워크·랩 장애 | 백업 영상 재생, 로컬 버전(`uvicorn app.main:app`)으로 같은 화면 시연 |
| 인스턴스 종료 후 오류가 여러 건 | ALB가 감지하기까지 몇 초는 실패할 수 있음. "헬스 체크 주기 동안의 요청"이라고 설명하고 계속 진행. 새 서버 복구 장면은 백업 영상으로 |

## 3. 동시 예약 시연 스크립트 `load_test.py`

```bash
python load_test.py https://<CF>                 # 10명 동시, 내일 첫 빈 티타임
python load_test.py https://<CF> -n 20           # 20명
python load_test.py https://<CF> --date 2026-12-20
python load_test.py https://<CF> --dlq           # 장애 주입 → DLQ
```
- `threading.Barrier`로 모든 요청을 같은 순간 출발시키고, 응답 순서대로 성공(초록)·거절(빨강)과 거절 사유(`LOCK_CONFLICT` = DynamoDB 조건부 쓰기 실패)를 표시합니다.
- 이어서 성공 1건을 0.5초 간격으로 조회해 `LOCKED → CONFIRMED` 전환 시각을 보여 줍니다.
- 표준 라이브러리만 사용하므로 Windows/Mac 어디서든 `python load_test.py`로 실행됩니다. 성공이 정확히 1건이면 종료 코드 0.

로컬 실행 예 (실제 출력):
```
요청    고객        HTTP  결과               응답(ms)  사유
#4    고객04    202   ✅ 선점 성공         27  예약 #680 LOCKED → 확정 메시지 전송
#6    고객06    409   ⛔ 거절             25  선점 잠금 충돌 [LOCK_CONFLICT]
... (8건 더)
결과: 성공 1건 / 거절 9건   (중복 예약 0건 = 통과)
성공한 예약 #680의 비동기 확정 추적
  12:15:43  +  0.0s  ✅ CONFIRMED
```

## 4. 발표용 아키텍처 다이어그램

**슬라이드용 그림 (AWS 공식 아이콘)**: 첫 장은 간략판 `docs/architecture/golf-aws-architecture-simple.png`(1600×900), 설명·질의응답용은 상세판 `docs/architecture/golf-aws-architecture.png` (1920×1230 기준, 2880×1845 해상도) / 확대해도 선명한 `golf-aws-architecture.svg`. 다시 그리기: `python docs/architecture/draw_architecture.py`

### 슬라이드 설명 문구 (한 장 요약)
> **"조회는 캐시로 빠르게, 예약은 잠금과 큐로 정확하게, 부가 작업은 이벤트로 느슨하게."**
> - **프론트**: S3 정적 호스팅 + CloudFront (HTTPS, `/api/*`는 ALB로 라우팅해 CORS 없는 단일 도메인)
> - **API**: Elastic Beanstalk 환경 = ALB + Auto Scaling(2~4대, AZ 2개) + EC2(FastAPI). 롤링 배포, 헬스 체크(DB 연결 포함), CPU 60%에서 확장. 로그인 서명 키는 Parameter Store로 공유
> - **운영 보조**: golf-ops EC2 한 대가 프라이빗 Lambda의 NAT와 Redis를 겸함(NAT 게이트웨이·ElastiCache 비용 0)
> - **데이터**: RDS MySQL(원장, 프라이빗 서브넷) · Secrets Manager(접속 정보) · Redis(조회 캐시, golf-ops) · DynamoDB(티타임 선점 잠금, TTL 자동 만료)
> - **비동기**: SQS(+DLQ) → Lambda booking_worker → RDS 확정 → SNS → Lambda notify_worker (고객 문자 전달 기록, 메일 없음)
> - **이벤트**: S3 업로드 → Lambda score_ocr_worker → Rekognition → RDS 점수 → SNS
> - **스케줄·관제**: EventBridge Scheduler → Lambda batch_worker / CloudWatch 대시보드·알람 → SNS
> - **권한**: 모든 컴퓨팅이 LabRole 하나 (Beanstalk 서비스 역할도 LabRole, EC2는 LabInstanceProfile)

### 흐름 요약 (Mermaid, Notion·GitHub에서 렌더링)
```mermaid
flowchart LR
  U[고객·직원 브라우저] -->|HTTPS| CF[CloudFront]
  CF -->|"/*"| S3W[(S3 웹 버킷)]
  CF -->|"/api/*"| ALB[ALB]
  ALB --> EC2[Elastic Beanstalk\nEC2 FastAPI ×2~4\nAZ a·b]
  EC2 -->|접속 정보| SM[Secrets Manager]
  EC2 -->|서명 키| PS[Parameter Store]
  EC2 -->|조회 캐시| REDIS[(Redis on golf-ops)]
  EC2 -->|원장| RDS[(RDS MySQL)]
  EC2 -->|선점 잠금| DDB[(DynamoDB)]
  EC2 -->|확정 요청| SQS[[SQS]]
  SQS -.3회 실패.-> DLQ[[SQS DLQ]]
  SQS --> LB[Lambda booking_worker]
  LB --> RDS
  LB --> SNS[SNS 알림]
  SNS --> LN[Lambda notify_worker]
  LN --> RDS
  U -->|Presigned POST| S3S[(S3 스코어카드)]
  S3S -->|ObjectCreated| LO[Lambda score_ocr_worker]
  LO --> REK[Rekognition DetectText]
  LO --> RDS
  LO --> SNS
  EB[EventBridge Scheduler] --> LBA[Lambda batch_worker]
  LBA --> RDS
  LBA --> SQS
  CW[CloudWatch 대시보드·알람] -.-> SNSA[SNS 알람]
```

### 서비스 선정 이유 (적절성 평가용)

| 서비스 | 역할 | 왜 이것인가 |
|---|---|---|
| S3 + CloudFront | 정적 화면 | 서버 없이 전 세계 캐시·HTTPS, `/api/*` 동작으로 단일 도메인 → CORS 제거 |
| Elastic Beanstalk (ALB + Auto Scaling + EC2) | API | 상시 요청·DB 커넥션 풀 유지에 유리. ALB·ASG·롤링 배포·로그를 한 번에 구성, AZ 2개에 분산해 1대가 죽어도 무중단, 부하 시 자동 확장. CNAME 고정으로 CloudFront 설정 불변 |
| Systems Manager Parameter Store | 로그인 서명 키 | 서버 여러 대가 같은 키로 직원 토큰을 확인 (SecureString, 무료) |
| RDS MySQL | 예약 원장·매출 | 예약·매출은 조인·집계·트랜잭션이 필요한 관계형 데이터 |
| Secrets Manager | DB 접속 정보 | 코드·user-data에 비밀번호 없음, 교체 가능 |
| Redis (golf-ops EC2) | 티타임 조회 캐시 | 조회가 예약보다 압도적으로 많음(읽기 집중). API 서버 여러 대와 Lambda가 같은 캐시를 무효화. 확장 시 ElastiCache로 `REDIS_URL`만 교체 |
| DynamoDB | 선점 잠금 | 조건부 쓰기 한 번으로 원자적 선점, TTL로 자동 만료, 밀리초 지연, 온디맨드 과금 |
| SQS + DLQ | 확정 요청 버퍼 | 몰려도 유실 없이 쌓고 순차 처리, 실패 격리(DLQ) |
| Lambda ×4 | 확정·OCR·배치·알림 | 이벤트가 있을 때만 실행 → 유휴 비용 0, 자동 확장 |
| Rekognition | 스코어카드 OCR | 모델 학습 없이 API 호출로 텍스트 추출 |
| SNS | 고객 문자·운영 알람 | 발행자(API·Lambda·CloudWatch)와 수신 처리(notify_worker)를 분리. 메일 없이 Lambda 구독, 문자 대행사·카카오 알림톡을 붙여도 발행 쪽 코드는 그대로 |
| EventBridge Scheduler | 정기 오픈·리마인드·노쇼 | 서울 시간대 cron, 서버 cron 불필요 |
| CloudWatch | 지표·로그·알람 | Lambda EMF 지표, DLQ·5xx 알람으로 운영 관제 |

## 5. 예상 질문 Q&A 5선

**Q1. 왜 RDS와 DynamoDB를 같이 썼나요? 하나로 안 되나요?**
> 역할이 다릅니다. RDS는 예약·매출의 **원장**이라 조인과 집계, 트랜잭션이 필요합니다. DynamoDB는 "이 티타임을 지금 누가 잡고 있나"라는 **짧게 살다 사라지는 선점 정보**만 담습니다. 조건부 쓰기 한 번으로 원자적으로 1건만 통과시키고, TTL로 5분 뒤 자동으로 지워집니다. 같은 일을 RDS 행 잠금으로 하면 인기 티타임 오픈 순간 커넥션과 잠금 대기가 원장 DB에 몰립니다. 그래서 경합은 DynamoDB가 먼저 걸러 내고, RDS는 조건부 업데이트(버전 비교)로 2차 검증만 합니다. 시연에서 10건 중 9건이 DynamoDB 단계에서 거절된 것이 그 효과입니다.

**Q2. 예약을 바로 DB에 저장하면 되는데, 왜 SQS와 Lambda로 비동기 처리했나요?**
> 세 가지 이유입니다. 첫째, 티타임 오픈 순간 같은 **트래픽 폭주를 큐가 흡수**합니다. API는 선점과 LOCKED 저장까지만 하고 202로 바로 응답하므로 응답 시간이 일정합니다. 둘째, 확정 이후의 일(RDS 확정, 문자 알림)이 실패해도 **메시지가 사라지지 않고** 3번 재시도한 뒤 DLQ에 격리되어, 알람을 보고 재처리할 수 있습니다. 셋째, 확정 처리량을 Lambda 동시성으로 **API와 독립적으로 조절**합니다. 고객은 선점 시점에 이미 자리를 확보했기 때문에 확정이 1~2초 늦어도 체감 손해가 없습니다.

**Q3. Lambda가 실패하거나 DLQ로 가면 그 티타임은 영원히 잠기나요?**
> 아닙니다. 선점 정보에는 두 겹의 만료가 있습니다. DynamoDB 항목은 `expires_at`이 지나면 다른 요청이 덮어쓸 수 있고, RDS의 LOCKED 예약은 5분이 지나면 batch_worker(또는 다음 조회)가 HOLD_EXPIRED로 취소하고 티타임을 AVAILABLE로 되돌립니다. 워커는 **멱등**하게 작성되어 같은 메시지가 두 번 와도 이미 확정된 예약은 건너뜁니다. DLQ에 1건이라도 쌓이면 CloudWatch 알람이 SNS를 거쳐 운영시스템 알림 기록에 남습니다.

**Q4. 캐시를 쓰면 이미 예약된 티타임이 '예약 가능'으로 보이지 않나요?**
> 두 장치로 막습니다. 첫째, 예약·취소·체크인 등 상태가 바뀌면 그 날짜의 **버전 키를 올려** 캐시를 즉시 무효화합니다. 키를 지우는 대신 버전을 바꾸므로 Redis에서 O(1)이고 Lambda에서도 같은 방식으로 무효화합니다. 둘째, 혹시 30초 TTL 안의 오래된 화면을 보고 예약을 눌러도 **예약은 캐시가 아니라 DynamoDB와 RDS에서 다시 검증**하므로 중복 예약은 생기지 않습니다. 캐시는 조회 성능용이고, 정합성은 잠금 계층이 책임집니다.

**Q5. 스코어카드 업로드를 서버로 받지 않고 S3 Presigned URL을 쓴 이유는? OCR이 틀리면요?**
> 이미지 파일이 EC2를 거치지 않아 **서버 대역폭·메모리를 쓰지 않고**, 업로드가 늘어도 S3가 받아냅니다. Presigned POST에 파일 형식과 최대 5MB 조건을 서명해 넣어 아무 파일이나 올라오지 못하게 했습니다. 업로드가 끝나면 S3 이벤트가 Lambda를 깨우므로 API와 완전히 분리됩니다. OCR은 Rekognition이 읽은 글자의 **좌표로 행을 묶고** HOLE·PAR·SCORE·TOTAL 머리글로 행의 의미를 판단합니다. 18홀이 모두 읽히면 PARSED, 일부면 PARSED_PARTIAL, 카드의 합계와 홀 합계가 다르면 메모를 남기고 신뢰도를 함께 저장해 관리자가 확인할 수 있게 했습니다.

### 추가 대비 질문 (짧은 답)
- **Learner Lab 제약은 어떻게 처리했나요?** 새 IAM 역할 대신 LabRole/LabInstanceProfile(Beanstalk 서비스 역할 포함), NAT 게이트웨이 대신 작은 EC2를 NAT 인스턴스로, RDS Multi-AZ 미지원이라 단일 AZ(서버 계층만 2AZ), Scheduler 역할이 막히면 EventBridge 규칙으로 대체할 수 있게 설계했습니다.
- **개별 결제는 어떻게 계산하나요?** 그린피는 1인 요금, 카트비는 팀 요금을 인원수로 나눠 각자에게 달고, 그늘집 주문은 락커 번호로 본인에게, 팀 공동 주문은 인원수로 나눕니다. 개인 결제·대표 일괄·1/N 분할을 섞어도 대표 결제와 초과분은 잔액이 남은 팀원에게 순서대로 충당되고, 팀 잔액이 0이어야 퇴장 처리됩니다. 캐디피는 캐디에게 현장 지급이라 정산에서 뺐습니다.
- **서버를 늘리면 어떻게 되나요?** 이미 2대로 운영 중이고 CPU 60%를 넘으면 4대까지 자동으로 늘어납니다. 잠금(DynamoDB)·큐(SQS)·원장(RDS)·캐시(Redis)·서명 키(Parameter Store)가 모두 서버 밖에 있어서 가능합니다. 캐시와 NAT는 비용 때문에 golf-ops 한 대에 있지만, `REDIS_URL`을 ElastiCache로, 라우팅을 NAT 게이트웨이로 바꾸면 코드 변경 없이 확장됩니다.
- **RDS는 한 AZ에만 있는데 의미가 있나요?** Learner Lab이 Multi-AZ를 막아 둔 제약입니다. 서버 계층은 2AZ로 장애를 견디고, DB 서브넷 그룹은 이미 AZ 2개로 만들어 두어 실제 계정에서는 설정 하나(Multi-AZ 켜기)로 대기 DB가 생깁니다.
- **비용은요?** 켜 둔 동안 시간당 약 $0.10(EC2 3대·RDS·ALB·퍼블릭 IP), 쉬는 날은 스크립트로 서버를 0대로 줄이고 RDS를 멈춥니다. NAT 게이트웨이와 ElastiCache를 빼서 시간당 약 $0.05를 아꼈고, Lambda·SQS·DynamoDB·SNS·Rekognition은 사용량 과금이라 시연 규모에서는 거의 0입니다. 준비부터 발표까지 총 $5 내외입니다.
- **NAT 인스턴스는 위험하지 않나요?** golf-ops가 꺼지면 캐시와 Lambda의 외부 호출(SNS·OCR)이 멈추는 단일 장애점입니다. 비용 때문에 택한 절충이고, 운영이라면 NAT 게이트웨이와 ElastiCache로 바꾸면 됩니다(환경 변수와 라우팅만 변경). 포워딩은 Lambda 보안 그룹의 443만 받고, RDS는 계속 프라이빗입니다. Lambda를 VPC 밖으로 빼는 방법은 RDS를 인터넷에 열어야 해서 택하지 않았습니다.
- **보안은요?** RDS는 프라이빗 서브넷, Redis는 비밀번호와 Lambda 보안 그룹에서만 접근, 앱 서버는 ALB에서 오는 요청만 받고 RDS 3306·Redis 6379는 앱 서버 보안 그룹(golf-app-sg)에만 열림, 비밀번호는 Secrets Manager, S3 버킷은 모두 비공개(웹은 OAC, 업로드는 서명 URL)입니다.
