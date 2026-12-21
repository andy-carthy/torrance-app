"""Cloud-agnostic object storage seam (S3-compatible API).

Works identically against MinIO (local), Cloudflare R2, Backblaze B2, AWS S3,
and GCS (via S3 interoperability) with zero application code changes.
"""

from functools import lru_cache
from typing import Protocol
from uuid import UUID

import boto3
from botocore.exceptions import ClientError

from app.core.config import get_settings


def tenant_object_key(tenant_id: UUID, category: str, filename: str) -> str:
    """Namespace every stored artifact under its owning tenant."""
    clean_name = filename.lstrip("/")
    return f"tenants/{tenant_id}/{category}/{clean_name}"


class StorageAdapter(Protocol):
    def put_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> str: ...

    def get_bytes(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def ping(self) -> bool: ...


class S3StorageAdapter:
    def __init__(
        self,
        bucket: str,
        endpoint_url: str | None,
        region: str,
        access_key_id: str,
        secret_access_key: str,
    ) -> None:
        self._bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self._bucket)

    def put_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> str:
        self.ensure_bucket()
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    def get_bytes(self, key: str) -> bytes:
        resp = self._client.get_object(Bucket=self._bucket, Key=key)
        return bytes(resp["Body"].read())

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)

    def ping(self) -> bool:
        try:
            self.ensure_bucket()
            return True
        except Exception:
            return False


class MemoryStorageAdapter:
    """In-memory adapter for fast unit tests without external S3/MinIO dependencies."""

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}

    def put_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> str:
        self._objects[key] = data
        return key

    def get_bytes(self, key: str) -> bytes:
        if key not in self._objects:
            raise KeyError(f"Object not found: {key}")
        return self._objects[key]

    def delete(self, key: str) -> None:
        self._objects.pop(key, None)

    def ping(self) -> bool:
        return True


@lru_cache
def get_storage_adapter() -> StorageAdapter:
    settings = get_settings()
    if settings.storage_backend == "memory":
        return MemoryStorageAdapter()
    return S3StorageAdapter(
        bucket=settings.s3_bucket,
        endpoint_url=settings.s3_endpoint_url,
        region=settings.s3_region,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
    )
