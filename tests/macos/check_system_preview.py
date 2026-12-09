"""Check the installed preview extension's first summary appearance in a real Quick Look session."""

import argparse
import ctypes
import hashlib
import json
import plistlib
import re
import shutil
import signal
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "target/phase2/system-preview-test"
BUNDLE = OUT / "ArchivePreviewProbe.app"
HOST = BUNDLE / "Contents/MacOS/ArchivePreviewProbe"
FIXTURE = ROOT / "fixtures/preview-1.aiarc"
INSTALLED_APP = Path.home() / "Applications/Intelligent Archive.app"
EXTENSION_EXECUTABLE = Path("Contents/PlugIns/ArchiveQuickLook.appex/Contents/MacOS/ArchiveQuickLook")

HOST_SUBSYSTEM = "org.intelligentarchive.local.test.previewhost"
EXTENSION_SUBSYSTEM = "dev.domizo.intelligentarchive"
LOG_PREDICATE = (
    '(process == "ArchiveQuickLook" AND ('
    f'(subsystem == "{EXTENSION_SUBSYSTEM}" AND category == "preview") OR '
    'eventMessage CONTAINS "beginning extension request" OR subsystem == "com.apple.extensionkit")) OR '
    '(process == "ArchivePreviewProbe" AND ('
    f'(subsystem == "{HOST_SUBSYSTEM}" AND category == "timing") OR '
    'eventMessage CONTAINS "com.apple.extension.session" OR '
    '(subsystem == "com.apple.quicklook" AND eventMessage CONTAINS "did load")))'
)
SESSION_TARGET = re.compile(r"com\.apple\.extension\.session.*?target:(\d+)")
APPEARANCE = re.compile(r"Summary appeared in (\d+) ms, read (\d+) bytes")


def build():
    HOST.parent.mkdir(parents=True, exist_ok=True)
    info = {
        "CFBundlePackageType": "APPL",
        "CFBundleIdentifier": HOST_SUBSYSTEM,
        "CFBundleName": "ArchivePreviewProbe",
        "CFBundleExecutable": HOST.name,
        "CFBundleVersion": "1",
        "LSUIElement": True,
        "LSMinimumSystemVersion": "14.0",
    }
    (BUNDLE / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(
        [
            "xcrun", "swiftc", "-parse-as-library", "-O", "-swift-version", "5",
            "-warnings-as-errors", "-target", "arm64-apple-macos14.0",
            "-module-cache-path", OUT / "swift-cache", ROOT / "tests/macos/SystemPreview.swift",
            "-framework", "Quartz", "-o", HOST,
        ],
        check=True,
    )
    subprocess.run(["codesign", "--force", "--sign", "-", BUNDLE], check=True)


def timebase():
    class MachTimebase(ctypes.Structure):
        _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]

    value = MachTimebase()
    status = ctypes.CDLL("/usr/lib/libSystem.B.dylib").mach_timebase_info(ctypes.byref(value))
    if status != 0 or not value.denom:
        raise RuntimeError("Mach timebase unavailable")
    return value.numer, value.denom


def stop_child(process, first_signal):
    if process.poll() is None:
        process.send_signal(first_signal)
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def capture_request(output, archive):
    with (output / "service.jsonl").open("w") as capture, (output / "log-stderr.txt").open("w") as errors:
        observer = subprocess.Popen(
            ["/usr/bin/log", "stream", "--style", "ndjson", "--level", "info", "--predicate", LOG_PREDICATE],
            stdout=capture,
            stderr=errors,
        )
        try:
            time.sleep(1)  # Subscribe before the fresh host begins its request.
            if observer.poll() is not None:
                raise RuntimeError(f"Project log observer failed. See {output / 'log-stderr.txt'}")
            with (output / "host.log").open("w") as host_log:
                host = subprocess.Popen([HOST, archive], stdout=host_log, stderr=subprocess.STDOUT)
                try:
                    host_exit = host.wait(timeout=25)
                finally:
                    stop_child(host, signal.SIGTERM)
            time.sleep(0.5)  # Allow the local observer to receive final events.
        finally:
            stop_child(observer, signal.SIGINT)
    return host.pid, host_exit


def read_events(log):
    with log.open() as stream:
        for line in stream:
            # 'log stream' also prints plain text subscription/termination messages.
            if line.lstrip().startswith("{"):
                yield json.loads(line)


