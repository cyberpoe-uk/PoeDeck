#!/usr/bin/env bash
# Repository checks are deliberately independent of the desktop and bootloader.
# APT refreshes metadata, not packages. Pacman refreshes only a temporary DB.
poedeploy_repo_error() {
    poedeploy_support_message "$1"
    return 1
}

poedeploy_apt_packages_available() {
    local package candidate versions
    for package in "$@"; do
        candidate=$(LC_ALL=C apt-cache policy "$package" | awk '/Candidate:/ && !found {print $2; found=1}') || return 1
        versions=$(LC_ALL=C apt-cache madison "$package") || return 1
        if [[ -z "$candidate" || "$candidate" == '(none)' || -z "$versions" ]] ||
           ! awk -F '|' -v want="$candidate" '{gsub(/^[ \t]+|[ \t]+$/, "", $2); if ($2 == want) found=1} END {exit !found}' <<< "$versions"; then
            poedeploy_repo_error "No downloadable APT candidate for $package. Check your distribution repositories."
            return 1
        fi
    done
}

poedeploy_apt_default_sources() {
    local codename="${POE_OS_CODENAME:-}" uri security suites components keyring arch
    case "${POE_OS_ID:-}" in
        kali)
            [[ "$codename" == kali-rolling ]] || return 1
            uri=https://http.kali.org/kali
            suites=kali-rolling
            components='main contrib non-free non-free-firmware'
            keyring=kali-archive-keyring.gpg
            ;;
        debian)
            case "${POE_OS_VERSION:-}:$codename" in 12:bookworm|13:trixie) ;; *) return 1 ;; esac
            uri=https://deb.debian.org/debian
            security=https://security.debian.org/debian-security
            suites="$codename $codename-updates"
            components='main non-free-firmware'
            keyring=debian-archive-keyring.gpg
            ;;
        ubuntu)
            case "${POE_OS_VERSION:-}:$codename" in 22.04:jammy|24.04:noble|26.04:resolute) ;; *) return 1 ;; esac
            arch=$(dpkg --print-architecture) || return 1
            case "$arch" in
                amd64|i386) uri=https://archive.ubuntu.com/ubuntu; security=https://security.ubuntu.com/ubuntu ;;
                arm64|armhf|ppc64el|riscv64|s390x) uri=https://ports.ubuntu.com/ubuntu-ports; security=$uri ;;
                *) return 1 ;;
            esac
            suites="$codename $codename-updates"
            components='main restricted universe multiverse'
            keyring=ubuntu-archive-keyring.gpg
            ;;
        *) return 1 ;;
    esac
    keyring="${1:-/usr/share/keyrings}/$keyring"
    [[ -s "$keyring" && -r "$keyring" ]] || return 1
    printf 'Types: deb\nURIs: %s\nSuites: %s\nComponents: %s\nSigned-By: %s\n' \
        "$uri" "$suites" "$components" "$keyring"
    if [[ -n "${security:-}" ]]; then
        printf '\nTypes: deb\nURIs: %s\nSuites: %s-security\nComponents: %s\nSigned-By: %s\n' \
            "$security" "$codename" "$components" "$keyring"
    fi
}

poedeploy_apt_has_indexes() {
    local targets identifier file available=false
    targets=$(LC_ALL=C apt-get indextargets --format '$(IDENTIFIER)|$(FILENAME)') ||
        return 2
    while IFS='|' read -r identifier file; do
        if [[ "$identifier" == Packages && -n "$file" && -s "$file" && -r "$file" ]]; then
            available=true
            break
        fi
    done <<< "$targets"
    [[ "$available" == true ]]
}

poedeploy_apt_refresh_indexes() {
    # Error-Mode=any prevents a stale index masking an unreachable repository.
    sudo apt-get -o APT::Update::Error-Mode=any update ||
        { poedeploy_repo_error 'APT repository refresh failed. Check sources, network, DNS and signing keys.'; return 1; }
}

