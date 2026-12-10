# AWS 연동 가이드: 처음부터 끝까지 한 가지 순서로

이 문서 하나만 위에서 아래로 따라 하면 연암 CC 운영시스템이 AWS Academy Learner Lab에 올라갑니다.
예전 문서(`PHASE2_AWS_GUIDE.md`, `PHASE3_AWS_GUIDE.md`, `BEANSTALK_GUIDE.md`)의 내용을 최종 구성 기준으로 합쳤습니다. 세부 화면 설명이 더 필요할 때만 그 문서를 참고하세요.

- 최종 구성: **CloudFront + S3(화면) / Elastic Beanstalk(ALB + Auto Scaling 2~4대, AZ 2개)(API) / RDS MySQL(원장) / DynamoDB·SQS·Lambda 4종·SNS·S3·Rekognition·EventBridge(서버리스) / CloudWatch(관제)**
- 사용 서비스 18종: CloudFront, S3, Elastic Beanstalk, EC2, ELB(ALB), Auto Scaling, VPC, RDS, DynamoDB, SQS, Lambda, SNS, EventBridge, Rekognition, Secrets Manager, Systems Manager Parameter Store, IAM, CloudWatch
- 예상 소요: 처음 한 번 **2~3시간** (기다리는 시간 포함). 이후 매일은 켜기 10분, 끄기 3분.
- 예상 비용: 켜 둔 동안 **시간당 약 $0.10**. 끄면 거의 0.

![아키텍처](architecture/golf-aws-architecture.png)

---

## 목차

| 단계 | 할 일 | 방법 | 걸리는 시간 |
|---|---|---|---|
| 0 | 원리 이해: 코드가 AWS에 어떻게 붙는가 | 읽기 | 10분 |
| 1 | Learner Lab 시작, CloudShell 준비 | 콘솔 | 5분 |
| 2 | VPC (네트워크) | 콘솔 | 5분 |
| 3 | 보안 그룹 `golf-rds-sg` | 콘솔 | 2분 |
| 4 | RDS MySQL (데이터베이스) | 콘솔 | 15분 (대기 10분) |
| 5 | Secrets Manager (DB 비밀번호 보관) | 콘솔 | 3분 |
| 6 | S3 버킷 2개 + 화면 업로드 | CloudShell | 3분 |
| 7 | CloudFront (HTTPS 주소) | 콘솔 | 10분 (대기 5분) |
| 8 | golf-ops EC2 (NAT + Redis) + 라우팅 | 콘솔 + CloudShell | 10분 |
| 9 | DynamoDB·SQS·SNS·스코어카드 S3 | CloudShell 스크립트 | 2분 |
| 10 | Lambda 4종 + 트리거 4개 | CloudShell + 콘솔 | 30분 |
| 11 | Elastic Beanstalk (API 서버 2대) | CloudShell 스크립트 | 15분 (대기 10분) |
| 12 | CloudFront에 API 연결 | 콘솔 | 10분 (대기 5분) |
| 13 | CloudWatch 대시보드·알람 | CloudShell 스크립트 | 2분 |
| 14 | 최종 확인 체크리스트 | 브라우저 + CloudShell | 15분 |
| 15 | 매일 켜기·끄기, 비용 | CloudShell 스크립트 | - |
| 16 | 시연 리허설 (장애 조치 포함) | - | - |
| 17 | 문제 해결 | - | - |
| 18 | 학기 끝 정리 | 콘솔 | 20분 |

### 값 기록표 (진행하면서 채우세요)

중간에 나오는 ID·주소를 다음 단계에서 다시 씁니다. 메모장에 이 표를 복사해 두고 채우면 편합니다.

| 이름 | 어디서 나오나 | 예시 | 내 값 |
|---|---|---|---|
| 학번 (버킷 이름용) | 본인 | `20231234` | |
| VPC ID | 2단계 | `vpc-0abc...` | |
| 퍼블릭 서브넷 A / B ID | 2단계 | `subnet-0aaa..., subnet-0bbb...` | |
| `golf-rds-sg` ID | 3단계 | `sg-0rds...` | |
| RDS 엔드포인트 | 4단계 | `golf-db.xxxx.us-east-1.rds.amazonaws.com` | |
| CloudFront 도메인 / 배포 ID | 7단계 | `d1234abcd.cloudfront.net` / `E1ABCDEF...` | |
| golf-ops 인스턴스 ID / 보안 그룹 ID | 8단계 | `i-0ops...` / `sg-0ops...` | |
| Redis 주소 (`REDIS_URL`) | 8단계 출력 | `redis://:비밀번호@10.0.1.23:6379/0` | |
| SQS 큐 URL / DLQ URL | 9단계 출력 | `https://sqs.us-east-1.amazonaws.com/1234.../golf-booking-queue` | |
| SNS 주제 ARN 2개 | 9단계 출력 | `arn:aws:sns:us-east-1:1234...:golf-notifications` / `...:golf-alerts` | |
| Beanstalk 주소 (CNAME) | 11단계 | `yeonam-golf-20231234.us-east-1.elasticbeanstalk.com` | |

---

## 0단계. 원리: 같은 코드가 어떻게 로컬과 AWS에서 모두 도나

### 0-1. 어댑터 구조 (가장 중요한 설계)

이 앱은 AWS 기능을 직접 부르지 않고 **어댑터**(교체 가능한 부품)를 거쳐 부릅니다. 어떤 부품을 쓸지는 **환경 변수**가 정합니다. 그래서 코드 한 줄 안 바꾸고 로컬(내 컴퓨터)과 AWS가 같은 코드로 돌아갑니다.

| 기능 | 로컬 (내 PC) | AWS | 환경 변수 | 코드 위치 |
|---|---|---|---|---|
| 원장 DB | SQLite 파일 | **RDS MySQL** (접속 정보는 **Secrets Manager**) | `DB_SECRET_ID` | `app/config.py`, `app/database.py` |
| 티타임 조회 캐시 | 메모리 | **Redis** (golf-ops EC2) | `CACHE_BACKEND=redis`, `REDIS_URL` | `app/adapters/cache.py` |
| 티타임 선점 잠금 | 메모리 | **DynamoDB** 조건부 쓰기 | `LOCK_BACKEND=dynamodb`, `LOCK_TABLE` | `app/adapters/lock.py` |
| 확정 요청 큐 | 메모리 큐 | **SQS** (+ DLQ) | `QUEUE_BACKEND=sqs`, `SQS_QUEUE_URL` | `app/adapters/message_queue.py` |
| 스코어카드 저장 | 로컬 폴더 | **S3** (Presigned POST) | `STORAGE_BACKEND=s3`, `S3_BUCKET` | `app/adapters/storage.py` |
| 스코어카드 글자 인식 | 더미 | **Rekognition** DetectText | `OCR_BACKEND=rekognition` | `app/adapters/ocr.py` |
| 고객 문자·운영 알람 | 로그 기록 | **SNS** → Lambda notify_worker | `NOTIFIER_BACKEND=sns`, `SNS_TOPIC_ARN` | `app/adapters/notifier.py` |
| 지표 | 로그 | **CloudWatch** (API는 PutMetricData, Lambda는 EMF) | `METRICS_BACKEND=cloudwatch` / `emf` | `app/adapters/metrics.py` |
| 직원 로그인 서명 키 | 자동 생성 | **Parameter Store** `/golf/auth-secret` | `AUTH_SECRET_PARAM` | `app/auth.py` |

