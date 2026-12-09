"""Verify the Linux probe through an actual kernel mount and the Core CLI."""

import argparse
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

from image_search import ROOT, digest, run


PAYLOAD = "00-original.bin"
PAGED_DIRECTORY = "資料/多数の項目"
ARCHIVE_DATA_OFFSET = 64
FIXTURE_MTIME = 946_684_800
KIB = 1024
REQUIRED_FLAGS = {"ro", "nosuid", "nodev", "noexec"}
OCTAL_ESCAPE = re.compile(rb"\\([0-7]{3})")


def populate(source):
    source.mkdir()
    (source / "空").mkdir()
    (source / "資料" / "ネスト").mkdir(parents=True)
    (source / "資料" / "空ファイル").touch()
    (source / "資料" / "ネスト" / "日本語.txt").write_bytes("原本照合\n".encode() * 200)
    (source / PAYLOAD).write_bytes(random.Random(6217).randbytes(1200 * KIB) + b"last")
    (source / "圧縮.txt").write_bytes("範囲読み取り\n".encode() * 4000)
    return {path.relative_to(source).as_posix(): None if path.is_dir() else path.read_bytes()
            for path in source.rglob("*")}


def listed(cli, archive):
    page = json.loads(run(cli, "list", archive, "--limit", "1000", "--json").stdout)
    assert page["next_cursor"] is None, page
    return {entry["path"]: entry for entry in page["entries"]}


def verified(cli, archive, kind):
    receipt = json.loads(run(cli, "verify", archive, f"--{kind}", "--json").stdout)
    assert receipt["verified"] == kind, receipt


def mount_info(point):
    encoded_point = os.fsencode(point)
    for line in Path("/proc/self/mountinfo").read_bytes().splitlines():
        fields, details = (part.split() for part in line.split(b" - ", 1))
        name = OCTAL_ESCAPE.sub(lambda match: bytes([int(match[1], 8)]), fields[4])
        if name == encoded_point:
            return {"filesystem": os.fsdecode(details[0]), "source": os.fsdecode(details[1]),
                    "mount_id": int(fields[0]), "options": sorted(os.fsdecode(fields[5]).split(",")),
                    "super_options": sorted(os.fsdecode(details[2]).split(","))}
    return None


def wait_for_mount(process, point):
    start = time.monotonic()
    while time.monotonic() - start < 15:
        kernel = mount_info(point)
        if kernel is not None:
            assert kernel["filesystem"] == "fuse" or kernel["filesystem"].startswith("fuse."), kernel
            assert kernel["source"] == "aiarc" and REQUIRED_FLAGS <= set(kernel["options"]), kernel
            assert "default_permissions" in kernel["super_options"], kernel
            assert "allow_other" not in kernel["super_options"], kernel
            return {**kernel, "startup_ms": (time.monotonic() - start) * 1000}
        if process.poll() is not None:
            raise RuntimeError(f"mount process exited before mounting ({process.returncode})")
        time.sleep(0.025)
    raise TimeoutError("the kernel did not register the FUSE mount")


def unmount(point):
    failures = []
    for program, args in (("fusermount3", ("-u",)), ("fusermount", ("-u",)), ("umount", ())):
        executable = shutil.which(program)
        if executable is None:
            continue
        try:
            result = subprocess.run([executable, *args, "--", point], capture_output=True, timeout=5)
        except subprocess.TimeoutExpired:
            failures.append(f"{program}: timed out")
            continue
        if result.returncode == 0 and mount_info(point) is None:
            return program
        failures.append(f"{program}: {result.stderr.decode(errors='replace').strip()}")
    raise RuntimeError(f"could not unmount the temporary FUSE test directory: {failures}")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def io_timeout(_signal, _frame):
    raise TimeoutError("a test operation inside the FUSE mount timed out")


