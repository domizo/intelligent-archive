"""Exercise the release CLI and independently specified Snapshot 0.2 bytes."""
import argparse
import json
import os
import platform
import random
import signal
import struct
import subprocess
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from snapshot_vector import FIXTURE, FRAME, NEW_RAW, RAW, ROOT, build, frame
from blake3 import blake3


LEGACY = ROOT / "fixtures/basic-0.1.aiarc"


def invoke(cli, *args, code=0, **kwargs):
    result = subprocess.run([cli, *args], capture_output=True, timeout=120, **kwargs)
    if result.returncode != code:
        raise AssertionError((str(cli), args, code, result.returncode,
                              result.stderr.decode(errors="replace")))
    return result


def cli_json(cli, *args):
    return json.loads(invoke(cli, *args, "--json").stdout)


def history(cli, path, generations, trailing=0):
    result = cli_json(cli, "snapshot", "list", path)
    assert result["format_version"] == "0.2" and result["recovery_bytes"] == trailing, result
    assert [gen["generation"] for gen in result["generations"]] == generations, result
    return result["generations"]


def verified(cli, path):
    result = cli_json(cli, "verify", path, "--full")
    assert result["verified"] == "full", result


def golden_checks(cli, previous_cli, work, passed):
    data, (first, second) = build()
    assert data == FIXTURE.read_bytes()
    records = history(cli, FIXTURE, [1, 2])
    assert [rec["committed_end"] for rec in records] == [first.end, second.end]
    assert [rec["appended_data_bytes"] for rec in records] == [len(RAW), len(NEW_RAW)]
    assert invoke(cli, "read", FIXTURE, "--path", "docs/a.txt").stdout == RAW
    assert invoke(cli, "read", FIXTURE, "--path", "docs/b.txt").stdout == NEW_RAW
    inspected = cli_json(cli, "inspect", FIXTURE)
    assert (inspected["archive_size"], inspected["generation"], inspected["committed_end"],
            inspected["recovery_bytes"]) == (len(data), 2, len(data), 0), inspected
    verified(cli, FIXTURE)
    passed.append("independent two-generation golden vector and latest reads")

    for name in ("basic-0.1.aiarc", "preview-1.aiarc", "intelligence-1.aiarc"):
        verified(cli, ROOT / "fixtures" / name)
    exported = work / "generation-one.aiarc"
    invoke(cli, "snapshot", "export", FIXTURE, "--generation", "1", "--output", exported)
    assert exported.read_bytes() == LEGACY.read_bytes()
    verified(previous_cli, exported)
    assert invoke(previous_cli, "read", exported, "--path", "docs/a.txt").stdout == RAW
    invoke(previous_cli, "verify", FIXTURE, code=4)
    passed.append("new CLI reads legacy fixtures; old CLI rejects 0.2 and reads byte-identical 0.1 export")

    phases = {
        "frame_prefix": second.start + 43,
        "data": second.data_start + 1,
        "metadata": second.metadata_start + 11,
        "physical_map": second.map_start + 5,
        "directory": second.directory_start + 51,
        "footer": second.footer_start + 37,
    }
    recovered = {}
    for name, position in phases.items():
        interrupted = work / f"interrupted-{name}.aiarc"
        interrupted.write_bytes(data[:position])
        history(cli, interrupted, [1], position - first.end)
        verified(cli, interrupted)
        invoke(cli, "snapshot", "update", interrupted, LEGACY, code=7)
        assert interrupted.read_bytes() == data[:position]
        result = cli_json(cli, "snapshot", "recover", interrupted)
        assert result["removed_bytes"] == position - first.end, result
        assert interrupted.read_bytes() == data[:first.end]
        result = cli_json(cli, "snapshot", "recover", interrupted)
        assert result["removed_bytes"] == 0, result
        recovered[name] = position - first.end
    passed.append("six partial frame boundaries recover to the exact previous committed bytes")

    corruptions = {
        "parent_hash": second.start + 51,
        "frame_length": second.start + 25,
        "frame_checksum": second.start + 82,
        "metadata": second.metadata_start + 2,
        "map": second.map_start,
        "directory": second.directory_start + 19,
        "footer": second.footer_start + 49,
    }
    for name, offset in corruptions.items():
        corrupt = work / f"corrupt-{name}.aiarc"
        changed = bytearray(data)
        changed[offset] ^= 1
        corrupt.write_bytes(changed)
        invoke(cli, "snapshot", "list", corrupt, code=3)
        invoke(cli, "snapshot", "recover", corrupt, code=3)
        assert corrupt.read_bytes() == changed
    # Even a valid header checksum cannot hide the complete footer of this frame at EOF.
    conflicting = work / "header-conflicts-with-complete-footer.aiarc"
    changed = bytearray(data)
    changed[second.start + 25] ^= 1
    changed[second.start + 80:second.data_start] = blake3(
        changed[second.start:second.start + 80]).digest(length=16)
    conflicting.write_bytes(changed)
    invoke(cli, "snapshot", "list", conflicting, code=3)
    invoke(cli, "snapshot", "recover", conflicting, code=3)
    assert conflicting.read_bytes() == changed
    # A complete footer has meaning only at the offset predicted by its frame.
    stray_footer = work / "footer-without-frame.aiarc"
    stray_footer.write_bytes(data[:first.end] + data[second.footer_start:])
    invoke(cli, "snapshot", "list", stray_footer, code=3)
    passed.append("complete malformed records and a footer outside a frame are rejected")

    data_corrupt = work / "corrupt-chunk.aiarc"
    changed = bytearray(data)
    changed[second.data_start] ^= 1
    data_corrupt.write_bytes(changed)
    history(cli, data_corrupt, [1, 2])
    invoke(cli, "verify", data_corrupt, "--full", code=3)
    passed.append("whole-archive verification detects stored DATA damage")
    return recovered