> 확인 방법: 운영시스템 → **시스템(AWS) 탭**의 "파이프라인 상태"에 지금 쓰는 부품이 보입니다. 로컬은 전부 `local`, AWS 배포 후에는 `dynamodb`, `sqs`, `s3`, `rekognition`, `sns`, `redis`, `cloudwatch`로 바뀌어야 합니다.

### 0-2. 요청이 흐르는 길 4가지

```
① 화면 열기      브라우저 → CloudFront → S3 웹 버킷 (index.html, booking.html, pos.html)
② API 호출       브라우저 → CloudFront(/api/*) → ALB → EC2 2대 중 하나 (Elastic Beanstalk)
                   └ 조회: Redis 캐시 HIT면 바로 응답, MISS면 RDS 읽고 캐시에 저장
③ 예약 (비동기)   EC2 → DynamoDB 선점(1명만 성공) → RDS에 LOCKED 저장 → SQS에 확정 요청 → 202 응답
                   SQS → Lambda booking_worker → RDS CONFIRMED → SNS 발행 → Lambda notify_worker → 알림 기록 "전달됨"
                   (3번 실패하면 DLQ로 격리 → CloudWatch 알람 → SNS golf-alerts → notify_worker가 운영 알람 기록)
④ 이벤트·배치     브라우저 → S3 스코어카드 버킷(직접 업로드) → Lambda score_ocr_worker → Rekognition → RDS 점수 → SNS
                   EventBridge Scheduler → Lambda batch_worker → 티타임 오픈 / 전날 리마인드 / 자동 노쇼
```

### 0-3. 네트워크 배치 (왜 이렇게 놓았나)

| 위치 | 무엇 | 이유 |
|---|---|---|
| 퍼블릭 서브넷 A·B | ALB, API 서버(EC2 2대, AZ마다 1대), golf-ops EC2 | ALB는 인터넷에서 받아야 하고, API 서버는 NAT 없이 AWS API를 불러야 함. 단, API 서버는 **ALB에서 오는 요청만** 받음 |
| 프라이빗 서브넷 A·B | RDS, Lambda 4종 | 인터넷에서 직접 닿지 않음 |
| golf-ops EC2 | NAT 인스턴스 + Redis | 프라이빗 Lambda가 SNS·Rekognition·SQS를 부르려면 인터넷 출구가 필요. NAT 게이트웨이(시간당 약 $0.045)·ElastiCache 대신 t3.micro 1대로 해결 |
| S3·DynamoDB 게이트웨이 엔드포인트 | VPC → S3·DynamoDB 직통 | 무료. 이 트래픽은 NAT를 안 거침 |

### 0-4. Learner Lab 제약과 이 구성의 대응

| 제약 | 대응 |
|---|---|
| 리전은 us-east-1, us-west-2만 | 전부 **us-east-1** |
| IAM 역할을 새로 만들 수 없음 | 모든 서비스 역할 = **LabRole**, EC2 인스턴스 프로파일 = **LabInstanceProfile** (스크립트가 자동 지정) |
| RDS Multi-AZ 불가 | RDS는 단일 AZ. 대신 API 서버 계층을 AZ 2개로 분산 |
| 세션 약 4시간, 끝나면 EC2 정지 | 작업 끝에 `demo_down.sh`로 정리, 다음에 `demo_up.sh`로 복구 |
| SNS 문자(SMS)는 샌드박스·제한 | 메일·문자 구독 없이 **SNS → Lambda notify_worker**로 전달을 기록 (실제 문자는 대행사 API를 이 Lambda에 붙이면 됨) |

---

## 1단계. Learner Lab 시작 + CloudShell 준비

1. AWS Academy → 과목 → **Modules → Launch AWS Academy Learner Lab** → **Start Lab**.
2. 왼쪽 위 `AWS ●`가 **초록색**이 되면 **AWS**를 눌러 콘솔을 엽니다.
3. 콘솔 오른쪽 위 리전이 **미국 동부(버지니아 북부) us-east-1**인지 확인합니다. 아니면 바꿉니다. **모든 단계에서 이 리전이어야 합니다.**
4. 콘솔 위쪽 검색창 옆 **`>_` (CloudShell)** 아이콘을 누릅니다. 아래에 터미널이 열립니다.
5. CloudShell 오른쪽 위 **작업(Actions) → 파일 업로드(Upload file)** → `golf-booking.zip` 선택.
6. 압축을 풀고 폴더로 들어갑니다. **이후 모든 CloudShell 명령은 이 폴더에서 실행합니다.**
   ```bash
   unzip -o golf-booking.zip && cd golf-booking
   SID=20231234          # ← 본인 학번 (버킷 이름이 전 세계에서 겹치지 않게)
   ```
   > CloudShell을 새로 열면 `SID` 값과 현재 폴더가 사라집니다. 다시 `cd golf-booking` 하고 `SID=...`를 입력하세요. 업로드한 파일은 남아 있습니다.

---

## 2단계. VPC (네트워크)

**무엇을 만드나**: 이 프로젝트 전용 사설 네트워크. AZ 2개에 퍼블릭 서브넷 2개, 프라이빗 서브넷 2개.

1. 콘솔 검색창에 **VPC** → **VPC 생성**.
2. **VPC 등(VPC and more)** 선택 후 입력:
   - 이름 태그 자동 생성: `golf`
   - IPv4 CIDR: `10.0.0.0/16`
   - 가용 영역(AZ) 수: **2**
   - 퍼블릭 서브넷 수: **2**, 프라이빗 서브넷 수: **2**
   - NAT 게이트웨이: **없음** (비용 절약, 8단계의 golf-ops가 대신함)
   - VPC 엔드포인트: **S3 게이트웨이**
   - DNS 호스트 이름 활성화, DNS 확인 활성화: 둘 다 체크
3. **VPC 생성** → 완료되면 **VPC 보기**.
4. 왼쪽 **서브넷** → 이름에 `public1`이 들어간 서브넷 선택 → **작업 → 서브넷 설정 편집** → **퍼블릭 IPv4 주소 자동 할당 활성화** 체크 → 저장. `public2`도 똑같이.
5. 값 기록표에 **VPC ID**, **퍼블릭 서브넷 2개 ID**(`golf-subnet-public1-us-east-1a`, `golf-subnet-public2-us-east-1b`)를 적습니다.

