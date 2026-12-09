"""Validate the native Windows receipt and re-check the returned original bytes on macOS."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import zipfile

from windows_dictionary_probe import ASSETS, CHECKS, MAC_FILES, VECTOR_FILES, validate_archive, windows_originals
import windows_snapshot_probe

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from check_return import read_return_files  # noqa: E402
from phase3_probe import matches_windows_test_address  # noqa: E402


def check(returned, kit):
    # Reuse the bounded read-only ZIP reader. Failure receipts also need to be readable
    # when the probe stopped before producing the Windows archive.
    controls = {"receipt.json": 128 << 10, "run.log": 128 << 10}
    control = read_return_files(returned, controls)
    remote = json.loads(control["receipt.json"].decode("utf-8-sig"))
    exit_line = control["run.log"].decode("utf-8-sig").splitlines()[0]
    if remote["status"] != "passed" or exit_line != "Probe exit code: 0":
        raise ValueError((exit_line, remote.get("checks"), remote.get("error")))
    content = read_return_files(returned, {**controls, "windows.aiarc": 2 << 20})
    assert all(content[name] == control[name] for name in controls)
    with zipfile.ZipFile(kit) as archive:
        manifest = archive.read("manifest.json")
    m = json.loads(manifest)
    assert remote["schema_version"] == 1 and remote["job"] == "phase5-dictionary-native"
    assert remote["manifest_sha256"] == sha256(manifest).hexdigest()
    assert remote["checks"] == list(CHECKS)
    env = remote["environment"]
    assert env["system"] == "Windows" and env["bits"] == 64 and env["wine"] is False
    assert (env["process_machine"], env["native_machine"]) == ("0x0000", "0x8664")
    assert matches_windows_test_address(env)
    assert (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert remote["binaries"] == {name: m["files"][name] for name in ASSETS}
    assert remote["legacy"] == {"known_basic": True, "unused_dictionary_byte_identical": True,
                                "dictionary_rejection_code": 4}
    assert remote["existing_output"] == {"pack_code": 7, "extract_code": 7, "untouched": True}
    assert remote["dictionary_integrity"] == {"full_code": 3, "target_read_code": 3, "extract_code": 3,
                                              "ordinary_raw_read_preserved": True, "unpublished": True}
    rows = {
        "fixed": (m["files"]["dictionary-0.1.aiarc"], len(VECTOR_FILES)),
        "macos": (m["files"]["macos.aiarc"], len(MAC_FILES)),
        "windows": (sha256(content["windows.aiarc"]).hexdigest(), len(windows_originals())),
    }
    assert set(remote["exchange"]) == set(rows)
    for name, (digest, count) in rows.items():
        info = remote["exchange"][name]
        assert info["sha256"] == digest and info["originals_matched"] == count
        assert info["dictionary_chunks"] == 2
        assert info["full_verified"] is True and info["range_matched"] is True
        if name == "windows":
            assert info["archive_bytes"] == len(content["windows.aiarc"])
    return remote, content["windows.aiarc"]


def main():
    assert __debug__, "validation requires Python assertions"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, default=ROOT /
                        "target/phase5-dictionary-native/windows-kit/dictionary-kit.zip")
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/release/aiarc")
    parser.add_argument("--json", type=Path, help="write the verified receipt at a new path")
    args = parser.parse_args()
    assert sys.platform == "darwin", "run this receiver on macOS"
    remote, windows_bytes = check(args.returned, args.kit)
    mac_cli = args.mac_cli.resolve()
    with tempfile.TemporaryDirectory(prefix="windows-dictionary-return-") as temporary:
        directory = Path(temporary).resolve()
        archive = directory / "windows.aiarc"
        archive.write_bytes(windows_bytes)
        inbound = validate_archive(vars(windows_snapshot_probe), mac_cli, archive, windows_originals(),
                                   directory / "restored")
    assert inbound == remote["exchange"]["windows"]
    result = {
        "schema_version": 1, "status": "validated",
        "windows_native_receipt": remote,
        "windows_to_macos": inbound,
        "macos_cli_sha256": sha256(mac_cli.read_bytes()).hexdigest(),
    }
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as receipt:
            receipt.write(output)
    print(output, end="")


if __name__ == "__main__":
    main()
