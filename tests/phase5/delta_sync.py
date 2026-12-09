"""Exercise the local delta-sync protocol and verify every recovered Basic archive."""

import argparse
import json
import os
import platform
import random
import re
import shutil
import signal
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from compaction import ROOT, digest, full, listing, make_basic


HASH = re.compile(r"[0-9a-f]{64}\Z")
NEVER = "f" * 64


def command(cli, verb, *arguments):
    return [cli, "sync", verb, *map(str, arguments), "--json"]


def invoke(cli, verb, *arguments):
    return subprocess.run(command(cli, verb, *arguments), capture_output=True, timeout=60)


def response(result):
    assert result.returncode == 0, (result.args, result.returncode, result.stderr)
    receipt = json.loads(result.stdout)
    assert receipt["schema_version"] == 1, receipt
    return receipt


def rejected(result, code=None):
    assert result.returncode > 0 and not result.stdout, (result.args, result.returncode, result.stderr)
    error = json.loads(result.stderr)
    assert error["schema_version"] == 1 and error["error"]["code"] == result.returncode, error
    if code is not None:
        assert result.returncode == code, error
    return result.returncode


def head(cli, store):
    token = response(invoke(cli, "head", store))["manifest"]
    if token is not None:
        assert isinstance(token, str) and HASH.fullmatch(token)
        assert (store / "HEAD").read_text(encoding="ascii") == token + "\n"
    return token


def init(cli, store):
    response(invoke(cli, "init", store))
    assert store.is_dir() and (store / "objects").is_dir() and head(cli, store) is None


def verify_push(receipt, expected, source_length):
    assert HASH.fullmatch(receipt["manifest"]) and receipt["manifest"] != expected, receipt
    assert receipt["previous_manifest"] == expected and receipt["archive_bytes"] == source_length, receipt
    for field in ("objects_written", "objects_reused", "bytes_written"):
        assert type(receipt[field]) is int and receipt[field] >= 0, receipt
    return receipt


def push(cli, store, source, expected, generation=None, source_length=None):
    arguments = [store, source, "--expect", expected or "none"]
    if generation is not None:
        arguments.extend(("--generation", generation))
    length = source.stat().st_size if source_length is None else source_length
    return verify_push(response(invoke(cli, "push", *arguments)), expected, length)


def pull(cli, store, output, reference, manifest=None, expected=None, legacy=None):
    arguments = [store, "--output", output]
    if manifest is not None:
        arguments.extend(("--manifest", manifest))
    receipt = response(invoke(cli, "pull", *arguments))
    assert receipt["manifest"] == (manifest if manifest is not None else expected), receipt
    assert receipt["archive_bytes"] == reference.stat().st_size, receipt
    assert output.read_bytes() == reference.read_bytes(), output
    full(legacy or cli, output)
    return digest(output)


def blobs(store):
    return {entry.name for entry in (store / "objects").iterdir() if HASH.fullmatch(entry.name)}


def verify_transfer(store, receipt, previous_objects):
    stored = blobs(store)
    added = stored - previous_objects
    assert previous_objects <= stored and receipt["manifest"] in stored
    assert receipt["objects_written"] == len(added), receipt
    assert receipt["bytes_written"] == sum((store / "objects" / key).stat().st_size for key in added), receipt


def make_inputs(cli, work):
    stable = {
        "00-fixed.bin": random.Random(160024).randbytes(3 << 20),
        "資料": None,
        "資料/空": None,
        "資料/未記入.txt": b"",
        "資料/説明.txt": "差分同期の共通原本\n".encode() * 1024,
    }
    contents = [
        {**stable, "資料/初版.txt": "更新前の原本\n".encode() * 1024},
        {**stable, "資料/更新.bin": random.Random(160025).randbytes(32 << 10)},
        {**stable, "資料/競合 A.bin": random.Random(160026).randbytes(16 << 10)},
        {**stable, "資料/競合 B.bin": random.Random(160027).randbytes(16 << 10)},
    ]
    basic = [make_basic(cli, work, i, files) for i, files in enumerate(contents, 1)]
    return basic, contents


def verify_tree(cli, archive, files):
    rows = {row["path"]: row for row in listing(cli, archive)}
    assert set(rows) == set(files), rows
    for name, data in files.items():
        row = rows[name]
        if data is None:
            assert row["kind"] == "directory", row
        else:
            assert row["kind"] == "file" and row["size"] == len(data), row
            assert subprocess.check_output([cli, "read", archive, "--path", name]) == data, name