**확인**: 서브넷 목록에 `golf-subnet-public1/2`, `golf-subnet-private1/2` 4개가 있고, 퍼블릭 2개는 서로 다른 AZ(1a, 1b).

---

## 3단계. 보안 그룹 `golf-rds-sg`

**무엇을 만드나**: RDS에 붙일 방화벽. 지금은 **규칙 없이** 만들고, 나중에 스크립트가 "API 서버만", "Lambda만" 3306을 열어 줍니다.

1. VPC → 왼쪽 **보안 그룹** → **보안 그룹 생성**.
2. 이름 `golf-rds-sg`, 설명 `RDS MySQL`, VPC **golf-vpc** 선택.
3. 인바운드 규칙: **비워 둠**. 아웃바운드: 기본값.
4. 생성 → **보안 그룹 ID**를 기록표에 적습니다.

---

## 4단계. RDS MySQL (예약·정산 원장)

**무엇을 만드나**: 예약·팀원·전표·결제·일 마감이 저장되는 관계형 DB. 프라이빗 서브넷에 두어 인터넷에서 닿지 않습니다.

### 4-1. DB 서브넷 그룹
1. 콘솔 검색창 **RDS** → 왼쪽 **서브넷 그룹** → **DB 서브넷 그룹 생성**.
2. 이름 `golf-db-subnet`, VPC **golf-vpc**, 가용 영역 **us-east-1a, us-east-1b**, 서브넷은 **프라이빗 서브넷 2개**(10.0.128.0/20, 10.0.144.0/20 처럼 `private`인 것) → 생성.

### 4-2. 데이터베이스
1. RDS → **데이터베이스 생성** → **표준 생성** → 엔진 **MySQL**, 버전 8.0.x.
2. 템플릿: **프리 티어** (없으면 **개발/테스트**).
3. 설정:
   - DB 인스턴스 식별자 `golf-db`
   - 마스터 사용자 이름 `admin`
   - 자격 증명 관리: **자체 관리** → 비밀번호 직접 입력 (꼭 메모)
4. 인스턴스 구성: **db.t3.micro**.
5. 스토리지: gp2 20GB, **스토리지 자동 조정 해제**.
6. 가용성: **단일 AZ** (Learner Lab은 Multi-AZ 불가).
7. 연결:
   - VPC **golf-vpc**, DB 서브넷 그룹 **golf-db-subnet**
   - 퍼블릭 액세스 **아니요**
   - 보안 그룹: 기존 → **golf-rds-sg** 선택, `default`는 X로 제거
8. 모니터링: Performance Insights **끔**, 향상된 모니터링 **해제**.
9. **추가 구성** 펼치기 → 초기 데이터베이스 이름 **`golfdb`** (꼭 입력), 백업 보존 1일.
10. **데이터베이스 생성** → 상태가 **사용 가능**이 될 때까지 5~10분 기다립니다. 그동안 5~7단계를 먼저 해도 됩니다.
11. `golf-db` 클릭 → **연결 & 보안** 탭의 **엔드포인트**를 기록표에 적습니다.

> 테이블은 직접 만들 필요가 없습니다. 11단계에서 Elastic Beanstalk가 배포될 때 `deploy/eb/initdb.sh`가 서버 **한 대에서만** 테이블, 더미 데이터(오늘 기준 -7~+7일), 직원 계정을 만듭니다.

---

## 5단계. Secrets Manager (DB 비밀번호 보관)

**무엇을 만드나**: DB 주소·아이디·비밀번호를 담는 금고. 코드와 설정 파일에 비밀번호를 두지 않고, 서버와 Lambda가 실행할 때 여기서 읽습니다 (`DB_SECRET_ID=golf/rds/mysql`).

1. 콘솔 검색창 **Secrets Manager** → **새 보안 암호 저장**.
2. 유형: **Amazon RDS 데이터베이스에 대한 자격 증명**.
3. 사용자 이름 `admin`, 비밀번호 = 4단계에서 정한 것, 데이터베이스 = **golf-db** 선택 → 다음.
4. 보안 암호 이름 **`golf/rds/mysql`** (정확히) → 다음 → 자동 교체 **끔** → 저장.
5. 만든 보안 암호 → **보안 암호 값 검색** → `host`, `port`, `username`, `password`가 보이면 정상. (형식 예: `deploy/aws/rds-secret-example.json`)

> `host`가 없다면 11단계 `eb.env`의 `DB_HOST`에 RDS 엔드포인트를 적고, Lambda 환경 변수에도 `DB_HOST`를 추가하세요.

---

## 6단계. S3 버킷 2개 + 화면 업로드

**무엇을 만드나**:
- `golf-web-<학번>`: 화면 파일(HTML·JS·CSS). 비공개로 두고 CloudFront만 읽게 합니다.
- `golf-deploy-<학번>`: Lambda 패키지와 Beanstalk 코드 묶음을 올려 두는 창고.

CloudShell에서:
```bash
aws s3 mb s3://golf-web-$SID
aws s3 mb s3://golf-deploy-$SID
bash deploy/scripts/deploy_frontend.sh golf-web-$SID      # frontend/ 폴더 전체 업로드
```
**확인**: S3 콘솔에서 `golf-web-<학번>`에 `index.html`, `booking.html`, `pos.html`, `assets/`가 보임. 버킷의 **퍼블릭 액세스 차단**은 켜진 그대로 둡니다.

---

## 7단계. CloudFront (사용자가 접속할 HTTPS 주소)

**무엇을 만드나**: 전 세계 캐시 + HTTPS 주소 하나. 지금은 화면(S3)만 연결하고, API는 12단계에서 같은 주소의 `/api/*`로 붙입니다. 화면과 API가 **같은 주소**라서 브라우저 CORS 문제가 없습니다.

1. 콘솔 검색창 **CloudFront** → **배포 생성**.
2. 원본(오리진) 도메인: 목록에서 **`golf-web-<학번>.s3.us-east-1.amazonaws.com`** 선택.
3. 원본 액세스: **원본 액세스 제어 설정(Origin access control, 권장)** → **제어 설정 생성** → 기본값으로 생성.
   - 콘솔이 "버킷 정책을 자동으로 업데이트"를 제안하면 허용합니다.
4. 기본 캐시 동작: 뷰어 프로토콜 **Redirect HTTP to HTTPS**, 캐시 정책 **CachingOptimized**.
5. 웹 애플리케이션 방화벽(WAF): **보안 보호 활성화하지 않음** (비용 절약).
6. 설정: 가격 등급 **북미 및 유럽만 사용**, 기본 루트 객체 **`index.html`**.
7. **배포 생성**.
8. 화면 위에 "S3 버킷 정책을 업데이트해야 합니다" 배너가 나오면 **정책 복사** → S3 → `golf-web-<학번>` → 권한 → 버킷 정책 → 편집 → 붙여 넣기 → 저장. (형식 예: `deploy/aws/s3-bucket-policy-oac.json`)
9. 배포의 **도메인 이름**(`dxxxx.cloudfront.net`)과 **배포 ID**(`E...`)를 기록표에 적습니다.

