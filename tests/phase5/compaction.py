"""Verify a compacted Snapshot 0.2 against its source generations and Basic originals."""
import argparse
import json
import os
import platform
import random
import shutil
import stat
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FRAME_HEADER_BYTES = 96
KEEP = 3
TOTAL = 5
TIME_NS = 1_767_225_600_000_000_000


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def invoke(cli, *args, **kwargs):
    return subprocess.run([cli, *map(str, args)], capture_output=True, timeout=90, **kwargs)


def succeeds(cli, *args):
    result = invoke(cli, *args)
    assert result.returncode == 0, (args, result.returncode, result.stderr)
    return result.stdout


def cli_json(cli, *args):
    return json.loads(succeeds(cli, *args, "--json"))


def full(cli, path):
    assert cli_json(cli, "verify", path, "--full")["verified"] == "full"


def history(cli, path, generations, recovery_bytes=0):
    result = cli_json(cli, "snapshot", "list", path)
    assert result["format_version"] == "0.2", result
    assert result["recovery_bytes"] == recovery_bytes, result
    assert [row["generation"] for row in result["generations"]] == list(generations), result
    return result["generations"]


def originals():
    stable = random.Random(30603).randbytes(256 << 10)
    discarded_one = random.Random(30601).randbytes(768 << 10)
    discarded_two = random.Random(30602).randbytes(768 << 10)
    returning = random.Random(30604).randbytes(96 << 10)
    notes = "範囲の検証・空のフォルダ・確認済みの原本\n".encode() * 768
    return [
        {"00-obsolete.bin": discarded_one, "docs": None, "docs/old.txt": b"first generation\n"},
        {"00-shared.bin": stable, "01-obsolete.bin": discarded_two,
         "docs": None, "docs/shared.txt": notes},
        {"00-shared.bin": stable, "docs": None, "docs/shared.txt": notes,
         "docs/空": None, "docs/empty.txt": b"", "docs/資料.txt": b"third generation\n",
         "returned.bin": returning},
        {"00-shared.bin": stable, "docs": None, "docs/shared.txt": notes,
         "docs/空": None, "docs/empty.txt": b"", "docs/資料.txt": b"fourth generation\n"},
        {"00-shared.bin": stable, "docs": None, "docs/shared.txt": notes,
         "docs/空": None, "docs/empty.txt": b"", "docs/資料.txt": b"fifth generation\n",
         "returned.bin": returning},
    ]


def make_basic(cli, work, number, entries):
    tree = work / f"source-{number}"
    tree.mkdir()
    for name, data in sorted(entries.items()):
        path = tree / name
        if data is None:
            path.mkdir()
        else:
            path.write_bytes(data)
    for name, data in entries.items():
        path = tree / name
        path.chmod(0o750 if data is None else (0o640 if number % 2 else 0o644))
        timestamp = TIME_NS + number * 1_000_007_003
        os.utime(path, ns=(timestamp, timestamp))
    packed = work / f"basic-{number}.aiarc"
    succeeds(cli, "pack", tree, "--compression", "fast", "--output", packed)
    return packed


def make_source(cli, work, content):
    basic = [make_basic(cli, work, generation, files)
             for generation, files in enumerate(content, 1)]
    source = work / "history.aiarc"
    succeeds(cli, "snapshot", "create", basic[0], "--output", source)
    for path in basic[1:]:
        succeeds(cli, "snapshot", "update", source, path)
    full(cli, source)
    return source, basic


def compact_args(source, dest, keep):
    return ("snapshot", "compact", source, "--output", dest, "--keep-last", keep, "--json")


def check_receipt(raw, source, dest, retained):
    receipt = json.loads(raw)
    assert receipt["schema_version"] == 1, receipt
    assert receipt["source_bytes"] == source.stat().st_size, receipt
    assert receipt["output_bytes"] == dest.stat().st_size, receipt
    assert [(row["source_generation"], row["output_generation"])
            for row in receipt["generations"]] == list(zip(retained, range(1, len(retained) + 1))), receipt
    return receipt


