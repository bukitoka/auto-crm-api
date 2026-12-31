"""Object storage for uploaded files (Neon object storage, RustFS, or any S3-compatible service).

Files live in one private bucket. The database stores only the object *key*
(e.g. `contacts/<id>/<uuid>.webp`); API responses turn keys into short-lived
presigned URLs that the browser can load directly from the storage service.

Network calls use `aiobotocore`. Browser URLs are signed locally with botocore's SigV4 signer,
which needs no network and so can run inside (synchronous) response serialisation.
"""

import asyncio
import logging
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import quote, urlencode, urlsplit

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session
from botocore.auth import SIGV4_TIMESTAMP, S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends

from app.core.config import Settings, settings
from app.core.exceptions import StorageError

logger = logging.getLogger(__name__)

_STORAGE_ERRORS = (BotoCoreError, ClientError, OSError)
_CLIENT_CONFIG = AioConfig(
    s3={"addressing_style": "path"},
    # Newer botocore adds checksums that some S3-compatible services reject.
    request_checksum_calculation="when_required",
    response_checksum_validation="when_required",
    connect_timeout=10,
    read_timeout=60,
)

# Presigned URLs are signed at the start of the hour and stay valid for two hours.
# The same URL is therefore returned for a whole hour, so browsers can cache images.
_URL_LIFETIME = timedelta(hours=2)


def _split_endpoint(endpoint: str, default_secure: bool) -> tuple[str, bool]:
    """`https://host` -> ("host", True); a bare `host:port` keeps `default_secure`."""
    if "://" not in endpoint:
        return endpoint, default_secure
    parts = urlsplit(endpoint)
    return parts.netloc, parts.scheme == "https"


class _PresignedAt(S3SigV4QueryAuth):
    """botocore always signs with the current time; this signs as of `signed_at`."""

    def __init__(
        self, credentials: Credentials, region: str, lifetime: timedelta, signed_at: datetime
    ) -> None:
        super().__init__(credentials, "s3", region, expires=int(lifetime.total_seconds()))
        self._signed_at = signed_at

    def add_auth(self, request: AWSRequest) -> None:
        request.context["timestamp"] = self._signed_at.strftime(SIGV4_TIMESTAMP)
        self._modify_request_before_signing(request)
        string_to_sign = self.string_to_sign(request, self.canonical_request(request))
        self._inject_signature_to_request(request, self.signature(string_to_sign, request))


class Storage:
    def __init__(self, config: Settings) -> None:
        self.bucket = config.s3_bucket
        self._create_bucket = config.s3_create_bucket
        self._region = config.s3_region
        self._credentials = Credentials(config.s3_access_key, config.s3_secret_key)
        # Used by the API itself (uploads, reads, deletes).
        self._endpoint_url = _base_url(config.s3_endpoint, config.s3_secure)
        # Browser URLs are signed for the public address: the signature includes the host.
        self._public_url = _base_url(config.s3_public_url or config.s3_endpoint, config.s3_secure)
        self._client: Any = None
        self._client_stack = AsyncExitStack()
        self._client_lock = asyncio.Lock()
        self._bucket_ready = False

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            client = await self._connect()
            await self._ensure_bucket(client)
            await client.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
            )
        except _STORAGE_ERRORS as exc:
            logger.exception("Uploading %s failed", key)
            raise StorageError() from exc

    async def delete(self, key: str) -> None:
        """Best effort: a leftover file is harmless, so failures are only logged."""
        try:
            client = await self._connect()
            await client.delete_object(Bucket=self.bucket, Key=key)
        except _STORAGE_ERRORS:
            logger.warning("Could not delete %s from object storage", key, exc_info=True)

    def url(self, key: str) -> str:
        signed_at = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        return self._presign(key, _URL_LIFETIME, signed_at)

    def download_url(self, key: str, filename: str, *, inline_type: str | None = None) -> str:
        disposition = "inline" if inline_type else "attachment"
        encoded_name = quote(filename, safe="")
        query = {"response-content-disposition": f"{disposition}; filename*=UTF-8''{encoded_name}"}
        if inline_type:
            query["response-content-type"] = inline_type
        return self._presign(key, timedelta(minutes=5), datetime.now(UTC), query)

    async def read(self, key: str, limit: int) -> bytes:
        try:
            client = await self._connect()
            response = await client.get_object(Bucket=self.bucket, Key=key)
            async with response["Body"] as body:
                if response["ContentLength"] > limit:
                    raise StorageError("Stored file exceeds its read limit")
                return await body.read()
        except _STORAGE_ERRORS as exc:
            raise StorageError() from exc

    async def close(self) -> None:
        """Release the client's connections (on shutdown)."""
        await self._client_stack.aclose()
        self._client = None

    async def _connect(self) -> Any:
        """The client is opened on first use and shared, so connections are reused."""
        async with self._client_lock:
            if self._client is None:
                self._client = await self._client_stack.enter_async_context(
                    get_session().create_client(
                        "s3",
                        endpoint_url=self._endpoint_url,
                        region_name=self._region,
                        aws_access_key_id=self._credentials.access_key,
                        aws_secret_access_key=self._credentials.secret_key,
                        config=_CLIENT_CONFIG,
                    )
                )
        return self._client

    async def _ensure_bucket(self, client: Any) -> None:
        if not self._create_bucket or self._bucket_ready:
            return
        try:
            await client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "404":
                raise
            # us-east-1 is the default and must not be named.
            location = {"LocationConstraint": self._region}
            extra = {} if self._region == "us-east-1" else {"CreateBucketConfiguration": location}
            await client.create_bucket(Bucket=self.bucket, **extra)
        self._bucket_ready = True

    def _presign(
        self,
        key: str,
        lifetime: timedelta,
        signed_at: datetime,
        query: dict[str, str] | None = None,
    ) -> str:
        url = f"{self._public_url}/{self.bucket}/{quote(key)}"
        if query:
            url = f"{url}?{urlencode(query, quote_via=quote)}"
        request = AWSRequest(method="GET", url=url)
        _PresignedAt(self._credentials, self._region, lifetime, signed_at).add_auth(request)
        return str(request.url)


def _base_url(endpoint: str, default_secure: bool) -> str:
    host, secure = _split_endpoint(endpoint, default_secure)
    return f"{'https' if secure else 'http'}://{host}"


@lru_cache
def get_storage() -> Storage:
    return Storage(settings)


StorageDep = Annotated[Storage, Depends(get_storage)]


def image_url(key: str | None) -> str | None:
    """Turn a stored object key into a URL the browser can load (None stays None)."""
    return get_storage().url(key) if key else None
