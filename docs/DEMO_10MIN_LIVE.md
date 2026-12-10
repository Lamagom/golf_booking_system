# 10분 발표: "앱이 움직일 때 클라우드에서 무슨 일이 일어나는가" 실시간 시연

교수님 요구: 앱이 동작하는 동안 **클라우드 쪽이 어떻게 바뀌는지, 실시간으로 어떻게 처리되는지** 보여 주기.

이를 위해 두 가지를 같이 씁니다.
1. **클라우드 흐름 창** (`cloud.html`, 이번에 추가): 앱에서 누를 때마다 "어느 서버가 → 어떤 AWS 서비스에 → 무엇을 → 몇 ms" 했는지가 **1초 안에** 줄줄이 뜨고, 해당 서비스 칸이 깜빡입니다. API 서버(EC2)와 Lambda 4종이 같은 RDS에 직접 기록하므로 서버와 서버리스의 흐름이 한 화면에 이어집니다.
2. **AWS 콘솔** (증거): "이 기록이 진짜 AWS에서 일어난 것"을 보여 주는 화면. Live Tail, S3 객체, DynamoDB 항목, SQS DLQ, Auto Scaling 활동, CloudWatch 경보.

(기존 5분 대본·Q&A는 `PHASE4_DEMO_PACKAGE.md`, 발표 전체 정리는 `PRESENTATION_SUMMARY.md`)

![클라우드 흐름 창: 동시 예약 10건](screenshots/09-cloud-flow-booking.png)

---

## 0. 원칙 3가지

1. **화면 분할**: 왼쪽 = 우리 앱(원인), 오른쪽 = 클라우드 흐름 창(결과). "누르면 → 오른쪽이 바로 바뀐다"를 장면마다 반복.
2. **콘솔은 증거로 짧게**: 흐름 창에서 본 것을 콘솔에서 "진짜 있다"고 한 번 확인. CloudWatch 지표 그래프는 1~3분 늦게 그려지므로 **마지막에 모아서**.
3. **장면마다 한 문장**: "앱에서 ○○ → ○○, ○○, ○○를 거쳐 ○초 만에 끝났습니다."

---

## 1. 10분 전체 구성

| 시간 | 구간 | 내용 |
|---|---|---|
| 0:00~1:30 | 슬라이드 | 문제(티 오픈 몰림·팀 정산·직원 업무) → 간략 아키텍처 → "지금부터 실제 AWS에서 요청이 어떻게 흘러가는지 보여 드리겠습니다" |
| 1:30~8:30 | **라이브 시연 7분** | 아래 2장 장면 ①~⑦ |
| 8:30~9:30 | 슬라이드 | 서비스 18종 선택 이유 한 장, 비용, 한계·다음 단계 |
| 9:30~10:00 | 여유 | 콜드 스타트·새로 고침 지연 흡수 |

---

## 2. 장면별 대본

흐름 창의 4줄: ① 조회(EC2 → Redis → RDS) / ② 예약(EC2 → DynamoDB → RDS → SQS → λ booking_worker → SNS → λ notify_worker) / ③ 스코어카드(S3 → λ score_ocr_worker → Rekognition → RDS → SNS → λ notify_worker) / ④ 운영(EventBridge → λ batch_worker, CloudWatch 경보 → SNS → λ notify_worker). 칸 색: 초록 = 정상, 주황 = 설계대로 막음(MISS·잠금 거절), 빨강 = 실패·DLQ·경보.

### ① 조회 캐시 (1:30~2:10, 40초)
| | 내용 |
|---|---|
| 왼쪽 (앱) | 고객 예약 `booking.html` → 내일 날짜 [조회] 두 번 |
| 흐름 창 | 1번째: `Redis 캐시 MISS`(주황) → `RDS MySQL 티타임 n개 조회` → `결과 저장 (TTL 30초)`. 2번째: `캐시 HIT → DB를 읽지 않고 바로 응답` 한 줄. 머리글 "응답 서버"가 AZ a/b로 번갈아 바뀜 |
| 증거 (콘솔) | Elastic Beanstalk → `golf-api-prod` → **상태**: 인스턴스 2대 모두 요청이 잡힘 |
| 멘트 | "첫 조회는 RDS까지 갔고, 두 번째는 Redis에서 바로 나왔습니다. 위를 보시면 요청을 받는 서버가 두 가용 영역을 번갈아 갑니다. ALB가 나눠 보내는 겁니다." |

