"""Real S3 round trip against the bucket in secrets.txt. Run alone: `uv run pytest tests/live/test_s3_live.py -m s3live`."""

from __future__ import annotations

import uuid

import httpx
import pytest
from botocore.exceptions import ClientError

from app.config import DEFAULT_SECRETS_FILE, Settings, parse_secrets_file
from app.services.storage import S3Storage

pytestmark = pytest.mark.s3live


def _real_settings() -> Settings:
    if not DEFAULT_SECRETS_FILE.is_file():
        pytest.skip("secrets.txt not present")
    values = {k.lower(): v for k, v in parse_secrets_file(DEFAULT_SECRETS_FILE).items()}
    keys = ("aws_access_key_id", "aws_secret_access_key", "aws_region", "s3_bucket_name")
    # init kwargs outrank the test environment's placeholder AWS settings
    return Settings(**{k: values[k] for k in keys}, s3_key_prefix="documents/tests/")


def test_real_s3_upload_download_cleanup() -> None:
    storage = S3Storage(_real_settings())
    key = storage.key(f"live-check/{uuid.uuid4().hex}.txt")
    body = "Müller Haustechnik live check".encode()
    storage.put_object(key, body, "text/plain; charset=utf-8", {"purpose": "test"})
    try:
        assert storage.head_object(key)["ServerSideEncryption"] == "AES256"
        assert storage.get_object_bytes(key) == body  # what the ingestion worker does
        url = storage.presigned_download_url(key, "check.txt", "text/plain; charset=utf-8", expires_in=60)
        response = httpx.get(url, timeout=30)
        assert response.status_code == 200
        assert response.content == body
        assert 'attachment; filename="check.txt"' in response.headers["content-disposition"]
    finally:
        try:
            storage.delete_object(key)
        except ClientError as exc:
            pytest.fail(f"cleanup blocked — the IAM user lacks s3:DeleteObject on documents/*: {key} ({exc})")
    with pytest.raises(ClientError):
        storage.head_object(key)