def compact(cli, source, dest, retained):
    raw = succeeds(cli, *compact_args(source, dest, len(retained)))
    return check_receipt(raw, source, dest, retained)


def listing(cli, archive):
    table = cli_json(cli, "list", archive)
    assert table["next_cursor"] is None, table
    return table["entries"]


def verify_exports(cli, older, previous, source, compacted, basic, content, work):
    checked = []
    for new_gen, original_gen in enumerate(range(TOTAL - KEEP + 1, TOTAL + 1), 1):
        old = work / f"before-{original_gen}.aiarc"
        new = work / f"after-{new_gen}.aiarc"
        succeeds(cli, "snapshot", "export", source, "--generation", original_gen, "--output", old)
        succeeds(previous, "snapshot", "export", compacted, "--generation", new_gen, "--output", new)
        full(older, new)
        expected_rows = listing(older, basic[original_gen - 1])
        assert listing(cli, old) == listing(older, new) == expected_rows
        entries = content[original_gen - 1]
        assert {row["path"] for row in expected_rows} == set(entries)
        assert any(row["mtime_sec"] is not None for row in expected_rows)
        files = {path: data for path, data in entries.items() if data is not None}
        for path, data in files.items():
            assert succeeds(older, "read", new, "--path", path) == data, path
        checked.append({"source_generation": original_gen, "output_generation": new_gen,
                        "files": len(files), "directories": len(entries) - len(files),
                        "original_bytes": sum(map(len, files.values())),
                        "metadata_entries": len(expected_rows),
                        "byte_identical_basic_exports": old.read_bytes() == new.read_bytes()})
    return checked


def expect_rejected(result, path, existing=None):
    assert result.returncode > 0 and not result.stdout, (
        result.args, result.returncode, result.stdout, result.stderr,
    )
    error = json.loads(result.stderr)
    assert error["schema_version"] == 1 and error["error"]["code"] == result.returncode, error
    if existing is None:
        assert not os.path.lexists(path), path
    else:
        assert path.read_bytes() == existing, path
    return result.returncode


def failure_cases(cli, source, basic, content, source_history, work):
    failures = {}
    no_output = work / "rejected.aiarc"
    original = source.read_bytes()

    def reject(label, path, keep=KEEP):
        before = path.read_bytes()
        before_names = set(work.iterdir())
        failures[label] = expect_rejected(invoke(cli, *compact_args(path, no_output, keep)), no_output)
        assert path.read_bytes() == before, path
        assert set(work.iterdir()) == before_names

    reject("zero_keep", source, 0)
    reject("exceeds_history", source, TOTAL + 1)
    reject("basic_input", basic[0])
    failures["missing_keep"] = expect_rejected(invoke(
        cli, "snapshot", "compact", source, "--output", no_output, "--json",
    ), no_output)

    interrupted = work / "interrupted.aiarc"
    tail = b"AIARCG02"
    interrupted.write_bytes(original + tail)
    history(cli, interrupted, range(1, TOTAL + 1), len(tail))
    reject("unfinished_tail", interrupted)

    pruned_offset = source_history[0]["start"] + FRAME_HEADER_BYTES
    retained_predecessor = source_history[1]["start"] + FRAME_HEADER_BYTES
    latest_offset = source_history[-1]["start"] + FRAME_HEADER_BYTES
    assert original[pruned_offset:pruned_offset + 48] == content[0]["00-obsolete.bin"][:48]
    assert original[retained_predecessor:retained_predecessor + 48] == content[1]["00-shared.bin"][:48]
    assert source_history[-1]["appended_data_bytes"] > 0
    for label, offset in (("corrupted_pruned_data", pruned_offset),
                          ("corrupted_shared_predecessor", retained_predecessor),
                          ("corrupted_latest_data", latest_offset)):
        corrupt = work / f"{label}.aiarc"
        modified = bytearray(original)
        modified[offset] ^= 1
        corrupt.write_bytes(modified)
        history(cli, corrupt, range(1, TOTAL + 1))
        reject(label, corrupt)

    existing = work / "existing.aiarc"
    marker = b"preserve this destination" * 16
    existing.write_bytes(marker)
    failures["existing_output"] = expect_rejected(invoke(
        cli, *compact_args(source, existing, KEEP),
    ), existing, marker)
    failures["source_is_destination"] = expect_rejected(invoke(
        cli, *compact_args(source, source, KEEP),
    ), source, original)

    if os.name == "posix":
        linked = work / "symbolic-source.aiarc"
        linked.symlink_to(source.name)
        reject("symbolic_input", linked)
        assert linked.is_symlink() and os.readlink(linked) == source.name

        alias = work / "hardlink-source.aiarc"
        os.link(source, alias)
        reject("hardlinked_input", alias)
        alias.unlink()

        dangling = work / "symbolic-destination.aiarc"
        dangling.symlink_to("not-present.aiarc")
        result = invoke(cli, *compact_args(source, dangling, KEEP))
        assert dangling.is_symlink() and os.readlink(dangling) == "not-present.aiarc"
        assert not (work / "not-present.aiarc").exists()
        assert result.returncode > 0 and not result.stdout, result
        failures["dangling_output"] = result.returncode

    assert source.read_bytes() == original
    return failures


