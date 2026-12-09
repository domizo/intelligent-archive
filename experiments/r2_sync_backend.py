"""Authenticated S3 transport scoped to one dedicated Cloudflare R2 test bucket."""

from base64 import b64encode
from hashlib import md5
import re
from urllib.parse import unquote, urlsplit

from .s3_sync_backend import S3Store, StoreError, _guarded_s3_client


_ACCOUNT = re.compile(r"[0-9a-f]{32}")
_ENDPOINT_SUFFIX = ".r2.cloudflarestorage.com"
_ENDPOINT = re.compile(r"https://([0-9a-f]{32})\.r2\.cloudflarestorage\.com")
_TEST_BUCKET = re.compile(r"aiarc-r2-test-[a-z0-9](?:[a-z0-9-]{0,47}[a-z0-9])?")
_OBJECT_OPERATIONS = frozenset({"DeleteObject", "GetObject", "HeadBucket", "HeadObject",
                                "ListMultipartUploads", "ListObjectsV2", "PutObject"})
_R2_CLIENT_GUARD = object()


def _credential(value, limit):
    return (isinstance(value, str) and 1 <= len(value) <= limit and
            all(33 <= ord(char) <= 126 for char in value))


def is_test_bucket(name):
    return isinstance(name, str) and _TEST_BUCKET.fullmatch(name) is not None


def r2_client(bucket, account_id, access_key_id, secret_access_key, session_token=None):
    """Create a client bound to the canonical R2 account origin and test bucket."""
    if not is_test_bucket(bucket):
        raise StoreError("R2 evaluation requires an aiarc-r2-test-* bucket")
    if not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id):
        raise StoreError("R2 evaluation requires a canonical 32-character account ID")
    if (not _credential(access_key_id, 256) or not _credential(secret_access_key, 512)
            or (session_token is not None and not _credential(session_token, 8192))):
        raise StoreError("R2 evaluation requires explicit, nonempty S3 credentials")

    endpoint = f"https://{account_id}{_ENDPOINT_SUFFIX}"
    client = _guarded_s3_client(
        endpoint, region="auto", access_key_id=access_key_id, secret_access_key=secret_access_key,
        session_token=session_token, connect_timeout=5, read_timeout=12, payload_signing=True,
    )

    def only_test_operations(params, model, **_):
        if model.name not in _OBJECT_OPERATIONS or params.get("Bucket") != bucket:
            raise StoreError("R2 operation is outside the authorized test bucket")

    def only_test_path(request, **_):
        bucket_path = f"/{bucket}"
        path = urlsplit(request.url).path
        decoded = unquote(path)
        if ((path != bucket_path and not path.startswith(bucket_path + "/"))
                or "\\" in decoded or any(part in (".", "..") for part in decoded.split("/"))):
            raise StoreError("R2 SDK attempted to leave the authorized test bucket")

    client.meta.events.register_first("before-parameter-build.s3", only_test_operations)
    client.meta.events.register_first("before-send.s3", only_test_path)
    client._aiarc_r2_guard = (_R2_CLIENT_GUARD, bucket)
    return client


class R2Store(S3Store):
    """Use the common immutable object and conditional HEAD protocol on R2."""

    @staticmethod
    def _validate_client(client, bucket):
        if getattr(client, "_aiarc_r2_guard", None) != (_R2_CLIENT_GUARD, bucket):
            raise StoreError("create the evaluation client with r2_client for the same bucket")
        if not _ENDPOINT.fullmatch(client.meta.endpoint_url):
            raise StoreError("R2 evaluation requires the canonical HTTPS account endpoint")

    @property
    def client(self):
        """The bucket-scoped client for validation and cleanup by the runner."""
        return self._client

    @staticmethod
    def _put_checksum(data):
        # R2 documents Content-MD5 on PutObject. BLAKE3 still identifies objects,
        # and the sync protocol compares existing objects over a bounded GET.
        return {"ContentMD5": b64encode(md5(data, usedforsecurity=False).digest()).decode("ascii")}
