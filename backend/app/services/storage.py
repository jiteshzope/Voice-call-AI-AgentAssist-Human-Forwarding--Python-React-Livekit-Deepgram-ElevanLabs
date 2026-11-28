"""S3 object storage. boto3 is synchronous, so async callers wrap these calls in `asyncio.to_thread`."""

from __future__ import annotations

import threading
from typing import Any

import boto3
from botocore.config import Config

from app.config import Settings


class StorageNotConfigured(RuntimeError):
    pass


class S3Storage:
    def __init__(self, settings: Settings):
        if not settings.s3_bucket_name:
            raise StorageNotConfigured("S3_BUCKET_NAME is not set")
        self.bucket = settings.s3_bucket_name
        self.prefix = settings.s3_key_prefix
        self._settings = settings
        self._client = None
        self._lock = threading.Lock()

    @property
    def client(self):
        with self._lock:
            if self._client is None:
                s = self._settings
                self._client = boto3.client(
                    "s3",
                    region_name=s.aws_region,
                    endpoint_url=s.s3_endpoint_url,
                    aws_access_key_id=s.secret("aws_access_key_id"),
                    aws_secret_access_key=s.secret("aws_secret_access_key"),
                    config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
                )
            return self._client

    def key(self, relative: str) -> str:
        return f"{self.prefix}{relative}"

    def put_object(self, key: str, body: bytes, content_type: str, metadata: dict[str, str] | None = None) -> None:
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
            ServerSideEncryption="AES256",
            Metadata=metadata or {},
        )

    def delete_object(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def delete_objects(self, keys: list[str]) -> None:
        """Delete several objects; a missing object is not an error (S3 DELETE is idempotent), so a retried purge
        after a partial failure simply finishes the remaining keys."""
        for key in keys:
            self.client.delete_object(Bucket=self.bucket, Key=key)

    def get_object_bytes(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def head_object(self, key: str) -> dict[str, Any]:
        return self.client.head_object(Bucket=self.bucket, Key=key)

    def presigned_download_url(self, key: str, filename: str, content_type: str, expires_in: int = 300) -> str:
        safe = filename.replace('"', "")
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": f'attachment; filename="{safe}"',
                "ResponseContentType": content_type,
            },
            ExpiresIn=expires_in,
        )
