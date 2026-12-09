"""Loopback-only S3 transport for the differential-sync experiment."""

from base64 import b64encode
from contextlib import closing
from hashlib import sha256
import os
import re
from urllib.parse import urlsplit

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ConnectionError, HTTPClientError
from botocore.loaders import Loader
from botocore.parsers import ResponseParserError
from botocore.session import Session
from urllib3.exceptions import HTTPError


_ENDPOINT = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})")
_BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
_PREFIX_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}")
_TOKEN = re.compile(r"[0-9a-f]{64}")
_ETAG = re.compile(r'"[\x21\x23-\x7e]{1,128}"')
_HEAD_BYTES = 65
_MAX_OBJECT_BYTES = 1 << 20
_READ_CHUNK = 64 << 10
_LOCAL_CLIENT_GUARD = object()


class StoreError(RuntimeError):
    """The local S3 request or a response validation failed."""


class Conflict(StoreError):
    """The service definitively rejected a HEAD precondition."""


class CommitUncertain(StoreError):
    """HEAD may have been written even though the caller saw a failure."""


def _loopback_endpoint(endpoint):
    match = _ENDPOINT.fullmatch(endpoint)
    if not match or int(match[1]) > 65535:
        raise StoreError("the S3 experiment requires http://127.0.0.1:<port>")
    return urlsplit(endpoint).netloc


def _reject_redirect(*, response, operation, **_):
    if response is None:
        return
    http, parsed = response
    code = parsed.get("Error", {}).get("Code")
    status = http.status_code
    if (300 <= status < 400 or (operation.name == "HeadObject" and status == 400)
            or code in {"AuthorizationHeaderMalformed", "PermanentRedirect",
                        "IllegalLocationConstraintException"}):
        raise StoreError("unexpected S3 endpoint or region response")


def _guarded_s3_client(endpoint, *, region, access_key_id, secret_access_key, session_token=None,
                       connect_timeout=2, read_timeout=4, payload_signing=False):
    """Create the SDK client after the caller validates its exact allowed origin."""
    origin = urlsplit(endpoint)
    session = Session(session_vars={"profile": (None, None, None, None)})
    for name in ("config_file", "credentials_file"):
        session.set_config_variable(name, os.devnull)
    # Disallow SDK model overrides from the user profile and environment.
    session.register_component("data_loader", Loader(
        extra_search_paths=[Loader.BUILTIN_DATA_PATH], include_default_search_paths=False))
    s3 = {"addressing_style": "path"}
    if payload_signing:
        s3["payload_signing_enabled"] = True
    client = session.create_client(
        "s3", endpoint_url=endpoint, region_name=region, use_ssl=origin.scheme == "https", verify=True,
        aws_access_key_id=access_key_id, aws_secret_access_key=secret_access_key,
        aws_session_token=session_token,
        config=Config(
            signature_version="s3v4", ignore_configured_endpoint_urls=True,
            defaults_mode="standard", endpoint_discovery_enabled=False,
            s3=s3, proxies={}, connect_timeout=connect_timeout, read_timeout=read_timeout,
            retries={"mode": "standard", "total_max_attempts": 1},
            request_checksum_calculation="when_required", response_checksum_validation="when_required",
        ),
    )

    def only_configured_origin(request, **_):
        url = urlsplit(request.url)
        if url.scheme != origin.scheme or url.netloc != origin.netloc:
            raise StoreError("the S3 SDK attempted to leave the configured origin")

    client.meta.events.register_first("before-send.s3", only_configured_origin)
    # The SDK handles S3 region redirects separately from its retry policy.
    client.meta.events.register_first("needs-retry.s3", _reject_redirect)
    return client


def local_client(endpoint: str):
    """Create a client that uses synthetic credentials and a single local origin."""
    _loopback_endpoint(endpoint)
    client = _guarded_s3_client(endpoint, region="us-east-1", access_key_id="aiarc-local-test",
                                secret_access_key="aiarc-local-test-secret")
    client._aiarc_loopback_guard = _LOCAL_CLIENT_GUARD
    return client


def _token(value):
    if not isinstance(value, str) or not _TOKEN.fullmatch(value) or value == "0" * 64:
        raise StoreError("invalid canonical S3 synchronization digest")
    return value


def _etag(value):
    if not isinstance(value, str) or not _ETAG.fullmatch(value):
        raise StoreError("S3 HEAD requires a bounded strong ETag")
    return value


def _checksum(data):
    return b64encode(sha256(data).digest()).decode("ascii")


def _status(response):
    return response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def _missing(error):
    return (_status(error.response) == 404 and error.response.get("Error", {}).get("Code")
            in {"404", "NoSuchKey", "NotFound"})


def _length(response, limit):
    length = response.get("ContentLength")
    if type(length) is not int or not 0 <= length <= limit:
        raise StoreError("S3 response is missing a valid bounded Content-Length")
    return length