@contextmanager
def mounted(probe, archive, point, log):
    point.mkdir()
    with log.open("xb") as stderr:
        process = subprocess.Popen([probe, archive, point], stdin=subprocess.DEVNULL,
                                   stdout=stderr, stderr=stderr)
        try:
            receipt = wait_for_mount(process, point)
            previous_handler = signal.signal(signal.SIGALRM, io_timeout)
            signal.alarm(30)
            try:
                yield receipt
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous_handler)
            receipt["unmounted_with"] = unmount(point)
            receipt["exit_code"] = process.wait(timeout=10)
            assert receipt["exit_code"] == 0 and not any(point.iterdir()), receipt
        except BaseException as error:
            stop(process)
            if mount_info(point) is not None:
                try:
                    unmount(point)
                except RuntimeError as failure:
                    error.add_note(str(failure))
            error.add_note(f"mount process output:\n{log.read_text(errors='replace')[-4000:]}")
            raise


def rejected(operation, allowed):
    try:
        operation()
    except OSError as error:
        assert error.errno in allowed, (error, allowed)
        return errno.errorcode[error.errno]
    raise AssertionError("the protected operation succeeded")


def verify_ranges(cli, archive, point, original):
    cases = [(0, 23), (8 * KIB, 300 * KIB), (1024 * KIB + 57, 2048),
             (len(original) - 7, 1024), (len(original), 1024), (len(original) + 17, 1024)]
    results = []
    with (point / PAYLOAD).open("rb", buffering=0) as source:
        for offset, length in cases:
            start = time.perf_counter_ns()
            actual = os.pread(source.fileno(), length, offset)
            elapsed_ms = (time.perf_counter_ns() - start) / 1e6
            expected = original[offset:offset + length]
            assert actual == expected, (offset, length, len(actual))
            # The CLI accepts exact in-file ranges. POSIX pread clamps at EOF.
            if offset <= len(original):
                independent = run(cli, "read", archive, "--path", PAYLOAD,
                                  "--offset", str(offset), "--length", str(len(expected))).stdout
                assert independent == actual, (offset, length)
            results.append({"offset": offset, "requested": length, "returned": len(actual),
                            "elapsed_ms": elapsed_ms})
    # The packer uses 16 KiB through 256 KiB for the first FastCDC chunk.
    assert cases[1][0] < 16 * KIB < 256 * KIB < sum(cases[1]), cases[1]
    return results


def populate_paged_directory(source):
    directory = source / PAGED_DIRECTORY
    directory.mkdir()
    names = [f"{i:04d}-" + "a" * 192 for i in range(384)]
    for name in names:
        (directory / name).touch()
    return names


def fix_metadata(source):
    for path in source.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
        os.utime(path, (FIXTURE_MTIME, FIXTURE_MTIME))


def verify_tree(cli, archive, point, expected, paged_names):
    entries = listed(cli, archive)
    actual_paths = {path.relative_to(point).as_posix() for path in point.rglob("*")}
    paged_paths = {f"{PAGED_DIRECTORY}/{name}" for name in paged_names}
    assert actual_paths == set(entries) == (set(expected) | paged_paths)
    # The directory names alone exceed 72 KiB. scandir must continue after
    # the initial directory reply and the kernel's normal getdents buffer.
    with os.scandir(point / PAGED_DIRECTORY) as directory:
        observed = [entry.name for entry in directory if entry.is_file(follow_symlinks=False)]
    assert sorted(observed) == paged_names
    assert all(entries[name]["kind"] == "file" and entries[name]["size"] == 0 for name in paged_paths)
    for name, content in expected.items():
        mounted_path = point / name
        host = mounted_path.lstat()
        entry = entries[name]
        assert not host.st_mode & 0o222, (name, oct(host.st_mode))
        if content is None:
            assert entry["kind"] == "directory" and stat.S_ISDIR(host.st_mode), name
        else:
            assert entry["kind"] == "file" and stat.S_ISREG(host.st_mode), name
            assert host.st_size == entry["size"] == len(content), name
            independent = run(cli, "read", archive, "--path", name).stdout
            assert mounted_path.read_bytes() == independent == content, name
    return len(entries)


