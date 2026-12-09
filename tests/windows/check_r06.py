"""Check the native Windows Core CI logs and verify the archive on both Unix receivers."""
import argparse
import errno
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import zipfile
import zlib

from check_return import EVIDENCE_LIMITS, ROOT, SUITES, read_regular, read_return_files, verify_both

RUN = ROOT / "target/r06"
HOST = "x86_64-pc-windows-gnullvm"
CLI = "target/release/aiarc.exe"
STEPS = {
    "rustc-version": "rustc.exe -vV",
    "cargo-version": "cargo.exe --version",
    "clang-version": "clang.exe --version",
    "python-version": "python.exe --version",
    "fmt": "cargo.exe fmt --all -- --check",
    "clippy": "cargo.exe clippy --workspace --all-targets --all-features --locked -- -D warnings",
    "test-default": "cargo.exe test --workspace --locked",
    "test-no-default": "cargo.exe test --workspace --no-default-features --locked",
    "release": "cargo.exe build --workspace --release --locked",
    "create-windows": f"python.exe tests/exchange.py create {CLI} ../results/windows.aiarc",
    "exchange-build": "cargo.exe build --release --locked -p aiarc-cli",
    **{f"verify-{os}": f"python.exe tests/exchange.py verify {CLI} ../{folder}/{os}.aiarc"
       for os, folder in (("macos", "inputs"), ("linux", "inputs"), ("windows", "results"))},
}
LOG_LIMITS = {f"{name}.{stream}.log": 256 * 1024 for name in STEPS for stream in ("stdout", "stderr")}


def check_evidence(bundle, run):
    # Failed runs may be missing every file after the failing step. Read the receipt first.
    receipt_bytes = read_return_files(bundle, {"receipt.json": EVIDENCE_LIMITS["receipt.json"]})["receipt.json"]
    result = json.loads(receipt_bytes.decode("utf-8-sig"))
    if (result["job"] != "r06-windows" or result["schema_version"] != 1
            or result["status"] != "passed" or result["error"] is not None):
        raise ValueError("Windows did not record a successful R06 job")
    data = read_return_files(bundle, {**EVIDENCE_LIMITS, **LOG_LIMITS})
    env = result["environment"]
    if (env["native_machine"] != "0x8664" or env["wine"] is not False
            or env["rust_host"] != HOST or env["drive_type"] != "Fixed" or env["filesystem"] != "NTFS"
            or "Windows" not in env["windows_edition"] or not str(env["windows_build"]).isdigit()):
        raise ValueError("Windows platform or toolchain host mismatch")
    commands = [{"name": name, "command": cmd, "exit_code": 0} for name, cmd in STEPS.items()]
    if result["steps"] != commands or any(type(s["exit_code"]) is not int for s in result["steps"]):
        raise ValueError("Windows commands, order or exit codes differ from the Core CI steps")

    manifest_hash = sha256(read_regular(run / "source-manifest.json", 256 * 1024)).hexdigest()
    if result["source_manifest_sha256"] != manifest_hash:
        raise ValueError("Windows checked a different source manifest")
    host_cli = {}
    hashes = {"windows": sha256(data["windows.aiarc"]).hexdigest()}
    for os in ("macos", "linux"):
        host = run / os
        build = json.loads(read_regular(host / "build-receipt.json", 256 * 1024))
        host_cli[os] = sha256(read_regular(host / "aiarc", 32 * 1024 * 1024)).hexdigest()
        hashes[os] = sha256(read_regular(host / f"{os}.aiarc", EVIDENCE_LIMITS["windows.aiarc"])).hexdigest()
        bin_key, arc_key = ("aiarc_sha256", "macos.aiarc_sha256") if os == "macos" else ("binary_sha256", "archive_sha256")
        if (build["source_manifest_sha256"] != manifest_hash or build[bin_key] != host_cli[os]
                or build[arc_key] != hashes[os]):
            raise ValueError(f"{os} build receipt, executable or archive differs from the local run")
    if result["archive_sha256"] != hashes or not re.fullmatch("[0-9a-f]{64}", result["executable_sha256"]):
        raise ValueError("incorrect Windows archive hashes or missing executable digest")

    stdout = {name: data[name+".stdout.log"].decode("utf-8-sig").splitlines() for name in STEPS}
    if (f"host: {HOST}" not in stdout["rustc-version"] or "release: 1.100.1" not in stdout["rustc-version"]
            or not any(line.startswith("cargo 1.100.1 ") for line in stdout["cargo-version"])):
        raise ValueError("pinned Rust host/version absent from the logs")
    expected_counts = sorted(SUITES.values())
    tests = ("test-default", "test-no-default")
    if result["tests"] != {name: sum(expected_counts) for name in tests}:
        raise ValueError("incorrect test counts in the receipt")
    for name in tests:
        summaries = [re.fullmatch(r"test result: ok\. (\d+) passed; 0 failed; 0 ignored; 0 measured; 0 filtered out;.*", line)
                     for line in stdout[name] if line.startswith("test result:")]
        passed = [line for line in stdout[name] if line.startswith("test ") and line.endswith(" ... ok")]
        if (not all(summaries) or sorted(int(m[1]) for m in summaries if int(m[1])) != expected_counts
                or len(set(passed)) != sum(expected_counts) or len(passed) != len(set(passed))
                or "test windows_junction_is_refused ... ok" not in passed):
            raise ValueError(f"{name} log lacks the five complete native suites")
    for os in ("macos", "linux", "windows"):
        if f"verify OK: {os}.aiarc" not in stdout[f"verify-{os}"] or "verified: full" not in stdout[f"verify-{os}"]:
            raise ValueError(f"Windows full/extract fixture check missing for {os}")
    if "create OK: windows.aiarc" not in stdout["create-windows"] or "verified: full" not in stdout["create-windows"]:
        raise ValueError("Windows archive creation and self-verification missing from log")
    return data, result, host_cli


