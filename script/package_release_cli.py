"""Create or verify the standalone Windows and Linux CLI release archives."""

import argparse
import gzip
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
import zipfile

from stage_dependency_notices import ROOT, checksum, command_output, distribution_files, notice_bytes


WINDOWS = "x86_64-pc-windows-gnullvm"
LINUX = "x86_64-unknown-linux-gnu"
TARGETS = {WINDOWS: ("windows-x86_64", "aiarc.exe", ".zip"),
           LINUX: ("linux-x86_64", "aiarc", ".tar.gz")}
TAG = r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9]+(?:[.-][a-z0-9]+)*)?"
MIB = 1024 * 1024
MAX_MEMBER = 64 * MIB
MAX_ARCHIVE = 64 * MIB
MAX_PAYLOAD = 120 * MIB
WINDOWS_LICENSES = ("LICENSE.TXT", *(f"x86_64-w64-mingw32/share/mingw32/{name}" for name in (
    "COPYING", "COPYING.MinGW-w64-runtime.txt", "COPYING.MinGW-w64.txt", "COPYING.winpthreads.txt",
)))
LINUX_LICENSES = {"GPL-3": "common-licenses/GPL-3", "LGPL-2.1": "common-licenses/LGPL-2.1",
                  "libc6-copyright": "doc/libc6/copyright", "libgcc-s1-copyright": "doc/libgcc-s1/copyright"}
BUILD_INPUTS = ("Cargo.toml", "Cargo.lock", "rust-toolchain.toml", "crates")


def package_name(tag, target):
    platform, _, suffix = TARGETS[target]
    prefix = f"aiarc-{tag}-{platform}"
    return prefix, prefix + suffix


def regular_bytes(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError(f"expected a nonempty regular file within the size limit: {path.name}")
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) != info.st_size:
        raise ValueError(f"file size changed while reading {path.name}")
    return data


def check_binary(data, target):
    if len(data) >= 64:
        if target == LINUX and data.startswith(b"\x7fELF\x02\x01\x01"):
            kind = int.from_bytes(data[16:18], "little")
            machine = int.from_bytes(data[18:20], "little")
            if kind in (2, 3) and machine == 62 and int.from_bytes(data[24:32], "little"):
                return
        if target == WINDOWS and data.startswith(b"MZ"):
            header = int.from_bytes(data[60:64], "little")
            if 64 <= header <= len(data) - 26 and data[header:header + 6] == b"PE\0\0\x64\x86":
                flags = int.from_bytes(data[header + 22:header + 24], "little")
                if flags & 2 and not flags & 0x2000 and data[header + 24:header + 26] == b"\x0b\x02":
                    return
    raise ValueError(f"executable format or architecture does not match {target}")


def source_commit():
    commit = command_output("git", "rev-parse", "HEAD^{commit}").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("expected a Git commit for the release source")
    if (command_output("git", "diff", "--name-only", "HEAD", "--", *BUILD_INPUTS)
            or command_output("git", "ls-files", "--others", "--exclude-standard", "--", *BUILD_INPUTS)):
        raise ValueError("the release build inputs differ from the source commit")
    return commit


def readme(tag, commit, target, executable):
    if target == WINDOWS:
        platform = "Windows x64"
        support = "Windows x64. The executable is unsigned. / Windows x64向け。実行ファイルは未署名です。"
        run = f".\\{executable}"
    else:
        platform = "Linux x86_64"
        support = "Linux x86_64 with glibc 2.34 or later. / Linux x86_64、glibc 2.34 以降。"
        run = f"./{executable}"
    repo = "https://github.com/domizo/intelligent-archive"
    return f"""Intelligent Archive {tag} CLI for {platform}

{support}

Extract the archive and open a terminal in the extracted directory.
アーカイブを解凍し、展開先のディレクトリーでターミナルを開いてください。

    {run} --version
    {run} --help
    {run} list example.aiarc
    {run} verify example.aiarc --full

The release tag identifies this distribution. The executable displays its CLI version.
リリースタグは配布版の識別子です。実行ファイルはCLIのバージョンを表示します。

Source / ソース
{repo}/tree/{commit}

CLI guide / CLIの使い方
{repo}/blob/{commit}/docs/usage.en.md
{repo}/blob/{commit}/docs/usage.md
""".encode("utf-8")


def runtime_notices(target, directory):
    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("expected a runtime notice directory")
    if target == WINDOWS:
        title = "LLVM-MinGW UCRT x86_64 runtime support / Windows用ランタイム"
        sources = {name: name for name in WINDOWS_LICENSES}
    else:
        title = "Debian GNU startup and runtime support / Linux用ランタイム"
        if (root / "libc6").is_dir():
            sources = LINUX_LICENSES
            root = root.parent
        else:
            sources = {name: name for name in LINUX_LICENSES}
    texts = {name: notice_bytes(root, sources[name]) for name in sorted(sources)}
    appendix = f"\n{'=' * 72}\n{title}\n" + "".join(
        f"\n--- {name} ---\n{data.decode('utf-8').rstrip()}\n" for name, data in texts.items()
    )
    return appendix.encode("utf-8"), {"component": title, "notice_sha256": {
        name: checksum(data) for name, data in texts.items()
    }}


