"""Validate the returned NTFS evidence and replay the Mac-built fixture on macOS."""

import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import zipfile

from protected_search import isolated_index_block
from protection import protect
from protection_vector import BLOCK_BYTES, HEADER, ROOT, TAG_BYTES
from windows_delta_sync_return import matches_windows_test_address, read_member, read_regular


SEALED = "macos.sealed.aiarc"
DAMAGED = "macos.damaged-index.aiarc"
REFERENCE = "macos-reference.json"
FIXTURES = (SEALED, DAMAGED, REFERENCE)
KIT_LIMITS = {SEALED: 4 << 20, DAMAGED: 4 << 20, REFERENCE: 192 << 10,
              "aiarc.exe": 16 << 20, "phase3_probe.py": 128 << 10,
              "windows_protected_search_probe.py": 128 << 10, "manifest.json": 128 << 10}
QUERIES = {"english": ("galaxy", "fts5_unicode61", "docs/galaxy.md"),
           "japanese": ("銀河観測", "fts5_trigram", "docs/銀河観測.json")}
REJECTIONS = ("wrong-passphrase", "tampered-fulltext", "tampered-fallback", "tampered-auto")
CHECKS = ("english-fulltext", "japanese-fulltext", "original-locators", "wrong-passphrase",
          "tampered-index", "metadata-and-read-only")
LIMITS = {"receipt.json": 128 << 10, "run.log": 128 << 10, "metadata-damaged.json": 96 << 10,
          **{f"{language}.json": 96 << 10 for language in QUERIES},
          **{f"{language}-locator.bin": 64 << 10 for language in QUERIES},
          **{f"{case}.json": 8 << 10 for case in REJECTIONS}}
TARGET = "x86_64-pc-windows-gnullvm"
HASH = re.compile(r"[0-9a-f]{64}")
PYTHON_MEMBER = re.compile(r"python/[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}")
AUTH_FAILURE = {"schema_version": 1,
                "error": {"code": 3, "message": "invalid archive: encrypted block authentication failed"}}


def digest(data):
    return sha256(data).hexdigest()


def returned_files(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        paths = [entry.orig_filename.replace("\\", "/") for entry in entries]
        expected = {f"results/{name}" for name in LIMITS}
        if len(paths) != len(expected) or set(paths) != expected:
            raise ValueError("unexpected paths or duplicate files in native return ZIP")
        names = [path.removeprefix("results/") for path in paths]
        return {name: read_member(bundle, entry, LIMITS[name])
                for name, entry in zip(names, entries, strict=True)}


def kit_files(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = {entry.orig_filename.casefold() for entry in entries}
        if len(entries) > 64 or len(names) != len(entries) or sum(e.file_size for e in entries) > 64 << 20:
            raise ValueError("unexpected kit inventory or uncompressed size")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), KIT_LIMITS["manifest.json"])
        meta = json.loads(manifest)
        assert (meta["schema_version"], meta["target"]) == (1, TARGET)
        hashes = meta["files"]
        assert {entry.orig_filename for entry in entries} == {"manifest.json", *hashes}
        assert set(KIT_LIMITS) <= {"manifest.json", *hashes}
        assert "python/python.exe" in hashes and all(HASH.fullmatch(value) for value in hashes.values())
        preserved = {}
        for entry in entries:
            name = entry.orig_filename
            if name == "manifest.json":
                continue
            limit = KIT_LIMITS.get(name)
            if limit is None:
                if not PYTHON_MEMBER.fullmatch(name):
                    raise ValueError(f"unexpected kit path: {name!r}")
                limit = 16 << 20
            data = read_member(bundle, entry, limit)
            assert digest(data) == hashes[name], f"kit SHA-256 differs: {name}"
            if name in FIXTURES:
                preserved[name] = data
        return manifest, meta, preserved


