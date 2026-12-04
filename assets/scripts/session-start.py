#!/usr/bin/python3
"""Start PoeDeck when a Wayland display becomes available."""
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time


def available_displays(runtime):
    for path in sorted(runtime.glob('wayland-*')):
        if not re.fullmatch(r'wayland-\d+', path.name) or not path.is_socket():
            continue
        try:
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(0.25)
                connection.connect(str(path))
            yield path
        except OSError:
            continue


def hyprland_instance(runtime, display):
    # The dashboard uses Hyprland IPC for optional workspace and window features.
    for lock in runtime.glob('hypr/*/hyprland.lock'):
        try:
            if lock.read_text().splitlines()[1:2] == [display] and (lock.parent / '.socket.sock').is_socket():
                return lock.parent.name
        except OSError:
            continue
    return ''


def main():
    runtime = Path(os.environ['XDG_RUNTIME_DIR'])
    launcher = Path(__file__).resolve().with_name('start.sh')
    while launcher.is_file():
        displays = list(available_displays(runtime))
        preferred = runtime / os.environ.get('WAYLAND_DISPLAY', '')
        display = preferred if preferred in displays else displays[0] if len(displays) == 1 else None
        if display is None:
            time.sleep(2)
            continue
        try:
            identity = display.stat().st_ino
        except FileNotFoundError:
            continue
        environment = dict(os.environ, WAYLAND_DISPLAY=display.name,
                           XDG_SESSION_TYPE='wayland', GDK_BACKEND='wayland')
        environment.pop('HYPRLAND_INSTANCE_SIGNATURE', None)
        instance = hyprland_instance(runtime, display.name)
        if instance:
            environment['HYPRLAND_INSTANCE_SIGNATURE'] = instance
        result = subprocess.run([str(launcher), '--session', *sys.argv[1:]], env=environment)
        if result.returncode and display in available_displays(runtime):
            return 1
        # A manual stop or disabled dashboard should stay stopped until next login.
        while launcher.is_file():
            try:
                if display.stat().st_ino != identity:
                    break
            except FileNotFoundError:
                break
            time.sleep(2)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
