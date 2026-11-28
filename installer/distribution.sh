#!/usr/bin/env bash
# Shared distribution detection; no package or system changes.
poedeploy_support_url='https://github.com/cyberpoe-uk/PoeDeploy/issues'
poedeploy_detect_os() {
    local ID='' ID_LIKE='' VERSION_ID='' PRETTY_NAME=''
    POE_OS_ID=unknown POE_OS_VERSION=unknown POE_OS_NAME=unknown POE_BACKEND=unsupported
    [[ -r /etc/os-release ]] || return 1
    . /etc/os-release
    POE_OS_ID=${ID:-unknown}
    POE_OS_VERSION=${VERSION_ID:-rolling/unknown}
    POE_OS_NAME=${PRETTY_NAME:-$POE_OS_ID}
    # Preserve the previous Arch installer contract for systems with arch-release.
    if [[ -f /etc/arch-release ]] && command -v pacman >/dev/null; then
        POE_BACKEND=pacman
        return 0
    fi
    case "$POE_OS_ID" in
        arch)
            command -v pacman >/dev/null && POE_BACKEND=pacman ;;
        debian|kali|ubuntu)
            if command -v apt-get >/dev/null && command -v apt-cache >/dev/null &&
               command -v dpkg-query >/dev/null; then
                POE_BACKEND=apt
            fi ;;
    esac
    [[ "$POE_BACKEND" != unsupported ]]
}
poedeploy_support_message() {
    printf '%s\n' "PoeDeploy: ${1:-This distribution or configuration is not yet supported.}" \
        "Detected: ${POE_OS_NAME:-unknown} (ID=${POE_OS_ID:-unknown}, version=${POE_OS_VERSION:-unknown})" \
        "Request support or report an installation problem on GitHub:" \
        "$poedeploy_support_url" \
        "Include the distribution, version, failed stage and relevant error output; redact secrets." >&2
}
