#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

app="$1"
cli="$2"
module_cache="$3"
worker="$app/Contents/XPCServices/LocalAI.xpc"
resources="$worker/Contents/Resources/LocalAI"
mkdir -p "$worker/Contents/MacOS" "$resources/CodexSkill" "$worker/Contents/Helpers"
cp apps/macos/LocalAI/Info.plist "$worker/Contents/Info.plist"
cp script/local_codex.py "$resources/local_codex.py"
cp integrations/skills/intelligent-archive/SKILL.md "$resources/CodexSkill/SKILL.md"
cp integrations/skills/intelligent-archive/releases.json "$resources/CodexSkill/releases.json"
cp apps/macos/Claude/manifest.json "$resources/ClaudeExtension.json"
cp "$cli" "$worker/Contents/Helpers/aiarc"
xcrun swiftc -O -target arm64-apple-macosx14.0 -module-cache-path "$module_cache" \
    -file-prefix-map "$PWD=aiarc-app" -file-prefix-map "$(xcode-select -p)=apple-sdk" \
    apps/macos/App/LocalAIProtocol.swift apps/macos/LocalAI/*.swift \
    -framework Security -o "$worker/Contents/MacOS/LocalAI"
