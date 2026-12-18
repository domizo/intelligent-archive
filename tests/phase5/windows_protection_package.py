"""Package existing native CLIs, test-only fixtures and a hash-bound, offline Windows launcher."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import embedded_python, write_kit, PYTHON_SHA, PYTHON_ZIP


def main():
    if not __debug__:
        raise RuntimeError("packaging requires unoptimized Python")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase5-protection")
    parser.add_argument("--current", type=Path, default=ROOT / "target/phase5-win-check/x86_64-pc-windows-gnullvm/release/aiarc.exe")
    parser.add_argument("--legacy", type=Path, default=ROOT / ".local-ia/native-kit/bin/aiarc.exe")
    parser.add_argument("--python", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    evidence = ROOT / "docs/internal/evidence/phase5-protection-2026-12-08.zip"
    assert sha256(evidence.read_bytes()).hexdigest() == "abfd34740d354c1c068422f7f46ee50c3242afd496e10b6ce9fe8993d75f4573"
    with zipfile.ZipFile(evidence) as z:
        summary = json.loads(z.read("summary.json"))
    for name, value in summary["source_sha256"].items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == value
    payload = embedded_python(args.python)
    payload.update({"aiarc.exe": args.current.read_bytes(), "legacy-aiarc.exe": args.legacy.read_bytes()})
    assert sha256(payload["aiarc.exe"]).hexdigest() == summary["windows_x64_cross_binary_sha256"]
    assert sha256(payload["legacy-aiarc.exe"]).hexdigest() == "1aa94e0b0961323b3692025ed901b1d3553c8291c4c004f1132ba37c2ee23250"
    exchange = args.run / "exchange"
    mac_send = json.loads((exchange / "macos-send.json").read_bytes())
    for name in ("macos.sealed.aiarc", "macos.sig", "macos.pub"):
        payload[name] = (exchange / name).read_bytes()
        assert sha256(payload[name]).hexdigest() == mac_send["artifacts_sha256"][name]
    # macOS independently generated/trusted test pin, fixed outside the returned Windows bundle.
    assert sha256(payload["macos.pub"]).hexdigest() == "68ef041c46ac5373ee721365f3378348904f81b7aa9c2739514796b0921796ef"
    old = ROOT / "target/phase5-native/exchange"
    payload["windows-source.aiarc"] = (old / "windows.aiarc").read_bytes()
    payload["reference-manifest.json"] = (old / "reference-manifest.json").read_bytes()
    assert sha256(payload["windows-source.aiarc"]).hexdigest() == "1ba52a7770e00c2478f5a30fd4fd878b56c4b1d906159272a777c282c71d6bbf"
    for name in ("basic-0.1.aiarc", "snapshot-0.2.aiarc", "protection-0.3-basic.aiarc",
                 "protection-v1-test.pub", "protection-v1-test.sig"):
        payload["fixtures/" + name] = (ROOT / "fixtures" / name).read_bytes()
    for name in ("windows_protection_probe.py", "windows_snapshot_probe.py", "windows_protection_fs.py"):
        payload[name] = Path(__file__).with_name(name).read_bytes()
    payload["phase3_probe.py"] = (ROOT / "tests/windows/phase3_probe.py").read_bytes()
    manifest = {"schema_version": 1, "target": "x86_64-pc-windows-gnullvm",
                "legacy_source": "Phase 1 native Windows validation kit",
                "macos_public_key_sha256": mac_send["artifacts_sha256"]["macos.pub"],
                "source_sha256": summary["source_sha256"],
                "python_distribution_sha256": PYTHON_SHA}
    write_kit(args.run, payload, manifest, "protection", "windows_protection_probe.py")


if __name__ == "__main__":
    main()
