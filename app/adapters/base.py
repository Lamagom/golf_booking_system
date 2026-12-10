"""어댑터 인터페이스. 비즈니스 로직은 이 인터페이스에만 의존하고, 구현체는 환경변수로 교체합니다.

로컬 구현                    → AWS 구현 (Phase 3)
StorageAdapter  : 로컬 디스크     → Amazon S3 (Presigned POST/GET)
LockAdapter     : 프로세스 메모리  → Amazon DynamoDB 조건부 쓰기 (TTL)
CacheAdapter    : 프로세스 메모리  → Amazon ElastiCache for Redis
QueueAdapter    : 메모리 큐+스레드 → Amazon SQS (+ DLQ, Lambda 소비자)
OCRAdapter      : 더미 파서       → Amazon Rekognition DetectText
NotifierAdapter : 콘솔/파일 로그   → Amazon SNS (Lambda notify_worker 구독, 메일 없음)
MetricsAdapter  : 로그           → Amazon CloudWatch (PutMetricData / EMF)
"""
from abc import ABC, abstractmethod
from typing import Any, Callable, Optional


class StorageAdapter(ABC):
    @abstractmethod
    def save(self, key: str, data: bytes, content_type: str) -> str:
        """객체를 저장하고 접근 URL을 반환."""

    @abstractmethod
    def read(self, key: str) -> bytes:
        """저장된 객체의 바이트를 반환."""

    @abstractmethod
    def get_url(self, key: str) -> str:
        """조회용 URL (S3는 Presigned GET)."""

    @abstractmethod
    def presign_upload(self, key: str, content_type: str, max_bytes: int, expires: int) -> dict[str, Any]:
        """브라우저 직접 업로드 정보 {"url", "fields"} (multipart/form-data POST)."""


class LockAdapter(ABC):
    @abstractmethod
    def acquire(self, key: str, ttl_seconds: int) -> Optional[str]:
        """비차단 잠금 획득. 성공 시 토큰, 이미 잠겨 있으면 None."""

    @abstractmethod
    def release(self, key: str, token: str) -> bool:
        """본인 토큰일 때만 잠금 해제."""


class CacheAdapter(ABC):
    @abstractmethod
    def get(self, key: str) -> Optional[str]: ...

    @abstractmethod
    def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    @abstractmethod
    def incr(self, key: str) -> int:
        """버전 키 증가 (캐시 무효화용)."""

    def raw_get(self, key: str) -> Optional[str]:
        """히트/미스 통계에 넣지 않는 조회 (버전 키 읽기용)."""
        return self.get(key)

    def stats(self) -> dict[str, Any]:
        return {}


class QueueAdapter(ABC):
    @abstractmethod
    def publish(self, topic: str, payload: dict[str, Any]) -> str:
        """메시지를 발행하고 메시지 ID를 반환."""

    @abstractmethod
    def subscribe(self, topic: str, handler: Callable[[dict[str, Any]], None]) -> None:
        """토픽 소비자 등록 (로컬 전용, SQS는 Lambda가 소비)."""

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    def stats(self) -> dict[str, Any]:
        return {}


class OCRAdapter(ABC):
    @abstractmethod
    def parse_scorecard(self, data: bytes, filename: str) -> dict[str, Any]:
        """스코어카드 이미지를 분석해 홀별 스코어/합계를 반환."""


class NotifierAdapter(ABC):
    channel = "base"

    @abstractmethod
    def send(self, to: str, subject: str, message: str, notification_id: Optional[int] = None) -> dict[str, Any]:
        """알림 발송 (to = 가린 휴대폰 번호). 반환값은 발송 결과(메시지 ID 등)."""


class MetricsAdapter(ABC):
    @abstractmethod
    def put(self, name: str, value: float = 1.0, unit: str = "Count", **dimensions: str) -> None: ...

    def snapshot(self) -> dict[str, float]:
        return {}
