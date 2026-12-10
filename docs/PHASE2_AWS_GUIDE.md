# Phase 2: AWS Academy Learner Lab 기본 인프라 배포 가이드

> **처음 배포한다면** [`AWS_SETUP_STEP_BY_STEP.md`](AWS_SETUP_STEP_BY_STEP.md) 하나만 위에서부터 따라 하세요. 이 문서는 세부 참고용입니다.

> **최종 구성 안내**: 발표용 최종 구성은 EC2 1대 대신 Elastic Beanstalk(ALB + Auto Scaling, AZ 2개)입니다. 이 문서에서는 VPC·RDS·Secrets Manager·S3·CloudFront 절차만 쓰고, 전체 순서는 [`BEANSTALK_GUIDE.md`](BEANSTALK_GUIDE.md)를 따르세요.

## 0. 목표 아키텍처

```
사용자 브라우저
   │ HTTPS
   ▼
CloudFront (dxxxx.cloudfront.net)
   ├─ 기본(*)            → S3 웹 버킷 (비공개, OAC)        : index.html, admin.html, assets/*
   └─ /api/*, /uploads/* → ALB (HTTP 80, 퍼블릭 서브넷 2개)
                              │ 8000 (alb-sg → ec2-sg)
                              ▼
                         EC2 t3.micro (퍼블릭 서브넷, Amazon Linux 2023, LabInstanceProfile)
                           FastAPI(uvicorn, systemd)
                              │ 443 → Secrets Manager (DB 접속 정보 조회)
                              │ 3306 (ec2-sg → rds-sg)
                              ▼
                         RDS MySQL 8.0 db.t3.micro (프라이빗 서브넷 2개, 퍼블릭 액세스 없음)
```

- 프론트와 API가 CloudFront **한 도메인**으로 묶이므로 브라우저 입장에서는 같은 출처입니다. `config.js`의 `API_BASE`는 `""` 그대로 둡니다.
- 사용 서비스 (Phase 2): VPC, EC2, ALB, RDS, Secrets Manager, S3, CloudFront, IAM(LabRole), CloudShell

## 1. Learner Lab 권장 리소스 스펙