### ② 동시 예약 → DynamoDB → SQS → Lambda → SNS → Lambda (2:10~3:40, 90초) ★ 핵심
| | 내용 |
|---|---|
| 왼쪽 (앱) | 터미널 `python load_test.py https://<CF>` (10명이 같은 티를 동시에 예약) |
| 흐름 창 | `DynamoDB 조건부 쓰기 성공` 1줄(초록) + `거절: 이미 선점됨` 9줄(주황), 처리한 곳이 EC2 두 대로 나뉨 → `RDS 예약 #n 저장 LOCKED` → `SQS 확정 요청 발행 → 202 즉시 응답` → **처리한 곳이 Lambda로 바뀜**: `λ booking_worker SQS 메시지 수신` → `RDS LOCKED → CONFIRMED (예약 요청부터 0.x초)` → `DynamoDB 잠금 해제` → `SNS '예약 확정' 문자 발행` → `λ notify_worker 수신 → '전달됨'`. 맨 위 줄: "마지막 흐름 예약 #n · 9단계 · 첫 단계부터 0.x초" |
| 증거 (콘솔) | CloudWatch → **Live Tail** (로그 그룹 `/aws/lambda/golf-booking-worker`, `golf-notify-worker`): `outcome: ok` 줄이 같은 시각에 뜸 |
| 멘트 | "10건이 두 서버로 들어왔지만 DynamoDB가 1건만 통과시켰습니다. API는 큐에 넣고 바로 응답했고, 그다음부터는 서버가 아니라 Lambda가 처리합니다. SQS를 받은 Lambda가 확정하고, SNS를 구독한 알림 Lambda가 이어서 깨어났습니다. 전체가 1초 안쪽입니다. 오른쪽 Live Tail이 실제 Lambda 로그입니다." |

### ③ 스코어카드 → S3 → Lambda → Rekognition (3:40~4:50, 70초)
| | 내용 |
|---|---|
| 왼쪽 (앱) | 고객 화면 "내 예약 · 대기"에서 시연 고객 `010-1234-5678` / `1234` 로그인(미리 해 둠) → 스코어카드 → `docs/sample_scorecard.png` 업로드 |
| 흐름 창 | `S3 업로드 URL 발급 (Presigned POST)` (EC2) → `S3 객체 생성 → S3 이벤트 알림으로 Lambda 호출` → `λ score_ocr_worker` → `Rekognition 글자 인식: 단어 n개, 홀 18개 → PARSED, 총 81타 (ms)` → `RDS 점수 저장` → `SNS` → `λ notify_worker` |
| 증거 (콘솔) | S3 → 스코어카드 버킷 → `scorecards/` 새로 고침 → **방금 올린 객체**(시각·크기) |
| 멘트 | "파일은 우리 서버를 거치지 않았습니다. 서버는 업로드 허가증만 주고, 브라우저가 S3에 직접 올렸습니다. 객체가 생기자 S3가 Lambda를 깨웠고 Rekognition이 18홀 점수를 읽었습니다." |

