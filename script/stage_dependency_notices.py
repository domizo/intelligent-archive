"""Stage third-party notices for the macOS arm64 app or a standalone CLI offline."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parent.parent
TARGET = "aarch64-apple-darwin"
CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"
NOTICE_NAME = re.compile(r"^(?:licen[cs]e|copying|copyright|notice|unlicense|authors)(?:[._-]|$)", re.I)
LICENSE_NAME = re.compile(r"^(?:licen[cs]e|copying|unlicense)(?:[._-]|$)", re.I)
TREE_PACKAGE = re.compile(r"^([A-Za-z0-9_-]+) v([0-9]\S*)(?: \(.+\))?$")
NATIVE_NOTICES = {
    "aws-lc-rs": ("LICENSE",),
    "aws-lc-sys": ("aws-lc/LICENSE", "aws-lc/third_party/fiat/LICENSE"),
    "libsqlite3-sys": ("LICENSE",),
    "zstd-sys": ("zstd/COPYING", "zstd/LICENSE"),
}
RUST_LICENSES = ("Apache-2.0", "BSD-2-Clause", "LLVM-exception", "MIT", "Unicode-3.0")
MAX_NOTICE_BYTES = 8 * 1024 * 1024


def command_output(*command):
    return subprocess.check_output(command, cwd=ROOT, text=True, encoding="utf-8")


def cargo_output(*args, vendor_dir=None):
    command = ["cargo"]
    if vendor_dir is not None:
        command.extend([
            "--config", 'source.crates-io.replace-with="aiarc-vendored"',
            "--config", f"source.aiarc-vendored.directory={json.dumps(str(vendor_dir), ensure_ascii=False)}",
        ])
    return command_output(*command, args[0], "--locked", "--offline", "--color", "never", *args[1:])


def package_tree(package, flags, target, vendor_dir):
    tree = cargo_output(
        "tree", "--package", package, "--target", target, "--edges", "normal,no-proc-macro",
        "--prefix", "none", "--format", "{p}\t{f}", *flags, vendor_dir=vendor_dir,
    )
    packages = defaultdict(set)
    for line in tree.splitlines():
        display_name, _, features = line.partition("\t")
        match = TREE_PACKAGE.fullmatch(display_name)
        if not match:
            raise ValueError("unrecognized package in Cargo's normal dependency tree")
        features = features.removesuffix("(*)").strip()
        packages[match.groups()].update(features.split(",") if features else ())
    if not any(name == package for name, _ in packages):
        raise ValueError(f"Cargo returned no dependency tree for {package}")
    return packages


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def notice_bytes(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"missing or out-of-tree notice {relative}")
    with path.open("rb") as stream:
        data = stream.read(MAX_NOTICE_BYTES + 1)
    if len(data) > MAX_NOTICE_BYTES:
        raise ValueError(f"notice exceeds the size limit: {relative}")
    if not data.decode("utf-8").strip():
        raise ValueError(f"empty notice {relative}")
    return data


def package_notices(package, features):
    root = Path(package["manifest_path"]).parent.resolve()
    name = package["name"]
    paths = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if NOTICE_NAME.match(path.name) and path.is_file()
    }
    license_file = package["license_file"]
    if license_file:
        path = (root / license_file).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Cargo license-file points outside the packaged sources")
        paths.add(path.relative_to(root).as_posix())
    if not (package["license"] or license_file):
        raise ValueError("Cargo metadata does not declare a license")
    if not (license_file or any("/" not in path and LICENSE_NAME.match(path) for path in paths)):
        raise ValueError("the locked source has no license text")

    if package["links"]:
        if name not in NATIVE_NOTICES:
            raise ValueError(f"native component {package['links']} needs a notice review")
        paths.update(NATIVE_NOTICES[name])

    notices = {path: notice_bytes(root, path) for path in sorted(paths)}
    if name == "libsqlite3-sys":
        if "bundled" not in features or "bundled-sqlcipher" in features:
            raise ValueError("SQLite link mode changed and needs a notice review")
        # The bundled C amalgamation is public domain, separate from the Rust wrapper's MIT license.
        # Preserve the authoritative public-domain statement supplied by the upstream crate.
        readme = notice_bytes(root, "README.md")
        statement = re.search(rb"(?m)^- If `--features=bundled`[^\r\n]*public domain[^\r\n]*", readme)
        if not statement:
            raise ValueError("the bundled SQLite public-domain notice is missing")
        notices["README.md (bundled SQLite notice excerpt)"] = statement[0]
    return notices


def collect_packages(graphs, metadata):
    candidates = defaultdict(list)
    for package in metadata["packages"]:
        candidates[package["name"], package["version"]].append(package)

    sections = []
    inventory = []
    for name, version in sorted(set().union(*graphs.values())):
        key = (name, version)
        label = f"{name} {version}"
        matching = candidates[key]
        if len(matching) != 1:
            raise ValueError(f"cannot uniquely match {label} to locked Cargo sources")
        package = matching[0]
        if package["id"] in metadata["workspace_members"]:
            continue
        if package["source"] != CRATES_IO:
            raise ValueError(f"unsupported Cargo source for {label}")
        builds = {name: sorted(tree[key]) for name, tree in graphs.items() if key in tree}
        features = set().union(*builds.values())
        try:
            notices = package_notices(package, features)
        except (ValueError, OSError) as error:
            raise ValueError(f"{label}: {error}") from error
        record = {
            "name": name,
            "version": version,
            "license": package["license"] or f"See {package['license_file']}",
            "authors": package["authors"],
            "source": f"https://crates.io/crates/{name}/{version}",
            "builds": builds,
            "notices": {path: checksum(data) for path, data in notices.items()},
        }
        inventory.append(record)
        sections.append(f"\n{'=' * 72}\n{label}\nLicense / ライセンス: {record['license']}\n{record['source']}\n")
        if record["authors"]:
            sections.append(f"Upstream authors / 上流の著者: {', '.join(record['authors'])}\n")
        for path, data in notices.items():
            sections.append(f"\n--- {path} ---\n{data.decode('utf-8').rstrip()}\n")
    if not inventory:
        raise ValueError("Cargo returned no third-party dependencies")
    return inventory, sections


def rust_standard_library():
    rustc = os.environ.get("RUSTC") or "rustc"
    sysroot = Path(command_output(rustc, "--print", "sysroot").strip())
    docs = (sysroot / "share" / "doc" / "rust").resolve()
    try:
        upstream = notice_bytes(docs, "COPYRIGHT-library.html")
        licenses = {name: notice_bytes(docs, f"licenses/{name}.txt") for name in RUST_LICENSES}
    except (ValueError, OSError) as error:
        raise ValueError("Rust Standard Library notices require the matching rust-docs component") from error
    version = command_output(rustc, "--version").strip()
    details = {
        "toolchain": version,
        "notice": "RUST-STANDARD-LIBRARY.html",
        "notice_sha256": checksum(upstream),
        "license_text_sha256": {name: checksum(data) for name, data in licenses.items()},
    }
    sections = [
        f"\n{('=' * 72)}\nRust Standard Library / Rust標準ライブラリ\n{version}\n"
        "See RUST-STANDARD-LIBRARY.html for the authorship, licenses and exceptions from the Rust toolchain.\n"
        "著作権表示、ライセンス、例外の詳細は同梱の RUST-STANDARD-LIBRARY.html を参照してください。\n"
    ]
    for name, data in licenses.items():
        sections.append(f"\n--- {name} ---\n{data.decode('utf-8').rstrip()}\n")
    return upstream, details, sections


def distribution_files(cli_features, cli_only, *, target=TARGET, vendor_dir=None):
    cli_flags = ["--all-features"] if cli_features == "all" else ["--features", "mcp"]
    metadata_flags = ["--all-features"] if cli_features == "all" else ["--features", "aiarc-cli/mcp"]
    lock_digest = checksum((ROOT / "Cargo.lock").read_bytes())
    graphs = {"aiarc-cli": package_tree("aiarc-cli", cli_flags, target, vendor_dir)}
    if not cli_only:
        graphs["aiarc-ffi"] = package_tree("aiarc-ffi", [], target, vendor_dir)
    metadata = json.loads(cargo_output(
        "metadata", "--format-version", "1", "--filter-platform", target, *metadata_flags, vendor_dir=vendor_dir,
    ))
    packages, sections = collect_packages(graphs, metadata)
    upstream, rust, rust_sections = rust_standard_library()
    if checksum((ROOT / "Cargo.lock").read_bytes()) != lock_digest:
        raise ValueError("Cargo.lock changed while collecting notices")

    inventory = {
        "target": target,
        "profiles": {name: "default" if name == "aiarc-ffi" else cli_features for name in graphs},
        "cargo_lock_sha256": lock_digest,
        "graph": "Cargo normal edges, without host-only procedural macros",
        "packages": packages,
        "rust_standard_library": rust,
    }
    components = " + ".join(graphs)
    introduction = (
        "Intelligent Archive — Third-party notices / サードパーティーライセンス\n\n"
        f"Distribution / 配布構成: {components}, aiarc-cli features: {cli_features}, {target}\n"
        f"Third-party Cargo packages / サードパーティーCargoパッケージ: {len(packages)}\n\n"
        "This file reproduces upstream dependency notices from the locked distribution sources.\n"
        "Upstream license alternatives are reproduced as declared by each package.\n"
        "Use inventory.json for the package list, build profiles and source notice SHA-256 values.\n"
        "以下は、配布ビルドで使う固定済みの依存ソースに含まれる上流のライセンス表示です。\n"
        "選択肢がある場合はパッケージの宣言どおりに記載しています。\n"
        "パッケージ一覧、ビルド構成、各通知のSHA-256は同梱の inventory.json を参照してください。\n"
    )
    return len(packages), {
        "THIRD-PARTY-NOTICES.txt": (introduction + "".join(sections + rust_sections)).encode("utf-8"),
        "inventory.json": (json.dumps(inventory, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        "RUST-STANDARD-LIBRARY.html": upstream,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new notice directory with an existing parent")
    parser.add_argument("--cli-features", choices=("mcp", "all"), required=True)
    parser.add_argument("--cli-only", action="store_true", help="stage only the standalone CLI notices")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("the notice output directory must not already exist")
    if not args.output.parent.is_dir():
        parser.error("the notice output directory's parent must exist")
    try:
        count, files = distribution_files(args.cli_features, args.cli_only)
        args.output.mkdir()
        created = []
        try:
            for name, data in files.items():
                path = args.output / name
                with path.open("xb") as output:
                    created.append(path)
                    output.write(data)
        except BaseException:
            for path in created:
                path.unlink()
            args.output.rmdir()
            raise
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Dependency notices: {error}\n")
    print(f"Staged {count} third-party Cargo packages and the Rust Standard Library notices.")


if __name__ == "__main__":
    main()
