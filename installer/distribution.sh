#!/usr/bin/env bash
# Shared distribution detection; no package or system changes.
poedeploy_support_url='https://github.com/cyberpoe-uk/PoeDeck/issues'
poedeploy_detect_os() {
    local os_release="${1:-/etc/os-release}" arch_release="${2:-/etc/arch-release}"
    local ID='' ID_LIKE='' VERSION_ID='' VERSION_CODENAME='' PRETTY_NAME=''
    if [[ $# == 0 && ! -r "$os_release" ]]; then os_release=/usr/lib/os-release; fi
    POE_OS_ID=unknown POE_OS_VERSION=unknown POE_OS_CODENAME='' POE_OS_NAME=unknown POE_BACKEND=unsupported
    [[ -r "$os_release" ]] || return 1
    . "$os_release"
    POE_OS_ID=${ID:-unknown}
    POE_OS_VERSION=${VERSION_ID:-rolling/unknown}
    POE_OS_CODENAME=$VERSION_CODENAME
    POE_OS_NAME=${PRETTY_NAME:-$POE_OS_ID}
    # Preserve the previous Arch installer contract for systems with arch-release.
    if [[ -f "$arch_release" ]] && command -v pacman >/dev/null; then
        POE_BACKEND=pacman
        return 0
    fi
    case "$POE_OS_ID" in
        arch)
            command -v pacman >/dev/null && POE_BACKEND=pacman ;;
        debian|ubuntu)
            if command -v apt-get >/dev/null && command -v apt-cache >/dev/null &&
               command -v dpkg-query >/dev/null; then
                POE_BACKEND=apt
            fi ;;
    esac
    if [[ "$POE_BACKEND" == unsupported && " $ID_LIKE " == *" debian "* ]] &&
       command -v apt-get >/dev/null && command -v apt-cache >/dev/null && command -v dpkg-query >/dev/null; then
        POE_BACKEND=apt
    fi
    [[ "$POE_BACKEND" != unsupported ]]
}
poedeploy_support_message() {
    printf '%s\n' "PoeDeck: ${1:-This distribution or configuration is not yet supported.}" \
        "Detected: ${POE_OS_NAME:-unknown} (ID=${POE_OS_ID:-unknown}, version=${POE_OS_VERSION:-unknown})" \
        "Request support or report an installation problem on GitHub:" \
        "$poedeploy_support_url" \
        "Include the distribution, version, failed stage and relevant error output; redact secrets." >&2
}