**확인** (5분 뒤): `https://<CF 도메인>/` 을 열면 운영시스템 로그인 화면이 뜹니다. 아직 API가 없어서 로그인은 실패하는 게 정상입니다.

---

## 8단계. golf-ops EC2 (NAT 인스턴스 + Redis)

**무엇을 만드나**: 작은 서버 한 대가 두 가지 일을 합니다.
- **NAT**: 프라이빗 서브넷의 Lambda가 SNS·Rekognition·SQS·Secrets Manager를 부를 때 인터넷으로 나가는 출구.
- **Redis**: API 서버 여러 대와 Lambda가 함께 쓰는 티타임 조회 캐시.

### 8-1. 인스턴스 만들기
1. 콘솔 검색창 **EC2** → **인스턴스 시작**.
2. 이름 `golf-ops`, AMI **Amazon Linux 2023**, 유형 **t3.micro**, 키 페어 **vockey**.
3. 네트워크 설정 → **편집**:
   - VPC **golf-vpc**, 서브넷 **퍼블릭 서브넷 1 (us-east-1a)**, 퍼블릭 IP 자동 할당 **활성화**
   - 보안 그룹 **생성**: 이름 `golf-ops-sg`, 인바운드 규칙은 **모두 삭제** (필요한 규칙은 스크립트가 추가)
4. **고급 세부 정보** 펼치기:
   - IAM 인스턴스 프로파일: **LabInstanceProfile**
   - 사용자 데이터: 내 PC에서 `deploy/ec2/setup_nat_redis.sh` 파일을 메모장으로 열어 **내용 전체를 복사해 붙여 넣기**
5. **인스턴스 시작**. 인스턴스 ID와 보안 그룹 `golf-ops-sg`의 ID를 기록표에 적습니다.

### 8-2. Redis 주소 받기
3분쯤 기다린 뒤 EC2 → 인스턴스 → `golf-ops` 선택 → **연결 → EC2 Instance Connect → 연결**:
```bash
sudo tail -20 /var/log/cloud-init-output.log
```
마지막 부분에 `REDIS_URL=redis://:비밀번호@10.0.x.x:6379/0` 형태의 줄이 있습니다. **이 값을 그대로 기록표에 복사**합니다 (Lambda와 Beanstalk가 씀).

### 8-3. 라우팅 연결 (CloudShell)
```bash
bash deploy/aws/nat_instance_setup.sh <golf-ops 인스턴스 ID>
```
스크립트가 하는 일 (여러 번 실행해도 안전):
1. golf-ops의 **원본/대상 확인 끄기** (NAT 역할에 필수)
2. 프라이빗 라우팅 테이블에 `0.0.0.0/0 → golf-ops` 경로 추가
3. S3·DynamoDB **게이트웨이 엔드포인트**를 프라이빗 라우팅 테이블에 연결 (무료 직통)
4. Lambda용 보안 그룹 **`golf-lambda-sg`** 생성, `golf-ops-sg` 인바운드 443·6379 ← `golf-lambda-sg`, `golf-rds-sg` 인바운드 3306 ← `golf-lambda-sg`

**확인**: VPC → 라우팅 테이블 → `golf-rtb-private1-...` → 라우팅 탭에 `0.0.0.0/0 → eni-...(golf-ops)`가 **활성** 상태.

---

## 9단계. DynamoDB · SQS · SNS · 스코어카드 S3

**무엇을 만드나**: 예약 비동기 처리와 스코어카드 업로드에 쓰는 서버리스 리소스를 한 번에 만듭니다.

```bash
bash deploy/aws/phase3_resources.sh golf-scorecards-$SID https://<CF 도메인>
```

| 만들어지는 것 | 이름 | 하는 일 |
|---|---|---|
| DynamoDB 테이블 | `golf-teetime-locks` (키 `lock_key`, TTL `expires_at`, 온디맨드) | 티타임 선점 잠금. 조건부 쓰기로 동시에 10명이 눌러도 1명만 통과, 5분 뒤 자동 만료 |
| SQS 큐 | `golf-booking-queue` (표시 제한 20초) | 확정 요청 버퍼 |
| SQS DLQ | `golf-booking-dlq` (3번 실패 시 이동) | 실패 메시지 격리 |
| SNS 주제 | `golf-notifications` | 고객 문자(확정·취소·리마인드·스코어) 발행 |
| SNS 주제 | `golf-alerts` | CloudWatch 운영 알람 발행 |
| S3 버킷 | `golf-scorecards-<학번>` (비공개 + CORS) | 브라우저가 스코어카드 사진을 직접 올리는 곳 |

출력되는 **큐 URL 2개**와 **주제 ARN 2개**를 기록표에 적습니다. 메일 구독은 만들지 않습니다 (SNS는 10단계에서 Lambda가 구독).

---

## 10단계. Lambda 4종 + 트리거

**무엇을 만드나**: 이벤트가 있을 때만 실행되는 함수 4개. 코드는 하나의 zip을 함께 쓰고 **핸들러만 다릅니다**.

| 함수 이름 | 핸들러 | 메모리 | 제한 시간 | 깨우는 것 (트리거) | 하는 일 |
|---|---|---|---|---|---|
| `golf-booking-worker` | `lambdas.booking_worker.handler` | 256MB | **15초** | SQS `golf-booking-queue` | LOCKED 예약을 RDS에서 CONFIRMED로, 확정 문자 SNS 발행 |
| `golf-score-ocr-worker` | `lambdas.score_ocr_worker.handler` | 512MB | 60초 | S3 `golf-scorecards-<학번>` (접두사 `scorecards/`) | Rekognition으로 글자 인식 → 18홀 점수 RDS 저장 → SNS |
| `golf-batch-worker` | `lambdas.batch_worker.handler` | 256MB | 120초 | EventBridge Scheduler | 티타임 오픈, 전날 리마인드, 자동 노쇼, 만료 선점 반환 |
| `golf-notify-worker` | `lambdas.notify_worker.handler` | 128MB | 15초 | SNS `golf-notifications`, `golf-alerts` | 알림 기록을 "전달됨"으로, CloudWatch 알람을 운영 알람으로 기록 |

### 10-1. 패키지 빌드 (CloudShell)
```bash
bash deploy/scripts/build_lambda.sh golf-deploy-$SID
# → s3://golf-deploy-<학번>/lambda/golf-lambda.zip  (4개 함수 공용)
```

