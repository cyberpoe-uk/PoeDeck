#!/usr/bin/env python3
"""Restore the optional ML4W wallpaper palette integration."""
import argparse
import fcntl
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def apply_patch(config, patch, paths, *options):
    return subprocess.run(
        ['git', 'apply', '--no-index', '-p3', *options,
         *(f'--include={path}' for path in paths), str(patch)],
        cwd=config, text=True, capture_output=True, check=False,
    )


def has_local_palette(config):
    # Preserve complete installations of the earlier local trial.
    markers = {
        'ml4w/scripts/ml4w-wallpaper': ('ml4w_apply_palette', '--palette-style'),
        'ml4w/listeners/gtk-theme-switcher.sh': ('ml4w_apply_palette',),
        'ml4w/scripts/ml4w-palette-functions.sh': ('ml4w_automatic_colors',),
        'ml4w/scripts/ml4w-wallpaper-colors.py': ('def choose_colors',),
        'ml4w/scripts/ml4w-wallpaper-gradient.py': ('wallpaper_gradient_start',),
        'quickshell/CustomTheme/Theme.qml': ('property string wallpaper_gradient_start',),
        'quickshell/SidebarApp/SidebarWindow.qml': ('id: paletteSwitch', 'ml4w-palette-functions.sh'),
        'quickshell/StatusbarApp/StatusbarWindow.qml': ('Theme.wallpaper_gradient_start',),
        'hypr/conf/windows/default.lua': ('wallpaper-gradient-trial.lua',),
    }
    for name, signatures in markers.items():
        path = config / name
        if not path.is_file():
            return False
        text = path.read_text()
        if not all(marker in text for marker in signatures):
            return False
    return True


def restore(root, config):
    if not (config / 'quickshell/SidebarApp/SidebarWindow.qml').is_file():
        return False
    if not (config / 'ml4w/scripts/ml4w-wallpaper').is_file():
        return False
    lock_path = root / 'state/ml4w-palette.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if has_local_palette(config):
            return False
        patch = root / 'templates/ml4w-wallpaper-palette/integration.patch'
        paths = re.findall(r'^diff --git a/dotfiles/\.config/(\S+) b/dotfiles/\.config/\1$',
                           patch.read_text(), flags=re.MULTILINE)
        if not paths:
            raise RuntimeError('Bundled ML4W palette patch has no files.')
        pending = [path for path in paths
                   if apply_patch(config, patch, [path], '--check', '--reverse').returncode]
        if not pending:
            return False
        checked = apply_patch(config, patch, pending, '--check')
        if checked.returncode:
            raise RuntimeError(checked.stderr.strip() or 'The installed ML4W files have changed.')
        backups = root / 'state/ml4w-palette-backups'
        backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-'), dir=backups))
        for name in pending:
            original = config / name
            if original.is_file():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, saved)
        applied = apply_patch(config, patch, pending)
        if applied.returncode:
            raise RuntimeError(applied.stderr.strip() or 'Unable to restore the ML4W palette files.')
    print(f'Restored ML4W Wallpaper Palette switch. Backup at {backup}')
    return True


def refresh_palette(config):
    cache = Path.home() / '.cache/ml4w/hyprland-dotfiles/current_wallpaper'
    if config != Path.home() / '.config' or not cache.is_file():
        return
    wallpaper = cache.read_text().strip()
    if wallpaper and Path(wallpaper).is_file():
        subprocess.run([str(config / 'ml4w/scripts/ml4w-wallpaper'), wallpaper, '--skip-wallpaper'],
                       timeout=60, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--activate', action='store_true')
    args = parser.parse_args()
    if restore(args.root, args.config) and args.activate:
        refresh_palette(args.config)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'PoeDeck could not restore the ML4W wallpaper palette: {exc}', file=sys.stderr)
        sys.exit(1)
