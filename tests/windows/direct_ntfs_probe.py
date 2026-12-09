"""Execute the local Windows acceptance kit. No machine identifiers are recorded."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))  # The kit uses CPython's isolated embeddable distribution.


def native_ntfs(folder):
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError("A native Windows x64 host is required.")
    if getattr(ctypes.windll.ntdll, "wine_get_version", None):
        raise RuntimeError("Wine does not satisfy the native NTFS gate.")
    proc, machine = ctypes.c_ushort(), ctypes.c_ushort()
    kernel = ctypes.windll.kernel32
    if not kernel.IsWow64Process2(ctypes.c_void_p(-1), ctypes.byref(proc), ctypes.byref(machine)):
        raise ctypes.WinError()
    if (proc.value, machine.value) != (0, 0x8664):
        raise RuntimeError("Native AMD64 execution is required.")
    volume = ctypes.create_unicode_buffer(1024)
    if not kernel.GetVolumePathNameW(str(folder), volume, len(volume)):
        raise ctypes.WinError()
    fs = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumeInformationW(volume, None, 0, None, None, None, fs, len(fs)):
        raise ctypes.WinError()
    if fs.value != "NTFS" or kernel.GetDriveTypeW(volume) != 3:
        raise RuntimeError("The scratch directory must be on fixed local NTFS.")
    return {"os": "Windows", "architecture": "native AMD64", "fixed_volume": True, "filesystem": fs.value}


def main():
    from direct_access import run
    results = ROOT / "results"
    record = {"status": "failed", "suites": {}, "sha256": {}}
    try:
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        for name in ("aiarc.exe", "access.exe", "direct_search.exe", "basic-0.1.aiarc", "intelligence-1.aiarc"):
            digest = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            if digest != manifest["files"][name]:
                raise ValueError("SHA-256 mismatch for " + name)
            record["sha256"][name] = digest
        scratch = ROOT / "scratch"
        scratch.mkdir()
        record["environment"] = native_ntfs(scratch)
        # Rust tempfile resolves its Windows temp location from the child's
        # environment. Keep test-created archives and inherited ACL checks here.
        for key in ("TMP", "TEMP", "TMPDIR"):
            os.environ[key] = str(scratch)
        for suite in ("access", "direct_search"):
            exe = ROOT / (suite + ".exe")
            result = subprocess.run([exe, "--test-threads=1"], cwd=scratch, timeout=180,
                                    capture_output=True)
            (results / (suite + ".log")).write_bytes(result.stdout + result.stderr)
            summary = re.search(rb"test result: ok\. (\d+) passed; 0 failed; 0 ignored; 0 measured; 0 filtered out", result.stdout)
            required = manifest["required_tests"][suite]
            ran = all(("test " + case + " ... ok").encode() in result.stdout for case in required)
            record["suites"][suite] = {"exit_code": result.returncode, "passed": int(summary[1]) if summary else 0,
                                       "required_cases_passed": ran}
            if result.returncode or not summary or not ran:
                raise RuntimeError("Native suite failed: " + suite)
        record["mcp"] = run(ROOT / "aiarc.exe", ROOT / "aiarc.exe", scratch, ROOT)
        record["status"] = "passed"
    finally:
        (results / "receipt.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
