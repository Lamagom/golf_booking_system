# 연암 CC 골프장 운영시스템 + 예약 웹 (AWS 연계 기말 프로젝트)

Python 3.11 + FastAPI + SQLAlchemy + 순수 HTML/CSS/JS.
같은 코드가 로컬(SQLite)과 AWS(RDS MySQL + Secrets Manager)에서 그대로 동작합니다.

| Phase | 내용 | 상태 |
|---|---|---|
| 1 | 로컬 MVP (예약·취소·체크인·노쇼·통계·업로드·동시 예약 방지) | 완료 |
| 2 | Learner Lab 기본 인프라 (VPC, EC2, ALB, RDS MySQL, Secrets Manager, S3, CloudFront) | [docs/PHASE2_AWS_GUIDE.md](docs/PHASE2_AWS_GUIDE.md) |
| 3 | 4대 파이프라인 (Redis 캐시, DynamoDB 잠금+SQS+Lambda 확정, S3+Rekognition OCR, EventBridge 배치+CloudWatch) · 비용 절감 구성(NAT 게이트웨이·ElastiCache 없음, EC2가 NAT·Redis 겸용, `demo_up.sh`/`demo_down.sh`) | [docs/PHASE3_AWS_GUIDE.md](docs/PHASE3_AWS_GUIDE.md) |
| 4 | 5분 시연 대본, `load_test.py`, 다이어그램 설명, Q&A | [docs/PHASE4_DEMO_PACKAGE.md](docs/PHASE4_DEMO_PACKAGE.md) |
| **실행** | **내 PC에서 실행하는 방법 (Windows·Mac, 설치부터 시연 따라 하기까지)** | [docs/RUN_GUIDE.md](docs/RUN_GUIDE.md) |
| **배포** | **AWS 연동 전체를 한 가지 순서로 (처음 배포는 이것만 보면 됨)** | [docs/AWS_SETUP_STEP_BY_STEP.md](docs/AWS_SETUP_STEP_BY_STEP.md) |
| **발표** | 슬라이드 구성, 운영 규칙·요금표, 파이프라인, 서비스 18종 선택 이유, 시연 요약, Q&A | [docs/PRESENTATION_SUMMARY.md](docs/PRESENTATION_SUMMARY.md) |
| **최종** | **Elastic Beanstalk(ALB + Auto Scaling 2~4대, AZ 2개)로 API 확장, 장애 조치 시연, 공식 아이콘 다이어그램, 서비스 18종** | [docs/BEANSTALK_GUIDE.md](docs/BEANSTALK_GUIDE.md) |
| + | 실제 골프장 운영 방식(경남 창녕 힐마루CC 공개 정보 참고): 9홀 코스 4개(연·암·공·대) 동시 출발, 예약현황판, 체크인 시 락커·캐디·카트 배정, 그늘집 POS, 개인·일괄·1/N 정산, 일 마감 | 아래 "도메인 모델" |

![AWS 아키텍처](docs/architecture/golf-aws-architecture.png)

## 디렉토리 구조