def verify_read_only(point):
    original, extra = point / PAYLOAD, point / "must-not-appear"
    operations = {
        "write": lambda: original.write_bytes(b"new content"),
        "create": lambda: extra.touch(exist_ok=False),
        "rename": lambda: original.rename(extra),
        "unlink": original.unlink,
        "mkdir": extra.mkdir,
        "chmod": lambda: original.chmod(0o777),
    }
    errors = {name: rejected(action, {errno.EROFS, errno.EACCES, errno.EPERM})
              for name, action in operations.items()}
    assert not extra.exists() and original.is_file()
    return errors


def startup_rejections(probe, archive, work):
    nonempty = work / "nonempty-view"
    nonempty.mkdir()
    marker = nonempty / "preserved"
    marker.write_bytes(b"existing output\n")
    target = work / "symlink-target"
    target.mkdir()
    link = work / "symlink-view"
    link.symlink_to(target, target_is_directory=True)
    writable_parent = work / "writable-parent"
    writable_parent.mkdir()
    writable_parent.chmod(0o777)
    child = writable_parent / "owned-view"
    child.mkdir()
    cases = {"nonempty": (nonempty, nonempty, b"must be empty"),
             "symlink": (link, target, b"must be physical"),
             "writable_parent": (child, child, b"needs trusted ancestors")}
    exits = {}
    for name, (point, physical_point, message) in cases.items():
        try:
            result = subprocess.run([probe, archive, point], capture_output=True, timeout=6)
        finally:
            if mount_info(physical_point) is not None:
                unmount(physical_point)
        assert result.returncode > 0 and message in result.stderr and not result.stdout, result
        exits[name] = result.returncode
    assert marker.read_bytes() == b"existing output\n" and link.is_symlink() and not any(target.iterdir())
    return exits


def verify_existing_mount(cli, probe, work):
    source = work / "empty-source"
    source.mkdir()
    archive = work / "empty.aiarc"
    run(cli, "pack", source, "--output", archive)
    point = work / "empty-view"
    with mounted(probe, archive, point, work / "empty.log") as kernel:
        assert not any(point.iterdir())
        result = subprocess.run([probe, archive, point], capture_output=True, timeout=6)
        assert result.returncode > 0 and b"already a mountpoint" in result.stderr, result
        assert mount_info(point)["mount_id"] == kernel["mount_id"], kernel
    return {"exit_code": result.returncode, "existing_mount": kernel}


def verify_dictionary(cli, probe, work):
    archive = ROOT / "fixtures/dictionary-0.1.aiarc"
    verified(cli, archive, "full")
    inspection = json.loads(run(cli, "inspect", archive, "--json").stdout)
    assert inspection["zstd_dictionary_chunks"] == 2, inspection
    entries = listed(cli, archive)
    point = work / "dictionary-view"
    with mounted(probe, archive, point, work / "dictionary.log") as kernel:
        assert set(os.listdir(point)) == set(entries)
        for name in entries:
            expected = run(cli, "read", archive, "--path", name).stdout
            assert (point / name).read_bytes() == expected
    return {"files_verified": len(entries), "dictionary_chunks": 2,
            "archive_sha256": digest(archive), "mount": kernel}


def flip_stored_byte(archive):
    with archive.open("r+b", buffering=0) as path:
        path.seek(ARCHIVE_DATA_OFFSET)
        original = path.read(1)
        assert len(original) == 1
        path.seek(ARCHIVE_DATA_OFFSET)
        path.write(bytes([original[0] ^ 1]))
        os.fsync(path.fileno())


