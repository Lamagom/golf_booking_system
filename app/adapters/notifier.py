"""알림 어댑터: 콘솔/파일 로그 / Amazon SNS.

고객 알림은 문자(SMS) 형식이며 메일은 쓰지 않습니다. SNS 주제 golf-notifications의 구독자는
Lambda notify_worker 하나이고, 메시지 속성 notification_id로 RDS의 알림 기록을 찾아 '전달됨'으로 표시합니다.
(실제 문자 발송은 SMS·알림톡 대행사 API를 notify_worker에 붙이면 됨. Learner Lab의 SNS SMS는 샌드박스·인증 번호 제한)
"""
import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .base import NotifierAdapter

log = logging.getLogger("golf.notifier")


class LocalNotifierAdapter(NotifierAdapter):
    channel = "local-log"

    def __init__(self, log_file: Path):
        self.log_file = Path(log_file)
        self._lock = threading.Lock()

    def send(self, to: str, subject: str, message: str, notification_id: Optional[int] = None) -> dict[str, Any]:
        item = {"notification_id": notification_id, "to": to, "subject": subject, "message": message,
                "sent_at": datetime.now().isoformat(timespec="seconds")}
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self.log_file.open("a", encoding="utf-8") as fp:
                fp.write(json.dumps(item, ensure_ascii=False) + "\n")
        except OSError:
            pass  # Lambda 등 읽기 전용 파일시스템
        log.info("[NOTIFY] to=%s subject=%s", to, subject)
        return {"message_id": None}


class SNSNotifierAdapter(NotifierAdapter):
    channel = "sns"

    def __init__(self, topic_arn: str, region: str):
        import boto3

        if not topic_arn:
            raise RuntimeError("SNS_TOPIC_ARN 환경변수가 필요합니다.")
        self.topic_arn = topic_arn
        self.sns = boto3.client("sns", region_name=region)

    def send(self, to: str, subject: str, message: str, notification_id: Optional[int] = None) -> dict[str, Any]:
        attrs = {"phone": {"DataType": "String", "StringValue": to or "unknown"}}
        if notification_id is not None:
            attrs["notification_id"] = {"DataType": "Number", "StringValue": str(notification_id)}
        res = self.sns.publish(TopicArn=self.topic_arn, Subject=subject[:99],
                               Message=f"[문자] {to}\n{message}", MessageAttributes=attrs)
        return {"message_id": res.get("MessageId")}
