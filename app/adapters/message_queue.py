"""큐 어댑터: 메모리 큐+워커 스레드 / Amazon SQS.

메시지 형식(공통): {"id", "topic", "payload", "published_at"}
로컬 큐도 SQS처럼 '최대 3회 시도 → 실패 시 DLQ'를 흉내 내므로 장애 시나리오를 로컬에서 먼저 확인할 수 있습니다.
"""
import json
import logging
import queue
import threading
import uuid
from collections import defaultdict, deque
from datetime import datetime
from typing import Any, Callable

from .base import QueueAdapter

log = logging.getLogger("golf.queue")
MAX_RECEIVE_COUNT = 3  # SQS 재드라이브 정책 maxReceiveCount와 동일하게 맞춤
CURRENT = threading.local()  # 로컬 워커가 처리 중인 메시지의 시도 횟수 (SQS ApproximateReceiveCount 흉내)


def make_message(topic: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"id": uuid.uuid4().hex, "topic": topic, "payload": payload,
            "published_at": datetime.now().isoformat(timespec="seconds")}


class LocalQueueAdapter(QueueAdapter):
    def __init__(self):
        self._q: "queue.Queue[dict[str, Any] | None]" = queue.Queue()
        self._handlers: dict[str, list[Callable[[dict[str, Any]], None]]] = defaultdict(list)
        self._thread: threading.Thread | None = None
        self.dlq: deque[dict[str, Any]] = deque(maxlen=50)
        self.processed = 0

    def publish(self, topic: str, payload: dict[str, Any]) -> str:
        message = make_message(topic, payload)
        message["receive_count"] = 0
        self._q.put(message)
        log.info("queue publish %s %s", topic, message["id"])
        return message["id"]

    def subscribe(self, topic: str, handler: Callable[[dict[str, Any]], None]) -> None:
        self._handlers[topic].append(handler)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="local-queue-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put(None)
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while True:
            message = self._q.get()
            if message is None:
                break
            message["receive_count"] += 1
            CURRENT.receive_count = message["receive_count"]
            try:
                for handler in self._handlers.get(message["topic"], []):
                    handler(message["payload"])
                self.processed += 1
            except Exception as exc:
                log.warning("queue handler failed (%s/%s): %s %s", message["receive_count"], MAX_RECEIVE_COUNT,
                            message["topic"], exc)
                if message["receive_count"] >= MAX_RECEIVE_COUNT:
                    message["error"] = str(exc)
                    self.dlq.appendleft(message)
                    log.error("moved to DLQ: %s", message["id"])
                else:
                    self._q.put(message)
            finally:
                self._q.task_done()

    def stats(self) -> dict[str, Any]:
        return {"backend": "local", "pending": self._q.qsize(), "processed": self.processed,
                "dlq": len(self.dlq), "dlq_messages": [
                    {"id": m["id"], "topic": m["topic"], "error": m.get("error"),
                     "reservation_id": m["payload"].get("reservation_id")} for m in list(self.dlq)[:10]]}


class SQSQueueAdapter(QueueAdapter):
    """API(EC2)는 발행만 하고, 소비는 SQS 트리거가 연결된 Lambda(booking_worker)가 담당합니다."""

    def __init__(self, queue_url: str, region: str, dlq_url: str = ""):
        import boto3

        if not queue_url:
            raise RuntimeError("SQS_QUEUE_URL 환경변수가 필요합니다.")
        self.queue_url = queue_url
        self.dlq_url = dlq_url
        self.sqs = boto3.client("sqs", region_name=region)

    def publish(self, topic: str, payload: dict[str, Any]) -> str:
        message = make_message(topic, payload)
        res = self.sqs.send_message(
            QueueUrl=self.queue_url,
            MessageBody=json.dumps(message, ensure_ascii=False, default=str),
            MessageAttributes={"topic": {"DataType": "String", "StringValue": topic}},
        )
        log.info("sqs send %s %s", topic, res["MessageId"])
        return res["MessageId"]

    def subscribe(self, topic: str, handler: Callable[[dict[str, Any]], None]) -> None:
        return None  # 소비자는 Lambda

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def _depth(self, url: str) -> dict[str, Any]:
        attrs = self.sqs.get_queue_attributes(
            QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
        )["Attributes"]
        return {"visible": int(attrs.get("ApproximateNumberOfMessages", 0)),
                "in_flight": int(attrs.get("ApproximateNumberOfMessagesNotVisible", 0))}

    def stats(self) -> dict[str, Any]:
        info: dict[str, Any] = {"backend": "sqs"}
        try:
            info["queue"] = self._depth(self.queue_url)
            if self.dlq_url:
                info["dlq"] = self._depth(self.dlq_url)["visible"]
        except Exception as exc:
            info["error"] = str(exc)
        return info


def parse_sqs_record(record: dict[str, Any]) -> dict[str, Any]:
    """Lambda SQS 이벤트 레코드 → 공통 메시지 형식."""
    body = json.loads(record["body"])
    if "topic" not in body:  # 다른 생산자가 보낸 메시지 대비
        attrs = record.get("messageAttributes", {})
        body = {"topic": attrs.get("topic", {}).get("stringValue", "unknown"), "payload": body}
    body["receive_count"] = int(record.get("attributes", {}).get("ApproximateReceiveCount", "1"))
    return body
