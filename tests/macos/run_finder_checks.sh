#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
results="$PWD/target/phase2"
products="$PWD/target/macos/DerivedData/Build/Products"
mkdir -p "$results/app-swift-cache" "$products"
BUILD_DIR="$products" bash script/build_macos_core.sh
xcrun swiftc -O -parse-as-library -warnings-as-errors -swift-version 5 -target arm64-apple-macos14.0 \
    -module-cache-path "$results/app-swift-cache" \
    -import-objc-header crates/aiarc-ffi/include/aiarc.h \
    apps/macos/Shared/*.swift apps/macos/App/{AppLanguage,ArchiveModel}.swift tests/macos/FinderChecks.swift \
    -L"$products/rust-target/aarch64-apple-darwin/release" -laiarc_ffi -lc++ \
    -framework Security -framework SystemConfiguration -o "$results/finder-checks"
"$results/finder-checks" "$PWD" "$results"
