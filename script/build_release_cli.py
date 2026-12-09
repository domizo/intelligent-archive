"""Build the release CLI offline with virtual source paths."""

import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile


TARGETS = (
    "aarch64-apple-darwin",
    "x86_64-unknown-linux-gnu",
    "x86_64-pc-windows-gnullvm",
)


def prefix_mappings(args, source, vendor, output, sysroot):
    roots = {}

    def add(path, label):
        if not path:
            return
        absolute = Path(path).expanduser().absolute()
        for alias in (absolute, absolute.resolve()):
            if alias.parent == alias:
                raise ValueError(f"cannot remap a filesystem root: {alias}")
            roots.setdefault(str(alias), label)

    add(source, "aiarc-source")
    add(vendor, "cargo-vendor")
    add(output, "cargo-build")
    add(sysroot, "rust-toolchain")
    add(os.environ.get("RUSTUP_HOME") or Path.home() / ".rustup", "rustup-home")
    add(os.environ.get("CARGO_HOME") or Path.home() / ".cargo", "cargo-home")
    for variable in ("SDKROOT", "TMPDIR", "TEMP", "TMP"):
        add(os.environ.get(variable), "build-environment")
    add(tempfile.gettempdir(), "build-temp")
    for index, path in enumerate(args.remap_root, 1):
        add(path, f"build-root-{index}")

    # Rust applies the last matching remap. More specific roots take precedence.
    return sorted(roots.items(), key=lambda mapping: (len(mapping[0]), mapping[0]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=TARGETS, required=True)
    parser.add_argument("--target-dir", type=Path, required=True)
    parser.add_argument("--vendor-dir", type=Path, help="use this vendored source tree instead of the local Cargo cache")
    parser.add_argument("--features", help="build with these features instead of all features")
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--remap-root", type=Path, action="append", default=[])
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    vendor = args.vendor_dir.resolve(strict=True) if args.vendor_dir else None
    output = args.target_dir.resolve()
    if not (source / "Cargo.lock").is_file():
        parser.error("expected a Cargo workspace with Cargo.lock")
    if vendor is not None and not vendor.is_dir():
        parser.error("expected --vendor-dir to be a directory")
    if output == source or output == vendor:
        parser.error("use a dedicated output directory")

    rustc = os.environ.get("RUSTC", "rustc")
    sysroot = subprocess.check_output([rustc, "--print", "sysroot"], cwd=source, text=True).strip()
    mappings = prefix_mappings(args, source, vendor, output, sysroot)
    rustflags = [f"--remap-path-prefix={original}={virtual}" for original, virtual in mappings]
    rustflags.extend(("-C", "strip=symbols"))

    # Cargo accepts encoded arguments so source paths with spaces remain intact.
    # cc-rs with shell escaping enabled preserves the same argument boundaries.
    env = os.environ.copy()
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(rustflags)
    env["CARGO_PROFILE_RELEASE_DEBUG"] = "0"
    env["CC_SHELL_ESCAPED_FLAGS"] = "1"
    native_flags = shlex.join([f"-ffile-prefix-map={original}={virtual}" for original, virtual in mappings])
    for variable in ("CFLAGS", "CXXFLAGS"):
        for suffix in (args.target, args.target.replace("-", "_")):
            env[f"{variable}_{suffix}"] = native_flags

    command = ["cargo"]
    if vendor is not None:
        # JSON quoting is valid for a TOML basic string and handles backslashes.
        command.extend([
            "--config", 'source.crates-io.replace-with="aiarc-vendored"',
            "--config", f"source.aiarc-vendored.directory={json.dumps(str(vendor), ensure_ascii=False)}",
        ])
    command.extend(["build", "--release", "--locked", "--offline", "-p", "aiarc-cli",
                    "--target", args.target, "--target-dir", str(output)])
    command.extend(["--features", args.features] if args.features else ["--all-features"])
    result = subprocess.run(
        command,
        cwd=source, env=env, check=False,
    )
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