### 10-2. 함수 만들기 (4번 반복)
Lambda 콘솔 → **함수 생성** → **새로 작성**:
1. 함수 이름 (위 표), 런타임 **Python 3.11**, 아키텍처 **x86_64**.
2. 권한 → **기본 실행 역할 변경** → **기존 역할 사용** → **LabRole** → 함수 생성.
3. **코드** 탭 → **업로드 위치 → Amazon S3 위치** → `https://golf-deploy-<학번>.s3.amazonaws.com/lambda/golf-lambda.zip` → 저장.
4. **코드** 탭 아래 **런타임 설정 → 편집** → 핸들러를 위 표 값으로 → 저장.
5. **구성 → 일반 구성 → 편집** → 메모리·제한 시간을 위 표 값으로.
6. **구성 → VPC → 편집** → VPC **golf-vpc**, 서브넷 **프라이빗 2개**, 보안 그룹 **golf-lambda-sg** → 저장 (1~2분 걸림).
7. **구성 → 환경 변수 → 편집** → `deploy/aws/lambda-env.example.json`의 키와 값을 하나씩 입력 (`_`로 시작하는 키는 빼고). 바꿀 값:
   - `S3_BUCKET` = `golf-scorecards-<학번>`
   - `SQS_QUEUE_URL` = 9단계 큐 URL
   - `SNS_TOPIC_ARN` = 9단계 `golf-notifications` ARN
   - `REDIS_URL` = 8-2단계 값

> 4개 함수의 환경 변수는 모두 같습니다. 첫 함수를 다 만든 뒤 나머지는 같은 값을 복사해 넣으면 됩니다.

### 10-3. 트리거 연결

**① booking_worker ← SQS**
1. `golf-booking-worker` → **트리거 추가** → **SQS** → `golf-booking-queue`.
2. 배치 크기 10, **배치 항목 실패 보고(Report batch item failures)** 체크, 최대 동시성 2~5 → 추가.
   - 큐의 표시 제한 시간(20초)이 함수 제한 시간(15초)보다 길어야 만들어집니다.

**② score_ocr_worker ← S3**
1. `golf-score-ocr-worker` → **트리거 추가** → **S3** → 버킷 `golf-scorecards-<학번>`.
2. 이벤트 유형 **모든 객체 생성 이벤트**, 접두사 **`scorecards/`**, 재귀 호출 경고 확인 체크 → 추가.

**③ batch_worker ← EventBridge Scheduler (일정 4개)**
EventBridge 콘솔 → **Scheduler → 일정 → 일정 생성**. 각각:
- 일정 패턴: 반복 일정, 시간대 **Asia/Seoul**, 유연한 시간 창 **끄기**
- 대상: **AWS Lambda Invoke** → `golf-batch-worker`, 페이로드는 아래 JSON
- 권한: **기존 역할 사용 → LabRole**

| 일정 이름 | 일정 | 페이로드 |
|---|---|---|
| `golf-open-tee-times` | cron `10 0 * * ? *` (매일 00:10) | `{"task":"open_tee_times","days_ahead":14}` |
| `golf-remind-tomorrow` | cron `0 18 * * ? *` (매일 18:00) | `{"task":"remind_tomorrow"}` |
| `golf-auto-no-show` | rate `30 minutes` | `{"task":"auto_no_show"}` |
| `golf-release-holds` | rate `5 minutes` | `{"task":"release_holds"}` |

> 역할 오류로 일정이 안 만들어지면: EventBridge → **규칙 → 규칙 생성 → 일정** → UTC 기준 `cron(10 15 * * ? *)`(= KST 00:10), `cron(0 9 * * ? *)`(= KST 18:00), `rate(30 minutes)`, `rate(5 minutes)` → 대상 Lambda `golf-batch-worker` → "상수(JSON 텍스트)"에 위 페이로드. 이 경우 `deploy/aws/demo.env`의 `RULES`에 규칙 이름을 적고 `SCHEDULES`는 비웁니다.

**④ notify_worker ← SNS (CloudShell)**
```bash
bash deploy/aws/sns_to_lambda.sh golf-notify-worker
```
두 주제(`golf-notifications`, `golf-alerts`)를 이 함수에 구독시키고 호출 권한을 줍니다.

### 10-4. Lambda 단독 확인
- `golf-batch-worker` → **테스트** → 이벤트 JSON에 `docs/events/batch_all.json` 내용 → 테스트. RDS가 아직 비어 있으면(11단계 전) DB 오류가 날 수 있으니 **11단계 이후 다시** 해 보세요.
- 30초 넘게 걸리고 `Task timed out`이면 NAT 경로 문제입니다 → 17장 문제 해결.

---

## 11단계. Elastic Beanstalk (API 서버 2대, AZ 2개)

**무엇을 만드나**: Beanstalk 환경 하나를 만들면 AWS가 **ALB + Auto Scaling 그룹 + EC2 2대**를 알아서 만들고, 코드 배포·헬스 체크·로그까지 맡습니다.

### 11-1. 설정 파일 작성 (CloudShell)
```bash
cp deploy/eb/eb.env.example deploy/eb/eb.env
nano deploy/eb/eb.env        # (vi도 가능) 저장: Ctrl+O, Enter / 나가기: Ctrl+X
```

| 항목 | 넣을 값 |
|---|---|
| `CNAME_PREFIX` | `yeonam-golf-<학번>` (주소가 `<이름>.us-east-1.elasticbeanstalk.com`으로 고정) |
| `DEPLOY_BUCKET` | `golf-deploy-<학번>` |
| `VPC_ID` | 2단계 VPC ID |
| `PUBLIC_SUBNETS` | 퍼블릭 서브넷 A,B ID를 **쉼표로** (`subnet-aaa,subnet-bbb`) |
| `RDS_SG_ID` | 3단계 `golf-rds-sg` ID |
| `OPS_SG_ID` | 8단계 `golf-ops-sg` ID |
| `S3_BUCKET` | `golf-scorecards-<학번>` |
| `SQS_QUEUE_URL`, `SQS_DLQ_URL` | 9단계 출력 |
| `SNS_TOPIC_ARN` | 9단계 `golf-notifications` ARN |
| `REDIS_URL` | 8-2단계 값 |
| `CORS_ORIGINS` | `https://<CF 도메인>` |
| 나머지 | 그대로 (`DB_SECRET_ID=golf/rds/mysql`, `DB_NAME=golfdb`, `LOCK_TABLE=golf-teetime-locks`, `AUTH_SECRET_PARAM=/golf/auth-secret`) |

