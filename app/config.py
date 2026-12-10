"""환경 설정. 모든 값은 환경변수로 덮어쓸 수 있어 로컬과 AWS에서 같은 코드를 사용합니다.

DB 접속 정보 결정 순서
  1) DATABASE_URL 환경변수가 있으면 그대로 사용
  2) DB_SECRET_ID가 있으면 AWS Secrets Manager에서 읽어 RDS MySQL URL 생성 (Phase 2)
  3) 둘 다 없으면 로컬 SQLite (Phase 1)
"""
import json
import logging
import os
from pathlib import Path
from urllib.parse import quote_plus

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "uploads")))
FRONTEND_DIR = BASE_DIR / "frontend"

log = logging.getLogger("golf.config")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def load_db_secret(secret_id: str, region: str) -> dict:
    """Secrets Manager에서 DB 자격 증명(JSON)을 읽음. EC2에서는 LabInstanceProfile(LabRole) 권한을 사용."""
    import boto3  # 로컬(SQLite) 실행 시에는 불필요하므로 지연 import

    client = boto3.client("secretsmanager", region_name=region)
    value = client.get_secret_value(SecretId=secret_id)
    return json.loads(value["SecretString"])


def build_mysql_url(secret: dict) -> str:
    """'RDS 데이터베이스 자격 증명' 유형의 시크릿 JSON → SQLAlchemy URL.
    시크릿에 host/dbname이 없으면 DB_HOST / DB_NAME 환경변수로 보완합니다."""
    user = quote_plus(str(secret["username"]))
    password = quote_plus(str(secret["password"]))
    host = secret.get("host") or os.getenv("DB_HOST")
    if not host:
        raise RuntimeError("DB 호스트를 알 수 없습니다. 시크릿에 host를 넣거나 DB_HOST 환경변수를 설정하세요.")
    port = int(secret.get("port") or os.getenv("DB_PORT", "3306"))
    name = secret.get("dbname") or os.getenv("DB_NAME", "golfdb")
    return f"mysql+pymysql://{user}:{password}@{host}:{port}/{name}?charset=utf8mb4"


def resolve_database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    secret_id = os.getenv("DB_SECRET_ID")
    if secret_id:
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1"
        log.info("Secrets Manager에서 DB 접속 정보 로드: %s (%s)", secret_id, region)
        return build_mysql_url(load_db_secret(secret_id, region))
    return f"sqlite:///{(DATA_DIR / 'golf.db').as_posix()}"


def mask_url(url: str) -> str:
    """로그 출력용: 비밀번호 가리기."""
    if "://" in url and "@" in url:
        scheme, rest = url.split("://", 1)
        cred, host = rest.rsplit("@", 1)
        user = cred.split(":", 1)[0]
        return f"{scheme}://{user}:****@{host}"
    return url


