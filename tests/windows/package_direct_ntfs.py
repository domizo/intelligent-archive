"""Package the existing release CLI and Rust test executables for native NTFS validation."""
import argparse
import json
from pathlib import Path

from phase3_package import ROOT, PYTHON_SHA, PYTHON_ZIP, embedded_python, write_kit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("cargo_json", type=Path, help="--message-format json from release cross-build of the two tests")
    parser.add_argument("--run", type=Path, default=ROOT / "target/ai-direct/windows")
    args = parser.parse_args()
    suites = {
        "access": ["golden_basic_bootstrap_then_budgeted_exact_read", "direct_utf8_windows_preserve_bytes_and_make_progress"],
        "direct_search": ["explicit_private_index_is_bound_to_the_archive_and_queries_read_no_original_data",
                          "overlapping_index_segments_report_one_hit_and_read_meter_can_veto_open"],
    }
    payload = {"aiarc.exe": args.cli.read_bytes()}
    for line in args.cargo_json.read_text().splitlines():
        item = json.loads(line)
        if item.get("reason") == "compiler-artifact" and item["profile"]["test"] and item.get("executable"):
            path, name = Path(item["executable"]), item["target"]["name"]
            if name in suites:
                payload[name + ".exe"] = path.read_bytes()
    for name in ("access.exe", "direct_search.exe", "aiarc.exe"):
        exe = payload[name]
        offset = int.from_bytes(exe[60:64], "little")
        if exe[:2] != b"MZ" or exe[offset:offset+6] != b"PE\0\0\x64\x86":
            raise ValueError("Expected Windows x64 PE: " + name)
    for name in ["basic-0.1.aiarc", "intelligence-1.aiarc"]:
        payload[name] = (ROOT / "fixtures" / name).read_bytes()
    for name in ["direct_access.py", "direct_ntfs_probe.py"]:
        payload[name] = Path(__file__).with_name(name).read_bytes()
    payload["stdio.py"] = (ROOT / "crates/aiarc-mcp/tests/stdio.py").read_bytes()
    payload.update(embedded_python(ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP))
    write_kit(args.run, payload, {"schema_version": 1, "required_tests": suites,
                                  "target": "x86_64-pc-windows-gnullvm", "embedded_python_sha256": PYTHON_SHA},
              "direct-ntfs", "direct_ntfs_probe.py")


if __name__ == "__main__":
    main()
