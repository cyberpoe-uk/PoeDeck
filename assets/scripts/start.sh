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
        python3 "$root/scripts/dashboard-control.py" --root "$root" rail-enabled >/dev/null 2>&1
}
cd "$root"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/poedeck"
mkdir -p "$cache"
exec >>"$cache/startup.log" 2>&1
if ! $candidate; then
    exec 8>"$cache/update.lock"
    flock -ns 8 || exit 0
fi
exec 9>"$cache/start.lock"
flock -n 9 || exit 0
if $session && [[ ${1:-} == quickshell && -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]]; then
    python3 "$root/scripts/dashboard-control.py" --root "$root" quickshell || true
fi
startup_enabled || exit 0
sleep 2
if ! python3 "$root/scripts/dashboard_native.py" --check >/dev/null 2>&1; then
    echo 'PoeDeck requires python-gobject, python-cairo and gtk-layer-shell. Run poedeck doctor.' >&2
    exit 1
fi
python3 "$root/poedeck.py" --root "$root" render
if $candidate; then
    # The updater owns this exact process and checks its GTK acknowledgement.
    exec 9>&-
    exec python3 "$root/scripts/dashboard_native.py" --root "$root"
fi
if python3 "$root/scripts/dashboard_native.py" --root "$root" --control status >/dev/null 2>&1; then
    if ! $session; then
        python3 "$root/scripts/dashboard_native.py" --root "$root" --control reload
    fi
    exit 0
fi
startup_enabled || exit 0
setsid python3 "$root/scripts/dashboard_native.py" --root "$root" 9>&- 8>&- &
native_pid=$!
for ((attempt=0; attempt<50; attempt++)); do
    startup_enabled || exit 0
    if python3 "$root/scripts/dashboard_native.py" --root "$root" --control status >/dev/null 2>&1; then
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
