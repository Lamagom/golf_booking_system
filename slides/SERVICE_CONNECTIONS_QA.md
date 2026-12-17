# 서비스 연결 예상 질문 (교수님 대비)

답할 때는 항상 이 순서로 말하면 됩니다: **무엇이 무엇을 부르나 → 어떻게 연결했나(설정) → 왜 이렇게 했나 → 끊기면 어떻게 되나.**

## 1. 연결 지도 (요청 순서대로)

| # | 연결 | 어떻게 연결했나 | 왜 | 끊기면 |
|---|---|---|---|---|
| 1 | 사용자 → ALB → EC2 2대 | Elastic Beanstalk가 ALB·대상 그룹·Auto Scaling을 만듦. 헬스 체크 `/api/health` 15초마다, 3번 실패하면 제외 | 두 AZ에 나눠 보내고 죽은 서버를 뺌 | 그 서버만 빠지고 Auto Scaling이 새 서버를 띄움 |
| 2 | EC2 → RDS MySQL | 시작할 때 **Secrets Manager**에서 접속 정보를 읽음. 보안 그룹 `golf-rds-sg`가 앱·Lambda에서 오는 3306만 허용, RDS는 프라이빗 서브넷 | 비밀번호가 코드에 없음, 인터넷에서 DB 접근 불가 | `/api/health`가 503 → ALB가 그 서버를 뺌 |
| 3 | EC2 → Redis | `golf-ops` EC2의 6379(보안 그룹으로 앱만 허용). 조회 결과를 30초 저장(cache-aside) | 조회가 예약보다 훨씬 많음 → DB 부하 감소 | 캐시 MISS로 처리하고 RDS에서 읽음(느려질 뿐 동작) |
| 4 | EC2 → DynamoDB | boto3, 권한은 인스턴스 프로필(LabRole). `put_item` + `ConditionExpression`, `expires_at` TTL | 여러 서버 사이에서 원자적으로 1명만 선점 | 예약만 실패(409/5xx), 조회는 정상. 잠금은 TTL로 자동 만료 |
| 5 | EC2 → SQS | `send_message` 후 API는 **202**로 바로 응답 | 몰림을 큐가 흡수, 확정은 따로 처리 | 발행 실패 시 방금 만든 예약을 취소하고 503 (잠긴 채 남지 않음) |
| 6 | SQS → Lambda booking_worker | **이벤트 소스 매핑**(배치 10, `ReportBatchItemFailures`). 가시성 제한 20초, 3번 실패 → **DLQ**(RedrivePolicy) | 서버가 큐를 폴링할 필요 없음, 실패한 메시지만 재시도 | 메시지는 큐에 남아 재시도, 3번이면 DLQ에 보관 |
| 7 | Lambda → RDS | Lambda를 **같은 VPC 프라이빗 서브넷**에 두고 `golf-lambda-sg`로 3306 접근, 접속 정보는 Secrets Manager | 서버와 같은 원장(RDS)을 씀 | 예외 → SQS 재시도 → DLQ |
| 8 | Lambda → SNS · Rekognition · Secrets Manager | 프라이빗 서브넷이라 인터넷이 없음 → **golf-ops NAT 인스턴스** 경유 | NAT 게이트웨이($0.045/h) 대신 EC2 한 대로 비용 절감 | NAT가 죽으면 알림·OCR 실패 → 재시도/DLQ (S3·DynamoDB는 아래 엔드포인트라 영향 없음) |
| 9 | Lambda → S3 · DynamoDB | **VPC 게이트웨이 엔드포인트**(무료) | NAT를 안 거쳐 빠르고 비용 0 | - |
| 10 | SNS → Lambda notify_worker | SNS 주제 `golf-notifications`, `golf-alerts`에 **lambda 프로토콜 구독** + `lambda add_permission`(SNS가 호출 허용) | 발행하는 쪽은 누가 받는지 몰라도 됨(팬아웃). 문자 대행사 연결 자리 | SNS가 자동 재시도 |
| 11 | 브라우저 → S3 | 서버가 **Presigned POST**(형식·크기 조건, 몇 분 유효) 발급, 버킷 CORS는 서비스 주소만 허용, 버킷은 비공개 | 파일 트래픽이 서버를 안 지남 | 업로드만 실패, 다른 기능 영향 없음 |
| 12 | S3 → Lambda score_ocr_worker | **버킷 이벤트 알림** `s3:ObjectCreated:*`, 접두사 `scorecards/` + `add_permission` | 업로드되는 순간 자동 처리, 서버가 감시할 필요 없음 | S3가 비동기 호출 재시도 |
| 13 | Lambda → Rekognition | `detect_text`(LabRole 권한, NAT 경유) → 18홀 점수로 파싱 → RDS 저장 → SNS | 학습 없이 바로 쓰는 OCR | 점수 상태를 실패로 기록, 직원이 수동 입력 |
| 14 | EventBridge Scheduler → Lambda batch_worker | 일정 3개(`cron(10 0 * * ? *)` 등, **시간대 Asia/Seoul**), 대상 = Lambda | 서버가 2대여도 정확히 한 번 실행, 서버에 cron 없음 | 다음 주기에 다시 실행(노쇼·선점 반환은 30분/5분 주기) |
| 15 | CloudWatch → SNS → notify_worker | 경보 `golf-dlq-not-empty`(DLQ ≥ 1), `golf-booking-worker-errors` → `AlarmActions`=SNS `golf-alerts` | 사람이 콘솔을 안 봐도 이상을 앎 | - |
| 16 | EC2 ↔ Parameter Store | 직원 로그인 서명 키 `/golf/auth-secret`(SecureString)를 모든 서버가 같이 읽음 | 서버 A에서 받은 토큰을 서버 B도 인정 → 서버가 상태를 갖지 않음 | 시작 시 읽기 실패하면 로그 남기고 실패 |
| 17 | 전체 ↔ IAM | 새 역할 없이 **LabRole**(EC2 인스턴스 프로필, Lambda 실행 역할, Scheduler 역할) | Learner Lab 제약, 코드에 액세스 키 0개 | - |

