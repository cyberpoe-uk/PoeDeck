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
        candidate=$(LC_ALL=C apt-cache policy "$package" | awk '/Candidate:/ {print $2; exit}') || return 1
        versions=$(LC_ALL=C apt-cache madison "$package") || return 1
        if [[ -z "$candidate" || "$candidate" == '(none)' || -z "$versions" ]] ||
           ! awk -F '|' -v want="$candidate" '{gsub(/^[ \t]+|[ \t]+$/, "", $2); if ($2 == want) found=1} END {exit !found}' <<< "$versions"; then
            poedeploy_repo_error "No downloadable APT candidate for $package. Check your distribution repositories."
            return 1
        fi
    done
}

poedeploy_apt_preflight() {
    local targets identifier file available=false
    printf '%s\n' 'Checking configured APT repositories (no package installation)...'
    # Error-Mode=any prevents a stale index masking an unreachable repository.
    sudo apt-get -o APT::Update::Error-Mode=any update ||
        { poedeploy_repo_error 'APT repository refresh failed. Check sources, network, DNS and signing keys.'; return 1; }
    targets=$(LC_ALL=C apt-get indextargets --format '$(IDENTIFIER)|$(FILENAME)') ||
        { poedeploy_repo_error 'APT sources could not be read.'; return 1; }
    while IFS='|' read -r identifier file; do
        if [[ "$identifier" == Packages && -n "$file" && -s "$file" && -r "$file" ]]; then
            available=true
            break
        fi
    done <<< "$targets"
    [[ "$available" == true ]] ||
        { poedeploy_repo_error 'No usable APT binary package indexes. Configure official distribution sources before retrying.'; return 1; }
    poedeploy_apt_packages_available "$@" || return 1
    if (( $# )); then
        sudo apt-get -s --no-remove install "$@" ||
            { poedeploy_repo_error 'APT cannot resolve the selected packages without removals.'; return 1; }
    fi
    printf '%s\n' 'APT repository preflight passed.'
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
    printf '%s\n' 'Pacman repository preflight passed. Live sync databases are unchanged.'
)
