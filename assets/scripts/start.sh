#!/usr/bin/env bash
set -euo pipefail
root=$(dirname "$(dirname "$(realpath "$0")")")
session=false
candidate=false
if [[ ${1:-} == --update-candidate ]]; then
    [[ -n ${POEDECK_READY_TOKEN:-} ]] || exit 1
    candidate=true
    shift
fi
if [[ ${1:-} == --session ]]; then
    session=true
    shift
    # Login launchers must inherit the environment for a graphical session.
    [[ -n ${WAYLAND_DISPLAY:-} || -n ${DISPLAY:-} ]] || exit 0
fi
startup_enabled() {
    [ ! -f "$root/disabled" ] ||
        /usr/bin/python3 "$root/scripts/dashboard-control.py" --root "$root" rail-enabled >/dev/null 2>&1
}
cd "$root"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/poedeck"
mkdir -p "$cache"
exec >>"$cache/startup.log" 2>&1
if ! $candidate; then
    exec 8>"$cache/update.lock"
    if [[ -e "$(dirname "$root")/.$(basename "$root")-update.json" ]]; then
        flock -xw 12 8 || exit 1
        recovery=0
        /usr/bin/python3 "$root/scripts/dashboard-control.py" --root "$root" recover-update || recovery=$?
        if [[ $recovery == 75 ]]; then
            exec 8>&-
            if $session; then
                exec bash "$root/scripts/start.sh" --session "$@"
            fi
            exec bash "$root/scripts/start.sh" "$@"
        fi
        [[ $recovery == 0 ]] || exit "$recovery"
    else
        flock -ns 8 || exit 0
    fi
fi
exec 9>"$cache/start.lock"
flock -n 9 || exit 0
if $session && [[ ${1:-} == quickshell && -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]]; then
    /usr/bin/python3 "$root/scripts/dashboard-control.py" --root "$root" quickshell || true
fi
startup_enabled || exit 0
sleep 2
if ! /usr/bin/python3 "$root/scripts/dashboard_native.py" --check >/dev/null 2>&1; then
    echo 'PoeDeck requires GTK 3, PyGObject, Cairo and its bundled font. Run poedeck doctor.' >&2
    exit 1
fi
/usr/bin/python3 "$root/poedeck.py" --root "$root" render
if $candidate; then
    # The updater owns this exact process and checks its GTK acknowledgement.
    exec 9>&-
    exec /usr/bin/python3 "$root/scripts/dashboard_native.py" --root "$root"
fi
if /usr/bin/python3 "$root/scripts/dashboard_native.py" --root "$root" --control status >/dev/null 2>&1; then
    if ! $session; then
        /usr/bin/python3 "$root/scripts/dashboard_native.py" --root "$root" --control reload
    fi
    exit 0
fi
startup_enabled || exit 0
setsid /usr/bin/python3 "$root/scripts/dashboard_native.py" --root "$root" 9>&- 8>&- &
native_pid=$!
for ((attempt=0; attempt<50; attempt++)); do
    startup_enabled || exit 0
    if /usr/bin/python3 "$root/scripts/dashboard_native.py" --root "$root" --control status >/dev/null 2>&1; then
        if $session; then
            # Keep the autostart application alive without blocking manual controls.
            exec 9>&- 8>&-
            wait "$native_pid"
        fi
        exit 0
    fi
    kill -0 "$native_pid" 2>/dev/null || { wait "$native_pid"; exit 1; }
    sleep .1
done
echo 'PoeDeck GTK surface did not become ready. Run poedeck doctor.' >&2
exit 1