### ④ 실패 격리: SQS 재시도 → DLQ (4:50~5:20 시작, 결과는 ⑥ 뒤)
| | 내용 |
|---|---|
| 왼쪽 (앱) | 터미널 `python load_test.py https://<CF> --dlq` (워커가 일부러 실패하는 예약) |
| 흐름 창 | `λ booking_worker 처리 실패 (1/3)`(빨강) → 약 20초 간격(SQS 가시성 제한 시간 20초)으로 `(2번째 시도)`·`(3/3)` → `SQS DLQ 3번 실패 → DLQ로 격리` |
| 증거 (콘솔) | DynamoDB → `golf-teetime-locks` → **항목 탐색**: 잠금 항목 1개(`expires_at`)가 **남아 있음** |
| 멘트 | "확정이 실패하도록 해 봤습니다. 메시지는 사라지지 않고 SQS가 다시 보내 줍니다. 세 번 실패하면 DLQ로 격리됩니다. 잡힌 티타임은 5분 뒤 자동으로 풀립니다. 재시도에 1분쯤 걸리니 다음을 먼저 보겠습니다." |

### ⑤ 스케줄 배치: EventBridge → Lambda (5:20~5:50, 30초)
| | 내용 |
|---|---|
| 증거 (콘솔) | EventBridge → **Scheduler → 일정** 목록(티 오픈 00:10, 리마인드 18:00, 노쇼 30분마다, 다음 실행 시각) → Lambda `golf-batch-worker` **테스트** 탭 `{"task":"all"}` 실행 |
| 흐름 창 | ④줄: `EventBridge Scheduler 배치 'all' 호출` → `λ batch_worker open_tee_times: 새 티타임 n건` / `remind_tomorrow: 리마인드 문자 n건` / `auto_no_show` / `release_holds` |
| 멘트 | "매일 하던 티 오픈·리마인드·노쇼는 EventBridge가 시간 맞춰 Lambda를 부릅니다. 지금은 같은 Lambda를 직접 실행했습니다." |

### ⑥ 서버 1대 장애 → 자동 복구 (5:50~7:20, 90초) - 전체 구성(서버 2대)에서만
| | 내용 |
|---|---|
| 준비 | 터미널 2에 `python failover_watch.py https://<CF>` 실행 중, EC2 콘솔에서 종료할 1대 미리 선택 |
| 왼쪽 (앱) | EC2 → 선택한 인스턴스 **종료** → 운영시스템 `/` 검색 → 팀 [도착](락커 배정) → 태블릿 POS 락커 번호 + 생맥주 → 개인 카드 결제 |
| 흐름 창 | 직원 업무의 단계(Redis 무효화, SQS 알림 발행, λ booking_worker 수신, SNS)가 계속 뜨고, 처리한 곳의 EC2가 **한 대로만** 고정됨 |
| 증거 (콘솔) | `failover_watch`가 한 AZ로 모임 → EC2 → Auto Scaling 그룹 → **활동** 탭: `Terminating` → `Launching a new EC2 instance` |
| 멘트 | "서버 한 대를 강제로 껐습니다. 흐름 창을 보면 이제 한 서버만 일하고 있지만 업무는 그대로 됩니다. 그 사이 Auto Scaling이 새 서버를 띄우고 있습니다." |

### ⑦ 모아서 보는 관제: DLQ + CloudWatch (7:20~8:30, 70초)
| | 내용 |
|---|---|
| 먼저 | ④ 결과: 흐름 창 빨간 `DLQ로 격리` 줄, SQS → `golf-booking-dlq` **사용 가능한 메시지 1** |
| 흐름 창 | ④줄: `CloudWatch 경보 ALARM: golf-dlq-not-empty`(빨강) → `SNS(golf-alerts)` → `λ notify_worker 운영 알람 기록` (경보 평가 주기 때문에 DLQ 후 1~2분) |
| 증거 (콘솔) | CloudWatch → 대시보드 `golf-booking`(기간 15분) → 예약 요청 급증, 잠금 충돌 9, Lambda 호출 수, 정상 대상 2→1 / **경보** 목록에서 DLQ 경보 빨강 |
| 멘트 | "방금 한 모든 동작이 지표로 남았고, DLQ에 1건이 쌓이자 경보가 울려 SNS를 거쳐 운영 화면까지 왔습니다. 사람이 보고 있지 않아도 이상을 알아챕니다." |

---

## 3. 화면 배치 (프로젝터 1920×1080 기준)