```
golf-booking/
├── README.md
├── requirements.txt            # API(EC2/로컬) 의존성
├── init_db.py                  # DB 초기화 + 더미 데이터 (python init_db.py --reset)
├── load_test.py                # 동시 예약 충돌 시연 (Phase 4, 처리 서버 분포 표시)
├── failover_watch.py           # 장애 조치 시연: 0.5초마다 응답 서버(AZ) 표시
├── Procfile                    # Elastic Beanstalk 실행 명령 (uvicorn, nginx 뒤 127.0.0.1:8000)
├── .ebextensions/01-golf.config # Beanstalk 환경 속성·헬스 체크·롤링 배포·확장 기준·리더 전용 DB 초기화
├── .platform/nginx/conf.d/     # 업로드 크기 제한 (6MB)
├── app/
│   ├── main.py                 # FastAPI 라우터, 헬스체크, 캐시 헤더, 배치·상태 API
│   ├── config.py               # 환경설정, DB URL 결정 (DATABASE_URL > Secrets Manager > SQLite)
│   ├── database.py             # SQLAlchemy 엔진/세션 (SQLite ↔ MySQL, Lambda용 작은 풀)
│   ├── models.py               # 코스(연·암·공·대)·부·그린피·캐디·티타임·예약·팀원·전표·결제·일마감·스코어카드·알림
│   ├── schemas.py              # 요청 바디 검증 (API 전용)
│   ├── services.py             # 도메인 로직 (API와 Lambda 공용): 상태 전이, 선점, 비동기 확정, OCR, 배치, 통계
│   ├── cloudtrace.py           # 클라우드 흐름 창(cloud.html)용 단계 기록: API·Lambda가 RDS cloud_events에 한 줄씩
│   ├── settlement.py           # 정산 계산(개인·공동·1/N 충당)과 POS 메뉴 (순수 로직, Lambda 공용)
│   ├── frontdesk.py            # 예약현황판·통합 검색·팀 상세·도착·인원 변경·조인·티 이동·POS 전표·수납·영수증·일 마감 (API 전용)
│   ├── auth.py                 # 직원 로그인(HMAC 토큰)·권한(지배인/프런트/그늘집) (API 전용)
│   ├── passwords.py            # 직원 PIN 해시 (PBKDF2)
│   ├── phone.py                # 고객 휴대폰 번호 정규화·가리기 (고객 식별)
│   ├── customers.py            # 고객 예약 비밀번호·로그인 토큰·5회 잠금, 1인 예약 한도 (API 전용)
│   ├── waitlist.py             # 대기 예약: 취소 시 1순위 우선권(30분) + 문자, 만료 시 다음 순번 (API·Lambda 공용)
│   ├── instance.py             # 처리 서버 식별 (EC2 메타데이터: 인스턴스 ID·AZ → X-Served-By 헤더)
│   ├── seed.py                 # 기준정보 + 15일치 더미 운영 데이터
│   └── adapters/               # 로컬 구현 ↔ AWS 구현 (환경 변수로 선택)
│       ├── base.py             # 인터페이스 7종
│       ├── storage.py          # 로컬 디스크 ↔ S3 (Presigned POST/GET)
│       ├── lock.py             # 메모리 잠금 ↔ DynamoDB 조건부 쓰기
│       ├── cache.py            # 메모리 캐시 ↔ Redis (EC2 내, ElastiCache 호환)
│       ├── message_queue.py    # 메모리 큐(재시도·DLQ 흉내) ↔ SQS
│       ├── ocr.py              # 더미 ↔ Rekognition DetectText + 스코어카드 파서
│       ├── notifier.py         # 로그 ↔ SNS
│       └── metrics.py          # 로그 ↔ CloudWatch PutMetricData / EMF
├── lambdas/
│   ├── booking_worker.py       # SQS → RDS 확정 → SNS
│   ├── notify_worker.py        # SNS(고객 문자·CloudWatch 알람) → 알림 기록 '전달됨' (메일 없음)
│   ├── score_ocr_worker.py     # S3 → Rekognition → RDS → SNS
│   ├── batch_worker.py         # EventBridge → 티타임 오픈·리마인드·자동 노쇼
│   ├── common.py
│   └── requirements.txt        # Lambda 패키지용 (SQLAlchemy, PyMySQL, cryptography, redis)
├── frontend/
│   ├── index.html              # 운영시스템(메인): 예약현황판·프런트·POS·정산/마감·통계·시스템 탭
│   ├── booking.html            # 고객 예약 웹: 조회(캐시 표시)·예약(파이프라인 진행)·로그인·내 예약·대기 예약·스코어카드(S3 직접 업로드)
│   ├── pos.html                # 태블릿 POS (그늘집·식당): 락커 키패드 + 큰 메뉴 버튼
│   ├── cloud.html              # 클라우드 흐름 (시연용): 요청이 거치는 AWS 서비스 단계를 1초마다 실시간 표시
│   ├── admin.html              # 운영시스템(index.html)으로 이동
│   └── assets/ (config.js, app.js, style.css, sample_scorecard.png)
├── tests/
│   ├── smoke_test.py           # API 통합 검사 66개 (로컬·AWS 공용, 시연 직원 계정으로 로그인)
│   ├── test_ocr_parser.py      # Rekognition 응답 파서 단위 테스트
│   ├── aws_local_e2e.py        # 모의 AWS(moto)+Redis+MySQL에서 Lambda까지 통합 검증 (개발자용)
│   ├── multi_server_e2e.py     # 서버 2대 + ALB 흉내 프록시: 토큰 공유·분산·장애 조치 검증 (개발자용)
│   └── scorecard_fixture.py    # 시연용 카드 이미지·모의 Rekognition 응답 생성
├── deploy/
│   ├── eb/ (eb_setup.sh, eb.env.example, build_bundle.sh, initdb.sh, eb_cloudwatch.sh)   # Elastic Beanstalk
│   ├── ec2/ (user-data.sh, golf-api.service, redeploy.sh, setup_nat_redis.sh, golf-api.phase3.env.example)
│   ├── scripts/ (deploy_backend.sh, deploy_frontend.sh, build_lambda.sh)
│   └── aws/ (phase3_resources.sh, sns_to_lambda.sh, nat_instance_setup.sh, demo_up.sh, demo_down.sh, demo_common.sh, demo.env.example,
│             cloudwatch_setup.sh, lambda-env.example.json, s3-*.json, rds-secret-example.json,
│             mini_deploy.py · mini_teardown.py (Learner Lab 최소 구성), preflight.py (발표 전 점검, 읽기 전용), full_up.py (ALB 2대 전체 구성 ↔ 최소 구성), record_demo.py (시연 영상 자동 녹화))
└── docs/
    ├── RUN_GUIDE.md                  # 내 PC에서 실행하는 방법 (설치, 실행, 화면 사용법, 문제 해결)
    ├── AWS_SETUP_STEP_BY_STEP.md     # AWS 연동 전체를 한 가지 순서로 (처음 배포는 이것만)
    ├── PRESENTATION_SUMMARY.md       # 발표 정리 (슬라이드 구성, 요금표, 파이프라인, 시연 요약, Q&A)
    ├── screenshots/                  # 주요 화면 캡처 8장 (발표 자료용)
    ├── BEANSTALK_GUIDE.md            # 최종 구성 배포 (Learner Lab 단계별)
    ├── PHASE2_AWS_GUIDE.md · PHASE3_AWS_GUIDE.md · PHASE4_DEMO_PACKAGE.md
    ├── architecture/                 # 아키텍처 다이어그램 PNG·SVG + 생성 스크립트 (AWS 공식 아이콘)
    ├── sample_scorecard.png / .jpg   # 시연용 영문 스코어카드 (81타)
    └── events/                       # Lambda 콘솔 테스트 이벤트 JSON
```

