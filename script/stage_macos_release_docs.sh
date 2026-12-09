#!/bin/bash
set -euo pipefail

if [[ $# -ne 2 || "$2" != mcp || ! -d "$1" ]]; then
    echo 'Usage: stage_macos_release_docs.sh <existing GUI payload directory> mcp' >&2
    exit 2
fi
payload="$(cd "$1" && pwd -P)"
cd "$(dirname "$0")/.."

if [[ -x .local-ia/cargo/bin/cargo ]]; then
    source .local-ia/env
fi

app="$payload/Intelligent Archive.app"
resources="$app/Contents/Resources"
for path in "$app" "$app/Contents" "$resources"; do
    if [[ ! -d "$path" || -L "$path" ]]; then
        echo "The staged app requires a real directory at $path" >&2
        exit 2
    fi
done
if [[ ! -f LICENSE || ! -s LICENSE || -L LICENSE ]]; then
    echo 'The release requires a regular, nonempty product LICENSE file.' >&2
    exit 2
fi

for path in "$payload/LICENSE" "$resources/LICENSE" "$payload/Getting Started.md" \
    "$payload/初回設定.md" "$payload/Third-Party Licenses" "$resources/Third-Party Licenses"; do
    if [[ -e "$path" || -L "$path" ]]; then
        echo "Distribution documents already exist at $path" >&2
        exit 2
    fi
done

python3 -B script/stage_dependency_notices.py --output "$payload/Third-Party Licenses" \
    --cli-features "$2"
cp -R "$payload/Third-Party Licenses" "$resources/Third-Party Licenses"
(
    # Protect existing files if a second process creates them after the preflight.
    set -o noclobber
    umask 022
    cat LICENSE > "$payload/LICENSE"
    cat "$payload/LICENSE" > "$resources/LICENSE"
    cat docs/macos-local-ai-setup.en.md > "$payload/Getting Started.md"
    cat docs/macos-local-ai-setup.md > "$payload/初回設定.md"
)
