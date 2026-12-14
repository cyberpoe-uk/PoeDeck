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
BAR_BUTTONS = ('workspaces', 'dashboard', 'poedeck-update', 'clock', 'notifications',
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
    'center': ['dashboard', 'poedeck-update', 'clock', 'notifications'],
    'right': ['system-updates', 'battery', 'profile', 'volume', 'tray', 'menu', 'session-power'],
}
BAR_LIMITS = {'height': (32, 90, HEIGHT), 'width': (40, 100, 100), 'opacity': (0, 100, 88),
              'rounding': (0, 32, 0), 'workspaceSize': (24, 80, 34)}


def bar_preferences(root):
    raw = read_settings(root / 'bar-preferences.json')
    prefs = {key: min(high, max(low, raw[key])) if type(raw.get(key)) is int else default
             for key, (low, high, default) in BAR_LIMITS.items()}
    prefs.update({key: raw[key] if type(raw.get(key)) is bool else default
                  for key, default in (('appIcons', True), ('edgeHighlight', True), ('autoHide', False))})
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
    return saved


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


def available(root):
    if read_settings(root / 'install.json').get('package_backend') == 'apt' and not is_hyprland():
        return False
    if not os.environ.get('WAYLAND_DISPLAY') or not (quickshell_path() or shutil.which('waybar')):
        return False
    preference = mode(root)
    if uses_native(root, preference):
        return True
    return preference == 'auto' and not ml4w_running(int(time.monotonic() // 5))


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
        'name': 'poedeck-quicklauncher', 'position': 'top', 'layer': 'top', 'height': HEIGHT,
        'modules-left': [workspaces],
        'modules-center': ['custom/dashboard', 'custom/deck-update', 'clock', 'custom/notifications'],
        'modules-right': ['custom/packages', 'battery', 'power-profiles-daemon', 'pulseaudio',
                          'tray', 'custom/sidebar', 'custom/power'],
        workspaces: {'format': '{name}'},
        'custom/dashboard': {'exec': action('dashboard-status'),
                             'on-click': control('toggle'), 'interval': 2, 'return-type': 'json'},
        'custom/deck-update': {'exec': action('update-status'), 'on-click': control('update'),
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


def start(root):
    if not available(root):
        return None
    shell = root / 'templates/quickshell/shell.qml'
    if (executable := quickshell_path()) and shell.is_file():
        icon_roots = (Path.home() / '.local/share/icons', Path.home() / '.icons', Path('/usr/share/icons'))
        icon_theme = 'kora' if any((path / 'kora/index.theme').is_file() for path in icon_roots) else 'Adwaita'
        environment = {**os.environ, 'POEDECK_ROOT': str(root), 'QS_ICON_THEME': icon_theme}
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
    return subprocess.Popen(['waybar', '-c', str(config), '-s', str(root / 'templates/quicklauncher.css')],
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
    from native_desktop import PALETTE_MODES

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
    close = Gtk.Button.new_from_icon_name('window-close-symbolic', Gtk.IconSize.BUTTON)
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
                    if path.suffix.casefold() not in ('.png', '.jpg', '.jpeg', '.webp'):
                        continue
                    try:
                        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 196, 124, True)
                    except GLib.Error:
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
    controls.pack_end(Gtk.Label(label='Wallpaper colours'), False, False, 0)
    palette = Gtk.ComboBoxText()
    for key, title in PALETTE_MODES.items():
        palette.append(key, title)
    palette.set_active_id(applied.get('palette_mode') or 'two-color')
    controls.pack_end(palette, False, False, 0)

    def change_palette(combo):
        requested = combo.get_active_id()
        if not requested or requested == applied.get('palette_mode'):
            return
        combo.set_sensitive(False)

        def finish(ok):
            if ok:
                applied['palette_mode'] = requested
                set_status('Wallpaper colour preference saved')
            else:
                with combo.handler_block(previous_handler):
                    combo.set_active_id(applied['palette_mode'])
                set_status('Could not change wallpaper colours.')
            combo.set_sensitive(True)
            return False

        def work():
            try:
                desktop_call('SetPaletteMode', requested)
            except (OSError, subprocess.SubprocessError):
                GLib.idle_add(finish, False)
            else:
                GLib.idle_add(finish, True)

        threading.Thread(target=work, daemon=True).start()

    applied.setdefault('palette_mode', 'two-color')
    previous_handler = palette.connect('changed', change_palette)
    gallery.pack_start(controls, False, False, 0)
    gallery.reorder_child(controls, 2)
    pictures = Path.home() / 'Pictures'
    default_folder = pictures / 'Wallpapers' if (pictures / 'Wallpapers').is_dir() else pictures
    open_folder(Path(settings.get('folder') or default_folder))


def bar_settings_panel(root, window, body, max_width=1200):
    from gi.repository import Gtk

    window.set_title('PoeDeck Bar Settings')
    body.get_style_context().add_class('poedeck-bar-editor')
    heading = Gtk.Label(label='PoeDeck Bar Settings', xalign=0)
    heading.get_style_context().add_class('summary')
    body.pack_start(heading, False, False, 0)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    scroll.set_propagate_natural_width(True)
    scroll.set_max_content_width(max_width)
    scroll.add(options)
    body.pack_start(scroll, True, True, 0)

    session = (root / 'bar-preview.lock').open('a')
    try:
        fcntl.flock(session, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        session.close()
        window.destroy()
        return
    preview = root / 'bar-preview.json'
    prefs = bar_preferences(root)

    def discard(*_):
        try:
            preview.unlink(missing_ok=True)
        finally:
            session.close()

    window.connect('destroy', discard)
    notice = Gtk.Label(xalign=0)

    def save_changes(*_):
        def commit(saved):
            saved.clear()
            saved.update(prefs)

        try:
            update_bar_preferences(root, commit)
        except OSError as error:
            notice.set_text(f'Could not save changes. {error.strerror or error}')
        else:
            notice.set_text('Bar settings saved.')

    def publish():
        try:
            write_bar_preferences(preview, prefs)
        except OSError as error:
            notice.set_text(f'Could not preview changes. {error.strerror or error}')
        else:
            notice.set_text('')

    def save(key, value):
        prefs[key] = value
        publish()

    for label, key, unit in (
            ('Height', 'height', 'px'), ('Width', 'width', '%'), ('Opacity', 'opacity', '%'),
            ('Corner rounding', 'rounding', 'px'), ('Workspace button size', 'workspaceSize', 'px')):
        low, high, _ = BAR_LIMITS[key]
        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label=label + ' (' + unit + ')', xalign=0), True, True, 0)
        spin = Gtk.SpinButton.new_with_range(low, high, 1)
        spin.set_value(prefs[key])
        spin.get_accessible().set_name(label)
        spin.connect('value-changed', lambda widget, field=key: save(field, widget.get_value_as_int()))
        row.pack_end(spin, False, False, 0)
        options.pack_start(row, False, False, 0)

    for label, key in (('Show app icons in workspace buttons', 'appIcons'),
                       ('Highlight all edges', 'edgeHighlight'), ('Auto-hide the bar', 'autoHide')):
        toggle = Gtk.CheckButton(label=label, active=prefs[key])
        toggle.connect('toggled', lambda widget, field=key: save(field, widget.get_active()))
        options.pack_start(toggle, False, False, 0)

    options.pack_start(Gtk.Separator(), False, False, 5)
    options.pack_start(Gtk.Label(label='Controls', xalign=0), False, False, 0)
    rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    options.pack_start(rows, False, False, 0)
    labels = {'dashboard': 'PoeDeck Dashboard', 'poedeck-update': 'PoeDeck update', 'menu': 'PoeDeck menu', 'tray': 'System tray',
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
                actions = Gtk.Box(spacing=2)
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

    render_rows()
    body.pack_start(notice, False, False, 0)
    buttons = Gtk.ButtonBox(layout_style=Gtk.ButtonBoxStyle.END, spacing=8)
    close = Gtk.Button(label='Close')
    close.connect('clicked', lambda *_: window.destroy())
    buttons.add(close)
    save_button = Gtk.Button(label='Save')
    save_button.connect('clicked', save_changes)
    buttons.add(save_button)
    body.pack_start(buttons, False, False, 0)
    publish()


def show_panel(root, panel):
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
    modal_panel = is_wallpaper or panel == 'bar-settings'
    layer_shell = GtkLayerShell is not None and GtkLayerShell.is_supported()
    window.set_resizable(modal_panel and layer_shell)
    window.connect('destroy', lambda *_: Gtk.main_quit())
    window.connect('key-press-event', lambda _, event: window.destroy() or True
                   if event.keyval == Gdk.KEY_Escape else False)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    if layer_shell:
        GtkLayerShell.init_for_window(window)
        namespace = ('poedeck-wallpaper-picker' if is_wallpaper else
                     'poedeck-bar-settings' if modal_panel else 'poedeck-quicklauncher-panel')
        GtkLayerShell.set_namespace(window, namespace)
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)
    editor_width = 1200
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
        backdrop.connect('button-press-event', lambda *_: window.destroy() or True)
        overlay.add(backdrop)
        card = Gtk.EventBox(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        card.get_style_context().add_class('poedeck-quicklauncher-panel')
        bounds = monitor.get_geometry() if monitor else None
        width, height = (1000, 630) if is_wallpaper else (760, 580)
        if bounds:
            editor_width = max(280, bounds.width - 68)
        card.set_size_request(min(width, bounds.width - 32) if bounds else width,
                              min(height, bounds.height - 32) if bounds else height)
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
            window.connect('focus-out-event', lambda *_: window.destroy() or False)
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

    if panel == 'bar-settings':
        bar_settings_panel(root, window, body, editor_width)
    elif panel == 'wallpapers':
        wallpaper_carousel(root, window, body)
    elif panel == 'hyprmod':
        GLib.idle_add(hyprmod, True)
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
        add('PoeDeck settings', 'preferences-system-symbolic',
            lambda: launch([sys.executable, str(root / 'scripts/display-settings.py'), '--current-workspace']))
        if is_hyprland():
            add('HyprMod', 'preferences-desktop-display-symbolic', hyprmod)
        add('Wallpapers', 'preferences-desktop-wallpaper-symbolic',
            lambda: launch([sys.executable, __file__, 'wallpapers']))
        if shutil.which('grim') and shutil.which('slurp'):
            add('Capture screen region', 'camera-photo-symbolic',
                lambda: launch([sys.executable, __file__, 'screenshot']))
    if not window.in_destruction() and window.get_child() is not None:
        window.show_all()
        Gtk.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('dashboard-status', 'update-status', 'package-status', 'notifications',
                                           'volume', 'sidebar', 'power', 'wallpapers', 'hyprmod-install',
                                           'profile-status', 'profile-set', 'bar-state', 'hyprmod', 'notification-status', 'screenshot', 'lock', 'bar-button', 'bar-settings'))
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
                          'barPreferences': effective_bar_preferences(root)}))
    elif args.action == 'bar-button':
        set_bar_button(root, args.value, args.visibility == 'show')
    elif args.action == 'update-status':
        cache = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
        status = read_settings(cache / 'poedeck/update-status.json')
        running = status.get('state') == 'running'
        percent = round(status.get('progress', 0) * 100) if running else 0
        print(json.dumps({'text': f"{status.get('stage', 'Updating')} {percent}%" if running else '\u00a0',
                          'tooltip': status.get('detail') or 'Update PoeDeck',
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
    elif args.action in ('sidebar', 'power', 'wallpapers', 'bar-settings'):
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
    elif args.action == 'bar-state':
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(.5)
                connection.connect(str(root / 'state/native.sock'))
                connection.sendall(b'quicklauncher-state\n')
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