class Settings:
    APP_ENV: str = os.getenv("APP_ENV", "local")  # local / aws

    AWS_REGION: str = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1"

    # 어댑터 선택: 로컬 기본값 / AWS 값
    STORAGE_BACKEND: str = os.getenv("STORAGE_BACKEND", "local")    # local | s3
    QUEUE_BACKEND: str = os.getenv("QUEUE_BACKEND", "local")        # local | sqs
    LOCK_BACKEND: str = os.getenv("LOCK_BACKEND", "local")          # local | dynamodb
    CACHE_BACKEND: str = os.getenv("CACHE_BACKEND", "local")        # local | redis | none
    OCR_BACKEND: str = os.getenv("OCR_BACKEND", "dummy")            # dummy | rekognition
    NOTIFIER_BACKEND: str = os.getenv("NOTIFIER_BACKEND", "local")  # local | sns
    METRICS_BACKEND: str = os.getenv("METRICS_BACKEND", "local")    # local | cloudwatch | emf(Lambda)

    # AWS 리소스 이름 (Phase 3)
    S3_BUCKET: str = os.getenv("S3_BUCKET", "")                      # 스코어카드 버킷
    SQS_QUEUE_URL: str = os.getenv("SQS_QUEUE_URL", "")              # golf-booking-queue
    SQS_DLQ_URL: str = os.getenv("SQS_DLQ_URL", "")                  # golf-booking-dlq (관리자 화면 표시용)
    LOCK_TABLE: str = os.getenv("LOCK_TABLE", "golf-teetime-locks")  # DynamoDB 테이블 (PK: lock_key)
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    SNS_TOPIC_ARN: str = os.getenv("SNS_TOPIC_ARN", "")
    METRICS_NAMESPACE: str = os.getenv("METRICS_NAMESPACE", "GolfBooking")

    # 캐시
    TEE_TIME_CACHE_TTL: int = int(os.getenv("TEE_TIME_CACHE_TTL", "30"))   # 티타임 목록 캐시 TTL(초)

    # 배치
    OPEN_DAYS_AHEAD: int = int(os.getenv("OPEN_DAYS_AHEAD", "14"))          # 정기 오픈: 오늘 + N일
    NO_SHOW_GRACE_MINUTES: int = int(os.getenv("NO_SHOW_GRACE_MINUTES", "30"))  # 티오프 후 미체크인 → 노쇼

    # 시연용 장애 주입: 예약자명에 'DLQ-TEST'가 있으면 워커가 일부러 실패 → 재시도 후 DLQ로 이동
    ALLOW_FAILURE_INJECTION: bool = _bool("ALLOW_FAILURE_INJECTION", True)
    # 시연용 '클라우드 흐름' 패널 기록 (API·Lambda가 처리 단계마다 RDS에 한 줄). 끄려면 false
    CLOUD_TRACE: bool = _bool("CLOUD_TRACE", True)
    CLOUD_TRACE_KEEP_HOURS: int = int(os.getenv("CLOUD_TRACE_KEEP_HOURS", "6"))

    # DB 커넥션 풀 (Lambda는 동시 실행마다 연결이 생기므로 작게)
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "1" if os.getenv("AWS_LAMBDA_FUNCTION_NAME") else "10"))

    # 골프장
    CLUB_NAME: str = os.getenv("CLUB_NAME", "연암 CC")
    CLUB_NAME_EN: str = os.getenv("CLUB_NAME_EN", "Yeonam CC")   # 알림 제목(영문)


    # 직원 로그인 (운영시스템 /api/admin/*). AUTH_SECRET을 정하지 않으면 서버를 다시 켤 때마다 재로그인
    STAFF_AUTH: bool = _bool("STAFF_AUTH", True)
    # 서버가 여러 대(Elastic Beanstalk/ASG)면 모든 서버가 같은 키를 써야 합니다:
    #   AUTH_SECRET(직접 지정) > AUTH_SECRET_PARAM(Systems Manager Parameter Store 이름) > 서버마다 임의값(1대일 때만)
    AUTH_SECRET: str = os.getenv("AUTH_SECRET", "")
    AUTH_SECRET_PARAM: str = os.getenv("AUTH_SECRET_PARAM", "")
    AUTH_TTL_HOURS: int = int(os.getenv("AUTH_TTL_HOURS", "12"))
    # 시연용 직원 계정 (아이디:이름:권한:PIN). 실운영에서는 DEMO_STAFF를 비우고 직원 관리 화면/DB로 등록
    DEMO_STAFF: str = os.getenv("DEMO_STAFF", "manager:김지배:MANAGER:1111,front:이프런트:FRONT:2222,"
                                              "pos:박그늘:POS:3333")

    # 고객 온라인 예약 (비회원 예약 비밀번호: 휴대폰 번호 + 숫자 4자리)
    CUSTOMER_TOKEN_MINUTES: int = int(os.getenv("CUSTOMER_TOKEN_MINUTES", "60"))   # 고객 로그인 유지 시간
    PIN_MAX_FAILS: int = int(os.getenv("PIN_MAX_FAILS", "5"))                     # 연속 실패 횟수 → 잠금
    PIN_LOCK_MINUTES: int = int(os.getenv("PIN_LOCK_MINUTES", "10"))
    DEMO_CUSTOMER_PIN: str = os.getenv("DEMO_CUSTOMER_PIN", "1234")               # 시연 고객(010-1234-5678) 비밀번호
    # 1인 예약 한도 [추정: 영남권 골프장 온라인 예약 관행] - 매크로·싹쓸이 방지. 직원 전화 예약은 예외
    LIMIT_PER_DAY: int = int(os.getenv("LIMIT_PER_DAY", "1"))                     # 같은 날 진행 중 예약 팀 수
    LIMIT_WEEKEND_PER_MONTH: int = int(os.getenv("LIMIT_WEEKEND_PER_MONTH", "2"))  # 같은 달 주말 예약 팀 수
    LIMIT_ACTIVE_TOTAL: int = int(os.getenv("LIMIT_ACTIVE_TOTAL", "4"))           # 앞으로 남은 예약 전체
    # 대기 예약 [추정]
    WAITLIST_PER_TEE: int = int(os.getenv("WAITLIST_PER_TEE", "3"))               # 티타임 1개당 대기 팀 수
    WAITLIST_PER_CUSTOMER: int = int(os.getenv("WAITLIST_PER_CUSTOMER", "3"))     # 고객 1명 동시 대기 수
    WAITLIST_OFFER_MINUTES: int = int(os.getenv("WAITLIST_OFFER_MINUTES", "30"))  # 자리가 나면 우선 예약 시간
    # 일 마감 보고서 저장 위치 (스토리지 어댑터: 로컬 uploads/ 또는 S3 버킷)
    REPORT_PREFIX: str = os.getenv("REPORT_PREFIX", "reports/daily")

    # 운영 정책 (골프장 ERP의 기준정보에 해당)
    TEE_INTERVAL_MINUTES: int = int(os.getenv("TEE_INTERVAL_MINUTES", "7"))  # 티오프 간격
    TEAM_SIZE: int = int(os.getenv("TEAM_SIZE", "4"))                         # 1팀 기준 인원
    MIN_PLAYERS: int = int(os.getenv("MIN_PLAYERS", "3"))                     # 최소 예약 인원
    CART_FEE_PER_TEAM: int = int(os.getenv("CART_FEE_PER_TEAM", "100000"))    # 카트비 (팀당, 골프장 매출)
    CADDIE_FEE_PER_TEAM: int = int(os.getenv("CADDIE_FEE_PER_TEAM", "140000"))  # 캐디피 (팀당, 캐디 직접 수령 → 매출 제외)
    CART_COUNT: int = int(os.getenv("CART_COUNT", "60"))                     # 보유 카트 대수 (체크인 시 배정)
    LOCKER_START: int = int(os.getenv("LOCKER_START", "101"))                 # 당일 락커 번호 시작

    # 예약 정책
    HOLD_MINUTES: int = int(os.getenv("HOLD_MINUTES", "5"))            # LOCKED 상태 유지 시간
    LOCK_TTL_SECONDS: int = int(os.getenv("LOCK_TTL_SECONDS", "10"))   # 애플리케이션 잠금 TTL
    NO_SHOW_PENALTY_RATE: float = float(os.getenv("NO_SHOW_PENALTY_RATE", "0.5"))  # 노쇼 위약금 (그린피 대비)
    # 예약 취소 위약금 [공개] 공정위 골프장 이용 표준약관(2022.12 개정): 이용일 기준 주중 3일 전·주말 4일 전까지 무료,
    # 그 뒤 팀 그린피(1인 그린피 x 인원, 카트비 제외) 대비 10%(주중 2일 전·주말 2~3일 전) / 20%(1일 전) / 30%(당일)
    CANCEL_FREE_DAYS_WEEKDAY: int = int(os.getenv("CANCEL_FREE_DAYS_WEEKDAY", "3"))
    CANCEL_FREE_DAYS_WEEKEND: int = int(os.getenv("CANCEL_FREE_DAYS_WEEKEND", "4"))
    CANCEL_PENALTY_RATES = {0: 0.3, 1: 0.2}                     # 남은 일수별 요율, 그 밖(2일 이상 전)은 아래 값
    CANCEL_PENALTY_RATE_EARLY: float = 0.1
    # 시연 모드: 당일이 아닌 티타임도 체크인/완료/노쇼 처리 허용 (실운영은 false)
    DEMO_MODE: bool = _bool("DEMO_MODE", True)

    # 업로드
    MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "5"))
    ALLOWED_IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}  # Rekognition 지원 형식
    PRESIGN_EXPIRES: int = int(os.getenv("PRESIGN_EXPIRES", "300"))       # Presigned URL 유효 시간(초)

    # CORS: CloudFront 한 도메인으로 묶으면 필요 없지만, S3 웹사이트 주소에서 API를 직접 부를 때 허용할 출처
    # 예) CORS_ORIGINS=https://dxxxx.cloudfront.net,http://golf-web-xxxx.s3-website-us-east-1.amazonaws.com
    CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]

    # 서버 시작 시 테이블 생성·더미 데이터 (서버 1대일 때). Beanstalk은 false로 두고 배포 때 리더 1대만 init_db.py 실행
    SEED_ON_STARTUP: bool = _bool("SEED_ON_STARTUP", True)

    # 프론트엔드를 FastAPI가 같이 서빙할지 (로컬 true / S3+CloudFront 분리 후 false 가능)
    SERVE_FRONTEND: bool = _bool("SERVE_FRONTEND", True)


settings = Settings()
