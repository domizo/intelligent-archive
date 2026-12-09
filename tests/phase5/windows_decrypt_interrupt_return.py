"""Validate the Windows fixed-NTFS interruption receipt without importing its contents."""

import argparse
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import zipfile

from windows_delta_sync_return import matches_windows_test_address, read_member, read_regular
from windows_protected_search_return import HASH, PYTHON_MEMBER, TARGET, digest
from windows_release_security_return import (
    PYTHON_SHA256,
    REVIEW_EVIDENCE,
    REVIEW_SHA256,
    load_json,
    read_evidence,
    returned_files,
)


JOB = "windows-decrypt-interrupt-native"
KIT_LIMITS = {
    "aiarc.exe": 16 << 20,
    "decrypt_interrupt.py": 128 << 10,
    "phase3_probe.py": 128 << 10,
    "windows_decrypt_interrupt_probe.py": 128 << 10,
    "windows_protection_fs.py": 128 << 10,
}
PRIVATE_DIRECTORY_ACL = {"protected": True, "inherited_only": False, "current_user_only": True, "ace_count": 1}
INHERITED_FILE_ACL = {"protected": False, "inherited_only": True, "current_user_only": True, "ace_count": 1}


def read_kit(raw):
    reference = read_evidence(REVIEW_EVIDENCE, REVIEW_SHA256, 2 << 20, {"review.json": 128 << 10})
    reviewed_sha = load_json(reference["review.json"])["windows"]["binary_sha256"]
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = {entry.orig_filename.casefold() for entry in entries}
        if len(entries) > 64 or len(names) != len(entries) or sum(entry.file_size for entry in entries) > 64 << 20:
            raise ValueError("unexpected kit inventory or uncompressed size")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), 128 << 10)
        meta = load_json(manifest)
        assert (meta["schema_version"], meta["target"]) == (1, TARGET)
        assert meta["review_evidence_sha256"] == REVIEW_SHA256
        assert meta["python_distribution_sha256"] == PYTHON_SHA256
        hashes = meta["files"]
        assert {entry.orig_filename for entry in entries} == {"manifest.json", *hashes}
        assert {"aiarc.exe", "phase3_probe.py", "decrypt_interrupt.py", "windows_decrypt_interrupt_probe.py",
                "python/python.exe"} <= hashes.keys()
        assert all(HASH.fullmatch(value) for value in hashes.values())
        assert meta["windows_cli_sha256"] == hashes["aiarc.exe"] == reviewed_sha
        for entry in entries:
            name = entry.orig_filename
            if name == "manifest.json":
                continue
            limit = KIT_LIMITS.get(name)
            if limit is None:
                if not PYTHON_MEMBER.fullmatch(name):
                    raise ValueError(f"unexpected kit path: {name!r}")
                limit = 16 << 20
            assert digest(read_member(bundle, entry, limit)) == hashes[name], f"kit SHA-256 differs: {name}"
    return manifest, reviewed_sha


def verify_interrupt(data, cli_sha, windows):
    assert data["schema_version"] == 1 and data["status"] == "passed"
    assert data["cli_sha256"] == cli_sha and HASH.fullmatch(cli_sha)
    synthetic = data["synthetic"]
    archives = data["archives"]
    stop = data["interruption"]
    assert 0 < synthetic["raw_bytes"] <= 1 << 30
    assert synthetic["raw_bytes"] < archives["basic_bytes"] < archives["encrypted_bytes"]
    assert 0 < stop["observed_plaintext_bytes"] <= stop["leftover_bytes"] < archives["basic_bytes"]
    assert stop["matches_original_prefix"] is True and stop["no_final_output"] is True
    assert stop["attempt"] > 0 and stop["exit_code"] != 0
    if windows:
        assert stop["method"] == "TerminateProcess" and stop["exit_code"] == 1 and stop["stage_mode"] is None
        assert stop["residue_acl"] == INHERITED_FILE_ACL
    else:
        assert stop["method"] == "SIGSTOP+SIGKILL" and stop["exit_code"] == -9
        assert stop["stage_mode"] == "0600"
    assert archives["input_unchanged"] is True
    assert all(HASH.fullmatch(value) for value in (synthetic["raw_sha256"], archives["basic_sha256"],
                                                  archives["encrypted_sha256"], stop["stage_sha256"]))
    cleanup = data["cleanup"]
    assert cleanup["stage_removed"] is True and cleanup["unrelated_sentinel_unchanged"] is True
    retry = data["retry"]
    assert retry["same_destination"] is True and retry["full_verify"] is True
    assert retry["restored_archive_sha256"] == archives["basic_sha256"]
    assert retry["original_file_sha256"] == synthetic["raw_sha256"]
    assert retry["existing_destination_exit_code"] == 7 and retry["no_stage_files"] is True


def check(returned, kit):
    packed = read_regular(returned, 1 << 20)
    kit_bytes = read_regular(kit, 32 << 20)
    manifest, cli_sha = read_kit(kit_bytes)
    files = returned_files(packed)
    receipt = load_json(files["receipt.json"])
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("status"), receipt.get("failed_stage"),
                          receipt.get("error_type"), receipt.get("error_location")))
    assert (receipt["schema_version"], receipt["job"]) == (1, JOB)
    assert receipt["manifest_sha256"] == digest(manifest)
    assert receipt["binaries"] == {"aiarc.exe": cli_sha}
    env = receipt["environment"]
    assert (env["system"], env["machine"].upper(), env["bits"], env["process_machine"],
            env["native_machine"]) == ("Windows", "AMD64", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert datetime.fromisoformat(receipt["finished_utc"]).utcoffset() == timedelta(0)
    assert receipt["workspace_acl"] == PRIVATE_DIRECTORY_ACL and receipt["private_workspace_removed"] is True
    verify_interrupt(receipt["interrupt"], cli_sha, windows=True)
    assert receipt["observed_residue_acl"] == receipt["interrupt"]["interruption"]["residue_acl"]
    return {"schema_version": 1, "status": "validated", "kit_sha256": digest(kit_bytes),
            "return_sha256": digest(packed), "artifacts_sha256": {name: digest(raw) for name, raw in files.items()},
            "windows_native_receipt": receipt}


def main():
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = json.dumps(check(args.returned, args.kit), ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(result)
    print(result, end="")


if __name__ == "__main__":
    main()