def verify_receipt(files, manifest, meta):
    receipt = json.loads(files["receipt.json"].decode("utf-8-sig"))
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("status"), receipt.get("checks"), receipt.get("error")))
    assert (receipt["schema_version"], receipt["job"]) == (1, "phase5-protected-search-native")
    assert receipt["manifest_sha256"] == digest(manifest)
    assert receipt["binaries"] == {"aiarc.exe": meta["files"]["aiarc.exe"]}
    assert receipt["fixtures"] == {name: meta["files"][name] for name in FIXTURES}
    env = receipt["environment"]
    assert (env["system"], env["machine"].upper(), env["bits"], env["process_machine"],
            env["native_machine"]) == ("Windows", "AMD64", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert datetime.fromisoformat(receipt["finished_utc"]).utcoffset() == timedelta(), "timestamp must be UTC"
    assert receipt["checks"] == list(CHECKS)
    for proof in ("metadata_without_index_io", "inputs_unchanged", "no_plaintext_files_remaining"):
        assert receipt[proof] is True, proof
    return receipt


def replay(cli, work, files, fixtures, receipt):
    reference = json.loads(fixtures[REFERENCE])
    assert reference["schema_version"] == 1 and reference["queries"].keys() == QUERIES.keys()
    assert receipt["queries"].keys() == QUERIES.keys() and receipt["rejected"].keys() == set(REJECTIONS)
    sealed, damaged, plain = (work / name for name in (SEALED, DAMAGED, "synthetic-indexed.aiarc"))
    for path in (sealed, damaged):
        path.write_bytes(fixtures[path.name])
    # Decrypt only the intact synthetic Mac fixture into the temporary local directory.
    protect(cli, "decrypt", sealed, "--output", plain)
    block, size = isolated_index_block(read_regular(plain, KIT_LIMITS[SEALED]))
    tag = HEADER.size + block * (BLOCK_BYTES + TAG_BYTES) + BLOCK_BYTES
    valid = fixtures[SEALED]
    assert fixtures[DAMAGED] == valid[:tag] + bytes([valid[tag] ^ 1]) + valid[tag + 1:]
    tamper = {"index_bytes": size, "block": block, "tag_offset": tag}
    assert tamper == receipt["tamper"]
    assert (size, block, tag) == (reference["index_bytes"], reference["tampered_block"],
                                  reference["tampered_tag_offset"])

    for language, (query, route, path) in QUERIES.items():
        original = protect(cli, "read", sealed, "--path", path).stdout
        mac = json.loads(protect(cli, "search", sealed, query, "--mode", "fulltext", "--json").stdout)
        returned = json.loads(files[f"{language}.json"])
        expected = reference["queries"][language]
        assert expected["query"] == query and returned == mac == expected["expected"]
        assert returned["mode"] == "fulltext" and returned["route"] == [route] and returned["index_status"] == "ready"
        hit, = returned["results"]
        assert hit["path"] == path and hit["is_derived"] is True
        locator = hit["locator"]
        start, end = locator["start"], locator["end"]
        assert locator["type"] == "byte_range" and type(start) is type(end) is int and 0 <= start < end <= len(original)
        returned_range = files[f"{language}-locator.bin"]
        assert returned_range == original[start:end] == hit["text"].encode()
        assert query.encode() in returned_range
        assert (digest(original), len(original), digest(returned_range)) == (
            expected["original_sha256"], expected["original_bytes"], expected["locator_sha256"])
        assert receipt["queries"][language] == {
            "route": [route], "path": path, "locator": locator,
            "range_sha256": digest(returned_range), "range_bytes": len(returned_range),
            "original_sha256": digest(original), "original_bytes": len(original),
        }

    negative = (
        ("wrong-passphrase", sealed, ("--mode", "fulltext"), {"password": b"wrong synthetic passphrase\n"}),
        ("tampered-fulltext", damaged, ("--mode", "fulltext"), {}),
        ("tampered-fallback", damaged, ("--mode", "fulltext", "--allow-fallback"), {}),
        ("tampered-auto", damaged, ("--mode", "auto"), {}),
    )
    for case, archive, options, password in negative:
        diagnostic = files[f"{case}.json"]
        assert json.loads(diagnostic) == AUTH_FAILURE, case
        assert receipt["rejected"][case] == {"exit_code": 3, "stdout_bytes": 0,
                                             "stderr_sha256": digest(diagnostic)}, case
        mac_error = protect(cli, "search", archive, "galaxy", "--json", *options, code=3, **password)
        assert not mac_error.stdout and json.loads(mac_error.stderr) == json.loads(diagnostic), case
    mac_metadata = json.loads(protect(cli, "search", damaged, "galaxy", "--mode", "metadata", "--json").stdout)
    assert json.loads(files["metadata-damaged.json"]) == mac_metadata == reference["metadata"]
    assert mac_metadata["route"] == ["metadata"] and mac_metadata["index_status"] == "not_loaded"
    assert mac_metadata["results"][0]["path"] == QUERIES["english"][2]
    return {"locators_match_original_bytes": len(QUERIES), "matches_macos_search": len(QUERIES),
            "authentication_failures_verified": len(REJECTIONS), "index_tag_only_changed": True,
            "metadata_without_reading_tampered_index": True}


def check(returned, kit, cli):
    if not __debug__ or sys.platform != "darwin":
        raise RuntimeError("run on macOS with Python assertions enabled")
    raw = read_regular(returned, 2 << 20)
    media = read_regular(kit, 32 << 20)
    files = returned_files(raw)
    manifest, meta, fixtures = kit_files(media)
    receipt = verify_receipt(files, manifest, meta)
    mac_sha = digest(read_regular(cli, 64 << 20))
    assert mac_sha == meta["macos_cli_sha256"], "macOS CLI differs from producer"
    with tempfile.TemporaryDirectory(prefix="aiarc-ntfs-search-return-") as temp:
        replayed = replay(cli, Path(temp).resolve(), files, fixtures, receipt)
    return {"schema_version": 1, "status": "validated", "return_sha256": digest(raw),
            "kit_sha256": digest(media), "macos_cli_sha256": mac_sha,
            "windows_receipt_sha256": digest(files["receipt.json"]),
            "artifacts_sha256": {name: digest(data) for name, data in files.items()},
            "windows_native_receipt": receipt, "macos_reference_replay": replayed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/phase5-closeout/aiarc-all-features")
    parser.add_argument("--json", type=Path, help="write verified results at a new path")
    args = parser.parse_args()
    result = check(args.returned, args.kit, args.mac_cli.resolve(strict=True))
    content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(content)
    print(content, end="")


if __name__ == "__main__":
    main()