def check_output_race(cli, source, work):
    dest = work / "contested.aiarc"
    before = set(work.iterdir())
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(invoke, cli, *compact_args(source, dest, KEEP)) for _ in range(2)]
        attempts = sorted((job.result() for job in jobs), key=lambda row: row.returncode)
    assert attempts[0].returncode == 0 and attempts[1].returncode > 0, attempts
    check_receipt(attempts[0].stdout, source, dest, range(TOTAL - KEEP + 1, TOTAL + 1))
    assert not attempts[1].stdout and set(work.iterdir()) == before | {dest}
    full(cli, dest)
    return [result.returncode for result in attempts]


def check_io_failure(cli, source, work):
    import resource
    import signal

    def limit_output():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))

    before = set(work.iterdir())
    dest = work / "size-limited.aiarc"
    result = invoke(cli, *compact_args(source, dest, KEEP), preexec_fn=limit_output)
    code = expect_rejected(result, dest)
    assert set(work.iterdir()) == before
    return code


def check_source_lock(cli, previous, source, work):
    import fcntl

    checksum = digest(source)
    original_mode = stat.S_IMODE(source.stat().st_mode)
    readonly_copy = work / "readonly-compacted.aiarc"
    source.chmod(0o400)
    try:
        compact(cli, source, readonly_copy, range(TOTAL - KEEP + 1, TOTAL + 1))
        full(previous, readonly_copy)
        assert stat.S_IMODE(source.stat().st_mode) == 0o400 and digest(source) == checksum
    finally:
        source.chmod(original_mode)

    no_output = work / "writer-locked.aiarc"
    before = set(work.iterdir())
    with source.open("r+b") as writer:
        fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = invoke(cli, *compact_args(source, no_output, KEEP))
        rejection = expect_rejected(result, no_output)
        assert b"lock" in result.stderr.lower(), result.stderr
    assert set(work.iterdir()) == before and digest(source) == checksum
    return {"read_only_input_verified": True, "writer_lock_rejection_exit": rejection}


