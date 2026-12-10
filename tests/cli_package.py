"""Check a published CLI package against SHA256SUMS and run it on the requested platform."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {"windows-x86_64": ("Windows", ".zip", "aiarc.exe"),
             "linux-x86_64": ("Linux", ".tar.gz", "aiarc")}
TAG = r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9]+(?:[.-][a-z0-9]+)*)?"
MIB = 1024 * 1024
NOTICE_DIR = "third-party-licenses/"
NOTICES = {NOTICE_DIR + name for name in ("inventory.json", "THIRD-PARTY-NOTICES.txt", "RUST-STANDARD-LIBRARY.html")}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def bounded_read(stream, limit):
    data = stream.read(limit + 1)
    check(len(data) <= limit, "input exceeds its size limit")
    return data


def checked_package(directory, name):
    with (directory / "SHA256SUMS").open("rb") as stream:
        manifest = bounded_read(stream, 64 * 1024).decode("ascii")
    hashes = {}
    for line in manifest.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *]([A-Za-z0-9][A-Za-z0-9._+-]*)", line)
        check(match, "malformed SHA256SUMS line")
        digest, asset = match.groups()
        key = asset.casefold()
        check(key not in hashes, "duplicate asset in SHA256SUMS")
        hashes[key] = (asset, digest.lower())
    check(name.casefold() in hashes and hashes[name.casefold()][0] == name, f"missing checksum for {name}")
    expected = hashes[name.casefold()][1]
    with (directory / name).open("rb") as stream:
        data = bounded_read(stream, 64 * MIB)
    check(hashlib.sha256(data).hexdigest() == expected, f"SHA-256 mismatch for {name}")
    return data, expected


def members(data, suffix):
    if suffix == ".zip":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            check(len(archive.infolist()) <= 32, "too many ZIP entries")
            for item in archive.infolist():
                check(item.filename == item.orig_filename and not item.flag_bits & 1
                      and not item.external_attr & 0x410 and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                      and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "unsupported ZIP entry")
                with archive.open(item) as stream:
                    yield item.filename, item.file_size, True, stream
    else:
        # Bound the entire tar, including padding, long names and extended headers.
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            unpacked = bounded_read(stream, 128 * MIB)
        with tarfile.open(fileobj=io.BytesIO(unpacked), mode="r:") as archive:
            for item in archive:
                check(item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and item.sparse is None
                      and not item.mode & 0o7000, "unsupported tar entry")
                with archive.extractfile(item) as stream:
                    yield item.name, item.size, bool(item.mode & 0o100), stream
            check(len(unpacked) - archive.offset >= 1024 and not any(memoryview(unpacked)[archive.offset:]),
                  "invalid tar end marker or trailing content")


def unpack(data, prefix, suffix, executable, work):
    required = NOTICES | {"LICENSE", "README.txt", executable}
    seen = {}
    remaining = 120 * MIB
    for name, size, runnable, stream in members(data, suffix):
        check(name.startswith(prefix + "/"), "package entry outside the versioned directory")
        relative = name[len(prefix) + 1:]
        # Extra attribution documents are allowed, with portable file names and no subdirectories.
        optional = re.fullmatch(r"third-party-licenses/([A-Za-z0-9][A-Za-z0-9._-]{0,95})\.(?:txt|html|json)", relative)
        if relative not in required:
            check(optional and not re.match(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)",
                                            optional[1], re.IGNORECASE), "unexpected package entry")
        key = relative.casefold()
        check(key not in seen and len(seen) < 32, "duplicate or excessive package entries")
        seen[key] = relative
        check(0 < size <= min(remaining, 64 * MIB), "invalid package member size")
        remaining -= size
        content = bounded_read(stream, size)
        check(len(content) == size, "truncated package member")
        path = work / relative
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as output:
            output.write(content)
        if relative == executable:
            check(runnable, "missing executable permission in tar")
            path.chmod(0o700)
    check(required.issubset(seen.values()), "required package files are missing")


def verify(target, tag, directory):
    check(len(tag) <= 80 and re.fullmatch(TAG, tag), "invalid release tag")
    system, suffix, executable = PLATFORMS[target]
    check(platform.system() == system and platform.machine().lower() in ("amd64", "x86_64")
          and struct.calcsize("P") == 8, f"run on {target} using a 64-bit Python")
    prefix = f"aiarc-{tag}-{target}"
    filename = prefix + suffix
    data, digest = checked_package(directory, filename)
    fixture = ROOT / "fixtures/basic-0.1.aiarc"
    with tempfile.TemporaryDirectory(prefix="aiarc-package-") as tmp:
        work = Path(tmp).resolve()
        unpack(data, prefix, suffix, executable, work)
        cli = work / executable
        binary = {"name": executable, "bytes": cli.stat().st_size, "sha256": hashlib.sha256(cli.read_bytes()).hexdigest()}
        check((work / "LICENSE").read_text(encoding="utf-8") == (ROOT / "LICENSE").read_text(encoding="utf-8"),
              "wrong project license")
        inventory = json.loads((work / NOTICE_DIR / "inventory.json").read_bytes())
        triple = "x86_64-pc-windows-" if system == "Windows" else "x86_64-unknown-linux-"
        check(isinstance(inventory, dict) and isinstance(inventory.get("target"), str)
              and inventory["target"].startswith(triple) and inventory.get("binary") == binary,
              "license inventory does not match target and executable")
        rust_notice = inventory.get("rust_standard_library", {})
        if "notice_sha256" in rust_notice:
            html = work / NOTICE_DIR / "RUST-STANDARD-LIBRARY.html"
            check(hashlib.sha256(html.read_bytes()).hexdigest() == rust_notice["notice_sha256"],
                  "Rust standard library notice differs from the inventory")
        glibc = None
        if system == "Linux" and (readelf := shutil.which("readelf")):
            info = subprocess.check_output([readelf, "--version-info", "--wide", cli], timeout=30,
                                           encoding="utf-8", env={**os.environ, "LC_ALL": "C"})
            imports = re.findall(r"\bName: GLIBC_(\S+)", info)
            check(imports and all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", v) for v in imports),
                  "missing or unsupported glibc symbol version")
            highest = max(tuple(map(int, v.split("."))) for v in imports)
            check(highest <= (2, 34), f"glibc requirement exceeds the documented 2.34: {highest}")
            glibc = ".".join(map(str, highest))

        def run(*args):
            return subprocess.check_output([cli, *args], cwd=work, timeout=30, encoding="utf-8").strip()

        version = run("--version")
        check(re.fullmatch(r"aiarc [0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.+-]+)?", version), "unexpected CLI version text")
        listing = json.loads(run("list", fixture, "--json"))["entries"]
        check([(e["path"], e["kind"], e["size"]) for e in listing] ==
              [("docs", "directory", 0), ("docs/a.txt", "file", 6)], "fixture listing mismatch")
        check(json.loads(run("verify", fixture, "--full", "--json"))["verified"] == "full", "full verification failed")
        dest = work / "restored"
        run("extract", fixture, "--output", dest)
        original = (dest / "docs/a.txt").read_bytes()
        check(original == b"hello\n" and sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*")) ==
              ["docs", "docs/a.txt"], "restored fixture mismatch")
    return {"status": "passed", "platform": target, "release": tag, "package": filename, "package_sha256": digest,
            "binary": binary, "cli_version": version, "highest_glibc_import": glibc,
            "listed_entries": len(listing), "verified": "full",
            "fixture_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
            "restored_bytes": len(original), "restored_sha256": hashlib.sha256(original).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=PLATFORMS, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.platform, args.version, args.directory), indent=2))
    except (ValueError, OSError, KeyError, TypeError, EOFError, tarfile.TarError, zipfile.BadZipFile,
            zlib.error, subprocess.SubprocessError) as error:
        sys.exit(f"CLI package verification failed: {error}")
