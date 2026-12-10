"""스토리지 어댑터: 로컬 디스크 / Amazon S3."""
from pathlib import Path
from typing import Any

from .base import StorageAdapter


class LocalStorageAdapter(StorageAdapter):
    """로컬 디스크. presign_upload는 FastAPI의 로컬 업로드 엔드포인트를 가리켜 S3와 같은 흐름을 흉내 냅니다."""

    def __init__(self, root: Path, url_prefix: str = "/uploads", upload_endpoint: str = "/api/local-s3/upload"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.url_prefix = url_prefix.rstrip("/")
        self.upload_endpoint = upload_endpoint

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("잘못된 저장 경로입니다.")
        return path

    def save(self, key: str, data: bytes, content_type: str) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return self.get_url(key)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def get_url(self, key: str) -> str:
        return f"{self.url_prefix}/{key}"

    def presign_upload(self, key: str, content_type: str, max_bytes: int, expires: int) -> dict[str, Any]:
        return {"url": self.upload_endpoint, "fields": {"key": key, "Content-Type": content_type}, "local": True}


class S3StorageAdapter(StorageAdapter):
    """Amazon S3. 브라우저가 Presigned POST로 직접 업로드 → S3 이벤트가 score_ocr_worker Lambda를 호출."""

    def __init__(self, bucket: str, region: str):
        import boto3
        from botocore.config import Config

        if not bucket:
            raise RuntimeError("S3_BUCKET 환경변수가 필요합니다.")
        self.bucket = bucket
        self.s3 = boto3.client("s3", region_name=region, config=Config(signature_version="s3v4"))

    def save(self, key: str, data: bytes, content_type: str) -> str:
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        return self.get_url(key)

    def read(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def get_url(self, key: str) -> str:
        return self.s3.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key},
                                              ExpiresIn=3600)

    def presign_upload(self, key: str, content_type: str, max_bytes: int, expires: int) -> dict[str, Any]:
        post = self.s3.generate_presigned_post(
            Bucket=self.bucket, Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]],
            ExpiresIn=expires,
        )
        return {"url": post["url"], "fields": post["fields"], "local": False}