def check_faults(cli, store, work, basic, first, second, initially_present):
    current = second["manifest"]
    new_material = blobs(store) - initially_present - {current}
    assert new_material, "incremental update introduced no new non-manifest objects"
    destination = work / "refused.aiarc"
    failures = {}

    def reject(label, verb, *args, code=None):
        failures[label] = rejected(invoke(cli, verb, *args), code=code)
        assert head(cli, store) == current and not os.path.lexists(destination)

    reject("wrong_initial_condition", "push", store, basic[2], "--expect", "none", code=7)
    reject("stale_condition", "push", store, basic[2], "--expect", first["manifest"], code=7)
    reject("missing_manifest", "pull", store, "--manifest", NEVER, "--output", destination)
    reject("noncanonical_manifest", "pull", store, "--manifest", NEVER.upper(), "--output", destination, code=7)

    object_directory = store / "objects"
    object_path = max((object_directory / key for key in sorted(new_material)), key=lambda path: path.stat().st_size)
    old_bytes = object_path.read_bytes()
    object_path.unlink()
    reject("missing_object", "pull", store, "--manifest", current, "--output", destination)
    object_path.write_bytes(bytes((old_bytes[0] ^ 1,)) + old_bytes[1:])
    reject("corrupted_object", "pull", store, "--manifest", current, "--output", destination)
    if os.name == "posix":
        object_path.unlink()
        alias = work / "blob-alias"
        alias.write_bytes(old_bytes)
        object_path.symlink_to(alias)
        reject("symbolic_object", "pull", store, "--manifest", current, "--output", destination)
        assert object_path.is_symlink() and alias.read_bytes() == old_bytes
        object_path.unlink()
    object_path.write_bytes(old_bytes)

    manifest_path = store / "objects" / current
    payload = manifest_path.read_bytes()
    manifest_path.write_bytes(bytes((payload[0] ^ 1,)) + payload[1:])
    failures["corrupted_manifest"] = rejected(invoke(cli, "pull", store, "--output", destination))
    assert (store / "HEAD").read_text(encoding="ascii") == current + "\n" and not os.path.lexists(destination)
    manifest_path.write_bytes(payload)

    corrupt = work / "damaged.aiarc"
    payload = bytearray(basic[2].read_bytes())
    payload[64] ^= 1
    corrupt.write_bytes(payload)
    reject("corrupted_source", "push", store, corrupt, "--expect", current)

    existing = work / "protected-existing.aiarc"
    marker = b"preserve the previous file"
    existing.write_bytes(marker)
    failures["existing_output"] = rejected(invoke(cli, "pull", store, "--output", existing))
    assert existing.read_bytes() == marker and head(cli, store) == current
    failures["existing_store"] = rejected(invoke(cli, "init", store))
    assert head(cli, store) == current
    if os.name == "posix":
        linked_store = work / "symbolic-store"
        linked_store.symlink_to(store, target_is_directory=True)
        reject("symbolic_store", "pull", linked_store, "--output", destination)
        dangling = work / "symbolic-output.aiarc"
        dangling.symlink_to(destination)
        failures["symbolic_output"] = rejected(invoke(cli, "pull", store, "--output", dangling))
        assert dangling.is_symlink() and not destination.exists() and head(cli, store) == current

    pull(cli, store, work / "after-damage-restored.aiarc", basic[1], expected=current)
    return failures


def races(cli, store, old, candidates, work):
    paths = list(candidates)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(invoke, cli, "push", store, path, "--expect", old) for path in paths]
    results = [job.result() for job in pending]
    assert sorted(result.returncode for result in results) == [0, 7], results
    winner = next(i for i, result in enumerate(results) if result.returncode == 0)
    receipt = verify_push(response(results[winner]), old, paths[winner].stat().st_size)
    rejected(results[1 - winner], code=7)
    assert head(cli, store) == receipt["manifest"]

    output = work / "raced-output.aiarc"
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(invoke, cli, "pull", store, "--output", output) for _ in range(2)]
    reads = sorted((job.result() for job in attempts), key=lambda result: result.returncode)
    assert reads[0].returncode == 0 and reads[1].returncode > 0, reads
    assert response(reads[0])["manifest"] == receipt["manifest"]
    rejected(reads[1])
    assert output.read_bytes() == paths[winner].read_bytes()
    full(cli, output)
    return {"writer_exits": sorted(result.returncode for result in results),
            "reader_exits": [result.returncode for result in reads],
            "winner_manifest": receipt["manifest"], "winner_basic_sha256": digest(output)}


