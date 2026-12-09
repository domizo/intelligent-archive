"""Validate the native §12.2 job receipt and select only test ciphertext and public materials."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from check_return import read_regular, read_return_files
from phase3_probe import matches_windows_test_address

PUBLIC = ("windows.sealed.aiarc", "windows.sig", "windows.pub")
LIMITS = {"receipt.json": 128 << 10, "run.log": 32 << 10, "windows.sealed.aiarc": 1 << 20,
          "windows.sig": 80, "windows.pub": 32}


def check(returned, kit, *, exchange_only=False):
    if not __debug__:
        raise RuntimeError("verification requires unoptimized Python")
    original = read_regular(returned, 2 << 20)
    with zipfile.ZipFile(io.BytesIO(original)) as z:
        members = [i.orig_filename.replace("\\", "/") for i in z.infolist()]
        if len(members) != len(LIMITS) or set(members) != {"results/" + n for n in LIMITS}:
            raise ValueError("unexpected files in native return")
    with tempfile.TemporaryDirectory() as work:
        snapshot = Path(work) / "return.zip"
        snapshot.write_bytes(original)
        files = read_return_files(snapshot, LIMITS)
    r = json.loads(files["receipt.json"].decode("utf-8-sig"))
    log = files["run.log"].decode("utf-8-sig").splitlines()[0]
    assert r["job"] == "phase5-protection-native-windows"
    if r["status"] == "failed":
        assert exchange_only and log == "Probe exit code: 1"
        assert r["failed_stage"] == "native_filesystem_console"
    else:
        assert r["status"] == "passed" and log == "Probe exit code: 0"
    kit_bytes = read_regular(kit, 32 << 20)
    with zipfile.ZipFile(io.BytesIO(kit_bytes)) as z:
        manifest = z.read("manifest.json")
    assert sha256(manifest).hexdigest() == r["manifest_sha256"]
    m = json.loads(manifest)
    env = r["environment"]
    assert (env["system"], env["bits"], env["process_machine"], env["native_machine"]) == (
        "Windows", 64, "0x0000", "0x8664")
    assert not env["wine"] and env["drive_type"] == 3 and env["filesystem"] == "NTFS"
    assert matches_windows_test_address(env)
    assert r["binaries"] == {n: m["files"][n] for n in ("aiarc.exe", "legacy-aiarc.exe")}
    assert r["legacy_has_no_protect_command"] and r["fixed_vectors"] == {
        "legacy_full": True, "legacy_bytes_match": True, "signature_verified": True, "sealed_full": True,
        "range_matched": True, "restored_sha256": m["files"]["fixtures/basic-0.1.aiarc"]}
    x = r["authenticated_exchange"]
    mac = x["macos_to_windows"]
    assert mac["sealed_sha256"] == m["files"]["macos.sealed.aiarc"]
    assert mac["public_key_sha256"] == m["macos_public_key_sha256"] == m["files"]["macos.pub"]
    assert mac["signature_sha256"] == m["files"]["macos.sig"]
    assert mac["signed_bytes_verified"] and mac["protected_full_and_range"]
    plain = mac["decrypted_snapshot"]
    assert plain["history_sha256"] == "045616c3585b8d30618daa6a1e156589a0f2c23fac16fb0631bdf8b0185a6095"
    assert plain["latest_tree_and_range_matched"] and [g["generation"] for g in plain["commits"]] == [1, 2]
    assert [e["generation"] for e in plain["compact_exports"]] == [1, 2]
    assert all(e["format"] == "0.1" and e["legacy_full_verified"] and e["matched_files"] == 6
               for e in plain["compact_exports"])
    win = x["windows_to_macos"]
    hashes = {n: sha256(files[n]).hexdigest() for n in PUBLIC}
    assert win["public_outputs"] == hashes and win["inner_sha256"] == m["files"]["windows-source.aiarc"]
    assert len(files["windows.pub"]) == 32 and len(files["windows.sig"]) == 80
    assert win["decrypted_bytes_match"] and win["signed_bytes_verified"]
    assert hashes["windows.pub"] not in {m["files"]["macos.pub"], m["files"]["fixtures/protection-v1-test.pub"]}
    assert x["no_clobber"] == {"refused_output_commands": 5, "exit_code": 7, "sentinel_unchanged": True}
    neg = r["negative_checks"]
    assert neg["plaintext_never_published"] and all(neg[n] == 3 for n in (
        "wrong_passphrase", "wrong_pin", "wrong_target", "altered_signature", "truncated_signature"))
    assert neg["corrupt_envelopes"] == {n: 3 for n in ("changed_aad","changed_tag","truncated","trailing_byte","reordered")}
    fs = r["native_filesystem_console"]
    claim = {"return_sha256": sha256(original).hexdigest(), "kit_sha256": sha256(kit_bytes).hexdigest(),
             "receipt_sha256": sha256(files["receipt.json"]).hexdigest(), "artifacts_sha256": hashes,
             "native_job_status": r["status"], "terminal_echo": fs["terminal_echo"]}
    assert fs["job"] == "windows-protection-filesystem"
    if exchange_only:
        claim["validation_scope"] = "authenticated exchange and negative cryptographic cases only"
        return r, files, claim
    check_filesystem(fs)
    claim["validation_scope"] = "complete native job"
    return r, files, claim



def check_filesystem(fs):
    assert fs["status"] == "passed"
    acl = fs["private_ntfs_acls"]
    assert acl["."]["protected"] and acl["."]["current_user_only"]
    assert {"decrypted.aiarc", "private.aiarckey", "extracted"}.issubset(acl)
    assert all(d["current_user_only"] and d["inherited_only"] and not d["protected"] and d["ace_count"] > 0
               for name, d in acl.items() if name != ".")
    corrupt = fs["authenticated_output_failure"]
    assert set(corrupt) == {"middle", "last"}
    assert all(c["exit_code"] == 3 and c["destination_absent"] and c["staging_removed"] for c in corrupt.values())
    race = fs["output_contention"]
    assert race["exit_codes"] == [0, 7] and race["staging_removed"] and race["existing_bytes_preserved"]
    terminal = fs["terminal_echo"]
    assert terminal["status"] in {"passed", "failed", "unavailable"}
    if terminal["status"] == "passed":
        assert terminal["prompts"] == 2 and all(terminal[n] for n in (
            "echo_disabled_at_each_prompt", "plaintext_marker_absent", "original_mode_restored",
            "encrypted_output_verified"))
    else:
        assert terminal.get("reason")


def check_retry(returned, kit):
    if not __debug__:
        raise RuntimeError("verification requires unoptimized Python")
    original = read_regular(returned, 2 << 20)
    with zipfile.ZipFile(io.BytesIO(original)) as z:
        names = [i.orig_filename.replace("\\", "/") for i in z.infolist()]
        assert sorted(names) == ["results/receipt.json", "results/run.log"]
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "results.zip"
        archive.write_bytes(original)
        files = read_return_files(archive, {"receipt.json": LIMITS["receipt.json"], "run.log": LIMITS["run.log"]})
    assert files["run.log"].decode("utf-8-sig").splitlines()[0] == "Probe exit code: 0"
    r = json.loads(files["receipt.json"])
    assert r["job"] == "phase5-protection-ntfs-retry" and r["status"] == "passed"
    with zipfile.ZipFile(io.BytesIO(read_regular(kit, 1 << 20))) as z:
        manifest = z.read("manifest.json")
    m = json.loads(manifest)
    assert r["manifest_sha256"] == sha256(manifest).hexdigest()
    assert r["previous_receipt_sha256"] == m["previous_receipt_sha256"]
    assert r["cli_sha256"] == m["reuse"]["aiarc.exe"] and r["helper_exit_code"] == 0
    env = r["environment"]
    assert env["system"] == "Windows" and not env["wine"] and env["bits"] == 64
    assert (env["process_machine"], env["native_machine"]) == ("0x0000", "0x8664")
    assert env["filesystem"] == "NTFS" and env["drive_type"] == 3
    assert matches_windows_test_address(env)
    fs = r["native_filesystem_console"]
    assert fs["job"] == "windows-protection-filesystem"
    expected_stages = {"initialize_private_parent", "check_decrypted_archive", "check_extracted_paths",
                       "check_encrypted_key", "enumerate_parent_dacl", "prepare_synthetic_envelope",
                       "test_authenticated_output_failure", "test_output_contention"}
    assert expected_stages.issubset(fs["stages"])
    assert all(stage["status"] == "passed" for stage in fs["stages"].values())
    check_filesystem(fs)
    return r, {"return_sha256": sha256(original).hexdigest(), "receipt_sha256": sha256(files["receipt.json"]).hexdigest(),
               "previous_receipt_sha256": r["previous_receipt_sha256"], "status": r["status"],
               "terminal_echo": r["native_filesystem_console"]["terminal_echo"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--exchange-only", action="store_true", help="accept proven exchange evidence when only the later filesystem job failed")
    parser.add_argument("--filesystem-retry", action="store_true", help="validate the separate NTFS follow-up receipt")
    opts = parser.parse_args()
    if opts.filesystem_retry:
        if opts.out or opts.exchange_only:
            parser.error("filesystem follow-up carries no exchange files")
        _, summary = check_retry(opts.returned, opts.kit)
        print(json.dumps(summary, indent=2))
        return
    _, files, result = check(opts.returned, opts.kit, exchange_only=opts.exchange_only)
    if opts.out:
        for name in PUBLIC + ("receipt.json",):
            dest = opts.out / ("windows-native-receipt.json" if name == "receipt.json" else name)
            # A repeat run may encounter the exact verified file from the first.
            if dest.exists():
                if read_regular(dest, LIMITS[name]) != files[name]:
                    raise ValueError("existing artifact differs from this receipt")
            else:
                with dest.open("xb") as f:
                    f.write(files[name])
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
