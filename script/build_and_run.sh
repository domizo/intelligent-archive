#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode="${1:---run}"
case "$mode" in
    --build|--run|--verify|--build-local-ai|--local-ai) ;;
    *) echo 'Usage: build_and_run.sh [--build|--run|--verify|--build-local-ai|--local-ai [archive]]' >&2; exit 2 ;;
esac
derived="$PWD/target/macos/DerivedData"
app="$derived/Build/Products/Release/Intelligent Archive.app"
launch_app="$app"
if [[ "$mode" == --local-ai ]]; then
    launch_app="$PWD/target/macos/local-ai/Intelligent Archive Local AI.app"
fi
build_settings=()
if [[ "$mode" == --build-local-ai || "$mode" == --local-ai ]]; then
    build_settings+=(SDK_STAT_CACHE_ENABLE=NO)
fi
if [[ "$mode" != --build && "$mode" != --build-local-ai && -d "$launch_app" ]]; then
    # Only stop a previous launch from this build location.
    for pid in $(pgrep -x 'Intelligent Archive' || true); do
        if [[ "$(ps -p "$pid" -o comm=)" == "$launch_app/Contents/MacOS/Intelligent Archive" ]]; then kill "$pid"; fi
    done
fi
xcodebuild -project apps/macos/IntelligentArchive.xcodeproj -scheme 'Intelligent Archive' \
    -configuration Release -destination 'platform=macOS,arch=arm64' -derivedDataPath "$derived" \
    ${build_settings[@]+"${build_settings[@]}"} build
codesign --verify --deep --strict "$app"
if [[ "$mode" == --build-local-ai || "$mode" == --local-ai ]]; then
    ./script/stage_macos_local_ai.sh "$app"
    if [[ "$mode" == --local-ai ]]; then
        if [[ -n "${2:-}" ]]; then
            /usr/bin/open -n -a "$launch_app" -- "$2"
        else
            /usr/bin/open -n "$launch_app"
        fi
    fi
    exit 0
fi
if [[ "$mode" != --build ]]; then
    /usr/bin/open -n "$app"
    if [[ "$mode" == --verify ]]; then
        for ((i=0; i<30; i++)); do
            if pgrep -x 'Intelligent Archive' >/dev/null; then exit 0; fi
            sleep 0.2
        done
        echo 'LaunchServices did not start Intelligent Archive' >&2
        exit 1
    fi
fi