def damage_checks(cli, probe, archive, work, original):
    damaged = shutil.copyfile(archive, work / "damaged.aiarc")
    flip_stored_byte(damaged)
    verified(cli, damaged, "structure")
    run(cli, "verify", damaged, "--full", success=False)
    with mounted(probe, damaged, work / "damaged-view", work / "damaged.log") as damaged_mount:
        assert PAYLOAD in os.listdir(work / "damaged-view")
        with (work / "damaged-view" / PAYLOAD).open("rb", buffering=0) as file:
            assert os.pread(file.fileno(), 1, len(original) - 1) == original[-1:]
            damaged_error = rejected(lambda: os.pread(file.fileno(), 1, 0), {errno.EIO})

    changed = shutil.copyfile(archive, work / "changed.aiarc")
    before = digest(changed)
    with mounted(probe, changed, work / "changed-view", work / "changed.log") as changed_mount:
        with (work / "changed-view" / PAYLOAD).open("rb", buffering=0) as file:
            assert os.pread(file.fileno(), 1, 0) == original[:1]
            flip_stored_byte(changed)
            changed_error = rejected(lambda: os.pread(file.fileno(), 1, 0), {errno.EIO, errno.ESTALE})
    assert digest(changed) != before
    return {"existing_data_damage": {"errno": damaged_error, "disjoint_read_matched": True,
                                    "mount": damaged_mount},
            "archive_changed_after_cached_read": {"errno": changed_error, "mount": changed_mount}}


def evaluate(cli, probe, work):
    source = work / "source"
    expected = populate(source)
    paged_names = populate_paged_directory(source)
    expected[PAGED_DIRECTORY] = None
    fix_metadata(source)
    archive = work / "archive.aiarc"
    run(cli, "pack", source, "--output", archive)
    verified(cli, archive, "full")
    inspected = json.loads(run(cli, "inspect", archive, "--json").stdout)
    assert inspected["raw_chunks"] > 0 and inspected["zstd_chunks"] > 0, inspected
    checksum = digest(archive)
    refused = startup_rejections(probe, archive, work)
    point = work / "mount view"
    with mounted(probe, archive, point, work / "mount.log") as kernel:
        ranges = verify_ranges(cli, archive, point, expected[PAYLOAD])
        errors = verify_read_only(point)
        entries = verify_tree(cli, archive, point, expected, paged_names)
    damaged = damage_checks(cli, probe, archive, work, expected[PAYLOAD])
    existing_mount = verify_existing_mount(cli, probe, work)
    dictionary = verify_dictionary(cli, probe, work)
    verified(cli, archive, "full")
    assert digest(archive) == checksum
    assert all((source / name).is_dir() if data is None else (source / name).read_bytes() == data
               for name, data in expected.items())
    assert {path.name for path in (source / PAGED_DIRECTORY).iterdir()} == set(paged_names)
    return {"schema_version": 1, "platform": platform.platform(), "uid": os.geteuid(),
            "cli_sha256": digest(cli), "mount_sha256": digest(probe), "archive_sha256": checksum,
            "archive_bytes": inspected["archive_size"], "raw_chunks": inspected["raw_chunks"],
            "zstd_chunks": inspected["zstd_chunks"], "entries_verified": entries,
            "files_verified": sum(data is not None for data in expected.values()),
            "file_paths": sorted(name for name, data in expected.items() if data is not None),
            "paged_directory_entries": len(paged_names), "startup_rejections": refused,
            "read_ranges": ranges, "read_only_errors": errors, "kernel_mount": kernel,
            "integrity_failures": damaged, "existing_mount_rejection": existing_mount,
            "dictionary_archive": dictionary, "source_archive_unchanged": True}


def main():
    if not __debug__:
        raise RuntimeError("FUSE validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("mount", type=Path)
    parser.add_argument("--work-dir", type=Path, help="existing parent of the private temporary directory")
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("this harness requires Linux and /dev/fuse")
    cli, probe = (path.resolve(strict=True) for path in (args.cli, args.mount))
    with tempfile.TemporaryDirectory(prefix="aiarc-mount-", dir=args.work_dir) as temporary:
        record = evaluate(cli, probe, Path(temporary).resolve())
    output = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as file:
            file.write(output)
    print(output, end="")


if __name__ == "__main__":
    main()
