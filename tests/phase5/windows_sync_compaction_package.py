"""Assemble the offline NTFS compaction kit from pinned local evidence and builds."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import zipfile

from delta_sync import pull
from sync_compaction import compact, inventory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import PYTHON_SHA, PYTHON_ZIP, embedded_python, write_kit  # noqa: E402

TARGET = "x86_64-pc-windows-gnullvm"
RUN = ROOT / "target/phase5-sync-compaction-native"
EVIDENCE = ROOT / "docs/internal/evidence/phase5-sync-compaction-2026-12-08.zip"
EVIDENCE_SHA = "ced2766175e9643345eceb4a63df12554bb2d2c11e2e902d772a1df926cbadc0"
PREVIOUS_KIT = ROOT / "target/phase5-delta-sync-native/windows-kit/delta-sync-kit.zip"
PREVIOUS_KIT_SHA = "2b72c1ccdec415ddb63754a3d0fbc4969648d37fb1559bc6a2e300ef7097c315"
PREVIOUS_EXE_SHA = "2a6b8dfe3a84332eb933c3f366773575738f9ea5e667efb7b960684d58dfcc9a"


def digest(data):
    return sha256(data).hexdigest()


def checked_fixture(current, mac_cli):
    assert digest(EVIDENCE.read_bytes()) == EVIDENCE_SHA
    with zipfile.ZipFile(EVIDENCE) as evidence:
        report = json.loads(evidence.read("results.json"))
        windows = report["regression"]["windows_cross_build"]
        assert windows["target"] == TARGET and windows["sha256"] == digest(current)
        assert report["macos"]["cli_sha256"] == digest(mac_cli.read_bytes())
        for file, expected in report["source_sha256"].items():
            assert digest((ROOT / file).read_bytes()) == expected, file
        index = evidence.read("exchange/input/input.json")
        fixture = json.loads(index)
        payload = {"input.json": index}
        for name, expected in fixture["input_inventory_sha256"].items():
            data = evidence.read("exchange/input/store/" + name)
            assert digest(data) == expected, name
            payload["source-store/" + name] = data
        for revision in fixture["revisions"]:
            name = revision["path"]
            data = evidence.read("exchange/input/" + name)
            assert len(data) == revision["bytes"] and digest(data) == revision["sha256"]
            payload[name] = data
    return payload, fixture, report["exchange"]["linux"]["compact"]


def verify_on_macos(mac_cli, payload, fixture, expected):
    with tempfile.TemporaryDirectory(prefix="aiarc-ntfs-compaction-kit-") as temporary:
        work = Path(temporary).resolve()
        for name, data in payload.items():
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        source = work / "source-store"
        compacted = work / "compacted-store"
        before = inventory(source)
        assert compact(mac_cli, source, compacted) == expected
        for revision in fixture["revisions"]:
            name = revision["path"]
            assert pull(mac_cli, compacted, work / ("restored-" + name), work / name,
                        manifest=revision["manifest"]) == revision["sha256"]
        assert inventory(source) == before


def main():
    assert __debug__ and sys.platform == "darwin", "package on macOS with assertions enabled"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--current", type=Path, default=ROOT / f"target/{TARGET}/release/aiarc.exe")
    parser.add_argument("--previous-kit", type=Path, default=PREVIOUS_KIT)
    parser.add_argument("--python", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/release/aiarc")
    args = parser.parse_args()
    cli = args.mac_cli.resolve(strict=True)
    current = args.current.read_bytes()
    payload, fixture, expected = checked_fixture(current, cli)
    verify_on_macos(cli, payload, fixture, expected)
    assert digest(args.previous_kit.read_bytes()) == PREVIOUS_KIT_SHA
    with zipfile.ZipFile(args.previous_kit) as previous_kit:
        previous = previous_kit.read("aiarc.exe")
    assert digest(previous) == PREVIOUS_EXE_SHA
    payload.update({"aiarc.exe": current, "previous-aiarc.exe": previous})
    payload.update(embedded_python(args.python))
    for name in ("windows_sync_compaction_probe.py", "sync_compaction.py", "delta_sync.py",
                 "compaction.py", "windows_delta_sync_probe.py"):
        payload[name] = Path(__file__).with_name(name).read_bytes()
    payload["phase3_probe.py"] = (ROOT / "tests/windows/phase3_probe.py").read_bytes()
    manifest = {"schema_version": 1, "target": TARGET, "macos_cli_sha256": digest(cli.read_bytes()),
                "expected_compaction": expected, "reference_evidence_sha256": EVIDENCE_SHA,
                "previous_native_kit_sha256": PREVIOUS_KIT_SHA, "python_distribution_sha256": PYTHON_SHA}
    write_kit(args.run.resolve(), payload, manifest, "sync-compact", "windows_sync_compaction_probe.py")


if __name__ == "__main__":
    main()