### 11-2. 환경 만들기 (처음 1회)
```bash
INIT_DB_RESET=true bash deploy/eb/eb_setup.sh      # 약 10~15분
```
스크립트가 하는 일:
1. 앱 서버 보안 그룹 **`golf-app-sg`** 생성 → `golf-rds-sg` 3306, `golf-ops-sg` 6379를 **이 그룹에만** 열어 줌
2. **Parameter Store** `/golf/auth-secret`(SecureString)에 로그인 서명 키 생성 → 서버가 몇 대든 같은 키로 직원 토큰 확인
3. 코드 묶음(zip)을 `golf-deploy-<학번>`에 올리고 애플리케이션 버전 등록
4. 환경 `golf-api-prod` 생성: Amazon Linux 2023 + Python 3.11, **ALB**, Auto Scaling **최소 2 / 최대 4** (AZ 2개), CPU 60% 넘으면 1대 추가·20% 밑이면 1대 감소, 헬스 체크 `/api/health`, 롤링 배포(1대씩), 서비스 역할 **LabRole**, 인스턴스 프로파일 **LabInstanceProfile**, 앱 로그 → CloudWatch Logs
5. 모든 어댑터를 AWS로 바꾸는 환경 속성 설정 (0-1 표의 값)
6. 배포 중 **리더 인스턴스 1대에서만** `deploy/eb/initdb.sh` 실행 → 테이블·더미 데이터·직원 계정 생성 (`INIT_DB_RESET=true`일 때 전체 재생성)

### 11-3. 확인
Beanstalk 콘솔 → 환경 `golf-api-prod` 상태 **Ok(초록)**. 그리고 CloudShell에서 두세 번:
```bash
curl -s http://yeonam-golf-$SID.us-east-1.elasticbeanstalk.com/api/health
```
- `"db_connected": true`
- `"adapters"`가 `s3, dynamodb, redis, sqs, rekognition, sns, cloudwatch`
- `"served_by"`가 부를 때마다 `(us-east-1a)`와 `(us-east-1b)`로 바뀜 = 서버 2대가 AZ 2개에서 응답

**코드를 고친 뒤 다시 배포**: `bash deploy/eb/eb_setup.sh` (INIT_DB_RESET 없이). 1대씩 교체하므로 서비스가 끊기지 않습니다.

---

## 12단계. CloudFront에 API 연결

**무엇을 하나**: 7단계 CloudFront 주소의 `/api/*` 요청을 Beanstalk(ALB)로 보냅니다. 이제 화면과 API가 한 주소가 됩니다.

### 12-1. 오리진 추가
CloudFront → 배포 선택 → **원본(Origins)** 탭 → **원본 생성**:
- 원본 도메인: `yeonam-golf-<학번>.us-east-1.elasticbeanstalk.com` (직접 입력)
- 프로토콜: **HTTP만**, 포트 **80**
- 이름: `golf-api` → 생성

### 12-2. 동작(Behavior) 추가
**동작** 탭 → **동작 생성** → 경로 패턴 **`/api/*`**:
- 원본: `golf-api`
- 뷰어 프로토콜: Redirect HTTP to HTTPS
- 허용 HTTP 메서드: **GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE**
- 캐시 정책: **CachingDisabled**
- 원본 요청 정책: **AllViewerExceptHostHeader**
- 생성

같은 방법으로 경로 패턴 **`/uploads/*`** 동작도 하나 더 만듭니다 (설정 동일).
동작 목록에서 `/api/*`, `/uploads/*`가 **기본값(*)보다 위**에 있어야 합니다.

### 12-3. 확인 (3~5분 뒤)
- `https://<CF 도메인>/api/health` → 11-3과 같은 결과, 새로 고칠 때마다 `served_by` 변경
- `https://<CF 도메인>/` → `manager` / `1111` 로그인 → 예약현황판에 연코스·암코스·공코스·대코스 4열

---

## 13단계. CloudWatch 대시보드 · 알람

```bash
bash deploy/eb/eb_cloudwatch.sh golf-db <golf-alerts 주제 ARN>
```
Beanstalk가 만든 ALB·대상 그룹·Auto Scaling 그룹을 찾아:
- 대시보드 **`golf-booking`**: 예약 처리량(요청·확정·잠금 충돌), SQS 대기·DLQ, 확정 지연, Lambda 호출·오류, 캐시 HIT/MISS, OCR 결과, ALB 요청·5xx·응답 시간, RDS CPU, DynamoDB 조건 실패, 워커 최근 로그
- Auto Scaling 그룹 지표 수집 켜기 → EC2 → Auto Scaling 그룹 → 모니터링 탭에서 "서비스 중 인스턴스 수" 변화 확인 (장애 조치 시연용)
- 알람 9개: DLQ에 메시지 생김, 큐 적체, Lambda 오류, ALB 5xx, 비정상 대상, 응답 지연, RDS CPU → **SNS `golf-alerts`** → notify_worker가 운영시스템 알림 기록에 남김

**확인**: CloudWatch → 대시보드 → `golf-booking` 위젯이 보임 / 경보 목록에 `golf-...` 알람들이 "확인(OK)" 또는 "데이터 부족".

---

## 14단계. 최종 확인 체크리스트

### 14-1. 자동 검사 (CloudShell)
```bash
python3 tests/smoke_test.py https://<CF 도메인> --image docs/sample_scorecard.png   # → "전체 66개 검사 통과"
python3 load_test.py https://<CF 도메인>                                           # → 성공 1건 / 거절 9건, 처리 서버 2대
```

### 14-2. 서비스별 연결 확인

| # | 서비스 | 어디서 확인 | 정상이면 |
|---|---|---|---|
| 1 | CloudFront + S3 | `https://<CF>/`, `https://<CF>/booking.html` | 화면이 뜸 (HTTPS) |
| 2 | ALB + EC2 + Auto Scaling + Elastic Beanstalk | Beanstalk 콘솔, EC2 콘솔 | 환경 초록, 인스턴스 2대가 1a·1b |
| 3 | VPC | VPC 콘솔 | RDS·Lambda는 프라이빗, ALB·EC2는 퍼블릭 |
| 4 | RDS + Secrets Manager | `/api/health` | `db_connected: true`, `database: mysql` |
| 5 | Parameter Store | 운영시스템 로그인 후 여러 번 새로 고침 | 서버가 바뀌어도 로그아웃 안 됨 |
| 6 | Redis (golf-ops) | 고객 화면 [조회] 두 번 | 제목 옆 `캐시 MISS` → `캐시 HIT` |
| 7 | DynamoDB | `load_test.py` 결과, DynamoDB 지표 | 10건 중 1건 성공, ConditionalCheckFailed 증가 |
| 8 | SQS + Lambda booking_worker | 고객 화면 예약 신청 | 1~3초 안에 "예약 확정", Lambda 로그 `"outcome": "ok"` |
| 9 | SNS + Lambda notify_worker | 운영시스템 → 시스템(AWS) 탭 → 알림 기록 | 확정 문자가 **"전달됨 · notify_worker"**, 번호는 `010-****-5678` |
| 10 | S3 + Lambda score_ocr_worker + Rekognition | 고객 화면 스코어카드 업로드 (`docs/sample_scorecard.png`) | 몇 초 뒤 18홀 점수표, 총 81타 |
| 11 | EventBridge + Lambda batch_worker | 운영시스템 시스템 탭 [전체 실행] 또는 Lambda 테스트 `{"task":"all"}` | 오픈 팀 수·리마인드·자동 노쇼 결과 |
| 12 | CloudWatch | 대시보드 `golf-booking` | 방금 한 예약·잠금 충돌·Lambda 호출이 그래프에 나타남 |
| 13 | IAM (LabRole) | Lambda·Beanstalk 구성 화면 | 실행 역할/서비스 역할이 LabRole |
| 14 | DLQ + 알람 (선택) | `python3 load_test.py https://<CF> --dlq` | 약 1분 뒤 DLQ 1건, 알림 기록에 운영 알람 `golf-dlq-not-empty` |

