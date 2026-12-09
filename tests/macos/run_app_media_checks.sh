#!/bin/bash
set -euo pipefail
if [[ "$#" != 1 && ( "$#" != 2 || ( "${2:-}" != --text && "${2:-}" != --pdf ) ) ]]; then
    echo "Usage: $0 /path/to/fixture.aiarc [--text | --pdf]" >&2
    exit 2
fi
fixture="$(realpath "$1")"
shift
cd "$(dirname "$0")/../.."
root="$PWD/target/phase2"
lib="$PWD/target/macos/DerivedData/Build/Products/rust-target/aarch64-apple-darwin/release"
[[ -f "$fixture" && -f "$lib/libaiarc_ffi.a" ]]
mkdir -p "$root/app-swift-cache"
results=$(mktemp -d "$root/app-media-run.XXXXXX")
scratch=$(mktemp -d "$results/readonly.XXXXXX")
trap 'rmdir "$scratch"' EXIT

xcrun swiftc -parse-as-library -swift-version 5 -O -warnings-as-errors -target arm64-apple-macos14.0 \
    -module-cache-path "$root/app-swift-cache" -import-objc-header crates/aiarc-ffi/include/aiarc.h \
    -L"$lib" -laiarc_ffi -lc++ -framework Security -framework SystemConfiguration \
    apps/macos/Shared/*.swift apps/macos/App/{AppLanguage,ArchiveModel}.swift \
    tests/macos/ArchivePlaybackChecks.swift tests/macos/ArchiveTextPreviewChecks.swift \
    tests/macos/ArchivePDFPreviewChecks.swift \
    tests/macos/AppMediaChecks.swift -o "$results/probe"

shasum -a 256 "$fixture" > "$results/archive-before.sha256"
env TMPDIR="$scratch" /usr/bin/sandbox-exec -p '(version 1) (allow default) (deny file-write*) (deny network*)' \
    "$results/probe" "$fixture" "$scratch" "$@" | tee "$results/read-only.tsv"
shasum -a 256 "$fixture" > "$results/archive-after.sha256"
cmp "$results/archive-before.sha256" "$results/archive-after.sha256"
printf '%s\n' "$results"
