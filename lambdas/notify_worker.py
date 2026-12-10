"""notify_worker: SNS → 알림 전달 기록 (메일 없음).

트리거: SNS 주제 2개를 이 함수 하나가 구독
  golf-notifications  고객 문자 알림. 메시지 속성 notification_id로 RDS 알림 기록을 찾아 '전달됨' 표시
                      (실제 문자 발송은 여기서 SMS·알림톡 대행사 API를 부르면 됨)
  golf-alerts         CloudWatch 알람(DLQ 쌓임, Lambda 오류 등) → 운영 알람으로 알림 기록에 추가
SNS는 Lambda 호출이 실패하면 자동 재시도합니다. 발행 직후 기록이 아직 없으면 예외를 던져 재시도를 받습니다.
"""
from app import cloudtrace as trace
from app import services

from .common import SessionLocal, log, log_json


def _attr(attrs: dict, name: str):
    value = (attrs or {}).get(name) or {}
    return value.get("Value") or value.get("StringValue")


def handler(event, context):
    done = []
    for record in event.get("Records", []):
        sns = record.get("Sns") or {}
        topic = (sns.get("TopicArn") or "").rsplit(":", 1)[-1]
        nid = _attr(sns.get("MessageAttributes"), "notification_id")
        with trace.collect(), SessionLocal() as db:
            if nid:
                result = services.mark_notification_delivered(db, int(nid), sns.get("MessageId"))
            else:
                result = services.record_alarm(db, sns.get("Subject") or "", sns.get("Message") or "",
                                               sns.get("MessageId"))
        log_json(worker="notify_worker", topic=topic, sns_message_id=sns.get("MessageId"), **result)
        done.append(result)
    log.info("SNS 레코드 %d건 처리", len(done))
    return {"processed": len(done)}
