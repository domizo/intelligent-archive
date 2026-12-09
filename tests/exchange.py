"""Create or verify deterministic cross-platform T15 archives with the built CLI."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def populate(root):
    (root / "空").mkdir()
    (root / "data").mkdir()
    (root / "data" / "empty").touch()
    (root / "data" / "original").write_bytes(bytes(range(256)) * 4096 + b"tail")
    (root / "duplicate").write_bytes((root / "data" / "original").read_bytes())
    (root / "readme").write_bytes("Intelligent Archive\n復元テスト\n".encode())


def tree(root):
    return {p.relative_to(root).as_posix(): None if p.is_dir() else p.read_bytes()
            for p in root.rglob("*")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["create", "verify"])
    parser.add_argument("cli", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    cli = args.cli.resolve(strict=True)
    archive = args.archive.resolve()
    with tempfile.TemporaryDirectory() as work:
        source = Path(work).resolve() / "input"
        source.mkdir()
        populate(source)
        if args.mode == "create":
            subprocess.run([cli, "pack", source, "--output", archive], check=True)
        subprocess.run([cli, "verify", archive, "--full"], check=True)
        dest = Path(work).resolve() / "restored"
        subprocess.run([cli, "extract", archive, "--output", dest], check=True)
        if tree(source) != tree(dest):
            raise ValueError("exchanged paths or bytes differ")
    print(f"{args.mode} OK: {archive.name}")


if __name__ == "__main__":
    main()
