"""'클라우드 흐름' 패널용 단계 기록.

앱이 AWS 서비스를 한 번 부를 때마다 (어느 서버/Lambda가, 어떤 서비스에, 무엇을, 몇 ms) 한 줄을 남깁니다.
API 서버(EC2 여러 대)와 Lambda 4종이 같은 RDS 테이블(cloud_events)에 쓰므로, 운영시스템의 패널 한 화면에서
"요청 → DynamoDB → SQS → Lambda → SNS → Lambda" 흐름이 시간 순서대로 보입니다.

- 요청/메시지 단위로 collect() 안에서 모았다가 끝난 뒤 별도 세션으로 한 번에 저장 (업무 트랜잭션과 분리)
- 기록 실패는 업무에 영향 없음 (경고 로그만)
"""
import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import delete, select

from .config import settings

log = logging.getLogger("golf.trace")
_buf: ContextVar[Optional[list]] = ContextVar("cloud_trace_buf", default=None)
_quiet: ContextVar[bool] = ContextVar("cloud_trace_quiet", default=False)
_last_cleanup = [0.0]

# 백엔드별 화면 이름: AWS 모드면 실제 서비스 이름, 로컬이면 무엇으로 대신하는지
_LABELS = {
    "cache": {"redis": "Redis", "local": "캐시(로컬 메모리)", "none": "캐시 없음"},
    "lock": {"dynamodb": "DynamoDB", "local": "잠금(로컬 메모리)"},
    "queue": {"sqs": "SQS", "local": "큐(로컬 스레드)"},
    "notifier": {"sns": "SNS", "local": "알림(로컬 파일)"},
    "storage": {"s3": "S3", "local": "파일(로컬 디스크)"},
    "ocr": {"rekognition": "Rekognition", "dummy": "OCR(더미)"},
}
_WORKERS = {"booking": "booking_worker", "notify": "notify_worker", "ocr": "score_ocr_worker", "batch": "batch_worker"}


def label(kind: str) -> str:
    """노드 종류 → 화면에 보일 서비스 이름."""
    if kind == "db":
        from .database import engine
        return "RDS MySQL" if engine.dialect.name == "mysql" else "SQLite(로컬 DB)"
    if kind.startswith("worker."):
        name = _WORKERS.get(kind.split(".", 1)[1], kind)
        return f"Lambda {name}" if in_lambda() or settings.QUEUE_BACKEND == "sqs" else f"로컬 워커 {name}"
    backend = getattr(settings, f"{kind.upper()}_BACKEND", "")
    return _LABELS.get(kind, {}).get(backend, kind)


def in_lambda() -> bool:
    return bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))


def origin() -> str:
    fn = os.getenv("AWS_LAMBDA_FUNCTION_NAME")
    if fn:
        return f"Lambda {fn}"
    from .instance import served_by
    return f"EC2 {served_by()['label']}" if settings.APP_ENV == "aws" else f"서버 {served_by()['label']}"


def now_ms() -> int:
    return int(time.time() * 1000)


def emit(flow: str, node: str, action: str, ref: Optional[str] = None, status: str = "ok",
         t: Optional["Timer"] = None, service: Optional[str] = None, where: Optional[str] = None,
         force: bool = False) -> None:
    """단계 1건 기록. t(Timer)를 주면 시작 시각·걸린 시간을 함께 남김.
    collect() 안이면 모았다가 저장, 밖이면 바로 저장. quiet() 안에서는 force=True인 것만 기록."""
    if not settings.CLOUD_TRACE or (_quiet.get() and not force):
        return
    ms = t.ms if t else None
    ev = {"ts_ms": t.start_ms if t else now_ms(), "flow": flow, "node": node, "service": (service or label(node))[:40],
          "action": action[:255], "ref": ref[:60] if ref else None, "status": status,
          "origin": (where or origin())[:80], "ms": int(round(ms)) if ms is not None else None}
    buf = _buf.get()
    if buf is not None:
        buf.append(ev)
    else:
        _write([ev])


@contextmanager
def collect():
    """요청 1건 / 메시지 1건 동안의 기록을 모았다가 끝나면(예외여도) 저장."""
    buf: list = []
    token = _buf.set(buf)
    try:
        yield buf
    finally:
        _buf.reset(token)
        if buf:
            _write(buf)


@contextmanager
def quiet():
    """배치처럼 같은 단계가 수십 번 반복될 때: 안쪽 기록은 생략하고 요약(force=True)만 남김."""
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


class Timer:
    def __init__(self):
        self.t = time.perf_counter()
        self.start_ms = now_ms()

    @property
    def ms(self) -> float:
        return (time.perf_counter() - self.t) * 1000


def _write(events: list[dict[str, Any]]) -> None:
    if not events or not settings.CLOUD_TRACE:
        return
    try:
        from .database import SessionLocal
        from .models import CloudEvent
        with SessionLocal() as db:
            db.add_all(CloudEvent(**e) for e in events)
            db.commit()
            if time.time() - _last_cleanup[0] > 600:   # 10분에 한 번 오래된 기록 정리
                _last_cleanup[0] = time.time()
                cutoff = int((datetime.now() - timedelta(hours=settings.CLOUD_TRACE_KEEP_HOURS)).timestamp() * 1000)
                db.execute(delete(CloudEvent).where(CloudEvent.ts_ms < cutoff))
                db.commit()
    except Exception as exc:   # 테이블이 아직 없거나 DB 장애: 업무는 계속
        log.warning("클라우드 흐름 기록 실패: %s", exc)


def list_events(db, after_id: int = 0, limit: int = 150) -> dict[str, Any]:
    from .models import CloudEvent
    stmt = select(CloudEvent)
    if after_id:
        stmt = stmt.where(CloudEvent.id > after_id).order_by(CloudEvent.id.asc()).limit(limit)
        rows = db.scalars(stmt).all()
    else:
        rows = list(reversed(db.scalars(stmt.order_by(CloudEvent.id.desc()).limit(limit)).all()))
    return {"events": [{"id": e.id, "ts_ms": e.ts_ms, "flow": e.flow, "node": e.node, "service": e.service,
                        "action": e.action, "ref": e.ref, "status": e.status, "origin": e.origin, "ms": e.ms}
                       for e in rows],
            "labels": {k: label(k) for k in ("cache", "lock", "db", "queue", "notifier", "storage", "ocr",
                                             "worker.booking", "worker.notify", "worker.ocr", "worker.batch")}}


def clear(db) -> int:
    from .models import CloudEvent
    n = db.execute(delete(CloudEvent)).rowcount
    db.commit()
    return n or 0