def accept(artifact, run=RUN):
    with tempfile.TemporaryDirectory(prefix="r06-receive-", dir=run) as temp:
        stage = Path(temp) / "accepted"
        stage.mkdir()
        bundle = stage / "results.zip"
        payload = read_regular(artifact, 8 * 1024 * 1024)
        bundle.write_bytes(payload)
        data, receipt, receivers = check_evidence(bundle, run)
        verify_both(data["windows.aiarc"], mac_cli=run / "macos/aiarc", linux_cli=run / "linux/aiarc")
        summary = {"job": "r06-windows", "status": "passed", "result_zip_sha256": sha256(payload).hexdigest(),
                   "source_manifest_sha256": receipt["source_manifest_sha256"], "environment": receipt["environment"],
                   "steps_passed": len(STEPS), "tests": receipt["tests"], "archive_sha256": receipt["archive_sha256"],
                   "windows_reported_cli_sha256": receipt["executable_sha256"], "reverse_receiver_cli_sha256": receivers,
                   "reverse_exchange": {"macos": "passed", "linux": "passed"}, "finished_utc": receipt["finished_utc"]}
        for name in ("receipt.json", "windows.aiarc"):
            (stage / name).write_bytes(data[name])
        (stage / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        output = run / "windows"
        try:
            stage.rename(output)
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY) or output.is_symlink():
                raise
            for file in stage.iterdir():
                if read_regular(output / file.name, 8 * 1024 * 1024) != file.read_bytes():
                    raise ValueError(f"different result already saved as {file.name}")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_zip", type=Path)
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.error("run on the R06 macOS arm64 validation host")
    try:
        summary = accept(args.results_zip)
    except (OSError, KeyError, ValueError, TypeError, EOFError, NotImplementedError,
            zipfile.BadZipFile, zlib.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"R06 verification failed: {error}\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
