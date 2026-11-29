#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$(realpath -- "$0")")"
source ../../installer/distribution.sh
if poedeploy_detect_os && [[ "$POE_BACKEND" == apt ]]; then
    source ../../installer/repositories.sh
    source ../../installer/packages.sh
    if [[ ! -x /usr/bin/python3 ]]; then
        case " $* " in
            *" --dry-run "*|*" --skip-deps "*) echo 'Python 3 is required.' >&2; exit 1 ;;
        esac
        poedeploy_package_install python3
    fi
    exec /usr/bin/python3 ./poedash.py install "$@"
fi
if ! command -v python3 >/dev/null; then
    if [[ " $* " == *" --dry-run "* || " $* " == *" --skip-deps "* ]]; then
        echo 'Python 3 is required. Install it with: sudo pacman -S --needed python' >&2
        exit 1
    fi
    command -v pacman >/dev/null || { echo 'Automatic installation requires Arch Linux.' >&2; exit 1; }
    sudo pacman -S --needed python
fi
exec python3 ./poedash.py install "$@"
