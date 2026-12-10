#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 && $# -ne 4 ]] || [[ $# -eq 4 && $3 != --vendor-dir ]]; then
    printf 'Usage: bash script/build_linux_release_cli.sh TAG OUTPUT_DIRECTORY [--vendor-dir DIRECTORY]\n' >&2
    exit 2
fi
tag=$1
if [[ ${#tag} -gt 80 || ! $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9]+([.-][a-z0-9]+)*)?$ ]]; then
    printf 'Use a release tag such as v0.2.2 or v0.2.2-rc.1.\n' >&2
    exit 2
fi

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
mkdir -p -- "$2"
output=$(cd -- "$2" && pwd -P)
filename="aiarc-$tag-linux-x86_64.tar.gz"
artifact="$output/$filename"
if [[ -e $artifact || -L $artifact ]]; then
    printf 'The target archive already exists. Choose a new output directory.\n' >&2
    exit 2
fi

stage=$(mktemp -d "$output/.linux-cli.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
# OCI index for the official rust:1.100.1-bookworm image.
image='docker.io/library/rust:1.100.1-bookworm@sha256:e8e9a26557403bec5a37ba8b0c3f57ec0992f984ade7dee820071ab418a86b85'
docker_args=(
    --rm --platform linux/amd64 --cap-drop ALL --security-opt no-new-privileges
    --read-only --tmpfs /tmp:rw,exec,nosuid,nodev,mode=1777
    --user "$(id -u):$(id -g)" --workdir /release-source
    --env CARGO_HOME=/release-work/cargo --env CARGO_TARGET_DIR=/release-work/build
    --env RUSTUP_TOOLCHAIN=1.100.1-x86_64-unknown-linux-gnu
    --mount "type=bind,source=$project,target=/release-source,readonly"
    --mount "type=bind,source=$stage,target=/release-work"
)
if [[ $# -eq 4 ]]; then
    vendor=$(cd -- "$4" && pwd -P)
    docker_args+=(--mount "type=bind,source=$vendor,target=/release-vendor,readonly")
    set -- "$tag" --vendor-dir /release-vendor
else
    docker run "${docker_args[@]}" --pull missing "$image" cargo fetch --locked
    set -- "$tag"
fi

docker run "${docker_args[@]}" --interactive --pull never --network none \
    --env CARGO_NET_OFFLINE=true "$image" /bin/bash -s -- "$@" <<'BASH'
set -euo pipefail
tag=$1
shift
test "$(uname -m)" = x86_64
target=x86_64-unknown-linux-gnu
build=/release-work/build
binary="$build/$target/release/aiarc"

python3 -B script/build_release_cli.py --target "$target" --target-dir "$build" \
    --remap-root /usr/include --remap-root /usr/lib/gcc "$@"
python3 -B script/check_release_paths.py "$binary" \
    --forbid /release-source --forbid /release-work --forbid /release-vendor \
    --forbid /usr/local/cargo --forbid /usr/local/rustup \
    --forbid /usr/include --forbid /usr/lib/gcc

python3 -B script/package_release_cli.py pack --tag "$tag" --target "$target" \
    --binary "$binary" --runtime-dir /usr/share/doc --output /release-work "$@"
BASH

# Keep the finished package and let link creation fail if the name was taken.
ln -- "$stage/$filename" "$artifact"
printf '%s\n' "$artifact"
