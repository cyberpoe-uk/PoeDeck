#!/usr/bin/env bash
# Package operations shared by installer stages. APT uses one metadata refresh
# per run and rechecks the exact transaction immediately before applying it.
poedeploy_package_installed() {
    case "${POE_BACKEND:-pacman}" in
        pacman) pacman -Q "$1" >/dev/null 2>&1 ;;
        apt) [[ "$(dpkg-query -W -f='${Status}' -- "$1" 2>/dev/null)" == 'install ok installed' ]] ;;
    esac
}

poedeploy_package_preflight() {
    case "$POE_BACKEND" in
        pacman) poedeploy_pacman_preflight "$@" ;;
        apt) poedeploy_apt_preflight "$@" ;;
    esac
}

poedeploy_package_install() {
    local package
    local -a missing=()
    (( $# )) || return 0
    case "${POE_BACKEND:-pacman}" in
        pacman)
            if [[ "${POE_BACKEND:-}" == pacman && "${POE_REPO_PREFLIGHT_DONE:-false}" != true ]]; then
                poedeploy_pacman_preflight "$@" || return 1
            fi
            wait_for_pacman_lock
            sudo pacman -S --needed --noconfirm "$@"
            ;;
        apt)
            for package in "$@"; do
                poedeploy_package_installed "$package" || missing+=("$package")
            done
            (( ${#missing[@]} )) || return 0
            if declare -F ui_set_operation >/dev/null; then
                ui_set_operation "Checking APT dependencies for ${missing[*]}"
            fi
            if [[ "${POE_REPO_PREFLIGHT_DONE:-false}" != true ]]; then
                poedeploy_apt_preflight "${missing[@]}" || return 1
            else
                poedeploy_apt_validate_transaction "${missing[@]}" || return 1
            fi
            if declare -F ui_set_operation >/dev/null; then
                ui_set_operation "Installing with APT: ${missing[*]}"
            fi
            if [[ " ${missing[*]} " == *" code "* ]]; then
                # PoeDeploy already configures Microsoft's repository for Code.
                printf '%s\n' 'code code/add-microsoft-repo boolean false' |
                    sudo debconf-set-selections || return 1
                sudo env DEBIAN_FRONTEND=noninteractive apt-get -y --no-remove --no-install-recommends install -- "${missing[@]}"
                return $?
            fi
            sudo apt-get -y --no-remove --no-install-recommends install -- "${missing[@]}"
            ;;
    esac
}
