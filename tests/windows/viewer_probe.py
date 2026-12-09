"""Build and exercise the WinForms viewer on the selected Windows x64 desktop."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess


ROOT = Path(__file__).resolve().parent
OUT = ROOT / "results"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    host = runpy.run_path(str(ROOT / "phase3_probe.py"))["environment"](ROOT / "03-Text.aiarc", False)
    if not __debug__ or host["filesystem"] != "NTFS" or host["drive_type"] != 3:
        raise RuntimeError("Expected native x64/NTFS test host")
    manifest = ROOT / "manifest.json"
    for name, expected in json.loads(manifest.read_text())["files"].items():
        if digest(ROOT / name) != expected:
            raise ValueError("Changed kit input: " + name)

    system = Path(os.environ["SystemRoot"])
    framework = system / "Microsoft.NET/Framework64/v4.0.30319"
    subprocess.run([system / "System32/cmd.exe", "/d", "/c", "build-viewer.cmd"],
                   cwd=ROOT, timeout=45, check=True)
    references = [framework / "WPF" / (n + ".dll") for n in ("UIAutomationClient", "UIAutomationTypes", "WindowsBase")]
    subprocess.run([framework / "csc.exe", "/nologo", "/noconfig", "/target:exe", "/platform:x64", "/codepage:65001",
                    "/reference:System.dll,System.Core.dll,System.Drawing.dll,System.Web.Extensions.dll",
                    *["/reference:" + str(p) for p in references], "ViewerChecks.cs"], cwd=ROOT, timeout=45, check=True)
    subprocess.run([ROOT / "ViewerChecks.exe"], cwd=ROOT, timeout=180, check=True)
    shutil.copyfile(ROOT / "IntelligentArchive.exe", OUT / "IntelligentArchive.exe")
    receipt = dict(schema_version=1, job="phase4-windows-viewer", status="passed",
                   finished_utc=datetime.now(timezone.utc).isoformat(), environment=host,
                   manifest_sha256=digest(manifest), native_sha256=digest(ROOT / "aiarc_ffi.dll"),
                   outputs={n: digest(OUT / n) for n in ("IntelligentArchive.exe", "text.png", "image.png")},
                   ui=json.loads((ROOT / "observed.json").read_text(encoding="utf-8")))
    with (OUT / "receipt.json").open("x", encoding="utf-8") as out:
        json.dump(receipt, out, indent=2, ensure_ascii=False)
    print("PASS native Windows archive viewer")


if __name__ == "__main__":
    main()