poedeploy_apt_restore_sources() (
    local uris layout sources answer temporary destination keep=false
    local parts="${1:-/etc/apt/sources.list.d}"
    uris=$(LC_ALL=C apt-get --print-uris update) || return 1
    if awk '$2 ~ /_Packages$/ { found = 1 } END { exit !found }' <<< "$uris"; then
        poedeploy_repo_error 'APT has configured binary repositories but no usable indexes. Check those repositories before retrying.'
        return 1
    fi
    layout=$(apt-config shell LIST Dir::Etc::sourcelist/f PARTS Dir::Etc::sourceparts/d) || return 1
    if [[ "$layout" != $'LIST=\'/etc/apt/sources.list\'\nPARTS=\'/etc/apt/sources.list.d/\'' ]]; then
        poedeploy_repo_error 'Automatic source recovery requires the standard APT configuration paths.'
        return 1
    fi
    sources=$(poedeploy_apt_default_sources) ||
        { poedeploy_repo_error 'No usable APT indexes and no verified default source configuration for this release and keyring.'; return 1; }
    destination="$parts/poedeploy-${POE_OS_ID}.sources"
    [[ ! -e "$destination" && ! -L "$destination" ]] ||
        { poedeploy_repo_error "Review the existing $destination before retrying."; return 1; }
    printf 'No active binary sources. Proposed configuration for %s:\n%s\n' "$destination" "$sources"
    declare -F ui_prompt >/dev/null &&
        ui_prompt answer 'Add these official repositories and refresh APT? [y/N]: ' &&
        [[ "$answer" =~ ^([Yy]|[Yy][Ee][Ss])$ ]] || return 1
    temporary=$(sudo mktemp "$parts/.poedeploy-XXXXXXXX") || return 1
    trap '
        if [[ "$keep" == false && "$temporary" -ef "$destination" ]]; then
            sudo rm -- "$destination" || printf "Could not remove %s after failed validation.\n" "$destination" >&2
        fi
        sudo rm -f -- "$temporary"
    ' EXIT
    printf '%s\n' "$sources" | sudo tee "$temporary" >/dev/null || return 1
    sudo chmod 0644 "$temporary" && sudo ln -T -- "$temporary" "$destination" || return 1
    if ! poedeploy_apt_refresh_indexes || ! poedeploy_apt_has_indexes; then
        poedeploy_repo_error 'The added sources could not be validated.'
        return 1
    fi
    keep=true
    printf 'APT sources restored in %s\n' "$destination"
)

poedeploy_apt_preflight() {
    local status
    printf '%s\n' 'Checking configured APT repositories (no package installation)...'
    poedeploy_apt_refresh_indexes || return 1
    if poedeploy_apt_has_indexes; then
        :
    else
        status=$?
        [[ "$status" == 1 ]] ||
            { poedeploy_repo_error 'APT sources could not be read.'; return 1; }
        poedeploy_apt_restore_sources ||
            { poedeploy_repo_error 'No usable APT binary package indexes. Configure official distribution sources before retrying.'; return 1; }
    fi
    poedeploy_apt_validate_transaction "$@" || return 1
    printf '%s\n' 'APT repository preflight passed.'
}

poedeploy_apt_validate_transaction() {
    local plan
    (( $# )) || return 0
    poedeploy_apt_packages_available "$@" || return 1
    plan=$(LC_ALL=C sudo apt-get -s --no-remove --no-install-recommends install -- "$@") ||
        { poedeploy_repo_error 'APT cannot resolve the selected packages without removals.'; return 1; }
    printf '%s\n' "$plan"
    # Boot packages can run maintainer scripts that write to a shared ESP.
    if grep -Eq '^(Inst|Conf|Remv) (grub[^ :]*|shim[^ :]*|systemd-boot[^ :]*|linux-image[^ :]*|linux-base|mokutil|efibootmgr|fwupd[^ :]*|initramfs-tools[^ :]*|dracut[^ :]*)([ :]|$)' <<< "$plan"; then
        poedeploy_repo_error 'The APT transaction includes boot packages. Resolve that transaction separately before using PoeDeploy.'
        return 1
    fi
}

poedeploy_pacman_preflight() (
    local repos temp package repo
    command -v pacman-conf >/dev/null ||
        { poedeploy_repo_error 'pacman-conf is missing.'; return 1; }
    repos=$(pacman-conf --repo-list) ||
        { poedeploy_repo_error 'Pacman configuration could not be read.'; return 1; }
    [[ -n "$repos" ]] ||
        { poedeploy_repo_error 'No Pacman repositories are enabled.'; return 1; }
    temp=$(mktemp -d -t poedeploy-repos-XXXXXXXX) || return 1
    trap 'sudo rm -rf -- "$temp"' EXIT
    # Pacman's download user must be able to traverse the temporary database.
    chmod 0755 "$temp" || return 1
    printf '%s\n' 'Checking Pacman repositories using a temporary database (no partial upgrade)...'
    sudo pacman --dbpath "$temp" --logfile /dev/null -Sy --noconfirm ||
        { poedeploy_repo_error 'Pacman repository refresh failed. Check mirrors, network and keyring.'; return 1; }
    while IFS= read -r repo; do
        [[ -n "$repo" ]] || continue
        pacman --dbpath "$temp" -Sl "$repo" >/dev/null ||
            { poedeploy_repo_error "Pacman repository $repo has no readable index."; return 1; }
    done <<< "$repos"
    for package in "$@"; do
        pacman --dbpath "$temp" -Si "$package" >/dev/null ||
            { poedeploy_repo_error "Package $package is unavailable in enabled Pacman repositories."; return 1; }
    done
    if (( $# )); then
        # Read installed dependencies from the live local DB without writing to it.
        local live_database
        live_database=$(pacman-conf DBPath) || return 1
        [[ "$live_database" == /* ]] || return 1
        rmdir "$temp/local" 2>/dev/null || true
        ln -s -- "${live_database%/}/local" "$temp/local" || return 1
        pacman --dbpath "$temp" --logfile /dev/null -Sp --needed --print-format '%n' -- "$@" >/dev/null ||
            { poedeploy_repo_error 'Pacman cannot resolve the selected repository packages.'; return 1; }
    fi
    printf '%s\n' 'Pacman repository preflight passed. Live sync databases are unchanged.'
)
