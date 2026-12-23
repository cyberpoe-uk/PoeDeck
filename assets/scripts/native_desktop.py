#!/usr/bin/python3
"""PoeDeck notification centre and wallpaper service for standalone sessions."""
import colorsys
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from collections import Counter
from dataclasses import dataclass
from itertools import count

from surface_theme import desktop_css

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango
try:
    gi.require_version('GtkLayerShell', '0.1')
    from gi.repository import GtkLayerShell
except (ImportError, ValueError):
    GtkLayerShell = None

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = 'org.poedeck.Desktop'
NOTIFICATIONS = 'org.freedesktop.Notifications'
NOTIFICATION_PATH = '/org/freedesktop/Notifications'
DESKTOP_PATH = '/org/poedeck/Desktop'
PRIMARY_OWNER = 1
DO_NOT_QUEUE = 4
PALETTE_MODES = {'two-color': 'Two colours', 'single-color': 'One colour', 'keep': 'Keep current colours'}
API = f"""<node>
  <interface name="{DESKTOP}">
    <method name="ToggleNotifications"><arg type="b" direction="out"/></method>
    <method name="NotificationStatus"><arg type="u" direction="out"/><arg type="b" direction="out"/></method>
    <method name="SetWallpaper"><arg type="s" direction="in"/></method>
    <method name="SetPaletteMode"><arg type="s" direction="in"/></method>
    <signal name="NotificationStatusChanged"><arg type="u"/><arg type="b"/></signal>
  </interface>
  <interface name="{NOTIFICATIONS}">
    <method name="Notify">
      <arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
      <arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
      <arg type="a{{sv}}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/>
    </method>
    <method name="CloseNotification"><arg type="u" direction="in"/></method>
    <method name="GetCapabilities"><arg type="as" direction="out"/></method>
    <method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/>
      <arg type="s" direction="out"/><arg type="s" direction="out"/></method>
    <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
    <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
  </interface>
</node>"""


def read_state(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def colors_for_image(pixbuf, single_color=False):
    """Find prominent wallpaper hues and derive a readable PoeDeck palette."""
    rgb = pixbuf.get_pixels()
    width, height = pixbuf.get_width(), pixbuf.get_height()
    stride, channels = pixbuf.get_rowstride(), pixbuf.get_n_channels()
    buckets = Counter()
    for y in range(height):
        for x in range(width):
            start = y * stride + x * channels
            if channels == 4 and rgb[start + 3] < 128:
                continue
            hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in rgb[start:start + 3]))
            if saturation >= .20 and value >= .22:
                buckets[int(hue * 24) % 24] += saturation * value
    first = buckets.most_common(1)[0][0] if buckets else 17
    second = next((key for key, _ in buckets.most_common() if 4 <= (key - first) % 24 <= 20),
                  (first + 5) % 24)
    if single_color:
        second = first

    def color(key, saturation, value):
        return '#' + ''.join(f'{round(channel * 255):02x}'
                             for channel in colorsys.hsv_to_rgb((key + .5) / 24, saturation, value))

    # Sample the bar's three zones from the already downscaled wallpaper.
    strip = {}
    for group, center in [('left', .1), ('center', .5), ('right', .9)]:
        offsets = [y * stride + x * channels for y in range(max(1, round(height * .03)))
                   for x in range(width) if abs((x + .5) / width - center) <= .12]
        if offsets:
            strip['bar_' + group] = '#' + ''.join(
                f'{sum(rgb[i + c] for i in offsets) // len(offsets):02x}' for c in range(3))

    return {**strip, 'accent': color(first, .30, .99), 'background': color(first, .24, .08),
            'card': color(first, .21, .14), 'foreground': '#f4effa', 'muted': '#a29aaf',
            'secondary': color(second, .22, .91), 'border': color(first, .23, .34),
            'button_primary': color(first, .38, .78), 'button_secondary': color(second, .30, .85),
            'button_tertiary': color(second, .46, .87),
            'wallpaper_gradient_start': color(first, .56, .75),
            'wallpaper_gradient_end': color(second, .59, .67)}


@dataclass
class Notice:
    app: str
    icon: str
    summary: str
    body: str
    actions: list
    transient: bool
    sender: str
    timer: int = 0
    active: bool = True


