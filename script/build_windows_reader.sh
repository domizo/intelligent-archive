#!/bin/sh
# Build the existing C ABI for the portable Windows viewer. See docs/windows.md for LLVM-MinGW setup.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
export CC_x86_64_pc_windows_gnullvm="${CC_x86_64_pc_windows_gnullvm:-x86_64-w64-mingw32-clang}"
export AR_x86_64_pc_windows_gnullvm="${AR_x86_64_pc_windows_gnullvm:-llvm-ar}"
export CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER="${CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER:-x86_64-w64-mingw32-clang}"
export CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_RUSTFLAGS="${CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_RUSTFLAGS:+$CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_RUSTFLAGS }--remap-path-prefix=$root=/build"
export CFLAGS_x86_64_pc_windows_gnullvm="${CFLAGS_x86_64_pc_windows_gnullvm:+$CFLAGS_x86_64_pc_windows_gnullvm }-ffile-prefix-map=$root=/build"
target=x86_64-pc-windows-gnullvm
dist=target/phase4-windows/dist
cargo rustc --target-dir target -p aiarc-ffi --lib --crate-type cdylib --locked --offline --release --target "$target"
mkdir -p "$dist"
llvm-strip --strip-debug -o "$dist/aiarc_ffi.dll" "target/$target/release/aiarc_ffi.dll"
