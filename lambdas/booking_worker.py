"""booking_worker: SQS → RDS 예약 확정 → SNS 알림.

트리거: SQS golf-booking-queue (배치 크기 10, '배치 항목 실패 보고' 활성화)
처리 토픽:
  booking.requested       → LOCKED 예약을 CONFIRMED로 확정, DynamoDB 선점 잠금 해제, 확정 알림
  reservation.cancelled / checked_in / completed / no_show / confirmed → SNS 알림 발송
실패한 메시지만 batchItemFailures로 돌려보내 재시도하고, 3회 실패하면 SQS가 DLQ로 옮깁니다.
"""
from app import services
from app.adapters.message_queue import parse_sqs_record

from .common import SessionLocal, log, log_json


def handler(event, context):
    failures = []
    for record in event.get("Records", []):
        message_id = record.get("messageId")
        try:
            msg = parse_sqs_record(record)
            result = services.consume_message(SessionLocal, msg["topic"], msg["payload"], msg.get("receive_count"))
            log_json(worker="booking_worker", message_id=message_id, topic=msg["topic"],
                     receive_count=msg.get("receive_count"), result_status=result.get("status"),
                     reservation_id=result.get("id") or result.get("reservation_id"), outcome="ok")
        except Exception as exc:
            log.exception("메시지 처리 실패 %s", message_id)
            log_json(worker="booking_worker", message_id=message_id, outcome="error", error=str(exc))
            failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failures}