def analyze(output, host_pid, host_exit, installed_binary):
    fixture = (output / "golden.aiarc").read_bytes()
    if fixture != FIXTURE.read_bytes():
        raise ValueError(f"Golden fixture mismatch in {output}")
    expected_bytes = len(fixture) - 6  # The golden vector stores six original DATA bytes.
    session_targets = set()
    extension_pids = set()
    assignment = None
    document_loads = []
    appearances = []
    for row in read_events(output / "service.jsonl"):
        pid = row.get("processID")
        process_path = row.get("processImagePath")
        subsystem = row.get("subsystem")
        category = row.get("category")
        message = row.get("eventMessage", "")

        if pid == host_pid and process_path == str(HOST):
            if subsystem == HOST_SUBSYSTEM and category == "timing" and message == "Assigning fixture to previewItem":
                if assignment is not None:
                    raise RuntimeError("Expected a single preview assignment per probe process")
                assignment = {"timestamp": row["timestamp"], "ticks": row["machTimestamp"]}
            target = SESSION_TARGET.search(message)
            if target:
                session_targets.add(int(target.group(1)))
            if subsystem == "com.apple.quicklook" and "did load" in message.lower():
                document_loads.append(row["machTimestamp"])

        if process_path != str(installed_binary):
            continue
        extension_pids.add(pid)
        if subsystem == EXTENSION_SUBSYSTEM and category == "preview":
            summary = APPEARANCE.fullmatch(message)
            if summary and int(summary.group(2)) == expected_bytes:
                appearances.append({
                    "timestamp": row["timestamp"],
                    "ticks": row["machTimestamp"],
                    "process": process_path,
                    "pid": pid,
                    "elapsed_ms": int(summary.group(1)),
                    "bytes": expected_bytes,
                })

    session_pids = session_targets & extension_pids
    assigned_at = assignment["ticks"] if assignment is not None else None
    did_load = assigned_at is not None and any(ticks >= assigned_at for ticks in document_loads)
    ipc_verified = len(session_pids) == 1 and did_load
    event = min(
        (item for item in appearances if assigned_at is not None and item["ticks"] >= assigned_at
         and item["pid"] in session_pids),
        key=lambda item: item["ticks"],
        default=None,
    )
    report = {
        "source_sha256": hashlib.sha256(fixture).hexdigest(),
        "expected_snapshot_bytes": expected_bytes,
        "host_pid": host_pid,
        "host_exit": host_exit,
        "host_assignment": assignment,
        "extension_event": event,
        "session_pids": sorted(session_pids),
        "host_document_did_load": did_load,
        "ipc_verified": ipc_verified,
        "passed": host_exit == 0 and ipc_verified and event is not None,
    }
    if event is not None:
        numerator, denominator = timebase()
        ticks = event["ticks"] - assigned_at
        report["mach_timebase"] = {"numer": numerator, "denom": denominator}
        report["request_to_first_appearance_ms"] = round(ticks * numerator / denominator / 1e6, 3)
    return report


def check(installed_binary):
    # Give each request a distinct path and inode to avoid reusing a Quick Look cache entry.
    output = Path(tempfile.mkdtemp(prefix="request-", dir=OUT))
    archive = output / "golden.aiarc"
    shutil.copyfile(FIXTURE, archive)
    host_pid, host_exit = capture_request(output, archive)
    report = analyze(output, host_pid, host_exit, installed_binary)
    receipt = output / "result.json"
    receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(receipt, json.dumps(report), flush=True)
    if not report["passed"]:
        raise SystemExit(1)
    return {
        "receipt": str(receipt.relative_to(OUT)),
        "host_pid": host_pid,
        "service_pid": report["extension_event"]["pid"],
        "host_to_appearance_ms": report["request_to_first_appearance_ms"],
        "provider_ms": report["extension_event"]["elapsed_ms"],
        "bytes_read": report["extension_event"]["bytes"],
    }


def check_fresh_processes(samples):
    for key in ("host_pid", "service_pid"):
        if len({sample[key] for sample in samples}) != len(samples):
            raise RuntimeError(f"Benchmark reused a process ({key}); fresh-process timing is inconclusive")


def benchmark(installed_binary):
    samples = [check(installed_binary) for _ in range(5)]
    check_fresh_processes(samples)
    elapsed = [sample["host_to_appearance_ms"] for sample in samples]
    report = {
        "method": (
            "Unified log monotonic Mach ticks, from the fresh host immediately before previewItem assignment "
            "to the installed extension's first matched summary onAppear; includes system dispatch and "
            "extension launch. macOS filesystem and service caches retained. Host setup excluded."
        ),
        "fixture_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "macos": subprocess.check_output(["sw_vers", "-productVersion"], text=True).strip(),
        "sample_count": len(samples),
        "samples": samples,
        "min_ms": min(elapsed),
        "median_ms": statistics.median(elapsed),
        "max_ms": max(elapsed),
        "under_500_ms": sum(value <= 500 for value in elapsed),
    }
    destination = OUT / "timing.json"
    destination.write_text(json.dumps(report, indent=2) + "\n")
    print(destination, report["median_ms"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["build", "check", "benchmark"])
    parser.add_argument("--app", type=Path, default=INSTALLED_APP, help="installed Intelligent Archive app bundle")
    args = parser.parse_args()
    if args.mode == "build":
        build()
    else:
        extension = (args.app / EXTENSION_EXECUTABLE).resolve(strict=True)
        if args.mode == "check":
            check(extension)
        else:
            benchmark(extension)
