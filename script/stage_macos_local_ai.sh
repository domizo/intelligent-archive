#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

base_app="$1"
out="$PWD/target/macos/local-ai"
destination="$out/Intelligent Archive Local AI.app"
mkdir -p "$out"
stage=$(mktemp -d "$out/.stage.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
app="$stage/Intelligent Archive Local AI.app"
# Keep this separate from Finder's regular registered build and extensions.
mkdir "$app"
rsync -a --exclude '/Contents/PlugIns' "$base_app/" "$app/"
plist="$app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier dev.domizo.intelligentarchive.local-ai' "$plist"
/usr/libexec/PlistBuddy -c 'Set :CFBundleName Intelligent Archive Local AI' "$plist"
/usr/libexec/PlistBuddy -c 'Delete :NSServices' -c 'Delete :UTExportedTypeDeclarations' \
    -c 'Delete :CFBundleDocumentTypes' "$plist"

if [[ -x .local-ia/cargo/bin/cargo ]]; then
    source .local-ia/env
fi
cargo build --release --locked -p aiarc-cli --features mcp --target-dir "$PWD/target"
./script/embed_macos_local_ai.sh "$app" target/release/aiarc "$out/module-cache"
worker="$app/Contents/XPCServices/LocalAI.xpc"
codesign --force --sign - --options runtime "$worker/Contents/Helpers/aiarc"
codesign --force --sign - --options runtime "$worker"
python3 -B script/package_macos_claude_extension.py "$app"
codesign --force --sign - --options runtime --entitlements apps/macos/Config/App.entitlements "$app"
codesign --verify --deep --strict "$app"
if [[ -d "$destination" ]]; then
    mv "$destination" "$stage/previous.app"
fi
if ! mv "$app" "$destination"; then
    if [[ -d "$stage/previous.app" ]]; then mv "$stage/previous.app" "$destination"; fi
    exit 1
fi
printf '%s\n' "$destination"