### 14-3. 보안 확인 (발표 질문 대비)
- [ ] CloudShell에서 `nc -zv -w 5 <RDS 엔드포인트> 3306` → **실패** (RDS는 인터넷에서 안 닿음)
- [ ] 앱 서버 EC2 퍼블릭 IP로 직접 `curl -m 5 http://<IP>/api/health` → **타임아웃** (ALB에서 오는 요청만 받음)
- [ ] S3 버킷 3개 모두 "퍼블릭 액세스 차단" 켜짐

---

## 15단계. 매일 켜기 · 끄기, 비용

### 15-1. 준비 (1회)
```bash
cp deploy/aws/demo.env.example deploy/aws/demo.env
nano deploy/aws/demo.env      # OPS_INSTANCE_ID(golf-ops), CF_DISTRIBUTION_ID(CloudFront 배포 ID) 입력
```

### 15-2. 명령

| 때 | 명령 | 하는 일 |
|---|---|---|
| 작업·리허설 시작 | `bash deploy/aws/demo_up.sh` | RDS·golf-ops 시작 → 앱 서버 2대 → 초록 대기 → 일정·알람 켜기 → 헬스 체크 |
| 작업 끝 (곧 다시 씀) | `bash deploy/aws/demo_down.sh` | 일정·알람 끄기 → 앱 서버 0대 → golf-ops·RDS 중지 (ALB만 남음, 약 $0.02/h) |
| 며칠 이상 쉼 | `bash deploy/aws/demo_down.sh --terminate` | 위 + Beanstalk 환경 종료 (ALB까지 삭제). 다시 켤 땐 `demo_up.sh --recreate` (약 10분 추가, 주소 그대로) |
| 시연 전날 더미 날짜 맞추기 | `INIT_DB_RESET=true bash deploy/eb/eb_setup.sh` | 오늘 기준 -7~+7일 데이터로 전체 재생성 |

### 15-3. 비용 (켜 둔 동안)

| 항목 | 시간당 |
|---|---|
| EC2 t3.micro × 3 (앱 2 + golf-ops 1) | 약 $0.031 |
| ALB | 약 $0.023 |
| RDS db.t3.micro | 약 $0.017 |
| 퍼블릭 IPv4 약 5개 | 약 $0.025 |
| Lambda·SQS·SNS·DynamoDB·S3·CloudFront·Rekognition·EventBridge | 시연 규모에서 거의 0 |
| **합계** | **약 $0.10** (하루 8시간 약 $0.8) |

> 주의: Learner Lab 세션이 끝나면 EC2는 멈추지만 **RDS·ALB는 계속 과금**될 수 있습니다. 끝낼 때 꼭 `demo_down.sh`. 중지한 RDS는 **7일 뒤 자동으로 켜지므로** 일주일 넘게 쉬면 중간에 `demo_down.sh`를 한 번 더 실행하세요.

---

## 16단계. 시연 리허설

자세한 5분 대본은 [`PRESENTATION_SUMMARY.md`](PRESENTATION_SUMMARY.md)와 [`PHASE4_DEMO_PACKAGE.md`](PHASE4_DEMO_PACKAGE.md)에 있습니다. 여기서는 AWS 쪽 준비만 정리합니다.

### 전날
- [ ] `bash deploy/aws/demo_up.sh` → `INIT_DB_RESET=true bash deploy/eb/eb_setup.sh` (오늘 날짜 데이터)
- [ ] 14단계 체크리스트 통과
- [ ] 전체 시연을 한 번 **녹화해 백업 영상** 확보
- [ ] `bash deploy/aws/demo_down.sh`

### 30분 전
- [ ] `bash deploy/aws/demo_up.sh` → 환경 초록, 인스턴스 2대가 서로 다른 AZ
- [ ] Lambda 4종 **미리 깨우기**: 각 함수 테스트 1회 (VPC Lambda 첫 실행은 몇 초 걸림)
- [ ] 캐시 비우기 (golf-ops Instance Connect): `redis6-cli -a "$(sudo cat /etc/golf-redis.pass)" --no-auth-warning FLUSHDB`
- [ ] 터미널 2개 준비: `python load_test.py https://<CF>` / `python failover_watch.py https://<CF>`

### 장애 조치 시연 (1분)
1. 터미널: `python failover_watch.py https://<CF>` → 0.5초마다 응답한 서버(AZ)가 번갈아 표시
2. EC2 콘솔 → `golf-api-prod` 인스턴스 1대 → **인스턴스 종료**
3. 몇 초 안에 응답이 남은 AZ로만 모임. 운영시스템에서 업무를 계속해 보여 줌
4. 2~4분 뒤 Auto Scaling이 새 인스턴스를 띄우면 다시 2대로 분산
5. Ctrl+C → 서버별 응답 수·실패 수 요약

---

## 17장. 문제 해결

