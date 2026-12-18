"""Check a native SDK receipt against the Mac archive, wheel and previous SDK suite."""
import argparse
import base64
from datetime import datetime, timedelta
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
import tempfile
import zipfile

from check_phase3 import ARCHIVE, FIXTURE, MAC_EVIDENCE, check_search, mac_archive, mac_reference, require
from check_return import ROOT, read_regular, read_return_files
from phase3_probe import matches_windows_test_address
from phase3_package import PYTHON_SHA


RUN = ROOT / "target/phase4-python"
SDK_EVIDENCE = ROOT / "docs/internal/evidence/phase4-python-2026-12-08.zip"
SDK_EVIDENCE_SHA = "49ae3e47a170dc787fc1556874604f97f91f86680027c446a2586c1b65bc8035"
EXCHANGE_EVIDENCE = ROOT / "docs/internal/evidence/phase3-windows-2026-12-08.zip"
EXCHANGE_EVIDENCE_SHA = "72a16aa37273929cf02d0d5ca37d1acdf9efa4026d78fb74123ddbcf33f52857"
TAG = "cp310-abi3-win_amd64"
RETURN_LIMITS = {"receipt.json": 128 << 10, "run.log": 128 << 10}


def pin_inputs(files, archive_hash):
    fingerprint, kit_name = files["windows-kit.sha256"].decode("ascii").split()
    require(re.fullmatch("[a-f0-9]{64}", fingerprint) and kit_name == "windows-kit/sdk-kit.zip"
            and files["START-SDK.cmd"].count(fingerprint.encode()) == 1, "wrong pinned kit")
    manifest = json.loads(files["manifest.json"])
    hashes = manifest["files"]
    wheel_name = manifest["wheel"]
    require(Path(wheel_name).name == wheel_name and wheel_name.endswith(f"-{TAG}.whl"), "wrong wheel name")
    require(manifest["schema_version"] == 1 and manifest["python_distribution"]["sha256"] == PYTHON_SHA
            and manifest["archive"] == ARCHIVE and hashes[ARCHIVE] == archive_hash, "wrong kit inputs")
    pip = re.fullmatch(r"pip-([\d.]+)-py3-none-any\.whl", manifest["pip"])
    require(pip and manifest["pip"] in hashes, "missing local pip wheel")
    build = json.loads(files["windows-wheel.json"])
    native = build["native_extension"]
    require(build["wheel"] == wheel_name and build["sha256"] == hashes[wheel_name] and build["tag"] == TAG
            and native["machine"] == "AMD64 (0x8664)" and build["python_dll"] == "python3.dll"
            and build["python_export_reference_sha256"] == PYTHON_SHA, "wrong static wheel report")
    return {"kit_sha256": fingerprint, "manifest_sha256": sha256(files["manifest.json"]).hexdigest(),
            "archive_sha256": archive_hash, "cli_sha256": hashes["aiarc.exe"], "wheel_name": wheel_name,
            "pip_version": pip[1], "pip_sha256": hashes[manifest["pip"]],
            "wheel_sha256": hashes[wheel_name], "native_member": native["path"], "installed_extension_sha256": native["sha256"]}