def interrupted_upload(cli, work, basic, incremental):
    if os.name != "posix":
        return {"tested": False, "reason": "requires POSIX file locking and SIGKILL"}
    import fcntl

    store = work / "interrupted-store"
    init(cli, store)
    token = push(cli, store, basic[0], None)["manifest"]
    original = blobs(store)
    expected_staged = incremental["objects_written"]
    with (store / "LOCK").open("r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        arguments = command(cli, "push", store, basic[1], "--expect", token)
        with subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                deadline = time.monotonic() + 12
                prepared = set()
                while writer.poll() is None and time.monotonic() < deadline:
                    prepared = blobs(store) - original
                    if len(prepared) >= expected_staged:
                        break
                    time.sleep(0.005)
                assert len(prepared) == expected_staged and writer.poll() is None, (
                    "writer stopped before staging all immutable objects", len(prepared), expected_staged)
                assert (store / "HEAD").read_text(encoding="ascii") == token + "\n"
            finally:
                if writer.poll() is None:
                    writer.kill()
                stdout, _ = writer.communicate(timeout=15)
            assert writer.returncode == -signal.SIGKILL and not stdout
    prepared = blobs(store) - original
    assert len(prepared) == expected_staged and head(cli, store) == token
    manifest_candidates = [key for key in sorted(prepared)
                           if (store / "objects" / key).read_bytes().startswith(b"AIARCS01")]
    assert len(manifest_candidates) == 1, manifest_candidates
    staged_manifest = manifest_candidates[0]
    uncommitted_output = work / "uncommitted.aiarc"
    rejected(invoke(cli, "pull", store, "--manifest", staged_manifest, "--output", uncommitted_output), code=7)
    assert not os.path.lexists(uncommitted_output)
    pull(cli, store, work / "after-stop-current.aiarc", basic[0], expected=token)
    retry = push(cli, store, basic[1], token)
    assert retry["bytes_written"] == 0 and retry["objects_written"] == 0, retry
    assert retry["manifest"] == staged_manifest and prepared == blobs(store) - original
    pull(cli, store, work / "after-stop-retry.aiarc", basic[1], expected=retry["manifest"])
    return {"tested": True, "killed_before_commit": True, "staged_objects_before_retry": len(prepared),
            "staged_manifest_rejected": True,
            "uninterrupted_bytes_written": incremental["bytes_written"],
            "retry_bytes_written": retry["bytes_written"], "retry_verified": True}


def sync_snapshot(cli, store, work, basic, legacy):
    history = work / "snapshot.aiarc"
    subprocess.run([cli, "snapshot", "create", basic[0], "--output", history], check=True,
                   capture_output=True, timeout=60)
    subprocess.run([cli, "snapshot", "update", history, basic[1]], check=True,
                   capture_output=True, timeout=60)
    reference = work / "generation-one-export.aiarc"
    subprocess.run([cli, "snapshot", "export", history, "--generation", "1", "--output", reference],
                   check=True, capture_output=True, timeout=60)
    before = digest(history)
    receipt = push(cli, store, history, head(cli, store), generation=1,
                   source_length=reference.stat().st_size)
    checksum = pull(cli, store, work / "synchronized-generation.aiarc", reference,
                    expected=receipt["manifest"], legacy=legacy)
    assert checksum == digest(reference) and digest(history) == before
    return {"generation": 1, "manifest": receipt["manifest"], "basic_sha256": checksum}


def sync_supported_formats(cli, work):
    store = work / "format-store"
    init(cli, store)
    dictionary = ROOT / "fixtures" / "dictionary-0.1.aiarc"
    encrypted = ROOT / "fixtures" / "protection-0.3-basic.aiarc"
    dictionary_receipt = push(cli, store, dictionary, None)
    token = dictionary_receipt["manifest"]
    checksum = pull(cli, store, work / "dictionary-restored.aiarc", dictionary, expected=token)
    encrypted_checksum = digest(encrypted)
    previous_objects = blobs(store)
    exit_code = rejected(invoke(cli, "push", store, encrypted, "--expect", token))
    assert head(cli, store) == token and blobs(store) == previous_objects
    assert digest(encrypted) == encrypted_checksum
    return {"dictionary_basic_sha256": checksum, "protected_source_exit": exit_code}


def sync_malformed_manifest(cli, work):
    # Pack a short incompressible file so its raw chunk seeds a checksum-valid blob.
    malformed = b"AIARCS01" + random.Random(16206).randbytes(23)
    source = make_basic(cli, work, 5, {"malformed.bin": malformed})
    store = work / "malformed-store"
    init(cli, store)
    current = push(cli, store, source, None)["manifest"]
    objects = store / "objects"
    matching = [key for key in sorted(blobs(store)) if (objects / key).read_bytes() == malformed]
    assert len(matching) == 1, matching

    head_path = store / "HEAD"
    head_path.write_text(matching[0] + "\n", encoding="ascii")
    output = work / "malformed-output.aiarc"
    failure = invoke(cli, "pull", store, "--output", output)
    exit_code = rejected(failure, code=3)
    assert "truncated sync manifest" in json.loads(failure.stderr)["error"]["message"]
    assert not os.path.lexists(output) and head(cli, store) == matching[0]
    head_path.write_text(current + "\n", encoding="ascii")
    pull(cli, store, output, source, expected=current)
    return exit_code


def evaluate(cli, work, legacy, fixtures):
    basic, contents = make_inputs(cli, work)
    source_hashes = [digest(path) for path in basic]
    store = work / "store"
    init(cli, store)
    start = time.perf_counter_ns()
    first = push(cli, store, basic[0], None)
    first_ms = (time.perf_counter_ns() - start) / 1e6
    verify_transfer(store, first, set())
    initially_present = blobs(store)
    assert head(cli, store) == first["manifest"] and first["manifest"] in initially_present
    assert first["objects_written"] > 0 and first["bytes_written"] > 0
    start = time.perf_counter_ns()
    second = push(cli, store, basic[1], first["manifest"])
    second_ms = (time.perf_counter_ns() - start) / 1e6
    verify_transfer(store, second, initially_present)
    assert head(cli, store) == second["manifest"]
    assert second["objects_reused"] > 0 and second["objects_written"] < first["objects_written"]
    assert second["bytes_written"] < first["bytes_written"]
    prior = work / "pulled-prior.aiarc"
    current = work / "pulled-current.aiarc"
    pulled = {
        "prior_sha256": pull(cli, store, prior, basic[0], manifest=first["manifest"], legacy=legacy),
        "current_sha256": pull(cli, store, current, basic[1], expected=second["manifest"], legacy=legacy),
    }
    verify_tree(legacy or cli, prior, contents[0])
    verify_tree(legacy or cli, current, contents[1])
    failures = check_faults(cli, store, work, basic, first, second, initially_present)
    race = races(cli, store, second["manifest"], basic[2:], work)
    interrupted = interrupted_upload(cli, work, basic, second)
    snapshot = sync_snapshot(cli, store, work, basic, legacy)
    formats = sync_supported_formats(cli, work)
    failures["malformed_manifest_valid_hash"] = sync_malformed_manifest(cli, work)
    assert [digest(path) for path in basic] == source_hashes
    if fixtures is not None:
        fixtures.mkdir()
        for name, file in (("source-first.aiarc", basic[0]), ("source-second.aiarc", basic[1]),
                           ("pulled-prior.aiarc", prior), ("pulled-current.aiarc", current)):
            shutil.copyfile(file, fixtures / name)
    return {
        "schema_version": 1, "platform": platform.platform(), "cli_sha256": digest(cli),
        "legacy_cli_sha256": digest(legacy) if legacy else None,
        "source_basic_sha256": source_hashes[:2], "first_push": first,
        "incremental_push": second, "first_push_ms": first_ms, "incremental_push_ms": second_ms,
        "pulled": pulled, "source_archives_unchanged": True, "rejected": failures,
        "races": race, "interruption": interrupted, "snapshot_generation": snapshot,
        "formats": formats,
    }


def main():
    if not __debug__:
        raise RuntimeError("delta sync validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--legacy-cli", type=Path)
    parser.add_argument("--keep-fixtures", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    cli = args.cli.resolve(strict=True)
    legacy = args.legacy_cli.resolve(strict=True) if args.legacy_cli else None
    with tempfile.TemporaryDirectory(prefix="aiarc-delta-sync-") as temporary:
        receipt = evaluate(cli, Path(temporary).resolve(), legacy, args.keep_fixtures)
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
