"""Validate the frozen Windows candidate's NTFS receipt without extracting the ZIP."""

import argparse
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sys
import tempfile
import zipfile

from protection import invoke, protect
from windows_candidate_ntfs_package import (
    DECRYPT_REFERENCE,
    FROZEN_BUILD_SHA,
    FROZEN_MASTER_SHA,
    JOB,
    WINDOWS_CLI_SHA,
    frozen_candidate,
)
from windows_decrypt_interrupt_return import INHERITED_FILE_ACL, PRIVATE_DIRECTORY_ACL
from windows_delta_sync_return import matches_kit_input, matches_windows_test_address, read_member, read_regular
from windows_protected_search_return import HASH, PYTHON_MEMBER, QUERIES, ROOT, TARGET, digest
from windows_release_security_return import (
    CHECKS as HISTORICAL_CHECKS,
    FIXTURE_EVIDENCE,
    FIXTURE_SHA256,
    FIXTURES,
    INVALID_REQUESTS,
    PYTHON_SHA256,
    REFERENCE,
    SEALED,
    SHARING,
    load_json,
    read_evidence,
    replay,
    returned_files,
)


MACOS_CLI = "builds/macos-arm64/aiarc"
MACOS_CLI_SHA256 = "8d151abe525cc1e6bf630137b699848f3983fd00b3a0960ed465fe9c3730ef1b"
PROBES = {
    "windows_candidate_ntfs_probe.py": ROOT / "tests/phase5/windows_candidate_ntfs_probe.py",
    "windows_release_security_probe.py": ROOT / "tests/phase5/windows_release_security_probe.py",
    "windows_protection_fs.py": ROOT / "tests/phase5/windows_protection_fs.py",
    "phase3_probe.py": ROOT / "tests/windows/phase3_probe.py",
}
KIT_LIMITS = {
    SEALED: 4 << 20,
    REFERENCE: 192 << 10,
    "aiarc.exe": 16 << 20,
    **dict.fromkeys(PROBES, 128 << 10),
}
CHECKS = HISTORICAL_CHECKS[:-1] + [
    "decryption-full", "decrypted-source-locators", "decryption-existing-output", HISTORICAL_CHECKS[-1],
]


def kit_files(raw, fixtures, frozen):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = {entry.orig_filename.casefold() for entry in entries}
        if len(entries) > 64 or len(names) != len(entries) or sum(e.file_size for e in entries) > 64 << 20:
            raise ValueError("unexpected kit inventory or uncompressed size")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), 128 << 10)
        meta = load_json(manifest)
        assert (meta["schema_version"], meta["target"]) == (1, TARGET)
        assert meta["frozen_master_sha256"] == FROZEN_MASTER_SHA
        assert meta["frozen_build_sha256"] == FROZEN_BUILD_SHA
        assert meta["fixture_evidence_sha256"] == FIXTURE_SHA256
        assert meta["python_distribution_sha256"] == PYTHON_SHA256
        assert meta["decrypt_reference"] == DECRYPT_REFERENCE, "unexpected Mac decryption reference"
        hashes = meta["files"]
        assert {entry.orig_filename for entry in entries} == {"manifest.json", *hashes}
        assert KIT_LIMITS.keys() <= hashes.keys() and "python/python.exe" in hashes
        assert all(HASH.fullmatch(value) for value in hashes.values())
        assert meta["windows_cli_sha256"] == hashes["aiarc.exe"] == WINDOWS_CLI_SHA
        expected = {**fixtures, "aiarc.exe": frozen}
        expected.update({name: read_regular(path, KIT_LIMITS[name]) for name, path in PROBES.items()})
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
            if name in expected:
                assert matches_kit_input(name, data, expected[name]), f"kit content differs from the fixed input: {name}"
    return manifest, meta