Learner Lab 제약: 리전은 **us-east-1 / us-west-2만**, EC2는 nano~large·동시 9대, RDS는 nano~medium·**gp2만**·**Multi-AZ 불가**·**향상된 모니터링 불가**, IAM 역할 생성 불가(**LabRole / LabInstanceProfile** 사용), 세션 종료 시 EC2가 중지될 수 있고 재시작하면 퍼블릭 IP가 바뀝니다. (출처: [AWS Academy Learner Lab Foundational Services](https://cyberlab.pacific.edu/courses/comp175/resources/aws-academy/AWS_Academy_Learner_Lab-Foundational_Services.pdf), 제약은 바뀔 수 있으니 랩의 Readme도 확인)

| 리소스 | 권장 설정 | 이유 |
|---|---|---|
| 리전 | us-east-1 | vockey 키 페어가 기본 제공 |
| VPC | 10.0.0.0/16, AZ 2개, 퍼블릭 2 (10.0.0.0/20, 10.0.16.0/20), 프라이빗 2, **NAT 게이트웨이 없음**, S3 게이트웨이 엔드포인트 | ALB·RDS 서브넷 그룹은 AZ 2개 필요. NAT는 시간당 과금이 커서 제외 |
| EC2 | t3.micro, Amazon Linux 2023, gp3 8GB, 퍼블릭 서브넷, 퍼블릭 IP 자동 할당, **LabInstanceProfile** | NAT 없이 Secrets Manager·패키지 설치에 인터넷 필요. 인바운드는 ALB에서만 허용해 노출 최소화 |
| ALB | 인터넷 경계, 퍼블릭 서브넷 2개, HTTP:80 → 대상 그룹 HTTP:8000, 헬스체크 `/api/health` | EC2 재시작으로 IP가 바뀌어도 DNS 고정 → CloudFront 오리진으로 안정적 |
| RDS | MySQL 8.0, **db.t3.micro**, 템플릿 "프리 티어" 또는 "개발/테스트", 단일 AZ, gp2 20GB, 스토리지 자동 조정 끔, 백업 보존 1일, 향상된 모니터링 **해제**, Performance Insights 끔, 퍼블릭 액세스 **아니요**, 초기 DB 이름 `golfdb`, 자격 증명은 **자체 관리(직접 입력)** | Learner Lab 허용 범위 내 최저 비용 |
| Secrets Manager | 시크릿 1개 `golf/rds/mysql` (유형: Amazon RDS 데이터베이스 자격 증명) | 코드·user-data에 비밀번호를 두지 않음 |
| S3 | 웹 버킷 `golf-web-<학번>` (퍼블릭 차단 유지), 배포 버킷 `golf-deploy-<학번>` | 웹은 CloudFront OAC로만 읽기 |
| CloudFront | 가격 등급 "북미·유럽만", 기본 루트 객체 `index.html` | 가장 저렴한 가격 등급 |

대략 비용 (us-east-1, 켜 둔 시간 기준): EC2 t3.micro 약 $0.01/h, RDS db.t3.micro 약 $0.017/h, ALB 약 $0.023/h, 퍼블릭 IPv4 3개(EC2 1 + ALB 2) 약 $0.015/h → **시간당 약 $0.07, 하루 종일 켜면 약 $1.6**. 시연이 없는 날은 RDS를 "일시적으로 중지"하고 EC2를 중지하세요. NAT 게이트웨이(약 $0.045/h + 데이터)는 만들지 않습니다.

> 선택(아키텍처 점수 강화): EC2를 프라이빗 서브넷에 두려면 NAT 게이트웨이 1개가 필요합니다. 발표 직전에만 만들고 끝나면 삭제하는 방식을 권장합니다.

## 2. 코드 변경 요약 (Phase 1 대비)

| 파일 | 변경 |
|---|---|
| `app/config.py` | `resolve_database_url()`: `DATABASE_URL` → `DB_SECRET_ID`(Secrets Manager → `mysql+pymysql://...`) → SQLite 순서로 결정. 비밀번호 마스킹 로그, `CORS_ORIGINS`, `SERVE_FRONTEND`, `UPLOAD_DIR` 추가 |
| `app/database.py` | MySQL용 커넥션 풀(`pool_pre_ping`, `pool_recycle=1800`, `connect_timeout`), `ping()` |
| `app/main.py` | `/api/health`가 DB까지 확인하고 실패 시 503 (ALB 헬스체크용), EC2에서는 프론트 서빙 끔 |
| `requirements.txt` | PyMySQL, cryptography(MySQL 8 인증), boto3 추가 |
| `deploy/` | EC2 user-data, systemd 유닛, 재배포·S3 업로드·CloudFront 무효화 스크립트, 버킷 정책 템플릿 |

검증: 로컬 MariaDB + 모의 Secrets Manager 환경에서 `DB_SECRET_ID`로 기동해 스모크 테스트 23개 통과, 테이블 6개 생성 확인.

## 3. AWS 콘솔 설정 순서

### 3-0. 준비
1. Learner Lab **Start Lab** → 초록불이면 **AWS** 클릭, 우측 상단 리전이 **버지니아 북부(us-east-1)**인지 확인.
2. 콘솔 상단 **CloudShell** 열기 → Actions → Upload file로 `golf-booking.zip` 업로드 → `unzip golf-booking.zip && cd golf-booking`

### 3-1. VPC
1. VPC → **VPC 생성** → "VPC 등" 선택
2. 이름 `golf`, IPv4 CIDR `10.0.0.0/16`, AZ 2개, 퍼블릭 서브넷 2, 프라이빗 서브넷 2, **NAT 게이트웨이: 없음**, VPC 엔드포인트: **S3 게이트웨이**, DNS 호스트 이름·확인 모두 활성화 → 생성
3. 퍼블릭 서브넷 2개 각각: 작업 → 서브넷 설정 편집 → **퍼블릭 IPv4 주소 자동 할당** 체크

### 3-2. 보안 그룹 (VPC → 보안 그룹, VPC는 `golf-vpc` 선택)

| 이름 | 인바운드 | 아웃바운드 |
|---|---|---|
| `golf-alb-sg` | HTTP 80 ← 0.0.0.0/0 (강화: 소스를 접두사 목록 `com.amazonaws.global.cloudfront.origin-facing`으로) | 사용자 지정 TCP 8000 → `golf-ec2-sg` |
| `golf-ec2-sg` | 사용자 지정 TCP 8000 ← `golf-alb-sg`, SSH 22 ← 내 IP (선택, Instance Connect용) | HTTPS 443 → 0.0.0.0/0 (Secrets Manager·S3·dnf·pip), HTTP 80 → 0.0.0.0/0 (dnf 미러용, 선택), MYSQL 3306 → `golf-rds-sg` |
| `golf-rds-sg` | MYSQL/Aurora 3306 ← `golf-ec2-sg` | (기본값 유지, 상태 저장이라 응답은 자동 허용) |

순환 참조 때문에 먼저 3개를 규칙 없이 만든 뒤 규칙을 채우세요. 아웃바운드를 기본(전체 허용)으로 두어도 동작하지만, 위처럼 좁히면 "최소 권한" 설명에 좋습니다.

### 3-3. RDS MySQL
1. RDS → 서브넷 그룹 → 생성: `golf-db-subnet`, VPC `golf-vpc`, AZ 2개, **프라이빗 서브넷 2개**
2. 데이터베이스 생성 → 표준 생성 → MySQL 8.0 → 템플릿 **프리 티어**(없으면 개발/테스트)
3. DB 식별자 `golf-db`, 마스터 사용자 `admin`, 자격 증명 관리 **자체 관리**, 비밀번호 직접 입력(메모)
4. 인스턴스 `db.t3.micro`, 스토리지 gp2 20GB, 스토리지 자동 조정 **해제**, 가용성 **단일 AZ**
5. 연결: VPC `golf-vpc`, 서브넷 그룹 `golf-db-subnet`, 퍼블릭 액세스 **아니요**, 보안 그룹 `golf-rds-sg`(default 제거)
6. 모니터링: Performance Insights 끔, **향상된 모니터링 해제**
7. 추가 구성: 초기 데이터베이스 이름 **`golfdb`**, 백업 보존 1일, 암호화 기본값 → 생성 (5~10분)

### 3-4. Secrets Manager
1. Secrets Manager → 새 보안 암호 저장 → **Amazon RDS 데이터베이스에 대한 자격 증명**
2. 사용자 이름 `admin`, 비밀번호(RDS와 동일), 데이터베이스 `golf-db` 선택
3. 이름 **`golf/rds/mysql`**, 교체(rotation) 끔 → 저장
4. 저장된 값에 `host`, `port`가 들어 있는지 "보안 암호 값 검색"으로 확인. `dbname`이 없으면 앱이 `DB_NAME=golfdb`를 사용합니다. (예시: `deploy/aws/rds-secret-example.json`)

> RDS 생성 시 "AWS Secrets Manager에서 관리"를 선택했다면 그 시크릿에는 host가 없습니다. 이때는 `/etc/golf-api.env`에 `DB_HOST=<RDS 엔드포인트>`를 추가하세요.

### 3-5. 백엔드 번들 업로드 (CloudShell)
```bash
cd ~/golf-booking
bash deploy/scripts/deploy_backend.sh golf-deploy-<학번>
```

### 3-6. EC2
1. EC2 → 인스턴스 시작: 이름 `golf-api`, AMI **Amazon Linux 2023**, 유형 **t3.micro**, 키 페어 **vockey**
2. 네트워크 편집: VPC `golf-vpc`, **퍼블릭 서브넷 1**, 퍼블릭 IP 자동 할당 **활성화**, 보안 그룹 `golf-ec2-sg`
3. 스토리지 gp3 8GB
4. 고급 세부 정보: **IAM 인스턴스 프로파일 = LabInstanceProfile**
5. 사용자 데이터: `deploy/ec2/user-data.sh` 내용을 붙여 넣고 상단 4개 값(`DEPLOY_BUCKET`, `DB_SECRET_ID`, `DB_NAME`, `CORS_ORIGINS`) 수정 → 시작
6. 3~5분 뒤 **EC2 Instance Connect**로 접속해 확인:
   ```bash
   sudo tail -n 20 /var/log/golf-user-data.log
   curl -s localhost:8000/api/health     # "database":"mysql","db_connected":true
   sudo journalctl -u golf-api -f         # 실시간 로그
   ```

### 3-7. 대상 그룹 + ALB
1. EC2 → 대상 그룹 생성: 인스턴스, `golf-api-tg`, HTTP **8000**, VPC `golf-vpc`, 헬스 체크 경로 **`/api/health`**, 성공 코드 200 → `golf-api` 인스턴스 등록
2. 로드 밸런서 생성 → **Application Load Balancer**: `golf-alb`, 인터넷 경계, IPv4, VPC `golf-vpc`, **퍼블릭 서브넷 2개**, 보안 그룹 `golf-alb-sg`, 리스너 HTTP:80 → `golf-api-tg`
3. 대상 그룹의 상태가 **healthy**가 되면 `http://<ALB DNS>/api/health` 확인

### 3-8. S3 웹 버킷 + 프론트엔드 업로드
1. S3 → 버킷 만들기: `golf-web-<학번>`, us-east-1, **퍼블릭 액세스 차단 유지**
2. (선택) 속성 → 정적 웹 사이트 호스팅 활성화, 인덱스 문서 `index.html` (요구사항의 "S3 정적 웹 호스팅" 설정 증빙용. 실제 서비스는 CloudFront OAC 경로 사용)
3. CloudShell:
   ```bash
   bash deploy/scripts/deploy_frontend.sh golf-web-<학번>
   ```

### 3-9. CloudFront
1. CloudFront → 배포 생성
   - 오리진: `golf-web-<학번>.s3.us-east-1.amazonaws.com` 선택 → 원본 액세스 **Origin access control settings** → OAC 생성
   - 뷰어 프로토콜: **Redirect HTTP to HTTPS**, 캐시 정책 `CachingOptimized`
   - WAF: **보안 보호 비활성화**(비용 절약), 가격 등급: 북미·유럽만, 기본 루트 객체 **`index.html`**
2. 생성 후 상단 배너의 **정책 복사** → S3 버킷 → 권한 → 버킷 정책에 붙여 넣기 (형식: `deploy/aws/s3-bucket-policy-oac.json`)
3. 오리진 탭 → 오리진 생성: `golf-alb-...elb.amazonaws.com`, 프로토콜 **HTTP only**, 포트 80
4. 동작 탭 → 동작 생성 2개 (`/api/*`, `/uploads/*`) 각각:
   - 오리진: ALB, 뷰어 프로토콜 Redirect HTTP to HTTPS
   - 허용 HTTP 메서드: **GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE**
   - 캐시 정책 **CachingDisabled**, 원본 요청 정책 **AllViewerExceptHostHeader**
5. 배포 완료(5~10분) 후 `https://dxxxx.cloudfront.net/` 접속
6. EC2의 CORS 출처를 CloudFront 도메인으로 맞춤:
   ```bash
   sudo sed -i 's#^CORS_ORIGINS=.*#CORS_ORIGINS=https://dxxxx.cloudfront.net#' /etc/golf-api.env
   sudo systemctl restart golf-api
   ```
7. 프론트 수정 후 재배포: `bash deploy/scripts/deploy_frontend.sh golf-web-<학번> <배포ID>` (캐시 무효화 포함)

### 3-10. 코드 수정 후 백엔드 재배포
CloudShell에서 `deploy_backend.sh` 실행 → EC2에서 `sudo bash /opt/golf-booking/deploy/ec2/redeploy.sh`

## 4. 배포 후 검증 체크리스트

### 기능 연동
- [ ] `https://<CF 도메인>/` 고객 화면이 열리고 티타임 그리드가 뜬다 (개발자 도구 Network에서 `/api/tee-times`가 **같은 도메인**으로 200)
- [ ] `https://<CF 도메인>/api/health` → `"database":"mysql"`, `"db_connected":true`, `"env":"aws"`
- [ ] 예약 신청 → 확정 → 관리자 화면 체크인 → 완료 / 노쇼, 통계 KPI 변화
- [ ] 스코어카드 업로드 후 썸네일이 `/uploads/...`로 표시된다 (CloudFront → ALB 경로)
- [ ] CloudShell에서 전체 API 자동 검증: `python3 tests/smoke_test.py https://<CF 도메인>` → 23개 통과
- [ ] 데이터가 RDS에 저장되는지: EC2에서 `mysql -h <RDS 엔드포인트> -u admin -p golfdb -e "SELECT status, COUNT(*) FROM reservations GROUP BY status;"`

### CORS
- [ ] CloudFront 경유는 같은 출처라 브라우저 콘솔에 CORS 오류가 없다
- [ ] 허용 출처 사전 요청 (CloudShell):
  ```bash
  curl -si -X OPTIONS http://<ALB DNS>/api/reservations \
    -H "Origin: https://<CF 도메인>" -H "Access-Control-Request-Method: POST" \
    -H "Access-Control-Request-Headers: content-type" | grep -i "HTTP/\|access-control-allow-origin"
  ```
  → `200` + `access-control-allow-origin: https://<CF 도메인>`
- [ ] 허용 안 된 출처(`-H "Origin: https://evil.example"`)는 `400`이고 allow-origin 헤더가 없다
- [ ] (선택) S3 웹사이트 주소로 직접 시연할 경우: `deploy_frontend.sh <버킷> "" http://<ALB DNS>`로 API_BASE 지정 + `CORS_ORIGINS`에 S3 웹사이트 주소 추가

### 보안 그룹 인바운드
- [ ] `curl -m 5 http://<EC2 퍼블릭 IP>:8000/api/health` → **타임아웃** (8000은 ALB에서만 허용)
- [ ] `nc -zv -w 5 <RDS 엔드포인트> 3306` CloudShell에서 → **실패** (퍼블릭 액세스 없음, 프라이빗 서브넷)
- [ ] 같은 명령을 EC2에서 → **성공** (ec2-sg → rds-sg 3306)
- [ ] `http://<ALB DNS>/api/health` → 200 (alb-sg 80 허용)

### 보안 그룹 아웃바운드 / 권한
- [ ] EC2에서 `aws secretsmanager get-secret-value --secret-id golf/rds/mysql --region us-east-1 --query Name` 성공 (443 아웃바운드 + LabRole 권한)
- [ ] EC2에서 `curl -sI https://pypi.org | head -1` 성공 (패키지 설치 경로)
- [ ] 대상 그룹 `golf-api-tg` 상태 healthy (alb-sg → ec2-sg 8000 아웃바운드)

### 복원력
- [ ] EC2 재부팅 후 서비스 자동 기동(`systemctl status golf-api`), 대상 그룹 다시 healthy
- [ ] Learner Lab 세션 재시작 후에도 CloudFront URL 그대로 동작 (ALB DNS는 고정, EC2 퍼블릭 IP 변경 무관)
- [ ] 화면의 날짜·시간이 한국 시간 기준 (EC2 `timedatectl` → Asia/Seoul)

## 5. 문제 해결

| 증상 | 원인 / 조치 |
|---|---|
| CloudFront에서 `/api/*` 502 | ALB 대상 unhealthy → EC2 `journalctl -u golf-api`, ec2-sg 8000 ← alb-sg 확인 |
| ALB 504 | alb-sg 아웃바운드 8000 또는 ec2-sg 인바운드 누락 |
| `NoCredentialsError` | EC2 IAM 인스턴스 프로파일이 LabInstanceProfile이 아님 → 작업 → 보안 → IAM 역할 수정 |
| `AccessDeniedException` (secretsmanager) | 리전 불일치(`AWS_REGION`) 또는 시크릿 이름 오타 |
| `Can't connect to MySQL server` | rds-sg 3306 ← ec2-sg, ec2-sg 아웃바운드 3306, 시크릿의 host 확인 |
| `Unknown database 'golfdb'` | RDS 초기 DB 이름 미지정 → EC2에서 `mysql -h ... -e "CREATE DATABASE golfdb CHARACTER SET utf8mb4"` |
| CloudFront `/`에서 403 AccessDenied | 기본 루트 객체 `index.html` 누락 또는 버킷 정책(OAC) 미적용 |
| 화면은 뜨는데 API가 404 | CloudFront 동작 `/api/*`가 ALB 오리진을 가리키는지, 우선순위가 기본(*)보다 위인지 |
| POST가 403 (CloudFront) | `/api/*` 동작의 허용 메서드에 POST 포함 여부 |
| 시간이 9시간 어긋남 | EC2 시간대 → `sudo timedatectl set-timezone Asia/Seoul && sudo systemctl restart golf-api` |
| user-data 실패 | `/var/log/golf-user-data.log`, 배포 버킷 경로 `releases/golf-booking.zip` 확인 |

## 6. 정리 (크레딧 절약)
발표 후 삭제 순서: CloudFront 배포 비활성화 → 삭제 → ALB → 대상 그룹 → EC2 종료 → RDS 삭제(최종 스냅샷 생략) → 시크릿 삭제 → S3 버킷 비우고 삭제 → VPC 삭제.
