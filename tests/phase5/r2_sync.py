"""Verify differential sync in an empty, disposable Cloudflare R2 bucket."""

import argparse
from base64 import b64encode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
import tempfile
from threading import Barrier, Event
import time

from blake3 import blake3
from botocore.exceptions import BotoCoreError, ClientError

from compaction import ROOT, digest, succeeds
from delta_sync import make_inputs, verify_push, verify_tree
from s3_sync import (
    OrderedContender, UnacknowledgedCommit, faults, pull_equal, rejected, remote_objects,
    verify_transfer,
)

sys.path.insert(0, str(ROOT))
from experiments.r2_sync_backend import R2Store, is_test_bucket, r2_client  # noqa: E402
from experiments.s3_sync import pull, push  # noqa: E402
from experiments.s3_sync_backend import CommitUncertain, Conflict, StoreError  # noqa: E402


NAMESPACE = "aiarc-validation"
SYNC_PREFIXES = ("exchange", "snapshot", "race", "interruption", "conditional")
CHECKSUM_KEY = f"{NAMESPACE}/checksum"
SYNC_KEY = re.compile(
    rf"{NAMESPACE}/(?:{'|'.join(SYNC_PREFIXES)})/(?:HEAD|objects/[0-9a-f]{{64}})"
)


def credentials(path):
    if path is None:
        values = {
            "access_key_id": os.getenv("IA_R2_ACCESS_KEY_ID"),
            "secret_access_key": os.getenv("IA_R2_SECRET_ACCESS_KEY"),
            "session_token": os.getenv("IA_R2_SESSION_TOKEN"),
        }
    else:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            attributes = os.fstat(source.fileno())
            if (not stat.S_ISREG(attributes.st_mode) or attributes.st_uid != os.getuid()
                    or attributes.st_mode & 0o077 or not 0 < attributes.st_size <= 8192):
                raise StoreError("R2 credential file must be private, regular, and owned by the caller")
            encoded = source.read(8193)
        try:
            if len(encoded) > 8192:
                raise ValueError
            values = json.loads(encoded)
        except ValueError:
            raise StoreError("invalid R2 credential file") from None
        if not isinstance(values, dict) or set(values) - {
                "access_key_id", "secret_access_key", "session_token"}:
            raise StoreError("invalid R2 credential fields")
    access = values.get("access_key_id")
    secret = values.get("secret_access_key")
    session = values.get("session_token")
    if not isinstance(access, str) or not access or not isinstance(secret, str) or not secret:
        raise StoreError("R2 bucket credentials are required")
    if session is not None and (not isinstance(session, str) or not session):
        raise StoreError("R2 session token is invalid")
    return access, secret, session


def status(response):
    return response["ResponseMetadata"]["HTTPStatusCode"]


def exchange(cli, legacy, client, bucket, basic, contents, work):
    prefix = f"{NAMESPACE}/exchange"
    store = R2Store(client, bucket, prefix)
    assert store.read_head() is None
    before = time.perf_counter_ns()
    initial = verify_push(push(cli, store, basic[0], None), None, basic[0].stat().st_size)
    first_ms = (time.perf_counter_ns() - before) / 1e6
    inventory = verify_transfer(client, bucket, prefix, initial, {})
    before = time.perf_counter_ns()
    updated = verify_push(push(cli, store, basic[1], initial["manifest"]),
                          initial["manifest"], basic[1].stat().st_size)
    update_ms = (time.perf_counter_ns() - before) / 1e6
    verify_transfer(client, bucket, prefix, updated, inventory)
    assert updated["objects_reused"] > 0 and 0 < updated["bytes_written"] < updated["archive_bytes"]
    token, etag = store.read_head()
    assert token == updated["manifest"] and etag.strip('"') != token
    old, current = work / "exchange-prior.aiarc", work / "exchange-current.aiarc"
    prior_sha = pull_equal(cli, legacy, store, old, basic[0], initial["manifest"])
    current_sha = pull_equal(cli, legacy, store, current, basic[1], token, current=True)
    verify_tree(legacy, old, contents[0])
    verify_tree(legacy, current, contents[1])
    failure_cases = faults(cli, client, bucket, prefix, store, basic[1], initial["manifest"],
                           token, inventory, work)
    return {
        "first_push": initial, "incremental_push": updated, "first_push_ms": first_ms,
        "incremental_push_ms": update_ms, "etag_is_distinct_from_manifest": True,
        "prior_basic_sha256": prior_sha, "current_basic_sha256": current_sha,
        "faults": failure_cases,
    }