def evaluate(cli, older, previous, work, keep_fixtures):
    content = originals()
    source, basic = make_source(cli, work, content)
    source_hash = digest(source)
    original_history = history(cli, source, range(1, TOTAL + 1))
    retained = range(TOTAL - KEEP + 1, TOTAL + 1)
    dest = work / "compacted.aiarc"
    start = time.perf_counter_ns()
    report = compact(cli, source, dest, retained)
    elapsed_ms = (time.perf_counter_ns() - start) / 1e6

    full(previous, dest)
    compact_history = history(previous, dest, range(1, KEEP + 1))
    assert compact_history[0]["appended_data_bytes"] > original_history[TOTAL - KEEP]["appended_data_bytes"]
    assert [row["appended_data_bytes"] for row in compact_history[1:]] == [
        row["appended_data_bytes"] for row in original_history[TOTAL - KEEP + 1:]]
    expected_marker = content[0]["00-obsolete.bin"][:48]
    assert expected_marker in source.read_bytes() and expected_marker not in dest.read_bytes()
    assert dest.stat().st_size < source.stat().st_size
    exports = verify_exports(cli, older, previous, source, dest, basic, content, work)

    latest = work / "latest-only.aiarc"
    compact(cli, source, latest, [TOTAL])
    full(previous, latest)
    history(previous, latest, [1])
    assert listing(previous, latest) == listing(previous, source)
    compact_all = work / "all-generations.aiarc"
    compact(cli, source, compact_all, range(1, TOTAL + 1))
    full(previous, compact_all)
    history(previous, compact_all, range(1, TOTAL + 1))
    kept_again = work / "compacted-again.aiarc"
    compact(cli, dest, kept_again, range(1, KEEP + 1))
    assert kept_again.read_bytes() == dest.read_bytes()

    # The compacted file remains an ordinary 0.2 snapshot and can be updated by the old CLI.
    updating = work / "compacted-for-update.aiarc"
    shutil.copyfile(dest, updating)
    succeeds(previous, "snapshot", "update", updating, basic[-1])
    updated = history(previous, updating, range(1, KEEP + 2))
    assert updated[-1]["appended_data_bytes"] == 0
    full(previous, updating)

    rejections = failure_cases(cli, source, basic, content, original_history, work)
    race = check_output_race(cli, source, work)
    source_lock = None
    if os.name == "posix":
        rejections["output_io_failure"] = check_io_failure(cli, source, work)
        source_lock = check_source_lock(cli, previous, source, work)
    assert digest(source) == source_hash
    if keep_fixtures is not None:
        keep_fixtures.mkdir()
        for path in (source, dest):
            shutil.copyfile(path, keep_fixtures / path.name)
    return {"schema_version": 1, "platform": platform.platform(), "cli_sha256": digest(cli),
            "legacy_cli_sha256": digest(older), "previous_cli_sha256": digest(previous),
            "source_sha256": source_hash, "compacted_sha256": digest(dest),
            "source_bytes": source.stat().st_size, "output_bytes": dest.stat().st_size,
            "saved_bytes": source.stat().st_size - dest.stat().st_size,
            "wall_ms": elapsed_ms, "compaction": report, "source_unchanged": True,
            "source_appended_data_bytes": [row["appended_data_bytes"] for row in original_history],
            "compacted_appended_data_bytes": [row["appended_data_bytes"] for row in compact_history],
            "retained_exports": exports, "keep_all_verified": True,
            "keep_latest_verified": True, "idempotent_keep_all": True,
            "append_after_compaction": True, "output_race_exit_codes": race,
            "source_lock": source_lock, "rejected": rejections}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--legacy-cli", type=Path, help="reader for exported standalone Basic files")
    parser.add_argument("--previous-cli", type=Path, help="Snapshot 0.2 reader from before compaction")
    parser.add_argument("--work-parent", type=Path)
    parser.add_argument("--keep-fixtures", type=Path, help="new directory for generated snapshots")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("compaction verification requires Python assertions")
    cli = args.cli.resolve(strict=True)
    older = args.legacy_cli.resolve(strict=True) if args.legacy_cli else cli
    previous = args.previous_cli.resolve(strict=True) if args.previous_cli else cli
    with tempfile.TemporaryDirectory(prefix="aiarc-compaction-", dir=args.work_parent) as temporary:
        result = evaluate(cli, older, previous, Path(temporary).resolve(), args.keep_fixtures)
    receipt = json.dumps(result, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(receipt)
    print(receipt, end="")


if __name__ == "__main__":
    main()
