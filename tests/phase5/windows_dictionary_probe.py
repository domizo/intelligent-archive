"""Run offline dictionary-archive checks on the designated fixed NTFS host."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import runpy
import shutil
import tempfile
import traceback


VECTOR_FILES = {
    "dict-a.py": b"def transform_4(value):\n    return value + 4\n" * 5,
    "dict-b.py": b"def transform_6(value):\n    return value + 6\n" * 7,
    "plain.txt": b"standard independent Zstd frame\n" * 8,
    "raw.bin": bytes.fromhex("00 21 49 f1 b5 63"),
}
MAC_FILES = {name: payload for name, payload in VECTOR_FILES.items() if name != "plain.txt"}
ASSETS = ("aiarc.exe", "legacy-aiarc.exe")
CHECKS = (
    "independent-fixed-vector",
    "macos-native-exchange-inbound",
    "old-cli-compatibility",
    "windows-native-writer",
    "archive-and-extract-output-collisions",
    "dictionary-integrity-and-unpublished-output",
)


def windows_originals():
    # Put 20 distinct chunks between the original and its duplicate to evict the writer's cache.
    rng = random.Random(8299)
    return {
        **VECTOR_FILES,
        **{f"m{index:02}.bin": rng.randbytes(512) for index in range(20)},
        "z-duplicate.py": VECTOR_FILES["dict-a.py"],
    }


def match_tree(root, expected):
    actual = {item.relative_to(root).as_posix(): item.read_bytes() for item in root.rglob("*")
              if item.is_file()}
    assert actual == expected, "extracted files differ from synthetic originals"


def validate_archive(helpers, cli, archive, files, out):
    run, get, full, digest = (helpers[name] for name in ("run", "get", "full", "digest"))
    full(cli, archive)
    run(cli, "extract", archive, "--output", out)
    match_tree(out, files)
    assert run(cli, "read", archive, "--path", "dict-b.py", "--offset", "7", "--length", "29") == (
        files["dict-b.py"][7:36])
    info = get(cli, "inspect", archive)
    assert info["has_zstd_dictionary"] is True and info["zstd_dictionary_chunks"] == 2
    return {
        "sha256": digest(archive), "archive_bytes": archive.stat().st_size,
        "originals_matched": len(files), "full_verified": True, "range_matched": True,
        "dictionary_chunks": info["zstd_dictionary_chunks"],
    }


def verify(kit, work, results, receipt, helpers):
    run, get, full, digest = (helpers[name] for name in ("run", "get", "full", "digest"))
    cli, old = (kit / name for name in ASSETS)
    fixed = kit / "dictionary-0.1.aiarc"
    mac = kit / "macos.aiarc"
    basic = kit / "basic-0.1.aiarc"
    dictionary = kit / "corpus.zdict"
    checks = receipt["checks"]
    assert b"--dictionary" in run(cli, "pack", "--help")
    assert b"--dictionary" not in run(old, "pack", "--help")
    records = receipt["exchange"] = {}
    records["fixed"] = validate_archive(helpers, cli, fixed, VECTOR_FILES, work / "fixed-restored")
    info = get(cli, "inspect", fixed)
    assert (info["raw_chunks"], info["zstd_chunks"]) == (1, 1)
    checks.append(CHECKS[0])

    records["macos"] = validate_archive(helpers, cli, mac, MAC_FILES, work / "macos-restored")
    checks.append(CHECKS[1])

    full(old, basic)
    assert run(old, "read", basic, "--path", "docs/a.txt") == b"hello\n"
    run(old, "verify", fixed, "--structure", code=4)
    run(old, "verify", mac, "--structure", code=4)
    tiny = work / "tiny"
    tiny.mkdir()
    (tiny / "x").write_bytes(b"x")
    plain, unused = work / "basic-tiny.aiarc", work / "unused-dictionary.aiarc"
    run(cli, "pack", tiny, "--output", plain)
    run(cli, "pack", tiny, "--output", unused, "--dictionary", dictionary)
    assert plain.read_bytes() == unused.read_bytes()
    full(old, unused)
    assert run(old, "read", unused, "--path", "x") == b"x"
    receipt["legacy"] = {"known_basic": True, "unused_dictionary_byte_identical": True,
                         "dictionary_rejection_code": 4}
    checks.append(CHECKS[2])

    source = work / "source"
    source.mkdir()
    originals = windows_originals()
    for name, payload in originals.items():
        (source / name).write_bytes(payload)
    windows = work / "windows.aiarc"
    run(cli, "pack", source, "--output", windows, "--dictionary", dictionary)
    records["windows"] = validate_archive(helpers, cli, windows, originals, work / "windows-restored")
    run(old, "verify", windows, "--structure", code=4)
    with windows.open("rb") as payload, (results / "windows.aiarc").open("xb") as artifact:
        shutil.copyfileobj(payload, artifact)
    checks.append(CHECKS[3])

    prior_files = sorted(path.name for path in work.iterdir())
    windows_hash = digest(windows)
    run(cli, "pack", source, "--output", windows, "--dictionary", dictionary, code=7)
    assert digest(windows) == windows_hash
    already = work / "windows-restored"
    run(cli, "extract", windows, "--output", already, code=7)
    match_tree(already, originals)
    assert sorted(path.name for path in work.iterdir()) == prior_files
    receipt["existing_output"] = {"pack_code": 7, "extract_code": 7, "untouched": True}
    checks.append(CHECKS[4])

    damaged = work / "dictionary-digest-mismatch.aiarc"
    contents = fixed.read_bytes()
    dictionary_bytes = dictionary.read_bytes()
    start = contents.index(dictionary_bytes)
    assert contents.count(dictionary_bytes) == 1
    bad_offset = start + len(dictionary_bytes) - 1
    changed = contents[:bad_offset] + bytes([contents[bad_offset] ^ 1]) + contents[bad_offset + 1:]
    damaged.write_bytes(changed)
    run(cli, "verify", damaged, "--structure")
    run(cli, "verify", damaged, "--full", code=3)
    assert run(cli, "read", damaged, "--path", "raw.bin") == VECTOR_FILES["raw.bin"]
    run(cli, "read", damaged, "--path", "dict-a.py", code=3)
    absent = work / "integrity-extract"
    run(cli, "extract", damaged, "--output", absent, code=3)
    assert not absent.exists()
    receipt["dictionary_integrity"] = {"full_code": 3, "target_read_code": 3, "extract_code": 3,
                                       "ordinary_raw_read_preserved": True, "unpublished": True}
    checks.append(CHECKS[5])


def main():
    assert __debug__, "validation requires Python assertions"
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": "phase5-dictionary-native", "status": "failed",
               "checks": []}
    try:
        helpers = runpy.run_path(str(kit / "windows_snapshot_probe.py"))
        digest = helpers["digest"]
        receipt["manifest_sha256"] = digest(kit / "manifest.json")
        manifest = json.loads((kit / "manifest.json").read_bytes())
        for path, expected in manifest["files"].items():
            assert digest(kit / path) == expected, path
        host = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](kit, False)
        assert (host["filesystem"], host["drive_type"]) == ("NTFS", 3), host
        receipt.update(environment=host, binaries={name: digest(kit / name) for name in ASSETS})
        with tempfile.TemporaryDirectory(prefix="dictionary-native-", dir=kit) as temporary:
            verify(kit, Path(temporary), results, receipt, helpers)
        receipt["status"] = "passed"
        print(f"{len(receipt['checks'])} Windows native dictionary checks passed")
    except Exception:
        receipt["error"] = traceback.format_exc()
        raise
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as log:
            json.dump(receipt, log, ensure_ascii=False, indent=2)
            log.write("\n")


if __name__ == "__main__":
    main()
