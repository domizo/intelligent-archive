"""Validate the frozen Windows candidate against the Mac-authored synthetic archive."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
import tempfile
import traceback


JOB = "windows-candidate-ntfs"
CLI = "aiarc.exe"
SEALED = "macos.sealed.aiarc"
REFERENCE = "macos-reference.json"
SEARCH_HELPER = "windows_release_security_probe.py"
ACL_HELPER = "windows_protection_fs.py"
ENVIRONMENT_PROBE = "phase3_probe.py"
PRIVATE_ACL = {"protected": True, "inherited_only": False, "current_user_only": True, "ace_count": 1}
INHERITED_ACL = {"protected": False, "inherited_only": True, "current_user_only": True, "ace_count": 1}


def verify_decryption(kit, work, manifest, reference, receipt, run, digest, ntfs, passphrase):
    cli, sealed = kit / CLI, kit / SEALED
    plain = work / "restored.aiarc"
    existing = work / "existing.aiarc"
    unrelated = work / "keep.txt"
    occupied = b"original contents at an occupied output path\n"
    sentinel = b"unrelated synthetic file\n"
    existing.write_bytes(occupied)
    unrelated.write_bytes(sentinel)
    run(cli, "protect", "decrypt", sealed, "--output", plain, password=passphrase)

    expected = manifest["decrypt_reference"]
    plain_sha256 = digest(plain)
    assert plain_sha256 == expected["plaintext_sha256"]
    assert plain.stat().st_size == expected["plaintext_bytes"]
    verified, _ = run(cli, "verify", plain, "--full", "--json")
    assert json.loads(verified)["verified"] == "full"
    output_acl = ntfs.dacl(plain)
    assert output_acl == INHERITED_ACL
    result = receipt["decryption"] = {
        "archive_sha256": plain_sha256,
        "archive_bytes": plain.stat().st_size,
        "verified": "full",
        "output_acl": output_acl,
    }
    receipt["checks"].append("decryption-full")

    ranges = result["ranges"] = {}
    for language, query in reference["queries"].items():
        hit, = receipt["queries"][language]["results"]
        assert hit["locator"]["type"] == "byte_range" and hit["is_derived"] is True
        start, end = (hit["locator"][key] for key in ("start", "end"))
        original, _ = run(cli, "read", plain, "--path", hit["path"])
        assert len(original) == query["original_bytes"] and 0 <= start < end <= len(original)
        from_archive, _ = run(cli, "protect", "read", sealed, "--path", hit["path"],
                              "--offset", str(start), "--length", str(end - start), password=passphrase)
        original_sha256, locator_sha256 = (digest_data(value) for value in (original, from_archive))
        assert original_sha256 == query["original_sha256"]
        assert locator_sha256 == query["locator_sha256"]
        assert from_archive == original[start:end] == hit["text"].encode("utf-8")
        ranges[language] = {"original_sha256": original_sha256, "original_bytes": len(original),
                            "locator_sha256": locator_sha256, "locator_bytes": len(from_archive)}
    receipt["checks"].append("decrypted-source-locators")

    run(cli, "protect", "decrypt", sealed, "--output", existing, password=passphrase, code=7)
    assert existing.read_bytes() == occupied
    assert digest(plain) == plain_sha256 and ntfs.dacl(plain) == output_acl
    assert unrelated.read_bytes() == sentinel
    assert set(work.iterdir()) == {plain, existing, unrelated}
    result.update(existing_output_exit_code=7, existing_output_unchanged=True,
                  unrelated_file_unchanged=True, staging_empty=True)
    receipt["checks"].append("decryption-existing-output")


def digest_data(data):
    return sha256(data).hexdigest()


def main():
    if not __debug__:
        raise RuntimeError("verification requires unoptimized Python")
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": JOB, "status": "failed", "checks": []}
    owned = None
    stage = "manifest"
    try:
        manifest_bytes = (kit / "manifest.json").read_bytes()
        receipt["manifest_sha256"] = digest_data(manifest_bytes)
        manifest = json.loads(manifest_bytes)
        assert (manifest["schema_version"], manifest["target"]) == (1, "x86_64-pc-windows-gnullvm")
        assert {CLI, SEALED, REFERENCE, SEARCH_HELPER, ACL_HELPER, ENVIRONMENT_PROBE,
                Path(__file__).name} <= manifest["files"].keys()
        search = runpy.run_path(str(kit / SEARCH_HELPER))
        search["check_manifest_files"](kit, manifest)
        receipt["binaries"] = {CLI: manifest["windows_cli_sha256"]}
        receipt["fixtures"] = {name: manifest["files"][name] for name in (SEALED, REFERENCE)}

        stage = "native_environment"
        environment = runpy.run_path(str(kit / ENVIRONMENT_PROBE))["environment"](kit / SEALED, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt["environment"] = environment
        reference = json.loads((kit / REFERENCE).read_bytes())
        assert reference["schema_version"] == 1
        filesystem = runpy.run_path(str(kit / ACL_HELPER))
        ntfs = filesystem["NativeNtfs"]()

        stage = "private_ntfs_workspace"
        entries = set(kit.iterdir())
        with tempfile.TemporaryDirectory(dir=kit, prefix="candidate-ntfs-") as temporary:
            owned = Path(temporary).resolve(strict=True)
            ntfs.check_volume(owned)
            private = owned / "private"
            ntfs.create_private(private)
            receipt["workspace_acl"] = ntfs.dacl(private)
            assert receipt["workspace_acl"] == PRIVATE_ACL

            # The default Windows mkdir inherits the verified parent DACL.
            search_work = private / "search"
            search_work.mkdir()
            stage = "sharing_and_preflight"
            search["verify"](kit, search_work, reference, receipt)

            decrypt_work = private / "decrypt"
            decrypt_work.mkdir()
            stage = "decryption"
            verify_decryption(kit, decrypt_work, manifest, reference, receipt, filesystem["run"],
                              filesystem["digest"], ntfs, search["VECTOR_LINE"])
        assert not owned.exists()

        stage = "input_and_residue_check"
        search["check_manifest_files"](kit, manifest)
        assert (kit / "manifest.json").read_bytes() == manifest_bytes and set(kit.iterdir()) == entries
        receipt["checks"].append("read-only-artifacts")
        receipt.update(inputs_unchanged=True, status="passed")
        print(f"{len(receipt['checks'])} Windows candidate fixed-NTFS checks passed")
    except Exception as error:
        last = traceback.extract_tb(error.__traceback__)[-1]
        receipt.update(failed_stage=stage, error_type=type(error).__name__,
                       error_location=f"{Path(last.filename).name}:{last.lineno}")
        print(f"Windows candidate fixed-NTFS checks failed at {stage} ({type(error).__name__})")
    finally:
        if owned is not None:
            receipt["private_workspace_removed"] = not owned.exists()
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as output:
            json.dump(receipt, output, ensure_ascii=False, indent=2)
            output.write("\n")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