def verify_receipt(files, manifest, meta, reference):
    receipt = load_json(files["receipt.json"])
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("status"), receipt.get("failed_stage"),
                          receipt.get("error_type"), receipt.get("error_location"), receipt.get("checks")))
    assert (receipt["schema_version"], receipt["job"]) == (1, JOB)
    assert receipt["manifest_sha256"] == digest(manifest)
    assert receipt["binaries"] == {"aiarc.exe": WINDOWS_CLI_SHA}
    assert receipt["fixtures"] == {name: meta["files"][name] for name in FIXTURES}
    env = receipt["environment"]
    assert (env["system"], env["machine"].upper(), env["bits"], env["process_machine"],
            env["native_machine"]) == ("Windows", "AMD64", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert datetime.fromisoformat(receipt["finished_utc"]).utcoffset() == timedelta(), "timestamp must be UTC"
    assert receipt["checks"] == CHECKS and receipt["inputs_unchanged"] is True
    assert receipt["private_workspace_removed"] is True and receipt["workspace_acl"] == PRIVATE_DIRECTORY_ACL
    sharing = receipt["sharing"]
    assert sharing == SHARING and sharing["concurrent_match"] is True and sharing["holder_match"] is True
    assert all(type(code) is int for stage in ("baseline", "active", "released", "preexisting")
               for code in sharing[stage].values())
    assert receipt["preflight"].keys() == INVALID_REQUESTS.keys()
    for name, (_, _, code, message) in INVALID_REQUESTS.items():
        diagnostic = {"schema_version": 1, "error": {"code": code, "message": message}}
        result = receipt["preflight"][name]
        assert result == {"exit_code": code, "stdout_bytes": 0, "stdin_open": True, "diagnostic": diagnostic}, name
        assert type(result["stdout_bytes"]) is int and result["stdin_open"] is True

    decrypted = receipt["decryption"]
    expectation = meta["decrypt_reference"]
    assert decrypted["archive_sha256"] == expectation["plaintext_sha256"]
    assert type(decrypted["archive_bytes"]) is int and decrypted["archive_bytes"] == expectation["plaintext_bytes"]
    assert decrypted["verified"] == "full" and decrypted["output_acl"] == INHERITED_FILE_ACL
    assert decrypted["existing_output_exit_code"] == 7
    for name in ("existing_output_unchanged", "unrelated_file_unchanged", "staging_empty"):
        assert decrypted[name] is True, name
    assert decrypted["ranges"].keys() == QUERIES.keys() == reference["queries"].keys()
    for language in QUERIES:
        original = reference["queries"][language]
        hit, = original["expected"]["results"]
        locator = hit["locator"]
        assert decrypted["ranges"][language] == {
            "original_sha256": original["original_sha256"], "original_bytes": original["original_bytes"],
            "locator_sha256": original["locator_sha256"], "locator_bytes": locator["end"] - locator["start"],
        }, language
    return receipt


def replay_decrypt(cli, work, fixtures, receipt):
    sealed = work / SEALED  # The historical search replay wrote the validated fixture here.
    output = work / "restored.aiarc"
    protect(cli, "decrypt", sealed, "--output", output)
    verification = load_json(invoke(cli, "verify", output, "--full", "--json").stdout)
    assert verification["verified"] == "full"
    restored = read_regular(output, 4 << 20)
    decrypted = receipt["decryption"]
    assert (len(restored), digest(restored)) == (decrypted["archive_bytes"], decrypted["archive_sha256"])
    for language, (_, _, path) in QUERIES.items():
        data = invoke(cli, "read", output, "--path", path).stdout
        hit, = receipt["queries"][language]["results"]
        locator = hit["locator"]
        section = data[locator["start"]:locator["end"]]
        assert section == hit["text"].encode("utf-8")
        assert decrypted["ranges"][language] == {
            "original_sha256": digest(data), "original_bytes": len(data),
            "locator_sha256": digest(section), "locator_bytes": len(section),
        }, language
    protect(cli, "decrypt", sealed, "--output", output, code=7)
    assert read_regular(output, 4 << 20) == restored
    assert read_regular(sealed, KIT_LIMITS[SEALED]) == fixtures[SEALED]
    assert set(work.iterdir()) == {sealed, output}
    return {"plain_archives_match": True, "verified": "full", "existing_output_exit_code": 7,
            "existing_output_unchanged": True, "decrypted_originals_and_ranges_match": len(QUERIES)}


def check(returned, kit, cli, freeze):
    if not __debug__ or sys.platform != "darwin":
        raise RuntimeError("run on macOS with Python assertions enabled")
    raw = read_regular(returned, 2 << 20)
    media = read_regular(kit, 32 << 20)
    files = returned_files(raw)
    original = read_evidence(FIXTURE_EVIDENCE, FIXTURE_SHA256, 8 << 20,
                             {f"inputs/{name}": KIT_LIMITS[name] for name in FIXTURES})
    fixtures = {path.removeprefix("inputs/"): data for path, data in original.items()}
    manifest, meta = kit_files(media, fixtures, frozen_candidate(freeze))
    receipt = verify_receipt(files, manifest, meta, load_json(fixtures[REFERENCE]))
    mac_sha = digest(read_regular(cli, 64 << 20))
    assert mac_sha == MACOS_CLI_SHA256, "macOS CLI differs from the fixed candidate"
    with tempfile.TemporaryDirectory(prefix="aiarc-candidate-ntfs-return-") as temp:
        work = Path(temp).resolve()
        replayed = replay(cli, work, fixtures, receipt)
        replayed["decryption"] = replay_decrypt(cli, work, fixtures, receipt)
    return {"schema_version": 1, "status": "validated", "return_sha256": digest(raw),
            "kit_sha256": digest(media), "windows_cli_sha256": WINDOWS_CLI_SHA,
            "macos_cli_sha256": mac_sha, "frozen_master_sha256": FROZEN_MASTER_SHA,
            "frozen_build_sha256": FROZEN_BUILD_SHA,
            "windows_receipt_sha256": digest(files["receipt.json"]),
            "artifacts_sha256": {name: digest(data) for name, data in files.items()},
            "windows_native_receipt": receipt, "macos_reference_replay": replayed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--freeze", type=Path, required=True, help="directory containing the original frozen build")
    parser.add_argument("--mac-cli", type=Path, help="macOS CLI, defaulting to the CLI in --freeze")
    parser.add_argument("--json", type=Path, help="write verified results at a new path")
    args = parser.parse_args()
    mac_cli = args.mac_cli or args.freeze / MACOS_CLI
    result = check(args.returned, args.kit, mac_cli.resolve(strict=True), args.freeze)
    content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(content)
    print(content, end="")


if __name__ == "__main__":
    main()