## 도메인 모델 (골프장 ERP 구조 반영)

- 이름은 가상의 **연암 CC**이고, 코스 구성·요금은 **경남 창녕 힐마루CC**의 공개 정보를 따랐습니다 ([공개] / [추정] 표시는 `app/seed.py`)
- 코스: 힐마루CC처럼 36홀(18홀 2개, 각 파72)을 9홀 단위 4곳에서 동시 출발. 9홀 코스 이름은 **연·암·공·대**, 18홀 루트는 **연→암, 암→연, 공→대, 대→공**. 그린피는 연·암(회원제)이 공·대보다 1인 2만 원 비쌈 (연·암 = 공개 비회원 요금, 공·대 = 2만 원 낮음, 정회원 23,000원 정액은 코스 무관)
- 코스별 그린피 가감: 공개 자료가 없어 0 (`courses.green_fee_adjust`로 설정 가능)
- 부: 1부 06:00~07:59, 2부 11:30~13:29, 3부(야간) 17:30~18:59, **7분 간격** 티오프 (코스·부당 18/18/13팀, 하루 196팀)
- 비회원 1인 그린피 (주중/주말): 1부 정상·2부 프라임 **20.8/25.8만 [공개]**, 1부 새벽 18.8/23.8만, 2부 후반 19.8/24.8만, 3부 야간 15.8/19.8만 [추정]
- 4인 1팀 기준(최소 3인), 카트비 **10만/팀 [공개]**(매출), 캐디피 **14만/팀 [공개]**(현장 지급, 매출 제외)
- 회원 구분별 그린피: 비회원 100%, **정회원 2.3만 원 정액 [공개]**, 가족회원 50%, 지역주민 80% [추정]
- 매출 = 매출 전표 합계(그린피·카트비 + 식음료 + 프로숍·대여 + 위약금(노쇼 50%, 기한 지난 취소 10~30%)). 확정(CONFIRMED)은 예상 매출로 별도 집계

### 운영 흐름 (직원용 운영시스템 `index.html`)

