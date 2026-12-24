#!/usr/bin/python3
"""Recent desktop applications and calendar/MPRIS activation for PoeDeck."""
import argparse
import configparser
import fcntl
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import socket
import subprocess
import tempfile
import time

try:
    from workspace import hyprland_environment
except ModuleNotFoundError as error:
    if error.name != 'workspace':
        raise

    def hyprland_environment():
        # The source-tree script can also run before the installer copies workspace.py.
        return os.environ.copy()

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'poedeck/recent-apps.json'
SAFE_ID = re.compile(r'[A-Za-z0-9_.+\-]+\.desktop')


def call(*argv):
    environment = hyprland_environment() if argv[0] == 'hyprctl' else None
    return subprocess.run(argv, capture_output=True, text=True, check=True,
                          timeout=3, env=environment).stdout.strip()


def in_dashboard_service():
    if os.environ.get('POEDECK_MANAGED_SESSION') == '1':
        return True
    try:
        groups = Path('/proc/self/cgroup').read_text().splitlines()
    except OSError:
        return False
    return any('poedeck-session.service' in line.split('/') for line in groups)


def start(*argv):
    systemd_run = shutil.which('systemd-run') if in_dashboard_service() else None
    if systemd_run:
        # Keep desktop apps outside the dashboard service's shutdown group.
        argv = (systemd_run, '--user', '--scope', '--collect', '--quiet', '--', *argv)
    # GUI children can inherit their launcher's descriptors and keep pipes open.
    subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=5)


def read_json(path, fallback):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return fallback


