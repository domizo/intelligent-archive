"""Run the synthetic decrypt mitigation checks on native fixed NTFS."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import runpy
import sys
import tempfile
import traceback


JOB = "windows-decrypt-mitigation-native"
CLI = "aiarc.exe"
PRIVATE_ACL = {"protected": True, "inherited_only": False, "current_user_only": True, "ace_count": 1}
INHERITED_ACL = {"protected": False, "inherited_only": True, "current_user_only": True, "ace_count": 1}


def digest(data):
    return sha256(data).hexdigest()


def check_manifest(kit, manifest):
    assert manifest["schema_version"] == 1 and manifest["job"] == JOB
    assert manifest["target"] == "x86_64-pc-windows-gnullvm"
    files = manifest["files"]
    assert {CLI, "decrypt_mitigation.py", "decrypt_interrupt.py", "windows_protection_fs.py",
            "phase3_probe.py", Path(__file__).name} <= files.keys()
    assert files[CLI] == manifest["windows_cli_sha256"]
    for name, expected in files.items():
        path = PurePosixPath(name)
        assert (path.parts and not path.is_absolute() and path.as_posix() == name
                and ".." not in path.parts and "\\" not in name and ":" not in name), name
        member = kit.joinpath(*path.parts)
        assert member.resolve(strict=True).is_relative_to(kit), name
        assert digest(member.read_bytes()) == expected, name


def main():
    if not __debug__:
        raise RuntimeError("verification requires Python assertions")
    kit = Path(__file__).resolve().parent
    receipt = {"schema_version": 1, "job": JOB, "status": "failed"}
    stage = "manifest"
    owned = None
    try:
        manifest_bytes = (kit / "manifest.json").read_bytes()
        receipt["manifest_sha256"] = digest(manifest_bytes)
        manifest = json.loads(manifest_bytes)
        check_manifest(kit, manifest)
        receipt["binaries"] = {CLI: manifest["windows_cli_sha256"]}

        stage = "native_environment"
        cli = kit / CLI
        environment = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](cli, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt["environment"] = environment

        stage = "private_ntfs_workspace"
        ntfs = runpy.run_path(str(kit / "windows_protection_fs.py"))["NativeNtfs"]()
        evaluate = runpy.run_path(str(kit / "decrypt_mitigation.py"))["evaluate"]
        with tempfile.TemporaryDirectory(dir=kit, prefix="decrypt-mitigation-") as temporary:
            owned = Path(temporary).resolve(strict=True)
            work = owned / "private"
            ntfs.check_volume(owned)
            ntfs.create_private(work)
            receipt["workspace_acl"] = ntfs.dacl(work)
            assert receipt["workspace_acl"] == PRIVATE_ACL

            stage = "verified_interruption_retry_and_late_collision"
            mitigation = evaluate(cli, work)
            receipt["mitigation"] = mitigation

            stage = "published_file_acl"
            attempt = mitigation["interruption"]["attempt"]
            restored = work / f"kill-{attempt}" / "restored.aiarc"
            receipt["retry_output_acl"] = ntfs.dacl(restored)
            assert receipt["retry_output_acl"] == INHERITED_ACL
        assert not owned.exists(), "test workspace still exists after cleanup"

        stage = "kit_integrity_after_test"
        check_manifest(kit, manifest)
        assert (kit / "manifest.json").read_bytes() == manifest_bytes
        receipt["status"] = "passed"
        print("Native NTFS decrypt mitigation passed")
    except Exception as error:
        receipt.update(failed_stage=stage, error_type=type(error).__name__)
        last = traceback.extract_tb(error.__traceback__)[-1]
        receipt["error_location"] = f"{Path(last.filename).name}:{last.lineno}"
        if isinstance(error, RuntimeError):
            receipt["error"] = str(error)[:240]
        print(f"Native NTFS decrypt mitigation failed at {stage} ({type(error).__name__})")
    finally:
        if owned is not None:
            receipt["private_workspace_removed"] = not owned.exists()
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (kit / "results/receipt.json").open("x", encoding="utf-8") as output:
            json.dump(receipt, output, ensure_ascii=False, indent=2)
            output.write("\n")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
