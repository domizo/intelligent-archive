"""Run the synthetic forced-decrypt interruption trial on native fixed NTFS."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import runpy
import sys
import tempfile
import traceback


JOB = "windows-decrypt-interrupt-native"
CLI = "aiarc.exe"
HARNESS = "decrypt_interrupt.py"
ACL_HELPER = "windows_protection_fs.py"
ENVIRONMENT_PROBE = "phase3_probe.py"
PRIVATE_ACL = {"protected": True, "inherited_only": False, "current_user_only": True, "ace_count": 1}
INHERITED_ACL = {"protected": False, "inherited_only": True, "current_user_only": True, "ace_count": 1}


def digest(data):
    return sha256(data).hexdigest()


def check_manifest(kit, manifest):
    assert (manifest["schema_version"], manifest["target"]) == (1, "x86_64-pc-windows-gnullvm")
    files = manifest["files"]
    assert {CLI, HARNESS, ACL_HELPER, ENVIRONMENT_PROBE, Path(__file__).name} <= files.keys()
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
        environment = runpy.run_path(str(kit / ENVIRONMENT_PROBE))["environment"](cli, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt["environment"] = environment

        stage = "private_ntfs_workspace"
        ntfs = runpy.run_path(str(kit / ACL_HELPER))["NativeNtfs"]()
        evaluate = runpy.run_path(str(kit / HARNESS))["evaluate"]
        with tempfile.TemporaryDirectory(dir=kit, prefix="decrypt-interrupt-") as temporary:
            owned = Path(temporary).resolve(strict=True)
            work = owned / "private"
            ntfs.check_volume(owned)
            ntfs.create_private(work)
            receipt["workspace_acl"] = ntfs.dacl(work)
            assert receipt["workspace_acl"] == PRIVATE_ACL

            def inspect_residue(path):
                assert path.resolve(strict=True).is_relative_to(work.resolve(strict=True))
                acl = ntfs.dacl(path)
                receipt["observed_residue_acl"] = acl
                assert acl == INHERITED_ACL
                return acl

            stage = "interrupt_cleanup_and_retry"
            receipt["interrupt"] = evaluate(cli, work, inspect_residue=inspect_residue)
        assert not owned.exists(), "test workspace still exists after cleanup"

        stage = "kit_integrity_after_test"
        check_manifest(kit, manifest)
        assert (kit / "manifest.json").read_bytes() == manifest_bytes
        receipt["status"] = "passed"
        print("Native NTFS decrypt interruption, cleanup and byte-exact retry passed")
    except Exception as error:
        receipt.update(failed_stage=stage, error_type=type(error).__name__)
        last = traceback.extract_tb(error.__traceback__)[-1]
        receipt["error_location"] = f"{Path(last.filename).name}:{last.lineno}"
        if isinstance(error, RuntimeError):
            receipt["error"] = str(error)[:240]
        print(f"Native NTFS decrypt interruption failed at {stage} ({type(error).__name__})")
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