class Desktop:
    def __init__(self, root, bus):
        self.root, self.bus = root, bus
        self.state_file = root / 'state/native-desktop.json'
        self.state = read_state(self.state_file)
        self.dnd = self.state.get('dnd') is True
        self.notices = {}
        self.serial = count(1)
        self.applet_children = []
        self.notification_daemon = None
        self.notification_css = None
        self.wallpaper_daemon = None
        self.wallpaper_generation = 0
        self.wallpaper_polling = False
        self.observed_wallpaper = None
        self.wallpaper_signature = None
        self.banner = None
        self.banner_id = None
        self.wallpaper = None
        self.panel = None
        self.provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.notification_api = False
        self.api = Gio.DBusNodeInfo.new_for_xml(API)

    def claim(self, name):
        # Never replace or wait in line behind a different notification server.
        reply = self.bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                   'org.freedesktop.DBus', 'RequestName',
                                   GLib.Variant('(su)', (name, DO_NOT_QUEUE)), None,
                                   Gio.DBusCallFlags.NONE, 2000, None)
        return reply.unpack()[0] == PRIMARY_OWNER

    def start(self):
        if not self.claim(DESKTOP):
            return
        self.bus.register_object(DESKTOP_PATH, self.api.lookup_interface(DESKTOP), self.handle)
        self.start_notifications()
        self.bus.signal_subscribe('org.freedesktop.DBus', 'org.freedesktop.DBus', 'NameOwnerChanged',
                                  '/org/freedesktop/DBus', NOTIFICATIONS, Gio.DBusSignalFlags.NONE,
                                  self.notification_owner_changed)

        def restore():
            self.start_applets()
            try:
                if self.state.get('wallpaper'):
                    self.set_wallpaper(self.state['wallpaper'], restore=True)
            except (GLib.Error, OSError, ValueError, subprocess.SubprocessError) as error:
                print(f'Could not restore PoeDeck wallpaper: {error}', flush=True)
            return False
        GLib.idle_add(restore)
        GLib.timeout_add_seconds(3, self.poll_wallpaper)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.stop)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self.stop)
        Gtk.main()
        self.stop_wallpaper()
        for process in [self.notification_daemon, self.wallpaper_daemon, *self.applet_children]:
            if process is not None and process.poll() is None:
                process.terminate()

    def has_notification_owner(self):
        return self.bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                  'org.freedesktop.DBus', 'NameHasOwner',
                                  GLib.Variant('(s)', (NOTIFICATIONS,)), None,
                                  Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]

    def start_notifications(self):
        if self.has_notification_owner():
            return
        from quicklauncher import is_hyprland
        if is_hyprland() and (executable := shutil.which('swaync')):
            try:
                templates = self.root / 'templates'
                style = self.state_file.with_name('swaync.css')
                style.parent.mkdir(parents=True, exist_ok=True)
                self.update_notification_css(style)
                self.notification_daemon = subprocess.Popen(
                    [executable, '--config', str(templates / 'swaync.json'),
                     '--style', str(style)], stdin=subprocess.DEVNULL)
                GLib.timeout_add_seconds(2, self.check_notification_daemon)
                GLib.timeout_add_seconds(2, self.refresh_notification_css, style)
                return
            except (OSError, GLib.Error):
                pass
        self.claim_notifications()

    def update_notification_css(self, path):
        css = desktop_css(self.root, 'swaync.css')
        if css == self.notification_css:
            return False
        GLib.file_set_contents(str(path), css)
        self.notification_css = css
        return True

    def refresh_notification_css(self, path):
        if self.notification_daemon.poll() is not None:
            return False
        try:
            client = shutil.which('swaync-client')
            if client and self.update_notification_css(path):
                subprocess.run([client, '--reload-css'], capture_output=True, timeout=.5, check=False)
        except (OSError, GLib.Error, subprocess.SubprocessError):
            pass
        return True

    def check_notification_daemon(self):
        if not self.has_notification_owner() and self.notification_daemon.poll() is None:
            self.notification_daemon.terminate()
        if not self.has_notification_owner():
            self.claim_notifications()
        return False

    def claim_notifications(self):
        if self.notification_api:
            return
        registration = self.bus.register_object(NOTIFICATION_PATH, self.api.lookup_interface(NOTIFICATIONS), self.handle)
        self.notification_api = self.claim(NOTIFICATIONS)
        if not self.notification_api:
            self.bus.unregister_object(registration)

    def notification_owner_changed(self, _conn, _sender, _path, _interface, _signal, parameters):
        _, _, owner = parameters.unpack()
        if not owner:
            self.claim_notifications()

    def start_applets(self):
        desktop = os.environ.get('XDG_CURRENT_DESKTOP', '').lower().split(':')
        if not (set(desktop) & {'hyprland', 'sway'} or os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')):
            return
        try:
            system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error:
            return
        for command, service, arguments in (
                ('nm-applet', 'org.freedesktop.NetworkManager', ['--indicator']),
                ('blueman-applet', 'org.bluez', [])):
            executable = shutil.which(command)
            if not executable or self.applet_running(command):
                continue
            try:
                owner = system_bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                             'org.freedesktop.DBus', 'NameHasOwner',
                                             GLib.Variant('(s)', (service,)), None,
                                             Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
                if owner:
                    self.applet_children.append(subprocess.Popen([executable, *arguments],
                                                                 stdin=subprocess.DEVNULL))
            except (GLib.Error, OSError):
                continue

    @staticmethod
    def applet_running(command):
        for process in Path('/proc').glob('[0-9]*'):
            try:
                if process.stat().st_uid == os.getuid():
                    arguments = (process / 'cmdline').read_bytes().split(b'\0', 2)[:2]
                    if any(Path(os.fsdecode(arg)).name == command for arg in arguments if arg):
                        return True
            except OSError:
                continue
        return False

    def save(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        GLib.file_set_contents(str(self.state_file), json.dumps(self.state).encode())

    def set_wallpaper(self, filename, *, restore=False):
        path = Path(filename).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError('Choose a wallpaper image.')
        palette = self.wallpaper_palette(path, self.state.get('palette_mode')) if not restore else None
        process = self.render_wallpaper(path)
        try:
            if not restore:
                self.write_palette(palette)
                self.state['wallpaper'] = str(path)
                self.save()
        except (OSError, GLib.Error):
            if process:
                process.terminate()
                process.wait()
            raise
        self.stop_wallpaper()
        self.wallpaper = process
        self.wallpaper_generation += 1
        self.note_wallpaper(path)
        if not restore:
            self.wallpaper_signature = (path, path.stat().st_mtime_ns)

    @staticmethod
    def current_wallpaper(monitor=''):
        for command in ('awww', 'swww', 'hyprctl'):
            if not shutil.which(command):
                continue
            args = [command, 'hyprpaper', 'listactive'] if command == 'hyprctl' else [command, 'query']
            try:
                output = subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=1)
            except (OSError, subprocess.SubprocessError):
                continue
            paths = {}
            for line in output.splitlines():
                if command == 'hyprctl':
                    name, separator, path = line.partition(' = ')
                else:
                    name, _, _ = line.lstrip(': ').partition(':')
                    _, separator, path = line.partition('image: ')
                if separator and Path(path.strip()).is_file():
                    paths[name.strip()] = Path(path.strip())
            if paths:
                if isinstance(monitor, int) and 0 <= monitor < len(paths):
                    return list(paths.values())[monitor]
                return paths.get(monitor) or next(iter(paths.values()))
        return None

    def note_wallpaper(self, path):
        self.observed_wallpaper = path
        state = self.root / 'state/active-wallpaper.json'
        state.parent.mkdir(parents=True, exist_ok=True)
        GLib.file_set_contents(str(state), json.dumps({'path': str(path)}).encode())

    def poll_wallpaper(self):
        if self.wallpaper_polling:
            return True
        self.wallpaper_polling = True
        generation = self.wallpaper_generation
        signature = self.wallpaper_signature
        mode = self.state.get('palette_mode')
        monitor = read_state(self.root / 'settings.json').get('monitor')
        # A PoeDeck-managed swaybg surface already supplies the active image.
        own_wallpaper = self.observed_wallpaper if self.wallpaper and self.wallpaper.poll() is None else None

        def update(detected, palette):
            self.wallpaper_polling = False
            if detected and mode == 'keep' and generation == self.wallpaper_generation and detected != signature:
                self.note_wallpaper(detected[0])
                self.wallpaper_signature = detected
            if detected and palette and generation == self.wallpaper_generation:
                try:
                    self.write_palette(palette)
                except (OSError, GLib.Error) as error:
                    print(f'Could not follow wallpaper colours: {error}', flush=True)
                else:
                    self.wallpaper_signature = detected
                    self.note_wallpaper(detected[0])
            return False

        def observe():
            detected = palette = None
            try:
                path = own_wallpaper or self.current_wallpaper(monitor)
                if path:
                    detected = (path, path.stat().st_mtime_ns)
                    if detected != signature and mode != 'keep':
                        palette = self.wallpaper_palette(path, mode)
            except (OSError, GLib.Error, ValueError):
                pass
            GLib.idle_add(update, detected, palette)

        threading.Thread(target=observe, name='poedeck-wallpaper-colours', daemon=True).start()
        return True

    def wallpaper_palette(self, path, mode):
        image = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 80, 80, True)
        if mode == 'keep':
            return None
        palette = colors_for_image(image, single_color=mode == 'single-color')
        if executable := shutil.which('matugen'):
            palette.update(self.matugen_palette(executable, path))
        return palette

    def matugen_palette(self, executable, path):
        with tempfile.TemporaryDirectory(prefix='poedeck-colours-') as directory:
            folder = Path(directory)
            output = folder / 'colors.scss'
            config = folder / 'config.toml'
            config.write_text('[config]\n[templates.poedeck]\ninput_path = '
                              + json.dumps(str(self.root / 'templates/matugen.scss'))
                              + '\noutput_path = ' + json.dumps(str(output)) + '\n')
            try:
                command = [executable, '--config', str(config)]
                result = subprocess.run([*command, '--prefer', 'saturation', 'image', str(path)],
                                        capture_output=True, timeout=4)
                if result.returncode and b'unexpected argument' in result.stderr and b'--prefer' in result.stderr:
                    subprocess.run([*command, 'image', str(path)], capture_output=True, timeout=4, check=True)
                else:
                    result.check_returncode()
                return dict(re.findall(r'\$(\w+):\s*(#[0-9a-fA-F]{6})', output.read_text()))
            except (OSError, subprocess.SubprocessError):
                return {}

    def write_palette(self, palette):
        if palette:
            scss = ''.join(f'${key}: {value};\n' for key, value in palette.items())
            GLib.file_set_contents(str(self.root / 'colors.scss'), scss.encode())

    def set_palette_mode(self, mode):
        if mode not in PALETTE_MODES:
            raise ValueError('Unknown wallpaper colour mode.')
        filename = self.observed_wallpaper or self.state.get('wallpaper')
        if filename and Path(filename).is_file():
            self.write_palette(self.wallpaper_palette(filename, mode))
        self.state['palette_mode'] = mode
        self.wallpaper_generation += 1
        self.wallpaper_signature = None
        self.save()

    def render_wallpaper(self, path):
        # Reuse a running animated renderer. On a fresh install own only our swaybg process.
        for command in ('awww', 'swww'):
            executable = shutil.which(command)
            if executable and self.use_animated_wallpaper(executable, command, path):
                return None
        executable = shutil.which('swaybg')
        if not executable:
            raise ValueError('Install swaybg or start an awww/swww wallpaper daemon.')
        process = subprocess.Popen([executable, '-i', str(path), '-m', 'fill'],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        try:
            process.wait(timeout=.3)
        except subprocess.TimeoutExpired:
            return process
        raise ValueError('The wallpaper renderer exited. Check that this is a Wayland session.')

    def use_animated_wallpaper(self, executable, name, path):
        from quicklauncher import is_hyprland

        def ready():
            return subprocess.run([executable, 'query'], capture_output=True, timeout=1).returncode == 0

        try:
            if not ready():
                daemon = shutil.which(name + '-daemon') if is_hyprland() else None
                if not daemon:
                    return False
                if self.wallpaper_daemon is None or self.wallpaper_daemon.poll() is not None:
                    self.wallpaper_daemon = subprocess.Popen([daemon], stdin=subprocess.DEVNULL)
                for _ in range(5):
                    if ready():
                        break
                    try:
                        self.wallpaper_daemon.wait(timeout=.15)
                    except subprocess.TimeoutExpired:
                        continue
                    return False
                else:
                    return False
            subprocess.run([executable, 'img', str(path), '--transition-type', 'fade'],
                           capture_output=True, timeout=5, check=True)
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    def stop_wallpaper(self):
        if self.wallpaper is not None and self.wallpaper.poll() is None:
            self.wallpaper.terminate()
            try:
                self.wallpaper.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                self.wallpaper.kill()
                self.wallpaper.wait()

    def stop(self):
        Gtk.main_quit()
        return False

    def handle(self, _conn, sender, _path, interface, method, parameters, invocation):
        args = parameters.unpack()
        try:
            if interface == DESKTOP:
                if method == 'SetWallpaper':
                    self.set_wallpaper(args[0])
                    result = None
                elif method == 'SetPaletteMode':
                    self.set_palette_mode(args[0])
                    result = None
                elif method == 'ToggleNotifications':
                    if self.notification_api:
                        self.toggle()
                    result = GLib.Variant('(b)', (self.notification_api,))
                else:
                    result = GLib.Variant('(ub)', self.status())
            elif method == 'GetCapabilities':
                result = GLib.Variant('(as)', (['actions', 'body', 'persistence'],))
            elif method == 'GetServerInformation':
                result = GLib.Variant('(ssss)', ('PoeDeck', 'PoeDeck', '1.0', '1.2'))
            elif method == 'Notify':
                result = GLib.Variant('(u)', (self.add_notice(sender, *args),))
            else:
                item = self.notices.get(args[0])
                if item and item.sender == sender:
                    self.close_notice(args[0], 3)
                result = None
            invocation.return_value(result)
        except (GLib.Error, OSError, ValueError, subprocess.SubprocessError) as error:
            invocation.return_dbus_error('org.poedeck.Desktop.Error', str(error))

    def status(self):
        return (len(self.notices), self.dnd)

    def publish(self):
        self.bus.emit_signal(None, DESKTOP_PATH, DESKTOP, 'NotificationStatusChanged',
                             GLib.Variant('(ub)', self.status()))

    def add_notice(self, sender, app, replace, icon, summary, body, actions, hints, timeout):
        old = self.notices.get(replace)
        identifier = replace if old and old.active and old.sender == sender else next(self.serial)
        if identifier == replace and old.timer:
            GLib.source_remove(old.timer)
        item = Notice(app[:160], icon[:512], summary[:512], body[:8192],
                      list(zip(actions[::2], actions[1::2]))[:8], bool(hints.get('transient')), sender)
        self.notices[identifier] = item
        if timeout != 0:
            item.timer = GLib.timeout_add(min(timeout, 3600000) if timeout > 0 else 6500,
                                         self.expire, identifier)
        while len(self.notices) > 100:
            self.close_notice(next(iter(self.notices)), 4, refresh=False)
        if not self.dnd and not self.panel and hints.get('urgency', 1) > 0:
            self.show_banner(identifier)
        self.render_panel()
        self.publish()
        return identifier

    def expire(self, identifier):
        item = self.notices[identifier]
        item.timer = 0
        self.finish(identifier, 1)
        if self.banner_id == identifier:
            self.hide_banner()
        if item.transient:
            self.notices.pop(identifier, None)
        self.render_panel()
        self.publish()
        return False

    def finish(self, identifier, reason):
        item = self.notices[identifier]
        if item.timer:
            GLib.source_remove(item.timer)
            item.timer = 0
        if item.active:
            item.active = False
            self.bus.emit_signal(item.sender, NOTIFICATION_PATH, NOTIFICATIONS, 'NotificationClosed',
                                 GLib.Variant('(uu)', (identifier, reason)))

    def close_notice(self, identifier, reason=2, *, refresh=True):
        self.finish(identifier, reason)
        del self.notices[identifier]
        if self.banner_id == identifier:
            self.hide_banner()
        if refresh:
            self.render_panel()
            self.publish()

    def action(self, identifier, key):
        if self.notices[identifier].active:
            self.bus.emit_signal(self.notices[identifier].sender, NOTIFICATION_PATH, NOTIFICATIONS,
                                 'ActionInvoked', GLib.Variant('(us)', (identifier, key)))
            self.close_notice(identifier)

    def window(self, title, namespace, interactive):
        self.provider.load_from_data(desktop_css(self.root))
        window = Gtk.Window(title=title)
        window.set_default_size(380, -1)
        window.set_resizable(False)
        window.get_style_context().add_class('poedeck-notifications')
        if GtkLayerShell is not None and GtkLayerShell.is_supported():
            GtkLayerShell.init_for_window(window)
            GtkLayerShell.set_namespace(window, namespace)
            GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(window, edge, True)
                GtkLayerShell.set_margin(window, edge, 10)
            GtkLayerShell.set_exclusive_zone(window, 0)
            if interactive:
                GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)
        return window

    def card(self, identifier):
        item = self.notices[identifier]
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, border_width=10)
        card.get_style_context().add_class('notification-card')
        header = Gtk.Box(spacing=6)
        if item.icon and not item.icon.startswith('/') and ':' not in item.icon:
            header.pack_start(Gtk.Image.new_from_icon_name(item.icon, Gtk.IconSize.MENU), False, False, 0)
        name = Gtk.Label(label=item.app or 'Application', xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=28)
        header.pack_start(name, True, True, 0)
        dismiss = Gtk.Button.new_from_icon_name('window-close-symbolic', Gtk.IconSize.MENU)
        dismiss.get_accessible().set_name('Dismiss notification')
        dismiss.connect('clicked', lambda *_: self.close_notice(identifier))
        header.pack_end(dismiss, False, False, 0)
        card.pack_start(header, False, False, 0)
        for value, style in ((item.summary, 'summary'), (item.body, 'body')):
            if value:
                label = Gtk.Label(label=value, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, max_width_chars=40, selectable=True)
                label.get_style_context().add_class(style)
                card.pack_start(label, False, False, 0)
        if item.active:
            buttons = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE)
            for action, caption in item.actions:
                button = Gtk.Button(label=(caption or 'Open')[:160])
                button.connect('clicked', lambda _, key=action: self.action(identifier, key))
                buttons.add(button)
            card.pack_start(buttons, False, False, 0)
        return card

    def show_banner(self, identifier):
        self.hide_banner()
        self.banner = self.window('PoeDeck notification', 'poedeck-notification-banner', False)
        self.banner_id = identifier
        self.banner.add(self.card(identifier))
        self.banner.show_all()

    def hide_banner(self):
        if self.banner:
            self.banner.destroy()
            self.banner, self.banner_id = None, None

    def toggle(self):
        if self.panel:
            self.panel.destroy()
            return
        self.hide_banner()
        self.panel = self.window('PoeDeck notifications', 'poedeck-notifications', True)
        self.panel.connect('destroy', lambda *_: setattr(self, 'panel', None))
        self.panel.connect('key-press-event', lambda window, event: self.dismiss_on_escape(window, event))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=12)
        header = Gtk.Box(spacing=6)
        title = Gtk.Label(label='Notifications', xalign=0)
        title.get_style_context().add_class('summary')
        header.pack_start(title, True, True, 0)
        close = Gtk.Button.new_from_icon_name('window-close-symbolic', Gtk.IconSize.MENU)
        close.get_accessible().set_name('Close notifications')
        close.connect('clicked', lambda *_: self.panel.destroy())
        header.pack_end(close, False, False, 0)
        content.pack_start(header, False, False, 0)
        controls = Gtk.Box(spacing=8)
        dnd = Gtk.CheckButton(label='Do not disturb', active=self.dnd)
        dnd.connect('toggled', self.toggle_dnd)
        controls.pack_start(dnd, True, True, 0)
        clear = Gtk.Button(label='Clear all')
        clear.connect('clicked', lambda *_: self.clear())
        controls.pack_end(clear, False, False, 0)
        content.pack_start(controls, False, False, 0)
        area = Gtk.ScrolledWindow(min_content_height=210, max_content_height=470, propagate_natural_height=True)
        area.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        area.add(self.list)
        content.pack_start(area, True, True, 0)
        self.panel.add(content)
        self.panel.connect('focus-out-event', lambda window, _: window.destroy() or False)
        self.render_panel()
        self.panel.show_all()
        self.panel.present()

    @staticmethod
    def dismiss_on_escape(window, event):
        if event.keyval == Gdk.KEY_Escape:
            window.destroy()
            return True
        return False

    def toggle_dnd(self, button):
        self.dnd = button.get_active()
        self.state['dnd'] = self.dnd
        self.save()
        self.publish()

    def clear(self):
        for identifier in tuple(self.notices):
            self.close_notice(identifier, refresh=False)
        self.render_panel()
        self.publish()

    def render_panel(self):
        if not self.panel:
            return
        for child in self.list.get_children():
            child.destroy()
        for identifier in reversed(self.notices):
            self.list.pack_start(self.card(identifier), False, False, 0)
        if not self.notices:
            self.list.add(Gtk.Label(label='No notifications', xalign=0))
        self.list.show_all()


if __name__ == '__main__':
    Desktop(ROOT, Gio.bus_get_sync(Gio.BusType.SESSION, None)).start()
