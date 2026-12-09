"""Check a returned native receipt and release the verified Windows-produced history."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from check_return import read_return_files
from phase3_probe import matches_windows_test_address


def check(bundle, kit):
    data = read_return_files(bundle, {"receipt.json": 128 << 10, "run.log": 128 << 10,
                                      "legacy-help.txt": 32 << 10, "windows.aiarc": 2 << 20})
    assert data["run.log"].decode("utf-8-sig").splitlines()[0] == "Probe exit code: 0"
    r = json.loads(data["receipt.json"].decode("utf-8-sig"))
    assert r["job"] == "phase5-native-windows" and r["status"] == "passed"
    with zipfile.ZipFile(kit) as archive:
        manifest = archive.read("manifest.json")
    assert sha256(manifest).hexdigest() == r["manifest_sha256"]
    m = json.loads(manifest)
    env = r["environment"]
    assert env["system"] == "Windows" and not env["wine"] and env["bits"] == 64
    assert (env["process_machine"], env["native_machine"]) == ("0x0000", "0x8664")
    assert matches_windows_test_address(env)
    assert env["drive_type"] == 3 and env["filesystem"] == "NTFS"
    assert r["binaries"] == {name: m["files"][name] for name in ("aiarc.exe", "legacy-aiarc.exe")}
    assert r["golden_basic_sha256"] == m["files"]["basic-0.1.aiarc"]
    assert r["legacy_has_no_snapshot_command"] and b"snapshot" not in data["legacy-help.txt"].lower()
    assert set(r["exchange"]) == set(m["import_producers"]) | {"windows"}
    for producer, result in r["exchange"].items():
        expected = (sha256(data["windows.aiarc"]).hexdigest() if producer == "windows"
                    else m["files"][producer + ".aiarc"])
        assert result["history_sha256"] == expected and result["latest_tree_and_range_matched"]
        assert [c["generation"] for c in result["commits"]] == [1, 2]
        assert [e["generation"] for e in result["compact_exports"]] == [1, 2]
        assert all(e["legacy_full_verified"] and e["format"] == "0.1" and e["matched_files"] == 6
                   for e in result["compact_exports"])
    cut = r["interruption"]
    assert cut["process_exit"] != 0 and 0 < cut["committed_bytes"] + 96 == cut["frame_data_start"]
    assert cut["frame_data_start"] < cut["first_observed_eof"] <= cut["terminated_eof"] < cut["frame_data_end"]
    assert cut["removed_bytes"] == cut["terminated_eof"] - cut["committed_bytes"]
    assert cut["recovered_byte_identical_to_base"] and cut["retry_full_verify_and_extraction"]
    assert cut["clean_sha256"] == cut["retry_sha256"] and cut["retry_commit"]["generation"] == 2
    assert cut["retry_commit"]["appended_data_bytes"] == cut["frame_data_end"] - cut["frame_data_start"]
    return data, r


def main():
    if not __debug__:
        raise RuntimeError("validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="create the Windows-produced history at a new path")
    args = parser.parse_args()
    data, receipt = check(args.returned, args.kit)
    if args.out:
        with args.out.open("xb") as f:
            f.write(data["windows.aiarc"])
    print(json.dumps({"status": "validated", "windows_history_sha256": receipt["exchange"]["windows"]["history_sha256"],
                      "recovered_bytes": receipt["interruption"]["removed_bytes"],
                      "windows_version": receipt["environment"]["version"]}, indent=2))


if __name__ == "__main__":
    main()