직원은 먼저 로그인합니다. 시연 계정: `manager/1111` (지배인), `front/2222` (프런트), `pos/3333` (그늘집·식당).

| 단계 | 화면 | 내용 |
|---|---|---|
| 예약 | 예약현황판 (20초 자동 갱신) | 시간 × 4개 루트 격자. 칸 = 대표·인원·도착 수·캐디·카트·미정산·**조인 가능** 표시. 빈 칸 = 전화/현장 예약 (연락처, 팀원별 회원 구분과 그린피 미리 계산) |
| 찾기 | 상단 통합 검색 (`/`) | 이름 · 전화 뒷자리 · 락커 번호 · `#예약번호` → Enter로 팀 상세 바로 열기 |
| 내장 | 팀 상세 → 팀원별 [도착] 또는 [전원 도착 체크인] | 첫 도착 때 팀 내장 + **카트**(1~60)·**캐디**(당일 라운드 적은 순) 배정, 도착한 사람부터 **락커**(101번~) 배정. 그린피(회원 구분 적용)·카트비(1/N) 전표 자동 발행 (목록에서는 접어 둠) |
| 현장 변경 | 팀 상세 | 인원 추가(3→4) · **조인 손님**(다른 일행, 개별 정산) · 불참(4→3, 최소 3명) → 그린피·카트비 자동 재계산. **티 이동**: [티 이동] 후 현황판의 빈 칸 클릭 |
| 라운드 중 | 그늘집·식당 POS / 태블릿 POS(`pos.html`) | 락커 번호 → 메뉴 한 번 누르면 전표. "팀 공동"은 일행 수로 분배(조인 제외). 그늘집 직원은 본인 전표만 취소 |
| 퇴장 | 팀 상세 정산표 | 개인 결제(카드 승인번호·할부 / 현금영수증), 대표 일괄(일행 잔액), **1/N 분할(미납 일행끼리만)**, 미납자 각자 잔액 일괄을 섞어 사용. 개인·팀 **영수증 출력**. 팀 잔액 0이어야 퇴장 |
| 노쇼 | [노쇼] | 대표에게 위약금(그린피 50%) 전표, 미납이면 미수금. 지배인은 [노쇼 취소] 가능 |
| 예약 취소 | [예약 취소] / 고객 웹 | 주중 3일·주말 4일 전까지 무료, 이후 팀 그린피 10%·전날 20%·당일 30% 위약금 전표(공정위 표준약관). 지배인은 면제 가능 |
| 마감 | 정산·일마감 (지배인) | 분류·영업장·결제수단별 합계, 라운드 중 팀, 미수금 → **일 마감** 후 그 영업일 전표·수납 잠금 (지배인은 마감 취소 후 수정·재마감) |

권한: 지배인 = 전체 + 결제 취소(환불)·퇴장 취소·노쇼 취소·위약금 면제·일 마감/마감 취소·티 오픈·배치·통계 / 프런트 = 예약·도착·인원·이동·수납·영수증 / 그늘집 = 현황판·검색·전표.
단축키: `/`·`F2` 검색, `Alt+1~6` 탭, `Esc` 닫기, 팀 상세에서 `F4` 체크인 · `F8` 대표 결제 · `F9` 1/N, `?` 도움말.

캐디피(팀당 14만)는 캐디에게 현장 현금 지급이라 매출·정산에서 제외하고 안내만 표시합니다.

### 상태 전이

```
AVAILABLE ──예약요청──▶ LOCKED ──확정──▶ CONFIRMED ──체크인──▶ CHECKED_IN ──라운드 완료──▶ COMPLETED
    ▲                     │                  │  └──노쇼──▶ NO_SHOW
    └──신청취소 / 5분 만료─┘                  │
    └──────────────────예약 취소──────────────┘   (예약은 CANCELLED, 티타임은 AVAILABLE로 재판매)
```

허용되지 않은 전이(예: CONFIRMED → COMPLETED)는 409로 거부됩니다.
직원 실수 되돌리기(일 마감 전): CHECKED_IN → CONFIRMED(내장 취소), COMPLETED → CHECKED_IN(퇴장 취소, 지배인), NO_SHOW → CONFIRMED(노쇼 취소, 지배인).

### 예약 흐름 (동시 예약 방지 + 비동기 확정)

