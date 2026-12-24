#!/usr/bin/python3
"""PoeDeck's standalone top bar and native launcher actions."""
import argparse
from datetime import datetime
from functools import lru_cache
import hashlib
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import runpy
import signal
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen


MODES = ('auto', 'native', 'ml4w')
HEIGHT = 38
BAR_BUTTONS = ('workspaces', 'dashboard', 'poedeck-update', 'clock', 'now-playing', 'notifications',
               'system-updates', 'battery', 'profile', 'volume', 'tray', 'session-power')
HYPRMOD_REVISION = '4a7ce3cf920b277c7a48ba4891ade75785534eed'
HYPRMOD_INSTALLER_SHA256 = '6ce0cb46e4e73b59957c39f3219df0e6eccad6743b9afa21262a3b1dffc838b4'


def config_home():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')


def read_settings(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


BAR_GROUPS = {
    'left': ['workspaces'],
    'center': ['dashboard', 'poedeck-update', 'clock', 'now-playing'],
    'right': ['notifications', 'system-updates', 'battery', 'profile', 'volume', 'tray', 'menu', 'session-power'],
}
WORKSPACE_STYLES = ('classic', 'numbers', 'dots', 'pills', 'applications', 'minimal')
DENSITIES = ('compact', 'comfortable', 'spacious')
BAR_LIMITS = {'height': (32, 90, HEIGHT), 'width': (40, 100, 100), 'opacity': (0, 100, 88),
              'rounding': (0, 32, 0), 'buttonSize': (24, 80, 34), 'textSize': (1, 54, 14),
              'workspaceIconLimit': (0, 99, 0), 'blurSize': (0, 100, 0)}
MONITOR_BAR_KEYS = ('height', 'width', 'opacity', 'buttonSize', 'textSize')


def monitor_bar_preferences(raw):
    if not isinstance(raw, dict):
        return {}
    result = {}
    for name, overrides in raw.items():
        if not isinstance(name, str) or not name or len(name) > 80 or not isinstance(overrides, dict):
            continue
        accepted = {key: max(BAR_LIMITS[key][0], min(BAR_LIMITS[key][1], overrides[key]))
                    for key in MONITOR_BAR_KEYS if type(overrides.get(key)) is int}
        if type(overrides.get('autoHide')) is bool:
            accepted['autoHide'] = overrides['autoHide']
        if accepted:
            result[name] = accepted
    return result


def connected_monitors():
    if not is_hyprland():
        return []
    try:
        value = json.loads(subprocess.check_output(['hyprctl', 'monitors', '-j'], text=True,
                                                   stderr=subprocess.DEVNULL, timeout=2))
        return [entry['name'] for entry in value if isinstance(entry, dict) and isinstance(entry.get('name'), str)]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def bar_preferences(root):
    from surface_theme import gradient_preferences, button_preferences
    raw = read_settings(root / 'bar-preferences.json')
    raw.setdefault('buttonSize', raw.get('workspaceSize'))
    prefs = {key: min(high, max(low, raw[key])) if type(raw.get(key)) is int else default
             for key, (low, high, default) in BAR_LIMITS.items()}
    prefs.update({key: raw[key] if type(raw.get(key)) is bool else default
                  for key, default in (('sleek', False), ('nowPlaying', True), ('appIcons', True), ('edgeHighlight', True), ('autoHide', False), ('blur', False), ('transparentBorder', False))})
    import theme_manager
    if raw.get('barProvider') in ('native', 'ml4w'):
        prefs['barProvider'] = raw['barProvider']
    style = raw.get('workspaceStyle')
    prefs['workspaceStyle'] = style if style in WORKSPACE_STYLES else 'classic'
    prefs['density'] = raw['density'] if raw.get('density') in DENSITIES else 'comfortable'
    prefs['theme'] = theme_manager.preferences(raw.get('theme'))
    prefs['wallpaperThemes'] = theme_manager.library(raw.get('wallpaperThemes'))
    prefs['savedThemes'] = theme_manager.library(raw.get('savedThemes'))
    prefs['gradient'] = gradient_preferences(raw.get('gradient'))
    prefs['buttons'] = button_preferences(raw.get('buttons'))
    prefs['launcher'] = raw['launcher'] if raw.get('launcher') in ('rofi', 'walker') else 'rofi'
    prefs['monitorOverrides'] = monitor_bar_preferences(raw.get('monitorOverrides'))
    hidden = raw.get('hidden', [])
    prefs['hidden'] = [key for key in BAR_BUTTONS if isinstance(hidden, list) and key in hidden]
    saved_groups = raw.get('groups', {})
    prefs['groups'] = {key: [] for key in BAR_GROUPS}
    seen = set()
    if isinstance(saved_groups, dict):
        for group in BAR_GROUPS:
            entries = saved_groups.get(group)
            if isinstance(entries, list):
                for key in entries:
                    if isinstance(key, str) and key in (*BAR_BUTTONS, 'menu') and key not in seen:
                        prefs['groups'][group].append(key)
                        seen.add(key)
    for group, keys in BAR_GROUPS.items():
        prefs['groups'][group].extend(key for key in keys if key not in seen)
    if 'notifications' in prefs['groups']['center']:
        prefs['groups']['center'].remove('notifications')
        prefs['groups']['right'].insert(0, 'notifications')
    swap = raw.get('workspaceCenterSwap')
    if isinstance(swap, dict) and swap.get('origin') in ('left', 'right') and isinstance(swap.get('controls'), list):
        prefs['workspaceCenterSwap'] = {'origin': swap['origin'],
                                       'controls': [key for key in swap['controls'] if key in BAR_BUTTONS or key == 'menu']}
    return prefs


def write_bar_preferences(path, prefs):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps(prefs))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def bar_height(prefs, changed=None):
    # A manual shrink can cap the other control. Respect that cap until it is edited.
    height = prefs['height']
    if changed in (None, 'textSize'):
        height = max(height, (3 * prefs.get('textSize', 14) + 1) // 2 + 8)
    if changed in (None, 'buttonSize'):
        height = max(height, (prefs['buttonSize'] + 1) // 2 + 8)
    return height


def effective_bar_preferences(root):
    saved = bar_preferences(root)
    try:
        with (root / 'bar-preview.lock').open() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return read_settings(root / 'bar-preview.json') or saved
    except OSError:
        pass
    from theme_manager import active_preferences
    return active_preferences(root, saved)


def update_bar_preferences(root, update):
    path = root / 'bar-preferences.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prefs = bar_preferences(root)
        update(prefs)
        write_bar_preferences(path, prefs)


def move_bar_control(prefs, key, group, delta=0):
    groups = prefs['groups']
    current = next(name for name, keys in groups.items() if key in keys)
    entries = groups[current]
    index = entries.index(key)
    entries.remove(key)
    destination = groups[group]
    if key == 'workspaces' and group == 'center' and current != group:
        prefs['workspaceCenterSwap'] = {'origin': current, 'controls': destination[:]}
        entries[index:index] = destination
        destination[:] = [key]
        return
    if key == 'workspaces' and current == 'center' and group != current:
        swap = prefs.pop('workspaceCenterSwap', None)
        origin = swap['origin'] if swap else group
        displaced = swap['controls'] if swap else BAR_GROUPS['center']
        # The legacy editor kept no swap record. Recover its default centre controls
        # when the workspace strip was left alone in the centre.
        if swap or not entries:
            origin_entries = groups[origin]
            returning = [item for item in origin_entries if item in displaced]
            slot = origin_entries.index(returning[0]) if origin == group and returning else len(destination)
            origin_entries[:] = [item for item in origin_entries if item not in returning]
            entries[index:index] = returning
            destination.insert(slot, key)
            return
    index = index + delta if current == group else len(destination)
    destination.insert(max(0, min(len(destination), index)), key)


def update_count_state(count):
    return 'unknown' if count < 0 else 'critical' if count > 50 else 'pending' if count > 10 else 'current'


def hidden_bar_buttons(root):
    return bar_preferences(root)['hidden']


def set_bar_button(root, key, shown):
    if key not in BAR_BUTTONS:
        raise ValueError('Unknown bar button.')

    def update(prefs):
        prefs['hidden'] = [item for item in prefs['hidden'] if item != key]
        if not shown:
            prefs['hidden'].append(key)

    update_bar_preferences(root, update)


def mode(root):
    return read_settings(root / 'install.json').get('quicklauncher', 'auto')


def is_hyprland():
    desktop = os.environ.get('XDG_CURRENT_DESKTOP', '').casefold()
    return 'hyprland' in desktop.split(':') if desktop else bool(os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'))


def hypr_command(*arguments):
    from workspace import hyprland_environment
    return subprocess.check_output(['hyprctl', *arguments], env=hyprland_environment(),
                                   text=True, stderr=subprocess.PIPE, timeout=4).strip()


def ensure_layer_blur(surface):
    """Also support sessions without PoeDeck's Hyprland configuration include."""
    namespace = {'rail': 'poedeck-app-rail-blur', 'dashboard': 'poedeck-dashboard-blur'}[surface]
    rule = f'poedeck_{surface}_blur'
    try:
        result = hypr_command('eval', f'if not {rule} then {rule} = hl.layer_rule({{'
                              f'name = "poedeck-{surface}-blur", match = {{namespace = "^{namespace}$"}}, '
                              'blur = true, ignore_alpha = 0.02}) end')
        if result.lower() == 'ok':
            return
    except subprocess.CalledProcessError:
        pass
    if hypr_command('keyword', 'layerrule', f'blur,^{namespace}$').lower() != 'ok':
        raise RuntimeError(f'Hyprland could not apply the {surface} blur.')


def hyprland_rounding():
    try:
        value = json.loads(hypr_command('-j', 'getoption', 'decoration:rounding'))['int']
        if type(value) is int and value >= 0:
            return value
    except (ImportError, OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        pass
    return None


def release_blur_override(root):
    """Release a previous version’s override only if it still owns the current value."""
    state = root / 'state'
    state.mkdir(exist_ok=True)
    path = state / 'blur-override.json'
    with (state / 'blur-override.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        session = os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')
        previous = read_settings(path)
        if not previous:
            return
        current = json.loads(hypr_command('-j', 'getoption', 'decoration:blur:size'))['int']
        if type(current) is not int or not 0 <= current <= 100:
            raise ValueError('Invalid Hyprland blur size')
        original = previous.get('original')
        owned = (session and previous.get('session') == session and current == previous.get('applied')
                 and type(original) is int and 0 <= original <= 100)
        target = original if owned else current
        if current != target:
            try:
                result = hypr_command('eval', 'hl.config({decoration={blur={size=' + str(target) + '}}})')
            except subprocess.CalledProcessError:
                result = ''
            if result.lower() != 'ok':
                hypr_command('keyword', 'decoration:blur:size', str(target))
            if json.loads(hypr_command('-j', 'getoption', 'decoration:blur:size'))['int'] != target:
                raise RuntimeError('Hyprland did not apply the blur size')
        path.unlink(missing_ok=True)


def set_frame_blur_strength(root, strength):
    """Apply a saved frame blur size while retaining the user's Hyprland value."""
    if not 0 <= strength <= 100:
        raise ValueError('Blur strength must be between 0 and 100.')
    if strength == 0:
        release_blur_override(root)
        return
    state = root / 'state'
    state.mkdir(exist_ok=True)
    path = state / 'blur-override.json'
    with (state / 'blur-override.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = json.loads(hypr_command('-j', 'getoption', 'decoration:blur:size'))['int']
        if type(current) is not int or not 0 <= current <= 100:
            raise ValueError('Invalid Hyprland blur size')
        previous = read_settings(path)
        owned = (previous.get('session') == os.environ.get('HYPRLAND_INSTANCE_SIGNATURE') and
                 previous.get('applied') == current and type(previous.get('original')) is int)
        original = previous['original'] if owned else current
        if current != strength:
            try:
                result = hypr_command('eval', 'hl.config({decoration={blur={size=' + str(strength) + '}}})')
            except subprocess.CalledProcessError:
                result = ''
            if result.lower() != 'ok':
                hypr_command('keyword', 'decoration:blur:size', str(strength))
            actual = json.loads(hypr_command('-j', 'getoption', 'decoration:blur:size'))['int']
            if actual != strength:
                raise RuntimeError('Hyprland did not apply the frame blur strength')
        write_bar_preferences(path, {'session': os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'),
                                     'original': original, 'applied': strength})


def set_bar_blur(enabled):
    value = 'true' if enabled else 'false'
    command = ('if not poedeck_bar_blur then poedeck_bar_blur = hl.layer_rule({'
               'name = "poedeck-bar-blur", match = {namespace = "^poedeck-quicklauncher$"}, '
               'blur = true, ignore_alpha = 0.02}) end; poedeck_bar_blur:set_enabled(' + value + ')')
    try:
        result = hypr_command('eval', command)
    except subprocess.CalledProcessError:
        result = ''
    if result.lower() == 'ok':
        # Keep popup support optional on older Hyprland releases.
        try:
            hypr_command('eval', 'if not poedeck_popup_blur then poedeck_popup_blur = hl.layer_rule({'
                         'name = "poedeck-popup-blur", match = {namespace = "^poedeck-quicklauncher$"}, '
                         'blur_popups = true}) end; poedeck_popup_blur:set_enabled(' + value + ')')
        except subprocess.CalledProcessError:
            pass
    else:
        if enabled:
            result = hypr_command('keyword', 'layerrule', 'blur,^poedeck-quicklauncher$')
        else:
            result = hypr_command('keyword', 'layerrule', 'unset,^poedeck-quicklauncher$')
        if result.lower() != 'ok':
            raise RuntimeError(result or 'Hyprland could not apply the bar blur.')


def set_workspace_mode(floating):
    action = 'enable' if floating else 'disable'
    code = ('local ws = hl.get_active_workspace(); '
            'for _, win in ipairs(hl.get_windows()) do '
            'if win.workspace and win.workspace.id == ws.id then '
            'hl.dispatch(hl.dsp.window.float({window = win, action = "' + action + '"})) end end')
    try:
        result = hypr_command('eval', code)
    except subprocess.CalledProcessError:
        result = ''
    if result.lower() != 'ok':
        workspace = json.loads(hypr_command('activeworkspace', '-j'))['id']
        for window in json.loads(hypr_command('clients', '-j')):
            address = window.get('address', '')
            if window.get('workspace', {}).get('id') == workspace and re.fullmatch(r'0x[0-9a-fA-F]+', address):
                result = hypr_command('dispatch', 'setfloating' if floating else 'settiled', 'address:' + address)
                if result.lower() != 'ok':
                    raise RuntimeError(result or 'Could not change the workspace window mode.')


def hypridle_processes(root):
    helpers = runpy.run_path(str(root / 'scripts/idle-control.py'))
    from workspace import hyprland_environment
    session = hyprland_environment()
    identity = session.get('HYPRLAND_INSTANCE_SIGNATURE')
    display = session.get('WAYLAND_DISPLAY')
    return [proc for proc in helpers['processes']()
            if (identity and proc['env'].get('HYPRLAND_INSTANCE_SIGNATURE') == identity)
            or (display and proc['env'].get('WAYLAND_DISPLAY') == display)]


def set_hypridle(root, enabled):
    processes = hypridle_processes(root)
    if enabled and not processes:
        helpers = runpy.run_path(str(root / 'scripts/idle-control.py'))
        config, _ = helpers['discover']()
        command = shlex.join(['hypridle', '-c', str(config)])
        try:
            if hypr_command('eval', 'hl.exec_cmd(' + json.dumps(command) + ')').lower() == 'ok':
                return
        except subprocess.CalledProcessError:
            pass
        result = hypr_command('dispatch', 'exec', command)
        if result.lower() != 'ok':
            raise RuntimeError(result or 'Hyprland could not start Hypridle.')
    elif not enabled:
        for proc in processes:
            if proc['service'] == 'hypridle.service':
                subprocess.run(['systemctl', '--user', 'stop', proc['service']], check=True, timeout=5)
            else:
                try:
                    os.kill(proc['pid'], signal.SIGTERM)
                except ProcessLookupError:
                    pass


def uses_native(root, preference=None):
    preference = preference or mode(root)
    if preference == 'native':
        return True
    if preference == 'ml4w':
        return False
    config = config_home()
    bar = read_settings(config / 'ml4w-statusbar/config.json').get('bar', {})
    return not (is_hyprland() and quickshell_path() and
                (config / 'quickshell/StatusbarApp/StatusbarWindow.qml').is_file() and
                (not isinstance(bar, dict) or bar.get('enabled', True)))


def quickshell_path():
    return shutil.which('qs') or shutil.which('quickshell')


def native_supported(root):
    if read_settings(root / 'install.json').get('package_backend') == 'apt' and not is_hyprland():
        return False
    return bool(os.environ.get('WAYLAND_DISPLAY') and (quickshell_path() or shutil.which('waybar')))


def bar_provider(root):
    choice = read_settings(root / 'bar-preferences.json').get('barProvider')
    return choice if choice in ('native', 'ml4w') else mode(root)


def ml4w_installed():
    config = config_home() / 'quickshell'
    return bool(is_hyprland() and os.environ.get('WAYLAND_DISPLAY') and quickshell_path()
                and (config / 'shell.qml').is_file()
                and (config / 'StatusbarApp/StatusbarWindow.qml').is_file())


def ml4w_enabled():
    bar = read_settings(config_home() / 'ml4w-statusbar/config.json').get('bar', {})
    return not isinstance(bar, dict) or bar.get('enabled', True)


def available(root):
    if not native_supported(root):
        return False
    preference = bar_provider(root)
    if preference == 'ml4w':
        # Keep a usable bar if ML4W starts late or disappears after an update.
        return not (ml4w_installed() and ml4w_enabled() and ml4w_running(int(time.monotonic() // 5)))
    return uses_native(root, preference) or not ml4w_running(int(time.monotonic() // 5))


def set_ml4w_bar(enabled):
    command = [quickshell_path(), '-p', str(config_home() / 'quickshell/shell.qml')]
    subprocess.run([*command, 'ipc', 'call', 'statusbar', 'enable' if enabled else 'disable'],
                   capture_output=True, text=True, check=True, timeout=3)
    for _ in range(40):
        if ml4w_enabled() == enabled:
            return
        time.sleep(.05)
    raise RuntimeError('ML4W did not confirm the bar change.')


def select_bar(root, choice):
    """Switch only the status bar, leaving installer and shell configuration intact."""
    if choice not in ('native', 'ml4w'):
        raise ValueError('Unknown bar provider.')
    if not native_supported(root):
        raise RuntimeError('A supported Wayland session with QuickShell or Waybar is required.')
    installed = ml4w_installed()
    if choice == 'ml4w' and not installed:
        raise RuntimeError('ML4W requires Hyprland and the ML4W QuickShell status bar.')
    ml4w_running.cache_clear()
    running = installed and ml4w_running(0)
    if choice == 'ml4w' and not running:
        subprocess.run([quickshell_path(), '-p', str(config_home() / 'quickshell/shell.qml'),
                        '--no-duplicate', '--daemonize'], check=True, timeout=6, capture_output=True)
        ml4w_running.cache_clear()
        running = ml4w_running(0)
        if not running:
            raise RuntimeError('The ML4W status bar did not start.')
    previous = running and ml4w_enabled()
    change = running and previous != (choice == 'ml4w')
    try:
        if change:
            set_ml4w_bar(choice == 'ml4w')
        path = root / 'bar-preferences.json'
        with path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            prefs = json.loads(path.read_text()) if path.exists() else {}
            if not isinstance(prefs, dict):
                raise ValueError('Invalid bar preferences.')
            write_bar_preferences(path, dict(prefs, barProvider=choice))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        if change:
            set_ml4w_bar(previous)
        raise
    finally:
        ml4w_running.cache_clear()


@lru_cache(maxsize=1)
def ml4w_running(_interval):
    try:
        config = config_home() / 'quickshell/shell.qml'
        check = subprocess.run([quickshell_path() or 'qs', '-p', str(config), 'ipc', 'show'],
                               capture_output=True, text=True,
                               timeout=1, check=False)
        return any(line.strip() == 'target statusbar' for line in check.stdout.splitlines())
    except (OSError, subprocess.SubprocessError):
        return False


def bar_config(root):
    def cmd(script, *args):
        return shlex.join([sys.executable, str(root / 'scripts' / script), *args])

    action = lambda name: cmd('quicklauncher.py', name)
    control = lambda name: cmd('dashboard-control.py', '--root', str(root), name)
    workspaces = ('hyprland/workspaces' if is_hyprland() else
                  'sway/workspaces' if os.environ.get('SWAYSOCK') else 'ext/workspaces')
    return {
        'name': 'poedeck-quicklauncher', 'reload_style_on_change': True, 'position': 'top', 'layer': 'top', 'height': HEIGHT,
        'modules-left': [workspaces],
        'modules-center': ['custom/dashboard', 'custom/deck-update', 'clock', 'custom/notifications'],
        'modules-right': ['custom/packages', 'battery', 'power-profiles-daemon', 'pulseaudio',
                          'tray', 'custom/sidebar', 'custom/power'],
        workspaces: {'format': '{name}'},
        'custom/dashboard': {'exec': action('dashboard-status'),
                             'on-click': control('toggle'), 'interval': 2, 'return-type': 'json'},
        'custom/deck-update': {'exec': action('update-status'), 'on-click': action('maintenance'),
                               'interval': 2, 'return-type': 'json', 'escape': True},
        'clock': {'format': '{:%H:%M}'},
        'custom/notifications': {'exec': action('notification-status'), 'return-type': 'json',
                                 'interval': 2, 'on-click': action('notifications')},
        'custom/packages': {'exec': action('package-status'), 'return-type': 'json', 'interval': 300,
                            'on-click': shlex.join([str(root / 'scripts/launch.sh'), 'system-upgrade']),
                            'on-click-right': cmd('packages.py', 'launch')},
        'battery': {'format': '{capacity}%', 'format-charging': '{capacity}%'},
        'power-profiles-daemon': {'format': '\u00a0'},
        'pulseaudio': {'format': '{volume}%', 'format-muted': 'Muted',
                       'on-click': action('volume')},
        'tray': {'icon-size': 17, 'spacing': 8},
        'custom/sidebar': {'format': '\u00a0', 'tooltip-format': 'PoeDeck sidebar', 'on-click': action('sidebar')},
        'custom/power': {'format': '\u00a0', 'tooltip-format': 'Power menu', 'on-click': action('power')},
    }


def write_waybar_style(root, palette):
    from surface_theme import desktop_css

    path = root / 'state/quicklauncher.css'
    css = desktop_css(root, 'quicklauncher.css', palette)
    prefs = effective_bar_preferences(root)
    radius = min(prefs['rounding'], prefs['height'] / 2)
    css += f'\nwindow#waybar.poedeck-quicklauncher {{ border-radius: {radius:g}px; }}\n'.encode()
    if not path.exists() or path.read_bytes() != css:
        path.write_bytes(css)
    return path


def start(root, palette=None):
    if not available(root):
        return None
    shell = root / 'templates/quickshell/shell.qml'
    if (executable := quickshell_path()) and shell.is_file():
        icon_roots = (Path.home() / '.local/share/icons', Path.home() / '.icons', Path('/usr/share/icons'))
        icon_theme = 'kora' if any((path / 'kora/index.theme').is_file() for path in icon_roots) else 'Adwaita'
        environment = {**os.environ, 'POEDECK_ROOT': str(root), 'QS_ICON_THEME': icon_theme}
        environment['POEDECK_HAS_BRIGHTNESS'] = ('1' if shutil.which('brightnessctl')
                                                   and any(Path('/sys/class/backlight').glob('*')) else '0')
        if is_hyprland() and not environment.get('HYPRLAND_INSTANCE_SIGNATURE'):
            try:
                instances = json.loads(subprocess.check_output(['hyprctl', 'instances', '-j'], timeout=2))
                matches = [item['instance'] for item in instances if item.get('wl_socket') == environment.get('WAYLAND_DISPLAY')]
                if len(matches) == 1:
                    environment['HYPRLAND_INSTANCE_SIGNATURE'] = matches[0]
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                pass
        return subprocess.Popen([executable, '-p', str(shell)], env=environment,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    config = root / 'state/quicklauncher.json'
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(bar_config(root), indent=2) + '\n')
    return subprocess.Popen(['waybar', '-c', str(config), '-s', str(write_waybar_style(root, palette))],
                            stdin=subprocess.DEVNULL, start_new_session=True)


def hyprmod_plan():
    executable = shutil.which('hyprmod')
    if not executable:
        local = Path.home() / '.local/bin/hyprmod'
        if os.access(local, os.X_OK):
            executable = str(local)
    if executable:
        return executable, None
    try:
        distribution = platform.freedesktop_os_release()
    except OSError:
        distribution = {}
    family = {distribution.get('ID'), *distribution.get('ID_LIKE', '').split()}
    helper = (shutil.which('yay') or shutil.which('paru')) if 'arch' in family else None
    if helper:
        return None, [helper, '-S', 'hyprmod']
    for tool in ('uv', 'pipx'):
        if executable := shutil.which(tool):
            return None, [executable, *(['tool'] if tool == 'uv' else []), 'install',
                          'git+https://github.com/BlueManCZ/hyprmod.git']
    return None, [sys.executable, __file__, 'hyprmod-install']


def install_hyprmod():
    url = f'https://raw.githubusercontent.com/BlueManCZ/hyprmod/{HYPRMOD_REVISION}/install.sh'
    try:
        with urlopen(url, timeout=20) as response:
            script = response.read()
        if hashlib.sha256(script).hexdigest() != HYPRMOD_INSTALLER_SHA256:
            raise ValueError('The HyprMod installer did not match its recorded checksum.')
        with tempfile.TemporaryDirectory(prefix='poedeck-hyprmod-') as temporary:
            installer = Path(temporary) / 'install.sh'
            installer.write_bytes(script)
            environment = {**os.environ, 'HYPRMOD_SOURCE':
                           f'git+https://github.com/BlueManCZ/hyprmod.git@{HYPRMOD_REVISION}'}
            subprocess.run(['sh', str(installer)], env=environment, check=True)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'HyprMod installation failed. {exc}', file=sys.stderr)
        if sys.stdin.isatty():
            input('Press Enter to close…')
        return 1


def desktop_call(method, *args):
    return subprocess.check_output(
        ['gdbus', 'call', '--session', '--timeout', '20', '--dest', 'org.poedeck.Desktop',
         '--object-path', '/org/poedeck/Desktop', '--method', 'org.poedeck.Desktop.' + method, *args],
        text=True, stderr=subprocess.PIPE, timeout=21).strip()


def notifications():
    try:
        if desktop_call('ToggleNotifications') == '(true,)':
            return
    except (OSError, subprocess.SubprocessError):
        pass
    for command in (['swaync-client', '-t'], ['dunstctl', 'history-pop']):
        try:
            if shutil.which(command[0]) and subprocess.run(command, check=False, timeout=4).returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            continue


PROFILE_TITLES = {'power-saver': 'Power Saver', 'balanced': 'Balanced', 'performance': 'Performance'}


def power_profiles():
    current = subprocess.check_output(['powerprofilesctl', 'get'], text=True, timeout=3).strip()
    output = subprocess.check_output(['powerprofilesctl', 'list'], text=True, timeout=3)
    profiles = re.findall(r'^\s*\*?\s*(power-saver|balanced|performance):', output, re.MULTILINE)
    return {'name': current, 'available': profiles}


def lock_session(root):
    if is_hyprland() and (locker := shutil.which('hyprlock')):
        existing = config_home() / 'hypr/hyprlock.conf'
        configuration = existing if existing.is_file() else root / 'templates/hyprlock.conf'
        subprocess.run([locker, '--config', str(configuration)], check=False)
    elif os.environ.get('WAYLAND_DISPLAY') and (locker := shutil.which('swaylock')):
        existing = config_home() / 'swaylock/config'
        command = [locker] if existing.is_file() else [locker, '--color', '201a2e']
        subprocess.run(command, check=False)
    else:
        subprocess.run(['loginctl', 'lock-session'], check=False)


def screenshot():
    folder = Path.home() / 'Pictures/Screenshots'
    try:
        selection = subprocess.check_output(['slurp'], text=True).strip()
        if not selection:
            return
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / datetime.now().strftime('Screenshot-%Y-%m-%d-%H%M%S-%f.png')
        subprocess.run(['grim', '-g', selection, str(path)], timeout=15, check=True)
        if shutil.which('wl-copy'):
            with path.open('rb') as image:
                subprocess.run(['wl-copy', '--type', 'image/png'], stdin=image, timeout=5, check=False)
        if shutil.which('notify-send'):
            subprocess.run(['notify-send', 'Screenshot saved', str(path)], timeout=3, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        print(f'Screenshot could not be captured: {error}', file=sys.stderr)


def wallpaper_carousel(root, window, body):
    from gi.repository import GdkPixbuf, GLib, Gtk

    window.set_title('PoeDeck wallpapers')
    state = root / 'state/quicklauncher-wallpaper.json'
    settings = read_settings(state)
    pages = Gtk.Stack()
    body.pack_start(pages, True, True, 0)
    gallery = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    pages.add_named(gallery, 'gallery')
    folder_title = Gtk.Label(xalign=0, ellipsize=3)
    status = Gtk.Label(xalign=0, wrap=True)
    tiles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, row_spacing=8, column_spacing=8)
    tiles.set_valign(Gtk.Align.START)
    selected = None
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(tiles)
    header = Gtk.Box(spacing=10)
    title = Gtk.Label(label='Wallpapers', xalign=0)
    title.get_style_context().add_class('summary')
    header.pack_start(title, True, True, 0)
    body.drag_handle = title
    close = Gtk.Button.new_from_icon_name('window-close-symbolic', Gtk.IconSize.BUTTON)
    body.drag_excluded = close
    close.get_accessible().set_name('Close wallpaper picker')
    close.connect('clicked', lambda *_: window.destroy())
    header.pack_end(close, False, False, 0)
    gallery.pack_start(header, False, False, 0)
    gallery.pack_start(folder_title, False, False, 0)
    gallery.pack_start(scroll, True, True, 0)
    gallery.pack_start(status, False, False, 0)
    generation = 0
    applied = read_settings(root / 'state/native-desktop.json')

    def set_status(message):
        status.set_text(message)
        return False

    def apply(tile, path):
        nonlocal selected
        if window.get_sensitive():
            window.set_sensitive(False)
            set_status('Applying wallpaper…')

            def finish(message, succeeded=False):
                nonlocal selected
                window.set_sensitive(True)
                if succeeded:
                    if selected is not None:
                        selected.get_style_context().remove_class('selected')
                    selected = tile
                    applied['wallpaper'] = str(path.resolve())
                    tile.get_style_context().add_class('selected')
                return set_status(message)

            def work():
                try:
                    desktop_call('SetWallpaper', str(path))
                except (OSError, subprocess.SubprocessError) as error:
                    message = getattr(error, 'stderr', '') or str(error)
                    message = message.strip().split('org.poedeck.Desktop.Error: ')[-1]
                    GLib.idle_add(finish, message)
                else:
                    GLib.idle_add(finish, 'Applied ' + path.name, True)

            threading.Thread(target=work, daemon=True).start()

    def open_folder(folder):
        nonlocal generation, selected
        selected = None
        generation += 1
        requested = generation
        for tile in tiles.get_children():
            tile.destroy()
        folder_title.set_text(str(folder))
        folder_title.set_tooltip_text(str(folder))
        set_status('Loading wallpapers…')

        def show_tile(path, pixbuf):
            nonlocal selected
            if requested != generation:
                return False
            tile = Gtk.Button()
            tile.set_tooltip_text(path.name)
            tile.get_accessible().set_name(path.name)
            tile.add(Gtk.Image.new_from_pixbuf(pixbuf))
            if str(path.resolve()) == applied.get('wallpaper'):
                selected = tile
                tile.get_style_context().add_class('selected')
            tile.connect('clicked', apply, path)
            tiles.add(tile)
            tile.get_parent().show_all()
            return False

        def work():
            count = 0
            try:
                for path in sorted(folder.iterdir(), key=lambda value: value.name.casefold()):
                    if requested != generation:
                        return
                    if path.suffix.casefold() not in ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.mp4', '.webm', '.mkv', '.mov'):
                        continue
                    try:
                        if path.suffix.casefold() in ('.mp4', '.webm', '.mkv', '.mov'):
                            ffmpeg = shutil.which('ffmpeg')
                            if not ffmpeg:
                                continue
                            frame = subprocess.run([ffmpeg, '-v', 'error', '-i', str(path), '-frames:v', '1',
                                                    '-f', 'image2pipe', '-vcodec', 'png', '-'],
                                                   capture_output=True, timeout=8, check=True).stdout
                            loader = GdkPixbuf.PixbufLoader.new_with_type('png')
                            loader.write(frame)
                            loader.close()
                            pixbuf = loader.get_pixbuf().scale_simple(196, 124, GdkPixbuf.InterpType.BILINEAR)
                        else:
                            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 196, 124, True)
                    except (GLib.Error, OSError, subprocess.SubprocessError):
                        continue
                    GLib.idle_add(show_tile, path, pixbuf)
                    count += 1
                message = f'{count} wallpapers' if count else 'No wallpapers found in this folder.'
            except OSError:
                message = 'Could not read this folder.'
            GLib.idle_add(lambda: set_status(message) if requested == generation else False)

        threading.Thread(target=work, daemon=True).start()

    browser = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    chooser = Gtk.FileChooserWidget(action=Gtk.FileChooserAction.SELECT_FOLDER)
    browser.pack_start(chooser, True, True, 0)
    buttons = Gtk.ButtonBox(layout_style=Gtk.ButtonBoxStyle.END, spacing=8)
    cancel = Gtk.Button(label='Back')
    cancel.connect('clicked', lambda *_: pages.set_visible_child_name('gallery'))
    buttons.add(cancel)
    use = Gtk.Button(label='Use this folder')

    def select_folder(*_):
        folder = chooser.get_filename() or chooser.get_current_folder()
        if folder and Path(folder).is_dir():
            state.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(str(state), json.dumps({'folder': folder}).encode())
            open_folder(Path(folder))
            pages.set_visible_child_name('gallery')

    use.connect('clicked', select_folder)
    buttons.add(use)
    browser.pack_start(buttons, False, False, 0)
    pages.add_named(browser, 'folders')

    def choose(_button):
        displayed = folder_title.get_text()
        if Path(displayed).is_dir():
            chooser.set_current_folder(displayed)
        pages.set_visible_child_name('folders')

    browse = Gtk.Button(label='Choose wallpaper folder')
    browse.connect('clicked', choose)
    controls = Gtk.Box(spacing=10)
    controls.pack_start(browse, False, False, 0)
    gallery.pack_start(controls, False, False, 0)
    gallery.reorder_child(controls, 2)
    pictures = Path.home() / 'Pictures'
    default_folder = pictures / 'Wallpapers' if (pictures / 'Wallpapers').is_dir() else pictures
    open_folder(Path(settings.get('folder') or default_folder))


def desktop_actions(root, page, window, save_changes, notice, embedded=False):
    from gi.repository import GLib, Gtk

    def desktop_action(_, action):
        if not embedded and not save_changes():
            return
        try:
            if action == 'match':
                from dashboard_native import match_gtk_appearance
                notice.set_text(match_gtk_appearance(root))
                return
            if action == 'wallpapers':
                subprocess.Popen([sys.executable, str(root / 'scripts/quicklauncher.py'), action],
                                 start_new_session=True)
            else:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(2)
                    connection.connect(str(root / 'state/native.sock'))
                    connection.sendall((action + '\n').encode())
                    if connection.recv(32).strip() != b'ok':
                        raise OSError('PoeDeck could not open the requested setting.')
            if not embedded:
                window.destroy()
        except (OSError, GLib.Error, subprocess.SubprocessError) as exc:
            notice.set_text(str(exc))

    page.pack_start(Gtk.Separator(), False, False, 3)
    for actions in ((('Wallpapers', 'wallpapers'), ('Switch light / dark', 'toggle-theme')),
                    (('SDDM login', 'open-sddm'), ('Profile picture', 'open-profile-picture')),
                    (('Match dashboard icons & font', 'match'),)):
        strip = Gtk.Box(spacing=6, homogeneous=True)
        for title, action in actions:
            control = Gtk.Button(label=title)
            control.connect('clicked', desktop_action, action)
            if action == 'match':
                control.set_tooltip_text('Apply the saved dashboard font and icon theme to GTK apps.')
            strip.pack_start(control, True, True, 0)
        page.pack_start(strip, False, False, 0)


def pack_number(row, spin):
    """Use one adjustment for pointer, keyboard and exact numeric edits."""
    from gi.repository import GObject, Gtk
    caption = row.get_children()[0]
    if isinstance(caption, Gtk.Label):
        caption.set_width_chars(24)
        caption.set_max_width_chars(24)
        caption.set_line_wrap(True)
        row.child_set_property(caption, 'expand', False)
    slider = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=spin.get_adjustment())
    slider.set_draw_value(False)
    slider.set_round_digits(spin.get_digits())
    slider.set_size_request(110, -1)
    slider.get_accessible().set_name('Adjust ' + spin.get_accessible().get_name())
    spin.bind_property('sensitive', slider, 'sensitive', GObject.BindingFlags.SYNC_CREATE)
    row.pack_end(spin, False, False, 0)
    row.pack_end(slider, True, True, 0)
    return slider


def pack_blur_size(parent, adjustment):
    from gi.repository import Gtk
    row = Gtk.Box(spacing=8)
    row.pack_start(Gtk.Label(label='Frame blur strength', xalign=0), True, True, 0)
    slider = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adjustment)
    slider.set_draw_value(False)
    slider.set_hexpand(True)
    row.pack_start(slider, True, True, 0)
    spin = Gtk.SpinButton(adjustment=adjustment, climb_rate=1, digits=0, numeric=True)
    spin.get_accessible().set_name('Frame blur strength')
    pack_number(row, spin)
    parent.pack_start(row, False, False, 0)
    parent.pack_start(Gtk.Label(label=('On Hyprland this changes the compositor blur size for all blurred surfaces; '
                                       '0 follows its existing setting. Elsewhere, it controls wallpaper sampling.'),
                                xalign=0, wrap=True), False, False, 0)


def bar_settings_panel(root, window, body, max_width=1200, provider=None, *, embedded=False,
                       rail_settings=None):
    from gi.repository import Gtk

    body.get_style_context().add_class('poedeck-bar-editor')
    if not embedded:
        window.set_title('PoeDeck Control Hub')
    tabs = Gtk.Notebook()
    if embedded:
        tabs.set_show_tabs(False)
        tabs.set_show_border(False)
        body.pages = tabs
    body.pack_start(tabs, True, True, 0)
    pages = []
    tabs.set_scrollable(True)
    page_names = ('Top bar', 'Bar controls', 'Side bar', 'Desktop', 'System', 'Theme Manager') if rail_settings else (
        'Top bar', 'Bar controls', 'Desktop', 'System', 'Theme Manager')
    for label in page_names:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        contents = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, border_width=8)
        scroll.set_propagate_natural_width(not embedded)
        if embedded:
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_width(max_width)
        scroll.add(contents)
        tabs.append_page(scroll, Gtk.Label(label=label))
        pages.append(contents)
    if rail_settings:
        options, controls, rail_page, desktop, system, theme_page = pages
    else:
        options, controls, desktop, system, theme_page = pages

    session = (root / 'bar-preview.lock').open('a')
    try:
        fcntl.flock(session, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        session.close()
        if embedded:
            body.pack_start(Gtk.Label(label='Bar settings are already open. Close the other editor and try again.'), False, False, 0)
            return None
        window.destroy()
        return
    preview = root / 'bar-preview.json'
    # The previous editor may have died before its destroy callback ran.
    preview.unlink(missing_ok=True)
    import theme_manager
    saved = bar_preferences(root)
    wallpaper = theme_manager.wallpaper(root)
    prefs = theme_manager.active_preferences(root, saved)
    base = theme_manager.profile(saved)
    linked = wallpaper in prefs['wallpaperThemes']

    def to_save():
        data = dict(prefs)
        data['wallpaperThemes'] = dict(prefs['wallpaperThemes'])
        if linked and wallpaper:
            data['wallpaperThemes'][wallpaper] = theme_manager.profile(prefs)
            data.update(base)
        else:
            data['wallpaperThemes'].pop(wallpaper, None)
        return data

    saved_snapshot = json.dumps(saved, sort_keys=True)

    def discard(*_):
        try:
            preview.unlink(missing_ok=True)
        finally:
            session.close()

    (body if embedded else window).connect('destroy', discard)
    notice = Gtk.Label(xalign=0)

    def save_changes(*_):
        nonlocal saved_snapshot
        data = to_save()
        snapshot = json.dumps(data, sort_keys=True)
        if snapshot == saved_snapshot:
            notice.set_text('Bar settings saved.')
            return True

        def commit(saved):
            # The dashboard can switch providers while this editor is open.
            if 'barProvider' in saved:
                data['barProvider'] = saved['barProvider']
            saved.clear()
            saved.update(data)

        try:
            update_bar_preferences(root, commit)
        except OSError as error:
            notice.set_text(f'Could not save changes. {error.strerror or error}')
            return False
        saved_snapshot = snapshot
        notice.set_text('Bar settings saved.')
        return True

    size_controls = {}

    def active_opacity():
        style = theme_manager.styling(prefs['theme'])
        if style['bar'] is not None and 'bar' not in prefs['theme']['keep']:
            return style['bar']
        return prefs['opacity']

    def publish():
        control, handler = size_controls['opacity']
        with control.handler_block(handler):
            control.set_value(active_opacity())
        try:
            write_bar_preferences(preview, prefs)
        except OSError as error:
            notice.set_text(f'Could not preview changes. {error.strerror or error}')
        else:
            notice.set_text('')

    def save(key, value):
        previous = prefs[key]
        if key == 'opacity' and 'bar' not in prefs['theme']['keep']:
            prefs['theme']['keep'].append('bar')
        prefs[key] = value
        if key in ('buttonSize', 'textSize') and value > previous:
            height = bar_height(prefs, key)
            if height > prefs['height']:
                prefs['height'] = height
                control, handler = size_controls['height']
                with control.handler_block(handler):
                    control.set_value(height)
        publish()

    options.pack_start(Gtk.Label(label='PoeDeck Frame appearance applies to the joined top and side surfaces.',
                                 xalign=0, wrap=True), False, False, 0)
    if not is_hyprland():
        body.blur_toggle = Gtk.CheckButton(label='Blur behind the bar and attached rail', active=prefs['blur'])
        body.blur_toggle.connect('toggled', lambda widget: save('blur', widget.get_active()))
        options.pack_start(body.blur_toggle, False, False, 0)
    low, high, _ = BAR_LIMITS['blurSize']
    body.blur_adjustment = Gtk.Adjustment(value=prefs['blurSize'], lower=low, upper=high,
                                         step_increment=1, page_increment=5)
    body.blur_adjustment.connect('value-changed', lambda adj: save('blurSize', round(adj.get_value())))
    pack_blur_size(options, body.blur_adjustment)
    if is_hyprland():
        options.pack_start(Gtk.Label(label='Corner radius follows Hyprland.', xalign=0), False, False, 0)

    density_row = Gtk.Box(spacing=8)
    density_row.pack_start(Gtk.Label(label='Interface density', xalign=0), True, True, 0)
    density_group = Gtk.Box(homogeneous=True, spacing=9)
    first = None
    for key in DENSITIES:
        option = Gtk.RadioButton.new_with_label_from_widget(first, key.title())
        if first is None:
            first = option
        option.set_mode(False)
        option.set_active(key == prefs['density'])
        option.connect('toggled', lambda widget, value=key: save('density', value) if widget.get_active() else None)
        density_group.pack_start(option, True, True, 0)
    density_row.pack_end(density_group, False, False, 0)
    density_row.set_tooltip_text('Change spacing in the native QuickShell bar and menus. '
                                 'Icon sizes and dashboard cards stay unchanged.')
    options.pack_start(density_row, False, False, 0)

    workspace_row = Gtk.Box(spacing=8)
    workspace_row.pack_start(Gtk.Label(label='Workspace style', xalign=0), True, True, 0)
    workspace_style = Gtk.ComboBoxText()
    workspace_style.get_accessible().set_name('Workspace style')
    for style in WORKSPACE_STYLES:
        workspace_style.append(style, style.title())
    workspace_style.set_active_id(prefs['workspaceStyle'])
    workspace_style.connect('changed', lambda widget: save('workspaceStyle', widget.get_active_id()))
    workspace_row.pack_end(workspace_style, False, False, 0)
    options.pack_start(workspace_row, False, False, 0)

    for label, key, unit in (
            ('Height', 'height', 'px'), ('Width', 'width', '%'), ('Opacity', 'opacity', '%'),
            ('Corner rounding', 'rounding', 'px'), ('Top bar button size', 'buttonSize', 'px'),
            ('Top bar text size', 'textSize', 'px'),):
        if key == 'rounding' and is_hyprland():
            continue
        low, high, _ = BAR_LIMITS[key]
        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label=label + ' (' + unit + ')', xalign=0), True, True, 0)
        spin = Gtk.SpinButton.new_with_range(low, high, 1)
        spin.set_value(active_opacity() if key == 'opacity' else prefs[key])
        spin.get_accessible().set_name(label)
        handler = spin.connect('value-changed', lambda widget, field=key: save(field, widget.get_value_as_int()))
        if key == 'rounding':
            spin.set_tooltip_text('Up to half the bar height. The inside bend also follows the workspace gaps.')
        if key == 'opacity':
            spin.set_tooltip_text('Editing opacity overrides the theme. Clear Bar opacity in Theme Manager to follow it again.')
        size_controls[key] = spin, handler
        pack_number(row, spin)
        options.pack_start(row, False, False, 0)

    monitors = connected_monitors()
    if monitors:
        options.pack_start(Gtk.Separator(), False, False, 4)
        monitor_row = Gtk.Box(spacing=8)
        monitor_row.pack_start(Gtk.Label(label='Monitor-specific bar settings', xalign=0), True, True, 0)
        monitor_choice = Gtk.ComboBoxText()
        for name in monitors:
            monitor_choice.append(name, name)
        monitor_choice.set_active(0)
        monitor_row.pack_end(monitor_choice, False, False, 0)
        options.pack_start(monitor_row, False, False, 0)
        monitor_controls = {}

        def refresh_monitor(*_):
            name = monitor_choice.get_active_id()
            overrides = prefs['monitorOverrides'].get(name, {})
            for field, (control, handler) in monitor_controls.items():
                with control.handler_block(handler):
                    control.set_value(overrides.get(field, prefs[field]))
            with monitor_auto.handler_block(auto_handler):
                monitor_auto.set_active(overrides.get('autoHide', prefs['autoHide']))
            monitor_reset.set_sensitive(bool(overrides))

        def save_monitor(field, value):
            name = monitor_choice.get_active_id()
            if not name:
                return
            override = prefs['monitorOverrides'].setdefault(name, {})
            override[field] = value
            if field in ('buttonSize', 'textSize'):
                height = bar_height({**prefs, **override}, field)
                if height > override.get('height', prefs['height']):
                    override['height'] = min(BAR_LIMITS['height'][1], height)
                    height_control, handler = monitor_controls['height']
                    with height_control.handler_block(handler):
                        height_control.set_value(override['height'])
            monitor_reset.set_sensitive(True)
            publish()

        for label, field in (('Height', 'height'), ('Width', 'width'), ('Opacity', 'opacity'),
                             ('Button size', 'buttonSize'), ('Text size', 'textSize')):
            low, high, _ = BAR_LIMITS[field]
            row = Gtk.Box(spacing=8)
            row.pack_start(Gtk.Label(label=label, xalign=0), True, True, 0)
            control = Gtk.SpinButton.new_with_range(low, high, 1)
            control.get_accessible().set_name('Monitor ' + label)
            handler = control.connect('value-changed', lambda widget, key=field: save_monitor(key, widget.get_value_as_int()))
            monitor_controls[field] = control, handler
            pack_number(row, control)
            options.pack_start(row, False, False, 0)
        monitor_auto = Gtk.CheckButton(label='Auto-hide on this monitor')
        auto_handler = monitor_auto.connect('toggled', lambda widget: save_monitor('autoHide', widget.get_active()))
        options.pack_start(monitor_auto, False, False, 0)
        monitor_reset = Gtk.Button(label='Use shared settings for this monitor')

        def reset_monitor(*_):
            prefs['monitorOverrides'].pop(monitor_choice.get_active_id(), None)
            refresh_monitor()
            publish()

        monitor_reset.connect('clicked', reset_monitor)
        options.pack_start(monitor_reset, False, False, 0)
        monitor_choice.connect('changed', refresh_monitor)
        refresh_monitor()

    limit_row = Gtk.Box(spacing=8)
    limit_row.pack_start(Gtk.Label(label='Icons per workspace (0 = unlimited)', xalign=0), True, True, 0)
    limit = Gtk.SpinButton.new_with_range(*BAR_LIMITS['workspaceIconLimit'][:2], 1)
    limit.get_accessible().set_name('Icons per workspace')
    limit.set_value(prefs['workspaceIconLimit'])
    limit.connect('value-changed', lambda widget: save('workspaceIconLimit', widget.get_value_as_int()))
    pack_number(limit_row, limit)
    options.pack_start(limit_row, False, False, 0)

    for label, key in (('Sleek controls (QuickShell)', 'sleek'),
                       ('Now playing beside the clock', 'nowPlaying'),
                       ('Show app icons in workspace buttons', 'appIcons'),
                       ('Highlight edges', 'edgeHighlight'), ('Transparent border', 'transparentBorder'),
                       ('Auto-hide the bar', 'autoHide')):
        toggle = Gtk.CheckButton(label=label, active=prefs[key])
        if key == 'sleek':
            toggle.set_tooltip_text('Use Lucide icons, rounded highlights and wider spacing. '
                                    'Button colours appear on hover and selection.')
        if key == 'appIcons':
            def update_icon_toggle(combo, control=toggle):
                style = combo.get_active_id()
                control.set_sensitive(style in ('classic', 'pills'))
                limit_row.set_sensitive(style == 'applications' or (control.get_sensitive() and control.get_active()))
            toggle.connect('toggled', lambda _: update_icon_toggle(workspace_style))
            workspace_style.connect('changed', update_icon_toggle)
            update_icon_toggle(workspace_style)
            toggle.set_tooltip_text('Applies to Classic and Pills. Applications always shows available icons.')
        if key == 'edgeHighlight':
            toggle.set_tooltip_text('Square joined bars highlight only edges facing the workspace.')
            edge_toggle = toggle
        if key == 'transparentBorder':
            toggle.set_no_show_all(True)
            toggle.set_visible(edge_toggle.get_active())
            edge_toggle.connect('toggled', lambda widget, control=toggle:
                                control.set_visible(widget.get_active()))
        toggle.connect('toggled', lambda widget, field=key: save(field, widget.get_active()))
        options.pack_start(toggle, False, False, 0)

    rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    controls.pack_start(rows, False, False, 0)
    labels = {'dashboard': 'PoeDeck Dashboard', 'poedeck-update': 'Reload or update PoeDeck', 'menu': 'PoeDeck menu', 'tray': 'System tray',
              'profile': 'Power profile', 'session-power': 'Session power'}

    def move(key, group, delta=0):
        if group:
            move_bar_control(prefs, key, group, delta)
            publish()
            render_rows()

    def toggle_control(item, key):
        prefs['hidden'] = [entry for entry in prefs['hidden'] if entry != key]
        if not item.get_active():
            prefs['hidden'].append(key)
        publish()

    def restore_offset(lane, _allocation, offset):
        lane.disconnect_by_func(restore_offset)
        lane.get_hadjustment().set_value(offset)

    def render_rows():
        config = prefs
        offsets = [child.get_hadjustment().get_value() for child in rows.get_children()
                   if isinstance(child, Gtk.ScrolledWindow)]
        for child in rows.get_children():
            child.destroy()
        for lane_index, (group, keys) in enumerate(config['groups'].items()):
            title = {'left': 'Left', 'center': 'Centre', 'right': 'Right'}[group]
            rows.pack_start(Gtk.Label(label=title, xalign=0), False, False, 0)
            strip = Gtk.Box(spacing=4)
            lane = Gtk.ScrolledWindow()
            lane.set_propagate_natural_width(True)
            lane.set_max_content_width(max_width)
            lane.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
            lane.add(strip)
            rows.pack_start(lane, False, False, 0)
            if lane_index < len(offsets):
                lane.connect('size-allocate', restore_offset, offsets[lane_index])
            if not keys:
                strip.pack_start(Gtk.Label(label='No controls'), False, False, 0)
            for index, key in enumerate(keys):
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, border_width=3)
                label = labels.get(key, key.replace('-', ' ').capitalize())
                toggle = Gtk.CheckButton(label=label, active=key not in config['hidden'])
                toggle.set_sensitive(key != 'menu')
                toggle.connect('toggled', toggle_control, key)
                card.pack_start(toggle, False, False, 0)
                actions = Gtk.Box(spacing=7)
                position = Gtk.ComboBoxText()
                position.get_accessible().set_name(label + ' position')
                for location, caption in (('left', 'Left'), ('center', 'Centre'), ('right', 'Right')):
                    position.append(location, caption)
                position.set_active_id(group)
                position.connect('changed', lambda item, field=key: move(field, item.get_active_id()))
                actions.pack_start(position, True, True, 0)
                for delta, description, available in ((-1, 'Move left', index > 0),
                                                       (1, 'Move right', index + 1 < len(keys))):
                    arrow = Gtk.Button(label='←' if delta < 0 else '→')
                    arrow.get_accessible().set_name(description + ': ' + label)
                    arrow.set_tooltip_text(description)
                    arrow.set_sensitive(available)
                    arrow.connect('clicked', lambda _, field=key, loc=group, step=delta: move(field, loc, step))
                    actions.pack_start(arrow, False, False, 0)
                card.pack_start(actions, False, False, 0)
                strip.pack_start(card, False, False, 0)
        rows.show_all()

    launcher_row = Gtk.Box(spacing=8)
    launcher_row.pack_start(Gtk.Label(label='App launcher', xalign=0), True, True, 0)
    launcher = Gtk.ComboBoxText()
    for name in ('rofi', 'walker'):
        launcher.append(name, name.capitalize() + ('' if shutil.which(name) else ' (unavailable)'))
    launcher.set_active_id(prefs['launcher'])
    launcher.connect('changed', lambda combo: save('launcher', combo.get_active_id()))
    launcher_row.pack_start(launcher, False, False, 0)
    system.pack_start(launcher_row, False, False, 0)
    launch_app = Gtk.Button(label='Open app launcher')
    launch_app.connect('clicked', lambda *_: subprocess.Popen(
        [sys.executable, str(root / 'scripts/desktop.py'), 'launcher', prefs['launcher']], start_new_session=True))
    system.pack_start(launch_app, False, False, 0)

    def perform(action, message):
        try:
            action()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            notice.set_text(str(error))
        else:
            notice.set_text(message)

    if is_hyprland():
        system.pack_start(Gtk.Label(label='Window mode on the current workspace', xalign=0), False, False, 0)
        modes = Gtk.Box(spacing=6)
        for label, floating in (('Tile windows', False), ('Float windows', True)):
            button = Gtk.Button(label=label)
            button.connect('clicked', lambda _, state=floating: perform(
                lambda: set_workspace_mode(state), 'Window mode applied.'))
            modes.pack_start(button, False, False, 0)
        system.pack_start(modes, False, False, 0)
        if shutil.which('hypridle'):
            idle = Gtk.Box(spacing=6)
            idle.pack_start(Gtk.Label(label='Hypridle', xalign=0), True, True, 0)
            for label, enabled in (('Start', True), ('Stop', False)):
                button = Gtk.Button(label=label)
                button.connect('clicked', lambda _, state=enabled: perform(
                    lambda: set_hypridle(root, state), 'Hypridle start requested.' if state else 'Hypridle stopped.'))
                idle.pack_start(button, False, False, 0)
            system.pack_start(idle, False, False, 0)

    fastfetch = Gtk.Button(label='Run Fastfetch')
    terminal = shutil.which('kitty') or shutil.which('x-terminal-emulator')
    binary = shutil.which('fastfetch')
    fastfetch.set_sensitive(bool(terminal and binary))
    fastfetch.connect('clicked', lambda *_: perform(
        lambda: subprocess.Popen([terminal, '-e', 'sh', '-c', '"$1"; printf "\nPress Enter to close"; read -r answer',
                                  'poedeck-fastfetch', binary], start_new_session=True), 'Opened Fastfetch.'))
    system.pack_start(fastfetch, False, False, 0)

    desktop.pack_start(Gtk.Label(label='PoeDeck uses one wallpaper accent for active controls and highlights.',
                                 xalign=0, wrap=True), False, False, 0)
    desktop_actions(root, desktop, window, save_changes, notice, embedded)

    def set_linked(value):
        nonlocal linked
        linked = value

    if rail_settings:
        rail_settings(rail_page)
    from theme_editor import build_editor
    sync_manager = build_editor(root, theme_page, prefs, publish, wallpaper, linked, set_linked, base)
    tabs.connect('switch-page', lambda _, page, index: sync_manager(False) if index == len(pages) - 1 else None)
    render_rows()
    body.pack_start(notice, False, False, 0)
    if embedded:
        publish()
        return save_changes
    buttons = Gtk.ButtonBox(layout_style=Gtk.ButtonBoxStyle.END, spacing=8)
    close = Gtk.Button(label='Close')
    close.connect('clicked', lambda *_: window.destroy())
    buttons.add(close)
    save_button = Gtk.Button(label='Save')
    def save_and_close(_button):
        if save_changes():
            window.destroy()

    save_button.connect('clicked', save_and_close)
    buttons.add(save_button)
    body.pack_start(buttons, False, False, 0)
    publish()
    return save_changes


def show_panel(root, panel):
    if panel == 'bar-settings':
        subprocess.Popen([sys.executable, str(root / 'scripts/display-settings.py'), '--section', 'bar'],
                         start_new_session=True)
        return
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    from gi.repository import Gtk, Gdk, Gio, GLib
    from native_desktop import GtkLayerShell, desktop_css

    window = Gtk.Window(title='PoeDeck')
    provider = Gtk.CssProvider()
    provider.load_from_data(desktop_css(root))
    Gtk.StyleContext.add_provider_for_screen(window.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    is_wallpaper = panel == 'wallpapers'
    modal_panel = is_wallpaper or panel in ('sidebar', 'maintenance', 'power')
    centered = is_wallpaper

    def dismiss_outside(*_):
        window.destroy()
        return True

    layer_shell = GtkLayerShell is not None and GtkLayerShell.is_supported()
    window.set_resizable(modal_panel and layer_shell)
    window.connect('destroy', lambda *_: Gtk.main_quit())
    window.connect('key-press-event', lambda _, event: window.destroy() or True
                   if event.keyval == Gdk.KEY_Escape else False)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    if layer_shell:
        GtkLayerShell.init_for_window(window)
        namespace = ('poedeck-wallpaper-picker' if is_wallpaper else
                     'poedeck-quicklauncher-panel')
        GtkLayerShell.set_namespace(window, namespace)
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)
    if modal_panel and layer_shell:
        display = window.get_display()
        pointer = display.get_default_seat().get_pointer()
        _, x, y = pointer.get_position()
        monitor = display.get_monitor_at_point(x, y) or display.get_primary_monitor() or display.get_monitor(0)
        if monitor:
            GtkLayerShell.set_monitor(window, monitor)
        GtkLayerShell.set_exclusive_zone(window, -1)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.RIGHT, GtkLayerShell.Edge.BOTTOM, GtkLayerShell.Edge.LEFT):
            GtkLayerShell.set_anchor(window, edge, True)
        window.get_style_context().add_class('poedeck-wallpaper-overlay' if is_wallpaper else 'poedeck-bar-settings-surface')
        if not is_wallpaper:
            window.set_app_paintable(True)
            if visual := window.get_screen().get_rgba_visual():
                window.set_visual(visual)
        overlay = Gtk.Overlay()
        backdrop = Gtk.EventBox()
        backdrop.connect('button-press-event', dismiss_outside)
        overlay.add(backdrop)
        card = Gtk.EventBox(halign=Gtk.Align.CENTER if centered else Gtk.Align.END,
                            valign=Gtk.Align.CENTER if centered else Gtk.Align.START)
        if not centered:
            card.set_margin_end(8)
            card.set_margin_top(48)
        card.get_style_context().add_class('poedeck-quicklauncher-panel')
        bounds = monitor.get_geometry() if monitor else None
        width, height = (1000, 630) if is_wallpaper else (760, 580)
        if centered:
            card.set_size_request(min(width, bounds.width - 32) if bounds else width,
                                  min(height, bounds.height - 32) if bounds else height)
        else:
            card.set_size_request(290, -1)
        body.set_border_width(18)
        card.add(body)
        overlay.add_overlay(card)
        window.add(overlay)
    else:
        window.get_style_context().add_class('poedeck-quicklauncher-panel')
        window.set_border_width(18)
        window.set_default_size(960 if is_wallpaper else 290, 620 if is_wallpaper else -1)
        if layer_shell:
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(window, edge, True)
                GtkLayerShell.set_margin(window, edge, 8)
        elif modal_panel:
            window.set_position(Gtk.WindowPosition.CENTER)
            window.connect('focus-out-event', dismiss_outside)
        window.add(body)

    def launch(command):
        try:
            subprocess.Popen(command, start_new_session=True)
        except OSError as exc:
            error = Gtk.MessageDialog(transient_for=window, modal=True, text=str(exc),
                                      buttons=Gtk.ButtonsType.CLOSE)
            error.run()
            error.destroy()
            return
        window.destroy()

    def confirmed(title, description, command, accept='Continue'):
        prompt = Gtk.MessageDialog(transient_for=window, modal=True, text=title,
                                   secondary_text=description)
        prompt.add_buttons('Cancel', Gtk.ResponseType.CANCEL, accept, Gtk.ResponseType.OK)
        response = prompt.run()
        prompt.destroy()
        if response == Gtk.ResponseType.OK:
            launch(command)
            return True
        return False

    def add(name, icon, callback):
        button = Gtk.Button(label=name, always_show_image=True)
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        button.connect('clicked', lambda *_: callback())
        body.pack_start(button, False, False, 0)

    def hyprmod(close_after=False):
        executable, command = hyprmod_plan()
        if executable:
            launch([executable])
            return
        terminal = shutil.which('kitty') or shutil.which('x-terminal-emulator')
        if terminal:
            description = ('Run the upstream HyprMod installer in a terminal.'
                           if command[-1] == 'hyprmod-install' else shlex.join(command))
            if confirmed('Install HyprMod?', description, [terminal, '-e', *command], 'Install'):
                return
        else:
            prompt = Gtk.MessageDialog(transient_for=window, modal=True, text='Install HyprMod',
                                       secondary_text='Open the upstream instructions for your distribution?',
                                       buttons=Gtk.ButtonsType.OK_CANCEL)
            if prompt.run() == Gtk.ResponseType.OK:
                Gio.AppInfo.launch_default_for_uri('https://github.com/BlueManCZ/hyprmod#-installation')
            prompt.destroy()
        if close_after:
            window.destroy()

    if panel in ('sidebar', 'maintenance', 'power'):
        title = Gtk.Label(label='PoeDeck' if panel != 'power' else 'Power', xalign=0)
        title.get_style_context().add_class('summary')
        body.pack_start(title, False, False, 0)
    if panel == 'wallpapers':
        wallpaper_carousel(root, window, body)
    elif panel == 'hyprmod':
        GLib.idle_add(hyprmod, True)
    elif panel == 'maintenance':
        add('Reload PoeDeck', 'view-refresh-symbolic',
            lambda: launch([sys.executable, str(root / 'scripts/dashboard_native.py'), '--root', str(root), '--control', 'reload']))
        add('Update PoeDeck', 'software-update-available-symbolic',
            lambda: launch([sys.executable, str(root / 'scripts/dashboard-control.py'), '--root', str(root), 'update']))
    elif panel == 'power':
        for title, icon, command in (
            ('Lock', 'system-lock-screen-symbolic', [sys.executable, __file__, 'lock']),
            ('Suspend', 'media-playback-pause-symbolic', ['systemctl', 'suspend']),
            ('Log out', 'system-log-out-symbolic', ['loginctl', 'terminate-session', 'self']),
            ('Restart', 'system-reboot-symbolic', ['systemctl', 'reboot']),
            ('Shut down', 'system-shutdown-symbolic', ['systemctl', 'poweroff']),
        ):
            add(title, icon, lambda title=title, command=command: confirmed(title + '?', '', command))
    else:
        add('PoeDeck Control Hub', 'preferences-system-symbolic',
            lambda: launch([sys.executable, str(root / 'scripts/display-settings.py'), '--current-workspace']))
        if is_hyprland():
            add('HyprMod', 'preferences-desktop-display-symbolic', hyprmod)
        add('Wallpapers', 'preferences-desktop-wallpaper-symbolic',
            lambda: launch([sys.executable, __file__, 'wallpapers']))
        if shutil.which('grim') and shutil.which('slurp'):
            add('Capture screen region', 'camera-photo-symbolic',
                lambda: launch([sys.executable, __file__, 'screenshot']))
    handle = getattr(body, 'drag_handle', None)
    excluded = getattr(body, 'drag_excluded', None)

    def in_drag_header(host, x, y):
        heading = handle.translate_coordinates(host, 0, 0) if handle.get_mapped() else None
        if not heading or not (0 <= x < host.get_allocated_width()
                               and 0 <= y < heading[1] + handle.get_allocated_height()):
            return False
        if excluded is not None and excluded.get_mapped():
            point = host.translate_coordinates(excluded, x, y)
            if point and 0 <= point[0] < excluded.get_allocated_width() and 0 <= point[1] < excluded.get_allocated_height():
                return False
        return True

    if handle is not None and modal_panel and layer_shell:
        origin = None
        drag = Gtk.GestureDrag.new(overlay)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        threshold = handle.get_settings().get_property('gtk-dnd-drag-threshold')

        def begin_drag(gesture, x, y):
            nonlocal origin
            point = overlay.translate_coordinates(card, round(x), round(y))
            if point and in_drag_header(card, *point):
                origin = card.translate_coordinates(overlay, 0, 0)
            else:
                origin = None
                gesture.set_state(Gtk.EventSequenceState.DENIED)

        def drag_panel(gesture, dx, dy):
            if origin is None or max(abs(dx), abs(dy)) < threshold:
                return
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            x = max(0, min(overlay.get_allocated_width() - card.get_allocated_width(), origin[0] + round(dx)))
            y = max(0, min(overlay.get_allocated_height() - card.get_allocated_height(), origin[1] + round(dy)))
            card.set_halign(Gtk.Align.START)
            card.set_valign(Gtk.Align.START)
            card.set_margin_end(0)
            card.set_margin_start(x)
            card.set_margin_top(y)

        drag.connect('drag-begin', begin_drag)
        drag.connect('drag-update', drag_panel)
    elif handle is not None and not layer_shell:
        window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)

        def move_window(widget, event):
            if event.button == 1 and in_drag_header(widget, round(event.x), round(event.y)):
                widget.begin_move_drag(event.button, round(event.x_root), round(event.y_root), event.time)
                return True
            return False

        window.connect('button-press-event', move_window)

    if not window.in_destruction() and window.get_child() is not None:
        window.show_all()
        Gtk.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('dashboard-status', 'update-status', 'package-status', 'notifications',
                                           'volume', 'sidebar', 'maintenance', 'power', 'wallpapers', 'hyprmod-install',
                                           'profile-status', 'profile-set', 'bar-state', 'bar-show', 'bar-hide', 'hyprmod', 'notification-status', 'screenshot', 'lock', 'bar-button', 'bar-settings', 'bar-blur'))
    parser.add_argument('value', nargs='?')
    parser.add_argument('visibility', nargs='?', choices=('show', 'hide'))
    args = parser.parse_args()
    if args.action == 'profile-set' and args.value not in PROFILE_TITLES:
        parser.error('profile-set requires a valid profile')
    if args.action == 'bar-button' and (args.value not in BAR_BUTTONS or not args.visibility):
        parser.error('bar-button requires a known button and show or hide')
    root = Path(__file__).resolve().parents[1]
    if args.action == 'dashboard-status':
        enabled = not (root / 'disabled').exists()
        print(json.dumps({'text': '\u00a0', 'class': 'on' if enabled else 'off',
                          'tooltip': 'Disable PoeDeck' if enabled else 'Enable PoeDeck',
                          'barPreferences': {k: v for k, v in effective_bar_preferences(root).items()
                                             if k not in ('wallpaperThemes', 'savedThemes', 'theme')}}))
    elif args.action == 'bar-blur':
        if is_hyprland():
            try:
                set_bar_blur(args.value == 'on')
                set_frame_blur_strength(root, effective_bar_preferences(root)['blurSize'])
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                print(f'Could not apply PoeDeck bar blur: {error}', file=sys.stderr)
                return 1
    elif args.action == 'bar-button':
        set_bar_button(root, args.value, args.visibility == 'show')
    elif args.action == 'update-status':
        cache = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
        status = read_settings(cache / 'poedeck/update-status.json')
        running = status.get('state') == 'running'
        percent = round(status.get('progress', 0) * 100) if running else 0
        print(json.dumps({'text': f"{status.get('stage', 'Updating')} {percent}%" if running else '\u00a0',
                          'tooltip': (status.get('detail') or 'Updating PoeDeck') if running else 'Reload or update PoeDeck',
                          'class': 'running' if running else ''}))
    elif args.action == 'package-status':
        try:
            count = subprocess.check_output([str(root / 'scripts/arch-status.sh'), 'updates'],
                                            text=True, timeout=90).strip()
        except (OSError, subprocess.SubprocessError):
            count = ''
        print(json.dumps({'text': count if count.isdecimal() else '\u00a0',
                          'class': update_count_state(int(count) if count.isdecimal() else -1),
                          'tooltip': 'Review system upgrade · right-click for packages'}))
    elif args.action in ('sidebar', 'maintenance', 'power', 'wallpapers', 'bar-settings'):
        show_panel(root, args.action)
    elif args.action == 'hyprmod':
        if is_hyprland():
            executable, _ = hyprmod_plan()
            if executable:
                subprocess.Popen([executable], start_new_session=True)
            else:
                show_panel(root, 'hyprmod')
    elif args.action == 'hyprmod-install':
        return install_hyprmod()
    elif args.action in ('bar-state', 'bar-show', 'bar-hide'):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(.5)
                connection.connect(str(root / 'state/native.sock'))
                command = 'quicklauncher-state' if args.action == 'bar-state' else args.action
                connection.sendall((command + '\n').encode())
                with connection.makefile('rb') as stream:
                    sys.stdout.buffer.write(stream.readline())
        except OSError:
            print('{}')
    elif args.action in ('profile-status', 'profile-set'):
        try:
            if args.action == 'profile-set':
                subprocess.run(['powerprofilesctl', 'set', args.value], timeout=3, check=True)
            else:
                print(json.dumps(power_profiles()))
        except (OSError, subprocess.SubprocessError):
            if args.action == 'profile-set':
                return 1
            print('{}')
    elif args.action == 'notifications':
        notifications()
    elif args.action == 'notification-status':
        try:
            match = re.fullmatch(r'\(uint32 (\d+), (true|false)\)', desktop_call('NotificationStatus'))
        except (OSError, subprocess.SubprocessError):
            match = None
        count = int(match[1]) if match else 0
        dnd = bool(match and match[2] == 'true')
        print(json.dumps({'count': count, 'dnd': dnd, 'text': str(count) if count else '\u00a0',
                          'class': 'dnd' if dnd else '', 'tooltip': 'Do not disturb' if dnd else 'Notifications'}))
    elif args.action == 'screenshot':
        screenshot()
    elif args.action == 'lock':
        lock_session(root)
    elif shutil.which('pavucontrol'):
        subprocess.Popen(['pavucontrol'], start_new_session=True)
    elif shutil.which('wpctl'):
        subprocess.run(['wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', 'toggle'], check=False)


if __name__ == '__main__':
    raise SystemExit(main())
