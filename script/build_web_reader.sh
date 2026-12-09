#!/bin/sh
# Build a static Web Reader directory for a local HTTP server.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

version=0.2.130
if ! command -v wasm-bindgen >/dev/null || [ "$(wasm-bindgen --version)" != "wasm-bindgen $version" ]; then
    printf '%s\n' "Install wasm-bindgen-cli $version and add it to PATH." >&2
    exit 1
fi

build="$root/target/phase4-web/build"
dist="$root/target/phase4-web/dist"
target=wasm32-unknown-unknown
export CC_wasm32_unknown_unknown="${CC_wasm32_unknown_unknown:-clang}"
export AR_wasm32_unknown_unknown="${AR_wasm32_unknown_unknown:-llvm-ar}"
# The system ar on macOS does not index Wasm object symbols for the final link.
if ! command -v "$AR_wasm32_unknown_unknown" >/dev/null; then
    printf '%s\n' "Add llvm-ar to PATH or set AR_wasm32_unknown_unknown to its path." >&2
    exit 1
fi
export CFLAGS_wasm32_unknown_unknown="${CFLAGS_wasm32_unknown_unknown:+$CFLAGS_wasm32_unknown_unknown }-ffile-prefix-map=$root=/build"
export CARGO_TARGET_WASM32_UNKNOWN_UNKNOWN_RUSTFLAGS="${CARGO_TARGET_WASM32_UNKNOWN_UNKNOWN_RUSTFLAGS:+$CARGO_TARGET_WASM32_UNKNOWN_UNKNOWN_RUSTFLAGS }-C link-arg=--max-memory=268435456 --remap-path-prefix=$root=/build"
cargo build --manifest-path bindings/web/Cargo.toml --target-dir "$build" --target "$target" --release --locked "$@"

mkdir -p "$dist/pkg"
wasm-bindgen --target web --out-dir "$dist/pkg" "$build/$target/release/aiarc_web.wasm"
cp apps/web/index.html apps/web/style.css apps/web/app.js apps/web/reader-worker.js "$dist/"
printf 'Static Web Reader prepared at %s\n' "$dist"
