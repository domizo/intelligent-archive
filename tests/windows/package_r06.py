"""Package the checked source snapshot, offline toolchain and Unix-produced archives for R06."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import zipfile


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main():
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=Path, required=True)
    parser.add_argument("--vendor", type=Path, required=True)
    parser.add_argument("--run", type=Path, default=root / "target/r06")
    args = parser.parse_args()
    run = args.run.resolve()
    source_manifest = run / "source-manifest.json"
    sources = json.loads(source_manifest.read_text())["files"]
    payload = {}
    for name, expected in sources.items():
        path = root / name
        if path.resolve().relative_to(root).as_posix() != name or digest(path) != expected:
            raise ValueError(f"source snapshot mismatch for {name}")
        payload["src/" + name] = path
    for prefix, directory in (("toolchain", args.toolchain), ("src/vendor", args.vendor)):
        if not directory.is_dir():
            raise ValueError(f"missing {directory}")
        for path in directory.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"unexpected link in {directory}: {path}")
            if path.is_file() and path.name != ".DS_Store":
                payload[f"{prefix}/{path.relative_to(directory).as_posix()}"] = path
    payload.update({
        "source-manifest.json": source_manifest,
        "r06.ps1": root / "tests/windows/r06.ps1",
        "inputs/macos.aiarc": run / "macos/macos.aiarc",
        "inputs/linux.aiarc": run / "linux/linux.aiarc",
    })
    if len({name.casefold() for name in payload}) != len(payload):
        raise ValueError("case-insensitive paths collide")

    output = run / "windows-kit"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=run) as work:
        kit = Path(work) / "r06-kit.zip"
        with zipfile.ZipFile(kit, "w", zipfile.ZIP_DEFLATED, compresslevel=5, strict_timestamps=False) as archive:
            for name, path in sorted(payload.items()):
                archive.write(path, name)
            archive.writestr("src/.cargo/config.toml", '[source.crates-io]\nreplace-with = "vendored"\n'
                             '[source.vendored]\ndirectory = "vendor"\n[net]\noffline = true\n')
        with zipfile.ZipFile(kit) as archive:
            bad = archive.testzip()
            if bad:
                raise ValueError(f"invalid CRC in {bad}")
        fingerprint = digest(kit)
        launcher = (root / "tests/windows/START-R06.cmd").read_bytes()
        if launcher.count(b"__KIT_SHA256__") != 1:
            raise ValueError("expected a single kit hash in the launcher template")
        cmd = Path(work) / "START-R06.cmd"
        cmd.write_bytes(launcher.replace(b"__KIT_SHA256__", fingerprint.encode()))
        kit.replace(output / kit.name)
        cmd.replace(output / cmd.name)
    (run / "windows-kit.sha256").write_text(f"{fingerprint}  windows-kit/r06-kit.zip\n")
    print(f"{output} ({(output / 'r06-kit.zip').stat().st_size:,} bytes), SHA-256 {fingerprint}")


if __name__ == "__main__":
    main()