def snapshot(cli, legacy, client, bucket, basic, work):
    history, projection = work / "history.aiarc", work / "first-generation.aiarc"
    succeeds(cli, "snapshot", "create", basic[0], "--output", history)
    succeeds(cli, "snapshot", "update", history, basic[1])
    succeeds(cli, "snapshot", "export", history, "--generation", "1", "--output", projection)
    store = R2Store(client, bucket, f"{NAMESPACE}/snapshot")
    receipt = push(cli, store, history, None, generation=1)
    return pull_equal(cli, legacy, store, work / "snapshot-restored.aiarc", projection,
                      receipt["manifest"], current=True)


def compete(cli, legacy, client, bucket, basic, work):
    prefix = f"{NAMESPACE}/race"
    store = R2Store(client, bucket, prefix)
    initial = push(cli, store, basic[0], None)["manifest"]
    etag = store.read_head()[1]
    barrier, event = Barrier(2), Event()
    winner, loser = (OrderedContender(store, barrier, event, first) for first in (True, False))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(push, cli, winner, basic[2], initial)
        second = pool.submit(rejected, Conflict, push, cli, loser, basic[3], initial)
        committed, conflict = first.result(timeout=120), second.result(timeout=120)
    assert winner.expected_etag == loser.expected_etag == etag
    assert winner.candidate == committed["manifest"] == store.read_head()[0]
    assert loser.candidate != winner.candidate and loser.candidate in remote_objects(client, bucket, prefix)
    staged = work / "raced-loser.aiarc"
    blocked = rejected(StoreError, pull, cli, store, staged, loser.candidate)
    assert not staged.exists()
    winning_sha = pull_equal(cli, legacy, store, work / "raced-winner.aiarc", basic[2],
                             winner.candidate, current=True)
    return {"captured_same_etag": True, "ordered_http_commit_attempts": 2,
            "winner_manifest": winner.candidate, "winner_basic_sha256": winning_sha,
            "loser_manifest": loser.candidate, "loser_error": conflict,
            "staged_loser_pull_error": blocked}


def interrupt(cli, legacy, client, bucket, basic, work):
    prefix = f"{NAMESPACE}/interruption"
    store = R2Store(client, bucket, prefix)
    initial = push(cli, store, basic[0], None)["manifest"]
    starting = store.read_head()
    before = remote_objects(client, bucket, prefix)
    failed = UnacknowledgedCommit(store, applied=False)
    not_applied = rejected(CommitUncertain, push, cli, failed, basic[1], initial)
    staged = remote_objects(client, bucket, prefix)
    assert store.read_head() == starting and failed.candidate in (staged.keys() - before.keys())
    absent = work / "interrupted-uncommitted.aiarc"
    rejected(StoreError, pull, cli, store, absent, failed.candidate)
    assert not absent.exists()
    pull_equal(cli, legacy, store, work / "interrupted-prior.aiarc", basic[0], initial, current=True)
    retry = push(cli, store, basic[1], initial)
    assert retry["manifest"] == failed.candidate and retry["objects_written"] == retry["bytes_written"] == 0
    assert remote_objects(client, bucket, prefix) == staged
    pull_equal(cli, legacy, store, work / "interrupted-retried.aiarc", basic[1],
               retry["manifest"], current=True)

    uncertain = UnacknowledgedCommit(store, applied=True)
    acknowledged = push(cli, uncertain, basic[2], retry["manifest"])
    assert acknowledged["commit_reconciled"] and store.read_head()[0] == uncertain.candidate
    pull_equal(cli, legacy, store, work / "interrupted-ack-lost.aiarc", basic[2],
               acknowledged["manifest"], current=True)
    return {"mechanism": "injected before conditional request and after successful R2 response",
            "commit_not_applied_error": not_applied, "old_head_preserved": True,
            "orphaned_objects_before_retry": len(staged.keys() - before.keys()),
            "retry": retry, "successful_commit_without_acknowledgement": acknowledged}


