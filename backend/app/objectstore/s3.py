"""S3-compatible object store backend (AWS S3, MinIO, Cloudflare R2, ...)."""

from __future__ import annotations

import logging
from typing import Any

from app.config import get_settings
from app.objectstore import ObjectStore

logger = logging.getLogger("objectstore.s3")


class S3ObjectStore(ObjectStore):
    def __init__(self) -> None:
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "OBJECT_STORE_BACKEND=s3 requires the optional 'boto3' package."
            ) from exc

        settings = get_settings()
        bucket = (settings.object_store_bucket or "").strip()
        if not bucket:
            raise ValueError("OBJECT_STORE_BUCKET is required for the s3 object store backend.")
        self._bucket = bucket
        addressing_style = "path" if settings.object_store_force_path_style else "auto"
        kwargs: dict[str, Any] = {
            "region_name": settings.object_store_region or "us-east-1",
            "config": Config(s3={"addressing_style": addressing_style}),
        }
        if settings.object_store_endpoint:
            kwargs["endpoint_url"] = settings.object_store_endpoint
        if settings.object_store_access_key:
            kwargs["aws_access_key_id"] = settings.object_store_access_key
        if settings.object_store_secret_key:
            kwargs["aws_secret_access_key"] = settings.object_store_secret_key
        self._client = boto3.client("s3", **kwargs)

    def _key(self, object_key: str) -> str:
        key = object_key.lstrip("/")
        if not key or ".." in key.split("/"):
            raise ValueError(f"invalid object key: {object_key!r}")
        return key

    def put(
        self,
        object_key: str,
        data: bytes,
        mime_type: str = "application/octet-stream",
    ) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=self._key(object_key),
            Body=data,
            ContentType=mime_type,
        )

    def get(self, object_key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            response = self._client.get_object(
                Bucket=self._bucket, Key=self._key(object_key)
            )
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("NoSuchKey", "404", "NotFound"):
                raise FileNotFoundError(object_key) from exc
            raise
        return response["Body"].read()

    def delete(self, object_key: str) -> bool:
        from botocore.exceptions import ClientError

        key = self._key(object_key)
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("NoSuchKey", "404", "NotFound"):
                return False
            raise
        self._client.delete_object(Bucket=self._bucket, Key=key)
        return True

    def exists(self, object_key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._client.head_object(
                Bucket=self._bucket, Key=self._key(object_key)
            )
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("NoSuchKey", "404", "NotFound"):
                return False
            raise

    def size(self, object_key: str) -> int | None:
        from botocore.exceptions import ClientError

        try:
            response = self._client.head_object(
                Bucket=self._bucket, Key=self._key(object_key)
            )
        except ClientError:
            return None
        length = response.get("ContentLength")
        return int(length) if length is not None else None

    def list_keys(self, prefix: str = "") -> list[str]:
        paginator = self._client.get_paginator("list_objects_v2")
        keys: list[str] = []
        kwargs: dict[str, Any] = {"Bucket": self._bucket}
        if prefix:
            kwargs["Prefix"] = prefix.lstrip("/")
        for page in paginator.paginate(**kwargs):
            for item in page.get("Contents") or []:
                key = item.get("Key")
                if key:
                    keys.append(str(key))
        return sorted(keys)

    def delete_prefix(self, prefix: str) -> int:
        removed = 0
        for key in self.list_keys(prefix):
            if self.delete(key):
                removed += 1
        return removed

    def generate_download_url(
        self, object_key: str, expires_s: int = 3600
    ) -> str | None:
        try:
            return str(
                self._client.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": self._bucket, "Key": self._key(object_key)},
                    ExpiresIn=max(1, int(expires_s)),
                )
            )
        except Exception:
            logger.debug("failed to generate S3 presigned URL", exc_info=True)
            return None
