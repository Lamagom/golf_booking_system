"""어댑터 팩토리. 환경변수(설정값)에 따라 구현체를 고르며, 프로세스당 하나의 인스턴스를 공유합니다.
API(EC2)와 Lambda 워커가 같은 팩토리를 사용하므로 로컬과 AWS의 동작 경로가 같습니다."""
import os
from functools import lru_cache

from ..config import DATA_DIR, UPLOAD_DIR, settings
from .base import CacheAdapter, LockAdapter, MetricsAdapter, NotifierAdapter, OCRAdapter, QueueAdapter, StorageAdapter


def _storage(backend: str) -> StorageAdapter:
    from .storage import LocalStorageAdapter, S3StorageAdapter
    return {"local": lambda: LocalStorageAdapter(UPLOAD_DIR, "/uploads"),
            "s3": lambda: S3StorageAdapter(settings.S3_BUCKET, settings.AWS_REGION)}[backend]()


def _lock(backend: str) -> LockAdapter:
    from .lock import DynamoDBLockAdapter, LocalLockAdapter
    return {"local": LocalLockAdapter,
            "dynamodb": lambda: DynamoDBLockAdapter(settings.LOCK_TABLE, settings.AWS_REGION)}[backend]()


def _cache(backend: str) -> CacheAdapter:
    from .cache import LocalCacheAdapter, NoCacheAdapter, RedisCacheAdapter
    return {"local": LocalCacheAdapter, "none": NoCacheAdapter,
            "redis": lambda: RedisCacheAdapter(settings.REDIS_URL)}[backend]()


def _queue(backend: str) -> QueueAdapter:
    from .message_queue import LocalQueueAdapter, SQSQueueAdapter
    return {"local": LocalQueueAdapter,
            "sqs": lambda: SQSQueueAdapter(settings.SQS_QUEUE_URL, settings.AWS_REGION, settings.SQS_DLQ_URL)}[backend]()


def _ocr(backend: str) -> OCRAdapter:
    from .ocr import DummyOCRAdapter, RekognitionOCRAdapter
    return {"dummy": DummyOCRAdapter, "rekognition": lambda: RekognitionOCRAdapter(settings.AWS_REGION)}[backend]()


def _notifier(backend: str) -> NotifierAdapter:
    from .notifier import LocalNotifierAdapter, SNSNotifierAdapter
    return {"local": lambda: LocalNotifierAdapter(DATA_DIR / "notifications.log"),
            "sns": lambda: SNSNotifierAdapter(settings.SNS_TOPIC_ARN, settings.AWS_REGION)}[backend]()


def _metrics(backend: str) -> MetricsAdapter:
    from .metrics import CloudWatchMetricsAdapter, EMFMetricsAdapter, LocalMetricsAdapter
    service = os.getenv("AWS_LAMBDA_FUNCTION_NAME", "api")
    return {"local": LocalMetricsAdapter,
            "cloudwatch": lambda: CloudWatchMetricsAdapter(settings.METRICS_NAMESPACE, settings.AWS_REGION),
            "emf": lambda: EMFMetricsAdapter(settings.METRICS_NAMESPACE, service)}[backend]()


def _build(kind: str, factory, backend: str):
    try:
        return factory(backend)
    except KeyError as exc:
        raise RuntimeError(f"지원하지 않는 {kind} 백엔드: {backend}") from exc


@lru_cache
def get_storage() -> StorageAdapter:
    return _build("storage", _storage, settings.STORAGE_BACKEND)


@lru_cache
def get_lock() -> LockAdapter:
    return _build("lock", _lock, settings.LOCK_BACKEND)


@lru_cache
def get_cache() -> CacheAdapter:
    return _build("cache", _cache, settings.CACHE_BACKEND)


@lru_cache
def get_queue() -> QueueAdapter:
    return _build("queue", _queue, settings.QUEUE_BACKEND)


@lru_cache
def get_ocr() -> OCRAdapter:
    return _build("ocr", _ocr, settings.OCR_BACKEND)


@lru_cache
def get_notifier() -> NotifierAdapter:
    return _build("notifier", _notifier, settings.NOTIFIER_BACKEND)


@lru_cache
def get_metrics() -> MetricsAdapter:
    return _build("metrics", _metrics, settings.METRICS_BACKEND)


__all__ = ["get_storage", "get_lock", "get_cache", "get_queue", "get_ocr", "get_notifier", "get_metrics"]
