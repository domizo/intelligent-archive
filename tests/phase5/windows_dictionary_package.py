"""Package the native Windows dictionary probe and pinned, synthetic inputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys
import tempfile
import zipfile

from windows_dictionary_probe import MAC_FILES, VECTOR_FILES
from windows_snapshot_probe import run

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import PYTHON_SHA, PYTHON_ZIP, embedded_python, write_kit  # noqa: E402

VECTOR_SHA256 = "4d92a5cbb68d99a853617655f5345a8d622d32f49eb5465b9591989776058edc"
LEGACY_SHA256 = "1aa94e0b0961323b3692025ed901b1d3553c8291c4c004f1132ba37c2ee23250"
EVIDENCE_SHA256 = "a990fbab5df3c2247486d0abcac77c838d660f6208a12cc2d06b2d9e04b199bc"
FOOTER = struct.Struct("<8sHHIQQQQ32s16s")
SECTION = struct.Struct("<IIQQ32s8s")
TARGET = "x86_64-pc-windows-gnullvm"


def dictionary_bytes(vector):
    assert sha256(vector).hexdigest() == VECTOR_SHA256, "unexpected fixed vector"
    offset, length = FOOTER.unpack_from(vector, len(vector) - FOOTER.size)[4:6]
    records = SECTION.iter_unpack(vector[offset + 8:offset + length])
    dictionary, = [vector[start:start + size] for tag, flags, start, size, _, _ in records
                   if (tag, flags) == (0x400, 1)]
    assert len(dictionary) == 4096
    return dictionary


def assert_unchanged_inputs(evidence):
    """Bind the packaged executable to the cross-build's recorded source."""
    assert sha256(evidence.read_bytes()).hexdigest() == EVIDENCE_SHA256
    with zipfile.ZipFile(evidence) as archive:
        recorded = archive.read("SOURCE_SHA256SUMS").decode().splitlines()
        exe = json.loads(archive.read("windows/wine-smoke.json"))["executable"]
    for entry in recorded:
        expected, name = entry.split("  ", 1)
        assert sha256((ROOT / name).read_bytes()).hexdigest() == expected, name
    assert exe["target"] == TARGET and exe["format"] == "PE32+ console x86-64"
    return exe["sha256"]


def pinned_payload(args):
    current = args.current.read_bytes()
    old = args.legacy.read_bytes()
    expected = assert_unchanged_inputs(ROOT / "docs/internal/evidence/phase5-dictionary-2026-12-08.zip")
    assert sha256(current).hexdigest() == expected and sha256(old).hexdigest() == LEGACY_SHA256
    fixtures = ROOT / "fixtures"
    vector = fixtures / "dictionary-0.1.aiarc"
    dictionary = dictionary_bytes(vector.read_bytes())
    mac_cli = args.mac_cli.resolve()
    assert sys.platform == "darwin", "run packaging on the Mac producer"
    run(mac_cli, "verify", vector, "--full")
    for name, payload in VECTOR_FILES.items():
        assert run(mac_cli, "read", vector, "--path", name) == payload
    with tempfile.TemporaryDirectory(prefix="dictionary-pack-", dir=args.run) as temporary:
        work = Path(temporary)
        source = work / "source"
        source.mkdir()
        for name, payload in MAC_FILES.items():
            (source / name).write_bytes(payload)
        archive, trained = work / "macos.aiarc", work / "corpus.zdict"
        trained.write_bytes(dictionary)
        run(mac_cli, "pack", source, "--output", archive, "--dictionary", trained)
        run(mac_cli, "verify", archive, "--full")
        stats = json.loads(run(mac_cli, "inspect", archive, "--json"))
        assert stats["zstd_dictionary_chunks"] == 2
        macos = archive.read_bytes()
    return {
        "aiarc.exe": current, "legacy-aiarc.exe": old, "corpus.zdict": dictionary,
        "macos.aiarc": macos, "dictionary-0.1.aiarc": vector.read_bytes(),
        "basic-0.1.aiarc": (fixtures / "basic-0.1.aiarc").read_bytes(),
    }


def main():
    assert __debug__, "packaging requires Python assertions"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase5-dictionary-native")
    parser.add_argument("--current", type=Path, default=ROOT /
                        f"target/phase5-dictionary/windows-build/{TARGET}/release/aiarc.exe")
    parser.add_argument("--legacy", type=Path, default=ROOT / ".local-ia/native-kit/bin/aiarc.exe")
    parser.add_argument("--python", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/release/aiarc")
    args = parser.parse_args()
    args.run = args.run.resolve()
    args.run.mkdir(parents=True, exist_ok=True)
    payload = pinned_payload(args)
    payload.update(embedded_python(args.python))
    for script in ("windows_dictionary_probe.py", "windows_snapshot_probe.py"):
        payload[script] = Path(__file__).with_name(script).read_bytes()
    payload["phase3_probe.py"] = (ROOT / "tests/windows/phase3_probe.py").read_bytes()
    manifest = {
        "schema_version": 1, "target": TARGET,
        "legacy_source": "Phase 1 native Windows validation kit",
        "macos_cli_sha256": sha256(args.mac_cli.read_bytes()).hexdigest(),
        "cargo_lock_sha256": sha256((ROOT / "Cargo.lock").read_bytes()).hexdigest(),
        "python_distribution_sha256": PYTHON_SHA,
    }
    write_kit(args.run, payload, manifest, "dictionary", "windows_dictionary_probe.py")


if __name__ == "__main__":
    main()