## 2. 자주 나올 질문과 한 문단 답

**Q. 서버(EC2)와 Lambda는 어떻게 이어져 있나요? 직접 부르나요?**
직접 부르지 않습니다. 서버는 SQS에 메시지를 넣기만 하고, Lambda는 SQS 이벤트 소스 매핑으로 자동 실행됩니다. 둘은 큐와 같은 RDS로만 이어져 있어서, 한쪽이 바빠도 다른 쪽이 막히지 않습니다.

**Q. SQS랑 SNS를 둘 다 쓴 이유는?**
SQS는 "한 명이 꼭 처리해야 하는 일"(예약 확정)에, SNS는 "여러 곳에 알려야 하는 일"(문자, 운영 알람)에 썼습니다. SQS는 실패하면 재시도와 DLQ가 있고, SNS는 구독자를 늘리기만 하면 받는 곳이 늘어납니다(예: 나중에 문자 대행사, 슬랙).

**Q. 왜 Lambda를 VPC 안에 넣었나요? 그럼 인터넷은?**
RDS가 프라이빗 서브넷에 있어서 Lambda도 같은 VPC에 있어야 접근할 수 있습니다. 대신 인터넷이 없어서, S3·DynamoDB는 무료 게이트웨이 엔드포인트로, SNS·Rekognition·Secrets Manager는 NAT 인스턴스로 나갑니다.

**Q. 같은 메시지가 두 번 오면 예약이 두 번 확정되나요?**
아닙니다. 워커는 "예약이 아직 LOCKED일 때만" 확정하고 이미 확정·취소된 건은 건너뜁니다(멱등). SQS 표준 대기열은 같은 메시지를 두 번 줄 수 있어서 이렇게 만들었습니다.

**Q. DynamoDB 잠금과 RDS 상태가 어긋나면?**
DynamoDB 잠금은 TTL로 몇 분 뒤 자동 만료되고, RDS LOCKED는 batch_worker가 5분 뒤 반환합니다. 그리고 RDS에서도 "AVAILABLE이고 버전이 같을 때만" 바꾸는 조건부 UPDATE로 2차 검증해서, 잠금이 어긋나도 중복 예약은 생기지 않습니다.

**Q. 서버가 여러 대인데 로그인은 어떻게 유지되나요?**
세션을 서버 메모리에 두지 않고 서명된 토큰을 씁니다. 서명 키는 Parameter Store에 하나만 두고 모든 서버가 같이 읽어서, 어느 서버가 받아도 같은 결과입니다.

**Q. 각 서비스는 어떤 권한으로 서로 부르나요?**
사람 키는 없고 IAM 역할(LabRole)로 부릅니다. 다만 S3 → Lambda, SNS → Lambda처럼 "다른 서비스가 내 Lambda를 부르는" 경우는 Lambda 쪽에 호출 허용(`add_permission`)을 따로 넣었습니다.

**Q. 어디서 연결이 끊겼는지 어떻게 아나요?**
API 서버와 Lambda가 각 단계를 RDS `cloud_events`에 기록해서 "클라우드 흐름 창"에 실시간으로 보입니다. 운영에서는 CloudWatch 로그·경보(DLQ, Lambda 오류)가 SNS로 알려 줍니다.

**Q. CloudFront는 그림에 있는데 왜 없나요?**
설계에는 넣었지만 Learner Lab 권한(`cloudfront:CreateDistribution`)이 막혀 있어서 만들 수 없었습니다. 실제 계정에서는 S3(화면)와 ALB(`/api/*`)를 CloudFront 한 주소로 묶으면 됩니다.
