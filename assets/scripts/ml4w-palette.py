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

from dashboard_install import palette_status


def patch_directory(config, path):
    section = path.split('/', 1)[0]
    directory = config / section
    if not directory.is_symlink():
        return config
    # ML4W's installer links each config directory into ~/.mydotfiles.
    target = directory.resolve()
    if (target.name != section or not target.is_relative_to(Path.home().resolve())
            or not target.is_dir() or target.stat().st_uid != os.getuid()):
        raise RuntimeError(f'Cannot safely patch the ML4W directory {directory}.')
    return target.parent


def apply_patch(config, patch, paths, *options):
    groups = {}
    for path in paths:
        groups.setdefault(patch_directory(config, path), []).append(path)
    for directory, subset in groups.items():
        result = subprocess.run(
            ['git', 'apply', '--no-index', '-p3', *options,
             *(f'--include={path}' for path in subset), str(patch)],
            cwd=directory, text=True, capture_output=True, check=False,
        )
        if result.returncode:
            return result
    return result


def has_local_palette(config):
    # Preserve complete installations of the earlier local trial.
    markers = {
        'ml4w/scripts/ml4w-wallpaper': ('ml4w_apply_palette', '--palette-style'),
        'ml4w/listeners/gtk-theme-switcher.sh': ('ml4w_apply_palette',),
        'ml4w/scripts/ml4w-palette-functions.sh': ('ml4w_automatic_colors',),
        'ml4w/scripts/ml4w-wallpaper-colors.py': ('def choose_colors',),
        'ml4w/scripts/ml4w-wallpaper-gradient.py': ('wallpaper_gradient_start',),
        'quickshell/CustomTheme/Theme.qml': ('property string wallpaper_gradient_start',),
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


SIDEBAR = 'quickshell/SidebarApp/SidebarWindow.qml'


def restore(root, config):
    if not (config / 'ml4w/scripts/ml4w-wallpaper').is_file():
        return False
    lock_path = root / 'state/ml4w-palette.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        patch = root / 'templates/ml4w-wallpaper-palette/integration.patch'
        paths = re.findall(r'^diff --git a/dotfiles/\.config/(\S+) b/dotfiles/\.config/\1$',
                           patch.read_text(), flags=re.MULTILINE)
        if not paths:
            raise RuntimeError('Bundled ML4W palette patch has no files.')

        backups = root / 'state/ml4w-palette-backups'
        sidebar_owned = any(backups.glob('*/' + SIDEBAR))
        retire_sidebar = (SIDEBAR in paths and sidebar_owned and
                          not apply_patch(config, patch, [SIDEBAR], '--check', '--reverse').returncode)
        pending = []
        if not has_local_palette(config):
            engine_ready = palette_status(config)['engine']
            for path in paths:
                if path == SIDEBAR:
                    continue
                if apply_patch(config, patch, [path], '--check', '--reverse').returncode == 0:
                    continue
                checked = apply_patch(config, patch, [path], '--check')
                if checked.returncode == 0:
                    pending.append(path)
                elif path.startswith('ml4w/scripts/') and not engine_ready:
                    raise RuntimeError(checked.stderr.strip() or 'The ML4W wallpaper engine is incompatible.')
        if not pending and not retire_sidebar:
            return False
        if pending:
            checked = apply_patch(config, patch, pending, '--check')
            if checked.returncode:
                raise RuntimeError(checked.stderr.strip() or 'The installed ML4W files have changed.')

        backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-'), dir=backups))
        for name in [*pending, *([SIDEBAR] if retire_sidebar else [])]:
            original = config / name
            if original.is_file():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, saved)
        if pending:
            applied = apply_patch(config, patch, pending)
            if applied.returncode:
                raise RuntimeError(applied.stderr.strip() or 'Unable to restore the ML4W palette files.')
        if retire_sidebar:
            retired = apply_patch(config, patch, [SIDEBAR], '--reverse')
            if retired.returncode:
                print('Could not remove the previous PoeDeck sidebar switch.', file=sys.stderr)
    print(f'Restored ML4W wallpaper palette integration. Backup at {backup}')
    return True

def refresh_palette(config, mode=None):
    standard = Path.home() / '.config'
    if config.resolve() != standard.resolve():
        if mode:
            raise RuntimeError('The installed ML4W scripts require ~/.config.')
        return
    cache = Path.home() / '.cache/ml4w/hyprland-dotfiles/current_wallpaper'
    wallpaper = cache.read_text().strip() if cache.is_file() else ''
    if not wallpaper or not Path(wallpaper).is_file():
        if mode:
            raise RuntimeError('Choose a wallpaper in ML4W first.')
        return
    command = [str(config / 'ml4w/scripts/ml4w-wallpaper'), wallpaper, '--skip-wallpaper']
    if mode:
        command.extend(('--palette-style', mode))
    subprocess.run(command, timeout=60, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--activate', action='store_true')
    parser.add_argument('--default-two-color', action='store_true')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--mode', choices=('classic', 'faithful'))
    action.add_argument('--repair', action='store_true')
    args = parser.parse_args()
    changed = restore(args.root, args.config)
    status = palette_status(args.config)
    if not status['engine']:
        if args.mode or args.repair:
            raise RuntimeError('ML4W wallpaper palette support is unavailable.')
        return
    preference = args.root / 'state/ml4w-palette-mode'
    saved = preference.read_text().strip() if preference.is_file() else ''
    if saved not in ('classic', 'faithful'):
        saved = ''
    if args.mode:
        refresh_palette(args.config, args.mode)
        preference.parent.mkdir(parents=True, exist_ok=True)
        preference.write_text(args.mode + '\n')
    else:
        style_file = args.config / 'ml4w/settings/wallpaper-palette-style'
        if (args.default_two_color and not saved
                and args.config.resolve() == (Path.home() / '.config').resolve()):
            # ML4W reads this preference on its next wallpaper refresh.
            try:
                with style_file.open('x') as file:
                    file.write('faithful\n')
            except FileExistsError:
                pass
        if not saved and style_file.is_file():
            saved = 'faithful' if style_file.read_text().strip() == 'faithful' else 'classic'
            preference.parent.mkdir(parents=True, exist_ok=True)
            preference.write_text(saved + '\n')
        if args.activate and (changed or args.repair or saved):
            refresh_palette(args.config, saved or None)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'PoeDeck could not restore the ML4W wallpaper palette: {exc}', file=sys.stderr)
        sys.exit(1)