def probe_conditional_object(client, bucket):
    prefix = f"{NAMESPACE}/conditional"
    store = R2Store(client, bucket, prefix)
    # This key is isolated from the sync history and carries only synthetic data.
    body = b"R2 immutable test data"
    token = blake3(body).hexdigest()
    assert store.write_object(token, body) == (True, 0)
    assert store.write_object(token, body) == (False, len(body))
    try:
        client.put_object(Bucket=bucket, Key=f"{prefix}/objects/{token}",
                          Body=b"this must not replace the initial bytes", IfNoneMatch="*")
    except ClientError as error:
        refused = status(error.response)
        assert refused in (409, 412), refused
    else:
        raise AssertionError("R2 did not reject the replacement of a conditional object")
    assert store.get_object(token, len(body)) == body
    return {"replacement_http_status": refused, "original_bytes_preserved": True}


def probe_crc64(client, bucket):
    # CRC-64/NVME's standardized check value for b"123456789" is AE8B14860A799888.
    body = b"123456789"
    checksum = b64encode(bytes.fromhex("ae8b14860a799888")).decode("ascii")
    wrong_checksum = b64encode(bytes.fromhex("ae8b14860a799889")).decode("ascii")
    fields = {"Bucket": bucket, "Key": CHECKSUM_KEY, "Body": body}
    try:
        accepted = status(client.put_object(**fields, ChecksumCRC64NVME=checksum, IfNoneMatch="*"))
    except ClientError as error:
        return {"valid_checksum_http_status": status(error.response), "validated": False}
    assert accepted == 200, accepted
    try:
        rejected_status = status(client.put_object(**fields, ChecksumCRC64NVME=wrong_checksum))
    except ClientError as error:
        outcome = error.response
        rejected_status = status(outcome)
        error_code = outcome.get("Error", {}).get("Code", "")
    else:
        error_code = ""
    head = client.head_object(Bucket=bucket, Key=CHECKSUM_KEY)
    result = {"valid_checksum_http_status": accepted, "incorrect_checksum_http_status": rejected_status,
              "incorrect_checksum_error_code": error_code if error_code.isalnum() else "",
              "validated": rejected_status == 400 and error_code in {"BadDigest", "InvalidDigest"}}
    try:
        checked_head = client.head_object(Bucket=bucket, Key=CHECKSUM_KEY, ChecksumMode="ENABLED")
        result["checksum_mode_head_http_status"] = status(checked_head)
        result["checksum_mode_head_matches"] = checked_head.get("ChecksumCRC64NVME") == checksum
    except ClientError as error:
        result["checksum_mode_head_http_status"] = status(error.response)
    except StoreError:
        result["checksum_mode_head_rejected_by_transport"] = True
    result["default_head_checksum_matches"] = head.get("ChecksumCRC64NVME") == checksum
    return result


