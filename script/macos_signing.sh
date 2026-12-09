# Shared Bash functions for signing staged macOS release artifacts.

configure_macos_signing() {
    local requested="${AIARC_DEVELOPER_ID--}" identities line fingerprint
    local matching_fingerprint='' matches=0
    local entry='^[[:space:]]*[0-9]+\)[[:space:]]+([0-9A-Fa-f]{40})[[:space:]]+"(Developer ID Application: [^"]+)"[[:space:]]*$'
    local requested_fingerprint=''

    macos_signing_requirement=''
    if [[ "$requested" == - ]]; then
        macos_signing_args=(--force --sign - --timestamp=none)
        return
    fi
    if [[ -z "$requested" ]]; then
        echo 'Set AIARC_DEVELOPER_ID to a Developer ID Application name or SHA-1 fingerprint, or use - for local ad-hoc signing.' >&2
        return 2
    fi
    if [[ "$requested" =~ ^[0-9A-Fa-f]{40}$ ]]; then
        requested_fingerprint=$(printf '%s' "$requested" | tr '[:lower:]' '[:upper:]')
    fi
    identities=$(LC_ALL=C security find-identity -v -p codesigning) || return
    while IFS= read -r line; do
        if [[ "$line" =~ $entry ]]; then
            fingerprint="${BASH_REMATCH[1]}"
            if [[ "$requested" == "${BASH_REMATCH[2]}" || "$requested_fingerprint" == "$fingerprint" ]]; then
                matching_fingerprint="$fingerprint"
                matches=$((matches + 1))
            fi
        fi
    done <<< "$identities"
    if [[ "$matches" != 1 ]]; then
        echo 'AIARC_DEVELOPER_ID must select one valid Developer ID Application identity by exact name or SHA-1 fingerprint.' >&2
        return 2
    fi

    macos_signing_args=(--force --sign "$matching_fingerprint" --timestamp)
    # Pin the actual signing certificate and require its Developer ID Application extension.
    macos_signing_requirement="=anchor apple generic and certificate leaf = H\"$matching_fingerprint\" and certificate leaf[field.1.2.840.113635.100.6.1.13] exists"
}

sign_macos_artifact() {
    local artifact="$1" details
    shift
    codesign "${macos_signing_args[@]}" "$@" "$artifact" || return
    if [[ -z "$macos_signing_requirement" ]]; then
        codesign --verify --strict "$artifact"
        return
    fi
    codesign --verify --strict --test-requirement "$macos_signing_requirement" "$artifact" || return
    details=$(LC_ALL=C codesign --display --verbose=4 "$artifact" 2>&1) || {
        printf '%s\n' "$details" >&2
        return 1
    }
    # The display calls a non-secure local signing date "Signed Time".
    if ! LC_ALL=C grep -qE '^Timestamp=.*[^[:space:]]' <<< "$details"; then
        printf 'No secure timestamp in signature: %s\n' "$artifact" >&2
        return 1
    fi
}
