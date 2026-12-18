"""Verify the fixed-NTFS mitigation receipt without extracting the kit or results."""

import argparse
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import re
import zipfile

from windows_decrypt_mitigation_package import INPUTS, JOB, PYTHON_SHA, TARGET
from windows_decrypt_mitigation_probe import CLI, INHERITED_ACL, PRIVATE_ACL, digest
from windows_delta_sync_return import matches_kit_input, matches_windows_test_address, read_member, read_regular


CORPUS = {
    "seed": 169484326,
    "raw_bytes": 192 << 20,
    "raw_sha256": "8c754aab1cb84d3084870c073a6bc9b90828186378d5e4de166ab96574b83ccb",
}
HASH = re.compile(r"[0-9a-f]{64}")
PYTHON_MEMBER = re.compile(r"python/[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}")


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def returned_files(raw):
    expected = {"results/receipt.json", "results/run.log"}
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = [entry.orig_filename.replace("\\", "/") for entry in entries]
        if len(names) != len(expected) or set(names) != expected:
            raise ValueError("unexpected paths or duplicate files in the native return ZIP")
        return {name.removeprefix("results/"): read_member(bundle, entry, 128 << 10)
                for name, entry in zip(names, entries, strict=True)}


def verify_kit(raw, executable):
    expected = {name: read_regular(path, 128 << 10) for name, path in INPUTS.items()}
    expected[CLI] = executable
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = {entry.orig_filename.casefold() for entry in entries}
        if len(entries) > 64 or len(names) != len(entries) or sum(e.file_size for e in entries) > 64 << 20:
            raise ValueError("unexpected kit inventory or uncompressed size")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), 128 << 10)
        meta = json.loads(manifest, object_pairs_hook=unique_keys)
        assert (meta["schema_version"], meta["job"], meta["target"]) == (1, JOB, TARGET)
        assert meta["python_distribution_sha256"] == PYTHON_SHA
        hashes = meta["files"]
        assert {entry.orig_filename for entry in entries} == {"manifest.json", *hashes}
        assert set(expected) <= hashes.keys() and "python/python.exe" in hashes
        assert all(HASH.fullmatch(value) for value in hashes.values())
        assert meta["windows_cli_sha256"] == hashes[CLI] == digest(executable)
        for entry in entries:
            name = entry.orig_filename
            if name == "manifest.json":
                continue
            if name == CLI or PYTHON_MEMBER.fullmatch(name):
                limit = 16 << 20
            elif name in INPUTS:
                limit = 128 << 10
            else:
                raise ValueError(f"unexpected kit path: {name!r}")
            data = read_member(bundle, entry, limit)
            assert digest(data) == hashes[name], f"kit hash differs: {name}"
            if name in expected:
                assert matches_kit_input(name, data, expected[name]), f"kit file differs from local build input: {name}"
    return manifest


def verify_mitigation(result, cli_hash):
    assert result["schema_version"] == 1 and result["status"] == "passed"
    assert result["cli_sha256"] == cli_hash and result["synthetic"] == CORPUS
    archives = result["archives"]
    assert CORPUS["raw_bytes"] < archives["basic_bytes"] < archives["encrypted_bytes"]
    assert archives["input_unchanged"] is True
    assert all(HASH.fullmatch(archives[field]) for field in ("basic_sha256", "encrypted_sha256"))

    stop, competitor = result["interruption"], result["late_competitor"]
    for trial in (stop, competitor):
        live = trial["observed"]
        assert 1 <= trial["attempt"] <= 4
        assert 128 <= live["bytes"] < archives["basic_bytes"]
        assert live["method"] == "GetFileSizeEx+ReadFile"
        assert live["prefix_compared"] is True and live["links"] == 1 and live["mode"] is None
    assert stop["method"] == "TerminateProcess" and stop["exit_code"] == 1
    assert stop["named_plaintext_leftover_bytes"] == 0 and stop["no_final_output"] is True
    assert stop["unrelated_sentinel_unchanged"] is True
    assert competitor["exit_code"] == 7 and competitor["competitor_bytes_preserved"] is True
    assert competitor["no_named_stage"] is True

    retry = result["retry"]
    assert retry["same_destination"] is True and retry["full_verify"] is True
    assert retry["restored_archive_sha256"] == archives["basic_sha256"]
    assert retry["original_file_sha256"] == CORPUS["raw_sha256"]
    assert retry["existing_destination_exit_code"] == 7 and retry["existing_bytes_preserved"] is True
    assert retry["no_named_stage"] is True


def check(returned, kit, executable):
    packed = read_regular(returned, 1 << 20)
    kit_bytes = read_regular(kit, 32 << 20)
    exe = read_regular(executable, 16 << 20)
    manifest, cli_hash = verify_kit(kit_bytes, exe), digest(exe)
    files = returned_files(packed)
    receipt = json.loads(files["receipt.json"], object_pairs_hook=unique_keys)
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("status"), receipt.get("failed_stage"),
                          receipt.get("error_type"), receipt.get("error_location"), receipt.get("error")))
    assert (receipt["schema_version"], receipt["job"]) == (1, JOB)
    assert receipt["manifest_sha256"] == digest(manifest)
    assert receipt["binaries"] == {CLI: cli_hash}
    env = receipt["environment"]
    assert (env["system"], env["machine"].upper(), env["bits"], env["process_machine"],
            env["native_machine"]) == ("Windows", "AMD64", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert datetime.fromisoformat(receipt["finished_utc"]).utcoffset() == timedelta(0)
    assert receipt["workspace_acl"] == PRIVATE_ACL and receipt["retry_output_acl"] == INHERITED_ACL
    assert receipt["private_workspace_removed"] is True
    verify_mitigation(receipt["mitigation"], cli_hash)
    return {"schema_version": 1, "status": "validated", "kit_sha256": digest(kit_bytes),
            "return_sha256": digest(packed), "artifacts_sha256": {name: digest(raw) for name, raw in files.items()},
            "windows_native_receipt": receipt}


def main():
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True, help="the checked local mitigation candidate")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = json.dumps(check(args.returned, args.kit, args.exe), ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(result)
    print(result, end="")


if __name__ == "__main__":
    main()
