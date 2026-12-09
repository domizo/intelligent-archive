"""Exercise both directions of the Phase 5 ZIP exchange against Core and ZIP tools."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import warnings
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / "experiments/zip_exchange.py"
TIMESTAMP = (2000, 1, 1, 0, 0, 0)
STORED = b"stored-original\x00\xff\x01\x02\x03"
FILES = {
    "raw.bin": STORED,
    "empty.txt": b"",
    "資料/設計 メモ/原本.txt": "ZIPの相互運用\n".encode() * 128,
    "資料/readme.txt": b"shared parent a\n",
    "資料/notes.txt": b"shared parent b\n",
}
DIRECTORIES = {"資料", "資料/設計 メモ", "空のフォルダー"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def invoke(*arguments):
    result = subprocess.run(arguments, capture_output=True, timeout=45)
    assert result.returncode == 0, (arguments, result.stderr)
    return result.stdout


def command(aiarc, adapter, operation, source, output, options=()):
    return [sys.executable, "-B", adapter, "--aiarc", aiarc, operation, *options, source, output]


def receipt(raw, operation, files, directories):
    response = json.loads(raw)
    expected = {
        "schema_version": 1,
        "operation": operation,
        "entries": len(files) + len(directories),
        "files": len(files),
        "original_bytes": sum(map(len, files.values())),
    }
    assert {key: response[key] for key in expected} == expected, response
    return response


def convert(aiarc, adapter, operation, source, output, files=FILES, directories=DIRECTORIES, options=()):
    start = time.perf_counter_ns()
    result = invoke(*command(aiarc, adapter, operation, source, output, options))
    elapsed_ms = (time.perf_counter_ns() - start) / 1e6
    return receipt(result, operation, files, directories), elapsed_ms


def zip_entry(name, mode=None):
    info = zipfile.ZipInfo(name, TIMESTAMP)
    info.create_system = 3
    if mode is None:
        mode = stat.S_IFDIR | 0o755 if name.endswith("/") else stat.S_IFREG | 0o644
    info.external_attr = (mode << 16) | (0x10 if name.endswith("/") else 0)
    return info


def create_zip(path, entries):
    with zipfile.ZipFile(path, "x") as archive:
        for name, data, mode, method in entries:
            archive.writestr(zip_entry(name, mode), data, compress_type=method)


def source_zip(path):
    # The two populated directories are implicit in this ZIP.
    entries = [(name, data, None, zipfile.ZIP_STORED if name == "raw.bin" else zipfile.ZIP_DEFLATED)
               for name, data in sorted(FILES.items())]
    entries.append(("空のフォルダー/", b"", None, zipfile.ZIP_STORED))
    create_zip(path, entries)


def verify_aiarc(aiarc, path, files, directories):
    check = json.loads(invoke(aiarc, "verify", path, "--full", "--json"))
    assert check["verified"] == "full", check
    listing = json.loads(invoke(aiarc, "list", path, "--json"))
    rows = listing["entries"]
    assert listing["next_cursor"] is None
    assert {row["path"] for row in rows} == files.keys() | directories
    assert len(rows) == len(files) + len(directories)
    for row in rows:
        name = row["path"]
        if name in files:
            assert row["kind"] == "file" and row["size"] == len(files[name]), row
            assert invoke(aiarc, "read", path, "--path", name) == files[name], name
        else:
            assert row["kind"] == "directory", row


def verify_zip(path, files, directories):
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        infos = archive.infolist()
        observed_files = {item.filename: archive.read(item) for item in infos if not item.is_dir()}
        explicit_dirs = {item.filename[:-1] for item in infos if item.is_dir()}
        assert len(infos) == len(observed_files) + len(explicit_dirs), infos
        assert all(archive.read(item) == b"" for item in infos if item.is_dir())
        file_parents = {name.rsplit("/", 1)[0] for name in files if "/" in name}
        known_dirs = explicit_dirs | file_parents
        all_dirs = known_dirs | {str(parent) for name in known_dirs
                                 for parent in Path(name).parents if str(parent) != "."}
        assert observed_files == files and all_dirs == directories
        assert "空のフォルダー" in explicit_dirs
        methods = sorted({item.compress_type for item in infos if not item.is_dir()})
    unzip = shutil.which("unzip")
    if unzip is not None:
        invoke(unzip, "-tqq", path)
    return {"methods": methods, "unzip_checked": unzip is not None}


def assert_rejected(result):
    assert result.returncode > 0 and not result.stdout and result.stderr.strip(), result
    return result.returncode


def reject_new(aiarc, adapter, operation, source, output):
    before = set(output.parent.iterdir())
    result = subprocess.run(command(aiarc, adapter, operation, source, output),
                            capture_output=True, timeout=45)
    assert set(output.parent.iterdir()) == before and not output.exists() and not output.is_symlink()
    return assert_rejected(result)


def corrupt_zip(path, source, variant):
    data = bytearray(source.read_bytes())
    if variant == "crc":
        offset = data.index(STORED)
        assert data.count(STORED) == 1
        data[offset] ^= 1
    elif variant == "truncated":
        del data[-17:]
    else:
        local = data.index(b"PK\x03\x04")
        central = data.index(b"PK\x01\x02")
        if variant == "encrypted":
            for offset in (local + 6, central + 8):
                flags, = struct.unpack_from("<H", data, offset)
                struct.pack_into("<H", data, offset, flags | 1)
        elif variant == "local_name_mismatch":
            data[local + 30] ^= 1
        else:
            assert variant == "nul_filename"
            data[local + 31] = data[central + 47] = 0
    path.write_bytes(data)


def understated_deflate(path):
    prefix = b"short actual prefix"
    body = prefix + b"extra bytes after the declared original size" * 32
    create_zip(path, [("size.txt", body, None, zipfile.ZIP_DEFLATED)])
    data = bytearray(path.read_bytes())
    local = data.index(b"PK\x03\x04")
    central = data.index(b"PK\x01\x02")
    crc = zlib.crc32(prefix)
    for crc_offset, size_offset in ((local + 14, local + 22), (central + 16, central + 24)):
        struct.pack_into("<I", data, crc_offset, crc)
        struct.pack_into("<I", data, size_offset, len(prefix))
    path.write_bytes(data)


def oversized_deflate(path):
    chunk = bytes(1 << 20)
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        info = zip_entry("oversized.bin")
        info.compress_type = zipfile.ZIP_DEFLATED
        with archive.open(info, "w") as stream:
            for _ in range(128):
                stream.write(chunk)
            stream.write(b"!")
    with zipfile.ZipFile(path) as archive:
        assert archive.getinfo("oversized.bin").file_size == (128 << 20) + 1
    assert path.stat().st_size < 1 << 20


def invalid_zip_cases(aiarc, adapter, source, work):
    by_entries = {
        "parent_path": [("../escape.txt", b"escape", None)],
        "absolute_path": [(str(work / "absolute.txt"), b"escape", None)],
        "backslash": [("a\\b.txt", b"ambiguous separator", None)],
        "windows_drive": [("C:/root.txt", b"ambiguity", None)],
        "duplicate": [("a.txt", b"one", None), ("a.txt", b"two", None)],
        "case_collision": [("a.txt", b"one", None), ("A.txt", b"two", None)],
        "unicode_collision": [("é.txt", b"one", None), ("e\u0301.txt", b"two", None)],
        "parent_file": [("a", b"parent must be directory", None), ("a/b.txt", b"child", None)],
        "directory_payload": [("folder/", b"a directory with contents", None)],
        "symlink": [("link", b"../outside.txt", stat.S_IFLNK | 0o777)],
        "fifo": [("fifo", b"", stat.S_IFIFO | 0o644)],
    }
    results = {}
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
        for label, entries in by_entries.items():
            fixture = work / f"{label}.zip"
            create_zip(fixture, [(*entry, zipfile.ZIP_STORED) for entry in entries])
            results[label] = reject_new(aiarc, adapter, "import", fixture, work / "refused.aiarc")
    fixture = work / "unsupported_method.zip"
    create_zip(fixture, [("data.txt", b"Bzip2", None, zipfile.ZIP_BZIP2)])
    results["unsupported_method"] = reject_new(aiarc, adapter, "import", fixture, work / "refused.aiarc")
    for label in ("crc", "truncated", "encrypted", "local_name_mismatch", "nul_filename"):
        fixture = work / f"{label}.zip"
        corrupt_zip(fixture, source, label)
        results[label] = reject_new(aiarc, adapter, "import", fixture, work / "refused.aiarc")
    for label, generate in (("logical_size_cap", oversized_deflate),
                            ("understated_deflate", understated_deflate)):
        fixture = work / f"{label}.zip"
        generate(fixture)
        results[label] = reject_new(aiarc, adapter, "import", fixture, work / "refused.aiarc")
    assert not (work / "escape.txt").exists() and not (work / "absolute.txt").exists()
    return results


def independent_zip_producer(aiarc, adapter, work):
    bsdtar = shutil.which("bsdtar")
    zip_binary = shutil.which("zip")
    if bsdtar is None and zip_binary is None:
        return {"tested": False}
    source = work / "tool-source"
    source.mkdir()
    files = {"tool.txt": b"an independent ZIP producer\n" * 64}
    dirs = {"empty"}
    (source / "tool.txt").write_bytes(files["tool.txt"])
    (source / "empty").mkdir()
    output = work / "tool.zip"
    if bsdtar is not None:
        invoke(bsdtar, "--format", "zip", "-cf", output, "-C", source, "tool.txt", "empty")
        producer = "bsdtar"
    else:
        completed = subprocess.run([zip_binary, "-q", output, "tool.txt", "empty/"], cwd=source,
                                   capture_output=True, timeout=45)
        assert completed.returncode == 0, completed.stderr
        producer = "zip"
    converted = work / "tool.aiarc"
    convert(aiarc, adapter, "import", output, converted, files, dirs)
    verify_aiarc(aiarc, converted, files, dirs)
    return {"tested": True, "producer": producer, "zip_sha256": digest(output)}


class Unseekable:
    def __init__(self, stream):
        self.stream = stream

    def write(self, data):
        return self.stream.write(data)

    def flush(self):
        self.stream.flush()


def descriptor_cases(aiarc, adapter, work):
    files = {"stream.txt": b"written on a non-seekable stream\n" * 128}
    signed = work / "descriptor-signed.zip"
    with signed.open("xb") as stream, zipfile.ZipFile(Unseekable(stream), "w") as archive:
        archive.writestr(zip_entry("stream.txt"), files["stream.txt"], compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(signed) as archive:
        assert archive.getinfo("stream.txt").flag_bits & 8
    data = bytearray(signed.read_bytes())
    marker = data.index(b"PK\x07\x08")
    end = data.rindex(b"PK\x05\x06")
    central, = struct.unpack_from("<I", data, end + 16)
    assert marker + 16 == central
    struct.pack_into("<I", data, end + 16, central - 4)
    del data[marker:marker + 4]
    unsigned = work / "descriptor-unsigned.zip"
    unsigned.write_bytes(data)
    for label, source in (("signed", signed), ("unsigned", unsigned)):
        output = work / f"descriptor-{label}.aiarc"
        convert(aiarc, adapter, "import", source, output, files, set())
        verify_aiarc(aiarc, output, files, set())
    return {"signed": True, "unsigned": True}


def legacy_filenames(aiarc, adapter, work):
    result = {}
    for encoding, name in (("cp437", "é.txt"), ("cp932", "表.txt"), ("utf-8", "波.txt")):
        encoded = name.encode(encoding)
        placeholders = "a" * (len(encoded) - 4) + ".txt"
        source = work / f"unflagged-{encoding}.zip"
        payload = b"unflagged name fixture"
        create_zip(source, [(placeholders, payload, None, zipfile.ZIP_STORED)])
        data = bytearray(source.read_bytes())
        local = data.index(b"PK\x03\x04") + 30
        central = data.index(b"PK\x01\x02") + 46
        for start in (local, central):
            data[start:start + len(encoded)] = encoded
        source.write_bytes(data)
        output = work / f"unflagged-{encoding}.aiarc"
        rejected = reject_new(aiarc, adapter, "import", source, output)
        convert(aiarc, adapter, "import", source, output, {name: payload}, set(),
                options=("--metadata-encoding", encoding))
        verify_aiarc(aiarc, output, {name: payload}, set())
        result[encoding] = {"name": name, "default_exit": rejected}
    return result


def collisions(aiarc, adapter, operation, source, suffix, work):
    existing = work / f"existing-destination{suffix}"
    marker = b"old destination\x00\xff"
    existing.write_bytes(marker)
    link = work / f"dangling-destination{suffix}"
    link.symlink_to("absent-target")
    before = set(work.iterdir())
    denied = {}
    for name, path in (("existing", existing), ("dangling_symlink", link)):
        denied[name] = assert_rejected(subprocess.run(
            command(aiarc, adapter, operation, source, path), capture_output=True, timeout=45,
        ))
    assert existing.read_bytes() == marker and link.is_symlink() and not link.exists()
    assert set(work.iterdir()) == before
    raced = work / f"race-destination{suffix}"
    arguments = command(aiarc, adapter, operation, source, raced)
    with ThreadPoolExecutor(max_workers=2) as threads:
        attempts = [threads.submit(subprocess.run, arguments, capture_output=True, timeout=45)
                    for _ in range(2)]
        results = sorted((job.result() for job in attempts), key=lambda item: item.returncode)
    assert results[0].returncode == 0, results
    receipt(results[0].stdout, operation, FILES, DIRECTORIES)
    assert_rejected(results[1])
    assert set(work.iterdir()) == before | {raced}
    if operation == "import":
        verify_aiarc(aiarc, raced, FILES, DIRECTORIES)
    else:
        verify_zip(raced, FILES, DIRECTORIES)
    return {**denied, "concurrent_exits": [item.returncode for item in results],
            "winner_sha256": digest(raced)}


def evaluate(aiarc, adapter, work):
    original = work / "source.zip"
    basic = work / "imported.aiarc"
    restored = work / "restored.zip"
    roundtrip = work / "roundtrip.aiarc"
    source_zip(original)
    original_sha = digest(original)
    source_readers = verify_zip(original, FILES, DIRECTORIES)
    imported, import_ms = convert(aiarc, adapter, "import", original, basic)
    basic_sha = digest(basic)
    verify_aiarc(aiarc, basic, FILES, DIRECTORIES)
    exported, export_ms = convert(aiarc, adapter, "export", basic, restored)
    restored_sha = digest(restored)
    export_readers = verify_zip(restored, FILES, DIRECTORIES)
    again, reimport_ms = convert(aiarc, adapter, "import", restored, roundtrip)
    verify_aiarc(aiarc, roundtrip, FILES, DIRECTORIES)

    invalid = invalid_zip_cases(aiarc, adapter, original, work)
    raw = bytearray(basic.read_bytes())
    raw[64] ^= 1  # First DATA byte following the Basic header.
    damaged = work / "damaged.aiarc"
    damaged.write_bytes(raw)
    export_rejection = reject_new(aiarc, adapter, "export", damaged, work / "refused.zip")
    output_guards = {
        "import": collisions(aiarc, adapter, "import", original, ".aiarc", work),
        "export": collisions(aiarc, adapter, "export", basic, ".zip", work),
    }
    assert digest(original) == original_sha and digest(basic) == basic_sha and digest(restored) == restored_sha
    return {
        "schema_version": 1,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "aiarc_sha256": digest(aiarc),
        "adapter_sha256": digest(adapter),
        "sha256": {"zip_source": original_sha, "basic_import": basic_sha, "zip_export": restored_sha,
                   "basic_roundtrip": digest(roundtrip)},
        "archive_bytes": {"zip_source": original.stat().st_size, "basic_import": basic.stat().st_size,
                          "zip_export": restored.stat().st_size},
        "original_sha256": {name: sha256(data).hexdigest() for name, data in FILES.items()},
        "verified_directories": sorted(DIRECTORIES),
        "external_zip_readers": {"source": source_readers, "export": export_readers},
        "conversion": {"import": imported, "export": exported, "reimport": again},
        "wall_ms": {"import": import_ms, "export": export_ms, "reimport": reimport_ms},
        "rejected_zip": invalid,
        "external_zip_producer": independent_zip_producer(aiarc, adapter, work),
        "data_descriptors": descriptor_cases(aiarc, adapter, work),
        "legacy_filenames": legacy_filenames(aiarc, adapter, work),
        "damaged_aiarc_export_exit": export_rejection,
        "output_guards": output_guards,
        "inputs_unchanged": True,
    }


def main():
    if not __debug__:
        raise RuntimeError("ZIP validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("aiarc", type=Path)
    parser.add_argument("--adapter", type=Path, default=ADAPTER)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="aiarc-zip-test-") as temporary:
        result = evaluate(args.aiarc.resolve(strict=True), args.adapter.resolve(strict=True),
                          Path(temporary).resolve())
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as stream:
            stream.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
