#!/usr/bin/env bash
apt_platform() {
    local ID='' ID_LIKE=''
    [[ -r /etc/os-release ]] || return 1
    . /etc/os-release
    [[ " $ID $ID_LIKE " == *" debian "* || " $ID $ID_LIKE " == *" ubuntu "* ]] && command -v dpkg-query >/dev/null
}
case "${1:-system}" in
    backend)
        if apt_platform; then echo apt
        elif command -v pacman >/dev/null; then echo pacman
        else exit 2
        fi ;;
    system)
        seconds=$(cut -d. -f1 /proc/uptime)
        days=$((seconds / 86400)); hours=$((seconds / 3600 % 24)); minutes=$((seconds / 60 % 60))
        compact="${hours}h ${minutes}m"
        ((days > 0)) && compact="${days}d $compact"
        jq -cn --arg kernel "$(uname -r)" --arg uptime "$compact" '{kernel:$kernel,uptime:$uptime}' ;;
    packages)
        if apt_platform; then
            if packages=$(dpkg-query -W -f='${Status}\n' 2>/dev/null); then
                awk '/^install ok installed$/ {n++} END {print n+0}' <<< "$packages"
            else
                echo --
            fi
            exit 0
        fi
        if packages=$(pacman -Qq 2>/dev/null); then printf '%s\n' "$packages" | awk 'NF {n++} END {print n+0}'; else echo --; fi ;;
    updates)
        if apt_platform; then
            indexes=(/var/lib/apt/lists/*_Packages*)
            if [[ -s "${indexes[0]}" ]] &&
               output=$(LC_ALL=C timeout 90 apt list --upgradable 2>/dev/null); then
                awk '/^[^[:space:]\/]+\// {n++} END {print n+0}' <<< "$output"
            else
                echo --
            fi
            exit 0
        fi
        output=$(timeout 90 checkupdates 2>/dev/null); result=$?
        case "$result" in
            0) printf '%s\n' "$output" | awk 'NF {n++} END {print n+0}' ;;
            2) echo 0 ;; # checkupdates uses exit 2 for an empty update set.
            *) echo -- ;;
        esac ;;
    ram) free | awk '/Mem:/ {if ($2>0) printf "%.0f\n", $3/$2*100; else print 0}' ;;
    *) exit 2 ;;
esac