1. **선점 잠금**: `hold:tee_time:{id}` 키를 조건부 쓰기로 획득 (로컬 메모리 / AWS DynamoDB, TTL = 5분)
2. **DB 2차 방어**: `UPDATE ... WHERE status='AVAILABLE' AND version=?` 로 LOCKED 전환 + 예약 생성 → **202 응답**
3. **확정 요청**: `booking.requested` 메시지 발행 (로컬 큐 / SQS)
4. **워커 확정**: LOCKED → CONFIRMED, 잠금 해제, 확정 알림 (로컬 워커 스레드 / Lambda booking_worker → SNS)
5. 실패 시 3회 재시도 후 DLQ, 확정되지 못한 LOCKED는 5분 뒤 자동 반환

같은 티타임에 30건 동시 요청 시 1건만 성공합니다 (smoke_test, load_test로 확인).

## 로컬 실행

> 자세한 단계별 설명(설치, 화면 사용법, 10분 따라 하기, 문제 해결): [docs/RUN_GUIDE.md](docs/RUN_GUIDE.md)

**Windows (PowerShell)**

```powershell
cd golf-booking
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1        # 실행 정책 오류 시: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
python init_db.py --reset
uvicorn app.main:app --reload
```

**Mac (터미널)**

```bash
cd golf-booking
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python init_db.py --reset
uvicorn app.main:app --reload
```

- 운영시스템(직원, 메인): http://127.0.0.1:8000/  (로그인 `front` / `2222`, 지배인 `manager` / `1111`)
- 태블릿 POS (그늘집·식당): http://127.0.0.1:8000/pos.html  (`pos` / `3333`)
- 클라우드 흐름 (시연용): http://127.0.0.1:8000/cloud.html  (`front` / `2222`, 발표 대본 `docs/DEMO_10MIN_LIVE.md`)
- 고객 예약 웹: http://127.0.0.1:8000/booking.html  (`admin.html`은 운영시스템으로 이동)
- API 문서(Swagger): http://127.0.0.1:8000/docs
- 자동 검증 (서버 켜 둔 채 새 터미널): `python tests/smoke_test.py` (66개), `python load_test.py` (동시 예약 시연)
- 시연용 고객: `010-1234-5678` / 예약 비밀번호 `1234` (더미 예약이 들어 있음). 고객은 이메일 없이 이름·휴대폰 번호 + 숫자 4자리 비밀번호로 예약·조회하고(5번 틀리면 10분 잠금), 알림은 문자 형식으로 기록됩니다. 1인 한도(같은 날 1팀·주말 월 2팀·남은 예약 4팀), 대기 예약(취소 시 1순위에게 30분 우선권)
- 더미 데이터는 실행한 날 기준 -7일 ~ +7일. 며칠 뒤 시연하면 `python init_db.py --reset`으로 다시 만드세요.

## 브라우저 검증 체크리스트 (Phase 1)

1. **티타임 조회**: 고객 예약 웹에서 내일 날짜 조회 → 1·2·3부 × 4개 루트(연→암, 암→연, 공→대, 대→공) 그리드, 7분 간격(06:00, 06:07…), 부·시간대별 그린피 차이가 보이고, 주말 날짜를 고르면 요금이 올라간다.
2. **예약 → 비동기 확정 (LOCKED → CONFIRMED)**: 티타임 선택 → 이름·휴대폰 번호·예약 비밀번호 입력 → [예약 신청] 시 선점·LOCKED·큐 전송·워커 확정·알림 5단계가 차례로 ✅가 되고, 운영시스템 시스템 탭 알림 기록에 확정 문자가 "전달됨"으로 찍힌다. 터미널에서 `python load_test.py`를 실행하면 10건 중 1건만 성공한다.
3. **내 예약 / 취소 / 스코어카드**: `010-1234-5678` / `1234`로 로그인해 내 예약 조회 → 미래 예약 [취소] → 해당 티타임이 다시 "예약 가능"이 된다. 스코어카드 이미지 업로드 시 18홀 스코어표와 총타수가 표시된다.
4. **프런트·POS·정산**: `front/2222`로 로그인 → 빈 칸 클릭해 전화 예약(대표 정회원) → 팀 상세에서 대표만 [도착] (락커 1개, 팀 내장) → 나머지 [도착] → `/` 검색에 락커 번호 입력해 팀 찾기 → `pos.html`(pos/3333)에서 락커 번호 + 메뉴 → 팀 상세에서 1명 개인 결제(카드 3개월) → [1/N 분할] 시 **이미 낸 사람은 빠지고** 미납자끼리 나눔 → 🧾 개인 영수증 → [퇴장]. 잔액이 있을 때 [퇴장]은 거부된다.
   현장 변경: 3인 팀에 [조인] 손님 추가 → 카트비 1/4로 재계산, 대표 일괄 결제에서 조인 손님 제외. [티 이동] → 빈 칸 클릭 → 원래 티는 다시 빈 티.
