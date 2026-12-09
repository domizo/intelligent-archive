"""Make a small retry kit that copies only verified public inputs and runtime from the prior native run."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import write_kit
from check_return import read_return_files

RUN = ROOT / "target/phase5-protection"
PREVIOUS_KIT = "ff1cfbb6863412050ffa0ca053e1baf3fd455377ff602ee485d46769de5cb535"


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_return", type=Path)
    opt = parser.parse_args()
    matched = re.fullmatch(r"(protection-[0-9a-f]{32})-results\.zip", opt.original_return.name)
    if not matched:
        raise ValueError("expected an unmodified result name from the original launcher")
    prior = RUN / "windows-kit/protection-kit.zip"
    if sha256(prior.read_bytes()).hexdigest() != PREVIOUS_KIT:
        raise ValueError("original native kit digest mismatch")
    with zipfile.ZipFile(prior) as z:
        original = json.loads(z.read("manifest.json"))
        original_manifest_sha = sha256(z.read("manifest.json")).hexdigest()
    ret = read_return_files(opt.original_return, {"receipt.json": 128 << 10})
    receipt = json.loads(ret["receipt.json"])
    if (receipt["job"], receipt["manifest_sha256"], receipt["failed_stage"]) != (
        "phase5-protection-native-windows", original_manifest_sha, "native_filesystem_console"
    ):
        raise ValueError("follow-up requires a validated original-job filesystem failure")
    copied = {n: h for n, h in original["files"].items() if n.startswith("python/") or
              n in {"aiarc.exe", "phase3_probe.py", "fixtures/protection-0.3-basic.aiarc", "fixtures/basic-0.1.aiarc"}}
    folder = Path(__file__).resolve().parent
    job = "protection-fs"
    payload = {n: (folder / n).read_bytes() for n in ("windows_protection_fs.py", "windows_protection_fs_retry.py")}
    manifest = {"schema_version": 1, "previous_directory": matched.group(1), "previous_kit_sha256": PREVIOUS_KIT,
                "previous_receipt_sha256": sha256(ret["receipt.json"]).hexdigest(), "reuse": copied}
    retry = RUN / "ntfs-retry"
    write_kit(retry, payload, manifest, job, "windows_protection_fs_retry.py")
    launcher = retry / "windows-kit/START-PROTECTION-FS.cmd"
    cmd = launcher.read_bytes().decode("ascii")
    marker = '  "$results=Join-Path'
    if cmd.count(marker) != 1:
        raise ValueError("expected a single post-extraction/pre-execution insertion point")
    # Manifest came from the already digest-checked kit. Only copy into the new, empty
    # local scratch tree; never run from a previous writable directory or edit it.
    bootstrap = ('  "$manifest=Get-Content -LiteralPath (Join-Path $work \'manifest.json\') -Raw | ConvertFrom-Json; '
        '$previous=Join-Path $env:LOCALAPPDATA $manifest.previous_directory; '
        'foreach ($entry in $manifest.reuse.psobject.Properties) {'
        '$dst=Join-Path $work $entry.Name; $src=Join-Path $previous $entry.Name; '
        '$null=[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dst)); [IO.File]::Copy($src,$dst,$false); '
        'if ((Get-FileHash -LiteralPath $dst -Algorithm SHA256).Hash -ne $entry.Value) {throw \'Prior runtime or fixture digest mismatch.\'} };" ^\r\n')
    launcher.write_bytes(cmd.replace(marker, bootstrap + marker).encode("ascii"))
    print("launcher SHA-256", sha256(launcher.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
