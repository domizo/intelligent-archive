#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -x .local-ia/cargo/bin/cargo ]]; then
    source .local-ia/env
fi
export MACOSX_DEPLOYMENT_TARGET=14.0
export CARGO_TARGET_DIR="${BUILD_DIR:?This script runs in the Xcode Rust Core target}/rust-target"
cargo build --locked --release --target aarch64-apple-darwin -p aiarc-ffi
