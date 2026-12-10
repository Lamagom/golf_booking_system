"""Lambda 공통: 로깅, 세션. 콜드 스타트 시 한 번 Secrets Manager → RDS 연결을 준비하고 재사용합니다."""
import json
import logging
import os

os.environ.setdefault("METRICS_BACKEND", "emf")  # Lambda는 EMF(표준 출력)로 CloudWatch 지표 전송
os.environ.setdefault("QUEUE_BACKEND", "sqs")
os.environ.setdefault("SERVE_FRONTEND", "false")

logging.getLogger().setLevel(logging.INFO)
log = logging.getLogger("golf.lambda")

from app.database import SessionLocal  # noqa: E402  (환경변수 설정 후 import)


def log_json(**fields) -> None:
    print(json.dumps(fields, ensure_ascii=False, default=str))


__all__ = ["SessionLocal", "log", "log_json"]
