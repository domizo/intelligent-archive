#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ $# -gt 1 ]]; then
    echo 'Usage: build_macos_candidate.sh [output.dmg]' >&2
    exit 2
fi

root="$PWD"
build="$root/target/macos/candidate"
image="${1:-$build/Intelligent Archive.dmg}"
if [[ "$image" != *.dmg || -e "$image" || -L "$image" ]]; then
    echo 'Specify a new output path ending in .dmg.' >&2
    exit 2
fi
source ./script/macos_signing.sh
configure_macos_signing

mkdir -p "$build" "$(dirname "$image")"
image="$(cd "$(dirname "$image")" && pwd -P)/$(basename "$image")"
stage=$(mktemp -d "$(dirname "$image")/.candidate.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
payload="$stage/payload"
mkdir "$payload"

if [[ -x .local-ia/cargo/bin/cargo ]]; then
    source .local-ia/env
fi
export CARGO_NET_OFFLINE=true
sdk="$(xcode-select -p)"
target=aarch64-apple-darwin
swift_flags=$(python3 -B -c 'import shlex,sys; print(" ".join(shlex.quote(value) for value in sys.argv[1:]))' \
    -file-prefix-map "$root=aiarc-app" -file-prefix-map "$sdk=apple-sdk")
native_flags=$(python3 -B -c 'import shlex,sys; print(" ".join(shlex.quote(value) for value in sys.argv[1:]))' \
    "-ffile-prefix-map=$root=aiarc-app" "-ffile-prefix-map=$sdk=apple-sdk")
rust_flags=(
    "--remap-path-prefix=$root=aiarc-app"
    "--remap-path-prefix=$sdk=apple-sdk"
    "--remap-path-prefix=$(rustc --print sysroot)=rust-toolchain"
    "--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=cargo-home"
    "--remap-path-prefix=${RUSTUP_HOME:-$HOME/.rustup}=rustup-home"
)
if [[ -n "${TMPDIR:-}" ]]; then
    rust_flags+=("--remap-path-prefix=${TMPDIR%/}=build-temp")
fi
(
    # Cargo's encoded flags preserve embedded spaces in path prefixes.
    IFS=$'\x1f'
    export CARGO_ENCODED_RUSTFLAGS="${rust_flags[*]}"
    export CC_SHELL_ESCAPED_FLAGS=1
    export CFLAGS_aarch64_apple_darwin="$native_flags"
    export CXXFLAGS_aarch64_apple_darwin="$native_flags"
    xcodebuild -project apps/macos/IntelligentArchive.xcodeproj -scheme 'Intelligent Archive' \
        -configuration Release -destination 'platform=macOS,arch=arm64' \
        -derivedDataPath "$build/DerivedData" -disableAutomaticPackageResolution \
        SDK_STAT_CACHE_ENABLE=NO \
        "OTHER_SWIFT_FLAGS=\$(inherited) $swift_flags" build
)
base="$build/DerivedData/Build/Products/Release/Intelligent Archive.app"
app="$payload/Intelligent Archive.app"
ditto "$base" "$app"

python3 -B script/build_release_cli.py --target "$target" --target-dir "$build/cli-target" \
    --features mcp --remap-root "$sdk"
cli="$build/cli-target/$target/release/aiarc"
./script/embed_macos_local_ai.sh "$app" "$cli" "$build/ModuleCache"
./script/stage_macos_release_docs.sh "$payload" mcp
worker="$app/Contents/XPCServices/LocalAI.xpc"

# The Mach-O linker's debug map can retain object paths independently of Swift
# source-prefix mapping. Strip it from the staged copies before signing.
for bundle in "$app" "$worker" "$app/Contents/PlugIns/"*.appex; do
    executable=$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$bundle/Contents/Info.plist")
    xcrun strip -S "$bundle/Contents/MacOS/$executable"
done

sign_macos_artifact "$worker/Contents/Helpers/aiarc" --options runtime \
    --identifier dev.domizo.intelligentarchive.cli
sign_macos_artifact "$worker" --options runtime
python3 -B script/stage_dependency_notices.py --output "$stage/claude-notices" \
    --cli-features mcp --cli-only
python3 -B script/package_macos_claude_extension.py "$app" --notices "$stage/claude-notices"
for extension in "$app/Contents/PlugIns/"*.appex; do
    sign_macos_artifact "$extension" --options runtime \
        --entitlements apps/macos/Config/Extension.entitlements
done
sign_macos_artifact "$app" --options runtime --entitlements apps/macos/Config/App.entitlements
codesign --verify --deep --strict "$app"

for bundle in "$app" "$worker" "$app/Contents/PlugIns/"*.appex; do
    executable=$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$bundle/Contents/Info.plist")
    python3 -B script/check_release_paths.py --forbid "$root" --forbid "$sdk" \
        "$bundle/Contents/MacOS/$executable"
done
python3 -B script/check_release_paths.py --forbid "$root" --forbid "$sdk" \
    "$worker/Contents/Helpers/aiarc"

ln -s /Applications "$payload/Applications"
staged_image="$stage/$(basename "$image")"
hdiutil create -format UDZO -fs HFS+ -volname 'Intelligent Archive' -srcfolder "$payload" "$staged_image"
sign_macos_artifact "$staged_image"
hdiutil verify "$staged_image"

# Keep other candidates even if two builds finish at the same time.
mv -n "$staged_image" "$image"
if [[ -e "$staged_image" ]]; then
    echo 'Another candidate already occupies that path.' >&2
    exit 1
fi
shasum -a 256 "$image"