class S3Store:
    def __init__(self, client, bucket, prefix):
        self._validate_client(client, bucket)
        if not isinstance(bucket, str) or not _BUCKET.fullmatch(bucket):
            raise StoreError("invalid experiment S3 bucket name")
        if not isinstance(prefix, str) or len(prefix) > 192 or (prefix and not all(
                _PREFIX_SEGMENT.fullmatch(part) for part in prefix.split("/"))):
            raise StoreError("invalid experiment S3 key prefix")
        self._client = client
        self._bucket = bucket
        self._prefix = f"{prefix}/" if prefix else ""

    @staticmethod
    def _validate_client(client, bucket):
        if getattr(client, "_aiarc_loopback_guard", None) is not _LOCAL_CLIENT_GUARD:
            raise StoreError("create the experiment S3 client with local_client")
        _loopback_endpoint(client.meta.endpoint_url)

    @staticmethod
    def _put_checksum(data):
        return {"ChecksumSHA256": _checksum(data)}

    def _key(self, name):
        return {"Bucket": self._bucket, "Key": self._prefix + name}

    def _get(self, name, limit, *, missing_ok=False):
        try:
            response = self._client.get_object(**self._key(name))
            body = response.get("Body")
            if body is None:
                raise StoreError("S3 response is missing an object stream")
            with closing(body):
                if _status(response) != 200:
                    raise StoreError("S3 object read returned an unexpected success response")
                length = _length(response, limit)
                data = bytearray()
                while len(data) <= length:
                    chunk = body.read(min(_READ_CHUNK, length - len(data) + 1))
                    if not chunk:
                        break
                    data.extend(chunk)
                if len(data) != length:
                    raise StoreError("S3 response length does not match Content-Length")
            return bytes(data), response.get("ETag")
        except ClientError as error:
            if missing_ok and _missing(error):
                return None
            raise StoreError(f"S3 object read failed (HTTP {_status(error.response)})") from error
        except (BotoCoreError, HTTPError, ResponseParserError) as error:
            raise StoreError("S3 object read failed") from error

    def read_head(self) -> tuple[str, str] | None:
        value = self._get("HEAD", _HEAD_BYTES, missing_ok=True)
        if value is None:
            return None
        data, etag = value
        if len(data) != _HEAD_BYTES or not data.endswith(b"\n") or not data.isascii():
            raise StoreError("invalid S3 synchronization HEAD body")
        return _token(data[:-1].decode("ascii")), _etag(etag)

    def get_object(self, digest, max_bytes) -> bytes:
        if type(max_bytes) is not int or not 0 <= max_bytes <= _MAX_OBJECT_BYTES:
            raise StoreError("invalid S3 object download bound")
        return self._get(f"objects/{_token(digest)}", max_bytes)[0]

    def _inspect(self, name):
        try:
            response = self._client.head_object(**self._key(name))
            if _status(response) != 200:
                raise StoreError("S3 object inspection returned an unexpected success response")
            return response
        except ClientError as error:
            if _missing(error):
                return None
            raise StoreError(f"S3 object inspection failed (HTTP {_status(error.response)})") from error
        except (BotoCoreError, HTTPError, ResponseParserError) as error:
            raise StoreError("S3 object inspection failed") from error

    def _verify_existing(self, name, data, response):
        if _length(response, len(data)) != len(data):
            raise StoreError("existing immutable S3 object has a different length")
        # Verify the bytes because a local emulator can echo a checksum without
        # checking it. ETags and reported checksum metadata do not prove content.
        existing, _ = self._get(name, len(data))
        if existing != data:
            raise StoreError("existing immutable S3 object has different bytes")
        return False, len(existing)

    def write_object(self, digest, data) -> tuple[bool, int]:
        if not 0 < len(data) <= _MAX_OBJECT_BYTES:
            raise StoreError("invalid S3 object upload length")
        name = f"objects/{_token(digest)}"
        existing = self._inspect(name)
        if existing is not None:
            return self._verify_existing(name, data, existing)
        try:
            response = self._client.put_object(
                **self._key(name), Body=data, IfNoneMatch="*", **self._put_checksum(data))
        except ClientError as error:
            status = _status(error.response)
            if status in (409, 412):
                existing = self._inspect(name)
                if existing is not None:
                    return self._verify_existing(name, data, existing)
            raise StoreError(f"conditional S3 object write failed (HTTP {status})") from error
        except (BotoCoreError, HTTPError, ResponseParserError) as error:
            raise StoreError("conditional S3 object write failed") from error
        if _status(response) != 200:
            raise StoreError("S3 object write returned an unexpected success response")
        return True, 0

    def commit_head(self, etag, token) -> None:
        data = (_token(token) + "\n").encode("ascii")
        condition = {"IfNoneMatch": "*"} if etag is None else {"IfMatch": _etag(etag)}
        try:
            response = self._client.put_object(**self._key("HEAD"), Body=data, **self._put_checksum(data),
                                               **condition)
        except ClientError as error:
            status = _status(error.response)
            if status in (409, 412):
                raise Conflict(f"S3 HEAD precondition failed (HTTP {status})") from error
            if type(status) is not int or status == 408 or status >= 500:
                raise CommitUncertain("S3 HEAD write failed without a definite result") from error
            raise StoreError(f"S3 HEAD write rejected (HTTP {status})") from error
        except (ConnectionError, HTTPClientError, HTTPError, ResponseParserError) as error:
            raise CommitUncertain("S3 HEAD write lost its response") from error
        except BotoCoreError as error:
            raise StoreError("S3 HEAD request failed") from error
        if _status(response) != 200:
            raise CommitUncertain("S3 HEAD write returned an unexpected success response")