def release_payload(args, commit, executable, binary):
    vendor = args.vendor_dir.resolve(strict=True) if args.vendor_dir else None
    if vendor is not None and not vendor.is_dir():
        raise ValueError("expected a Cargo vendor directory")
    count, notices = distribution_files("all", True, target=args.target, vendor_dir=vendor)
    appendix, runtime = runtime_notices(args.target, args.runtime_dir)
    inventory = json.loads(notices["inventory.json"])
    # Use the committed blob so Git's Windows checkout line endings cannot change the identity.
    lock = subprocess.check_output(["git", "show", f"{commit}:Cargo.lock"], cwd=ROOT)
    inventory.update(
        source_commit=commit,
        cargo_lock_sha256=checksum(lock),
        binary={"name": executable, "bytes": len(binary), "sha256": checksum(binary)},
        native_toolchain_notices=runtime,
    )
    notices["THIRD-PARTY-NOTICES.txt"] += appendix
    notices["inventory.json"] = (json.dumps(inventory, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    private_markers = {b"file://", b".local-ia/"}
    for directory in (ROOT, Path(os.path.expanduser("~"))):
        # A numeric container user can have the filesystem root as its home.
        if directory.is_absolute() and directory != Path(directory.anchor):
            private_markers.update((directory.as_posix().encode(), str(directory).encode()))
    if any(marker in contents for contents in notices.values() for marker in private_markers):
        raise ValueError("release notices contain a local path")

    license_bytes = subprocess.check_output(["git", "show", f"{commit}:LICENSE"], cwd=ROOT)
    files = {executable: (binary, 0o755), "LICENSE": (license_bytes, 0o644),
             "README.txt": (readme(args.tag, commit, args.target, executable), 0o644)}
    files.update({f"third-party-licenses/{name}": (data, 0o644) for name, data in notices.items()})
    lengths = [len(data) for data, _ in files.values()]
    if not all(0 < n <= MAX_MEMBER for n in lengths) or sum(lengths) > MAX_PAYLOAD:
        raise ValueError("release files exceed their package limits or are empty")
    return count, files


def write_package(path, prefix, target, files):
    if target == WINDOWS:
        with zipfile.ZipFile(path, "x") as archive:
            for name, (data, mode) in sorted(files.items()):
                entry = zipfile.ZipInfo(f"{prefix}/{name}")
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | mode) << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, data)
        return
    with path.open("xb") as output, gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name, (data, mode) in sorted(files.items()):
                entry = tarfile.TarInfo(f"{prefix}/{name}")
                entry.size, entry.mode = len(data), mode
                archive.addfile(entry, io.BytesIO(data))


def ensure_new(path):
    if path.exists() or path.is_symlink():
        raise ValueError(f"output already exists: {path.name}")


def pack(args):
    prefix, name = package_name(args.tag, args.target)
    destination = args.output / name
    ensure_new(destination)
    commit = source_commit()
    binary = regular_bytes(args.binary, MAX_MEMBER)
    check_binary(binary, args.target)
    count, files = release_payload(args, commit, TARGETS[args.target][1], binary)
    if source_commit() != commit:
        raise ValueError("source commit changed during packaging")
    if args.output.is_symlink():
        raise ValueError("expected a real output directory")
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".aiarc-release-", dir=args.output) as temporary:
        stage = Path(temporary) / name
        write_package(stage, prefix, args.target, files)
        digest = checksum(regular_bytes(stage, MAX_ARCHIVE))
        os.link(stage, destination)
    print(f"Packaged {count} dependency notices from {commit}")
    print(f"{digest}  {name}")


def checksums(args):
    path = args.directory / "SHA256SUMS"
    if not args.verify:
        ensure_new(path)
    names = sorted(package_name(args.tag, target)[1] for target in TARGETS)
    expected = "".join(f"{checksum(regular_bytes(args.directory / name, MAX_ARCHIVE))}  {name}\n"
                       for name in names).encode("ascii")
    if args.verify:
        if regular_bytes(path, 64 * 1024) != expected:
            raise ValueError("SHA256SUMS does not match the two release archives")
    else:
        with tempfile.TemporaryDirectory(prefix=".aiarc-checksums-", dir=args.directory) as temporary:
            stage = Path(temporary) / path.name
            stage.write_bytes(expected)
            os.link(stage, path)
    print(expected.decode("ascii"), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack_parser = commands.add_parser("pack", help="create one release archive")
    pack_parser.add_argument("--tag", required=True)
    pack_parser.add_argument("--target", choices=TARGETS, required=True)
    pack_parser.add_argument("--binary", type=Path, required=True)
    pack_parser.add_argument("--runtime-dir", type=Path, required=True,
                             help="LLVM-MinGW root, Debian /usr/share/doc, or staged GNU runtime notices")
    pack_parser.add_argument("--vendor-dir", type=Path, help="the Cargo vendor directory used for the build")
    pack_parser.add_argument("--output", type=Path, required=True)
    checksum_parser = commands.add_parser("checksums", help="create or check SHA256SUMS for both archives")
    checksum_parser.add_argument("--tag", required=True)
    checksum_parser.add_argument("--directory", type=Path, required=True)
    checksum_parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if len(args.tag) > 80 or not re.fullmatch(TAG, args.tag):
        parser.error("invalid release tag")
    try:
        (pack if args.command == "pack" else checksums)(args)
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as error:
        parser.exit(1, f"CLI package: {error}\n")


if __name__ == "__main__":
    main()
