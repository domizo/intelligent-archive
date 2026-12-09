"""Rerun only the native NTFS/terminal checks using a clean hash-verified working copy."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile


def main():
    kit = Path(__file__).resolve().parent
    receipt = {"schema_version": 1, "job": "phase5-protection-ntfs-retry", "status": "failed"}
    stage = "manifest"
    try:
        if not __debug__:
            raise ValueError("unoptimized Python is required")
        manifest = json.loads((kit / "manifest.json").read_bytes())
        for name, wanted in {**manifest["reuse"], **manifest["files"]}.items():
            if sha256((kit / name).read_bytes()).hexdigest() != wanted:
                raise ValueError("kit member digest mismatch")
        receipt.update(previous_receipt_sha256=manifest["previous_receipt_sha256"],
                       manifest_sha256=sha256((kit / "manifest.json").read_bytes()).hexdigest(),
                       cli_sha256=manifest["reuse"]["aiarc.exe"])
        stage = "native_environment"
        env = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](kit, False)
        if (env["filesystem"], env["drive_type"]) != ("NTFS", 3):
            raise RuntimeError("a physical fixed NTFS volume is required")
        receipt["environment"] = env
        stage = "ntfs_and_terminal"
        with tempfile.TemporaryDirectory(dir=kit, prefix="fs-retry-") as temp:
            work = Path(temp)
            out = work / "summary.json"
            child = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", kit / "windows_protection_fs.py",
                                    kit / "aiarc.exe", "--fixtures", kit / "fixtures", "--work-parent", work,
                                    "--report", out], capture_output=True, timeout=480)
            receipt["helper_exit_code"] = child.returncode
            if out.is_file():
                receipt["native_filesystem_console"] = json.loads(out.read_bytes())
            else:
                # Preserve failure location without copying paths, stdout, secrets or console contents.
                trace = child.stderr.decode("utf-8", errors="replace")
                receipt["diagnostic"] = re.findall(r'windows_protection_fs\.py", line (\d+), in (\w+)', trace)[-8:]
                receipt["exception_type"] = [line[:80] for line in re.findall(r'^([\w.]+Error):', trace, re.M)][-1:]
            if child.returncode or receipt.get("native_filesystem_console", {}).get("status") != "passed":
                raise RuntimeError("filesystem helper failed")
        receipt["status"] = "passed"
    except Exception as exc:
        receipt["failed_stage"] = stage
        receipt["exception"] = type(exc).__name__
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (kit / "results/receipt.json").open("x", encoding="utf-8") as output:
            json.dump(receipt, output, indent=2)
            output.write("\n")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