def limits(cli, work, passed):
    fixed, (first, _) = build()
    offsets = (("metadata_limit", 32, (16 << 20) + 1),
               ("map_limit", 40, (16 << 20) // 8 + 1))
    for name, offset, size in offsets:
        archive = work / f"{name}.aiarc"
        # Start from a correctly linked, physically present frame header.
        extra, _, _ = frame(first.end, 2, first.footer_start,
                            blake3(fixed[first.footer_start:first.end]).digest(),
                            b"", b"\x83\x01\x80\x80", [])
        prefix = bytearray(extra[:FRAME.size])
        struct.pack_into("<Q", prefix, offset, size)
        prefix[80:] = blake3(prefix[:80]).digest(length=16)
        archive.write_bytes(fixed[:first.end] + prefix)
        invoke(cli, "snapshot", "list", archive, code=6)
    size_cap = work / "generation_limit.aiarc"
    contents = bytearray(fixed[:64])
    parent_offset, parent_digest = 0, bytes(32)
    for number in range(1, 258):
        chunk, footer, layout = frame(len(contents), number, parent_offset, parent_digest,
                                     b"", b"\x83\x01\x80\x80", [])
        contents.extend(chunk)
        parent_offset, parent_digest = layout.footer_start, blake3(footer).digest()
    size_cap.write_bytes(contents)
    invoke(cli, "snapshot", "list", size_cap, code=6)
    passed.append("metadata, physical map and 256-generation bounds")


def pack(cli, source, output):
    invoke(cli, "pack", source, "--compression", "fast", "--output", output)


def real_updates(cli, previous_cli, work, passed):
    history_path = work / "data.aiarc"
    base_src = work / "base"
    next_src = work / "next"
    empty_src = work / "empty"
    for root in (base_src, next_src, empty_src):
        root.mkdir()
    stable = random.Random(51934).randbytes(2 << 20)
    (base_src / "shared.bin").write_bytes(stable)
    (next_src / "shared.bin").write_bytes(stable)
    (base_src / "retired.txt").write_bytes(b"visible only in generation 1\n")
    updated = b"phase five\n" * 32768
    (next_src / "new.txt").write_bytes(updated)
    base = work / "base.aiarc"
    new = work / "next.aiarc"
    empty = work / "empty.aiarc"
    for source, output in ((base_src, base), (next_src, new), (empty_src, empty)):
        pack(cli, source, output)

    invoke(cli, "snapshot", "create", base, "--output", history_path)
    original_length = history_path.stat().st_size
    original_digest = sha256(history_path.read_bytes()).hexdigest()
    facts = cli_json(cli, "inspect", new)
    assert facts["raw_chunks"] > 0 and facts["zstd_chunks"] > 0, facts
    invoke(cli, "snapshot", "update", history_path, new)
    generation_one, generation_two = history(cli, history_path, [1, 2])
    assert generation_one["committed_end"] == original_length
    assert 0 < generation_two["appended_data_bytes"] < facts["data_size"] // 10
    with history_path.open("rb") as current:
        assert sha256(current.read(original_length)).hexdigest() == original_digest
    assert invoke(cli, "read", history_path, "--path", "shared.bin",
                  "--offset", "65433", "--length", "131072").stdout == stable[65433:196505]
    assert invoke(cli, "read", history_path, "--path", "new.txt").stdout == updated
    exported = work / "prior.aiarc"
    invoke(cli, "snapshot", "export", history_path, "--generation", "1", "--output", exported)
    assert invoke(previous_cli, "read", exported, "--path", "retired.txt").stdout == (
        b"visible only in generation 1\n")
    extracted = work / "extracted"
    invoke(cli, "extract", history_path, "--output", extracted)
    assert sorted(p.name for p in extracted.iterdir()) == ["new.txt", "shared.bin"]
    assert (extracted / "shared.bin").read_bytes() == stable
    assert (extracted / "new.txt").read_bytes() == updated
    passed.append("real updates reuse unchanged RAW chunks and append only new stored DATA")
    passed.append("older generations retain logically deleted files and latest extraction matches originals")

    invoke(cli, "snapshot", "update", history_path, new)
    pages = history(cli, history_path, [1, 2, 3])
    assert pages[-1]["appended_data_bytes"] == 0, pages
    invoke(cli, "snapshot", "update", history_path, empty)
    pages = history(cli, history_path, [1, 2, 3, 4])
    assert pages[-1]["appended_data_bytes"] == 0 and pages[-1]["logical_files"] == 0, pages
    verified(cli, history_path)
    # Generation 4 has no files. Verification still checks the DATA of earlier generations.
    corrupt_old = work / "corrupt-old-data.aiarc"
    damaged = bytearray(history_path.read_bytes())
    damaged[pages[0]["start"] + FRAME.size] ^= 1
    corrupt_old.write_bytes(damaged)
    history(cli, corrupt_old, [1, 2, 3, 4])
    invoke(cli, "verify", corrupt_old, "--full", code=3)
    passed.append("unchanged and empty generations append zero DATA and verify historical payloads")

    latest = work / "compact.aiarc"
    invoke(cli, "snapshot", "export", history_path, "--output", latest)
    assert latest.stat().st_size < history_path.stat().st_size
    assert cli_json(previous_cli, "list", latest)["entries"] == []
    verified(previous_cli, latest)
    passed.append("export excludes unselected history and compacts a logically empty latest generation")

    before = sha256(history_path.read_bytes()).hexdigest()
    before_export = sha256(exported.read_bytes()).hexdigest()
    invoke(cli, "snapshot", "create", base, "--output", history_path, code=7)
    invoke(cli, "snapshot", "export", history_path, "--generation", "2", "--output", exported, code=7)
    assert sha256(history_path.read_bytes()).hexdigest() == before
    assert sha256(exported.read_bytes()).hexdigest() == before_export
    passed.append("existing output files remain byte-identical on create and export conflicts")

    extra_source = ROOT / "fixtures/preview-1.aiarc"
    unsupported = work / "unsupported-input.aiarc"
    invoke(cli, "snapshot", "create", extra_source, "--output", unsupported, code=4)
    invoke(cli, "snapshot", "update", history_path, extra_source, code=4)
    assert not unsupported.exists()
    assert sha256(history_path.read_bytes()).hexdigest() == before
    passed.append("unsupported snapshot inputs leave existing archives and new paths intact")

    if os.name == "posix":
        symbolic = work / "symbolic.aiarc"
        symbolic.symlink_to(history_path.name)
        invoke(cli, "snapshot", "update", symbolic, base, code=7)
        invoke(cli, "snapshot", "recover", symbolic, code=7)
        hard = work / "hard.aiarc"
        os.link(history_path, hard)
        invoke(cli, "snapshot", "update", history_path, base, code=7)
        invoke(cli, "snapshot", "recover", hard, code=7)
        assert sha256(history_path.read_bytes()).hexdigest() == before
        passed.append("symlink and hardlink targets are refused for in-place mutation")
    return {"source_basic_data_bytes": facts["data_size"],
            "generation_two_appended_data_bytes": generation_two["appended_data_bytes"],
            "history_bytes": history_path.stat().st_size, "compacted_latest_bytes": latest.stat().st_size}


def stop_after_data(cli, path, next_file, initial, stored_bytes):
    output = subprocess.Popen([cli, "snapshot", "update", path, next_file],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and output.poll() is None:
            if path.stat().st_size >= initial + FRAME.size + 4096:
                output.send_signal(signal.SIGSTOP)
                _, status = os.waitpid(output.pid, os.WUNTRACED)
                if not os.WIFSTOPPED(status):
                    output.returncode = os.waitstatus_to_exitcode(status)
                    raise AssertionError("updater completed before the test could stop it")
                assert initial + FRAME.size + 4096 <= path.stat().st_size < initial + FRAME.size + stored_bytes
                return output
            time.sleep(0.001)
        raise AssertionError("updater did not write observed DATA")
    except BaseException:
        if output.poll() is None:
            output.kill()
        output.communicate(timeout=15)
        raise


def interruption(cli, work, passed):
    archive = work / "interrupted-process.aiarc"
    input_dir = work / "large"
    large = work / "large.aiarc"
    input_dir.mkdir()
    with (input_dir / "large.bin").open("wb") as file:
        rng = random.Random(94223)
        for _ in range(128):
            file.write(rng.randbytes(1 << 20))
    pack(cli, input_dir, large)
    stored = cli_json(cli, "inspect", large)["data_size"]
    invoke(cli, "snapshot", "create", LEGACY, "--output", archive)
    first_bytes = archive.read_bytes()
    writer = stop_after_data(cli, archive, large, len(first_bytes), stored)
    try:
        tail = archive.stat().st_size - len(first_bytes)
        with archive.open("rb") as file, large.open("rb") as candidate:
            assert file.read(len(first_bytes)) == first_bytes
            assert len(file.read(FRAME.size)) == FRAME.size
            candidate.seek(64)
            assert file.read(4096) == candidate.read(4096)
        history(cli, archive, [1], tail)
        tried = invoke(cli, "snapshot", "update", archive, LEGACY, code=7)
        assert b"lock" in tried.stderr.lower(), tried.stderr
        tried = invoke(cli, "snapshot", "recover", archive, code=7)
        assert b"lock" in tried.stderr.lower(), tried.stderr
        assert archive.stat().st_size == len(first_bytes) + tail
        passed.append("competing update and recovery cannot mutate a writer-locked archive")
    finally:
        writer.kill()
        writer.communicate(timeout=15)
    assert writer.returncode == -signal.SIGKILL
    history(cli, archive, [1], tail)
    assert invoke(cli, "read", archive, "--path", "docs/a.txt").stdout == RAW
    verified(cli, archive)
    result = cli_json(cli, "snapshot", "recover", archive)
    assert result["removed_bytes"] == tail, result
    assert archive.read_bytes() == first_bytes
    invoke(cli, "snapshot", "update", archive, LEGACY)
    history(cli, archive, [1, 2])
    verified(cli, archive)
    passed.append("actual SIGKILL after DATA write recovers byte-identical prior commit and allows retry")
    return {"stopped_after_appended_bytes": tail, "exit_code": writer.returncode,
            "planned_new_data_bytes": stored, "restored_commit_bytes": len(first_bytes)}


def file_size_limit(cli, work, passed):
    import resource

    archive = work / "interrupted-io-failure.aiarc"
    invoke(cli, "snapshot", "create", LEGACY, "--output", archive)
    earlier = archive.read_bytes()
    tail = FRAME.size + 4096
    capped_size = len(earlier) + tail

    def enforce_cap():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (capped_size, capped_size))

    failed = invoke(cli, "snapshot", "update", archive, work / "large.aiarc", code=5,
                    preexec_fn=enforce_cap)
    assert archive.stat().st_size == capped_size
    assert archive.read_bytes()[:len(earlier)] == earlier
    history(cli, archive, [1], tail)
    assert cli_json(cli, "snapshot", "recover", archive)["removed_bytes"] == tail
    assert archive.read_bytes() == earlier
    passed.append("kernel file-size I/O failure preserves and recovers the exact previous commit")
    return {"bytes_before_recovery": capped_size, "removed_bytes": tail,
            "exit_code": failed.returncode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--legacy-cli", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--work-parent", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise ValueError("run without Python assertion optimization")
    cli = args.cli.resolve(strict=True)
    previous_cli = args.legacy_cli.resolve(strict=True)
    checks = []
    with tempfile.TemporaryDirectory(prefix="aiarc-snapshot-", dir=args.work_parent) as location:
        work = Path(location).resolve()
        truncations = golden_checks(cli, previous_cli, work, checks)
        limits(cli, work, checks)
        size = real_updates(cli, previous_cli, work, checks)
        killed = interruption(cli, work, checks) if os.name == "posix" else None
        io_failure = file_size_limit(cli, work, checks) if os.name == "posix" else None
    result = {"platform": platform.platform(), "verified": checks, "checks_passed": len(checks),
              "legacy_cli_sha256": sha256(previous_cli.read_bytes()).hexdigest(),
              "cli_sha256": sha256(cli.read_bytes()).hexdigest(),
              "independent_fixture_sha256": sha256(FIXTURE.read_bytes()).hexdigest(),
              "simulated_tail_bytes_removed": truncations, "size": size, "interruption": killed,
              "file_size_io_failure": io_failure}
    rendered = json.dumps(result, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            output.write(rendered)
    print(rendered, end="")


if __name__ == "__main__":
    main()
