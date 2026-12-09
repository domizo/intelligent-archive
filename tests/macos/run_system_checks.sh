#!/bin/bash
# Run after installing the application and creating the Finder fixtures.
set -euo pipefail
cd "$(dirname "$0")/../.."
root="$PWD/target/phase2"
lib="$PWD/target/macos/DerivedData/Build/Products/rust-target/aarch64-apple-darwin/release"
samples=("$root"/finder-samples/*.aiarc)
[[ -f "${samples[0]}" && -f "$lib/libaiarc_ffi.a" ]]
mkdir -p "$root/preview" "$root/app-swift-cache"
opts=(-parse-as-library -swift-version 5 -O -warnings-as-errors -target arm64-apple-macos14.0
      -module-cache-path "$root/app-swift-cache")
bridge=(-import-objc-header crates/aiarc-ffi/include/aiarc.h -L"$lib" -laiarc_ffi)
xcrun swiftc "${opts[@]}" "${bridge[@]}" apps/macos/Shared/*.swift \
    apps/macos/Preview/*.swift tests/macos/PreviewRender.swift -o "$root/preview-render"
xcrun swiftc "${opts[@]}" tests/macos/SystemThumbnail.swift -o "$root/system-thumbnail"
xcrun swiftc "${opts[@]}" "${bridge[@]}" apps/macos/Shared/ArchiveBridge.swift \
    tests/macos/ReadOnlyChecks.swift -o "$root/read-only"

scratch=$(mktemp -d "$root/readonly.XXXXXX")
trap 'rmdir "$scratch"' EXIT
env TMPDIR="$scratch" /usr/bin/sandbox-exec -p '(version 1) (allow default) (deny file-write*)' \
    "$root/read-only" "$scratch" "${samples[@]}" > "$root/preview/read-only.tsv"
printf 'invalid archive\n' > "$root/corrupt-header.aiarc"
"$root/preview-render" "$root/preview" "${samples[@]}" "$root/corrupt-header.aiarc" > "$root/preview/render.tsv"
"$root/system-thumbnail" "$root/preview" "${samples[@]}" > "$root/preview/system-thumbnail.tsv"
