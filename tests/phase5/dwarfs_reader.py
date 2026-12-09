"""Verify DwarFS Reader interoperability with synthetic originals and the upstream tools."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import time

from dwarfs_corpus import LARGE_FILE, MTIME, populate
from image_search import digest


BLOCK_BYTES = 1 << 16
MAX_RANGE_BYTES = 16 << 20
MAX_IMAGE_BYTES = 256 << 20


def invoke(binary, *arguments, success=True):
    environment = os.environ.copy()
    # A protected macOS launcher may remove DYLD_* from the Python process.
    if local_libraries := environment.get("DWARFS_TEST_LIBRARY_PATH"):
        environment["DYLD_LIBRARY_PATH"] = local_libraries
    result = subprocess.run(
        [binary, *map(str, arguments)], env=environment, capture_output=True, timeout=30,
    )
    if success:
        assert result.returncode == 0, (binary.name, arguments, result.stderr)
    else:
        assert result.returncode > 0 and not result.stdout, (binary.name, arguments, result)
    return result


def pack(mkdwarfs, source, archive, raw=False):
    arguments = [
        "-i", source, "-o", archive, "-l", "0" if raw else "3",
        "--block-size-bits", "16", "--num-workers", "1", "--num-scanner-workers", "1",
        "--num-segmenter-workers", "1", "--no-history", "--no-create-timestamp",
        "--set-owner", "0", "--set-group", "0", "--set-time", MTIME, "--with-specials",
        "--log-level", "error",
    ]
    if raw:
        arguments.extend(("--compression", "null"))
    invoke(mkdwarfs, *arguments)


def validate_listing(probe, archive, manifest):
    response = json.loads(invoke(probe, "list", archive).stdout)
    assert response["schema_version"] == 1 and response["format"] == "dwarfs", response
    rows = response["entries"]
    assert [row["path"] for row in rows] == [entry["path"] for entry in manifest["entries"]]
    kinds = {"file": "file", "directory": "directory", "symlink": "unsupported",
             "fifo": "unsupported", "hardlink": "file"}
    for row, entry in zip(rows, manifest["entries"], strict=True):
        assert row["kind"] == kinds[entry["type"]], (row, entry)
        assert type(row["inode"]) is int and row["inode"] >= 0, row
        assert type(row["size"]) is int and row["size"] >= 0, row
        if row["kind"] == "file":
            assert row["size"] == entry["size"], (row, entry)
    return {row["path"]: row for row in rows}


def verify_archive(probe, archive):
    response = json.loads(invoke(probe, "verify", archive).stdout)
    assert response["schema_version"] == 1 and response["format"] == "dwarfs", response
    assert response["verified"] == "full", response


def official_hashes(checker, archive):
    result = invoke(checker, "-i", archive, "--checksum", "sha256", "-n", "1", "--log-level", "error")
    lines = result.stdout.decode("utf-8").splitlines()
    hashes = {path: value for value, path in (line.split("  ", 1) for line in lines)}
    assert len(hashes) == len(lines)
    return hashes


def compare_payloads(probe, checker, archive, source, manifest):
    files = [row for row in manifest["entries"] if row["type"] == "file"]
    assert official_hashes(checker, archive) == {row["path"]: row["sha256"] for row in files}
    for row in files:
        original = (source / row["path"]).read_bytes()
        payload = invoke(probe, "read", archive, row["path"], 0, row["size"]).stdout
        assert payload == original and sha256(original).hexdigest() == row["sha256"], row["path"]
    return len(files)


def compare_ranges(probe, archive, original):
    cases = [(0, 29), (BLOCK_BYTES - 19, 57), (BLOCK_BYTES * 5 + 73, 17_001),
             (len(original) - 25, 25), (len(original), 0)]
    measurements = []
    for offset, length in cases:
        start = time.perf_counter_ns()
        result = invoke(probe, "read", archive, LARGE_FILE, offset, length).stdout
        elapsed_ms = (time.perf_counter_ns() - start) / 1e6
        assert result == original[offset:offset + length] and len(result) == length, (offset, length)
        measurements.append({"offset": offset, "length": length, "bytes": len(result),
                             "wall_ms_including_spawn": elapsed_ms})
    return measurements


def check_special_entries(probe, mkdwarfs, work):
    cases = {}
    for special in ("symlink", "fifo", "hardlink"):
        fixture = work / f"fixture-{special}"
        manifest = populate(fixture, special)
        archive = work / f"special-{special}.dwarfs"
        pack(mkdwarfs, fixture / "source", archive)
        checksum = digest(archive)
        rows = validate_listing(probe, archive, manifest)
        verify_archive(probe, archive)
        name = f"special-{special}"
        alias = rows[name]
        if special == "hardlink":
            assert alias["inode"] == rows[LARGE_FILE]["inode"], alias
            payload = invoke(probe, "read", archive, name, BLOCK_BYTES - 8, 32).stdout
            original = (fixture / "source" / LARGE_FILE).read_bytes()
            assert payload == original[BLOCK_BYTES - 8:BLOCK_BYTES + 24]
            cases[special] = {"same_inode": True, "verified_range_bytes": len(payload)}
        else:
            cases[special] = {"kind": alias["kind"], "read_exit": invoke(
                probe, "read", archive, name, 0, 0, success=False,
            ).returncode}
        assert digest(archive) == checksum
    return cases


def check_corruption(probe, mkdwarfs, checker, source, original, work):
    archive = work / "uncompressed.dwarfs"
    pack(mkdwarfs, source, archive, raw=True)
    verify_archive(probe, archive)
    payload = bytearray(archive.read_bytes())
    stored = payload.find(original[:64])
    assert stored >= 0 and payload.find(original[:64], stored + 1) == -1
    payload[stored + 13] ^= 1
    damaged = work / "damaged-data.dwarfs"
    damaged.write_bytes(payload)
    assert invoke(probe, "read", damaged, LARGE_FILE, len(original) - 16, 16).stdout == original[-16:]
    read_exit = invoke(probe, "read", damaged, LARGE_FILE, 0, 32, success=False).returncode
    verify_exit = invoke(probe, "verify", damaged, success=False).returncode
    upstream_exit = invoke(checker, "-i", damaged, "--check-integrity", "-n", "1", "-q",
                           success=False).returncode
    return {"damaged_stored_offset": stored + 13, "disjoint_read_matched": True,
            "read_exit": read_exit, "verify_exit": verify_exit, "upstream_verify_exit": upstream_exit}


def check_rejections(probe, archive, original, work):
    broken = work / "truncated.dwarfs"
    broken.write_bytes(archive.read_bytes()[:8])
    wrong = work / "not-an-image.dwarfs"
    wrong.write_bytes(b"an ordinary file with no DwarFS format\n")
    symbolic_image = work / "symbolic.dwarfs"
    symbolic_image.symlink_to(archive)
    pipe = work / "image-pipe"
    os.mkfifo(pipe)
    oversized = work / "oversized.dwarfs"
    with oversized.open("xb") as output:
        output.truncate(MAX_IMAGE_BYTES + 1)
    rejects = {
        "empty_or_truncated_image": ("list", broken),
        "wrong_magic": ("list", wrong),
        "symbolic_image": ("list", symbolic_image),
        "pipe_image": ("list", pipe),
        "directory_image": ("list", work),
        "image_capacity": ("list", oversized),
        "missing": ("read", archive, "missing.txt", 0, 0),
        "directory": ("read", archive, "空のフォルダー", 0, 0),
        "absolute_path": ("read", archive, f"/{LARGE_FILE}", 0, 1),
        "parent_path": ("read", archive, f"資料/../{LARGE_FILE}", 0, 1),
        "negative_offset": ("read", archive, LARGE_FILE, -1, 1),
        "negative_length": ("read", archive, LARGE_FILE, 0, -1),
        "offset_arithmetic_overflow": ("read", archive, LARGE_FILE, (1 << 64) - 1, 2),
        "range_past_eof": ("read", archive, LARGE_FILE, len(original) - 1, 2),
    }
    return {name: invoke(probe, *arguments, success=False).returncode
            for name, arguments in rejects.items()}


def check_range_limit(probe, mkdwarfs, work):
    source = work / "range-limit-source"
    source.mkdir()
    original = b"0123456789abcdef" * (MAX_RANGE_BYTES // 16)
    (source / "limit.bin").write_bytes(original + b"z")
    archive = work / "range-limit.dwarfs"
    pack(mkdwarfs, source, archive)
    assert invoke(probe, "read", archive, "limit.bin", 0, MAX_RANGE_BYTES).stdout == original
    assert invoke(probe, "read", archive, "limit.bin", MAX_RANGE_BYTES, 1).stdout == b"z"
    rejected = invoke(probe, "read", archive, "limit.bin", 0, MAX_RANGE_BYTES + 1, success=False)
    return {"source_bytes": MAX_RANGE_BYTES + 1, "maximum_allowed_bytes": MAX_RANGE_BYTES,
            "over_limit_in_bounds_exit": rejected.returncode}


def evaluate(probe, mkdwarfs, checker, work):
    fixture = work / "fixture"
    source = fixture / "source"
    manifest = populate(fixture)
    archive = work / "corpus.dwarfs"
    pack(mkdwarfs, source, archive)
    checksum = digest(archive)
    verify_archive(probe, archive)
    rows = validate_listing(probe, archive, manifest)
    verified_files = compare_payloads(probe, checker, archive, source, manifest)
    original = (source / LARGE_FILE).read_bytes()
    ranges = compare_ranges(probe, archive, original)
    rejected = check_rejections(probe, archive, original, work)
    range_limit = check_range_limit(probe, mkdwarfs, work)
    corruption = check_corruption(probe, mkdwarfs, checker, source, original, work)
    special_checks = check_special_entries(probe, mkdwarfs, work)
    assert digest(archive) == checksum
    assert all(digest(source / row["path"]) == row["sha256"] for row in manifest["entries"]
               if row["type"] == "file")
    version = next(line for line in invoke(mkdwarfs, "--help").stdout.decode().splitlines()
                   if line.startswith("mkdwarfs ("))
    return {"schema_version": 1, "platform": platform.platform(), "upstream_version": version,
            "probe_sha256": digest(probe), "upstream_binary_sha256": {
                "mkdwarfs": digest(mkdwarfs), "dwarfsck": digest(checker),
            }, "archive_sha256": checksum, "archive_bytes": archive.stat().st_size,
            "source_manifest_sha256": digest(fixture / "manifest.json"), "source_manifest": manifest,
            "entries_verified": len(rows), "files_verified": verified_files, "block_bytes": BLOCK_BYTES,
            "ranges": ranges, "rejections": rejected, "range_limit": range_limit,
            "data_corruption": corruption,
            "special_entries": special_checks, "source_and_archive_unchanged": True}


def main():
    if not __debug__:
        raise RuntimeError("DwarFS validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", type=Path)
    parser.add_argument("bin_dir", type=Path, help="directory with upstream mkdwarfs and dwarfsck")
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    probe, mkdwarfs, checker = (path.resolve(strict=True) for path in
                              (args.probe, args.bin_dir / "mkdwarfs", args.bin_dir / "dwarfsck"))
    with tempfile.TemporaryDirectory(prefix="aiarc-dwarfs-reader-") as temporary:
        receipt = evaluate(probe, mkdwarfs, checker, Path(temporary).resolve())
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as stream:
            stream.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
