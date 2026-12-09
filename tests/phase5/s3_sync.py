"""Exercise archive sync against a disposable, loopback S3-compatible server."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import platform
import sys
import tempfile
from threading import Barrier, Event
import time
from uuid import uuid4

from delta_sync import ROOT, digest, full, make_inputs, verify_push, verify_tree
from compaction import succeeds

sys.path.insert(0, str(ROOT))
from experiments.s3_sync import pull, push  # noqa: E402
from experiments.s3_sync_backend import CommitUncertain, Conflict, S3Store, StoreError, local_client  # noqa: E402


class StoreProxy:
    def __init__(self, store):
        self.store = store

    def __getattr__(self, name):
        return getattr(self.store, name)


class UnacknowledgedCommit(StoreProxy):
    def __init__(self, store, applied):
        super().__init__(store)
        self.applied = applied
        self.candidate = None

    def commit_head(self, etag, candidate):
        self.candidate = candidate
        if self.applied:
            self.store.commit_head(etag, candidate)
        raise CommitUncertain("injected failure obtaining the commit response")


class OrderedContender(StoreProxy):
    def __init__(self, store, inflight, first_done, first):
        super().__init__(store)
        self.inflight = inflight
        self.first_done = first_done
        self.first = first
        self.expected_etag = None
        self.candidate = None

    def commit_head(self, etag, candidate):
        self.expected_etag, self.candidate = etag, candidate
        # Both operations have staged their payloads and captured the same old HEAD.
        # Order their HTTP writes so the stale-precondition check is deterministic.
        self.inflight.wait(timeout=25)
        if not self.first:
            assert self.first_done.wait(timeout=25), "first conditional write did not finish"
            return self.store.commit_head(etag, candidate)
        try:
            return self.store.commit_head(etag, candidate)
        finally:
            self.first_done.set()


def rejected(error_type, operation, *args, **kwargs):
    try:
        operation(*args, **kwargs)
    except error_type as error:
        return type(error).__name__
    raise AssertionError(f"expected {error_type.__name__} from {operation.__name__}")


def remote_objects(client, bucket, prefix):
    base = f"{prefix}/objects/"
    response = client.list_objects_v2(Bucket=bucket, Prefix=base)
    assert not response["IsTruncated"], "fixture exceeds a single inventory page"
    return {row["Key"].removeprefix(base): row["Size"] for row in response.get("Contents", [])}


def verify_transfer(client, bucket, prefix, receipt, previous):
    current = remote_objects(client, bucket, prefix)
    written = current.keys() - previous.keys()
    assert all(current.get(name) == size for name, size in previous.items())
    assert receipt["objects_written"] == len(written), receipt
    assert receipt["bytes_written"] == sum(current[name] for name in written), receipt
    assert type(receipt["reuse_validation_bytes"]) is int and receipt["reuse_validation_bytes"] >= 0
    return current


def pull_equal(cli, previous_cli, store, output, archive, token, *, current=False):
    result = pull(cli, store, output, None if current else token)
    assert result["manifest"] == token and result["archive_bytes"] == archive.stat().st_size, result
    assert output.read_bytes() == archive.read_bytes(), output
    full(previous_cli, output)
    return digest(output)


def faults(cli, client, bucket, prefix, store, basic, prior, current, previous, work):
    failures = {}
    snapshot = store.read_head()
    inventory = remote_objects(client, bucket, prefix)
    absent = work / "unpublished.aiarc"
    failures["stale_expected_manifest"] = rejected(Conflict, push, cli, store, basic, prior)
    failures["initial_head_exists"] = rejected(Conflict, store.commit_head, None, prior)
    failures["uncommitted_manifest"] = rejected(StoreError, pull, cli, store, absent, "f" * 64)
    assert store.read_head() == snapshot and not absent.exists()

    data_objects = inventory.keys() - previous.keys() - {current}
    token = max(data_objects, key=inventory.__getitem__)
    key = f"{prefix}/objects/{token}"
    data = store.get_object(token, inventory[token])
    failures["bounded_object_download"] = rejected(StoreError, store.get_object, token, len(data) - 1)
    client.delete_object(Bucket=bucket, Key=key)
    failures["missing_object"] = rejected(StoreError, pull, cli, store, absent, current)
    client.put_object(Bucket=bucket, Key=key, Body=bytes((data[0] ^ 1,)) + data[1:])
    failures["corrupt_object"] = rejected(StoreError, pull, cli, store, absent, current)
    failures["reuse_of_corrupt_object"] = rejected(StoreError, push, cli, store, basic, current)
    client.put_object(Bucket=bucket, Key=key, Body=data)

    manifest_key = f"{prefix}/objects/{current}"
    manifest = store.get_object(current, inventory[current])
    client.put_object(Bucket=bucket, Key=manifest_key, Body=bytes((manifest[0] ^ 1,)) + manifest[1:])
    failures["corrupt_manifest"] = rejected(StoreError, pull, cli, store, absent, current)
    client.put_object(Bucket=bucket, Key=manifest_key, Body=manifest)
    assert not absent.exists() and store.read_head() == snapshot

    existing = work / "existing.aiarc"
    marker = b"retain the previous file"
    existing.write_bytes(marker)
    failures["existing_output"] = rejected(StoreError, pull, cli, store, existing, current)
    assert existing.read_bytes() == marker
    return failures


def controlled_race(cli, previous_cli, client, bucket, basic, work):
    store = S3Store(client, bucket, "race")
    initial = push(cli, store, basic[0], None)["manifest"]
    etag = store.read_head()[1]
    barrier = Barrier(2)
    event = Event()
    winner, loser = (OrderedContender(store, barrier, event, first) for first in (True, False))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(push, cli, winner, basic[2], initial)
        second = pool.submit(rejected, Conflict, push, cli, loser, basic[3], initial)
        committed, conflict = first.result(timeout=60), second.result(timeout=60)
    assert winner.expected_etag == loser.expected_etag == etag
    assert winner.candidate == committed["manifest"] and store.read_head()[0] == winner.candidate
    assert loser.candidate != winner.candidate
    staged = work / "raced-loser.aiarc"
    assert loser.candidate in remote_objects(client, bucket, "race")
    blocked = rejected(StoreError, pull, cli, store, staged, loser.candidate)
    assert not staged.exists()
    output = work / "raced-winner.aiarc"
    basic_sha = pull_equal(cli, previous_cli, store, output, basic[2], winner.candidate, current=True)
    return {"captured_same_etag": True, "ordered_http_commit_attempts": 2,
            "winner_manifest": winner.candidate, "winner_basic_sha256": basic_sha,
            "loser_manifest": loser.candidate, "loser_error": conflict,
            "staged_loser_pull_error": blocked}


def interruption(cli, previous_cli, client, bucket, basic, work):
    store = S3Store(client, bucket, "interruption")
    initial = push(cli, store, basic[0], None)["manifest"]
    starting = store.read_head()
    before = remote_objects(client, bucket, "interruption")
    failed = UnacknowledgedCommit(store, applied=False)
    not_applied = rejected(CommitUncertain, push, cli, failed, basic[1], initial)
    staged = remote_objects(client, bucket, "interruption")
    assert store.read_head() == starting and failed.candidate in (staged.keys() - before.keys())
    absent = work / "interrupted-uncommitted.aiarc"
    rejected(StoreError, pull, cli, store, absent, failed.candidate)
    assert not absent.exists()
    pull_equal(cli, previous_cli, store, work / "interrupted-prior.aiarc", basic[0], initial, current=True)
    retry = push(cli, store, basic[1], initial)
    assert retry["manifest"] == failed.candidate and retry["objects_written"] == retry["bytes_written"] == 0
    assert remote_objects(client, bucket, "interruption") == staged
    pull_equal(cli, previous_cli, store, work / "interrupted-retried.aiarc", basic[1], retry["manifest"], current=True)

    uncertain = UnacknowledgedCommit(store, applied=True)
    acknowledged = push(cli, uncertain, basic[2], retry["manifest"])
    assert acknowledged["commit_reconciled"] is True
    assert store.read_head()[0] == uncertain.candidate == acknowledged["manifest"]
    pull_equal(cli, previous_cli, store, work / "interrupted-ack-lost.aiarc",
               basic[2], acknowledged["manifest"], current=True)
    return {"commit_not_applied_error": not_applied, "old_head_preserved": True,
            "orphaned_objects_before_retry": len(staged.keys() - before.keys()),
            "retry": retry, "successful_commit_without_acknowledgement": acknowledged}


def evaluate(cli, previous_cli, endpoint, work):
    client = local_client(endpoint)
    put_statuses = Counter()

    def record_put(http_response, **_):
        put_statuses[http_response.status_code] += 1

    client.meta.events.register("after-call.s3.PutObject", record_put)
    bucket = f"aiarc-s3-test-{uuid4().hex}"
    client.create_bucket(Bucket=bucket)
    basic, contents = make_inputs(cli, work)
    prefix = "exchange"
    store = S3Store(client, bucket, prefix)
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
    old = work / "exchange-prior.aiarc"
    current = work / "exchange-current.aiarc"
    prior_sha = pull_equal(cli, previous_cli, store, old, basic[0], initial["manifest"])
    current_sha = pull_equal(cli, previous_cli, store, current, basic[1], token, current=True)
    verify_tree(previous_cli, current, contents[1])

    history, projection = work / "history.aiarc", work / "first-generation.aiarc"
    succeeds(cli, "snapshot", "create", basic[0], "--output", history)
    succeeds(cli, "snapshot", "update", history, basic[1])
    succeeds(cli, "snapshot", "export", history, "--generation", "1", "--output", projection)
    snapshot_store = S3Store(client, bucket, "snapshot")
    snap = push(cli, snapshot_store, history, None, generation=1)
    snap_sha = pull_equal(cli, previous_cli, snapshot_store, work / "snapshot-restored.aiarc",
                          projection, snap["manifest"], current=True)
    failure_cases = faults(cli, client, bucket, prefix, store, basic[1], initial["manifest"], token, inventory, work)
    contenders = controlled_race(cli, previous_cli, client, bucket, basic, work)
    retry_cases = interruption(cli, previous_cli, client, bucket, basic, work)
    assert put_statuses[409] + put_statuses[412] >= 2, put_statuses
    blocked_urls = {
        "external": "http://object-store.invalid:8080",
        "credentials": "http://demo:dummy@127.0.0.1:8080",
        "proxy_path": "http://127.0.0.1:8080/send",
    }
    return {
        "schema_version": 1, "platform": platform.platform(), "cli_sha256": digest(cli),
        "previous_cli_sha256": digest(previous_cli), "first_push": initial,
        "incremental_push": updated, "first_push_ms": first_ms, "incremental_push_ms": update_ms,
        "etag_is_distinct_from_manifest": True, "prior_basic_sha256": prior_sha,
        "current_basic_sha256": current_sha, "snapshot_generation_basic_sha256": snap_sha,
        "faults": failure_cases, "concurrent_writers": contenders, "interruption": retry_cases,
        "http_put_status_counts": dict(sorted(put_statuses.items())),
        "endpoint_rejections": {name: rejected(StoreError, local_client, url)
                                for name, url in blocked_urls.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--previous-cli", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    assert __debug__, "validation requires Python assertions"
    cli = args.cli.resolve(strict=True)
    previous_cli = args.previous_cli.resolve(strict=True) if args.previous_cli else cli
    with tempfile.TemporaryDirectory(prefix="aiarc-s3-sync-test-") as temp:
        report = evaluate(cli, previous_cli, args.endpoint, Path(temp).resolve())
    output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as target:
            target.write(output)
    print(output, end="")


if __name__ == "__main__":
    main()
