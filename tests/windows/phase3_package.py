"""Assemble the native Windows Phase 3 kit from locally cached, pinned inputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

from package_r06 import digest


ROOT = Path(__file__).resolve().parents[2]
PYTHON_ZIP = "python-3.13.17-embed-amd64.zip"
PYTHON_SHA = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
FIXTURE_NAME = "mac-english-vector.aiarc"
FIXTURE_SHA = "b0f5abd78b215eda7682e768cea8219f71a730915860956df3c04e100fc4a9a4"
EVIDENCE = "docs/internal/evidence/phase3-local-2026-12-08.zip"


def add_runtime_options(parser):
    parser.add_argument("--exe", type=Path, default=ROOT / "target/x86_64-pc-windows-gnullvm/release/aiarc.exe")
    parser.add_argument("--python-zip", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    parser.add_argument("--readobj", type=Path, default=ROOT / ".local-ia/llvm-mingw-20261202-ucrt-macos-universal/bin/llvm-readobj")


def embedded_python(python_zip):
    if digest(python_zip) != PYTHON_SHA:
        raise ValueError("unexpected CPython distribution hash")
    payload = {}
    with zipfile.ZipFile(python_zip) as archive:
        for name in archive.namelist():
            if name != Path(name).name or name in (".", "..") or "\\" in name:
                raise ValueError("unexpected path in the embedded distribution")
            payload["python/" + name] = archive.read(name)
    return payload


def runtime_inputs(args):
    headers = subprocess.check_output([args.readobj, "--file-headers", "--coff-imports", args.exe], text=True)
    if "Machine: IMAGE_FILE_MACHINE_AMD64" not in headers or "Format: COFF-x86-64" not in headers:
        raise ValueError("the CLI must be a native Windows x64 executable")
    imports = sorted(line.strip().split()[-1].lower() for line in headers.splitlines() if line.startswith("  Name:"))
    known = {"kernel32.dll", "ntdll.dll", "bcryptprimitives.dll"}
    if not imports or any(name not in known and not name.startswith("api-ms-win-") for name in imports):
        raise ValueError(f"unexpected PE import list, check the runtime payload: {imports}")
    with zipfile.ZipFile(ROOT / EVIDENCE) as evidence:
        fixture = evidence.read("exchange/" + FIXTURE_NAME)
    if sha256(fixture).hexdigest() != FIXTURE_SHA:
        raise ValueError("unexpected Mac archive hash")
    payload = {
        FIXTURE_NAME: fixture,
        "aiarc.exe": args.exe.read_bytes(),
    }
    payload.update(embedded_python(args.python_zip))
    manifest = {
        "schema_version": 1,
        "archive_source": EVIDENCE + "/exchange/" + FIXTURE_NAME,
        "python_distribution": {"url": "https://www.python.org/ftp/python/3.13.17/" + PYTHON_ZIP, "sha256": PYTHON_SHA},
        "cli_imports": imports,
        "target": "x86_64-pc-windows-gnullvm",
    }
    return payload, manifest


def write_kit(run, payload, manifest, job, probe_args):
    files = {name: sha256(data).hexdigest() for name, data in sorted(payload.items())}
    manifest["files"] = files
    payload["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()

    run.mkdir(parents=True, exist_ok=True)
    output = run / "windows-kit"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=run) as temporary:
        kit = Path(temporary) / f"{job}-kit.zip"
        with zipfile.ZipFile(kit, "w") as archive:
            for name, data in sorted(payload.items()):
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data, compresslevel=6)
        with zipfile.ZipFile(kit) as archive:
            if archive.testzip() is not None or set(archive.namelist()) != set(payload):
                raise ValueError("kit CRC or member list mismatch")
            for name, expected in files.items():
                if sha256(archive.read(name)).hexdigest() != expected:
                    raise ValueError(f"kit member hash mismatch: {name}")
        fingerprint = digest(kit)
        template = (ROOT / "tests/windows/start-probe.cmd.in").read_text(encoding="ascii")
        if template.count("__KIT_SHA256__") != 1:
            raise ValueError("expected exactly one kit hash in the launcher template")
        cmd = Path(temporary) / f"START-{job.upper()}.cmd"
        launcher = template.replace("__JOB__", job).replace("__PROBE_ARGS__", probe_args)
        cmd.write_bytes(launcher.replace("__KIT_SHA256__", fingerprint).replace("\n", "\r\n").encode("ascii"))
        kit.replace(output / kit.name)
        cmd.replace(output / cmd.name)
    (run / "windows-kit.sha256").write_text(f"{fingerprint}  windows-kit/{job}-kit.zip\n")
    print(f"{output} ({(output / kit.name).stat().st_size:,} bytes), SHA-256 {fingerprint}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase3")
    add_runtime_options(parser)
    args = parser.parse_args()
    payload, manifest = runtime_inputs(args)
    payload.update({
        "phase3_probe.py": (ROOT / "tests/windows/phase3_probe.py").read_bytes(),
        "stdio.py": (ROOT / "crates/aiarc-mcp/tests/stdio.py").read_bytes(),
    })
    write_kit(args.run.resolve(), payload, manifest, "phase3",
              "phase3_probe.py aiarc.exe mac-english-vector.aiarc --receipt results/receipt.json")


if __name__ == "__main__":
    main()