def inputs(run):
    payload = read_regular(run / "windows-kit/sdk-kit.zip", 128 << 20)
    files = {"windows-kit.sha256": read_regular(run / "windows-kit.sha256", 256),
             "START-SDK.cmd": read_regular(run / "windows-kit/START-SDK.cmd", 32 << 10),
             "windows-wheel.json": read_regular(run / "windows-wheel.json", 128 << 10)}
    archive, archive_hash = mac_archive(read_regular(MAC_EVIDENCE, 4 << 20))
    with zipfile.ZipFile(io.BytesIO(payload)) as kit:
        files["manifest.json"] = kit.read("manifest.json")
        pins = pin_inputs(files, archive_hash)
        hashes = json.loads(files["manifest.json"])["files"]
        require(pins["kit_sha256"] == sha256(payload).hexdigest() and kit.read(ARCHIVE) == archive,
                "kit fingerprint or Mac archive differs")
        require(sorted(kit.namelist()) == sorted([*hashes, "manifest.json"]), "kit inventory mismatch")
        for name, expected in hashes.items():
            require(sha256(kit.read(name)).hexdigest() == expected, f"wrong kit member {name}")
        wheel = read_regular(run / "dist" / pins["wheel_name"], 16 << 20)
        require(pins["wheel_sha256"] == sha256(wheel).hexdigest(), "kit wheel differs from local distribution")
    with zipfile.ZipFile(io.BytesIO(wheel)) as distribution:
        native, = [name for name in distribution.namelist() if name.endswith(".pyd")]
        metadata, = [name for name in distribution.namelist() if name.endswith(".dist-info/WHEEL")]
        require(f"Tag: {TAG}" in distribution.read(metadata).decode().splitlines(), "wheel metadata tag mismatch")
        require(native == pins["native_member"] and sha256(distribution.read(native)).hexdigest()
                == pins["installed_extension_sha256"], "native member differs from static wheel report")
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / ARCHIVE
        source.write_bytes(archive)
        reference = mac_reference(source)
    return pins, reference, files


def check_receipt(receipt, pins, reference):
    require(receipt["schema_version"] == 1 and receipt["job"] == "phase4-python-windows"
            and receipt["status"] == "passed" and not receipt.get("rehearsal"), "incomplete Windows SDK run")
    require(datetime.fromisoformat(receipt["finished_utc"]).utcoffset() == timedelta(0), "missing UTC completion time")
    env = receipt["environment"]
    require(env["system"] == "Windows" and env["machine"].upper() == "AMD64" and env["bits"] == 64
            and env["native_machine"] == "0x8664" and env["process_machine"] == "0x0000" and env["wine"] is False
            and env["filesystem"] == "NTFS" and env["drive_type"] == 3
            and matches_windows_test_address(env) and env["python"] == "3.13.17", "unexpected Windows host")
    install = receipt["install"]
    require(all(receipt[k] == pins[k] for k in ("wheel_sha256", "manifest_sha256", "installed_extension_sha256"))
            and install["installer"] == "pip" and install["no_index"] is True and install["no_deps"] is True
            and install["pip_version"] == pins["pip_version"] and install["tag"] == TAG
            and install["native_member"] == pins["native_member"], "wrong installed wheel")
    past = read_regular(SDK_EVIDENCE, 4 << 20)
    require(sha256(past).hexdigest() == SDK_EVIDENCE_SHA, "unexpected SDK baseline")
    with zipfile.ZipFile(io.BytesIO(past)) as evidence:
        baseline = json.loads(evidence.read("linux/cpython-311.json"))
    suite = receipt["sdk"]
    require(suite["passed"] == baseline["passed"] and suite["routes"] == baseline["routes"]
            and suite["sdk_version"] == baseline["sdk_version"] and suite["python"] == env["python"]
            and suite["installed_extension_sha256"] == pins["installed_extension_sha256"]
            and suite["cli_sha256"] == pins["cli_sha256"], "SDK suite or binary differs from expected")
    # Packing on Windows omits POSIX mode bits. The Mac exchange archive below is byte-for-byte fixed.
    require(re.fullmatch(r"[a-f0-9]{64}", suite["archive_sha256"]) and 8 << 20 < suite["archive_bytes"] < 9 << 20,
            "unexpected Windows-generated archive")
    timings = suite["process_local_search_timings"]
    require(set(timings) == {"open_search_close", "reuse_open_handle"} and
            all(v["trials"] == 7 and math.isfinite(v["median_us"]) and v["median_us"] > 0
                for v in timings.values()), "incomplete local timing results")
    exchanged = receipt["mac_exchange"]
    require(exchanged["archive_sha256"] == pins["archive_sha256"] and exchanged["strict_error"] == "NotImplementedError",
            "wrong Mac archive or missing strict error")
    for language, (_, _, raw, _) in FIXTURE.items():
        require(exchanged["fulltext"][language] == reference[language], f"{language} SDK search differs from Mac CLI")
        require(base64.b64decode(exchanged["originals"][language], validate=True) == raw,
                f"{language} locator read differs from Mac original")
    check_search(exchanged["fallback"], reference["en"], "semantic", ["semantic_unavailable"])
    return {"job": receipt["job"], "status": "passed", "finished_utc": receipt["finished_utc"],
            "environment": env, "inputs": pins, "install": install, "sdk_checks_passed": len(suite["passed"]),
            "mac_exchange": {"languages": sorted(FIXTURE), "strict_missing_model": True, "fallback": "fts5_unicode61"},
            "process_local_search_timings": timings}