def evaluate(cli, legacy, client, bucket, work):
    inventory = client.list_objects_v2(Bucket=bucket, MaxKeys=1)
    if inventory.get("Contents") or inventory.get("IsTruncated"):
        raise StoreError("R2 verification requires a new empty test bucket")
    put_statuses = Counter()

    def record_put(http_response, **_):
        put_statuses[http_response.status_code] += 1

    client.meta.events.register("after-call.s3.PutObject", record_put)
    basic, contents = make_inputs(cli, work)
    report = exchange(cli, legacy, client, bucket, basic, contents, work)
    report.update({
        "schema_version": 1, "service": "Cloudflare R2", "platform": platform.platform(),
        "cli_sha256": digest(cli), "previous_cli_sha256": digest(legacy),
        "snapshot_generation_basic_sha256": snapshot(cli, legacy, client, bucket, basic, work),
        "concurrent_writers": compete(cli, legacy, client, bucket, basic, work),
        "interruption": interrupt(cli, legacy, client, bucket, basic, work),
        "immutable_object": probe_conditional_object(client, bucket),
        "crc64nvme": probe_crc64(client, bucket),
        "http_put_status_counts": dict(sorted(put_statuses.items())),
    })
    assert put_statuses[409] + put_statuses[412] >= 3, put_statuses
    return report


def purge(client, bucket):
    inventory = client.list_objects_v2(Bucket=bucket, MaxKeys=1000)
    if inventory.get("IsTruncated"):
        raise StoreError("R2 test inventory exceeded its fixture bound")
    keys = [item["Key"] for item in inventory.get("Contents", [])]
    if any(key != CHECKSUM_KEY and not SYNC_KEY.fullmatch(key) for key in keys):
        raise StoreError("test bucket contains keys outside the verification namespace")
    uploads = client.list_multipart_uploads(Bucket=bucket, MaxUploads=1)
    if uploads.get("Uploads") or uploads.get("IsTruncated"):
        raise StoreError("test bucket contains a multipart upload that this runner did not create")

    def delete(key):
        if status(client.delete_object(Bucket=bucket, Key=key)) != 204:
            raise StoreError("R2 did not acknowledge a test object deletion")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(delete, keys))
    final = client.list_objects_v2(Bucket=bucket, MaxKeys=1)
    if final.get("Contents") or final.get("IsTruncated"):
        raise StoreError("test bucket still contains objects after cleanup")
    return {"schema_version": 1, "objects_deleted": len(keys), "bucket_empty": True,
            "multipart_uploads": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", nargs="?", type=Path)
    parser.add_argument("--previous-cli", type=Path)
    parser.add_argument("--account-id", default=os.getenv("IA_R2_ACCOUNT_ID"))
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--credentials-file", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--purge", action="store_true", help="empty the test bucket after a run")
    args = parser.parse_args()
    if not __debug__:
        parser.error("verification requires Python assertions")
    if not args.account_id or not is_test_bucket(args.bucket):
        parser.error("an account ID and an aiarc-r2-test-* bucket are required")
    if not args.purge and (args.cli is None or args.previous_cli is None):
        parser.error("supply both the current and previous CLI for verification")
    try:
        if args.json and os.path.lexists(args.json):
            raise StoreError("receipt path already exists")
        if not args.purge:
            cli = args.cli.resolve(strict=True)
            legacy = args.previous_cli.resolve(strict=True)
            if digest(cli) == digest(legacy):
                raise StoreError("compatibility verification requires distinct current and previous CLIs")
        client = r2_client(args.bucket, args.account_id, *credentials(args.credentials_file))
        try:
            if args.purge:
                report = purge(client, args.bucket)
            else:
                with tempfile.TemporaryDirectory(prefix="aiarc-r2-sync-test-") as temporary:
                    report = evaluate(cli, legacy, client, args.bucket, Path(temporary).resolve())
        finally:
            client.close()
        output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.json:
            with args.json.open("x", encoding="utf-8") as target:
                target.write(output)
        print(output, end="")
    except ClientError as error:
        print(f"R2 {error.operation_name} failed (HTTP {status(error.response)})", file=sys.stderr)
        return 1
    except (StoreError, AssertionError) as error:
        print(f"R2 verification failed ({type(error).__name__}): {error}", file=sys.stderr)
        return 1
    except (BotoCoreError, OSError) as error:
        print(f"R2 verification failed ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
