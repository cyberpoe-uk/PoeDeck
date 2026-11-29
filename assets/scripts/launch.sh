#!/usr/bin/env bash
case "$1" in
    system) exec kitty --class dashboard-btop btop ;;
    gpu) exec kitty --class dashboard-nvtop nvtop ;;
    network) exec kitty --class dashboard-network sh -c 'ip -brief address; printf "\nROUTES\n"; ip route; printf "\nPress Enter to close"; read -r answer' ;;
    system-upgrade)
        backend=$("$(dirname -- "$0")/arch-status.sh" backend) || exit 2
        exec kitty --class dashboard-updates sh -c '
            case "$1" in
                apt) sudo apt-get update &&
                     sudo apt-get -o APT::Get::Assume-Yes=false full-upgrade ;;
                pacman) sudo pacman -Syu ;;
            esac
            if [ "$?" -eq 0 ]; then
                printf "\nSystem upgrade complete.\n"
            else
                printf "\nSystem upgrade did not complete. Review the output above.\n"
            fi
            printf "\nPress Enter to close"
            read -r answer
        ' poedeck-upgrade "$backend"
        ;;
    updates)
        if [[ $("$(dirname -- "$0")/arch-status.sh" backend) == apt ]]; then
            exec kitty --class dashboard-updates sh -c 'printf "Updates from the local APT index\n"; apt list --upgradable; printf "\nPress Enter to close"; read -r answer'
        fi
        exec kitty --class dashboard-updates sh -c 'checkupdates; result=$?; if [ "$result" = 2 ]; then echo "System is up to date."; elif [ "$result" != 0 ]; then echo "Update check failed."; fi; printf "\nPress Enter to close"; read -r answer' ;;
    *) exit 2 ;;
esac
