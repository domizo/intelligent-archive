"""Verify compaction of a local delta-sync store and restore every retained revision."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import subprocess
import tempfile
import time

from delta_sync import blobs, command, digest, head, init, invoke, make_basic, pull, push, rejected, response


def compact(cli, source, output):
    return response(invoke(cli, "compact", source, "--output", output))


def object_path(store, token):
    return store / "objects" / token


def inventory(store):
    """Snapshot regular object bytes and identify links without following them."""
    paths = [*store.iterdir(), *(store / "objects").iterdir()]
    return {path.relative_to(store).as_posix(): (
        ("link", os.readlink(path)) if path.is_symlink()
        else ("file", digest(path)) if path.is_file()
        else ("directory", None)
    ) for path in paths}


def bytes_for(store, tokens):
    return sum(object_path(store, token).stat().st_size for token in tokens)


def receipt_for(source, reachable, omitted, current, revisions, ignored):
    return {"schema_version": 1, "manifest": current, "revisions": revisions,
            "objects_written": len(reachable), "bytes_written": bytes_for(source, reachable),
            "omitted_objects": len(omitted), "omitted_bytes": bytes_for(source, omitted),
            "ignored_entries": ignored}


def make_archives(cli, work):
    shared = {"00-fixed.bin": random.Random(59201).randbytes(1 << 20), "資料": None,
              "資料/空": None, "資料/empty.txt": b""}
    originals = [
        {**shared, "資料/初版.bin": random.Random(59202).randbytes(96 << 10)},
        {**shared, "資料/説明.txt": "差分同期の履歴\n".encode() * 200},
        {**shared, "資料/更新.bin": random.Random(59203).randbytes(32 << 10)},
        {**shared, "資料/中断.bin": random.Random(59204).randbytes(384 << 10)},
    ]
    return [make_basic(cli, work, i, files) for i, files in enumerate(originals, 1)]


def manifest_pieces(store, token):
    payload = object_path(store, token).read_bytes()
    assert payload.startswith(b"AIARCS01")
    count = int.from_bytes(payload[88:92], "little")
    assert len(payload) == 92 + count * 36
    return {payload[92 + index * 36:124 + index * 36].hex() for index in range(count)}


def stage_uncommitted(cli, source, work, archive, current, reachable):
    control = work / "control-store"
    shutil.copytree(source, control)
    hypothetical = push(cli, control, archive, current)
    prepared = blobs(control) - reachable
    assert hypothetical["manifest"] in prepared and len(prepared) > 1
    test = {"manifest": hypothetical["manifest"], "objects_staged": len(prepared),
            "killed_before_commit": False}

    if os.name != "posix":
        for token in prepared:
            shutil.copyfile(object_path(control, token), object_path(source, token))
        assert head(cli, source) == current
        return prepared, test

    import fcntl

    concurrent = work / "while-writer-waited"
    with (source / "LOCK").open("r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        args = command(cli, "push", source, archive, "--expect", current)
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                deadline = time.monotonic() + 15
                while writer.poll() is None and time.monotonic() < deadline:
                    object_names = {entry.name for entry in (source / "objects").iterdir()}
                    if object_names == reachable | prepared:
                        break
                    time.sleep(0.005)
                else:
                    raise AssertionError("did not observe all immutable objects before the locked commit")
                assert writer.poll() is None and head(cli, source) == current
                got = compact(cli, source, concurrent)
                assert got == receipt_for(source, reachable, prepared, current, 3, 0), got
                assert blobs(concurrent) == reachable and head(cli, concurrent) == current
            finally:
                if writer.poll() is None:
                    writer.kill()
                stdout, stderr = writer.communicate(timeout=15)
            assert writer.returncode == -signal.SIGKILL and not stdout, (writer.returncode, stdout, stderr)
    assert head(cli, source) == current and blobs(source) == reachable | prepared
    test.update(killed_before_commit=True, compacted_while_writer_waited=True)
    return prepared, test


def check_rejections(cli, work, source, tokens):
    failed = {}

    def refuse(label, input_store, output, code):
        snapshot = inventory(input_store)
        existed = os.path.lexists(output)
        failed[label] = rejected(invoke(cli, "compact", input_store, "--output", output), code=code)
        assert existed == os.path.lexists(output) and inventory(input_store) == snapshot
        assert not list(work.glob(".aiarc-sync-store-*"))

    pristine = work / "fault-store"
    shutil.copytree(source, pristine)
    after_first = set().union(*(manifest_pieces(pristine, token) for token in tokens[1:]))
    old_only = manifest_pieces(pristine, tokens[0]) - after_first
    assert old_only
    older_data = max((object_path(pristine, token) for token in sorted(old_only)),
                     key=lambda path: path.stat().st_size)
    absent = work / "no-output"
    data = older_data.read_bytes()
    older_data.unlink()
    refuse("missing_historical_object", pristine, absent, 5)
    older_data.write_bytes(bytes((data[0] ^ 1,)) + data[1:])
    refuse("corrupt_historical_object", pristine, absent, 3)
    older_data.write_bytes(data)

    older_manifest = object_path(pristine, tokens[0])
    payload = older_manifest.read_bytes()
    older_manifest.unlink()
    refuse("missing_historical_manifest", pristine, absent, 5)
    older_manifest.write_bytes(bytes((payload[0] ^ 1,)) + payload[1:])
    refuse("corrupt_historical_manifest", pristine, absent, 3)
    older_manifest.write_bytes(payload)
    assert inventory(pristine) == inventory(source)

    sentinel = work / "existing-output"
    sentinel.mkdir()
    (sentinel / "marker").write_bytes(b"prior output")
    refuse("existing_output", source, sentinel, 7)
    assert {p.name: p.read_bytes() for p in sentinel.iterdir()} == {"marker": b"prior output"}
    refuse("output_is_source", source, source, 7)
    refuse("nested_output", source, source / "objects" / "nested", 7)
    case_alias = source.with_name(source.name.upper())
    if case_alias.is_dir() and case_alias.samefile(source):
        refuse("nested_output_case_alias", source, case_alias / "objects" / "nested", 7)

    if os.name == "posix":
        external = work / "external"
        external.write_bytes(data)
        older_data.unlink()
        older_data.symlink_to(external)
        refuse("symbolic_historical_object", pristine, absent, 7)
        assert external.read_bytes() == data
        alias = work / "output-alias"
        alias.symlink_to(work, target_is_directory=True)
        refuse("symbolic_output_parent", source, alias / "absent", 7)
        broken = work / "existing-output-link"
        broken.symlink_to(absent, target_is_directory=True)
        refuse("symbolic_output", source, broken, 7)
        assert broken.is_symlink() and not absent.exists()

        import resource

        def limit_output():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))

        before = inventory(source)
        children = set(work.iterdir())
        args = command(cli, "compact", source, "--output", absent)
        failed["staging_write_failure"] = rejected(subprocess.run(
            args, capture_output=True, timeout=60, preexec_fn=limit_output), code=5)
        assert not absent.exists() and set(work.iterdir()) == children and inventory(source) == before
    return failed


def check_special_inventory(cli, work, source, reachable, omitted, current):
    report = None
    if os.name == "posix":
        suspect = work / "orphan-link-store"
        shutil.copytree(source, suspect)
        external = work / "inventory-marker"
        external.write_bytes(b"never copied or opened as an object")
        alias = object_path(suspect, "f" * 64)
        alias.symlink_to(external)
        special = object_path(suspect, "e" * 64)
        os.mkfifo(special)
        before = inventory(suspect)
        result = work / "skipped-unsafe-orphans"
        report = compact(cli, suspect, result)
        assert report == receipt_for(source, reachable, omitted, current, 3, 3), report
        assert blobs(result) == reachable and inventory(suspect) == before
        assert alias.is_symlink() and external.read_bytes() == b"never copied or opened as an object"
    return report


def check_paths(cli, source, destination, expected, work):
    race_output = work / "compaction-race"
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(invoke, cli, "compact", source, "--output", race_output) for _ in range(2)]
        first, second = sorted((task.result() for task in tasks), key=lambda result: result.returncode)
    assert response(first) == expected
    rejected(second, code=7)
    assert inventory(race_output) == inventory(destination)
    assert not list(work.glob(".aiarc-sync-store-*"))
    return [first.returncode, second.returncode]


def check_empty(cli, work, source, orphan):
    empty = work / "empty-source"
    output = work / "empty-output"
    init(cli, empty)
    shutil.copyfile(object_path(source, orphan), object_path(empty, orphan))
    original = inventory(empty)
    receipt = compact(cli, empty, output)
    assert receipt == receipt_for(empty, set(), {orphan}, None, 0, 0), receipt
    assert head(cli, output) is None and blobs(output) == set()
    assert {entry.name for entry in output.iterdir()} == {"LOCK", "objects"}
    assert inventory(empty) == original
    return receipt


def evaluate(cli, work, previous, fixtures):
    archives = make_archives(cli, work)
    source = work / "source-store"
    init(cli, source)
    tokens = []
    for archive in archives[:3]:
        report = push(cli, source, archive, tokens[-1] if tokens else None)
        tokens.append(report["manifest"])
    current = tokens[-1]
    reachable = blobs(source)
    omitted, staged = stage_uncommitted(cli, source, work, archives[3], current, reachable)
    assert blobs(source) == reachable | omitted and head(cli, source) == current
    marker = source / "objects" / ".aiarc-sync-stale-staging-file"
    marker.write_bytes(b"staging bytes that were never linked")

    before = inventory(source)
    destination = work / "compacted-store"
    expected = receipt_for(source, reachable, omitted, current, 3, 1)
    start = time.perf_counter_ns()
    receipt = compact(cli, source, destination)
    elapsed = (time.perf_counter_ns() - start) / 1e6
    assert receipt == expected, receipt
    assert head(cli, destination) == current and inventory(source) == before
    assert set(inventory(destination)) == {"HEAD", "LOCK", "objects", *(f"objects/{h}" for h in reachable)}
    assert all(object_path(destination, token).read_bytes() == object_path(source, token).read_bytes()
               and not object_path(destination, token).samefile(object_path(source, token))
               for token in reachable)
    assert (destination / "HEAD").read_bytes() == (source / "HEAD").read_bytes()

    files = []
    for index, (token, archive) in enumerate(zip(tokens, archives), 1):
        restored = pull(cli, destination, work / f"restored-{index}.aiarc", archive, manifest=token)
        legacy = pull(previous, destination, work / f"pre-compaction-cli-{index}.aiarc", archive, manifest=token)
        assert restored == legacy == digest(archive)
        files.append({"revision": index, "manifest": token, "archive_bytes": archive.stat().st_size,
                      "basic_sha256": restored, "pre_compaction_cli_pull_verified": True})
    uncommitted = work / "uncommitted.aiarc"
    rejected(invoke(cli, "pull", destination, "--manifest", staged["manifest"],
                    "--output", uncommitted), code=7)
    assert not os.path.lexists(uncommitted)

    again = work / "compacted-twice"
    clean = compact(cli, destination, again)
    assert clean == receipt_for(destination, reachable, set(), current, 3, 0), clean
    assert inventory(again) == inventory(destination)
    # The old executable can append to the rewritten version and the new one can restore it.
    appended = push(previous, again, archives[3], current)
    assert appended["manifest"] == staged["manifest"] and appended["revision"] == 4
    pull(cli, again, work / "post-compaction-append.aiarc", archives[3], expected=appended["manifest"])

    failures = check_rejections(cli, work, source, tokens)
    skipped = check_special_inventory(cli, work, source, reachable, omitted, current)
    race = check_paths(cli, source, destination, expected, work)
    empty = check_empty(cli, work, source, staged["manifest"])
    assert inventory(source) == before
    if fixtures is not None:
        fixtures.mkdir()
        shutil.copytree(source, fixtures / "source-store")
        shutil.copytree(destination, fixtures / "compacted-store")
        for index, archive in enumerate(archives[:3], 1):
            shutil.copyfile(archive, fixtures / f"original-{index}.aiarc")
    return {"schema_version": 1, "platform": platform.platform(), "cli_sha256": digest(cli),
            "previous_cli_sha256": digest(previous), "compaction": receipt, "elapsed_ms": elapsed,
            "retained_archives": files, "source_unchanged": True, "staged_upload": staged,
            "rejected": failures, "unsafe_inventory": skipped, "output_race_exits": race,
            "empty_compaction": empty, "append_with_previous_cli": appended}


def main():
    if not __debug__:
        raise RuntimeError("sync compaction validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--previous-cli", type=Path, required=True)
    parser.add_argument("--keep-fixtures", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="aiarc-sync-compaction-") as temporary:
        result = evaluate(args.cli.resolve(strict=True), Path(temporary).resolve(),
                          args.previous_cli.resolve(strict=True), args.keep_fixtures)
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