5. **일 마감·티타임 오픈**: 정산·일마감 탭에서 분류·결제수단별 합계와 미수금 확인, 라운드 중 팀이 없는 날짜는 [일 마감] 후 전표 추가가 막힌다. 매출통계·티오픈 탭에서 더미 범위 밖 날짜로 [티타임 오픈 생성] → 196팀, 다시 누르면 0팀(중복 방지).

## 주요 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | /api/health | 헬스체크 (DB 연결 포함, ALB 대상 그룹용) |
| GET | /api/meta | 코스·부·그린피 규칙·운영 정책 |
| GET | /api/tee-times?play_date=&course_id=&part_no= | 티타임 조회 |
| POST | /api/reservations | 예약 요청 → 202 (선점 + LOCKED + 확정 메시지 발행) |
| GET | /api/reservations/{id}?phone= | 예약 상태 조회 (확정 진행 폴링) |
| POST | /api/reservations/{id}/confirm | 수동 확정 (워커 장애 시 대체 경로) |
| POST | /api/reservations/{id}/cancel | 고객 취소 (body: phone) |
| GET | /api/reservations?phone= | 내 예약 |
| POST | /api/scorecards/upload-url | Presigned 업로드 URL 발급 (S3 직접 업로드) |
| GET | /api/scorecards/{id}?phone= | OCR 진행 상태 조회 |
| POST | /api/scorecards (multipart) | 서버 경유 업로드 (호환용) |
| GET | /api/scorecards?phone= | 내 스코어카드 |
| POST | /api/admin/tee-times/open | 티타임 오픈 (날짜, 코스, 부) |
| GET | /api/admin/reservations?play_date=&status= | 예약 현황 |
| POST | /api/admin/reservations/{id}/check-in · complete · no-show · cancel | 프런트 처리 (체크인 = 락커·카트·캐디 배정 + 전표, 퇴장 = 잔액 0 필요) |
| GET | /api/admin/tee-sheet?play_date= | 예약현황판 (시간 × 루트, 팀 요약) |
| GET | /api/admin/reservations/{id}/detail | 팀 상세: 팀원·락커·캐디·카트·전표·결제·개인별 정산표 |
| POST | /api/admin/login · GET /api/admin/me | 직원 로그인 → Bearer 토큰 (이후 /api/admin/* 모두 필요) |
| GET | /api/admin/search?q=&play_date= | 통합 검색: 이름 · 전화 뒷자리 · 락커 · #예약번호 |
| POST | /api/admin/reservations | 전화·현장 예약 (연락처 선택, member_types) |
| POST | /api/admin/reservations/{id}/move | 티 이동 (빈 티로, 원래 티 재판매) |
| PUT | /api/admin/reservations/{id}/members/{member_id} | 팀원 이름·연락처·회원 구분·조인 수정 (그린피 재계산) |
| POST · DELETE | /api/admin/reservations/{id}/members[/{member_id}] | 인원 추가·조인 등록 / 불참 처리 (그린피·카트비 재계산) |
| POST | /api/admin/reservations/{id}/members/{member_id}/arrive | 팀원 개별 도착 (첫 도착 = 팀 체크인, 락커 배정) |
| GET | /api/admin/reservations/{id}/receipt?member_id= | 개인·팀 영수증 데이터 |
| POST | /api/admin/reservations/{id}/assign | 캐디·카트 수동 배정 |
| GET | /api/admin/caddies?play_date= | 캐디 배정 현황 |
| GET | /api/admin/lockers/{no}?play_date= | POS: 락커 번호 → 내장객 |
| POST | /api/admin/reservations/{id}/charges · /api/admin/charges/{id}/void | POS 전표 추가·취소 (member_id 없으면 팀 공동) |
| POST | /api/admin/reservations/{id}/payments · /payments/split · /api/admin/payments/{id}/void | 개인·대표 일괄(카드 승인번호·할부, 현금영수증), 1/N 분할(미납자끼리, mode=own은 각자 잔액), 결제 취소(지배인) |
| GET | /api/admin/settlement/daily?play_date= · POST /api/admin/settlement/close | 일 정산, 일 마감 |
| GET | /api/admin/stats?date_from=&date_to= | 코스·부·날짜별 매출 통계 |
| GET | /api/admin/notifications | 알림 발송 로그 (RDS) |
| GET | /api/admin/system | 파이프라인 상태 (어댑터, 큐/DLQ, 캐시 히트율, 지표) |
| POST | /api/admin/batch/{task} | 배치 수동 실행 (open_tee_times, remind_tomorrow, auto_no_show, release_holds, all) |

## 환경변수

| 이름 | 기본값 | 설명 |
|---|---|---|
| DATABASE_URL | (없음) | 직접 지정 시 최우선 |
| DB_SECRET_ID | (없음) | 지정 시 Secrets Manager에서 RDS 접속 정보 로드 |
| DB_NAME / DB_HOST | golfdb / (없음) | 시크릿에 값이 없을 때 보완 |
| AWS_REGION | us-east-1 | Secrets Manager 리전 |
| CORS_ORIGINS | * | 허용 출처 (쉼표 구분) |
| SERVE_FRONTEND | true | AWS에서는 false (S3+CloudFront가 서빙) |
| SEED_ON_STARTUP | true | 시작 시 테이블·더미 데이터 생성. Beanstalk는 false (리더 1대만 `deploy/eb/initdb.sh`) |
| APP_ENV | local | `aws`면 EC2 메타데이터로 처리 서버(인스턴스·AZ) 표시 |
| STORAGE / LOCK / CACHE / QUEUE / OCR / NOTIFIER / METRICS_BACKEND | local·dummy | AWS: s3 / dynamodb / redis / sqs / rekognition / sns / cloudwatch(EC2)·emf(Lambda) |
| S3_BUCKET, LOCK_TABLE, REDIS_URL, SQS_QUEUE_URL, SQS_DLQ_URL, SNS_TOPIC_ARN | — | AWS 리소스 (deploy/ec2/golf-api.phase3.env.example) |
| TEE_TIME_CACHE_TTL | 30 | 티타임 목록 캐시(초) |
| OPEN_DAYS_AHEAD / NO_SHOW_GRACE_MINUTES | 14 / 30 | 배치: 정기 오픈 범위, 자동 노쇼 유예 |
| ALLOW_FAILURE_INJECTION | true | 예약자명 `DLQ-TEST`면 워커가 일부러 실패 (DLQ 시연) |
| UPLOAD_DIR | ./uploads | 로컬 스토리지 저장 위치 |
| HOLD_MINUTES | 5 | LOCKED 유지 시간 |
| CANCEL_FREE_DAYS_WEEKDAY / _WEEKEND | 3 / 4 | 무료 취소 기한(이용일 며칠 전까지). 이후 위약금 10%·전날 20%·당일 30% |
| CLUB_NAME / CLUB_NAME_EN | 연암 CC / Yeonam CC | 화면·알림 문구 |
| CART_COUNT / LOCKER_START | 60 / 101 | 카트 대수, 당일 락커 시작 번호 |
| STAFF_AUTH | true | 운영 API 직원 로그인 필수 (false면 로그인 없이 지배인으로 동작, 개발용) |
| AUTH_SECRET | (실행마다 임의값) | 토큰 서명 키. EC2 1대 구성에서는 고정값 지정 (`openssl rand -hex 32`), 없으면 재시작 시 재로그인 |
| AUTH_SECRET_PARAM | (없음) | 서명 키를 Parameter Store(SecureString)에서 읽음. 서버 여러 대가 같은 키 사용 (Beanstalk: `/golf/auth-secret`) |
| AUTH_TTL_HOURS | 12 | 로그인 유지 시간 |
| DEMO_STAFF | manager:김지배:MANAGER:1111,front:… | 시연 직원 계정 (아이디:이름:권한:PIN). 없는 계정만 등록 |
| DEMO_MODE | true | 당일 외 체크인/노쇼 허용 (시연용) |
