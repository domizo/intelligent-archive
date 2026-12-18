"""Build the offline Windows x64 kit for the Phase 5 NTFS delta-sync check."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile
import zipfile

from windows_snapshot_probe import full, get

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import PYTHON_SHA, PYTHON_ZIP, embedded_python, write_kit  # noqa: E402

DEFAULT_RUN = ROOT / "target/phase5-delta-sync-native"
TARGET = "x86_64-pc-windows-gnullvm"
EVIDENCE = ROOT / "docs/internal/evidence/phase5-delta-sync-2026-12-08.zip"
EVIDENCE_SHA256 = "f103a0fedda517ef74adbe7aa4e6e1e495bf02251c27f220df209e92a70a8fef"
LEGACY_SHA256 = "1aa94e0b0961323b3692025ed901b1d3553c8291c4c004f1132ba37c2ee23250"
HASH = re.compile(r"[0-9a-f]{64}\Z")


def digest(data):
    return sha256(data).hexdigest()


def reference(current, legacy, mac_cli):
    assert digest(EVIDENCE.read_bytes()) == EVIDENCE_SHA256, "unexpected exchange evidence"
    with zipfile.ZipFile(EVIDENCE) as archive:
        recorded = json.loads(archive.read("results.json"))
        original = archive.read("exchange/macos-source.aiarc")
        exchange = json.loads(archive.read("exchange/macos-receipt.json"))
        windows = json.loads(archive.read("environment/windows-cross-build.json"))
    for path, expected in recorded["source_sha256"].items():
        assert digest((ROOT / path).read_bytes()) == expected, path
    assert windows["exit_code"] == 0 and f"--target {TARGET}" in windows["command"]
    assert windows["sha256"] == digest(current) and LEGACY_SHA256 == digest(legacy)
    assert exchange["cli_sha256"] == digest(mac_cli.read_bytes())
    assert exchange["source"] == {"bytes": len(original), "sha256": digest(original)}
    return original, exchange["initial_push"]


def initial_store(mac_cli, original, expected):
    with tempfile.TemporaryDirectory(prefix="aiarc-delta-sync-kit-") as temporary:
        work = Path(temporary).resolve()
        archive = work / "macos.aiarc"
        archive.write_bytes(original)
        full(mac_cli, archive)
        store = work / "store"
        get(mac_cli, "sync", "init", store)
        receipt = get(mac_cli, "sync", "push", store, archive, "--expect", "none")
        assert receipt == expected, (receipt, expected)
        recovered = work / "restored.aiarc"
        get(mac_cli, "sync", "pull", store, "--output", recovered)
        assert recovered.read_bytes() == original
        objects = {f"mac-store/objects/{entry.name}": entry.read_bytes()
                   for entry in (store / "objects").iterdir() if HASH.fullmatch(entry.name)}
        assert len(objects) == receipt["objects_written"]
        assert sum(map(len, objects.values())) == receipt["bytes_written"]
        return {"mac-store/HEAD": (store / "HEAD").read_bytes(),
                "mac-store/LOCK": (store / "LOCK").read_bytes(), **objects}


def main():
    assert __debug__ and sys.platform == "darwin", "build the kit on macOS with assertions enabled"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--current", type=Path, default=ROOT /
                        f"target/{TARGET}/release/aiarc.exe")
    parser.add_argument("--legacy", type=Path, default=ROOT / ".local-ia/native-kit/bin/aiarc.exe")
    parser.add_argument("--python", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/release/aiarc")
    args = parser.parse_args()
    mac_cli = args.mac_cli.resolve(strict=True)
    current, legacy = args.current.read_bytes(), args.legacy.read_bytes()
    original, expected = reference(current, legacy, mac_cli)
    payload = {"aiarc.exe": current, "legacy-aiarc.exe": legacy, "macos.aiarc": original}
    payload.update(initial_store(mac_cli, original, expected))
    payload.update(embedded_python(args.python))
    for name in ("windows_delta_sync_probe.py", "delta_sync.py", "compaction.py"):
        payload[name] = Path(__file__).with_name(name).read_bytes()
    payload["phase3_probe.py"] = (ROOT / "tests/windows/phase3_probe.py").read_bytes()
    manifest = {
        "schema_version": 1,
        "target": TARGET,
        "macos_cli_sha256": digest(mac_cli.read_bytes()),
        "initial_push": expected,
        "reference_evidence_sha256": EVIDENCE_SHA256,
        "python_distribution_sha256": PYTHON_SHA,
    }
    write_kit(args.run.resolve(), payload, manifest, "delta-sync", "windows_delta_sync_probe.py")


if __name__ == "__main__":
    main()
