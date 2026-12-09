"""Measure stock Basic and Info-ZIP on the same synthetic input trees."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import zipfile

from blake3 import blake3

from experiments.corpus import manifest


def digest(stream):
    hasher = blake3()
    for block in iter(lambda: stream.read(1 << 20), b""):
        hasher.update(block)
    return hasher.hexdigest()


def digest_file(path):
    with path.open("rb") as stream:
        return digest(stream)


def run(args, cwd):
    env = dict(os.environ, TZ="UTC", COPYFILE_DISABLE="1")
    for name in ("ZIPOPT", "UNZIP", "UNZIPOPT"):
        env.pop(name, None)
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True)
    if result.returncode:
        message = (result.stderr or result.stdout).decode(errors="replace").strip()
        raise RuntimeError(f"{args[0]} exited with {result.returncode}: {message}")
    return result.stdout


def zip_payload(archive, expected):
    matched = {}
    codecs = Counter()
    with zipfile.ZipFile(archive) as bundle:
        total = 0
        for entry in bundle.infolist():
            raw_name = entry.orig_filename
            directory = entry.is_dir()
            name = raw_name[:-1] if directory else raw_name
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (
                any(part in {"", ".", ".."} for part in name.split("/"))
                or "\\" in name
                or raw_name != entry.filename
                or mode not in {0, stat.S_IFDIR if directory else stat.S_IFREG}
                or name in matched
                or name not in expected
                or directory != (expected[name] is None)
            ):
                raise ValueError(f"unexpected ZIP entry {raw_name!r}")
            if directory:
                if entry.file_size or entry.compress_size:
                    raise ValueError(f"unexpected directory payload {raw_name!r}")
                matched[name] = None
                continue
            if entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise ValueError(f"unexpected ZIP compression method {entry.compress_type}")
            with bundle.open(entry) as stream:
                matched[name] = [entry.file_size, digest(stream)]
            codecs[entry.compress_type] += 1
            total += entry.compress_size
    if matched != expected:
        raise ValueError("ZIP content or inventory mismatch")
    return total, {
        "stored": codecs[zipfile.ZIP_STORED],
        "deflate": codecs[zipfile.ZIP_DEFLATED],
    }


def compare(aiarc, source, output):
    output.mkdir()
    expected = manifest(source)
    files = {name: identity for name, identity in expected.items() if identity is not None}
    logical_bytes = sum(size for size, _ in files.values())
    file_manifest = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()

    basic = output / "basic.aiarc"
    basic_tree = output / "basic-restored"
    run([aiarc, "pack", source, "--output", basic, "--compression", "balanced"], output)
    inspect = json.loads(run([aiarc, "inspect", basic, "--json"], output))
    verified = json.loads(run([aiarc, "verify", basic, "--full", "--json"], output))
    run([aiarc, "extract", basic, "--output", basic_tree], output)
    basic_size = basic.stat().st_size
    if (
        inspect["archive_size"] != basic_size
        or inspect["logical_size"] != logical_bytes
        or inspect["entry_count"] != len(expected)
        or verified["verified"] != "full"
        or manifest(basic_tree) != expected
    ):
        raise ValueError("Basic size, verification or restored content mismatch")

    archive = output / "info.zip"
    zip_tree = output / "zip-restored"
    run(["zip", "-q", "-X", "-r", "-6", archive, "."], source)
    payload_bytes, codecs = zip_payload(archive, expected)
    run(["unzip", "-tq", archive], output)
    zip_tree.mkdir()
    run(["unzip", "-qq", archive, "-d", zip_tree], output)
    if manifest(zip_tree) != expected or manifest(source) != expected:
        raise ValueError("ZIP restored content or source inventory mismatch")

    zip_size = archive.stat().st_size
    return {
        "files": len(files),
        "directories": len(expected) - len(files),
        "logical_bytes": logical_bytes,
        "manifest_blake3": blake3(file_manifest).hexdigest(),
        "basic": {
            "archive_bytes": basic_size,
            "archive_blake3": digest_file(basic),
            "payload_bytes": inspect["data_size"],
            "metadata_bytes": inspect["metadata_size"],
            "framing_bytes": basic_size - inspect["data_size"] - inspect["metadata_size"],
            "inspection": inspect,
            "verified": verified["verified"],
            "roundtrip": "all paths, sizes and BLAKE3 digests match",
        },
        "zip": {
            "archive_bytes": zip_size,
            "archive_blake3": digest_file(archive),
            "payload_bytes": payload_bytes,
            "metadata_and_framing_bytes": zip_size - payload_bytes,
            "file_codecs": codecs,
            "verified": "zipfile content and unzip -tq",
            "roundtrip": "all paths, sizes and BLAKE3 digests match",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aiarc", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True, help="new results directory")
    parser.add_argument(
        "--dataset", nargs=2, action="append", metavar=("NAME", "DIR"), required=True
    )
    args = parser.parse_args()
    output = args.work.resolve()
    aiarc = args.aiarc.resolve(strict=True)
    sources = {}
    for name, path in args.dataset:
        if not name.replace("-", "").replace("_", "").isalnum() or name in sources:
            parser.error(f"invalid or duplicated dataset name {name!r}")
        source = Path(path).resolve(strict=True)
        if not source.is_dir() or source == output or source in output.parents:
            parser.error("datasets must be directories and contain no results directory")
        sources[name] = source

    output.mkdir(parents=True)
    receipt = {
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
        "commands": {"basic": "aiarc pack --compression balanced", "zip": "zip -q -X -r -6"},
        "tools": {
            "aiarc": run([aiarc, "--version"], output).decode().strip(),
            "zip": run(["zip", "-v"], output).decode().splitlines()[1],
            "unzip": run(["unzip", "-v"], output).decode().splitlines()[0],
        },
        "datasets": {name: compare(aiarc, source, output / name) for name, source in sources.items()},
    }
    (output / "baseline.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
