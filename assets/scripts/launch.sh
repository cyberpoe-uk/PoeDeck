#!/usr/bin/env bash
updates_terminal=(kitty --class dashboard-updates -o remember_window_size=no -o initial_window_width=800 -o initial_window_height=520)
case "$1" in
    system) exec kitty --class dashboard-btop btop ;;
    gpu) exec kitty --class dashboard-nvtop nvtop ;;
    network) exec kitty --class dashboard-network sh -c 'ip -brief address; printf "\nROUTES\n"; ip route; printf "\nPress Enter to close"; read -r answer' ;;
    system-upgrade)
        backend=$("$(dirname -- "$0")/arch-status.sh" backend) || exit 2
        exec "${updates_terminal[@]}" sh -c '
            case "$1" in
                apt) sudo apt-get update &&
                     sudo apt-get -o APT::Get::Assume-Yes=false full-upgrade ;;
                pacman)
                    if command -v yay >/dev/null 2>&1; then
                        printf "Checking repository and AUR updates with yay.\n"
                        yay -Syu
                    else
                        printf "Checking repository updates with Pacman. AUR updates require yay.\n"
                        sudo pacman -Syu
                    fi ;;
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
            exec "${updates_terminal[@]}" sh -c 'printf "Updates from the local APT index\n"; apt list --upgradable; printf "\nPress Enter to close"; read -r answer'
        fi
        exec "${updates_terminal[@]}" sh -c '/usr/bin/python3 "$1"; printf "\nPress Enter to close"; read -r answer' poedeck-updates "$(dirname -- "$0")/package-updates.py" ;;
    *) exit 2 ;;
esac