```
+-------------------------------+----------------------------------+
|  브라우저 창 A (왼쪽 50%)       |  브라우저 창 B (오른쪽 50%)        |
|  탭1 고객 예약 / 탭2 운영시스템  |  탭1 클라우드 흐름 (기본으로 띄움)  |
|  / 탭3 태블릿 POS               |  탭2~ AWS 콘솔 (장면 순서대로)     |
+-------------------------------+   Live Tail / EB 상태 / S3 /      |
|  터미널 (load_test, failover)  |   DynamoDB / SQS / Scheduler /    |
|                               |   Lambda 테스트 / ASG 활동 / 대시보드 |
+-------------------------------+----------------------------------+
```
- 창 B 탭1은 운영시스템 머리글 **"☁️ 클라우드 흐름"** 으로 연 다음, 탭을 끌어 창 B로 옮김 (로그인이 이어짐). 따로 열면 `front/2222`로 로그인.
- 시연 직전 흐름 창 **[비우기]** → 화면이 빈 상태에서 시작해야 변화가 잘 보임.
- 콘솔 증거를 본 뒤에는 **반드시 흐름 창 탭으로 돌아옴** (`Ctrl+1`).
- Windows: 창 A `Win+←`, 창 B `Win+→`, 터미널은 창 A 아래 1/3. 브라우저 확대 80~90%.
- 흐름 창의 각 칸에 마우스를 올리면 "콘솔: DynamoDB > 테이블 > golf-teetime-locks > 항목 탐색"처럼 **어디서 확인하는지** 나옴 (질문 받을 때 유용).
- 질문이 길어지면 흐름 창에서 스페이스바(일시정지)로 화면을 멈춰 두고 설명.

---

## 4. 구성별로 가능한 장면 (크레딧 절약)

| 장면 | 필요한 리소스 | 최소 구성(서버 1대)에서 |
|---|---|---|
| ① 캐시 | EB + RDS + golf-ops(Redis) | 가능 (AZ 번갈아 표시만 없음) |
| ② 동시 예약 | EB + RDS + DynamoDB + SQS + Lambda + SNS (+golf-ops NAT: VPC Lambda가 SNS 호출) | 가능 |
| ③ OCR | S3 + Lambda + Rekognition (+NAT) | 가능 |
| ④ DLQ | ②와 같음 | 가능 |
| ⑤ 배치 | EventBridge + Lambda | 가능 |
| ⑥ 장애 복구 | **EB 서버 2대 이상(AZ 2개)** | 불가 → 전체 구성 리허설 날 녹화 |
| ⑦ 관제 | CloudWatch 대시보드·경보 | 가능 |

