"""잠금 어댑터: 프로세스 메모리 / Amazon DynamoDB 조건부 쓰기.

DynamoDB 테이블: 파티션 키 lock_key(String), TTL 속성 expires_at(Number, epoch 초)
  - 획득: PutItem + ConditionExpression "attribute_not_exists(lock_key) OR expires_at < :now"
  - 해제: DeleteItem + ConditionExpression "lock_token = :token" (남의 잠금은 못 지움)
여러 EC2/Lambda가 동시에 같은 티타임을 잡아도 DynamoDB가 원자적으로 1건만 통과시킵니다.
"""
import threading
import time
import uuid
from typing import Optional

from .base import LockAdapter


class LocalLockAdapter(LockAdapter):
    def __init__(self):
        self._guard = threading.Lock()
        self._locks: dict[str, tuple[str, float]] = {}

    def acquire(self, key: str, ttl_seconds: int) -> Optional[str]:
        now = time.monotonic()
        with self._guard:
            current = self._locks.get(key)
            if current and current[1] > now:
                return None
            token = uuid.uuid4().hex
            self._locks[key] = (token, now + ttl_seconds)
            return token

    def release(self, key: str, token: str) -> bool:
        with self._guard:
            current = self._locks.get(key)
            if current and current[0] == token:
                del self._locks[key]
                return True
            return False


class DynamoDBLockAdapter(LockAdapter):
    def __init__(self, table_name: str, region: str):
        import boto3

        self.table_name = table_name
        self.ddb = boto3.client("dynamodb", region_name=region)

    def acquire(self, key: str, ttl_seconds: int) -> Optional[str]:
        from botocore.exceptions import ClientError

        now = int(time.time())
        token = uuid.uuid4().hex
        try:
            self.ddb.put_item(
                TableName=self.table_name,
                Item={"lock_key": {"S": key}, "lock_token": {"S": token},
                      "expires_at": {"N": str(now + ttl_seconds)}, "acquired_at": {"N": str(now)}},
                ConditionExpression="attribute_not_exists(lock_key) OR expires_at < :now",
                ExpressionAttributeValues={":now": {"N": str(now)}},
            )
            return token
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise

    def release(self, key: str, token: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.ddb.delete_item(
                TableName=self.table_name, Key={"lock_key": {"S": key}},
                ConditionExpression="lock_token = :t", ExpressionAttributeValues={":t": {"S": token}},
            )
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