def applications():
    """Read desktop entries with XDG user overrides and hidden-entry masking."""
    roots = [Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share'))]
    roots += [Path(p) for p in os.environ.get('XDG_DATA_DIRS', '/usr/local/share:/usr/share').split(':') if p]
    roots += [Path.home() / '.local/share/flatpak/exports/share', Path('/var/lib/flatpak/exports/share')]
    result, seen = {}, set()
    for root in roots:
        directory = root / 'applications'
        for path in sorted(directory.rglob('*.desktop')):
            identifier = '-'.join(path.relative_to(directory).parts)
            if identifier in seen or not SAFE_ID.fullmatch(identifier):
                continue
            seen.add(identifier)
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read_string(path.read_text())
                entry = parser['Desktop Entry']
                if entry.get('Type', 'Application') != 'Application' or entry.getboolean('Hidden', False) or entry.getboolean('NoDisplay', False):
                    continue
                if not entry.get('Name') or not (entry.get('Exec') or entry.getboolean('DBusActivatable', False)):
                    continue
                if entry.get('TryExec') and not shutil.which(entry['TryExec']):
                    continue
                aliases = {identifier[:-8].casefold(), identifier[:-8].split('.')[-1].casefold(),
                           entry.get('StartupWMClass', '').casefold()}
                argv = shlex.split(entry.get('Exec', ''))
                if argv and Path(argv[0]).name not in ('env', 'flatpak', 'sh', 'bash'):
                    aliases.add(Path(argv[0]).name.casefold())
                if aliases & {'spotify-launcher', 'com.spotify.client'}:
                    aliases.add('spotify')
                result[identifier] = {'id': identifier, 'name': entry['Name'],
                    'icon': entry.get('Icon') or 'application-x-executable',
                    'path': str(path), 'aliases': aliases - {''},
                    'categories': [name for name in entry.get('Categories', '').split(';') if name],
                    'calendar': 'Calendar' in entry.get('Categories', '').split(';')}
            except (OSError, UnicodeError, ValueError, KeyError, configparser.Error):
                continue
    return result


def match_app(apps, *names):
    for name in names:
        normalized = str(name).casefold().removesuffix('.desktop')
        for app in apps.values():
            if normalized and normalized in app['aliases']:
                return app
    return None


def clients():
    try:
        value = json.loads(call('hyprctl', 'clients', '-j'))
        return value if isinstance(value, list) else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def history():
    value = read_json(STATE, [])
    return [item for item in value if isinstance(item, str) and SAFE_ID.fullmatch(item)][:20] if isinstance(value, list) else []


def pinned():
    value = read_json(STATE.with_name('pinned-apps.json'), [])
    return list(dict.fromkeys(item for item in value if isinstance(item, str) and SAFE_ID.fullmatch(item))) if isinstance(value, list) else []


def change_pin(identifier, operation, target=None):
    path = STATE.with_name('pinned-apps.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        values = pinned()
        if operation == 'swap':
            if identifier == target or identifier not in values or target not in values:
                return values
            first, second = values.index(identifier), values.index(target)
            values[first], values[second] = values[second], values[first]
        elif identifier in values and operation in ('remove', 'toggle'):
            values.remove(identifier)
        elif identifier not in values and operation in ('add', 'toggle'):
            values.append(identifier)
        else:
            return values
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.pinned-apps-')
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(values, stream)
                stream.write('\n')
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return values


def toggle_pin(identifier):
    change_pin(identifier, 'toggle')


def remember(identifiers, *, replace=False):
    """Store only desktop IDs, never window titles, documents or command arguments."""
    if not identifiers and not replace:
        return history()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with STATE.with_suffix('.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = history()
        ordered = identifiers if replace else [*identifiers[:1], *old, *identifiers[1:]]
        updated = list(dict.fromkeys(ordered))[:20]
        if updated != old:
            fd, temporary = tempfile.mkstemp(dir=STATE.parent, prefix='.recent-apps-')
            try:
                with os.fdopen(fd, 'w') as stream:
                    json.dump(updated, stream)
                    stream.write('\n')
                os.replace(temporary, STATE)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return updated


def open_app_ids(apps, windows=None):
    # Hyprland reports the most recently focused client with focusHistoryID 0.
    windows = sorted(clients() if windows is None else windows, key=lambda window: window.get('focusHistoryID', 100000))
    identifiers = []
    for window in windows:
        app = match_app(apps, window.get('initialClass', ''), window.get('class', ''))
        if app and app['id'] not in identifiers:
            identifiers.append(app['id'])
    return identifiers


def recent(apps, windows=None, *, clean=False):
    identifiers = open_app_ids(apps, windows)
    ordered = remember(identifiers, replace=clean)
    return [{key: apps[item][key] for key in ('id', 'name', 'icon')}
            for item in ordered if item in apps]


def app_lists(apps, windows=None):
    pins = [item for item in pinned() if item in apps]
    history_items = recent(apps, windows)
    return {'pinned': [{key: apps[item][key] for key in ('id', 'name', 'icon')} for item in pins],
            'recent': [item for item in history_items if item['id'] not in pins][:12],
            'history': history_items[:12]}


def workspace_key(workspace):
    identifier = workspace.get('id')
    name = workspace.get('name', '')
    if type(identifier) is int and identifier > 0:
        return str(identifier)
    if (type(identifier) is int and identifier <= -1337 and isinstance(name, str)
            and re.fullmatch(r'[^\x00-\x1f\x7f]{1,120}', name)):
        return 'name:' + name
    return None


def workspace_strip(apps, windows):
    try:
        active = json.loads(call('hyprctl', 'activeworkspace', '-j'))
    except (OSError, ValueError, subprocess.SubprocessError):
        active = {}
    try:
        available = json.loads(call('hyprctl', 'workspaces', '-j'))
    except (OSError, ValueError, subprocess.SubprocessError):
        available = []
    records = {}
    if isinstance(available, list):
        for workspace in available:
            if isinstance(workspace, dict) and (key := workspace_key(workspace)):
                records[key] = {'key': key, 'name': str(workspace.get('name') or key), 'apps': []}
    current = workspace_key(active) if isinstance(active, dict) else None
    if current:
        records[current] = {'key': current, 'name': str(active.get('name') or current), 'apps': []}
    def focus_order(window):
        order = window.get('focusHistoryID')
        return order if type(order) is int and order >= 0 else float('inf')

    for window in sorted(windows, key=focus_order):
        if not window.get('mapped', True) or not isinstance(window.get('workspace'), dict):
            continue
        workspace = window['workspace']
        key = workspace_key(workspace)
        if not key:
            continue
        entry = records.setdefault(key, {'key': key, 'name': str(workspace.get('name') or key), 'apps': []})
        match = match_app(apps, window.get('initialClass', ''), window.get('class', ''))
        item = ({'name': match['name'], 'icon': match['icon']} if match else
                {'name': window.get('class') or 'Application', 'icon': 'application-x-executable'})
        if item not in entry['apps']:
            entry['apps'].append(item)
    ordered = sorted(records.values(), key=lambda item: (1, item['name'].casefold()) if item['key'].startswith('name:')
                     else (0, int(item['key'])))
    return {'active': current, 'items': ordered}


def switch_workspace(key):
    if not key or not re.fullmatch(r'(?:[1-9][0-9]*|name:[^\x00-\x1f\x7f]{1,120})', key):
        raise ValueError('Invalid workspace.')
    target = json.dumps(key, ensure_ascii=False)
    if not hypr_eval(f'hl.dispatch(hl.dsp.focus({{workspace = {target}}}))'):
        call('hyprctl', 'dispatch', 'workspace', key)


def hypr_eval(code):
    try:
        return call('hyprctl', 'eval', code) == 'ok'
    except (OSError, subprocess.SubprocessError):
        return False


def bring_spotify_here(window, address):
    """Explicit activation follows the user. Never move a window onto the dashboard."""
    try:
        active = workspace_key(json.loads(call('hyprctl', 'activeworkspace', '-j')))
        if not active or active == workspace_key(window.get('workspace') or {}):
            return
        if active == '1' and not (ROOT / 'disabled').exists():
            return  # Focusing the existing window switches to its regular workspace.
        target = json.dumps(active, ensure_ascii=False)
        move = ('hl.dispatch(hl.dsp.window.move({window = hl.get_window("address:' + address +
                '"), workspace = ' + target + ', silent = true}))')
        if not hypr_eval(move):
            call('hyprctl', 'dispatch', 'movetoworkspacesilent', active + ',address:' + address)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # Focus the existing window even if moving it was unavailable.


def focus(app):
    for window in sorted(clients(), key=lambda item: item.get('focusHistoryID', 100000)):
        classes = {window.get('class', '').casefold(), window.get('initialClass', '').casefold()}
        address = window.get('address', '')
        if classes & app['aliases'] and re.fullmatch(r'0x[0-9a-fA-F]+', address):
            if 'spotify' in app['aliases']:
                bring_spotify_here(window, address)
            if hypr_eval('hl.dispatch(hl.dsp.focus({window = "address:' + address + '"}))'):
                return True
            if 'spotify' in app['aliases']:
                try:
                    return call('hyprctl', 'dispatch', 'focuswindow', 'address:' + address) == 'ok'
                except (OSError, subprocess.SubprocessError):
                    return False
            return False
    return False


def leave_home():
    """Launch new applications away from the reserved dashboard workspace."""
    if (ROOT / 'disabled').exists():
        return
    try:
        if json.loads(call('hyprctl', 'activeworkspace', '-j')).get('id') != 1:
            return
        used = {item.get('id') for item in json.loads(call('hyprctl', 'workspaces', '-j'))}
        destination = next(number for number in range(2, 1000) if number not in used)
        hypr_eval(f'hl.dispatch(hl.dsp.focus({{workspace = "{destination}"}}))')
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError):
        pass


def launch(app):
    if not focus(app):
        # GIO handles Desktop Entry field codes, quoting, Flatpak and Terminal=true.
        try:
            start('gio', 'launch', app['path'])
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"Could not open {app['name']}: {error}") from error
        leave_home()
    remember([app['id']])


def notify(message):
    try:
        call('notify-send', 'Dashboard', message)
    except (OSError, subprocess.SubprocessError):
        pass


def selected_player():
    try:
        players = call('playerctl', '-l').splitlines()
        selected = None
        for player in players:
            try:
                status = call('playerctl', '-p', player, 'status')
            except (OSError, subprocess.SubprocessError):
                continue
            selected = selected or player
            if status == 'Playing':
                return player
        return selected
    except (OSError, subprocess.SubprocessError):
        return None


def open_player(apps):
    player = selected_player()
    if not player:
        app = match_app(apps, 'spotify', 'spotify-launcher')
        if app:
            launch(app)
        else:
            notify('No player is running. Start a media application first.')
        return
    service = 'org.mpris.MediaPlayer2.' + player
    desktop = ''
    try:
        fields = shlex.split(call('busctl', '--user', 'get-property', service,
                            '/org/mpris/MediaPlayer2', 'org.mpris.MediaPlayer2', 'DesktopEntry'))
        desktop = fields[1] if len(fields) == 2 else ''
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    app = match_app(apps, desktop, player.split('.')[0])
    if app and focus(app):
        remember([app['id']])
        return
    try:
        can_raise = call('busctl', '--user', 'get-property', service, '/org/mpris/MediaPlayer2',
                         'org.mpris.MediaPlayer2', 'CanRaise') == 'b true'
        if can_raise:
            call('busctl', '--user', 'call', service, '/org/mpris/MediaPlayer2', 'org.mpris.MediaPlayer2', 'Raise')
            return
    except (OSError, subprocess.SubprocessError):
        pass
    if app:
        launch(app)
    else:
        notify(f'{player} cannot bring its window to the front.')


def open_calendar(apps, root):
    preferences = read_json(root / 'settings.json', {})
    preferred = preferences.get('calendar', 'thunderbird') if isinstance(preferences, dict) else 'thunderbird'
    if preferred == 'google':
        leave_home()
        start('xdg-open', 'https://calendar.google.com/')
        return
    app = (apps.get(preferred) or match_app(apps, preferred)) if preferred != 'auto' else None
    if preferred != 'auto' and not app:
        notify('Thunderbird is not installed.' if preferred == 'thunderbird' else 'The selected calendar application is not installed.')
        return
    if not app:
        calendars = [app for app in apps.values() if app['calendar']]
        app = next((apps[name] for name in ('org.gnome.Calendar.desktop', 'org.kde.korganizer.desktop')
                    if name in apps), calendars[0] if calendars else None)
    if not app:
        app = match_app(apps, 'thunderbird')
    if app:
        launch(app)
        if 'thunderbird' in app['aliases']:
            # Current Thunderbird opens its Calendar tab with Ctrl+3 on Linux.
            for _ in range(20):
                window = next((item for item in clients()
                               if {item.get('class', '').casefold(), item.get('initialClass', '').casefold()} & app['aliases']
                               and re.fullmatch(r'0x[0-9a-fA-F]+', item.get('address', ''))), None)
                if window:
                    address = window['address']
                    hypr_eval('hl.dispatch(hl.dsp.send_shortcut({window = "address:' + address + '", mods = "CTRL", key = "3"}))')
                    break
                time.sleep(0.25)
    else:
        notify('No calendar application was found. Install a calendar app or choose one in settings.json.')


def record_focus_usage(identifier):
    """Count focus switches by desktop ID and keep the counts local."""
    path = STATE.with_name('app-usage.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stored = read_json(path, {})
        counts = {key: value for key, value in stored.items()
                  if SAFE_ID.fullmatch(key) and type(value) is int and value > 0} if isinstance(stored, dict) else {}
        if identifier:
            counts[identifier] = counts.get(identifier, 0) + 1
            fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.app-usage-')
            try:
                with os.fdopen(fd, 'w') as stream:
                    json.dump(counts, stream)
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return counts


def corner_gaps():
    """Compositor gaps exclude window borders. Expand CSS shorthand to both upper corners."""
    try:
        option = json.loads(call('hyprctl', '-j', 'getoption', 'general:gaps_out'))
        values = [max(0, int(v)) for v in str(option.get('css', option.get('int', 0))).split()]
        if 1 <= len(values) <= 4:
            top = values[0]
            right = values[1] if len(values) > 1 else top
            left = values[3] if len(values) == 4 else right
            return {'left': min(top, left), 'right': min(top, right)}
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        pass
    return {}


def listen():
    previous, indexed = None, 0
    apps, catalog = {}, []
    focused = None
    usage = record_focus_usage(None)
    gaps = {}
    def emit():
        nonlocal previous, indexed, apps, catalog, focused, usage
        if time.monotonic() - indexed > 30 or not apps:
            apps, indexed = applications(), time.monotonic()
            catalog = [{key: app[key] for key in ('id', 'name', 'icon', 'categories')}
                       for app in sorted(apps.values(), key=lambda item: item['name'].casefold())]
        windows = clients()
        active = next((window for window in windows if window.get('focusHistoryID') == 0), {})
        app = match_app(apps, active.get('initialClass', ''), active.get('class', ''))
        identifier = app['id'] if app else None
        if identifier != focused:
            focused = identifier
            if focused:
                usage = record_focus_usage(focused)
        running = sorted({app['id'] for window in windows if
                          (app := match_app(apps, window.get('initialClass', ''), window.get('class', '')))})
        data = json.dumps({**app_lists(apps, windows), 'catalog': catalog, 'usage': usage, 'running': running,
                           'cornerGaps': gaps, 'workspaces': workspace_strip(apps, windows)})
        if data != previous:
            print(data, flush=True)
            previous = data
    while True:
        gaps = corner_gaps()
        emit()
        try:
            environment = hyprland_environment()
            path = f"{environment['XDG_RUNTIME_DIR']}/hypr/{environment['HYPRLAND_INSTANCE_SIGNATURE']}/.socket2.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(2)
                connection.connect(path)
                buffer = ''
                while True:
                    ready, _, _ = select.select([connection], [], [], 10)
                    if ready:
                        chunk = connection.recv(65536)
                        if not chunk:
                            break
                        buffer += chunk.decode(errors='replace')
                        lines = buffer.split('\n')
                        buffer = lines.pop()
                        if any(line.startswith('configreloaded>>') for line in lines):
                            gaps = corner_gaps()
                        events = ('configreloaded', 'activewindow', 'activewindowv2', 'openwindow', 'closewindow',
                                  'workspace', 'workspacev2', 'movewindow', 'movewindowv2',
                                  'focusedmon', 'focusedmonv2', 'renameworkspace', 'createworkspace',
                                  'createworkspacev2', 'destroyworkspace', 'destroyworkspacev2')
                        if not any(line.partition('>>')[0] in events for line in lines):
                            continue
                    else:
                        gaps = corner_gaps()
                    emit()
        except (OSError, KeyError):
            pass
        time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('listen', 'recent', 'recent-clean', 'launch', 'pin', 'pin-add', 'pin-remove', 'pin-swap', 'media', 'spotify', 'calendar', 'launcher', 'workspace'))
    parser.add_argument('identifier', nargs='?')
    parser.add_argument('target', nargs='?')
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args()
    if args.action == 'listen':
        listen()
        return
    if args.action == 'workspace':
        switch_workspace(args.identifier)
        return
    if args.action == 'launcher':
        stored = read_json(args.root / 'bar-preferences.json', {})
        preferred = args.identifier or (stored.get('launcher') if isinstance(stored, dict) else None)
        choices = ('walker', 'rofi') if preferred == 'walker' else ('rofi', 'walker')
        for choice in choices:
            executable = shutil.which(choice)
            if not executable:
                continue
            command = [executable]
            if choice == 'rofi':
                # Share the dashboard's single picker and its current deck pins.
                try:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                        connection.settimeout(1)
                        connection.connect(str(args.root / 'state/native.sock'))
                        connection.sendall(b'app-launcher\n')
                        if connection.recv(16).strip() == b'ok':
                            return
                except OSError:
                    pass
                command.extend(['-show', 'drun'])
                theme = args.root / 'templates/launcher.rasi'
                if theme.is_file():
                    from app_launcher import theme_args
                    command.extend(theme_args(args.root))
            os.execv(executable, command)
        raise RuntimeError('Install Rofi or Walker to open the application launcher.')
    apps = applications()
    if args.action in ('recent', 'recent-clean'):
        items = recent(apps, clean=args.action == 'recent-clean')
        print(json.dumps(items[:12] if args.action == 'recent-clean' else items))
    elif args.action == 'launch':
        if not args.identifier or args.identifier not in apps:
            raise RuntimeError('This application is no longer installed.')
        launch(apps[args.identifier])
    elif args.action == 'pin':
        if not args.identifier or args.identifier not in apps:
            raise RuntimeError('This application is no longer installed.')
        toggle_pin(args.identifier)
    elif args.action in ('pin-add', 'pin-remove', 'pin-swap'):
        if not args.identifier or not SAFE_ID.fullmatch(args.identifier):
            raise RuntimeError('Invalid application identifier.')
        if args.action == 'pin-add' and args.identifier not in apps:
            raise RuntimeError('This application is no longer installed.')
        values = change_pin(args.identifier, args.action.removeprefix('pin-'), args.target)
        print(json.dumps([{key: apps[item][key] for key in ('id', 'name', 'icon')}
                          for item in values if item in apps]))
    elif args.action == 'spotify':
        spotify = match_app(apps, 'spotify', 'spotify-launcher', 'com.spotify.client')
        if not spotify:
            raise RuntimeError('Spotify is not installed.')
        launch(spotify)
    elif args.action == 'media':
        open_player(apps)
    else:
        open_calendar(apps, args.root)


if __name__ == '__main__':
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        notify(str(error))
        raise SystemExit(1)