- 흐름 창은 추가 비용 0 (이미 있는 RDS에 한 줄씩 기록, 6시간 지난 기록은 자동 삭제). 끄려면 환경 변수 `CLOUD_TRACE=false`.
- 서버리스(Lambda·SQS·SNS·DynamoDB·S3·Rekognition·EventBridge)는 시연 규모에서 거의 0원. 돈이 드는 건 **켜 둔 시간**(EC2·RDS·ALB) → 리허설은 짧게, 끝나면 `demo_down.sh`.
- Live Tail은 분당 과금(월 무료 분량 있음, [CloudWatch 요금](https://aws.amazon.com/cloudwatch/pricing/)). 장면 ② 동안만 켜고 바로 중지. 흐름 창이 있으니 Live Tail 없이 Lambda → 모니터링 → "CloudWatch 로그 보기"로 대신해도 됨.

---

## 5. 배포 시 주의 (흐름 창을 쓰려면)

이번 추가로 바뀐 것: 새 테이블 `cloud_events`, `app/cloudtrace.py`, API·Lambda 4종 코드, `frontend/cloud.html`. 이미 배포한 환경이면 세 가지를 다시 올립니다.
1. API: `bash deploy/eb/eb_setup.sh` (리셋 불필요, 배포 때 `initdb.sh`가 새 테이블만 만듦)
2. Lambda 4종: `bash deploy/scripts/build_lambda.sh` 후 4개 함수 코드 업데이트
3. 화면: `bash deploy/scripts/deploy_frontend.sh <웹 버킷> <CloudFront ID>`

확인: `https://<CF>/cloud.html` 로그인 → 고객 화면에서 [조회] 한 번 → 흐름 창에 `Redis 캐시 MISS` 줄이 뜨면 API 쪽 정상. 예약 1건 후 `λ booking_worker` 줄이 뜨면 Lambda 쪽 정상 (안 뜨면 Lambda가 예전 코드).

---

## 5-1. 12-10 실사용 보강 후 재배포 (한 번)

고객 예약 비밀번호·1인 한도·대기 예약·직원 작업 기록·마감 보고서(S3)가 추가되었습니다. 이미 배포한 Learner Lab 환경이면 CloudShell에서:
```bash
python3 deploy/aws/mini_deploy.py --code     # EB 새 버전 + Lambda 4종 (DB 리셋 불필요: 새 표·칸은 배포 때 자동 추가)
python3 deploy/aws/preflight.py              # 발표 준비 완료 확인
```
- 고객 API가 바뀌어 **슬라이드 LIVE 버튼(live.js)도 새 코드**여야 합니다 (`/present/`는 위 `--code`로 같이 올라감).
- 시연 고객 `010-1234-5678` / 비밀번호 `1234`는 배포 때 자동으로 만들어집니다 (이미 있으면 그대로).

## 6. 리허설·당일 체크리스트

**리허설 날(17일, 전체 구성)**
- [ ] `demo_up.sh` → EB 상태 녹색, 인스턴스 2대가 서로 다른 AZ
- [ ] 5장 확인(흐름 창에 API 줄과 Lambda 줄 모두 뜸)
- [ ] 2장 ①~⑦을 **타이머 켜고** 한 번 → 넘치는 장면은 멘트 줄이기
- [ ] 같은 흐름을 **화면 녹화(백업 영상)**, 특히 ⑥ 새 인스턴스 `InService`까지
- [ ] DLQ 메시지 비우기(SQS → 제거), 대시보드 기간 15분 저장
- [ ] `demo_down.sh`

**발표 30분 전**
- [ ] CloudShell에서 `python3 deploy/aws/preflight.py --ocr` → 마지막 줄 **발표 준비 완료** (읽기 전용 점검 17항목: Lab 세션, EB 상태와 실제 응답, AWS 부품 사용 여부, 화면·슬라이드, golf-ops, RDS, 비밀값, DynamoDB, SQS·DLQ, SNS 구독, S3·OCR 트리거, Lambda 4종·SQS 트리거, Scheduler, CloudWatch, Rekognition). FAIL 줄 아래 `->` 안내대로 고치고 다시 실행
- [ ] `demo_up.sh` 완료, 상태 녹색 (최소 구성이면 생략)
- [ ] Lambda 4종 테스트 1회씩 (콜드 스타트 제거) → ②가 2초 안에 확정되는지 1회 확인
- [ ] Redis `FLUSHDB` (①에서 MISS가 먼저 보이게)
- [ ] 3장대로 창·탭 배치, 터미널에 명령 입력만 해 둠
- [ ] 흐름 창 **[비우기]**
- [ ] 백업 영상 파일을 바탕화면에

---

## 7. 플랜 B

| 상황 | 대처 (말은 계속, 화면만 바꿈) |
|---|---|
| 흐름 창에 Lambda 줄이 2~3초 지나도 안 뜸 | VPC Lambda 콜드 스타트. "첫 실행은 몇 초 걸립니다" → 몇 초 기다림. 20초 넘으면 고객 화면 [수동 확정] |
| 흐름 창 머리글이 "연결 끊김" | 로그인 만료 → 새로 고침 후 `front/2222`. 그래도 안 되면 콘솔 화면만으로 진행 |
| OCR이 PARTIAL(주황) | `docs/sample_scorecard.png` 원본으로 다시 업로드 |
| DLQ가 오래 안 옴 | 재시도 간격(가시성 제한 시간) 때문. ⑦ 대시보드를 먼저 보여 주고 마지막에 다시 확인 |
| ⑥ 종료 직후 몇 건 오류 | 헬스 체크 주기(수 초) 동안의 요청. 설명하고 계속. 새 서버 복구 장면은 백업 영상 |
| 랩 세션 만료·네트워크 장애 | 백업 영상 재생 + 로컬 버전(`RUN_GUIDE.md`)으로 앱과 흐름 창 시연 (로컬은 부품 이름이 `잠금(로컬 메모리)`처럼 보임) |

![클라우드 흐름 창: DLQ와 배치](screenshots/10-cloud-flow-dlq-batch.png)

*캡처는 모의 AWS(moto + MariaDB + Redis)에서 찍은 것이라 "처리한 곳"이 `서버 vm (local)`, `Lambda lambda-emulator`로 보입니다. 실제 AWS에서는 `EC2 i-0abc… (us-east-1a)`, `Lambda golf-booking-worker`로 나옵니다.*

---

## 8. 백업 영상 만들기 (17일 리허설 때)

**도구**: OBS Studio (무료, obsproject.com). Windows 기본 Xbox Game Bar(`Win+Alt+R`)는 창 하나만 찍혀서 화면 분할 시연에는 맞지 않습니다. 편집은 Windows 11 기본 앱 **Clipchamp**.

**OBS 설정 (처음 한 번, 5분)**
1. 설치 후 첫 실행의 자동 구성 마법사: "녹화에 최적화" 선택
2. 설정 → 비디오: 기본·출력 해상도 **1920×1080**, FPS **30**
3. 설정 → 출력 → 녹화: 녹화 형식 **mp4**(또는 mkv로 녹화 후 파일 → "녹화 다시 정리"로 mp4 변환. mkv는 중간에 꺼져도 파일이 살아 있음), 저장 경로 바탕화면
4. 아래 "소스" + → **디스플레이 캡처**(발표할 모니터). 마이크는 "오디오 믹서"에 기본으로 잡힘 (말소리 크기 막대가 움직이는지 확인)
5. 녹화 전 Windows **방해 금지**(알림 끄기) 켜기, 카톡·메신저 종료

**녹화 방법: 장면별로 따로 찍기 (추천)**
- 2장 ①~⑦을 장면마다 [녹화 시작] → 멘트하며 시연 → [녹화 중지]. 실수하면 그 장면만 다시 찍으면 됨
- 시작 전마다 흐름 창은 그대로 두고(이전 기록이 남아 있어도 됨), ①을 찍기 전 한 번만 [비우기]
- ⑥ 서버 장애는 새 인스턴스가 `InService`가 될 때까지(3~5분) 녹화를 끄지 말고 계속 둠 → 편집에서 빨리 감기

**Clipchamp 편집 (20~30분)**
1. 새 비디오 → 장면 파일 ①~⑦을 순서대로 끌어 놓기
2. 기다리는 구간(DLQ 재시도 1분, Auto Scaling 새 서버 3~5분)은 잘라서 **속도 4~8배**, 그 위에 "실제 3분 → 8배속" 같은 텍스트
3. 장면 시작마다 제목 텍스트 1줄 (예: "② 동시 예약 10건 → DynamoDB → SQS → Lambda")
4. 내보내기 1080p → mp4. 목표 길이 6~7분 (발표에서 라이브가 막혔을 때 이 영상으로 바로 이어 가도록)

**주의**
- Learner Lab의 "AWS Details"(임시 키) 화면, CloudShell에서 키가 보이는 출력은 찍지 않기
- 콘솔 오른쪽 위 계정 ID는 보여도 괜찮지만 신경 쓰이면 편집에서 흐림 처리
- 발표 당일 영상 파일은 노트북 바탕화면 + USB/클라우드에 두 군데
