"""Verify a completed offline Windows T15 run on its macOS and Linux receivers."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / ".local-ia/native-kit"
MAC_CLI = ROOT / "target/release/aiarc"
LINUX_CLI = ROOT / ".local-ia/linux/build/release/aiarc"
EXCHANGE = ROOT / "tests/exchange.py"
SUITES = {"core-unit": 2, "core-filesystem": 5, "core-reader": 7,
          "format-wire": 8, "cli-contract": 2}
EXCHANGE_CHECKS = {"native-windows-x64-ntfs", "reference", "rust-suites", "macos-to-windows",
                   "linux-to-windows", "windows-self"}
CHECKS = EXCHANGE_CHECKS | {"junction", "pack-output-race", "extract-output-race",
                            "inherited-acl", "process-interruption"}
EVIDENCE_LIMITS = {"receipt.json": 256 * 1024, "windows.aiarc": 4 * 1024 * 1024}


def read_regular(path, limit):
    """Snapshot only the requested small output; refuse links and special files."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError(f"unexpected type or size for {path.name}")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError(f"{path.name} size changed during read")
        return data


def read_return_files(results, limits=EVIDENCE_LIMITS):
    if stat.S_ISDIR(results.lstat().st_mode):
        return {name: read_regular(results / name, limit) for name, limit in limits.items()}

    # Snapshot the incoming ZIP. Inspect the central directory but inflate only the requested evidence files.
    with zipfile.ZipFile(io.BytesIO(read_regular(results, 8 * 1024 * 1024))) as bundle:
        if len(bundle.infolist()) > 256:
            raise ValueError("too many entries in results ZIP")
        seen = set()
        selected = {}
        roots = set()
        for entry in bundle.infolist():
            # Older Windows ZIP writers may store backslash separators.
            path = entry.orig_filename.replace("\\", "/")
            name = path.removesuffix("/")
            parts = name.split("/")
            if any(part in ("", ".", "..") or ":" in part or "\x00" in part for part in parts):
                raise ValueError("invalid path in results ZIP")
            if name.casefold() in seen:
                raise ValueError("duplicate path in results ZIP")
            seen.add(name.casefold())
            leaf = parts[-1]
            if leaf not in limits:
                continue
            if parts[:-1] not in ([], ["results"]) or leaf in selected:
                raise ValueError("ambiguous evidence location in results ZIP")
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (path.endswith("/") or entry.external_attr & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    or mode not in (0, stat.S_IFREG)
                    or entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or entry.file_size > limits[leaf]):
                raise ValueError(f"unsupported type, encoding or size for {leaf}")
            roots.add(tuple(parts[:-1]))
            selected[leaf] = entry
        if selected.keys() != limits.keys() or len(roots) != 1:
            raise ValueError("expected evidence files together in ZIP root or results/")
        content = {}
        for name, entry in selected.items():
            with bundle.open(entry) as member:
                content[name] = member.read(limits[name] + 1)
            if len(content[name]) != entry.file_size:
                raise ValueError(f"ZIP member size mismatch for {name}")
        return content


def verified_return(results, *, exchange_only=False):
    content = read_return_files(results)
    receipt = json.loads(content["receipt.json"].decode("utf-8-sig"))
    env = receipt["environment"]
    if receipt["status"] == "failed" and isinstance(receipt["error"], str) and receipt["error"]:
        if not exchange_only:
            raise ValueError("Windows runner recorded a failed check")
    elif receipt["status"] != "passed" or receipt["error"] is not None:
        raise ValueError("invalid Windows runner completion status")
    required_checks = EXCHANGE_CHECKS if exchange_only else CHECKS
    if (receipt["schema_version"] != 1 or env["architecture"] != "AMD64"
            or env["native_machine"] != "0x8664" or env["filesystem"] != "NTFS"
            or env["drive_type"] != "Fixed"
            or env["wine"] is not False or receipt["tests"] != SUITES
            or not required_checks.issubset(receipt["checks"])):
        raise ValueError("receipt does not report all required native Windows x64/NTFS checks")
    binaries = [KIT / "bin/aiarc.exe"]
    binaries.extend(KIT / "bin/tests" / f"{suite}.exe" for suite in SUITES)
    expected = {exe.name: hashlib.sha256(read_regular(exe, 16 * 1024 * 1024)).hexdigest()
                for exe in binaries}
    if receipt["executable_sha256"] != expected:
        raise ValueError("receipt executable hashes differ from the local kit")
    for producer in ("macos", "linux"):
        sent = read_regular(KIT / "inputs" / f"{producer}.aiarc", 4 * 1024 * 1024)
        if hashlib.sha256(sent).hexdigest() != receipt["archive_sha256"][producer]:
            raise ValueError(f"{producer} archive differs from the local kit")
    returned = content["windows.aiarc"]
    if hashlib.sha256(returned).hexdigest() != receipt["archive_sha256"]["windows"]:
        raise ValueError("windows.aiarc differs from the Windows receipt")
    return returned


def verify_both(returned, mac_cli=MAC_CLI, linux_cli=LINUX_CLI):
    # The CLI's default full/extract budgets are for general archives. This test
    # expects a single known fixture, so bound expanded work before either call.
    with tempfile.TemporaryDirectory(prefix="exchange-", dir=KIT.parent) as temp:
        stage = Path(temp).resolve()
        archive = stage / "received.aiarc"
        archive.write_bytes(returned)
        inspection = json.loads(subprocess.check_output(
            [mac_cli, "inspect", archive, "--json"], timeout=30))
        if inspection["entry_count"] != 6 or inspection["logical_size"] != 2_097_196:
            raise ValueError("returned archive does not match the six-entry T15 fixture")
        subprocess.run([sys.executable, EXCHANGE, "verify", mac_cli, archive],
                       check=True, timeout=60)
        shutil.copy2(linux_cli, stage / "aiarc")
        shutil.copyfile(EXCHANGE, stage / "exchange.py")
        # Bind only this private staging directory. The archive and CLI are
        # read-only inside the container; all extraction takes place in tmpfs.
        subprocess.run([
            "docker", "--host", "unix:///var/run/docker.sock", "run", "--rm",
            "--pull=never", "--platform=linux/amd64", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
            "--memory=256m", "--tmpfs", "/tmp:size=64m,mode=1777",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "--mount", f"type=bind,source={stage},target=/check,readonly",
            "rust:1.100.1-bookworm", "python3", "-B", "/check/exchange.py",
            "verify", "/check/aiarc", "/check/received.aiarc",
        ], check=True, timeout=90)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="results directory or ZIP containing receipt.json and windows.aiarc")
    parser.add_argument("--exchange-only", action="store_true",
                        help="evaluate T15 exchange independently of subsequent Windows filesystem checks")
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.error("run on the macOS arm64 validation host with the local project Linux image")
    try:
        archive = verified_return(args.results, exchange_only=args.exchange_only)
        verify_both(archive)
    except (OSError, KeyError, ValueError, TypeError, EOFError, NotImplementedError,
            zipfile.BadZipFile, zlib.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"T15 return verification failed: {error}\n")
    result = "T15 exchange only" if args.exchange_only else "Full Windows receipt and T15 exchange"
    print(f"{result} verified on macOS arm64 and Linux x86_64, SHA-256 {hashlib.sha256(archive).hexdigest()}")


if __name__ == "__main__":
    main()
