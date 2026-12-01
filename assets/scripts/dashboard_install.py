"""Local installation and wallpaper palette information for the PoeDeck card."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit


def mapping(path):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def text(path):
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return ''


def git_read(source, *args):
    try:
        return subprocess.run(['git', '-C', str(source), *args], capture_output=True,
                              text=True, check=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def public_repository(remote):
    # Display host and repository path without credentials, query or fragment.
    try:
        url = urlsplit(remote)
        if url.scheme in ('https', 'http', 'ssh', 'git') and url.hostname:
            return url.hostname + url.path.removesuffix('.git')
    except ValueError:
        return ''
    scp = re.fullmatch(r'[^@/:]+@([\w.-]+):([^\s]+)', remote)
    return '/'.join(scp.groups()).removesuffix('.git') if scp else ''


def provenance(source):
    tag = os.environ.get('POEDECK_INSTALL_TAG', '')
    selected_commit = os.environ.get('POEDECK_INSTALL_COMMIT', '')
    if re.fullmatch(r'v\d+\.\d+\.\d+', tag) and re.fullmatch(r'[0-9a-f]{40}', selected_commit):
        return {'version': tag, 'source': 'GitHub release',
                'repository': public_repository(os.environ.get('POEDECK_INSTALL_REPOSITORY', '')),
                'commit': selected_commit}
    commit = git_read(source, 'rev-parse', 'HEAD') if (source / '.git').exists() else ''
    tags = git_read(source, 'tag', '--points-at', 'HEAD').splitlines() if commit else []
    stable = [tag for tag in tags if re.fullmatch(r'v\d+\.\d+\.\d+', tag)]
    tag = max(stable, key=lambda value: tuple(map(int, value[1:].split('.'))), default='')
    origin = public_repository(git_read(source, 'remote', 'get-url', 'origin')) if commit else ''
    dirty = bool(git_read(source, 'status', '--porcelain')) if commit else False
    version = tag or text(source / 'VERSION')
    if dirty:
        version = (version or commit[:8]) + ' + local changes'
    return {'version': version,
            'source': 'Local test build' if dirty else 'Git tag' if tag else 'Git checkout' if commit else 'Source files',
            'repository': origin, 'commit': commit}


def installation_details(root, manifest, cache):
    metadata = manifest.get('installation')
    if isinstance(metadata, dict) and metadata.get('version'):
        return metadata
    # Legacy installers only recorded the source in the updater log. Matching
    # the install backup avoids reporting a download that failed or is stale.
    log = text(cache / 'poedeck/update.log')
    backup = manifest.get('backup')
    if backup and f'Installed. Backup: {backup}' in log.splitlines():
        release = re.search(r'^Installing PoeDeck (v\d+\.\d+\.\d+) \(([0-9a-f]{40})\)$', log, re.MULTILINE)
        if release:
            return dict(version=release.group(1), source='Tagged release', commit=release.group(2))
    version = text(root / 'VERSION')
    return {'version': version, 'source': 'Legacy installation' if manifest else ''}


def palette_status(config):
    ml4w = config / 'ml4w'
    wallpaper = ml4w / 'scripts/ml4w-wallpaper'
    sidebar = config / 'quickshell/SidebarApp/SidebarWindow.qml'
    scripts = ml4w / 'scripts'
    engine = ('--palette-style' in text(wallpaper) and
              any((scripts / name).is_file() for name in ('ml4w-wallpaper-theme', 'ml4w-palette-functions.sh')))
    mode = 'Two-color' if text(ml4w / 'settings/wallpaper-palette-style') == 'faithful' else 'Classic'
    palette = mapping(ml4w / 'colors/colors.json')
    pair = tuple(palette.get(f'wallpaper_gradient_{part}') for part in ('start', 'end'))
    gradient = ' → '.join(pair) if all(isinstance(color, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', color)
                                       for color in pair) else ''
    return {'available': wallpaper.is_file(), 'engine': engine, 'mode': mode, 'gradient': gradient,
            'sidebar': sidebar.is_file() and 'id: paletteSwitch' in text(sidebar)}
