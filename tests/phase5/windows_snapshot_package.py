"""Build an offline, hash-bound native Windows kit from the existing Phase 5 binaries."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import embedded_python, write_kit, PYTHON_SHA, PYTHON_ZIP


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase5-native")
    parser.add_argument("--current", type=Path, default=ROOT / "target/phase5-win-check/x86_64-pc-windows-gnullvm/release/aiarc.exe")
    parser.add_argument("--legacy", type=Path, default=ROOT / ".local-ia/native-kit/bin/aiarc.exe")
    parser.add_argument("--python", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    smoke = json.loads((ROOT / "target/phase5/writer-wine-smoke.json").read_bytes())
    expected = smoke["windows_cli"]["sha256"]
    current = args.current.read_bytes()
    legacy = args.legacy.read_bytes()
    assert sha256(current).hexdigest() == expected
    assert sha256(legacy).hexdigest() == "1aa94e0b0961323b3692025ed901b1d3553c8291c4c004f1132ba37c2ee23250"
    payload = embedded_python(args.python)
    exchange = args.run / "exchange"
    producers = [p for p in ("macos", "linux") if (exchange / (p + ".aiarc")).is_file()]
    assert "macos" in producers
    for producer in producers:
        payload[producer + ".aiarc"] = (exchange / (producer + ".aiarc")).read_bytes()
    for path in (exchange / "reference/windows").rglob("*"):
        if path.is_file():
            payload[path.relative_to(exchange).as_posix()] = path.read_bytes()
    for name in ("basic-0.1.aiarc", "snapshot-0.2.aiarc"):
        payload[name] = (ROOT / "fixtures" / name).read_bytes()
    payload.update({"aiarc.exe": current, "legacy-aiarc.exe": legacy,
                    "reference-manifest.json": (exchange / "reference-manifest.json").read_bytes(),
                    "phase3_probe.py": (ROOT / "tests/windows/phase3_probe.py").read_bytes(),
                    "windows_snapshot_probe.py": Path(__file__).with_name("windows_snapshot_probe.py").read_bytes()})
    manifest = {"schema_version": 1, "target": "x86_64-pc-windows-gnullvm",
                "current_sha256": expected, "legacy_provenance": "Phase 1 native Windows validation kit",
                "cargo_lock_sha256": sha256((ROOT / "Cargo.lock").read_bytes()).hexdigest(),
                "python_distribution_sha256": PYTHON_SHA, "import_producers": producers}
    write_kit(args.run, payload, manifest, "snapshot", "windows_snapshot_probe.py")


if __name__ == "__main__":
    main()