| 증상 | 원인과 조치 |
|---|---|
| CloudFront `/`에서 403 AccessDenied | 기본 루트 객체 `index.html` 누락, 또는 S3 버킷 정책(OAC) 미적용 → 7단계 6·8번 |
| 화면은 뜨는데 로그인 등 API가 404/403 | CloudFront 동작 `/api/*`가 없거나 순서가 기본(*)보다 아래, 허용 메서드에 POST 없음 → 12-2 |
| `/api/*`가 502 | Beanstalk 환경 빨강 → Beanstalk 콘솔 **로그 → 마지막 100줄 요청** → `web.stdout.log`, `eb-engine.log` |
| `db_connected: false` 또는 initdb 오류 | `golf-rds-sg` 인바운드 3306 ← `golf-app-sg`, 시크릿 이름 `golf/rds/mysql`, RDS 초기 DB `golfdb` |
| 예약이 "처리 중(LOCKED)"에서 안 넘어감 | booking_worker 문제: SQS 트리거 활성인지, Lambda 로그. `Task timed out`이면 아래 NAT 행 |
| Lambda가 AWS API 호출에서 시간 초과 | golf-ops가 켜져 있는지, 원본/대상 확인 **중지**인지, 프라이빗 라우팅 `0.0.0.0/0 → golf-ops`가 blackhole이 아닌지. `nat_instance_setup.sh` 다시 실행 |
| 알림 기록이 "전달 대기"에서 안 바뀜 | `sns_to_lambda.sh` 다시 실행, notify_worker 로그 확인 |
| 스코어카드 업로드 시 CORS 오류 | `phase3_resources.sh`의 두 번째 인자가 CloudFront 주소(`https://...`)였는지. 다시 실행해도 안전 |
| 업로드 후 "처리 중"에서 멈춤 | S3 트리거 접두사 `scorecards/`, score_ocr_worker 로그 |
| 캐시가 항상 MISS | `REDIS_URL` 비밀번호·IP, golf-ops 켜짐, `golf-ops-sg` 6379 ← `golf-app-sg`·`golf-lambda-sg` |
| 로그인 후 자꾸 로그아웃 | 환경 속성 `AUTH_SECRET_PARAM=/golf/auth-secret`, SSM 파라미터 존재 여부 |
| 서버가 1대만 보임 | Auto Scaling 최소 2, `PUBLIC_SUBNETS`가 서로 다른 AZ 2개인지 |
| SQS 트리거 생성 오류 | 큐 표시 제한 시간(20초) ≥ 함수 제한 시간(15초) |
| Scheduler 생성 시 역할 오류 | 10-3 ③의 EventBridge 규칙 대안 |
| `create-environment` 권한 오류 | 리전 us-east-1인지, Learner Lab 세션 만료 → Start Lab 후 CloudShell 새로 열기 |
| 화면 시간이 9시간 어긋남 | 환경 속성 `TZ=Asia/Seoul` (`.ebextensions`에 들어 있음), Lambda 환경 변수 `TZ` |

---

## 18장. 학기 끝 정리 (모두 삭제)

순서대로:
1. Elastic Beanstalk 환경 종료 → 애플리케이션 삭제
2. Lambda 4종 삭제, EventBridge 일정(또는 규칙) 4개 삭제
3. SQS 큐 2개, SNS 주제 2개, DynamoDB 테이블 삭제
4. CloudFront 배포 **사용 중지** → (몇 분 뒤) 삭제
5. golf-ops EC2 종료
6. RDS `golf-db` 삭제 (최종 스냅샷 만들지 않음)
7. Secrets Manager `golf/rds/mysql`, Parameter Store `/golf/auth-secret` 삭제
8. S3 버킷 비우고 삭제: 웹, 스코어카드, 배포, Beanstalk가 만든 `elasticbeanstalk-us-east-1-...`
9. CloudWatch 대시보드·알람·로그 그룹 삭제
10. VPC `golf-vpc` 삭제 (엔드포인트·보안 그룹 포함)

---

## 부록 A. 서비스 18종 한눈에 보기

| 서비스 | 만드는 단계 | 연결 대상 | 이 프로젝트에서 하는 일 |
|---|---|---|---|
| VPC | 2 | 전부 | 퍼블릭·프라이빗 서브넷 AZ 2개, S3·DynamoDB 게이트웨이 엔드포인트 |
| RDS (MySQL) | 4 | EC2, Lambda | 예약·팀원·전표·결제·일 마감 원장 |
| Secrets Manager | 5 | EC2, Lambda | DB 접속 정보 |
| S3 | 6, 9 | CloudFront, 브라우저, Lambda | 화면 파일, 스코어카드 사진, 배포 묶음 |
| CloudFront | 7, 12 | S3, ALB | HTTPS 단일 주소, `/api/*`는 ALB로 |
| EC2 | 8, 11 | - | API 서버 2~4대 + golf-ops(NAT·Redis) |
| DynamoDB | 9 | EC2 | 티타임 선점 잠금 (조건부 쓰기, TTL) |
| SQS | 9 | EC2 → Lambda | 확정 요청 큐 + DLQ |
| SNS | 9 | Lambda, CloudWatch → notify_worker | 고객 문자·운영 알람 발행 |
| Lambda | 10 | SQS, S3, EventBridge, SNS | 확정·OCR·배치·알림 4종 |
| Rekognition | 10 | score_ocr_worker | 스코어카드 글자 인식 |
| EventBridge | 10 | batch_worker | 매일 티타임 오픈·리마인드, 30분마다 노쇼 |
| Elastic Beanstalk | 11 | ALB, ASG, EC2 | API 환경 생성·배포·헬스 체크 |
| ELB (ALB) | 11 | CloudFront → EC2 | AZ 2개 서버로 분산, 헬스 체크 |
| Auto Scaling | 11 | EC2 | 2~4대 유지, 죽은 서버 자동 교체 |
| Systems Manager Parameter Store | 11 | EC2 | 직원 로그인 서명 키 공유 |
| CloudWatch | 11, 13 | 전부 | 로그·지표·대시보드·알람 |
| IAM | 전 단계 | 전부 | LabRole / LabInstanceProfile |

## 부록 B. 만들어지는 이름 목록

| 종류 | 이름 |
|---|---|
| VPC | `golf-vpc` (서브넷 `golf-subnet-public1/2-...`, `golf-subnet-private1/2-...`) |
| 보안 그룹 | `golf-rds-sg`(3단계), `golf-ops-sg`(8단계), `golf-lambda-sg`(8단계 스크립트), `golf-app-sg`(11단계 스크립트) |
| RDS | `golf-db` / DB `golfdb` / 서브넷 그룹 `golf-db-subnet` |
| 시크릿 / 파라미터 | `golf/rds/mysql` / `/golf/auth-secret` |
| S3 | `golf-web-<학번>`, `golf-deploy-<학번>`, `golf-scorecards-<학번>` |
| EC2 | `golf-ops`, Beanstalk 인스턴스 `golf-api-prod` |
| Beanstalk | 애플리케이션 `golf-booking`, 환경 `golf-api-prod` |
| DynamoDB / SQS / SNS | `golf-teetime-locks` / `golf-booking-queue`, `golf-booking-dlq` / `golf-notifications`, `golf-alerts` |
| Lambda | `golf-booking-worker`, `golf-score-ocr-worker`, `golf-batch-worker`, `golf-notify-worker` |
| EventBridge | `golf-open-tee-times`, `golf-remind-tomorrow`, `golf-auto-no-show`, `golf-release-holds` |
| CloudWatch | 대시보드 `golf-booking`, 알람 `golf-...` |

## 부록 C. 시연 계정

| 아이디 / PIN | 권한 | 할 수 있는 일 |
|---|---|---|
| `manager` / `1111` | 지배인 | 전부 + 결제 취소(환불), 퇴장·노쇼 취소, 위약금 면제, 일 마감·마감 취소, 티타임 오픈, 통계 |
| `front` / `2222` | 프런트 | 예약·체크인·정산·전표 |
| `pos` / `3333` | 그늘집 | 태블릿 POS 전표 (본인 전표만 취소) |

고객 예약 화면 시연 고객: `010-1234-5678` / 예약 비밀번호 `1234`