def verify_return(raw, pins, reference):
    # Keep the exact returned bytes only after checking inventory and bounded reads.
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        paths = sorted(info.orig_filename.replace("\\", "/") for info in bundle.infolist())
        expected = sorted("results/" + n for n in RETURN_LIMITS)
        require(paths in (expected, sorted([*expected, "results/"]), sorted(RETURN_LIMITS)), "unexpected result ZIP members")
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "result.zip"
        snapshot.write_bytes(raw)
        data = read_return_files(snapshot, RETURN_LIMITS)
    receipt = json.loads(data["receipt.json"].decode("utf-8-sig"))
    log = data["run.log"].decode("utf-8-sig").splitlines()
    require(log[:1] == ["Probe exit code: 0"] and "PASS phase4-python-windows (native x64 Windows)" in log,
            "Windows launcher did not report success")
    summary = check_receipt(receipt, pins, reference)
    summary["result_zip_sha256"] = sha256(raw).hexdigest()
    return summary


def checksums(files):
    return "".join(f"{sha256(files[n]).hexdigest()}  {n}\n" for n in sorted(files) if n != "SHA256SUMS").encode()


def replay(path):
    limits = {n: 128 << 10 for n in ("manifest.json", "windows-kit.sha256", "START-SDK.cmd", "windows-wheel.json",
                                      "native-summary.json", "mac-search.json", "SHA256SUMS")}
    limits["windows-results.zip"] = 512 << 10
    blob = read_regular(path, 2 << 20)
    with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
        require(sorted(bundle.namelist()) == sorted(limits), "unexpected durable evidence inventory")
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "saved.zip"
        snapshot.write_bytes(blob)
        files = read_return_files(snapshot, limits)
    require(checksums(files) == files["SHA256SUMS"], "durable evidence checksum mismatch")
    prior = read_regular(EXCHANGE_EVIDENCE, 4 << 20)
    require(sha256(prior).hexdigest() == EXCHANGE_EVIDENCE_SHA, "unexpected previous exchange evidence")
    with zipfile.ZipFile(io.BytesIO(prior)) as history:
        _, archive_hash = mac_archive(history.read(MAC_EVIDENCE.name))
        reference = json.loads(history.read("mac-search.json"))
    require(json.loads(files["mac-search.json"]) == reference, "saved Mac reference differs from original exchange")
    summary = verify_return(files["windows-results.zip"], pin_inputs(files, archive_hash), reference)
    require(summary == json.loads(files["native-summary.json"]), "saved summary differs from replay")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("result_zip", nargs="?", type=Path)
    mode.add_argument("--evidence", type=Path, help="replay a saved bundle using only the repository evidence")
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--save-evidence", type=Path, help="create a new durable evidence ZIP")
    args = parser.parse_args()
    if args.evidence:
        if args.save_evidence:
            parser.error("--save-evidence requires a fresh result ZIP")
        print(json.dumps(replay(args.evidence), ensure_ascii=False, indent=2))
        return
    raw = read_regular(args.result_zip, 512 << 10)
    pins, reference, files = inputs(args.run)
    summary = verify_return(raw, pins, reference)
    encoded = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    if args.save_evidence:
        files.update({"native-summary.json": encoded.encode(), "windows-results.zip": raw,
                      "mac-search.json": (json.dumps(reference, ensure_ascii=False, indent=2) + "\n").encode()})
        files["SHA256SUMS"] = checksums(files)
        with zipfile.ZipFile(args.save_evidence, "x", compression=zipfile.ZIP_DEFLATED) as evidence:
            for name, content in sorted(files.items()):
                evidence.writestr(name, content)
    print(encoded, end="")


if __name__ == "__main__":
    main()
