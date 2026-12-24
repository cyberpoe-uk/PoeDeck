#!/usr/bin/python3
"""PoeDeck's editable GTK/Wayland desktop surface."""
import argparse
import calendar
import configparser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import ctypes
import datetime
import fcntl
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

import cairo
import gi
import quicklauncher
import theme_manager
from surface_theme import rounded_path, blend_colors, rgb_channels, stops_css, gradient_css, surface_stops, sample_stops, apply_gradient, button_styles, button_css
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gtk, Gdk, Gio, GLib, GdkPixbuf, Pango, PangoCairo
try:
    gi.require_version('GtkLayerShell', '0.1')
    from gi.repository import GtkLayerShell
except (ImportError, ValueError):
    GtkLayerShell = None

try:
    gi.require_version('GLibUnix', '2.0')
    from gi.repository import GLibUnix
except (ImportError, ValueError):
    GLibUnix = None


def shutdown_signal_registrar():
    """Prefer the new namespace, with a fallback for older GLib typelibs."""
    register = getattr(GLibUnix, 'signal_add', None)
    if not callable(register):
        register = getattr(GLib, 'unix_signal_add', None)
    return register if callable(register) else None


def add_shutdown_signal(signum, callback):
    register = shutdown_signal_registrar()
    if register is None:
        raise RuntimeError('GLib does not provide a POSIX signal registrar.')
    return register(GLib.PRIORITY_DEFAULT, signum, callback)


from dashboard_model import (CARDS, REFRESH, SOURCES, SOURCE_TITLES,
    DEFAULT_APPEARANCE, RAIL_INDICATORS, DASHBOARD_BLUR, CARD_RADIUS_LIMIT, APP_RAIL_MODES, APP_RAIL_MIN_WIDTH, APP_RAIL_MAX_WIDTH, APP_RAIL_BOTTOM_WIDTH, APP_RAIL_BOTTOM_HEIGHT, APP_RAIL_COMPACT_HEIGHT, APP_RAIL_MIN_BOTTOM_ICON_SIZE, APP_RAIL_POSITION_SIZES, HEALTH_CHECKS, CLOCK_OPTIONS, CLOCK_TIME_FORMATS, CLOCK_DATE_FORMATS,
    DECK_TEMPLATES, deck_names, switch_deck, change_deck, first_install_settings, FAVORITE_SORTS, favorite_order,
    Settings, Transaction, History, LayoutGuard, atomic_json, read_json,
    default_layout, valid_move, resolve_layout, insert_card, fit_layout_height, fill_layout,
    card_pixel_bounds, enforce_card_spacing, reclaim_card_space, spaced, central_drop_target, measure_gaps, transform, validate)
from dashboard_fonts import BUNDLED_FONTS, DEFAULT_FONT, expose_bundled_font
from dashboard_install import installation_details, mapping as install_mapping
from dashboard_collect import select_audio_device, Engine, health_issues, health_sources, search_weather_locations
from processes import terminate_process
from service_health import service_details
from weather_visual import condition as weather_condition, icon_svg as weather_icon_svg
from spotify_library import REDIRECT_URI, authorization as spotify_authorization, spotify_track_uri
from snapshots import status as snapshot_status, perform as snapshot_perform
from snapshots_admin import LEVELS as SNAPSHOT_LEVELS
from sddm_wallpaper import (MAX_IMAGE_BYTES, profile_picture_path, save_profile_picture,
                            save_wallpaper, wallpaper_status)
from boot_options import boot_options, restart_as_admin
from system_settings import LID_CHOICES, LID_KEYS, LID_LABELS, apply_system_setting, configured_share, mount_request

ROOT = Path(__file__).resolve().parent.parent
LIGHT_COLORS = {'accent': '#3657a1', 'background': '#f1f4fa', 'card': '#ffffff',
                'foreground': '#202a3b', 'muted': '#526177', 'border': '#d1dbe9'}
LIGHT_GRAPH_COLORS = ((.35, .24, .70), (.03, .48, .59), (.68, .28, .49), (.10, .43, .64))
LIGHT_METRIC_COLORS = dict(zip(('cpu', 'ram', 'temperature', 'watts'), LIGHT_GRAPH_COLORS))
LIGHT_METRIC_COLORS.update(rx_bps=(.03, .47, .37), tx_bps=(.10, .43, .64))
KORA_ICON_THEME = 'kora'
GRAPH_COLORS = ((.80,.69,.98),(.45,.82,.74),(.95,.69,.45))
METRIC_COLORS = dict(zip(('cpu','ram','temperature'),GRAPH_COLORS))
METRIC_COLORS.update(rx_bps=GRAPH_COLORS[0],tx_bps=GRAPH_COLORS[1],watts=GRAPH_COLORS[0])


def relative_luminance(color):
    channels = (channel / 255 for channel in rgb_channels(color))
    linear = (value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
              for value in channels)
    return sum(weight * value for weight, value in zip((.2126, .7152, .0722), linear))


def readable_color(preferred, background):
    surface = relative_luminance(background) + .05

    def ratio(color):
        text = relative_luminance(color) + .05
        return max(text, surface) / min(text, surface)

    if ratio(preferred) >= 4.5:
        return preferred
    pole = '#ffffff' if 1.05 / surface > surface / .05 else '#000000'
    # Keep as much of the original hue as possible while reaching readable contrast.
    for step in range(1, 21):
        candidate = blend_colors(preferred, pole, step / 20)
        if ratio(candidate) >= 4.5:
            return candidate
    return pole


def load_bundled_font(root):
    # Register for this process even when running directly from a checkout.
    fontconfig = ctypes.CDLL('libfontconfig.so.1')
    register = fontconfig.FcConfigAppFontAddFile
    register.argtypes = (ctypes.c_void_p, ctypes.c_char_p)
    register.restype = ctypes.c_int
    loaded = {family for family, name in BUNDLED_FONTS.items()
              if (font := root / 'fonts' / name).is_file() and register(None, os.fsencode(font))}
    if loaded:
        PangoCairo.FontMap.get_default().changed()
    return DEFAULT_FONT in loaded


def css_font_family(family):
    return '"' + family.replace('\\', '\\\\').replace('"', '\\"') + '"'


def box(vertical=True, spacing=6):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing)



def label(text='', style='', wrap=False):
    widget = Gtk.Label(label=str(text), xalign=0)
    widget.set_selectable(False)
    widget.set_width_chars(1)
    widget.set_line_wrap(wrap)
    widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if not wrap: widget.set_ellipsize(Pango.EllipsizeMode.END)
    if style: widget.get_style_context().add_class(style)
    return widget


def button(text, callback, tip=None):
    widget = Gtk.Button(label=text)
    widget.connect('clicked', lambda *_: callback())
    if tip: widget.set_tooltip_text(tip)
    return widget


def reveal(widget):
    """Show an intentionally hidden subtree, including its container."""
    widget.set_no_show_all(False)
    widget.show_all()
    widget.set_no_show_all(True)


def clear(widget):
    for child in widget.get_children(): widget.remove(child)


def prepare_wallpaper_image(source):
    if not source.is_file() or source.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError('Choose a local PNG or JPEG file smaller than 64 MiB.')
    image_format, width, height = GdkPixbuf.Pixbuf.get_file_info(str(source))
    if not image_format or image_format.get_name() not in ('png', 'jpeg') or min(width, height) < 1:
        raise ValueError('Choose a readable PNG or JPEG image.')
    scale = min(1, 4096 / max(width, height))
    image = GdkPixbuf.Pixbuf.new_from_file_at_scale(
        str(source), max(1, round(width * scale)), max(1, round(height * scale)), True)
    ok, content = image.apply_embedded_orientation().save_to_bufferv('png', [], [])
    if not ok or len(content) > MAX_IMAGE_BYTES:
        raise ValueError('Could not prepare this image. Choose a smaller PNG or JPEG.')
    return content


def wallpaper_already_in_use(content, images):
    if any(path is None for path in images):
        return False
    try:
        return all(prepare_wallpaper_image(path) == content for path in set(images))
    except (OSError, ValueError, GLib.Error):
        return False


def wallpaper_share_paths():
    paths = set()
    types = 'cifs,smb3,nfs,nfs4,fuse.sshfs,fuse.rclone,davfs,fuse.davfs,ceph,fuse.ceph,9p'
    for table in ('--kernel', '--fstab'):
        try:
            result = subprocess.run(['findmnt', table, '--list', '--json', '--types', types,
                                     '--output', 'TARGET'], capture_output=True, text=True, timeout=2)
            entries = json.loads(result.stdout or '{}').get('filesystems', [])
            paths.update(entry['target'] for entry in entries if (entry.get('target') or '').startswith('/'))
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return sorted(paths)


def row(parent, name, value, style='', action=None, *, wrap=False):
    line = box(False, 12)
    key = label(name, style or 'muted')
    if action is None:
        val = label(value, style, wrap=wrap)
        val.set_xalign(1)
        if wrap:
            val.set_justify(Gtk.Justification.RIGHT)
        val.set_selectable(True)
    else:
        val = button(str(value), action)
        val.set_halign(Gtk.Align.END)
    val.set_tooltip_text(str(value))
    line.pack_start(key, True, True, 0)
    line.pack_end(val, True, True, 0)
    parent.pack_start(line, False, False, 0)
    return val


def snapshot_display_date(name):
    try:
        return datetime.datetime.strptime(name, '%Y-%m-%d_%H-%M-%S').strftime('%d %b %Y · %H:%M:%S')
    except ValueError:
        return name


def snapshot_scheduler_message(data):
    scheduler = data.get('scheduler')
    unit = data.get('scheduler_unit') or 'Cron'
    if scheduler == 'active' and data.get('scheduler_enabled') is False:
        return f'{unit} is running but disabled at startup.', True
    if scheduler == 'active':
        return f'Running ({unit})', False
    if scheduler == 'inactive':
        return f'{unit} is stopped.', True
    if scheduler == 'missing':
        return 'Install a supported cron service for automatic snapshots.', True
    return 'Snapshot scheduler status is unavailable.', True


def snapshot_types(item):
    names = {'O': 'Manual', 'B': 'Boot', 'H': 'Hourly', 'D': 'Daily', 'W': 'Weekly', 'M': 'Monthly'}
    return ' · '.join(names.get(tag, tag) for tag in item.get('tags', '').split())


def scroll(child):
    widget = Gtk.ScrolledWindow()
    widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    widget.set_min_content_width(0)
    widget.set_min_content_height(0)
    widget.add(child)
    return widget


class BottomRailSlot(Gtk.Bin):
    def __init__(self):
        super().__init__()
        self.set_has_window(False)
        self.set_no_show_all(True)
        self.width_percent = 100

    def do_get_preferred_width(self):
        # The rail's contents must not increase the dashboard's minimum width.
        return 0, 0

    def do_get_preferred_width_for_height(self, _height):
        return self.do_get_preferred_width()

    def do_size_allocate(self, allocation):
        self.set_allocation(allocation)
        rail = self.get_child()
        if rail is not None and rail.get_visible():
            width = max(1, round(allocation.width * self.width_percent / 100))
            bounds = Gdk.Rectangle()
            bounds.x = allocation.x + (allocation.width - width) // 2
            bounds.y = allocation.y
            bounds.width = width
            bounds.height = allocation.height
            rail.size_allocate(bounds)


def rate(value):
    try: number = float(value)
    except (TypeError, ValueError): return '—'
    for unit in ('B/s', 'KiB/s', 'MiB/s', 'GiB/s'):
        if abs(number) < 1024: return f'{number:.1f} {unit}'
        number /= 1024
    return f'{number:.1f} TiB/s'


def weather_icon(code,is_day=True,size=80):
    loader=GdkPixbuf.PixbufLoader.new_with_type('svg')
    loader.set_size(size,round(size*.75))
    loader.write(weather_icon_svg(code,is_day).encode()); loader.close()
    image=Gtk.Image.new_from_pixbuf(loader.get_pixbuf())
    image.get_accessible().set_name(weather_condition(code,is_day)[1])
    return image


class Artwork(Gtk.DrawingArea):
    def __init__(self, path, scale=1):
        super().__init__()
        self.pixbuf=GdkPixbuf.Pixbuf.new_from_file(path)
        self.set_hexpand(True); self.set_vexpand(True)
        self.set_size_request(-1,round(80*scale))
        self.get_accessible().set_name('Album artwork')
        self.connect('draw',self.draw_artwork)

    def draw_artwork(self, widget, cr):
        width,height=self.get_allocated_width(),self.get_allocated_height()
        art_width,art_height=self.pixbuf.get_width(),self.pixbuf.get_height()
        scale=min(width/art_width,height/art_height)
        cr.save()
        cr.translate((width-art_width*scale)/2,(height-art_height*scale)/2)
        cr.scale(scale,scale)
        Gdk.cairo_set_source_pixbuf(cr,self.pixbuf,0,0)
        cr.paint(); cr.restore()
        return False


def artwork_wave_colors(pixbuf):
    sample = pixbuf.scale_simple(32, 32, GdkPixbuf.InterpType.NEAREST)
    pixels = sample.get_pixels()
    channels = sample.get_n_channels()
    stride = sample.get_rowstride()
    counts = Counter()
    examples = {}
    for y in range(sample.get_height()):
        for x in range(sample.get_width()):
            offset = y * stride + x * channels
            if channels == 4 and pixels[offset + 3] < 128:
                continue
            rgb = tuple(pixels[offset:offset + 3])
            bucket = tuple(channel // 24 for channel in rgb)
            counts[bucket] += 1
            examples.setdefault(bucket, rgb)
    if not counts:
        return ()
    # Give colourful regions a little more weight, then prefer distinct hues.
    ranked = sorted(counts, key=lambda key: counts[key] * (12 + max(key) - min(key)), reverse=True)
    chosen = []
    for key in ranked:
        if all(sum((a - b) ** 2 for a, b in zip(key, other)) >= 4 for other in chosen):
            chosen.append(key)
            if len(chosen) == 3:
                break
    if len(chosen) < 3:
        chosen.extend([key for key in ranked if key not in chosen][:3 - len(chosen)])
    colors = [tuple(channel / 255 for channel in examples[key]) for key in chosen]
    return tuple((colors * 3)[:3])


@lru_cache(maxsize=1)
def kora_icon_theme():
    paths = Gtk.IconTheme.get_default().get_search_path()
    if not any((Path(path) / KORA_ICON_THEME / 'index.theme').is_file() for path in paths):
        return None
    theme = Gtk.IconTheme()
    theme.set_search_path(paths)
    theme.set_custom_theme(KORA_ICON_THEME)
    return theme


def write_gtk_settings(font_name, icon_theme):
    config = Path(GLib.get_user_config_dir())
    values = {'gtk-font-name': font_name, 'gtk-icon-theme-name': icon_theme}
    updates = []

    for version in (3, 4):
        path = (config / f'gtk-{version}.0/settings.ini').resolve()
        settings = GLib.KeyFile()
        if path.exists():
            settings.load_from_file(str(path), GLib.KeyFileFlags.KEEP_COMMENTS |
                                    GLib.KeyFileFlags.KEEP_TRANSLATIONS)
        for key, value in values.items():
            settings.set_string('Settings', key, value)
        updates.append((path, settings.to_data()[0]))

    path = Path(GLib.get_home_dir(), '.gtkrc-2.0').resolve()
    try:
        content = path.read_text()
    except FileNotFoundError:
        content = ''
    for key, value in values.items():
        assignment = f'{key} = {json.dumps(value, ensure_ascii=False)}'
        pattern = rf'(?m)^[ \t]*{key}[ \t]*=.*$'
        content, count = re.subn(pattern, lambda _: assignment, content)
        if not count:
            content = content.rstrip('\n') + ('\n' if content else '') + assignment + '\n'
    updates.append((path, content))

    for path, content in updates:
        path.parent.mkdir(parents=True, exist_ok=True)
        GLib.file_set_contents(str(path), content.encode())


def match_gtk_appearance(root):
    family = Settings(root).deck_preferences['appearance']['font_family']
    settings = Gtk.Settings.get_default()
    current_font = Pango.FontDescription.from_string(settings.props.gtk_font_name)
    font = Pango.FontDescription()
    font.set_family(family)
    if family == DEFAULT_FONT:
        font.set_weight(Pango.Weight.SEMIBOLD)
    size = current_font.get_size() or 11 * Pango.SCALE
    if current_font.get_size_is_absolute():
        font.set_absolute_size(size)
    else:
        font.set_size(size)
    icon_theme = KORA_ICON_THEME if kora_icon_theme() is not None else settings.props.gtk_icon_theme_name
    try:
        if family in BUNDLED_FONTS:
            expose_bundled_font(root, family)
        write_gtk_settings(font.to_string(), icon_theme)
    except (OSError, GLib.Error, subprocess.SubprocessError) as exc:
        message = f'Could not finish updating GTK appearance. {exc}'
    else:
        message = f'Applied {font.to_string()} and {icon_theme}. Reopen GTK apps to see the change.'
    return message


def application_icon(icon, size):
    fallback = 'application-x-executable'
    icon = icon or fallback
    image = Gtk.Image()
    if os.path.isabs(icon):
        try:
            image.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(icon, size, size, True))
        except GLib.Error:
            image.set_from_icon_name(fallback, Gtk.IconSize.DND)
    else:
        kora = kora_icon_theme()
        match = kora.lookup_icon(icon, size, Gtk.IconLookupFlags.FORCE_SIZE) if kora is not None else None
        if match is not None:
            try:
                image.set_from_pixbuf(match.load_icon())
            except GLib.Error:
                pass
        if image.get_storage_type() == Gtk.ImageType.EMPTY:
            if not Gtk.IconTheme.get_default().has_icon(icon):
                icon = fallback
            image.set_from_icon_name(icon, Gtk.IconSize.DND)
    image.set_pixel_size(size)
    return image


def align_rail_icon(image, size):
    """Align the painted bottom edge, ignoring transparent icon-theme padding."""
    pixbuf = image.get_pixbuf()
    if pixbuf is None and image.get_storage_type() == Gtk.ImageType.ICON_NAME:
        name, _ = image.get_icon_name()
        try:
            pixbuf = Gtk.IconTheme.get_default().load_icon(name, size, Gtk.IconLookupFlags.FORCE_SIZE)
        except GLib.Error:
            return
    if pixbuf is None:
        return
    width, height = pixbuf.get_width(), pixbuf.get_height()
    bottom = height
    if pixbuf.get_has_alpha():
        pixels = pixbuf.get_pixels()
        stride = pixbuf.get_rowstride()
        while bottom > 0:
            offset = (bottom - 1) * stride
            if max(pixels[offset+3:offset+4*width:4]) >= 48:
                break
            bottom -= 1
    if not bottom:
        return
    canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    canvas.fill(0)
    pixbuf.copy_area(0, max(0, bottom-size), min(width, size), min(bottom, size),
                     canvas, max(0, (size-width)//2), max(0, size-bottom))
    image.set_from_pixbuf(canvas)
    image.set_pixel_size(size)


def stand_height(appearance, compact):
    return (5 if compact else 10) if appearance['rail_indicator'] == 'glow' else 0


class Waveform(Gtk.DrawingArea):
    """Draw audio levels directly; avoid per-frame SVG decoding and image layout."""
    def __init__(self, seek, duration, progress, colors=()):
        super().__init__()
        self.payload = {}
        self.seek = seek
        self.seekable = duration > 0
        self.progress = min(100, max(0, progress))
        self.pending_seek_until = 0
        self.colors = colors or ((.984, .573, .235), (.659, .333, .969), (.231, .510, .965))
        self.set_size_request(-1, 36)
        self.set_can_focus(self.seekable)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect('button-press-event', self.seek_at_pointer)
        self.connect('key-press-event', self.seek_with_key)
        self.connect('draw', self.draw_wave)
        self.get_accessible().set_name('Playback position')
        self.set_tooltip_text('Click to seek · arrow keys move by 5%' if self.seekable
                              else 'Seeking is unavailable for this track')

    def jump(self, percent):
        self.progress = min(100, max(0, percent))
        self.pending_seek_until = time.monotonic() + 1.5
        self.queue_draw()
        self.seek(self.progress)
        return True

    def seek_at_pointer(self, _widget, event):
        if not self.seekable or event.button != 1:
            return False
        self.grab_focus()
        return self.jump(100 * event.x / max(1, self.get_allocated_width() - 1))

    def seek_with_key(self, _widget, event):
        if not self.seekable:
            return False
        positions = {
            Gdk.KEY_Left: self.progress - 5, Gdk.KEY_Right: self.progress + 5,
            Gdk.KEY_Home: 0, Gdk.KEY_End: 100,
        }
        return self.jump(positions[event.keyval]) if event.keyval in positions else False

    def set_frame(self, payload):
        self.payload = payload
        if time.monotonic() >= self.pending_seek_until and 'progress' in payload:
            self.progress = min(100, max(0, payload['progress']))
        self.queue_draw()

    def draw_wave(self, widget, cr):
        values = self.payload.get('values') or [0, 0]
        width, height = self.get_allocated_width(), self.get_allocated_height()
        cr.save()
        cr.scale(width / 320, height / 32)
        cr.set_source_rgba(.65, .62, .72, .32)
        cr.move_to(0, 29); cr.line_to(320, 29); cr.stroke()
        played = self.progress * 3.2
        cr.save()
        cr.rectangle(0, 0, played, 32); cr.clip()
        for layer, (offset, gain, opacity) in enumerate(((0,.28,.65),(7,.22,.7),(15,.15,.85))):
            gradient = cairo.LinearGradient(0, 0, max(1, played), 0)
            for i, color in enumerate(self.colors):
                gradient.add_color_stop_rgba(i / 2, *color, opacity)
            points = [(0,30)] + [(i*320/max(1,len(values)-1),30-max(0,min(100,values[(i+offset)%len(values)]))*gain) for i in range(len(values))] + [(320,30)]
            cr.move_to(*points[0])
            # Convert the SVG quadratic ridges to Cairo cubic curves.
            start = points[0]
            for i in range(1,len(points)-1):
                control = points[i]; after = points[i+1]
                end = ((control[0]+after[0])/2,(control[1]+after[1])/2)
                cr.curve_to(start[0]+2/3*(control[0]-start[0]),start[1]+2/3*(control[1]-start[1]),end[0]+2/3*(control[0]-end[0]),end[1]+2/3*(control[1]-end[1]),*end)
                start = end
            cr.line_to(320,30); cr.line_to(0,30); cr.close_path()
            cr.set_source(gradient); cr.fill()
        cr.restore()
        if self.seekable:
            cr.set_source_rgba(.85, .76, .98, .95)
            cr.move_to(0, 29); cr.line_to(played, 29); cr.stroke()
            cr.arc(min(318, max(2, played)), 29, 2, 0, 2 * math.pi); cr.fill()
        if self.has_focus():
            Gtk.render_focus(self.get_style_context(), cr, 1, 1, 318, 30)
        cr.restore()
        return False


class Graph(Gtk.DrawingArea):
    def __init__(self, app, metrics, maximum=None):
        super().__init__()
        self.app, self.metrics, self.maximum = app, metrics, maximum
        self.set_size_request(-1, round(65*app.deck_preferences['appearance'].get('scale',1)))
        self.connect('draw', self.draw_graph)
        self.set_tooltip_text('Local history · ' + ', '.join(name for _, name in metrics))

    def draw_graph(self, widget, cr):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        light = self.app.deck_preferences['appearance']['theme_mode'] == 'light'
        graph_colors = LIGHT_GRAPH_COLORS if light else GRAPH_COLORS
        metric_colors = LIGHT_METRIC_COLORS if light else METRIC_COLORS
        cr.set_source_rgba(*((.29, .36, .48, .20) if light else (.65, .62, .72, .15)))
        cr.set_line_width(1)
        for y in (height*.25, height*.5, height*.75):
            cr.move_to(0,y); cr.line_to(width,y)
        cr.stroke()
        now = time.time()
        minutes = self.app.deck_preferences['appearance']['history_minutes']
        for index, (metric, _) in enumerate(self.metrics):
            points = self.app.history.series(metric, minutes, now)
            if not points: continue
            maximum = self.maximum or max(1, max(v for _,v in points)*1.15)
            cr.set_source_rgba(*metric_colors.get(metric, graph_colors[index % len(graph_colors)]), .95)
            cr.set_line_width(1.8)
            previous = None
            dots=[]
            for stamp, value in points:
                x = max(0, min(width, (stamp-(now-minutes*60))/(minutes*60)*width))
                y = height-4-max(0,min(1,value/maximum))*(height-8)
                # Leave a gap when collection paused instead of implying continuity.
                if previous is None or stamp-previous > 90: cr.move_to(x,y)
                else: cr.line_to(x,y)
                previous = stamp; dots.append((x,y))
            cr.stroke()
            for x,y in dots:
                cr.arc(x,y,1.2,0,2*math.pi); cr.fill()
        return False


class Card(Gtk.EventBox):
    def __init__(self, app, key):
        super().__init__()
        self.app, self.key = app, key
        self.get_style_context().add_class('card')
        self.get_style_context().add_class('card-'+key)
        self.overlay = Gtk.Overlay()
        self.add(self.overlay)
        self.content = box(True, round(7*app.deck_preferences['appearance'].get('scale',1)))
        self.content.set_border_width(round(12*app.deck_preferences['appearance'].get('scale',1)))
        self.overlay.add(self.content)
        heading = box(False, 6)
        self.title = label(CARDS[key][0].upper(), 'card-title')
        self.title.set_xalign(.5)
        heading.set_center_widget(self.title)
        actions = box(False, 6)
        spacer = box(False, 0)
        balance = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        balance.add_widget(spacer)
        balance.add_widget(actions)
        heading.pack_start(spacer, False, False, 0)
        heading.pack_end(actions, False, False, 0)
        self.refresh_button = button('↻', lambda: app.refresh_card(key),
                                     'Refresh snapshot list (administrator authentication)' if key=='snapshots' else 'Refresh this card now')
        actions.pack_end(self.refresh_button, False, False, 0)
        self.menu_button=button('⋯', lambda: app.card_menu(self), 'Card details and settings')
        actions.pack_end(self.menu_button, False, False, 0)
        self.content.pack_start(heading, False, False, 0)
        self.body = box(True, round((4 if key in ('system','connectivity','power') else 7)*app.deck_preferences['appearance'].get('scale',1)))
        self.body_scroll = scroll(self.body)
        self.content.pack_start(self.body_scroll, True, True, 0)
        if key == 'favorites':
            self.favorite_targets = []
            self.favorite_drag = None
            gesture = Gtk.GestureDrag.new(self.body)
            gesture.set_button(1)
            gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            gesture.connect('drag-begin', self.begin_favorite_drag)
            gesture.connect('drag-update', self.update_favorite_drag)
            gesture.connect('drag-end', self.end_favorite_drag)
            gesture.connect('cancel', self.cancel_favorite_drag)
            self.favorite_gesture = gesture
            controls = box(False, 6)
            controls.pack_start(button('All apps', app.open_app_launcher, 'Search installed apps in Rofi or Walker'),
                                True, True, 0)
            self.content.pack_end(controls, False, False, 0)
        if key=='player':
            self.player_controls=box(True,round(7*app.deck_preferences['appearance'].get('scale',1)))
            self.content.pack_end(self.player_controls,False,False,0)
        if key=='snapshots':
            self.snapshot_controls=box(True,5)
            self.snapshot_controls.set_homogeneous(True)
            self.content.pack_end(self.snapshot_controls,False,False,0)
        self.cover = Gtk.EventBox()
        self.cover.set_visible_window(True)
        self.cover.set_above_child(True)
        self.cover.get_style_context().add_class('edit-cover')
        self.cover.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.cover.connect('button-press-event', self.press)
        self.cover.connect('button-release-event', self.release)
        self.cover.connect('motion-notify-event', self.motion)
        self.cover.connect('leave-notify-event', self.leave)
        self.handles = Gtk.DrawingArea()
        self.handles.connect('draw', self.draw_handles)
        self.cover.add(self.handles)
        self.overlay.add_overlay(self.cover)
        self.overlay.set_overlay_pass_through(self.cover,False)
        self.cover.set_no_show_all(True)
        self.drag = None
        self.render()

    def edge(self, x, y):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        return ('n' if y < 14 else 's' if y > h-14 else '') + ('w' if x < 14 else 'e' if x > w-14 else '')

    def set_editing(self, editing):
        if editing: reveal(self.cover)
        else: self.cover.hide()
        self.content.set_sensitive(not editing)
        self.get_style_context().remove_class('selected')
        self.queue_draw()

    def press(self, widget, event):
        if event.button != 1: return False
        self.app.selected = self.key
        self.app.status.set_text('Drop inside a card’s highlighted centre to swap · keep the measured gaps')
        self.app.preview_layout=None
        self.drag_offset=(event.x,event.y)
        self.drag = (event.x_root, event.y_root, deepcopy(self.app.layout[self.key]), self.edge(event.x,event.y))
        self.cover.grab_add()
        self.queue_draw()
        return True

    def motion(self, widget, event):
        if not self.app.editing: return False
        if self.drag:
            x, y, original, edge = self.drag
            width, height = self.app.canvas_size
            appearance = self.app.deck_preferences['appearance']
            others = [r for key,r in self.app.layout.items() if key != self.key]
            gap=appearance['spacing']*appearance.get('scale',1)
            rect, guides = transform(original, event.x_root-x, event.y_root-y, edge, width, height,
                                     appearance['grid_size'] if appearance['snap'] else 0, others,gap)
            self.drag_proposed=rect
            offset=getattr(self,'drag_offset',(original[2]*width/2,original[3]*height/2))
            self.app.drop_point=(original[0]+(offset[0]+event.x_root-x)/width,original[1]+(offset[1]+event.y_root-y)/height)
            plan=resolve_layout(self.key,rect,self.app.layout,edge,width,height,gap,allow_swap=False)
            hint=central_drop_target(self.key,rect,self.app.layout,self.app.drop_point) if not edge and plan is None else None
            self.app.swap_hint=hint
            self.app.preview_layout=plan
            self.app.preview=(self.key,plan[self.key] if plan else rect,plan is not None or hint is not None)
            self.app.guides=guides
            self.app.gap_guides=measure_gaps(self.key,plan[self.key] if plan else rect,plan or self.app.layout,width,height,max(120,gap*4))
            for key,position in (plan or self.app.layout).items(): self.app.place_card(key,position)
            if plan is None:
                self.app.place_card(self.key,rect)
                self.app.status.set_text('Release inside the highlighted centre to swap' if hint else 'Keep the configured gap · release here to restore the card')
            else:
                count=sum(plan[key]!=self.app.layout[key] for key in plan if key!=self.key)
                self.app.status.set_text(('Release to adjust '+str(count)+' neighbouring card(s)') if count else 'Release to place card')
            self.queue_draw()
            self.app.guide_layer.queue_draw()
        else:
            edge = self.edge(event.x,event.y)
            cursor = {'n':'n-resize','s':'s-resize','e':'e-resize','w':'w-resize',
                      'ne':'ne-resize','nw':'nw-resize','se':'se-resize','sw':'sw-resize'}.get(edge,'move')
            if widget.get_window(): widget.get_window().set_cursor(Gdk.Cursor.new_from_name(Gdk.Display.get_default(),cursor))
        return True

    def release(self, widget, event):
        if not self.drag: return False
        self.cover.grab_remove()
        plan=getattr(self.app,'preview_layout',None)
        if not self.drag[3] and hasattr(self,'drag_proposed'):
            appearance=self.app.deck_preferences['appearance']
            if event is not None and hasattr(event,'x_root'):
                x,y,original,_=self.drag;width,height=self.app.canvas_size
                offset=getattr(self,'drag_offset',(original[2]*width/2,original[3]*height/2))
                self.app.drop_point=(original[0]+(offset[0]+event.x_root-x)/width,original[1]+(offset[1]+event.y_root-y)/height)
            plan=resolve_layout(self.key,self.drag_proposed,self.app.layout,'',*self.app.canvas_size,
                                appearance['spacing']*appearance.get('scale',1),allow_swap=True,drop_point=getattr(self.app,'drop_point',None))
        if plan is not None:
            self.app.transaction.checkpoint()
            self.app.layout=deepcopy(plan)
            self.app.store_layout()
            self.app.status.set_text('Layout changed · Save to keep it, or Cancel to restore')
        else:
            self.app.status.set_text('Position restored · cards keep their usable minimum size')
        for key,rect in self.app.layout.items(): self.app.place_card(key,rect)
        self.app.preview_layout=None
        self.app.swap_hint=None;self.app.gap_guides=[]
        if hasattr(self,'drag_proposed'): del self.drag_proposed
        self.drag = self.app.preview = None
        self.app.guides = []
        self.app.guide_layer.queue_draw()
        self.queue_draw()
        self.app.update_edit_buttons()
        return True

    def leave(self, *_):
        if not self.drag and self.cover.get_window(): self.cover.get_window().set_cursor(None)
        return False

    def draw_handles(self, widget, cr):
        if not self.app.editing: return False
        w,h = self.get_allocated_width(),self.get_allocated_height()
        valid = self.app.preview[2] if self.app.preview and self.app.preview[0] == self.key else True
        cr.set_source_rgba(*((.77,.66,.98,.95) if valid else (1,.35,.4,.95)))
        cr.set_line_width(2)
        cr.rectangle(2,2,w-4,h-4); cr.stroke()
        for x,y in ((4,4),(w/2,4),(w-4,4),(4,h/2),(w-4,h/2),(4,h-4),(w/2,h-4),(w-4,h-4)):
            cr.rectangle(x-3,y-3,6,6); cr.fill()
        return False

    def value(self, source, default=None):
        sample = self.app.samples.get(source, {})
        result = sample.get('value')
        return default if result is None else result

    def source_error(self, source):
        return self.app.samples.get(source, {}).get('error', '')

    def text(self, value, style='', wrap=True):
        item = label(value, style, wrap)
        self.body.pack_start(item,False,False,0)
        return item

    def chart(self, metrics, maximum=None):
        if self.app.deck_preferences['appearance']['graphs']:
            graph = Graph(self.app,metrics,maximum)
            self.body.pack_start(graph,False,False,0)
            legend=box(False,round(8*self.app.deck_preferences['appearance'].get('scale',1)))
            for metric,name in metrics:
                item=label(name,'freshness'); item.get_style_context().add_class('metric-'+metric)
                legend.pack_start(item,True,True,0)
            legend.pack_end(label(f"{self.app.deck_preferences['appearance']['history_minutes']} min",'freshness'),False,False,0)
            self.body.pack_start(legend,False,False,0)

    def idle_entry_changed(self, *_):
        if self.idle_loading:
            return
        data = self.value('session', {})
        dirty = any(entry.get_text() != self.idle_displayed.get(field)
                    for field, entry in self.idle_entries.items())
        self.idle_apply.set_sensitive(bool(data.get('supported') and not self.idle_saving
                                            and (dirty or data.get('dirty'))))

    def refresh_idle_controls(self):
        data = self.value('session', {})
        enabled = bool(data.get('supported') and not self.idle_saving)
        self.idle_loading = True
        for field, entry in self.idle_entries.items():
            entry.set_sensitive(enabled)
            if field not in self.idle_displayed or entry.get_text() == self.idle_displayed[field]:
                value = str(data.get(field + '_text', data.get(field, '')))
                self.idle_displayed[field] = value
                if entry.get_text() != value:
                    entry.set_text(value)
        self.idle_loading = False
        for action in self.idle_buttons:
            action.set_sensitive(enabled)
        self.idle_message.set_text(data.get('message', 'Detecting idle manager'))
        lid = data.get('lid', {})
        self.lid_controls.set_visible(bool(lid))
        self.lid_button.set_sensitive(bool(lid.get('actions')))
        if lid.get('inhibited'):
            self.lid_button.set_label('Managed by desktop')
        else:
            action = lid.get('active')
            self.lid_button.set_label(LID_LABELS.get(action, action or 'Unavailable'))
        self.lid_button.set_tooltip_text(lid.get('message', 'View or change the action when you close the laptop lid.'))
        self.idle_entry_changed()

    def step_idle_entry(self, entry, delta):
        try:
            value = float(entry.get_text())
            if not math.isfinite(value):
                return
        except ValueError:
            return
        entry.set_text(f'{max(0, min(1440, value + delta)):g}')

    def apply_idle_entries(self):
        if not self.idle_apply.get_sensitive():
            return
        values = {}
        for field, entry in self.idle_entries.items():
            try:
                value = float(entry.get_text())
                if not 0 <= value <= 1440:
                    raise ValueError
            except ValueError:
                self.app.message('Enter minutes from 0 to 1440. Zero disables the timer.')
                entry.grab_focus()
                return
            values[field] = round(value * 60) / 60
        self.idle_saving = True
        self.refresh_idle_controls()
        self.app.idle_action('apply', json.dumps(values))

    def idle_apply_finished(self, code):
        self.idle_saving = False
        if not code:
            self.idle_displayed.clear()
        self.refresh_idle_controls()

    def render(self):
        if getattr(self, 'favorite_dragging', False):
            self.favorite_render_pending = True
            return
        # Keep the pressed widget alive until GTK delivers the release. A
        # collector can finish between mouse-down and mouse-up (or mid-seek).
        if self.get_realized():
            seat = self.get_display().get_default_seat()
            pointer = seat.get_pointer() if seat else None
            focus = self.app.window.get_focus()
            pressed = pointer and self.get_window().get_device_position(pointer).mask & Gdk.ModifierType.BUTTON1_MASK
            active = focus and focus.is_ancestor(self) and focus.get_state_flags() & Gtk.StateFlags.ACTIVE
            if pressed or active:
                if not getattr(self, 'render_pending', None):
                    self.render_pending = GLib.timeout_add(100, self.retry_render)
                return
        if getattr(self, 'render_pending', None):
            GLib.source_remove(self.render_pending)
            self.render_pending = None
        # Keep text editing and process filtering stable while readings change.
        if self.key in ('notes','tasks') and self.body.get_children(): return
        if self.key == 'audio':
            state = (self.value('audio'), self.source_error('audio'))
            if state == getattr(self, 'audio_state', None) or getattr(self, 'audio_busy', False):
                return
            self.audio_state = state
        if self.key == 'session' and hasattr(self, 'idle_entries'):
            self.refresh_idle_controls(); return
        if self.key == 'processes' and hasattr(self, 'process_list'):
            self.render_processes(); return
        adjustment = self.body_scroll.get_vadjustment()
        position = adjustment.get_value()
        clear(self.body)
        key = self.key
        if key == 'system':
            system_info = self.value('system_info', {})
            for name, field in [('CPU', 'cpu'), ('GPU', 'gpu'), ('Memory', 'memory'), ('Home disk', 'disk')]:
                row(self.body, name, system_info.get(field, '—'), wrap=True)
            row(self.body, 'Hostname', socket.gethostname())
            row(self.body, 'OS', system_info.get('os', '—'))
            data = self.value('arch',{})
            for name, value in [('Kernel',data.get('kernel','—')),('Uptime',data.get('uptime','—')),
                                ('Packages',self.value('packages','—'))]: row(self.body,name,value)
            updates=self.value('updates','—')
            error=self.app.samples.get('updates',{}).get('error')
            if error: updates='—'
            upgrade = lambda: self.app.run('launch.sh', 'system-upgrade')
            update_value=row(self.body,'Updates',updates,action=upgrade)
            try: count=int(str(updates).strip())
            except ValueError: count=-1
            state = quicklauncher.update_count_state(count)
            update_value.get_style_context().add_class('updates-'+state)
            tooltip = error or ('Update count unavailable' if count<0 else 'Up to date' if count==0 else f"{count} update{'s' if count!=1 else ''} available")
            tooltip += '\nReview a system upgrade in a terminal'
            if not self.app.apt_preview:
                tooltip += '\nIncludes AUR updates when yay is installed.'
            update_value.set_tooltip_text(tooltip)
        elif key == 'performance':
            gpu = self.value('gpu',{})
            meters = [('CPU', self.value('cpu', 0), str(self.value('cpu', '—')) + '%', 'cpu')]
            usage = gpu.get('usage')
            if type(usage) is int and gpu.get('label') == f'{usage}%':
                meters.append(('GPU', usage, gpu['label'], None))
            meters.append(('RAM', self.value('ram', 0), str(self.value('ram', '—')) + '%', 'ram'))
            for name, value, display, metric in meters:
                style='metric-'+metric if metric else ''
                line = box(False,8); line.pack_start(label(name,style),False,False,0)
                meter = Gtk.ProgressBar(); meter.set_fraction(max(0,min(1,float(value or 0)/100)))
                if style: meter.get_style_context().add_class(style)
                line.pack_start(meter,True,True,0); line.pack_end(label(display,style),False,False,0)
                self.body.pack_start(line,False,False,0)
            if gpu.get('label') == 'Asleep':
                row(self.body, 'GPU', 'Asleep')
            elif self.source_error('gpu'):
                row(self.body, 'GPU', 'Reading temporarily unavailable')
            elif gpu.get('label') == '--':
                row(self.body, 'GPU', 'Sensor unavailable')
            temperature = self.value('cpu_temperature','--')
            row(self.body,'CPU temperature', temperature if temperature != '--' else 'Sensor unavailable','metric-temperature')
            if gpu.get('temperature') not in (None,'','--'): row(self.body,'GPU temperature',gpu['temperature'])
            system=self.value('system_info',{})
            if system.get('load'): row(self.body,'Load 1 / 5 / 15m',system['load'])
            self.chart([('cpu','CPU %'),('ram','RAM %'),('temperature','CPU °C')],110)
            if not self.app.apt_preview or shutil.which('btop'):
                self.body.pack_start(button('Open btop',lambda: self.app.run('launch.sh','system')),False,False,0)
        elif key == 'processes':
            controls = box(False,6)
            self.process_filter = Gtk.SearchEntry(); self.process_filter.set_placeholder_text('Filter processes…')
            self.process_filter.connect('search-changed',lambda *_: self.render_processes())
            self.process_sort = Gtk.ComboBoxText()
            for name in ('CPU','RAM','Name'): self.process_sort.append_text(name)
            self.process_sort.set_active(0); self.process_sort.connect('changed',lambda *_: self.render_processes())
            controls.pack_start(self.process_filter,True,True,0); controls.pack_end(self.process_sort,False,False,0)
            self.body.pack_start(controls,False,False,0)
            self.process_list = box(True,4); self.body.pack_start(self.process_list,False,False,0)
            self.render_processes()
        elif key == 'connectivity':
            network,vpn = self.value('network',{}),self.value('vpn',{})
            for name,value in [('Network',network.get('state','—')),
                               ('Address',network.get('ip','—')),
                               ('Tailscale',vpn.get('tailscale_state','—')),('Proton VPN',vpn.get('proton_state','—'))]: row(self.body,name,value)
            row(self.body,'Download',rate(network.get('rx_bps')),'metric-rx_bps')
            row(self.body,'Upload',rate(network.get('tx_bps')),'metric-tx_bps')
            self.chart([('rx_bps','Download'),('tx_bps','Upload')])
            details=self.details('Interface, Tailscale IP and routes')
            details.set_label_widget(label('Interface, Tailscale IP and routes'))
            details.set_tooltip_text('Interface, Tailscale IP and routes')
            contents=box(True,4)
            row(contents,'Interface',network.get('interface','—')); row(contents,'Tailscale IP',network.get('tailscale','—'))
            contents.pack_start(button('Addresses and routes',lambda:self.app.run('launch.sh','network')),False,False,0)
            details.add(contents); self.body.pack_start(details,False,False,0)
        elif key == 'audio':
            data, error = self.audio_state
            if error or not data:
                self.text(error or 'Looking for audio devices…', 'warning' if error else 'muted')
            else:
                for kind, title in [('sink', 'Output'), ('source', 'Input')]:
                    device = data[kind]
                    line = box(False, 8)
                    line.pack_start(label(title), False, False, 0)
                    picker = Gtk.ComboBoxText()
                    picker.get_accessible().set_name(title + ' device')
                    for cell in picker.get_cells():
                        cell.set_property('ellipsize', Pango.EllipsizeMode.END)
                        cell.set_property('max-width-chars', 32)
                    for name, description in device['options']:
                        picker.append(name, description)
                    if not picker.set_active_id(device['default']):
                        picker.prepend_text('Choose device' if device['options'] else 'No device')
                        picker.set_active(0)
                    picker.set_sensitive(bool(device['options']))
                    picker.set_tooltip_text(picker.get_active_text())
                    picker.connect('changed', self.change_audio, kind)
                    line.pack_start(picker, True, True, 0)
                    self.body.pack_start(line, False, False, 0)
        elif key == 'shares':
            shares = self.value('shares',[])
            error = self.source_error('shares')
            if error: self.text(error + (' Showing the last known mounts.' if shares else ''), 'warning')
            elif not shares: self.text('No SMB or NFS shares mounted','muted')
            for share in shares:
                self.text(share['type'],'freshness',False)
                action = button(share['target'],lambda p=share['target']: self.app.open_folder(p),'Open this mounted folder')
                action.get_child().set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                self.body.pack_start(action,False,False,0)
                self.text('← '+share['source'],'muted')
            result = self.app.mount_result
            if result.get('message'):
                self.text(result['message'], 'warning' if result.get('failed') else 'muted')
            self.body.pack_start(button('Add more mounts…', self.app.show_mount_types),
                                 False, False, 0)
        elif key == 'power':
            data = self.value('power',{})
            profile = self.app.power_profile()
            for name,value in [('Source','Battery' if data.get('on_battery') else 'AC / Desktop'),
                               ('Profile',profile.get('active','Unavailable')),
                               ('Selected by',profile.get('mode','Manual'))]: row(self.body,name,value)
            if data.get('present'):
                for name,field in [('Battery','battery'),('Status','status'),('Consumption','watts'),('Remaining','remaining')]: row(self.body,name,data.get(field) or 'Unavailable')
                self.chart([('watts','Consumption W')])
            else: self.text('No system battery detected','muted')
            if profile.get('supported'):
                choices = Gtk.FlowBox()
                choices.set_selection_mode(Gtk.SelectionMode.NONE)
                choices.set_homogeneous(True)
                choices.set_min_children_per_line(1); choices.set_max_children_per_line(3)
                choices.set_column_spacing(4); choices.set_row_spacing(4)
                for name in profile.get('available',[]):
                    if isinstance(name,str): choices.add(button(name,lambda n=name: self.app.run('power-control.py','set',n)))
                self.body.pack_start(choices,False,False,0)
        elif key == 'session':
            self.idle_entries = {}
            self.idle_displayed = {}
            self.idle_buttons = []
            self.idle_loading = False
            self.idle_saving = False
            step_size = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
            for name, field in [('Screen off', 'screen'), ('Lock screen', 'lock'), ('Auto suspend', 'suspend')]:
                line = box(False, 5)
                line.pack_start(label(name), True, True, 0)
                entry = Gtk.Entry()
                entry.set_width_chars(7)
                entry.set_max_width_chars(7)
                entry.set_max_length(7)
                entry.set_alignment(1)
                entry.set_input_purpose(Gtk.InputPurpose.NUMBER)
                entry.get_accessible().set_name(name + ' minutes')
                entry.set_tooltip_text('Minutes · 0 disables this timer')
                entry.connect('changed', self.idle_entry_changed)
                entry.connect('activate', lambda *_: self.apply_idle_entries())
                self.idle_entries[field] = entry
                minus = button('−', lambda e=entry: self.step_idle_entry(e, -1))
                plus = button('+', lambda e=entry: self.step_idle_entry(e, 1))
                for action in (minus, plus):
                    step_size.add_widget(action)
                    self.idle_buttons.append(action)
                for widget in (minus, entry, label('min'), plus):
                    line.pack_start(widget, False, False, 0)
                self.body.pack_start(line, False, False, 0)
            self.idle_message = label('', 'muted')
            self.body.pack_start(self.idle_message, False, False, 0)
            self.idle_apply = button('Apply idle timers', self.apply_idle_entries)
            self.body.pack_start(self.idle_apply, False, False, 0)
            self.lid_controls = box(False, 6)
            self.lid_controls.set_no_show_all(True)
            self.lid_controls.pack_start(label('Lid close'), True, True, 0)
            self.lid_button = button('Unavailable', lambda: self.app.show_lid_settings(self.value('session', {}).get('lid', {})))
            self.lid_controls.pack_end(self.lid_button, False, False, 0)
            self.lid_button.get_accessible().set_name('Laptop lid settings')
            self.lid_button.show()
            self.lid_controls.get_children()[0].show()
            self.body.pack_start(self.lid_controls, False, False, 0)
            self.refresh_idle_controls()
        elif key == 'calendar':
            today=datetime.date.today()
            self.calendar_date=today
            selected=self.app.calendar_selection or today
            agenda = self.value('calendar', {})
            event_days = set(agenda.get('event_days', []))
            month_title=label(today.strftime('%B %Y'),'heading')
            month_title.set_xalign(.5)
            self.body.pack_start(month_title,False,False,0)
            month=Gtk.Grid()
            month.set_column_homogeneous(True); month.set_row_homogeneous(True)
            month.set_hexpand(True)
            month.set_column_spacing(round(4*self.app.deck_preferences['appearance'].get('scale',1)))
            month.set_row_spacing(round(4*self.app.deck_preferences['appearance'].get('scale',1)))
            for column,name in enumerate(calendar.day_abbr):
                weekday=label(name,'muted'); weekday.set_xalign(.5)
                weekday.set_hexpand(True)
                month.attach(weekday,column,0,1,1)
            for week,days in enumerate(calendar.Calendar(firstweekday=calendar.MONDAY).monthdayscalendar(today.year,today.month),1):
                for column,day in enumerate(days):
                    date=today.replace(day=day) if day else None
                    cell=button(str(day),lambda date=date:self.app.select_calendar_date(date)) if day else label('')
                    cell.get_style_context().add_class('calendar-day')
                    cell.set_hexpand(True)
                    if date:
                        description=date.strftime('%A %d %B %Y')
                        if date==today:
                            cell.get_style_context().add_class('calendar-today')
                            description='Today · '+description
                        if date==selected: cell.get_style_context().add_class('calendar-selected')
                        if date.isoformat() in event_days:
                            description += ' · Has events'
                            indicator = Gtk.DrawingArea()
                            dot_size = max(3, round(5 * self.app.deck_preferences['appearance'].get('scale', 1)))
                            indicator.set_size_request(dot_size, dot_size)
                            indicator.set_halign(Gtk.Align.START)
                            indicator.set_valign(Gtk.Align.END)
                            indicator.set_margin_start(dot_size)
                            indicator.set_margin_bottom(dot_size)
                            indicator.get_style_context().add_class('calendar-event-dot')
                            indicator.connect('draw', lambda widget, context: Gtk.render_background(
                                widget.get_style_context(), context, 0, 0,
                                widget.get_allocated_width(), widget.get_allocated_height()))
                        else:
                            indicator = None
                        cell.set_tooltip_text(description)
                        cell.get_accessible().set_name(description)
                        if indicator is not None:
                            overlay = Gtk.Overlay()
                            overlay.add(cell)
                            overlay.add_overlay(indicator)
                            overlay.set_overlay_pass_through(indicator, True)
                            cell = overlay
                    month.attach(cell,column,week,1,1)
            self.body.pack_start(month,False,False,0)
            data=self.app.calendar_day_data if self.app.calendar_selection else agenda
            self.text(selected.strftime('%a %d %b %Y') if self.app.calendar_selection else 'UPCOMING · NEXT 14 DAYS','freshness',False)
            calendar_error = self.source_error('calendar') if not self.app.calendar_selection else ''
            status = calendar_error or data.get('status', 'Reading calendars')
            if status:
                self.text(status, 'warning' if calendar_error else 'muted')
            if data.get('profiles'):
                choices = Gtk.ComboBoxText()
                choices.append('', 'Choose a Thunderbird profile')
                for profile in data['profiles']:
                    choices.append(profile['id'], profile['label'])
                choices.set_active(0)
                choices.connect('changed', lambda widget: self.app.choose_calendar_profile(widget.get_active_id()))
                self.body.pack_start(choices, False, False, 0)
            if data.get('needs_offline'):
                self.text('Allow Thunderbird to cache remote events. PoeDeck will try to reopen Thunderbird for sync.', 'muted')
                enable = button('Enable Thunderbird offline support',
                                lambda: self.app.enable_calendar_offline(data.get('profile_id')))
                enable.set_sensitive(not self.app.calendar_setup_busy)
                self.body.pack_start(enable, False, False, 0)
            setup = data.get('setup_pending')
            if self.app.calendar_setup_busy:
                self.text('Preparing Thunderbird calendar sync…', 'muted')
            elif self.app.calendar_setup_error or data.get('setup_error'):
                self.text(self.app.calendar_setup_error or data['setup_error'], 'warning')
            elif setup and time.monotonic() < self.app.calendar_restart_until:
                self.text('Waiting for Thunderbird to sync its calendar cache', 'muted')
            elif setup == 'Restart Thunderbird to sync' and not data.get('needs_offline'):
                restart = button(setup, lambda: self.app.enable_calendar_offline(data.get('profile_id'), enable=False))
                self.body.pack_start(restart, False, False, 0)
            elif setup:
                self.text(setup, 'warning')
            for event in data.get('events', []):
                self.text(event.get('when', ''), 'freshness', False)
                self.text(event.get('title', 'Untitled event'))
                self.text(' / '.join(event.get('sources', [])), 'muted', False)
            controls = Gtk.Expander(label='Calendar sources')
            sources = box(True, 4)
            for source in data.get('sources', []):
                control = Gtk.CheckButton(label=source['label'] + ' · ' + source['provider'])
                control.set_active(source['enabled'])
                control.connect('toggled', lambda widget, key=source['id']:
                                self.app.toggle_calendar_source(key, widget.get_active()))
                sources.pack_start(control, False, False, 0)
            sources.pack_start(button('Add local .ics file', self.app.add_calendar_file), False, False, 0)
            controls.add(sources)
            controls.set_expanded(self.app.calendar_sources_expanded)
            controls.connect('notify::expanded', lambda widget, *_:
                             setattr(self.app, 'calendar_sources_expanded', widget.get_expanded()))
            self.body.pack_start(controls, False, False, 0)
            open_calendar = button('Open Thunderbird Calendar',lambda: self.app.run('desktop.py','calendar'))
            open_calendar.set_sensitive(data.get('available') is not False)
            if data.get('available'):
                self.body.pack_start(open_calendar, False, False, 0)
        elif key == 'player':
            clear(self.player_controls)
            data=self.value('media',{})
            art=data.get('art','')
            image = None
            if art and Path(art).is_file():
                try:
                    image=Artwork(art,self.app.deck_preferences['appearance'].get('scale',1))
                except GLib.Error: pass
            details = box(True, 4)
            details.set_valign(Gtk.Align.CENTER)
            for text, style, lines in ((data.get('title', 'Nothing playing'), 'media-title', 3),
                                       (data.get('artist') or data.get('player', ''), 'muted', 2)):
                caption = label(text, style, wrap=True)
                caption.set_ellipsize(Pango.EllipsizeMode.END)
                caption.set_lines(lines)
                caption.set_tooltip_text(text or None)
                details.pack_start(caption, False, False, 0)
            if image is not None:
                track = Gtk.Grid(column_homogeneous=True, column_spacing=8)
                track.attach(image, 0, 0, 3, 1)
                track.attach(details, 3, 0, 2, 1)
                self.body.pack_start(track, True, True, 0)
            else:
                self.body.pack_start(details, False, False, 0)
            colors = artwork_wave_colors(image.pixbuf) if image is not None else ()
            self.wave_image = Waveform(self.app.seek, data.get('length_seconds', 0), data.get('progress', 0), colors)
            self.player_controls.pack_start(self.wave_image, False, False, 0)
            self.update_wave()
            self.player_controls.pack_start(label(f"{data.get('position','0:00')} / {data.get('length','0:00')}",'freshness'),False,False,0)
            controls=box(False,7)
            playing = data.get('status') == 'Playing'
            transport = (
                ('▮◀', 'Previous track', 'previous'),
                ('▮▮' if playing else '▶', 'Pause' if playing else 'Play', 'play-pause'),
                ('▶▮', 'Next track', 'next'),
            )
            for symbol, name, action in transport:
                control = button(symbol, lambda action=action: self.app.run('media-control.sh', action), name)
                control.get_style_context().add_class('player-transport')
                control.get_accessible().set_name(name)
                controls.pack_start(control, True, True, 0)
            controls.pack_start(button('Open', lambda: self.app.run('media-control.sh', 'open')),
                                True, True, 0)
            track = spotify_track_uri(data.get('player', ''), data.get('uri', ''))
            if track:
                like = button('♡ Like', lambda: self.app.like_spotify_track(track), 'Add to Spotify Liked Songs')
                like.set_sensitive(not getattr(self.app, 'spotify_library_busy', False))
                controls.pack_start(like, True, True, 0)
            self.player_controls.pack_start(controls,False,False,0)
            self.player_controls.show_all()
        elif key == 'poedeck':
            self.render_poedeck()
        elif key == 'favorites':
            self.render_favorites()
        elif key == 'projects':
            paths = self.app.data['integrations'].get('projects', {}).get('paths', '').strip()
            if not paths:
                self.configure_hint()
            for project in self.value('projects', []):
                self.text(project['name'], 'heading')
                self.text(project['status'], 'muted')
                controls = box(False, 6)
                for title, action in (('Folder', 'folder'), ('Terminal', 'terminal'), ('Editor', 'editor')):
                    control = button(title, lambda p=project['path'], a=action: self.app.open_project(p, a))
                    control.set_sensitive(project['status'] != 'Folder unavailable')
                    controls.pack_start(control, False, False, 0)
                self.body.pack_start(controls, False, False, 0)
        elif key == 'notes':
            self.note=Gtk.TextView(); self.note.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.note.get_buffer().set_text(self.app.data.get('notes',''))
            self.note.get_buffer().connect('changed',lambda *_: self.app.schedule_note(self.note.get_buffer()))
            self.body.pack_start(self.note,True,True,0)
        elif key == 'tasks':
            entry=Gtk.Entry(); entry.set_placeholder_text('Add a task and press Enter')
            entry.connect('activate',lambda widget: self.app.add_task(widget))
            self.body.pack_start(entry,False,False,0)
            tasks=self.app.data.get('tasks',[])
            for index,task in enumerate(tasks):
                line=box(False,4); check=Gtk.CheckButton.new_with_label(task['text'])
                check.get_child().set_line_wrap(True); check.get_child().set_max_width_chars(30)
                check.set_active(task['done'])
                check.connect('toggled',lambda widget,i=index: self.app.toggle_task(i,widget.get_active()))
                line.pack_start(check,True,True,0)
                line.pack_end(button('×',lambda i=index: self.app.delete_task(i),'Delete task'),False,False,0)
                self.body.pack_start(line,False,False,0)
            if not tasks: self.text('Your checklist is empty','muted')
        elif key == 'weather':
            data=self.value(key,{})
            if not data.get('configured'): self.configure_hint()
            else:
                location=self.app.data['integrations']['weather'].get('location','')
                if location: self.text(location,'muted')
                current=data.get('current',{})
                code=current.get('weather_code');day=bool(current.get('is_day',1))
                kind,description,_=weather_condition(code,day)
                zoom=self.app.deck_preferences['appearance'].get('scale',1)
                hero=box(False,8);hero.get_style_context().add_class('weather-hero')
                hero.get_style_context().add_class('weather-'+kind)
                if not day: hero.get_style_context().add_class('weather-night')
                hero.pack_start(weather_icon(code,day,round(100*zoom)),False,False,0)
                summary=box(True,2)
                temperature=label(str(current.get('temperature_2m','—'))+'°','weather-temperature')
                summary.pack_start(temperature,False,False,0)
                summary.pack_start(label(description,'muted',True),False,False,0)
                summary.pack_start(label('Feels like '+str(current.get('apparent_temperature','—'))+' °C','freshness'),False,False,0)
                hero.pack_start(summary,True,True,0);self.body.pack_start(hero,False,False,0)
                for name,field,unit in [('Humidity','relative_humidity_2m','%'),('Wind','wind_speed_10m','km/h')]: row(self.body,name,str(current.get(field,'—'))+' '+unit)
                daily=data.get('daily',{})
                forecast=box(False,6);forecast.set_homogeneous(True)
                def value(field,index):
                    values=daily.get(field,[])
                    return values[index] if index<len(values) and values[index] is not None else '—'
                for i,date in enumerate(daily.get('time',[])[:3]):
                    tile=box(True,3);tile.get_style_context().add_class('weather-forecast')
                    try:
                        parsed=datetime.date.fromisoformat(date)
                        title='Today' if parsed==datetime.date.today() else parsed.strftime('%a')
                    except (TypeError,ValueError):title=str(date)
                    title_label=label(title,'freshness');title_label.set_xalign(.5);tile.pack_start(title_label,False,False,0)
                    tile.pack_start(weather_icon(value('weather_code',i),True,round(42*zoom)),False,False,0)
                    for text,style in [(str(value('temperature_2m_max',i))+'°','weather-high'),(str(value('temperature_2m_min',i))+'°','freshness'),(str(value('precipitation_probability_max',i))+'% precip.','freshness')]:
                        item=label(text,style);item.set_xalign(.5);tile.pack_start(item,False,False,0)
                    forecast.pack_start(tile,True,True,0)
                self.body.pack_start(forecast,False,False,0)
                self.body.pack_start(button('Weather data: Open-Meteo',lambda: self.app.open_url('https://open-meteo.com/')),False,False,0)
        elif key == 'feeds':
            data=self.value(key,{})
            if not data.get('configured'): self.configure_hint()
            else:
                for item in data.get('items',[]):
                    action=button(item['title'],lambda url=item['url']: self.app.open_url(url))
                    action.get_child().set_line_wrap(True); action.get_child().set_max_width_chars(35)
                    self.body.pack_start(action,False,False,0)
                if data.get('errors'): self.text(f"{data['errors']} feeds unavailable",'warning')
        elif key == 'containers':
            items=self.value(key,[])
            if not items: self.text('No containers. Docker must be installed and accessible to your user.','muted')
            for item in items:
                self.text(item.get('Names','Container'))
                self.text(item.get('Status','Unknown'),'muted')
        elif key == 'snapshots':
            self.render_snapshots()
        elif key in ('nas','remote'):
            data=self.value(key,{})
            error = self.source_error(key)
            if error:
                self.text(error + (' Showing the last known readings.' if data.get('configured') else ''), 'warning')
            elif not data.get('configured'):
                self.configure_hint()
            if data.get('configured'):
                for name,value in list(data.get('data',{}).items())[:25]:
                    if isinstance(value,(dict,list)): value=json.dumps(value,ensure_ascii=False)
                    self.text(str(name).replace('_',' ').title(),'freshness',False); self.text(str(value)[:1000])
        self.body.show_all()
        GLib.idle_add(lambda: (adjustment.set_value(min(position,adjustment.get_upper())),False)[1])

    def change_audio(self, picker, kind):
        name = picker.get_active_id()
        if not name or getattr(self, 'audio_busy', False):
            return
        self.audio_busy = True
        self.body.set_sensitive(False)

        def finish(message):
            if self.app.closing or self.app.cards.get('audio') is not self:
                return False
            self.audio_busy = False
            self.body.set_sensitive(True)
            self.audio_state = None
            self.app.message(message)
            self.app.engine.request('audio')
            return False

        def switch():
            try:
                select_audio_device(kind, name)
                message = 'Default audio ' + ('output' if kind == 'sink' else 'input') + ' changed.'
            except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
                message = 'Could not select that device. Check its connection and try again.'
            GLib.idle_add(finish, message)

        threading.Thread(target=switch, daemon=True, name='poedeck-audio').start()

    def render_snapshots(self):
        clear(self.snapshot_controls)
        data=self.value('snapshots',{})
        if self.source_error('snapshots'):
            self.text('Timeshift status is temporarily unavailable.', 'warning')
            if not data: return
        if not data:
            self.text('Loading snapshot status…','muted'); return
        if not data.get('available'):
            self.text('Install Timeshift to manage system snapshots.','muted'); return
        ready=data.get('configured',False)
        if not ready:
            self.text(data.get('error') or 'Timeshift is not configured yet.', 'muted')
        row(self.body,'Backend','Timeshift · '+data.get('mode','—'))
        if data.get('free_gib') is not None:
            row(self.body,'Snapshot disk',str(data['free_gib'])+' GiB free')
        items = data.get('items', [])
        if data.get('list_loaded'):
            row(self.body, 'Snapshots', len(items) if items else 'None found')
            checked=datetime.datetime.fromtimestamp(data['checked']).strftime('%d %b %H:%M')
            row(self.body, 'List checked', checked + (' · refresh needed' if data.get('stale') else ''), wrap=True)
        else: self.text('Use Refresh to load the snapshot list.','muted')
        enabled=[level.title() for level,item in data.get('schedule',{}).items() if item['enabled']]
        row(self.body, 'Scheduled', ', '.join(enabled) if enabled else 'Off', wrap=True)
        if enabled:
            message, warning = snapshot_scheduler_message(data)
            status = row(self.body, 'Scheduler', message, wrap=True)
            if warning:
                status.get_style_context().add_class('warning')
        if ready and data.get('error'): self.text(data['error'],'warning')
        busy=getattr(self.app,'snapshot_busy',False)
        message='Snapshot operation in progress…' if busy else getattr(self.app,'snapshot_notice','')
        if message: self.text(message,'muted')
        if items:
            entries = Gtk.ListStore(str, str, str)
            for item in sorted(items, key=lambda entry: entry['name'], reverse=True):
                details = ' · '.join(part for part in (snapshot_types(item), item.get('description')) if part)
                created = snapshot_display_date(item['name'])
                tooltip = GLib.markup_escape_text('\n'.join(part for part in (created, details) if part))
                entries.append((created, details or '—', tooltip))
            view = Gtk.TreeView(model=entries)
            view.get_style_context().add_class('snapshot-list')
            view.set_margin_top(8)
            view.set_tooltip_column(2)
            view.get_selection().set_mode(Gtk.SelectionMode.NONE)
            for title, index in (('Created', 0), ('Type / description', 1)):
                cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, xalign=index)
                column = Gtk.TreeViewColumn(title, cell, text=index)
                column.set_alignment(index)
                column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                column.set_expand(True)
                column.set_min_width(145 if index == 0 else 70)
                view.append_column(column)
            view.set_fixed_height_mode(True)
            self.body.pack_start(view, False, False, 0)
        for actions in ((('Manage snapshots',self.app.show_snapshots),('Create',self.app.show_snapshot_create)),
                        (('Schedule',self.app.show_snapshot_schedule),('Open Timeshift',self.app.open_timeshift))):
            controls=box(False,5)
            controls.set_homogeneous(True)
            for title,callback in actions:
                control=button(title,callback)
                control.set_sensitive(not busy and (ready or title=='Open Timeshift'))
                controls.pack_start(control,True,True,0)
            self.snapshot_controls.pack_start(controls,False,False,0)
        self.snapshot_controls.show_all()

    def retry_render(self):
        self.render_pending = None
        if not self.app.closing and self.app.cards.get(self.key) is self:
            self.render()
        return False

    def details(self, title):
        # Refresh the readings without collapsing the section under the user.
        if not hasattr(self, 'expanded_details'): self.expanded_details = {}
        widget = Gtk.Expander(label=title)
        widget.set_expanded(self.expanded_details.get(title, False))
        widget.connect('notify::expanded', lambda item, *_: self.expanded_details.update({title: item.get_expanded()}))
        return widget

    def configure_hint(self):
        self.text('Open this card’s settings to configure it.', 'muted')
        self.body.pack_start(button('Configure', lambda: self.app.card_menu(self)), False, False, 0)

    def render_processes(self):
        query=self.process_filter.get_text().lower()
        items=[p for p in self.value('processes',[]) if query in p.get('name','').lower()]
        choice=self.process_sort.get_active_text()
        def numeric(item,field):
            try: return float(str(item.get(field,0)).rstrip('%'))
            except ValueError: return 0
        items.sort(key=(lambda p:p.get('name','').lower()) if choice=='Name' else (lambda p:numeric(p,'memory' if choice=='RAM' else 'cpu')),reverse=choice!='Name')
        clear(self.process_list)
        for process in items:
            text=f"{process.get('name','')}  ·  PID {process.get('pid','')}\nCPU {process.get('cpu','—')}    RAM {process.get('memory','—')}"
            action = Gtk.Button(label=text)
            action.process_key = (process.get('pid'), process.get('name'))
            action.get_style_context().add_class('process-row')
            action.connect('clicked', self.select_process, deepcopy(process))
            action.get_child().set_xalign(0); action.get_child().set_ellipsize(Pango.EllipsizeMode.END)
            self.process_list.pack_start(action,False,False,0)
        self.update_process_selection()
        self.process_list.show_all()

    def select_process(self, action, process):
        self.app.process_details(process)
        self.process_selection = (self.app.drawer_generation, action.process_key)
        self.update_process_selection()

    def update_process_selection(self):
        selected = getattr(self, 'process_selection', None) if self.app.drawer.get_visible() else None
        generation = getattr(self.app, 'drawer_generation', None)
        for child in self.process_list.get_children():
            style = child.get_style_context()
            if selected == (generation, child.process_key):
                style.add_class('process-selected')
            else:
                style.remove_class('process-selected')

    def render_poedeck(self):
        manifest = install_mapping(self.app.root / 'install.json')
        cache = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache'))
        metadata = installation_details(self.app.root, manifest, cache)
        row(self.body, 'Version', metadata.get('version') or 'Unavailable for this install')
        row(self.body, 'Installed from', metadata.get('source') or 'Local installation')
        if metadata.get('repository'):
            row(self.body, 'Repository', metadata['repository'])
        if metadata.get('commit'):
            row(self.body, 'Commit', str(metadata['commit'])[:8])
        backend = {'apt': 'APT', 'pacman': 'Pacman'}.get(manifest.get('package_backend'), 'Unrecorded')
        row(self.body, 'Package backend', backend)
        row(self.body, 'Update channel', 'Stable tags')
        row(self.body, 'Accent', self.app.theme['accent'])
        self.body.pack_start(button('Desktop appearance', lambda: self.app.hub_bar_page(2)), False, False, 0)

    def render_favorites(self):
        self.favorite_targets = []
        profile = self.app.deck_preferences
        catalog = getattr(self.app, 'app_catalog', {})
        favorites = favorite_order(profile, catalog, getattr(self.app, 'app_usage', {}))
        groups = profile['favorite_rows']
        assignments = profile['favorite_row_assignments']
        manual = profile['favorite_sort'] == 'manual'
        if not favorites and not groups:
            self.text('Open ⋯ → Settings → Add apps to choose favorites.', 'muted')
            return
        for group in [*groups, None]:
            members = [identifier for identifier in favorites if assignments.get(identifier) == group]
            if group is None and not members and not (manual and groups):
                continue
            if groups:
                heading = Gtk.EventBox()
                heading.set_visible_window(False)
                heading.add(label(group or 'Ungrouped', 'heading', wrap=True))
                self.body.pack_start(heading, False, False, 0)
                if manual:
                    self.favorite_targets.append((heading, group, None))
            if members:
                self.favorite_grid(members, catalog, group)

    def favorite_grid(self, favorites, catalog, group):
        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_activate_on_single_click(False)
        grid.set_max_children_per_line(100)
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        grid.set_valign(Gtk.Align.START)
        for identifier in favorites:
            app = catalog.get(identifier)
            title = app['name'] if app else identifier.removesuffix('.desktop')
            tile = Gtk.Button()
            tile.set_size_request(94, 70)
            tile.set_halign(Gtk.Align.CENTER)
            tile.set_valign(Gtk.Align.CENTER)
            tile.get_accessible().set_name(title)
            tile.set_tooltip_text(title if app else title + ' · application unavailable')
            if app:
                tile.connect('clicked', lambda widget, target=identifier:
                             self.app.run('desktop.py', 'launch', target)
                             if not getattr(widget, 'app_dragged', False) else None)
            self.favorite_targets.append((tile, group, identifier))
            appearance = box(True, 3)
            icon = application_icon(app.get('icon') if app else None, 34)
            effect = self.app.deck_preferences['appearance']['favorite_icon_effect']
            appearance.pack_start(self.app.animated_app_icon(tile, icon, 34, effect), False, False, 0)
            name = label(title, 'favorite-name')
            name.set_xalign(.5)
            name.set_max_width_chars(9)
            appearance.pack_start(name, False, False, 0)
            tile.add(appearance)
            grid.add(tile)
        self.body.pack_start(grid, False, False, 0)

    def favorite_target_at(self, x, y):
        position = self.body.translate_coordinates(self.body_scroll, round(x), round(y))
        if (not position or not 0 <= position[0] < self.body_scroll.get_allocated_width()
                or not 0 <= position[1] < self.body_scroll.get_allocated_height()):
            return None
        for widget, group, identifier in self.favorite_targets:
            coords = self.body.translate_coordinates(widget, round(x), round(y))
            if coords and 0 <= coords[0] < widget.get_allocated_width() and 0 <= coords[1] < widget.get_allocated_height():
                return widget, group, identifier
        return None

    def begin_favorite_drag(self, gesture, x, y):
        source = self.favorite_target_at(x, y)
        if source is None or source[2] is None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        self.favorite_drag = (x, y, source)
        self.favorite_drag_target = None

    def update_favorite_drag(self, gesture, dx, dy):
        if self.favorite_drag is None:
            return
        x, y, source = self.favorite_drag
        if not getattr(self, 'favorite_dragging', False):
            if math.hypot(dx, dy) < 8:
                return
            self.favorite_dragging = True
            source[0].app_dragged = True
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        target = self.favorite_target_at(x + dx, y + dy)
        if target == source:
            target = None
        self.highlight_favorite_target(target)

    def highlight_favorite_target(self, target):
        previous = getattr(self, 'favorite_drag_target', None)
        if previous:
            previous[0].get_style_context().remove_class('favorite-drop')
        if target:
            target[0].get_style_context().add_class('favorite-drop')
        self.favorite_drag_target = target

    def end_favorite_drag(self, _gesture, dx, dy):
        if self.favorite_drag is not None and getattr(self, 'favorite_dragging', False):
            x, y, source = self.favorite_drag
            target = self.favorite_target_at(x + dx, y + dy)
            if target and target != source:
                self.app.move_favorite(source[2], target[1], target[2])
        self.cancel_favorite_drag()

    def cancel_favorite_drag(self, *_):
        drag = self.favorite_drag
        self.favorite_drag = None
        if not getattr(self, 'favorite_dragging', False):
            return
        self.favorite_dragging = False
        self.highlight_favorite_target(None)
        if drag:
            tile = drag[2][0]

            def clear_drag():
                tile.app_dragged = False
                if getattr(self, 'favorite_render_pending', False):
                    self.favorite_render_pending = False
                    self.render()
                return False

            GLib.idle_add(clear_drag)

    def update_wave(self):
        if not hasattr(self,'wave_image'): return
        self.wave_image.set_frame(self.app.wave)

    def update_freshness(self):
        sources=SOURCES.get(self.key,())
        samples=[(source,self.app.samples.get(source,{})) for source in sources]
        icon='↻'; warning=False
        self.refresh_button.set_sensitive(bool(sources) and not (self.key=='snapshots' and getattr(self.app,'snapshot_busy',False)))
        if not sources:
            message='Saved locally'
        elif self.app.paused:
            message='Paused on battery · dashboard hidden'; icon='⏸'
        else:
            errors=[sample.get('error') for _,sample in samples if sample.get('error')]
            updated=[sample.get('updated',0) for _,sample in samples]
            if errors: message=errors[0]; warning=True
            elif not updated or not min(updated): message='Collecting…'
            else:
                stamp=datetime.datetime.fromtimestamp(max(updated))
                message=stamp.strftime('Last updated: %a %d %b %H:%M:%S')
                stale=any(time.time()-sample.get('updated',0)>max(15,3*self.app.deck_preferences['refresh'].get(source,REFRESH[source])) for source,sample in samples)
                if stale: message+=' · some readings are stale'; warning=True
        self.refresh_button.set_label('⚠' if warning else icon)
        style=self.refresh_button.get_style_context()
        if warning: style.add_class('warning')
        else: style.remove_class('warning')
        action='Refresh snapshot list (administrator authentication)' if self.key=='snapshots' else 'Refresh this card now'
        self.refresh_button.set_tooltip_text(message+('\n'+action if sources else ''))


class AppRailView:
    def __init__(self):
        self.position = None
        self.rail_signature = None
        self.workspace_strip_signature = None
        self.rail_arrangement = None


class Dashboard:
    def __init__(self, root, preview=False, smoke=False, size=(1440,960)):
        self.root=Path(root)
        load_bundled_font(self.root)
        self.apt_preview=read_json(self.root/'install.json',{}).get('package_backend')=='apt'
        self.guard = None if preview or smoke else LayoutGuard(root)
        self.guard_timer = 0
        self.system_radius = None
        self.next_radius_check = 0
        self.wallpaper_sample = None
        if self.guard and quicklauncher.is_hyprland():
            self.system_radius = quicklauncher.hyprland_rounding()
            if ((self.root / 'state/blur-override.json').exists() and
                    quicklauncher.bar_preferences(self.root)['blurSize'] == 0):
                threading.Thread(target=self.release_blur_override, daemon=True).start()
        if self.guard and self.guard.recover():
            print('Recovered the previous PoeDeck layout after an interrupted save.', file=sys.stderr)
        self.settings=Settings(root)
        if not (preview or smoke or self.settings.error or self.settings.legacy_data):
            raw = read_json(self.settings.path, {})
            if raw and theme_manager.migrate_rail_styles(raw, self.settings.data, quicklauncher.bar_preferences(self.root)):
                self.settings.legacy_data = raw
                try:
                    self.settings.save()
                except OSError as error:
                    print(f'Could not save independent rail settings: {error}', file=sys.stderr)
        self.transaction=None
        self.editing=False
        self.selected=None
        self.preview=None
        self.guides=[]
        self.samples={}
        self.snapshot_busy=False
        self.snapshot_notice=''
        self.diagnostic_payload='{}'
        self.cards={}
        self.wave={}
        self.calendar_selection=None
        self.calendar_day_data={}
        self.calendar_setup_busy = False
        self.calendar_restart_until = 0
        self.calendar_setup_error = ''
        self.calendar_sources_expanded = False
        self.calendar_file_chooser = None
        self.calendar_generation=0
        self.calendar_future=None
        self.calendar_pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='poedeck-calendar')
        self.children=[]
        self.closing=False
        self.sddm_wallpaper_busy = False
        self.system_settings_busy = False
        self.boot_restarting = False
        self.boot_discovering = False
        self.boot_entries = []
        self.mount_result_path = root / 'state/mount-result.json'
        result = read_json(self.mount_result_path, {})
        self.mount_result = result if isinstance(result, dict) else {}
        self.close_wallpaper_picker = None
        self.wallpaper_location_entry = None
        self.paused=False
        self.home_visible = True
        if not (preview or smoke):
            try:
                self.home_visible = (self.root / 'state/home-visible').read_text().strip() != 'false'
            except OSError:
                pass
        self.visible = preview or smoke or (self.home_visible and not (self.root / 'disabled').exists())
        self.rail_window = None
        self.rail_settings_window = None
        self.hub_native_window = None
        self.hub_layer = self.hub_canvas = None
        self.rail_favourites_window = None
        self.preview_window=preview
        self.smoke=smoke
        self.canvas_size=(1200,800)
        self.layout={}
        self.note_timer=None
        self.theme_stamp=None
        self.theme={}
        self.history=History(self.root/'state/history.sqlite3')
        self.tint_window=None
        self.blur_window=None
        self.surface_visible = None
        self.workspace_popups = []
        self.window=Gtk.OffscreenWindow() if smoke else Gtk.Window(title='PoeDeck')
        self.window.set_app_paintable(True)
        visual=self.window.get_screen().get_rgba_visual()
        if visual:self.window.set_visual(visual)
        self.window.connect('destroy',lambda *_:self.quit())
        self.window.connect('key-press-event',self.key_press)
        self.choose_monitor()
        if not (preview or smoke) and GtkLayerShell is not None and GtkLayerShell.is_supported():
            GtkLayerShell.init_for_window(self.window)
            GtkLayerShell.set_namespace(self.window,'poedeck')
            GtkLayerShell.set_layer(self.window,GtkLayerShell.Layer.BOTTOM)
            GtkLayerShell.set_keyboard_mode(self.window,GtkLayerShell.KeyboardMode.ON_DEMAND)
            GtkLayerShell.set_monitor(self.window,self.monitor)
            # Anchor to the monitor itself so panels and launchers cannot resize the dashboard.
            GtkLayerShell.set_exclusive_zone(self.window, -1)
            for edge in (GtkLayerShell.Edge.TOP,GtkLayerShell.Edge.BOTTOM,GtkLayerShell.Edge.LEFT,GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(self.window,edge,True)
            self.tint_window=self.create_tint_surface(visual)
            if quicklauncher.is_hyprland():
                self.blur_window=self.create_tint_surface(visual, blur=True)
                threading.Thread(target=self.prepare_layer_blur, args=('dashboard',), daemon=True).start()
        else:
            self.style_tint(self.window)
            self.window.set_default_size(*size)
            if smoke: self.window.set_size_request(*size)
        self.provider=Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(self.window.get_screen(),self.provider,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.overlay=Gtk.Overlay(); self.window.add(self.overlay)
        self.surface=box(True,10)
        self.overlay.add(self.surface)
        self.dashboard_content = box(True, 10)
        self.dashboard_content.set_margin_top(24)
        self.header = box(False, 10)
        self.header.set_margin_start(24)
        self.header.set_margin_end(24)
        self.header.get_style_context().add_class('dashboard-header')
        right_header = box(True, 5)
        right_header.set_valign(Gtk.Align.END)
        self.header.pack_end(right_header, False, False, 0)
        self.header_controls = box(False, 8)
        self.header_controls.set_valign(Gtk.Align.CENTER)
        self.header_controls.get_style_context().add_class('header-controls')
        right_header.pack_start(self.header_controls, False, False, 0)
        self.theme_icon = Gtk.Image()
        self.theme_button = Gtk.Button()
        self.theme_button.add(self.theme_icon)
        self.theme_button.set_valign(Gtk.Align.END)
        self.theme_button.connect('clicked', self.toggle_theme)
        self.header_controls.pack_start(self.theme_button, False, False, 0)
        self.deck_picker, self.deck_picker_caption, self.deck_picker_choices = self.header_picker('Decks')
        self.layout_picker, self.layout_picker_caption, self.layout_picker_choices = self.header_picker('Layouts')
        self.boot_picker, self.boot_picker_caption, self.boot_picker_choices = self.header_picker('Boot')
        self.boot_picker.get_parent().set_no_show_all(True)
        self.boot_picker.get_popover().connect('show', lambda *_: self.refresh_boot_options())
        self.refresh_boot_options()
        packages_button = button('Packages', lambda: self.run('packages.py', 'launch'))
        packages_button.set_valign(Gtk.Align.END)
        self.header_controls.pack_start(packages_button, False, False, 0)
        self.edit_button=button('Edit',self.edit_menu, 'Open PoeDeck Control Hub')
        self.edit_button.set_valign(Gtk.Align.END)
        self.header_controls.pack_start(self.edit_button,False,False,0)
        self.status = label('', 'header-status')
        self.status.set_valign(Gtk.Align.CENTER)
        self.status.set_max_width_chars(1)
        self.status.connect('notify::label', lambda widget, _: widget.set_tooltip_text(widget.get_text() or None))
        right_header.pack_start(self.status, False, False, 0)
        self.clock = box(True, 3)
        self.clock.set_valign(Gtk.Align.CENTER)
        self.clock_time = Gtk.Label()
        self.clock_time.get_style_context().add_class('clock-time')
        self.clock_date = Gtk.Label()
        self.clock_date.get_style_context().add_class('clock-date')
        self.clock.pack_start(self.clock_time, False, False, 0)
        self.clock.pack_start(self.clock_date, False, False, 0)
        self.header.set_center_widget(self.clock)

        self.theme_logo = None
        dark_logo = self.root / 'dashboard-logo.png'
        if dark_logo.is_file():
            self.theme_logo = Gtk.Stack()
            self.theme_logo.set_valign(Gtk.Align.CENTER)
            light_logo = self.root / 'dashboard-logo-light.png'
            for mode, path in (('dark', dark_logo), ('light', light_logo)):
                if not path.is_file():
                    path = dark_logo
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 312, -1, True)
                # The two supplied wordmarks have the same canvas and transparent margins.
                inset = 13
                height = min(67, pixbuf.get_height())
                artwork = pixbuf.new_subpixbuf(inset, (pixbuf.get_height() - height) // 2,
                                              pixbuf.get_width() - 2 * inset, height)
                logo = Gtk.Image.new_from_pixbuf(artwork)
                logo.get_accessible().set_name('PoeDeck')
                self.theme_logo.add_named(logo, mode)
            self.theme_logo.show_all()
            self.header.pack_start(self.theme_logo, False, False, 0)
        self.dashboard_content.pack_start(self.header, False, False, 0)
        self.healthbar=box(False,6)
        self.health_label=label('Checking system health…','muted')
        self.health_summary=Gtk.Button()
        self.health_summary.get_style_context().add_class('health-summary')
        self.health_summary.set_relief(Gtk.ReliefStyle.NONE)
        self.health_summary.set_tooltip_text('View health details and monitoring settings')
        self.health_summary.add(self.health_label)
        self.health_summary.connect('clicked',lambda *_: self.show_health())
        self.healthbar.pack_start(self.health_summary,True,True,0)
        # Editing replaces the health strip instead of adding a row. Both
        # pages remain measured so switching modes cannot resize the canvas.
        self.control_stack=Gtk.Stack()
        self.control_stack.set_hhomogeneous(False)
        self.control_stack.set_vhomogeneous(True)
        self.control_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.control_stack.add_named(self.healthbar,'health')
        self.control_row = control_row = box(False, 10)
        control_row.set_margin_start(24)
        control_row.pack_start(self.control_stack, True, True, 0)
        self.dashboard_content.pack_start(control_row, False, False, 0)
        self.toolbar=box(False,6)
        self.toolbar.set_halign(Gtk.Align.END)
        for text,callback in [('Save',self.save),('Cancel',self.cancel),('Undo',self.undo),('Redo',self.redo),('Reset layout',self.reset_layout)]:
            control=button(text,callback); self.toolbar.pack_start(control,False,False,0)
            if text=='Undo': self.undo_button=control
            if text=='Redo': self.redo_button=control
        self.snap_check=Gtk.CheckButton.new_with_label('Snap & guides')
        self.snap_check.connect('toggled',self.snap_changed)
        self.toolbar.pack_end(self.snap_check,False,False,0)
        self.control_stack.add_named(self.toolbar,'editing')
        self.control_stack.set_visible_child(self.healthbar)
        self.main=box(False,10)
        self.dashboard_rail = self.create_app_rail()
        self.main.pack_start(self.dashboard_rail.rail, False, False, 0)
        self.rail_side_space = Gtk.Box(no_show_all=True)
        self.main.pack_start(self.rail_side_space, False, False, 0)
        self.dashboard_rail.rail.connect('size-allocate', self.reserve_side_rail_space)
        self.bottom_rail_slot = BottomRailSlot()
        self.board=Gtk.Overlay()
        self.fixed=Gtk.Fixed(); self.fixed.set_hexpand(True); self.fixed.set_vexpand(True)
        self.board.add(self.fixed)
        self.guide_layer=Gtk.DrawingArea()
        # A native GdkWindow here intercepts clicks on the cards below it.
        self.guide_layer.set_has_window(False)
        self.guide_layer.connect('draw',self.draw_guides)
        self.board.add_overlay(self.guide_layer); self.board.set_overlay_pass_through(self.guide_layer,True)
        self.board_view=scroll(self.board)
        self.board_view.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC)
        self.board_view.get_child().connect('size-allocate',self.schedule_allocate)
        for adjustment in (self.board_view.get_hadjustment(), self.board_view.get_vadjustment()):
            adjustment.connect('value-changed', self.refresh_blur_mask)
        self.board_view.connect('size-allocate', self.refresh_blur_mask)
        self.dashboard_content.pack_start(self.board_view,True,True,0)
        self.main.pack_start(self.dashboard_content,True,True,0)
        self.main.pack_start(self.bottom_rail_slot, False, False, 0)
        self.surface.pack_start(self.main,True,True,0)
        self.hub_active = False
        self.hub_bar = None
        self.hub_save_bar = None
        self.hub_workspace = None
        self.drawer=box(True,10)
        self.drawer_position = None
        self.drawer_drag_origin = None
        self.drawer.connect('notify::visible', self.drawer_visibility_changed)
        self.drawer.set_border_width(24)
        self.drawer.set_halign(Gtk.Align.CENTER)
        self.drawer.set_valign(Gtk.Align.CENTER)
        self.drawer_route = None
        self.drawer_history = []
        self.drawer.get_style_context().add_class('drawer')
        self.drawer.set_no_show_all(True)
        self.overlay.add_overlay(self.drawer)
        self.apply_appearance()
        self.populate_profiles()
        self.build_cards()
        self.engine=Engine(root,self.data,lambda payload: GLib.idle_add(self.receive,payload))
        if preview or smoke: self.engine.visibility_override=True
        self.engine.start()
        self.spawn_listener('desktop.py',['listen'],self.receive_apps)
        if not preview and not smoke: self.spawn_listener('workspace.py',['--listen'],self.receive_workspace)
        self.spawn_listener('visualizer.py',[],self.receive_wave)
        self.ipc_path=self.root/'state/native.sock'
        self.ready_token = os.environ.get('POEDECK_READY_TOKEN', '')
        self.start_ipc()
        # Populate the widget tree without mapping the full-screen surface
        # when the session launcher starts us on another workspace.
        self.overlay.show_all()
        self.control_stack.set_visible_child(self.healthbar); self.drawer.hide()
        for card in self.cards.values(): card.set_editing(False)
        self.quicklauncher_process = None
        self.native_desktop_process = None
        if not preview and not smoke:
            self.sync_quicklauncher()
        self.sync_dashboard_visibility()
        GLib.timeout_add_seconds(1,self.tick)
        GLib.timeout_add_seconds(5,self.poll_profile)
        if self.settings.error: self.message('Recovered default settings: '+self.settings.error)
        if smoke: GLib.timeout_add_seconds(4,self.smoke_test)

    @property
    def data(self): return self.transaction.data if self.transaction else self.settings.data

    @property
    def profile(self): return self.data['profiles'][self.data['active_profile']]

    @property
    def deck_preferences(self): return self.data['deck_preferences']

    def choose_monitor(self):
        display=Gdk.Display.get_default()
        cfg=read_json(self.root/'settings.json',{})
        selector=cfg.get('monitor',0)
        monitors=[]
        try:
            out=subprocess.run(['hyprctl','monitors','-j'],capture_output=True,text=True,timeout=2,check=True)
            monitors=json.loads(out.stdout)
        except (OSError,ValueError,subprocess.SubprocessError): pass
        index=selector if type(selector) is int else next((i for i,m in enumerate(monitors) if m.get('name')==selector),0)
        index=max(0,min(index,display.get_n_monitors()-1))
        self.monitor=display.get_monitor(index)
        monitor=monitors[index] if index<len(monitors) else {}
        monitor_name=monitor.get('name') or self.monitor.get_model() or 'monitor'
        bounds=self.monitor.get_geometry()
        self.display_key = monitor_name
        self.display_description = f'{monitor_name}: {bounds.width}×{bounds.height}'
        if not getattr(self,'monitor_signal',None):
            self.monitor_signal=self.monitor.connect('notify::geometry',self.monitor_changed)

    def monitor_changed(self,*_):
        self.choose_monitor()
        self.layout={}
        self.apply_dashboard_size()
        self.position_app_rail()
        self.reflow()

    def toggle_theme(self, _button):
        self.set_theme_mode('light' if self.deck_preferences['appearance']['theme_mode'] == 'dark' else 'dark')

    def set_theme_mode(self, mode):
        if mode not in ('dark', 'light') or mode == self.deck_preferences['appearance']['theme_mode']:
            return
        if self.transaction:
            self.transaction.checkpoint()
            self.deck_preferences['appearance']['theme_mode'] = mode
        else:
            data = deepcopy(self.settings.data)
            data['deck_preferences']['appearance']['theme_mode'] = mode
            try:
                self.settings.save(data)
            except (ValueError, OSError) as exc:
                self.message(f'Could not save theme: {exc}')
                return
        self.apply_appearance()

    def sync_theme_controls(self, mode):
        light = mode == 'light'
        icon, title = ('weather-clear-symbolic', 'Switch to Dark') if light else (
            'weather-clear-night-symbolic', 'Switch to Light')
        self.theme_icon.set_from_icon_name(icon, Gtk.IconSize.MENU)
        self.theme_button.set_tooltip_text(title)
        self.theme_button.get_accessible().set_name(title)
        if self.theme_logo is not None:
            self.theme_logo.set_visible_child_name(mode)

    def change_zoom(self,delta=0,reset=False):
        if self.note_timer:
            GLib.source_remove(self.note_timer); self.save_note()
        if self.transaction: self.transaction.checkpoint()
        appearance=self.deck_preferences['appearance']
        appearance['scale']=1.0 if reset else round(min(2.0,max(.5,appearance.get('scale',1)+delta)),2)
        if not self.transaction:
            try: self.settings.save()
            except (ValueError,OSError) as exc: self.message('Could not save zoom: '+str(exc)); return
        self.apply_appearance(); self.build_cards()
        viewport=self.board_view.get_child()
        self.allocate(viewport,viewport.get_allocation())
        self.message(f"Zoom {round(appearance['scale']*100)}%"+(' · Save to keep this preview' if self.transaction else ''))
        self.update_edit_buttons()

    def header_picker(self, title):
        picker = Gtk.MenuButton()
        picker.set_direction(Gtk.ArrowType.DOWN)
        picker.get_accessible().set_name(title)
        caption = label('')
        caption.set_max_width_chars(20)
        display = box(False, 6)
        display.pack_start(caption, True, True, 0)
        display.pack_end(Gtk.Image.new_from_icon_name('pan-down-symbolic', Gtk.IconSize.MENU), False, False, 0)
        picker.add(display)

        popover = Gtk.Popover.new(picker)
        popover.set_position(Gtk.PositionType.BOTTOM)
        popover.set_constrain_to(Gtk.PopoverConstraint.NONE)
        choices = box(True, 4)
        viewport = scroll(choices)
        viewport.set_propagate_natural_height(True)
        viewport.set_max_content_height(250)
        viewport.set_min_content_width(160)
        popover.add(viewport)
        picker.set_popover(popover)

        group = box(True, 2)
        group.pack_start(label(title, 'header-picker-title'), False, False, 0)
        group.pack_start(picker, False, False, 0)
        self.header_controls.pack_start(group, False, False, 0)
        return picker, caption, choices

    def populate_profiles(self):
        self.populate_picker(self.deck_picker, self.deck_picker_caption, self.deck_picker_choices,
                             deck_names(self.data), self.data['active_deck'], self.deck_changed)
        self.populate_picker(self.layout_picker, self.layout_picker_caption, self.layout_picker_choices,
                             self.data['profiles'], self.data['active_profile'], self.profile_changed)

    def populate_picker(self, picker, caption, choices, names, active, select):
        caption.set_text(active)
        picker.set_tooltip_text(active)
        clear(choices)

        def choose(name):
            picker.get_popover().popdown()
            select(name)

        for name in names:
            control = button(name, lambda choice=name: choose(choice))
            control.get_child().set_xalign(0)
            if name == active:
                control.get_style_context().add_class('picker-current')
            choices.pack_start(control, False, False, 0)
        picker.get_popover().get_child().show_all()

    def refresh_boot_options(self):
        if self.closing or self.boot_discovering:
            return
        self.boot_discovering = True

        def load():
            GLib.idle_add(finished, boot_options())

        def finished(entries):
            self.boot_discovering = False
            if self.closing:
                return False
            if entries == self.boot_entries:
                return False
            self.boot_entries = entries
            group = self.boot_picker.get_parent()
            if len(entries) < 2 or not any(not entry['current'] for entry in entries):
                self.boot_picker.get_popover().popdown()
                group.hide()
                return False
            choices = self.boot_picker_choices
            clear(choices)
            self.boot_picker_caption.set_text('Next boot')
            self.boot_picker.set_tooltip_text('Choose a different system for the next restart')

            def choose(entry):
                self.boot_picker.get_popover().popdown()
                self.confirm_boot_restart(entry)

            for entry in entries:
                title = entry['label'] + (' (current)' if entry['current'] else '')
                control = button(title, lambda target=entry: choose(target))
                control.get_child().set_xalign(0)
                control.set_sensitive(not entry['current'])
                choices.pack_start(control, False, False, 0)
            self.boot_picker.get_popover().get_child().show_all()
            for child in group.get_children():
                child.show_all()
            group.show()
            return False

        threading.Thread(target=load, daemon=True, name='poedeck-boot-options').start()

    def confirm_boot_restart(self, entry):
        if self.boot_restarting:
            return
        content = self.drawer_page('Restart into another system?', editable=False,
                                   fixed_size=(600, 300), footer=False)
        content.pack_start(label(entry['label'], 'heading', wrap=True), False, False, 0)
        detail = 'Save any open work before restarting. This selection applies to the next boot only.'
        if entry['kind'] == 'loader':
            detail += ' The boot menu will automatically start this entry after one second.'
        content.pack_start(label(detail, wrap=True), False, False, 0)
        notice = label('', 'warning', wrap=True)
        content.pack_start(notice, False, False, 0)

        def restart():
            if self.boot_restarting or self.system_settings_busy or self.sddm_wallpaper_busy:
                notice.set_text('Wait for the current system change to finish.')
                return
            self.boot_restarting = True
            confirm.set_sensitive(False)
            cancel.set_sensitive(False)
            generation = self.drawer_generation
            self.message('Authenticate in the system prompt to restart.')
            restore = self.suspend_settings_panel()

            def work():
                try:
                    restart_as_admin(entry['kind'], entry['id'])
                    error = ''
                except (OSError, RuntimeError) as exc:
                    error = str(exc)
                GLib.idle_add(finished, error)

            def finished(error):
                if self.closing:
                    return False
                restore()
                if error:
                    self.boot_restarting = False
                    if self.drawer_generation == generation and self.drawer.get_visible():
                        notice.set_text(error)
                        confirm.set_sensitive(True)
                        cancel.set_sensitive(True)
                self.message(error or 'Restarting…')
                return False

            threading.Thread(target=work, daemon=True, name='poedeck-restart').start()

        actions = box(False, 8)
        confirm = button('Restart', restart)
        confirm.get_style_context().add_class('destructive-action')
        cancel = button('Cancel', self.close_panel)
        actions.pack_end(confirm, False, False, 0)
        actions.pack_end(cancel, False, False, 0)
        content.pack_end(actions, False, False, 0)
        reveal(self.drawer)

    def deck_changed(self, name):
        if name == self.data['active_deck']:
            return
        if self.transaction:
            self.populate_profiles()
            self.message('Save or cancel your edits before switching decks')
            return
        data = deepcopy(self.settings.data)
        switch_deck(data, name)
        try:
            self.settings.save(data)
        except (OSError, ValueError) as error:
            self.populate_profiles()
            self.message('Could not switch decks: ' + str(error))
            return
        self.populate_profiles()
        self.apply_appearance()
        self.build_cards()
        self.engine.configure(self.data)
        self.message('Deck: ' + name)

    def profile_changed(self, name):
        if name == self.data['active_profile']:
            return
        if self.transaction:
            self.message('Save or cancel your edits before switching layouts')
            return
        draft = deepcopy(self.settings.data)
        draft['active_profile'] = name
        try:
            self.settings.save(draft)
        except (OSError, ValueError) as error:
            self.message('Could not switch layouts: ' + str(error))
            return
        self.layout = {}
        self.populate_profiles()
        self.apply_appearance()
        self.build_cards()
        self.engine.configure(self.data)
        self.message('Layout: ' + name)

    def update_clock(self, now):
        appearance = self.deck_preferences['appearance']
        time_format = appearance['clock_time_format']
        time_text = now.strftime(CLOCK_TIME_FORMATS[time_format][1])
        if time_format.startswith('12h'):
            time_text = time_text.lstrip('0')
        date_text = now.strftime(CLOCK_DATE_FORMATS[appearance['clock_date_format']][1])
        if self.clock_time.get_text() != time_text:
            self.clock_time.set_text(time_text)
        if self.clock_date.get_text() != date_text:
            self.clock_date.set_text(date_text)

    def apply_clock_layout(self):
        position = self.deck_preferences['appearance']['clock_date_position']
        stacked = position in ('above', 'below')
        self.clock.set_orientation(Gtk.Orientation.VERTICAL if stacked else Gtk.Orientation.HORIZONTAL)
        self.clock.set_spacing(3 if stacked else 12)
        self.clock.reorder_child(self.clock_date, 0 if position in ('above', 'left') else 1)
        self.update_clock(datetime.datetime.now())

    def surface_settings(self):
        prefs = quicklauncher.effective_bar_preferences(self.root)
        mode = self.deck_preferences['appearance']['theme_mode']
        panel = getattr(self, 'quicklauncher_process', None)
        native = panel is not None and panel.poll() is None and 'waybar' not in Path(panel.args[0]).name
        bar_style = {key: prefs[key] for key in ('opacity', 'blur', 'edgeHighlight', 'transparentBorder',
                                                 'rounding', 'sleek', 'density', 'blurSize')}
        return (*theme_manager.surface_specs(prefs, mode), prefs['theme'], native, prefs['autoHide'],
                prefs['height'], bar_style)

    def apply_appearance(self):
        appearance=self.deck_preferences['appearance']
        zoom=appearance.get('scale',1)
        font=round(appearance['font_size']*zoom)
        dashboard_family = appearance['font_family']
        clock_family = appearance['clock_font_family'] or dashboard_family
        dashboard_font = css_font_family(dashboard_family)
        clock_font = css_font_family(clock_family)
        dashboard_weight = 600 if dashboard_family == DEFAULT_FONT else 400
        clock_weight = 600 if clock_family == DEFAULT_FONT else 400
        clock_time_size, clock_date_size = {
            'balanced': (font + 12, font + 2),
            'large_time': (font + 21, font + 2),
            'compact': (font + 3, font),
        }[appearance['clock_style']]
        recent_text=appearance['recent_text_size']
        text=''
        try: text=(self.root/'colors.scss').read_text()
        except OSError: pass
        colors={name:value for name,value in re.findall(r'\$(\w+):\s*(#[0-9a-fA-F]{6})',text)}
        colors={**{'accent':'#d3bbfc','background':'#0f0d13','card':'#1d1b20','foreground':'#e7e0e8','muted':'#948f99','border':'#49454e'},**colors}
        mode = appearance['theme_mode']
        light = mode == 'light'
        accent = colors['accent']
        if light:
            colors.update(LIGHT_COLORS)
            colors['accent'] = accent
        self.gradient_settings = self.surface_settings()
        theme = self.gradient_settings[2]
        selected = theme_manager.colors_for(theme, mode)
        if selected:
            colors.update(selected)
        style = theme_manager.styling(theme)
        radius = self.system_radius
        if radius is not None:
            appearance = dict(appearance, card_radius=radius, workspace_radius=radius,
                              app_tile_radius=radius, app_rail_radius=radius)
        card_radius = appearance['card_radius']
        keep = theme['keep']
        if 'bar' in keep:
            style.update(bar=None)
        self.quicklauncher_palette = {
            'style': style,
            'accent': colors['accent'],
            'fontFamily': dashboard_family,
            'fontWeight': dashboard_weight,
            'singleAccent': True, 'systemRadius': radius,
            'start': colors['accent'], 'end': colors['accent'],
            'wallpaperTop': [colors.get('bar_' + group, colors['background']) for group in ('left', 'center', 'right')],
            'surface': colors['background'],
            'foreground': colors['foreground'],
            'card': colors['card'],
            'border': colors['border'],
            'light': light,
        }
        apply_gradient(self.quicklauncher_palette, self.gradient_settings[0])
        buttons = button_styles(self.quicklauncher_palette, self.gradient_settings[1])
        self.quicklauncher_palette['buttons'] = buttons
        bar = getattr(self, 'quicklauncher_process', None)
        if bar is not None and bar.args[0] == 'waybar':
            quicklauncher.write_waybar_style(self.root, self.quicklauncher_palette)
        metric_colors = LIGHT_METRIC_COLORS if light else METRIC_COLORS
        metric_css='\n'.join(
            f".metric-{metric} {{ color: rgb({','.join(str(round(c*255)) for c in color)}); }}\n"
            f"progressbar.metric-{metric} progress {{ background: rgb({','.join(str(round(c*255)) for c in color)}); }}"
            for metric,color in metric_colors.items())
        def rgba(color,alpha):
            value=(color if color.startswith('#') else colors[color]).lstrip('#')
            return 'rgba('+','.join(str(int(value[i:i+2],16)) for i in (0,2,4))+','+str(alpha)+')'

        def mix(base, tint, strength):
            return blend_colors(colors[base], colors[tint], strength)

        palette = self.quicklauncher_palette
        panel_background = gradient_css(palette)
        button_normal = button_css(buttons)
        button_hover = colors['accent']
        button_selected = colors['accent']
        calendar_day = 'transparent'
        card_override = self.deck_preferences.get('card_background')
        colors['layout_card'] = (card_override if not selected or 'cards' in keep else None) or colors['card']
        layout_opacity = appearance['opacity']
        title_shadow = 'none' if light else f"0 0 5px {rgba('accent', .55)}, 0 1px 2px rgba(0,0,0,.85)"
        indicator_shadow = 'none' if light else '0 0 2px #000, 0 1px 2px #000'
        tile_opacity = appearance['app_tile_opacity']
        native, auto_hide, height, bar_style = self.gradient_settings[3:]
        if radius is not None:
            bar_style = dict(bar_style, rounding=radius)
        system_blur = quicklauncher.is_hyprland() and not (self.smoke or self.preview_window)
        self.load_wallpaper_sample(0 if quicklauncher.is_hyprland() else bar_style['blurSize'])
        if self.wallpaper_sample:
            self.quicklauncher_palette['blurWallpaper'] = Path(self.sample_path).resolve().as_uri()
        position = appearance['app_rail_position']
        self.rail_side = position if native and position != 'bottom' and appearance['show_recent_apps'] else None
        # Auto-hide changes the join geometry, never the rail's theme.
        if self.rail_side:
            rail_opacity = (style['bar'] if style['bar'] is not None else bar_style['opacity']) / 100
            self.rail_radius = min(bar_style['rounding'], height / 2)
            self.rail_density = bar_style['density']
            self.rail_sleek = bar_style['sleek']
            self.rail_blur = bar_style['blur']
            edge = bar_style['edgeHighlight']
            transparent = bar_style['transparentBorder']
        else:
            rail_opacity = appearance['app_rail_opacity']
            if rail_opacity is None:
                rail_opacity = layout_opacity
            self.rail_radius = appearance['app_rail_radius']
            self.rail_density = appearance['app_rail_density']
            self.rail_sleek = appearance['app_rail_sleek']
            self.rail_blur = appearance['app_rail_blur']
            edge = appearance['app_rail_edge']
            transparent = appearance['app_rail_transparent_border']
        self.rail_blur = system_blur or self.rail_blur
        self.rail_edge_alpha = (rail_opacity if transparent else 1) if edge else 0
        if self.rail_blur_enabled():
            rail_opacity = max(.03, rail_opacity)
        self.joined_side = self.rail_side if not auto_hide or getattr(self, 'bar_revealed', False) else None
        self.rail_shoulder = self.corner_radius(height)
        # Hyprland already places this exclusive surface below the bar's
        # reservation. Only an auto-hidden bar needs an explicit reveal offset.
        self.rail_offset = height if self.joined_side and auto_hide else 0
        rail_base = palette['surface']
        rail_background = gradient_css(palette, rail_base, opacity=rail_opacity)
        rail_corners = f'{self.rail_radius:g}px'
        if self.joined_side:
            fills = palette['fills']
            if palette['vertical']:
                join_color = fills[-1]
            else:
                bounds = self.monitor.get_geometry()
                frame_prefs = quicklauncher.effective_bar_preferences(self.root)
                monitor_prefs = frame_prefs['monitorOverrides'].get(self.display_key, {})
                bar_width = max(1, bounds.width * monitor_prefs.get('width', frame_prefs['width']) / 100)
                rail_width = round(appearance['app_rail_width'] * zoom) + 8
                join_x = rail_width + self.rail_shoulder
                if self.joined_side == 'right':
                    join_x = bar_width - join_x
                join_color = sample_stops(fills, join_x / bar_width)
            palette['joinColor'] = join_color
            rail_corners = f'0 0 {rail_corners} {rail_corners}'
            # The side is the continuation of this edge of the Frame, rather
            # than a second copy of the full bar gradient.
            rail_background = stops_css([join_color, join_color], True, rail_opacity)
            if system_blur and not auto_hide:
                # QuickShell owns the single L-shaped glass background.
                rail_background = 'transparent'

        stand_shadow = ('inset 0 -1px 0 ' + rgba('foreground', .18)
                        if appearance['rail_indicator'] == 'dot' else 'none')
        def rail_gradient(state):
            return button_css(buttons, state, tile_opacity)

        css=f'''
        window {{ background: transparent; color: {colors['foreground']}; }}
        window.dashboard-tint {{ background: {rgba('background', layout_opacity)}; border-radius: {appearance['workspace_radius']}px; }}
        * {{ font-family: {dashboard_font}, monospace; font-weight: {dashboard_weight}; font-size: {font}px; }}
        .player-transport label {{ font-family: "DejaVu Sans"; font-weight: 400; }}
        .card {{ box-shadow: inset 0 1px 0 {rgba('foreground', .09) if appearance['card_glass'] else 'transparent'};
                 background: {rgba('layout_card', layout_opacity)}; border: 1px solid {colors['border']}; border-radius: {card_radius}px; }}
        .rail {{ background: {rail_background}; border: none; padding: 1px; border-radius: {rail_corners}; }}
        .edit-cover {{ background: rgba(180,150,240,.035); border-radius: {card_radius}px; }}
        .card:hover {{ border-color: {colors['muted']}; }}
        treeview.snapshot-list {{ background: transparent; color: {colors['foreground']}; }}
        treeview.snapshot-list header button {{
            background: transparent;
            border-color: transparent;
            box-shadow: none;
            border-radius: 0;
            font-weight: bold;
            min-height: 0;
            padding: 3px 4px;
            text-shadow: none;
        }}
        treeview.snapshot-list header button label {{ color: {'#9e460c' if light else '#ffad66'}; }}
        .heading {{ color: {colors['accent']}; font-weight: bold; }}
        .card-title {{
            color: {mix('accent', 'foreground', .22)};
            font-size: {round((appearance['font_size']+3)*zoom)}px;
            font-weight: 800;
            text-shadow: {title_shadow};
        }}
        .panel-title {{ font-size: {round((appearance['font_size']+5)*zoom)}px; }}
        .dashboard-header * {{ font-size: {appearance['font_size']}px; }}
        .dashboard-header .header-picker-title {{
            color: {colors['muted']}; font-size: {max(9, appearance['font_size'] - 3)}px;
        }}
        .dashboard-header .header-status {{
            color: {readable_color(colors['foreground'], colors['background'])};
            font-size: {max(14, appearance['font_size'] + 1)}px;
            font-weight: 600;
        }}
        .dashboard-header .clock-time, .dashboard-header .clock-date {{
            font-family: {clock_font}, monospace; font-weight: {clock_weight};
        }}
        .dashboard-header .clock-time {{ font-size: {clock_time_size}px; font-weight: bold; }}
        .dashboard-header .clock-date {{ font-size: {clock_date_size}px; }}
        .media-title {{ font-size: {round((appearance['font_size']+5)*zoom)}px; font-weight: bold; }}
        .muted, .freshness {{ color: {colors['muted']}; }}
        .freshness {{ font-size: {max(8,round((appearance['font_size']-3)*zoom))}px; }}
        .favorite-name {{ font-size: 12px; }}
        button.favorite-drop {{ box-shadow: inset 0 0 0 2px {colors['accent']}; }}
        .rail .app-name {{ font-size: {max(1,round(recent_text*zoom))}px; }}
        .rail .freshness {{ font-size: {max(8,round((recent_text-3)*zoom))}px; }}
        .calendar-day {{ min-height: {round(24*zoom)}px; padding: {max(1,round(2*zoom))}px 0; }}
        .calendar-event-dot {{ background-color: {colors['accent']}; border-radius: 50%; }}
        button.calendar-day, button.process-row {{
            background: {calendar_day};
            border-color: transparent; box-shadow: none; text-shadow: none;
        }}
        button.calendar-day:hover, button.process-row:hover {{
            background: {button_hover};
            border-color: {mix('border', 'accent', .68)};
        }}
        button.calendar-day.calendar-today {{
            color: {colors['foreground']}; background: {button_normal};
            border-color: {mix('border', 'accent', .55)};
            border-radius: {round(6*zoom)}px; font-weight: bold;
        }}
        button.calendar-day.calendar-selected, button.process-row.process-selected, button.process-row:active {{
            color: {colors['foreground']}; background: {button_selected};
            box-shadow: inset 0 0 0 2px {colors['accent']}; border-radius: {round(6*zoom)}px;
        }}
        .weather-hero {{ border-radius: 10px; padding: {round(10*zoom)}px; background: linear-gradient(135deg,rgba(96,165,250,.16),rgba(96,165,250,.03)); }}
        .weather-clear, .weather-partly {{ background: linear-gradient(135deg,rgba(251,191,36,.20),rgba(249,115,22,.04)); }}
        .weather-night {{ background: linear-gradient(135deg,rgba(129,140,248,.22),rgba(30,41,59,.10)); }}
        .weather-storm {{ background: linear-gradient(135deg,rgba(192,132,252,.22),rgba(96,165,250,.04)); }}
        .weather-snow {{ background: linear-gradient(135deg,rgba(165,227,243,.20),rgba(96,165,250,.03)); }}
        .weather-temperature {{ font-size: {round(34*zoom)}px; font-weight: bold; }}
        .weather-high {{ color: {'#835300' if light else '#fbbf24'}; font-weight: bold; }}
        .weather-forecast {{ border-radius: 8px; padding: {round(7*zoom)}px {round(3*zoom)}px; background: rgba(148,163,184,.07); }}
        .warning {{ color: {'#8b3a19' if light else '#f3a580'}; }}
        .card-system button.updates-current label {{ color: #ffffff; font-weight: bold; }}
        .card-system button.updates-pending label {{ color: #ffab40; font-weight: bold; }}
        .card-system button.updates-critical label {{ color: #ff5c68; font-weight: bold; }}
        .card-system button.updates-unknown label {{ color: {colors['muted']}; }}
        .card-system button.updates-current,
        .card-system button.updates-pending,
        .card-system button.updates-critical {{
            background: #303030; text-shadow: none;
        }}
        button, entry, spinbutton > entry {{ color: {colors['foreground']}; background: {rgba('card',.95)}; border: 1px solid {colors['border']}; border-radius: 6px; padding: {max(2,round(4*zoom))}px {max(3,round(7*zoom))}px; }}
        .header-controls button {{ min-height: 20px; min-width: 16px; padding: 2px 6px; }}
        combobox, combobox > box, spinbutton, stackswitcher {{
            background: transparent; padding: 0; border: none; box-shadow: none;
        }}
        .drawer viewport, .drawer scrolledwindow, .drawer stack, .drawer list, .drawer list row,
        .drawer flowbox, .drawer flowboxchild, popover viewport {{
            background-color: transparent; background-image: none; box-shadow: none;
        }}
        .header-controls combobox {{ min-height: 0; padding: 0; border: 0; background: transparent; box-shadow: none; }}
        button {{
            background: {button_normal};
            border-color: {rgba('foreground', .08)}; box-shadow: none; text-shadow: none;
            transition: background-color 160ms ease-out, color 160ms ease-out;
        }}
        button:hover {{
            background: {button_hover};
            border-color: {mix('border', 'accent', .70)};
        }}
        button:active, button:checked, button:selected, popover row:selected, button.picker-current {{
            background: {button_selected};
            border-color: {mix('border', 'accent', .85)};
        }}
        button:focus {{ box-shadow: inset 0 0 0 2px {colors['accent']}; }}
        button.dashboard-reset {{
            color: {'#792c3c' if light else '#ffdde4'};
            background: {'#fce8ed' if light else '#542c38'};
            border-color: {'#b85669' if light else '#b36b7d'};
        }}
        button.dashboard-reset:hover {{ background: {'#f7ced8' if light else '#703a4a'}; }}
        button.rail-workspace {{
            background: {button_css(buttons, opacity=.78)}; border-color: {colors['border']};
            border-radius: 8px; padding: 2px 5px; min-height: 0;
        }}
        button.rail-workspace:hover {{ background: {button_hover}; }}
        button.rail-workspace-current {{
            background: {button_selected}; border-color: {colors['accent']};
            box-shadow: inset 0 0 0 1px {colors['accent']};
        }}
        .rail-workspace label {{ font-size: {appearance['app_rail_workspace_text']}px; }}
        button.rail-tile {{
            background: {rail_gradient('normal')}; border-color: transparent;
            border-radius: {appearance['app_tile_radius']}px;
            padding-left: 4px; padding-right: 4px;
            box-shadow: {stand_shadow};
        }}
        .rail.rail-compact button.rail-tile {{ min-height: 0; padding-top: 0; padding-bottom: 0; }}
        button.rail-tile.rail-drop-top {{ box-shadow: inset 0 3px {colors['accent']}; }}
        button.rail-tile.rail-drop-bottom {{ box-shadow: inset 0 -3px {colors['accent']}; }}
        button.rail-tile.rail-drop-left {{ box-shadow: inset 3px 0 {colors['accent']}; }}
        button.rail-tile.rail-drop-right {{ box-shadow: inset -3px 0 {colors['accent']}; }}
        button.rail-tile:not(.rail-highlight):hover {{ background: {rail_gradient('hover')}; }}
        button.rail-tile:not(.rail-highlight):active {{ background: {rail_gradient('selected')}; }}
        button.rail-tile.rail-icon-hovered {{
            background-image: {rail_gradient('hover')};
        }}
        button.rail-tile.rail-icon-activated {{
            background-image: {rail_gradient('selected')};
        }}
        button.rail-tile.rail-icon-hovered image, button.rail-tile.rail-icon-activated image {{
            -gtk-icon-shadow: 0 0 5px #fff;
        }}
        .rail-running {{
            color: {colors['foreground']}; font-size: 12px;
            text-shadow: {indicator_shadow};
        }}
        button.health-summary {{
            background: {rgba('layout_card', .64)};
            border-color: {colors['border']};
            border-radius: {card_radius}px;
            box-shadow: none;
            text-shadow: none;
        }}
        button.health-summary:hover, button.health-summary:active {{
            background: {button_hover};
            border-color: {mix('border', 'accent', .42)};
        }}
        button.health-summary:focus {{ box-shadow: inset 0 0 0 1px {colors['muted']}; }}
        button.process-row:focus {{ box-shadow: inset 0 0 0 1px {rgba('accent', .58)}; }}
        button:disabled {{ opacity: .45; }}
        tooltip.background {{
            background: {colors['background']};
            border: 1px solid {colors['accent']}; border-radius: 6px;
        }}
        tooltip, tooltip.background label {{ color: {colors['foreground']}; text-shadow: none; }}
        textview, textview text {{ color: {colors['foreground']}; background: transparent; }}
        progressbar trough {{ min-height: 6px; background: {colors['border']}; }}
        progressbar progress {{ min-height: 6px; background: {colors['accent']}; }}
        {metric_css}
        checkbutton check:checked, radiobutton radio:checked {{
            background: {button_selected}; border-color: transparent; color: {buttons['activeInk']};
        }}
        .hub-nav button {{ padding: 3px 10px; min-height: 22px; border-radius: 8px; box-shadow: none; }}
        .hub-nav button:not(:hover):not(.hub-current) label {{ color: {colors['foreground']}; }}
        .drawer spinbutton, .drawer spinbutton entry, .drawer entry {{
            color: {colors['foreground']}; caret-color: {colors['foreground']}; text-shadow: none;
        }}
        .drawer .panel-title {{ color: {mix('foreground', 'accent', .25)}; text-shadow: none; }}
        .hub-nav entry {{ min-height: 26px; padding: 3px 8px; }}
        .hub-nav button.hub-current {{ background: {button_selected}; }}
        .drawer notebook, .drawer notebook > stack, .drawer viewport {{ background: transparent; }}
        .drawer {{ background: {gradient_css(palette, opacity=.95)}; border: 1px solid {rgba('accent', .42)};
                   border-radius: 10px; box-shadow: inset 0 1px 0 {rgba('foreground', .09)}; }}
        popover, menu {{ background: {panel_background}; color: {colors['foreground']}; }}
        menu.rail-context {{ border: 1px solid {colors['border']}; }}
        menu menuitem, menu menuitem label, menu.rail-context menuitem label,
        popover modelbutton, popover label {{
            color: {colors['foreground']}; text-shadow: none;
        }}
        menu menuitem:not(:disabled), popover modelbutton:not(:disabled) {{ background: {button_normal}; border-radius: 8px; }}
        menu menuitem:hover, popover modelbutton:hover {{ background: {button_hover}; }}
        button:disabled {{ background: transparent; border-color: transparent; }}
        .wallpaper-file-chooser .path-bar button {{
            background: {button_normal}; box-shadow: none;
        }}
        .wallpaper-file-chooser .path-bar button:hover {{ background: {button_hover}; }}
        popover {{ padding: 8px; }}
        menu menuitem {{ padding: 6px 12px; }}
        menu menuitem, popover modelbutton {{ margin: 3px; }}
        .drawer spinbutton > button {{ margin-left: 7px; }}
        .drawer spinbutton > entry, .drawer spinbutton > button {{ min-height: 22px; padding-top: 2px; padding-bottom: 2px; }}
        scale.horizontal {{ padding-top: 4px; padding-bottom: 4px; }}
        scale.horizontal:disabled {{ opacity: .4; }}
        scale.horizontal trough {{ min-height: 5px; background: {rgba('foreground', .18)}; border-radius: 5px; }}
        scale.horizontal highlight {{ background: {colors['accent']}; border-radius: 5px; }}
        scale.horizontal slider {{ min-height: 12px; min-width: 12px; margin: -5px;
            border-radius: 50%; background: {colors['accent']}; border: 1px solid {rgba('foreground', .45)}; }}
        scrollbar slider {{ min-width: 5px; min-height: 20px; background: {colors['border']}; border-radius: 3px; }}
        '''
        if style['radius'] is not None:
            css += f'''
            .drawer {{ border-radius: {style['radius']}px; }}
            button:not(.rail-tile):not(.rail-workspace) {{ border-radius: {style['button']}px; }}
            .card {{ border-left: {style['edge']}px solid {colors['accent']}; }}
            '''
            if style['name'] == 'Minimal':
                css += '.card { border: none; } .card-title { text-shadow: none; }'
            elif style['name'] == 'Glass':
                css += '.card { border-color: ' + rgba('accent', .48) + '; }'
        overrides = self.deck_preferences.get('card_colors', {})
        opacities = self.deck_preferences.get('card_opacity', {})
        title_color = mix('accent', 'foreground', .22)
        for key in CARDS:
            value = overrides.get(key, colors['layout_card'])
            opacity = opacities.get(key, layout_opacity) if appearance['card_glass'] else 1
            selector = f'.card-{key}'
            css += f"\n{selector} {{ background: {rgba(value, opacity)}; }}"
            surface = blend_colors(colors['background'], value, opacity)
            css += self.surface_text_css(selector, surface, colors, title_color,
                                         metric_colors, light, appearance['text_colour'])
        rail_stops = surface_stops(palette, rail_base)
        midpoint = blend_colors(rail_stops['left'], rail_stops['right'], .5)
        rail_surface = blend_colors(colors['background'], midpoint, rail_opacity)
        css += self.surface_text_css('.rail', rail_surface, colors, title_color,
                                     metric_colors, light, appearance['text_colour'])
        if light:
            # The selected button has its own light fill, separate from the rail background.
            css += f"\n.rail button.rail-workspace-current label {{ color: {colors['foreground']}; }}"
        # Reserve the full accent for interaction.
        ink = buttons['activeInk']
        for state in (':hover', ':active', ':checked', ':selected', '.hub-current',
                      '.picker-current', '.calendar-selected', '.process-selected', '.rail-workspace-current'):
            css += f'''
            button{state}:not(.dashboard-reset), button{state}:not(.dashboard-reset) label,
            button{state}:not(.dashboard-reset) image {{
                color: {ink}; text-shadow: none; -gtk-icon-shadow: none;
            }}
            '''
        css += f'''
        button:not(.rail-tile):not(.rail-workspace):not(.dashboard-reset) {{ border-radius: 999px; }}
        .drawer button:checked, .drawer button:hover, .header-controls button:hover {{
            background: {button_hover}; border-color: transparent;
        }}
        menu menuitem:hover, menu menuitem:hover label, popover modelbutton:hover label {{
            color: {ink}; text-shadow: none;
        }}
        '''
        if self.rail_sleek:
            normal = readable_color(colors['foreground'], rail_surface)
            highlight = blend_colors(normal, buttons['activeInk'], tile_opacity)
            hover = active = rgba(palette['accent'], tile_opacity)
            css += f'''
            .rail button.rail-tile, .rail button.rail-workspace {{
                background: {rgba(normal, .07 * tile_opacity)}; border-color: transparent; border-radius: 999px;
                transition: background-color 250ms ease-out, opacity 250ms ease-out;
            }}
            .rail button.rail-tile {{ border-radius: {appearance['app_tile_radius']}px; }}
            .rail button.rail-workspace {{
                border-color: {rgba(normal, .68)}; box-shadow: none;
            }}
            .rail button.rail-workspace-empty:not(:hover) {{ opacity: .52; }}
            .rail button.rail-tile image, .rail button.rail-tile .app-name,
            .rail button.rail-workspace label {{ color: {normal}; text-shadow: none; }}
            .rail button.rail-tile:hover, .rail button.rail-workspace:hover {{
                background: {hover}; border-color: {palette['accent']};
            }}
            .rail button.rail-tile.rail-icon-hovered {{ background: {rgba(palette['start'], tile_opacity * .84)}; }}
            .rail button.rail-tile:active, .rail button.rail-tile.rail-icon-activated,
            .rail button.rail-workspace-current {{
                background: {active}; border-color: {palette['accent']};
            }}
            .rail button.rail-workspace-current label, .rail button.rail-workspace:hover label,
            .rail button.rail-tile:hover image, .rail button.rail-tile:hover .app-name,
            .rail button.rail-tile.rail-icon-activated image {{
                color: {highlight}; text-shadow: none; -gtk-icon-shadow: none;
            }}
            '''
        if radius is not None:
            css += f'.drawer, menu, popover {{ border-radius: {radius}px; }}'
        self.apply_dashboard_size()
        self.provider.load_from_data(css.encode())
        if self.tint_window is not None:
            self.tint_window.queue_draw()
        if hasattr(self, 'dashboard_rail'):
            self.dashboard_rail.rail.queue_draw()
        self.sync_theme_controls(mode)
        self.apply_clock_layout()
        self.surface.set_spacing(round(appearance['spacing']*zoom))
        self.dashboard_content.set_spacing(round(appearance['spacing']*zoom))
        self.main.set_spacing(round(appearance['spacing']*zoom))
        self.main.set_margin_start(appearance['card_margin_left'])
        self.main.set_margin_end(appearance['card_margin_right'])
        if hasattr(self, 'dashboard_rail'):
            self.position_app_rail()
        self.theme=colors
        if hasattr(self, 'dashboard_rail'):
            self.render_app_rail()
        if hasattr(self,'cards'):
            for card in self.cards.values(): card.queue_draw()

    def create_rail_surface(self, namespace, layer):
        window = Gtk.Window()
        window.set_app_paintable(True)
        visual = window.get_screen().get_rgba_visual()
        if visual:
            window.set_visual(visual)
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_namespace(window, namespace)
        GtkLayerShell.set_monitor(window, self.monitor)
        GtkLayerShell.set_layer(window, layer)
        GtkLayerShell.set_exclusive_zone(window, 0)
        return window

    @staticmethod
    def surface_text_css(scope, surface, colors, title, metrics, light, text_colour):
        manual = {'dark': '#202a3b', 'light': '#f7f9ff'}.get(text_colour)

        def foreground(preferred):
            return manual or readable_color(preferred, surface)

        text = foreground(colors['foreground'])
        muted = foreground(colors['muted'])
        title_text = foreground(title)
        accent = foreground(colors['accent'])
        no_shadow = text_colour == 'dark' or (manual is None and relative_luminance(surface) > .18)
        rules = [
            f"{scope} label, {scope} textview text, {scope} treeview {{ color: {text}; }}",
            f"{scope} label.muted, {scope} label.freshness, {scope} treeview header button {{ color: {muted}; }}",
            f"{scope} label.card-title {{ color: {title_text};"
            + (" text-shadow: none;" if no_shadow else "") + " }",
            f"{scope} label.heading {{ color: {accent}; }}",
            # Standard buttons have their own theme-coloured surface.
            f"{scope} button label {{ color: {text}; }}",
            f"{scope} button.calendar-day label, {scope} button.process-row label,"
            f" {scope} button.rail-workspace label {{ color: {text}; }}",
        ]
        status = {
            'warning': '#8b3a19' if light else '#f3a580',
            'weather-high': '#835300' if light else '#fbbf24',
        }
        status.update({f'metric-{metric}': '#{:02x}{:02x}{:02x}'.format(*(round(c*255) for c in rgb))
                       for metric, rgb in metrics.items()})
        rules.extend(f"{scope} label.{style} {{ color: {foreground(preferred)}; }}"
                     for style, preferred in status.items())
        return '\n' + '\n'.join(rules)

    def rail_stops(self, stops):
        # Continue from the colour at the bar's touching corner.
        reverse = self.joined_side and (self.joined_side == 'right' or self.quicklauncher_palette['vertical'])
        return stops[::-1] if reverse else stops

    def draw_rail_edge(self, widget, cr):
        if not self.rail_edge_alpha:
            return False
        width, height = widget.get_allocated_width(), widget.get_allocated_height()
        if min(width, height) < 2:
            return False
        palette = self.quicklauncher_palette
        gradient = cairo.LinearGradient(0, 0, 0, height) if self.joined_side or palette['vertical'] else cairo.LinearGradient(0, 0, width, 0)
        stops = self.rail_stops(palette['stops'])
        for i, color in enumerate(stops):
            gradient.add_color_stop_rgba(i / (len(stops) - 1), *(v / 255 for v in rgb_channels(color)), self.rail_edge_alpha)
        cr.save()
        radius = max(0, min(self.rail_radius, width / 2, height / 2) - .5)
        if self.rail_side and not self.rail_radius:
            inner = width - .5 if self.rail_side == 'left' else .5
            cr.move_to(inner, self.rail_shoulder if self.joined_side else 0)
            cr.line_to(inner, height)
        elif self.joined_side:
            shoulder = self.rail_shoulder
            cr.move_to(.5, shoulder if self.joined_side == 'right' else 0)
            cr.arc_negative(.5 + radius, height - .5 - radius, radius, math.pi, math.pi / 2)
            cr.arc_negative(width - .5 - radius, height - .5 - radius, radius, math.pi / 2, 0)
            cr.line_to(width - .5, shoulder if self.joined_side == 'left' else 0)
        else:
            rounded_path(cr, .5, .5, width - 1, height - 1, radius)
        cr.set_source(gradient)
        cr.set_line_width(1)
        cr.stroke()
        cr.restore()
        return False

    @staticmethod
    def draw_launcher_icon(image, cr):
        pixbuf = image.get_pixbuf()
        if pixbuf is None:
            return False
        cr.save()
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, (image.get_allocated_width() - pixbuf.get_width()) // 2,
                                    (image.get_allocated_height() - pixbuf.get_height()) // 2)
        mask = cr.get_source()
        context = image.get_style_context()
        Gdk.cairo_set_source_rgba(cr, context.get_color(context.get_state()))
        cr.mask(mask)
        cr.restore()
        return True

    def create_app_rail(self):
        view = AppRailView()
        view.rail = Gtk.EventBox()
        view.rail.set_size_request(94, -1)
        view.rail.get_style_context().add_class('rail')
        view.rail.connect('draw', self.draw_wallpaper_rail)
        view.rail.connect_after('draw', self.draw_rail_edge)
        for signal in ('map', 'unmap', 'size-allocate'):
            view.rail.connect_after(signal, self.publish_rail_geometry)
        view.rail_layout = box(True, 6)
        view.rail_layout.set_border_width(8)
        view.rail.add(view.rail_layout)
        view.workspace_strip = box(True, 4)
        view.workspace_buttons = box(True, 5)
        view.workspace_scroll = scroll(view.workspace_buttons)
        view.workspace_scroll.set_propagate_natural_height(True)
        view.workspace_strip.pack_start(view.workspace_scroll, False, False, 0)
        view.workspace_divider = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        view.workspace_divider.set_no_show_all(True)
        view.workspace_strip.pack_start(view.workspace_divider, False, False, 0)
        view.workspace_strip.set_no_show_all(True)
        view.rail_layout.pack_start(view.workspace_strip, False, False, 0)
        view.rail_body = box(True, 7)
        view.rail_scroll = scroll(view.rail_body)
        view.rail_layout.pack_start(view.rail_scroll, True, True, 0)
        view.rail_targets = {}
        view.rail_drag_target = None
        view.rail_dragging = False
        context = Gtk.GestureMultiPress.new(view.rail)
        context.set_button(3)
        context.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        context.connect('pressed', lambda *args: self.app_rail_context_menu(view, *args))
        view.rail_context_gesture = context
        view.drag_targets = [Gtk.TargetEntry.new('application/x-poedeck-rail-pin', Gtk.TargetFlags.SAME_APP, 0)]
        view.rail.drag_dest_set(Gtk.DestDefaults(0), view.drag_targets, Gdk.DragAction.MOVE)
        view.rail.connect('drag-motion', lambda _widget, context, x, y, time:
                          self.rail_drag_motion(view, context, x, y, time))
        view.rail.connect('drag-drop', lambda _widget, context, x, y, time:
                          self.drop_rail_pin(view, context, x, y, time))
        view.rail.connect('drag-leave', lambda *_: self.highlight_rail_target(view, None))
        view.rail.show_all()
        view.rail.set_no_show_all(True)
        return view

    def rail_blur_enabled(self):
        return (self.tint_window is not None and self.rail_blur
                and quicklauncher.is_hyprland())

    def release_blur_override(self):
        try:
            quicklauncher.release_blur_override(self.root)
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print(f'Could not release old blur override: {error}', file=sys.stderr)

    def prepare_layer_blur(self, surface):
        try:
            quicklauncher.ensure_layer_blur(surface)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(f'Could not enable {surface} blur: {error}', file=sys.stderr)
            GLib.idle_add(self.message, f'Hyprland could not enable {surface} blur.')

    def corner_radius(self, height):
        # A quarter-circle protrudes (1 - 1/sqrt(2)) * radius along each
        # diagonal axis. Twice the smaller gap leaves room for the 1px stroke.
        gap = getattr(self, 'app_lists', {}).get('cornerGaps', {}).get(self.rail_side, 0)
        radius = getattr(self, 'system_radius', None)
        return min(24 if radius is None else radius, height // 2, 2 * gap)

    def publish_rail_geometry(self, rail, *_):
        # Snapshot GTK state on the main thread for the socket reader.
        side = getattr(self, 'rail_side', None)
        self.rail_join = (dict(side=side, monitor=self.display_key, width=rail.get_allocated_width(),
                               shoulder=self.rail_shoulder)
                          if side and rail.get_mapped() else {})

    def set_bar_revealed(self, visible):
        if getattr(self, 'bar_revealed', False) != visible:
            self.bar_revealed = visible
            self.apply_appearance()

    def position_app_rail(self):
        appearance = self.deck_preferences['appearance']
        bottom = appearance['app_rail_position'] == 'bottom'
        position = appearance['app_rail_position']
        slot = self.bottom_rail_slot
        view = self.dashboard_rail
        show_rail = appearance['show_recent_apps']
        blur = self.rail_blur_enabled()
        # An embedded rail cannot be blurred without blurring the whole dashboard.
        standalone = bool(self.tint_window is not None and show_rail and (appearance['app_rail_standalone'] or blur or self.rail_side))
        shared_glass = bool(self.joined_side and not self.gradient_settings[4]
                            and quicklauncher.is_hyprland())
        namespace = 'poedeck-app-rail-blur' if blur and not shared_glass else 'poedeck-app-rail'
        # Never remap a full-height side surface with bottom anchors. Its old
        # size and pending configure can race the first horizontal configure.
        if standalone and (self.rail_window is None or view.position != position
                           or GtkLayerShell.get_namespace(self.rail_window) != namespace):
            if self.rail_window is not None:
                self.rail_window.hide()
                self.rail_window.remove(view.rail)
                self.rail_window.destroy()
                view.position = None
            if blur:
                threading.Thread(target=self.prepare_layer_blur, args=('rail',), daemon=True, name='poedeck-rail-blur').start()
            self.rail_window = self.create_rail_surface(namespace, GtkLayerShell.Layer.TOP)
            GtkLayerShell.auto_exclusive_zone_enable(self.rail_window)
        parent = self.rail_window if standalone else slot if bottom else self.main
        previous = view.rail.get_parent()
        if previous is not parent:
            if previous is not None:
                previous.remove(view.rail)
            if parent is self.main:
                parent.pack_start(view.rail, False, False, 0)
            else:
                parent.add(view.rail)
        if not standalone and self.rail_window is not None:
            self.rail_window.destroy()
            self.rail_window = None
            view.position = None

        self.main.set_orientation(Gtk.Orientation.VERTICAL if bottom else Gtk.Orientation.HORIZONTAL)
        side_rail = not bottom and show_rail
        left_rail = side_rail and position == 'left'
        left_margin = max(0, 24 - appearance['card_margin_left'])
        right_margin = max(0, 24 - appearance['card_margin_right'])
        self.header.set_margin_start(0 if left_rail else left_margin)
        self.header.set_margin_end(0 if side_rail and not left_rail else right_margin)
        self.toolbar.set_margin_end(self.header.get_margin_end())
        self.control_row.set_margin_start(0 if left_rail else left_margin)
        self.rail_side_space.set_visible(standalone and not bottom)
        if side_rail:
            rail_or_space = self.rail_side_space if standalone else view.rail
            self.main.reorder_child(rail_or_space, 0 if left_rail else -1)
        bottom_rail = bottom and show_rail
        bottom_margin = appearance['card_margin_bottom']
        self.main.set_margin_bottom(0 if bottom_rail or side_rail else bottom_margin)
        self.board_view.set_margin_bottom(bottom_margin if bottom_rail or side_rail else 0)
        slot.set_visible(bottom_rail)
        self.configure_app_rail(view)
        if standalone:
            window = self.rail_window
            if view.position != position:
                # Set every anchor before mapping the fresh layer surface.
                edge = GtkLayerShell.Edge
                anchors = {
                    edge.TOP: not bottom, edge.BOTTOM: True,
                    edge.LEFT: position == 'left', edge.RIGHT: position == 'right',
                }
                for side, anchored in anchors.items():
                    GtkLayerShell.set_anchor(window, side, anchored)
                view.position = position
            if not bottom:
                width = view.rail.get_size_request().width
                self.set_side_rail_space(width)
                window.resize(width, 1)
            GtkLayerShell.set_margin(window, GtkLayerShell.Edge.TOP, self.rail_offset)
            window.set_visible(appearance['app_rail_standalone'] or self.visible)
        self.publish_rail_geometry(view.rail)

    def set_side_rail_space(self, width):
        appearance = self.deck_preferences['appearance']
        margin = appearance['card_margin_left' if appearance['app_rail_position'] == 'left'
                            else 'card_margin_right']
        inset = GtkLayerShell.get_margin(self.window, GtkLayerShell.Edge.LEFT)
        self.rail_side_space.set_size_request(max(0, width - margin - inset), -1)

    def reserve_side_rail_space(self, rail, bounds):
        if self.rail_side_space.get_visible() and rail.get_parent() is self.rail_window:
            self.set_side_rail_space(bounds.width)

    @staticmethod
    def set_layer_input(window, enabled):
        # Apply to the realized native window, including after a layer remap.
        window.input_shape_combine_region(None if enabled else cairo.Region())
        native = window.get_window()
        if native is not None:
            native.set_pass_through(not enabled)
        window.queue_draw()

    def configure_app_rail(self, view):
        appearance = self.deck_preferences['appearance']
        bottom = appearance['app_rail_position'] == 'bottom'
        axis = Gtk.Orientation.HORIZONTAL if bottom else Gtk.Orientation.VERTICAL
        standalone = self.rail_window is not None and view.rail.get_parent() is self.rail_window
        slot = self.bottom_rail_slot
        compact = bottom and appearance['app_rail_bottom_height'] < APP_RAIL_COMPACT_HEIGHT
        # Only change spacing along the rail. Cross-axis padding determines
        # the maximum icon size and must stay independent of density.
        step = {'compact': -1, 'spacious': 1}.get(self.rail_density, 0)
        view.rail_body.set_spacing(7 + 3 * step)
        view.workspace_buttons.set_spacing(5 + 2 * step)
        view.rail_layout.set_spacing(6 + 2 * step)
        inset = 3 if compact else 8
        view.rail_layout.set_border_width(0)
        view.rail_scroll.set_margin_start(0 if bottom else 3)
        view.rail_scroll.set_margin_end(0 if bottom else 3)
        # Paint to the screen edges while keeping the existing icon positions.
        edge_padding = 8 if standalone and not bottom else 0
        rail_side = appearance['app_rail_position']
        view.rail_layout.set_margin_start(inset if bottom else edge_padding * (rail_side == 'left'))
        view.rail_layout.set_margin_end(inset if bottom else edge_padding * (rail_side == 'right'))
        view.rail_layout.set_margin_top(0 if compact else inset)
        view.rail_layout.set_margin_bottom(4 if bottom else inset + edge_padding)
        style = view.rail.get_style_context()
        if compact:
            style.add_class('rail-compact')
        else:
            style.remove_class('rail-compact')
        view.rail_body.set_orientation(axis)
        view.rail_scroll.set_policy(Gtk.PolicyType.AUTOMATIC if bottom else Gtk.PolicyType.NEVER,
                                    Gtk.PolicyType.NEVER if bottom else Gtk.PolicyType.AUTOMATIC)
        alignment = {'start': Gtk.Align.START, 'center': Gtk.Align.CENTER,
                     'end': Gtk.Align.END}[appearance['app_rail_alignment']]
        view.rail_body.set_halign(alignment if bottom else Gtk.Align.FILL)
        view.rail_body.set_valign(Gtk.Align.END if bottom else alignment)
        self.arrange_rail_contents(view)
        zoom = appearance['scale']
        width = round(appearance['app_rail_width'] * zoom)
        workspace_inset = 0 if bottom else max(0, min(8, (width - 48) // 2))
        view.workspace_strip.set_margin_start(workspace_inset)
        view.workspace_strip.set_margin_end(workspace_inset)
        if bottom:
            width_percent = appearance['app_rail_bottom_width']
            if not standalone and slot.width_percent != width_percent:
                slot.width_percent = width_percent
                slot.queue_allocate()
            width = round(self.monitor.get_geometry().width * width_percent / 100) if standalone else -1
        if not bottom:
            view.rail.set_size_request(width + edge_padding, -1)
        else:
            self.fit_bottom_rail(view, width)
        view.rail.set_visible(appearance['show_recent_apps'])

    @staticmethod
    def bottom_rail_content_height(view):
        style = view.rail.get_style_context()
        border = style.get_border(style.get_state())
        insets = border.top + border.bottom + view.rail_layout.get_margin_top() + view.rail_layout.get_margin_bottom()
        app_height = view.rail_body.get_preferred_height().minimum_height
        workspace_height = (view.workspace_strip.get_preferred_height().minimum_height
                            if view.workspace_strip.get_visible() else 0)
        return max(app_height, workspace_height) + insets

    def fit_bottom_rail(self, view, width=None):
        appearance = self.deck_preferences['appearance']
        requested = round(appearance['app_rail_bottom_height'] * appearance['scale'])
        height = max(requested, self.bottom_rail_content_height(view))
        standalone = self.rail_window is not None and view.rail.get_parent() is self.rail_window
        inset = GtkLayerShell.get_margin(self.window, GtkLayerShell.Edge.BOTTOM) if standalone else 0
        reserved = max(0, height - inset)
        if self.bottom_rail_slot.get_size_request().height != reserved:
            self.bottom_rail_slot.set_size_request(-1, reserved)
        if width is None:
            width = view.rail.get_size_request().width if standalone else -1
        size = view.rail.get_size_request()
        if (size.width, size.height) != (width, height if standalone else -1):
            view.rail.set_size_request(width, height if standalone else -1)
            if standalone:
                self.rail_window.resize(width, height)

    def sync_quicklauncher(self):
        if getattr(self, 'switching_bar', False):
            return
        self.sync_native_desktop()
        process = self.quicklauncher_process
        if process is not None and process.poll() is None:
            if quicklauncher.available(self.root):
                return
            process.terminate()
            self.quicklauncher_process = None
            self.bar_revealed = False
            self.apply_dashboard_size()
            return
        try:
            process = quicklauncher.start(self.root, getattr(self, 'quicklauncher_palette', None))
        except OSError as exc:
            print(f'Could not start PoeDeck Quicklauncher: {exc}', file=sys.stderr)
            return
        self.quicklauncher_process = process
        self.bar_revealed = False
        if process is not None:
            self.children.append(process)
        self.apply_dashboard_size()

    def sync_native_desktop(self):
        process = self.native_desktop_process
        running = process is not None and process.poll() is None
        # Changing only the bar must not tear down an active wallpaper or notification service.
        override = quicklauncher.read_settings(self.root / 'bar-preferences.json').get('barProvider')
        wanted = bool(os.environ.get('WAYLAND_DISPLAY') and
                      (quicklauncher.uses_native(self.root) or override == 'native'
                       or (running and override == 'ml4w')))
        if running and not wanted:
            process.terminate()
        elif wanted and not running:
            try:
                self.native_desktop_process = subprocess.Popen(
                    [sys.executable, str(self.root / 'scripts/native_desktop.py')],
                    stdin=subprocess.DEVNULL, start_new_session=True)
                self.children.append(self.native_desktop_process)
            except OSError as error:
                print(f'Could not start PoeDeck desktop services: {error}', file=sys.stderr)

    def suspend_dashboard_popups(self):
        # Wayland popups have their own surfaces and input grabs. Hiding the
        # dashboard by opacity alone leaves those surfaces on every workspace.
        def collect(widget):
            if not widget.get_mapped():
                return
            if isinstance(widget, Gtk.MenuButton):
                popup = widget.get_popover()
                if popup is not None and popup.get_visible():
                    self.workspace_popups.append(widget)
                    collect(popup)
            elif isinstance(widget, Gtk.ComboBox):
                if widget.props.popup_shown:
                    self.workspace_popups.append(widget)
            elif isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    collect(child)

        collect(self.window)
        for widget in reversed(self.workspace_popups):
            if isinstance(widget, Gtk.MenuButton):
                widget.get_popover().hide()
            else:
                widget.popdown()

    def restore_dashboard_popups(self):
        for widget in self.workspace_popups:
            # Settings or cards may have been rebuilt while off the dashboard.
            if not widget.get_mapped() or not widget.is_sensitive() or widget.get_toplevel() != self.window:
                continue
            if isinstance(widget, Gtk.MenuButton):
                widget.set_active(True)
            else:
                widget.popup()
        self.workspace_popups.clear()

    def sync_dashboard_visibility(self):
        if self.closing:
            return False
        disabled = not (self.preview_window or self.smoke) and (self.root / 'disabled').exists()
        saved = self.settings.deck_preferences['appearance']
        if disabled and not (quicklauncher.available(self.root) or
                             (self.tint_window is not None and saved['show_recent_apps'] and saved['app_rail_standalone'])):
            self.quit()
            return False
        was_visible = self.visible
        self.visible = not disabled and (self.home_visible or self.preview_window or self.smoke)
        if was_visible and not self.visible:
            self.suspend_dashboard_popups()
        if disabled:
            self.workspace_popups.clear()
        self.set_surface_visible(self.visible, keep_mapped=not disabled)
        if self.visible and not was_visible:
            self.restore_dashboard_popups()
        if self.rail_window is not None:
            self.rail_window.set_visible(self.deck_preferences['appearance']['app_rail_standalone'] or self.visible)
        if self.visible and self.rail_favourites_window is not None:
            self.rail_favourites_window.hide()
        if disabled != getattr(self, 'dashboard_disabled', None):
            self.dashboard_disabled = disabled
            self.render_app_rail()
        return False

    def begin_drawer_drag(self, gesture, x, y, handle, close):
        def contains(widget):
            point = gesture.get_widget().translate_coordinates(widget, round(x), round(y))
            return (point and 0 <= point[0] < widget.get_allocated_width()
                    and 0 <= point[1] < widget.get_allocated_height())

        if not contains(handle) or contains(close):
            self.drawer_drag_origin = None
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        host = self.drawer.get_parent()
        if host is self.rail_settings_window:
            bounds = self.monitor.get_geometry()
            width, height = host.get_size()
            left, top = self.drawer_position or ((bounds.width - width) // 2, (bounds.height - height) // 2)
        else:
            point = self.drawer.translate_coordinates(host, 0, 0)
            if point is None:
                self.drawer_drag_origin = None
                return
            padding = self.drawer.get_border_width()
            left, top = point[0] - padding, point[1] - padding
            width = self.drawer.get_allocated_width() + 2 * padding
            height = self.drawer.get_allocated_height() + 2 * padding
        self.drawer_drag_origin = left, top, width, height

    def move_drawer(self, _gesture, dx, dy, *, released=False):
        if self.drawer_drag_origin is None:
            return
        left, top, width, height = self.drawer_drag_origin
        host = self.drawer.get_parent()
        rail_host = host is self.rail_settings_window
        if rail_host:
            # The pointer coordinates are relative to the rail window. Move it
            # after release, so reanchoring it cannot change the drag coordinates.
            if not released:
                return
            bounds = self.monitor.get_geometry()
            available_width, available_height = bounds.width, bounds.height
        else:
            available_width = host.get_allocated_width()
            available_height = host.get_allocated_height()
        x = max(0, min(available_width - width, left + round(dx)))
        y = max(0, min(available_height - height, top + round(dy)))
        if rail_host:
            for edge, margin in ((GtkLayerShell.Edge.LEFT, x), (GtkLayerShell.Edge.TOP, y)):
                GtkLayerShell.set_anchor(host, edge, True)
                GtkLayerShell.set_margin(host, edge, margin)
        else:
            self.drawer.set_halign(Gtk.Align.START)
            self.drawer.set_valign(Gtk.Align.START)
            self.drawer.set_margin_start(x)
            self.drawer.set_margin_top(y)
        self.drawer_position = (x, y)

    def end_drawer_drag(self, gesture, dx, dy):
        self.move_drawer(gesture, dx, dy, released=True)
        self.drawer_drag_origin = None

    def hub_input_region(self, drawer, *_):
        # Only the visible panel receives input. Its parent stays stationary so
        # gesture offsets remain relative to the same origin throughout a drag.
        if self.hub_canvas is None or drawer.get_parent() is not self.hub_canvas:
            return
        point = drawer.translate_coordinates(self.hub_canvas, 0, 0)
        if point is None:
            return
        region = cairo.Region(cairo.RectangleInt(*point, drawer.get_allocated_width(),
                                                 drawer.get_allocated_height()))
        self.hub_layer.input_shape_combine_region(region)

    def hub_layer_host(self):
        if self.hub_layer is None:
            layer = self.create_rail_surface('poedeck-control-hub', GtkLayerShell.Layer.TOP)
            GtkLayerShell.set_keyboard_mode(layer, GtkLayerShell.KeyboardMode.ON_DEMAND)
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                         GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(layer, edge, True)
            layer.set_title('PoeDeck Control Hub')
            layer.connect('key-press-event', self.key_press)
            layer.connect('delete-event', lambda *_: self.close_panel() or True)
            layer.input_shape_combine_region(cairo.Region())
            layer.connect('map', lambda *_: self.hub_input_region(self.drawer))
            canvas = Gtk.Overlay()
            canvas.add(Gtk.Box())
            # A move may relocate the overlay window without resizing its child.
            canvas.connect_after('size-allocate', lambda *_: self.hub_input_region(self.drawer))
            layer.add(canvas)
            canvas.show_all()
            self.hub_layer, self.hub_canvas = layer, canvas
        if self.drawer.get_parent() is not self.hub_canvas:
            if self.drawer.get_parent() is self.rail_settings_window:
                self.rail_settings_window.hide()
            self.drawer.get_parent().remove(self.drawer)
            self.drawer.set_halign(Gtk.Align.CENTER)
            self.drawer.set_valign(Gtk.Align.CENTER)
            self.drawer.set_margin_start(0)
            self.drawer.set_margin_top(0)
            self.hub_canvas.add_overlay(self.drawer)
        return self.hub_layer

    def drawer_visibility_changed(self, *_):
        if self.hub_layer is not None and self.drawer.get_parent() is self.hub_canvas:
            self.hub_layer.set_visible(self.drawer.get_visible())
            if not self.drawer.get_visible():
                self.hub_canvas.remove(self.drawer)
                self.overlay.add_overlay(self.drawer)
        if not self.drawer.get_visible() and self.hub_active:
            self.hub_active = False
            self.hub_workspace = None
            if not self.transaction:
                self.release_hub_bar()
        if not self.drawer.get_visible() and self.close_wallpaper_picker is not None:
            self.close_wallpaper_picker()
        self.update_process_highlight()
        if self.hub_native_window is not None and self.drawer.get_parent() is self.hub_native_window:
            self.hub_native_window.set_visible(self.drawer.get_visible())
            if not self.drawer.get_visible():
                self.hub_native_window.remove(self.drawer)
                self.overlay.add_overlay(self.drawer)
        if self.rail_settings_window is not None and self.drawer.get_parent() is self.rail_settings_window:
            self.rail_settings_window.set_visible(self.drawer.get_visible())
            if not self.drawer.get_visible():
                for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.TOP):
                    GtkLayerShell.set_anchor(self.rail_settings_window, edge, False)
                    GtkLayerShell.set_margin(self.rail_settings_window, edge, 0)
                self.rail_settings_window.remove(self.drawer)
                self.overlay.add_overlay(self.drawer)
        if not self.drawer.get_visible():
            self.drawer_position = None
            self.drawer_drag_origin = None
            self.drawer.set_margin_start(0)
            self.drawer.set_margin_top(0)
            self.drawer.set_halign(Gtk.Align.CENTER)
            self.drawer.set_valign(Gtk.Align.CENTER)

    def drawer_host(self):
        if self.hub_active and self.tint_window is None and not (self.preview_window or self.smoke):
            # A regular GTK toplevel follows the window manager's placement on X11.
            if self.hub_native_window is None:
                host = Gtk.Window(title='PoeDeck Control Hub')
                bounds = self.monitor.get_workarea()
                host.set_default_size(min(1080, bounds.width - 48), min(780, bounds.height - 72))
                host.set_position(Gtk.WindowPosition.CENTER)
                host.connect('key-press-event', self.key_press)
                host.connect('delete-event', lambda *_: self.close_panel() or True)
                self.hub_native_window = host
            if self.drawer.get_parent() is self.overlay:
                self.overlay.remove(self.drawer)
                self.drawer.set_halign(Gtk.Align.FILL)
                self.drawer.set_valign(Gtk.Align.FILL)
                self.hub_native_window.add(self.drawer)
            return self.hub_native_window
        if self.hub_active and self.tint_window is not None:
            return self.hub_layer_host()
        if not self.visible and self.tint_window is not None:
            if self.rail_settings_window is None:
                host = self.create_rail_surface('poedeck-app-rail-settings', GtkLayerShell.Layer.TOP)
                GtkLayerShell.set_keyboard_mode(host, GtkLayerShell.KeyboardMode.ON_DEMAND)
                host.set_title('PoeDeck Control Hub')
                host.connect('key-press-event', self.key_press)
                host.connect('delete-event', lambda *_: self.close_panel() or True)
                self.rail_settings_window = host
            if self.drawer.get_parent() is not self.rail_settings_window:
                self.overlay.remove(self.drawer)
                self.drawer.set_halign(Gtk.Align.FILL)
                self.drawer.set_valign(Gtk.Align.FILL)
                self.rail_settings_window.add(self.drawer)
                if self.drawer.get_visible():
                    self.rail_settings_window.show()
            return self.rail_settings_window
        if self.rail_settings_window is not None and self.drawer.get_parent() is self.rail_settings_window:
            self.rail_settings_window.hide()
            self.rail_settings_window.remove(self.drawer)
            self.drawer.set_halign(Gtk.Align.CENTER)
            self.drawer.set_valign(Gtk.Align.CENTER)
            self.overlay.add_overlay(self.drawer)
        return self.window

    def native_bar_height(self):
        panel = getattr(self, 'quicklauncher_process', None)
        if panel is None or panel.poll() is not None:
            return 0
        if 'waybar' in Path(panel.args[0]).name:
            return quicklauncher.HEIGHT
        prefs = quicklauncher.effective_bar_preferences(self.root)
        return 0 if prefs['autoHide'] else prefs['height']

    def apply_dashboard_size(self):
        if self.tint_window is None: return
        bounds=self.monitor.get_geometry()
        appearance=self.deck_preferences['appearance']
        horizontal=round(bounds.width*(1-appearance.get('dashboard_width',100)/100)/2)
        vertical=round(bounds.height*(1-appearance.get('dashboard_height',100)/100)/2)
        bar_height = self.native_bar_height()
        for edge in (GtkLayerShell.Edge.LEFT,GtkLayerShell.Edge.RIGHT):
            for window in (self.window,self.tint_window):
                GtkLayerShell.set_margin(window,edge,horizontal)
        # Only the interactive surface needs clearance below the bar.
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.TOP, vertical + bar_height)
        GtkLayerShell.set_margin(self.tint_window, GtkLayerShell.Edge.TOP, 0 if bar_height else vertical)
        for window in (self.window, self.tint_window):
            GtkLayerShell.set_margin(window, GtkLayerShell.Edge.BOTTOM, vertical)

        if self.blur_window is not None:
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM, GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_margin(self.blur_window, edge, GtkLayerShell.get_margin(self.tint_window, edge))
            self.blur_window.queue_draw()

    def create_tint_surface(self, visual, *, blur=False):
        window=Gtk.Window()
        window.set_app_paintable(True)
        if visual: window.set_visual(visual)
        if blur:
            window.connect('draw', self.draw_blur_mask)
        else:
            self.style_tint(window)
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_namespace(window, 'poedeck-dashboard-blur' if blur else 'poedeck-tint')
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.BOTTOM if blur else GtkLayerShell.Layer.BACKGROUND)
        GtkLayerShell.set_monitor(window,self.monitor)
        GtkLayerShell.set_exclusive_zone(window,-1)
        for edge in (GtkLayerShell.Edge.TOP,GtkLayerShell.Edge.BOTTOM,GtkLayerShell.Edge.LEFT,GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(window,edge,True)
        window.connect('realize',lambda widget: widget.get_window().input_shape_combine_region(cairo.Region(),0,0))
        return window

    def style_tint(self, window):
        window.get_style_context().add_class('dashboard-tint')
        window.connect('draw',self.draw_tint)

    def set_surface_visible(self, visible, *, keep_mapped=False):
        if self.tint_window is None:
            self.window.set_visible(visible)
            return
        if not visible and (not keep_mapped or self.surface_visible is None):
            self.window.hide()
            self.tint_window.hide()
            if self.blur_window is not None:
                self.blur_window.hide()
            self.surface_visible = None
            return
        if visible == self.surface_visible:
            return

        # Keep the Wayland surfaces configured between workspace switches.
        # A transparent dashboard must also release pointer and keyboard input.
        GtkLayerShell.set_keyboard_mode(
            self.window, GtkLayerShell.KeyboardMode.ON_DEMAND if visible
            else GtkLayerShell.KeyboardMode.NONE)
        # Map the input-transparent blur mask below the interactive dashboard.
        for window in (self.tint_window, self.blur_window, self.window):
            if window is None:
                continue
            Gtk.Widget.set_opacity(window, 1.0 if visible else 0.0)
            window.show()
        if self.blur_window is not None:
            self.blur_window.queue_draw()
        self.set_layer_input(self.window, visible)
        self.surface_visible = visible

    def refresh_blur_mask(self, *_):
        if self.wallpaper_sample and self.tint_window and self.deck_preferences['appearance']['dashboard_blur'] == 'cards':
            self.tint_window.queue_draw()

    def draw_blur_mask(self, window, cr):
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        appearance = self.deck_preferences['appearance']
        radius = getattr(self, 'system_radius', None)
        if radius is not None:
            appearance = dict(appearance, card_radius=radius, workspace_radius=radius)
        # This layer exists only in Hyprland sessions. Its compositor controls
        # the actual strength and whether blur is enabled.
        mode = 'whole' if getattr(self, 'blur_window', None) is not None else appearance['dashboard_blur']
        if mode == 'off' or not self.visible:
            return True
        if getattr(self, 'wallpaper_sample', None):
            self.wallpaper_source(cr, 0, 0)
        else:
            # Hyprland ignores alpha <= .02. Keep this independent of card opacity.
            cr.set_source_rgba(0, 0, 0, .03)
        rounded_path(cr, 0, 0, window.get_allocated_width(), window.get_allocated_height(),
                     appearance['workspace_radius'])
        cr.clip()
        if mode == 'whole':
            cr.paint()
            return True
        top = 0
        if window is not self.window:
            top = (GtkLayerShell.get_margin(self.window, GtkLayerShell.Edge.TOP)
                   - GtkLayerShell.get_margin(window, GtkLayerShell.Edge.TOP))
        cr.translate(0, top)
        viewport = self.board_view.get_child()
        origin = viewport.translate_coordinates(self.window, 0, 0)
        if origin is None:
            return True
        cr.rectangle(*origin, viewport.get_allocated_width(), viewport.get_allocated_height())
        cr.clip()
        for card in self.cards.values():
            origin = card.translate_coordinates(self.window, 0, 0)
            if origin is None or not card.get_mapped():
                continue
            x, y = origin
            w, h = card.get_allocated_width(), card.get_allocated_height()
            rounded_path(cr, x, y, w, h, appearance['card_radius'])
        cr.fill()
        return True

    def load_wallpaper_sample(self, strength):
        # Downsample once and interpolate at paint time. No desktop screenshots.
        path = theme_manager.wallpaper(self.root) if strength else ''
        key = (path, strength)
        if key == getattr(self, 'sample_key', None):
            return
        self.sample_key = key
        self.wallpaper_sample = None
        if not path or not Path(path).is_file():
            return
        bounds = self.monitor.get_geometry()
        try:
            if getattr(self, 'sample_path', None) != path:
                self.sample_base = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 1280, 1280, True)
                self.sample_path = path
            image = self.sample_base
            scale = max(bounds.width / image.get_width(), bounds.height / image.get_height()) / (2 * strength)
            self.wallpaper_sample = image.scale_simple(max(2, round(image.get_width() * scale)),
                max(2, round(image.get_height() * scale)), GdkPixbuf.InterpType.BILINEAR)
            self.window.queue_draw()
        except GLib.Error as error:
            print(f'Cannot load blur wallpaper: {error}', file=sys.stderr)

    def wallpaper_source(self, cr, x, y):
        image = self.wallpaper_sample
        bounds = self.monitor.get_geometry()
        scale = max(bounds.width / image.get_width(), bounds.height / image.get_height())
        Gdk.cairo_set_source_pixbuf(cr, image, 0, 0)
        pattern = cr.get_source()
        pattern.set_extend(cairo.EXTEND_PAD)
        pattern.set_filter(cairo.FILTER_BILINEAR)
        matrix = pattern.get_matrix()
        matrix.translate((x + (scale * image.get_width() - bounds.width) / 2) / scale,
                         (y + (scale * image.get_height() - bounds.height) / 2) / scale)
        matrix.scale(1 / scale, 1 / scale)
        pattern.set_matrix(matrix)

    def draw_wallpaper_rail(self, widget, cr):
        # Hyprland supplies the same live backdrop blur as the top surface.
        # Painting a wallpaper snapshot here replaces that backdrop and makes
        # the side visibly different even with identical tint and opacity.
        if quicklauncher.is_hyprland():
            return False
        if not self.wallpaper_sample or not self.rail_blur:
            return False
        bounds = self.monitor.get_geometry()
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        position = self.deck_preferences['appearance']['app_rail_position']
        x = (bounds.width - w) / 2 if position == 'bottom' else bounds.width - w if position == 'right' else 0
        cr.save()
        self.wallpaper_source(cr, x, bounds.height - h)
        rounded_path(cr, 0, 0, w, h, self.rail_radius)
        cr.fill()
        cr.restore()
        return False

    def draw_tint(self, window, context):
        context.save()
        if self.wallpaper_sample:
            self.draw_blur_mask(window, context)
        else:
            context.set_operator(cairo.OPERATOR_CLEAR)
            context.paint()
        context.restore()
        Gtk.render_background(window.get_style_context(), context, 0, 0,
                              window.get_allocated_width(), window.get_allocated_height())
        return False

    def saved_layout_key(self):
        layouts = self.profile['layouts']
        if self.display_key in layouts:
            return self.display_key
        # Older PoeDeck releases saved a separate layout for each resolution.
        # Prefer the largest saved canvas among layouts covering the same cards.
        visible = set(self.profile['visible'])
        candidates = []
        for key, layout in layouts.items():
            monitor, _, dimensions = key.rpartition(':')
            match = re.fullmatch(r'(\d+)x(\d+)@\d+', dimensions)
            if monitor == self.display_key and match:
                candidates.append((len(visible.intersection(layout)), int(match[1]) * int(match[2]), key))
        return max(candidates)[2] if candidates else self.display_key

    def build_cards(self):
        source = self.saved_layout_key()
        saved = self.profile['layouts'].get(source)
        if saved is not None and saved and any(key not in saved for key in self.profile['visible']):
            saved = self.profile['layouts'][self.display_key] = deepcopy(saved)
            width,height=self.profile.get('layout_sizes',{}).get(source,self.canvas_size)
            original_height=height
            plan={key:deepcopy(saved[key]) for key in self.profile['visible'] if key in saved}
            for key in self.profile['visible']:
                if key not in plan:
                    candidate,_=insert_card(key,plan,width,height,self.deck_preferences['appearance']['spacing']*self.deck_preferences['appearance'].get('scale',1))
                    if candidate is None:
                        plan=default_layout(self.profile['visible'],width,height,self.deck_preferences['appearance']['spacing'],self.data['active_profile']);break
                    plan=candidate
            if height!=original_height:
                for rect in saved.values():rect[1]*=original_height/height;rect[3]*=original_height/height
            saved.update(plan)
            self.profile.setdefault('layout_sizes',{})[self.display_key]=[width,height]
        for child in self.fixed.get_children(): self.fixed.remove(child)
        self.cards={}
        self.layout={}
        for key in self.profile['visible']:
            card=Card(self,key)
            self.cards[key]=card
            card.connect('size-allocate', self.refresh_blur_mask)
            card.connect('map', self.refresh_blur_mask)
            self.fixed.put(card,0,0)
            card.show_all(); card.set_editing(self.editing)
        self.reflow()
        self.refresh_blur_mask()

    def layout_for_size(self,width,height):
        zoom=self.deck_preferences['appearance'].get('scale',1)
        logical_width,logical_height=width/zoom,height/zoom
        source = self.saved_layout_key()
        saved=self.profile['layouts'].get(source,{})
        starter=self.profile.get('starter_layout',{})
        # Existing user geometry always wins; add/hide does not reset other cards.
        if set(self.cards).issubset(saved): layout={key:deepcopy(saved[key]) for key in self.cards}
        elif logical_width >= 1100 and self.cards.keys() == starter.keys():
            layout=deepcopy(starter)
        else:
            layout=default_layout(list(self.cards),logical_width,logical_height,self.deck_preferences['appearance']['spacing'],self.data['active_profile'])
            if logical_width>=850 and all(key in layout for key in ('performance','processes','shares')):
                # Shares take space from the scrolling process list as mount text grows.
                shares=self.samples.get('shares',{}).get('value') or []
                share_rect=layout['shares']; process_rect=layout['processes']
                if abs(share_rect[0]-process_rect[0])<.001:
                    appearance=self.deck_preferences['appearance']; font=appearance['font_size']*zoom
                    chars=max(12,int((share_rect[2]*width-32)/(font*.65)))
                    lines=sum(3+math.ceil((len(s.get('source',''))+len(s.get('target','')))/chars) for s in shares if isinstance(s,dict))
                    desired=max(share_rect[3]*height,85*zoom+lines*(font*1.5+5*zoom))
                    extra=min(max(0,desired-share_rect[3]*height),max(0,process_rect[3]*height-140*zoom))
                    process_rect[3]-=extra/height
                    share_rect[1]-=extra/height; share_rect[3]+=extra/height
        minima={key:card.content.get_preferred_height()[0]+2 for key,card in self.cards.items()}
        reference_width, reference_height = (self.profile.get('layout_sizes', {}).get(source, (width, height))
                                             if set(self.cards).issubset(saved) else (width, height))
        gap = self.deck_preferences['appearance']['spacing'] * zoom
        ratio = min(width / reference_width, height / reference_height)
        fitted = None
        if ratio < 1:
            fitted, _ = fit_layout_height(layout, width, height, height, gap * ratio, minima)
        if fitted is None:
            fitted, _ = fit_layout_height(layout, width, reference_height, height, gap, minima)
        if fitted is not None:layout=fitted
        minimums = {key: (max(80, card.content.get_preferred_width()[0] + 2), max(100, minima[key]))
                    for key, card in self.cards.items()}
        return enforce_card_spacing(layout, width, height, round(gap), minimums) or layout

    def reflow(self):
        width,height=self.canvas_size
        if width<2 or height<2: return
        self.layout=self.layout_for_size(width,height)
        for key,rect in self.layout.items(): self.place_card(key,rect)
        self.guide_layer.queue_draw()

    def schedule_allocate(self,*_):
        # Resize children after GTK finishes allocating the viewport; changing
        # their requests inside that allocation can leave stale card bounds.
        if not getattr(self,'allocate_idle',None):
            self.allocate_idle=GLib.idle_add(self.allocate_viewport)

    def allocate_viewport(self):
        self.allocate_idle=None
        if self.closing: return False
        viewport=self.board_view.get_child()
        self.allocate(viewport,viewport.get_allocation())
        return False

    def allocate(self,widget,allocation):
        if allocation.width<2 or allocation.height<2:return
        # Measure the visible scroll area rather than its potentially larger child.
        width = max(1, self.board_view.get_allocated_width())
        height = max(1, self.board_view.get_allocated_height())
        size=(width,height)
        plan=self.layout_for_size(width,height)
        if size!=self.canvas_size or plan!=self.layout:
            self.canvas_size=size
            self.board.set_size_request(width,height);self.fixed.set_size_request(width,height)
            self.layout=plan
            for key,rect in plan.items():self.place_card(key,rect)
            self.guide_layer.queue_draw()

    def place_card(self,key,rect):
        if key not in self.cards: return
        width,height=self.canvas_size
        x, y, right, bottom = card_pixel_bounds(rect, width, height)
        card=self.cards[key]
        card.set_size_request(max(1, right - x), max(1, bottom - y))
        self.fixed.move(card, x, y)

    def store_layout(self):
        layouts = self.profile['layouts']
        source = self.saved_layout_key()
        saved = layouts.setdefault(self.display_key, deepcopy(layouts.get(source, {})))
        saved.update(deepcopy(self.layout))
        self.profile.setdefault('layout_sizes',{})[self.display_key]=list(self.canvas_size)

    def draw_guides(self,widget,cr):
        if not self.editing: return False
        width,height=self.canvas_size
        cr.set_source_rgba(.45,.9,.75,.9); cr.set_line_width(1)
        for axis,pos in self.guides:
            cr.move_to(pos,0) if axis=='x' else cr.move_to(0,pos)
            cr.line_to(pos,height) if axis=='x' else cr.line_to(width,pos)
        cr.stroke()
        zoom=self.deck_preferences['appearance'].get('scale',1)
        gap=self.deck_preferences['appearance']['spacing']
        cr.set_font_size(11)
        for x1,y1,x2,y2,distance in getattr(self,'gap_guides',[]):
            matched=abs(distance/zoom-gap)<=1
            cr.set_source_rgba(*((.45,.9,.75,.95) if matched else (1,.75,.35,.95)))
            cr.move_to(x1,y1);cr.line_to(x2,y2)
            if abs(y1-y2)<1:
                for x in (x1,x2):cr.move_to(x,y1-4);cr.line_to(x,y1+4)
            else:
                for y in (y1,y2):cr.move_to(x1-4,y);cr.line_to(x1+4,y)
            cr.stroke()
            cr.move_to((x1+x2)/2+5,(y1+y2)/2-5);cr.show_text(f'{distance/zoom:.0f} px')
        hint=getattr(self,'swap_hint',None)
        if hint in self.layout:
            x,y,w,h=self.layout[hint];x=(x+.175*w)*width;y=(y+.175*h)*height;w*=.65*width;h*=.65*height
            cr.set_source_rgba(1,.75,.35,.13);cr.rectangle(x,y,w,h);cr.fill_preserve()
            cr.set_source_rgba(1,.75,.35,.9);cr.stroke()
        return False

    def begin(self):
        if not self.transaction:
            if self.note_timer:
                GLib.source_remove(self.note_timer); self.save_note()
            self.transaction=Transaction(self.settings.data)

    # One editor session owns both the dashboard draft and the bar preview lock.
    HUB_BAR_PAGES = ('Top bar', 'Bar controls', 'Side bar', 'Desktop', 'System', 'Theme Manager')

    def enter_hub(self):
        if not self.hub_active:
            self.drawer_history.clear()
            self.drawer_route = None
            self.hub_active = True
        self.hub_workspace = getattr(self, 'quicklauncher_workspaces', {}).get('active')
        if self.hub_workspace and (self.hub_workspace == '1') != self.home_visible:
            self.hub_workspace = '1' if self.home_visible else None

    def open_hub(self, section='dashboard'):
        self.drawer_history.clear()
        self.drawer_route = None
        if section == 'bar':
            self.hub_bar_page(0)
        elif section == 'rail':
            self.hub_bar_page(2)
        elif section == 'appearance':
            self.open_settings('Appearance')
        else:
            self.edit_menu()

    HUB_ICONS = {
        'Dashboard': 'layout-grid', 'Appearance': 'moon', 'Decks': 'panels-top-left',
        'Layouts': 'scan-line', 'Card refresh intervals': 'refresh-cw', 'Health monitoring': 'gauge',
        'Side bar': 'menu', 'Bar provider': 'monitor', 'Top bar': 'panels-top-left',
        'Bar controls': 'sliders-horizontal', 'Desktop': 'image', 'System': 'settings',
        'Theme Manager': 'leaf', 'Add / hide cards': 'layout-grid', 'Clock & date': 'rotate-ccw',
    }

    @staticmethod
    @lru_cache(maxsize=64)
    def hub_icon(path, scale):
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 16 * scale, 16 * scale, True)

    def hub_navigation(self, title):
        nav = box(True, 6)
        nav.get_style_context().add_class('hub-nav')
        nav.set_size_request(196, -1)
        search = Gtk.SearchEntry(placeholder_text='Find settings')
        search.set_width_chars(12)
        nav.pack_start(search, False, False, 0)
        links = box(True, 7)
        nav.pack_start(scroll(links), True, True, 0)
        self.edit_actions = {}
        rows = []
        def link(name, callback, keywords, route=None):
            def visit():
                # Sidebar destinations are siblings, not an ever-growing back stack.
                self.drawer_history.clear()
                self.drawer_route = None
                if name != 'Dashboard':
                    self.drawer_history.append(self.edit_menu)
                callback()
            item = button(name, visit, keywords)
            item.get_child().set_xalign(0)
            path = self.root / 'templates/quickshell/icons/lucide' / (self.HUB_ICONS[name] + '.svg')
            if path.is_file():
                # Tint the same Lucide stroke mask as QuickShell with the current state ink.
                icon = Gtk.DrawingArea(width_request=16, height_request=16)
                def paint(widget, cr):
                    scale = widget.get_scale_factor()
                    cr.scale(1 / scale, 1 / scale)
                    Gdk.cairo_set_source_pixbuf(cr, self.hub_icon(path, scale), 0, 0)
                    mask = cr.get_source()
                    Gdk.cairo_set_source_rgba(cr, item.get_style_context().get_color(item.get_state_flags()))
                    cr.mask(mask)
                icon.connect('draw', paint)
                icon.set_margin_end(5)
                item.set_image(icon)
                item.set_always_show_image(True)
                item.set_halign(Gtk.Align.FILL)
                item.set_property('xalign', 0)
            if (route or name) == title:
                item.get_style_context().add_class('hub-current')
            self.edit_actions[name] = item
            links.pack_start(item, False, False, 0)
            rows.append((item, (name + ' ' + keywords).casefold()))

        link('Dashboard', self.edit_menu, 'Move resize fit cards reset defaults', 'Edit dashboard')
        link('Appearance', lambda: self.open_settings('Appearance'), 'Dashboard cards glass colour opacity')
        link('Decks', lambda: self.open_settings('Decks'), 'Dashboard decks profiles')
        link('Layouts', lambda: self.open_settings('Layouts'), 'Dashboard layout sizes')
        link('Clock & date', lambda: self.open_settings('Clock & date'), 'Dashboard clock date')
        link('Health monitoring', lambda: self.open_settings('Health monitoring'), 'Dashboard health checks')
        frame_heading = label('PoeDeck Frame', 'heading')
        frame_heading.set_margin_top(10)
        links.pack_start(frame_heading, False, False, 0)
        link('Bar provider', self.top_bar_settings, 'Native QuickShell or ML4W')
        for index, keywords in enumerate((
                'Workspaces icons size clock text blur opacity density rounding auto-hide',
                'Show hide order position buttons',
                'Position icons spacing favourites blur opacity density rounding app rail',
                'Wallpaper accent login SDDM profile picture', 'Launcher window mode hypridle fastfetch',
                'Palette themes import export')):
            link(self.HUB_BAR_PAGES[index], lambda i=index: self.hub_bar_page(i), keywords)
        empty = label('No matching settings', 'muted')
        empty.set_no_show_all(True)
        links.pack_start(empty, False, False, 0)
        def filter_links(entry):
            words = entry.get_text().casefold().split()
            for item, terms in rows:
                item.set_visible(all(word in terms for word in words))
            empty.set_visible(not any(item.get_visible() for item, _ in rows))
        search.connect('changed', filter_links)
        search.connect('activate', lambda *_: next((item.clicked() for item, _ in rows if item.get_visible()), None))
        return nav

    def ensure_hub_bar(self):
        if self.hub_bar is None:
            self.hub_bar = box(True, 6)
            self.hub_save_bar = quicklauncher.bar_settings_panel(
                self.root, self.drawer.get_toplevel(), self.hub_bar, embedded=True,
                rail_settings=self.app_rail_settings)
        return self.hub_bar

    def hub_bar_page(self, index):
        self.enter_hub()
        self.begin()
        self.drawer_page(self.HUB_BAR_PAGES[index], reopen=lambda: self.hub_bar_page(index))
        self.ensure_hub_bar()
        self.hub_body.remove(self.hub_pane)
        self.hub_body.pack_start(self.hub_bar, True, True, 0)
        reveal(self.drawer)
        self.hub_bar.pages.set_current_page(index)
        self.message('Save applies changes across the Hub. Cancel discards previews.')

    def edit_menu(self):
        self.enter_hub()
        content = self.drawer_page('Edit dashboard', editable=bool(self.transaction), reopen=self.edit_menu)
        if self.guard and self.guard.interrupted():
            content.pack_start(label('Layout recovered after PoeDeck stopped during a save', 'heading'), False, False, 0)
            content.pack_start(label('The previous dashboard and bar settings were restored. The interrupted settings are saved for review.', wrap=True), False, False, 0)
            content.pack_start(button('Review recovery', self.recovery_menu), False, False, 4)
        content.pack_start(label('Dashboard layout', 'heading'), False, False, 0)
        for name, callback, tip in (
                ('Move & resize cards', self.edit_layout, 'Arrange cards directly on the dashboard.'),
                ('Fit cards to screen', self.fit_cards_to_screen, 'Fit cards to the available space.')):
            control = button(name, callback, tip)
            control.set_sensitive(self.visible)
            self.edit_actions[name] = control
            content.pack_start(control, False, False, 0)
        if not self.visible:
            content.pack_start(label('Open the Hub on the dashboard to arrange cards directly.', 'muted', wrap=True), False, False, 0)
        content.pack_start(label('Dashboard settings', 'heading'), False, False, 6)
        settings_grid = Gtk.Grid(column_spacing=10, row_spacing=10, column_homogeneous=True)
        for index, (name, section) in enumerate((
                ('Appearance', 'Appearance'), ('Clock & date', 'Clock & date'),
                ('Decks', 'Decks'), ('Layouts', 'Layouts'),
                ('Add / hide cards', 'Cards'), ('Card refresh intervals', 'Card refresh intervals'),
                ('Health monitoring', 'Health monitoring'))):
            settings_grid.attach(button(name, lambda key=section: self.open_settings(key)),
                                 index % 2, index // 2, 1, 1)
        content.pack_start(settings_grid, False, False, 0)
        content.pack_start(label('Card settings', 'heading'), False, False, 4)
        grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        for index, (key, card) in enumerate(self.cards.items()):
            grid.attach(button(CARDS[key][0], lambda c=card: self.card_menu(c)), index % 2, index // 2, 1, 1)
        content.pack_start(grid, False, False, 0)
        reset = button('Reset dashboard to defaults…', self.confirm_dashboard_reset)
        reset.set_halign(Gtk.Align.END)
        reset.get_style_context().add_class('dashboard-reset')
        content.pack_start(reset, False, False, 8)
        reveal(self.drawer)

    def recovery_menu(self):
        self.enter_hub()
        content = self.drawer_page('Layout recovery', reopen=self.recovery_menu)
        interrupted = self.guard.interrupted() if self.guard else None
        if not interrupted:
            content.pack_start(label('No interrupted layout is available.'), False, False, 0)
            return
        current = self.settings.deck_preferences['appearance']
        previous = (interrupted.get('dashboard.json') or {}).get('deck_preferences', {}).get('appearance', {})
        content.pack_start(label('Restored layout', 'heading'), False, False, 0)
        content.pack_start(label('App rail position  ' + current['app_rail_position']), False, False, 0)
        content.pack_start(label('Interrupted layout', 'heading'), False, False, 8)
        content.pack_start(label('App rail position  ' + str(previous.get('app_rail_position', 'unknown'))), False, False, 0)
        content.pack_start(label('Retrying applies the saved dashboard and bar settings. PoeDeck will restore the current layout if it stops during the recovery period.', wrap=True), False, False, 4)
        content.pack_start(button('Retry interrupted layout', self.retry_interrupted_layout), False, False, 4)
        content.pack_start(button('Dismiss recovery notice', self.dismiss_layout_recovery), False, False, 0)
        reveal(self.drawer)

    def dismiss_layout_recovery(self):
        if self.guard:
            self.guard.path.with_name('interrupted-layout.json').unlink(missing_ok=True)
        self.edit_menu()

    def retry_interrupted_layout(self):
        if self.transaction:
            self.cancel()
        try:
            self.guard.retry()
        except (ValueError, OSError) as error:
            self.message('Could not retry layout: ' + str(error))
            return
        if self.guard_timer:
            GLib.source_remove(self.guard_timer)
        self.guard_timer = GLib.timeout_add_seconds(20, self.confirm_layout)
        self.reload()

    def top_bar_settings(self):
        self.enter_hub()
        content = self.drawer_page('Bar provider', editable=bool(self.transaction),
                                   reopen=self.top_bar_settings)
        generation = self.drawer_generation
        current = label('', 'heading')
        content.pack_start(current, False, False, 0)
        content.pack_start(label('Choose a top bar for all workspaces. Changes apply immediately and are saved.',
                                 wrap=True), False, False, 0)
        row = box(False, 8)
        content.pack_start(row, False, False, 4)
        notice = label('', wrap=True)
        content.pack_start(notice, False, False, 0)

        def refresh(error=''):
            supported = quicklauncher.native_supported(self.root)
            installed = quicklauncher.ml4w_installed()
            busy = getattr(self, 'switching_bar', False)
            native = self.quicklauncher_process
            active = native is not None and native.poll() is None
            name = 'PoeDeck Native' if active else 'ML4W' if installed and not quicklauncher.available(self.root) else 'None'
            current.set_text('Current bar · ' + name)
            native_button.set_sensitive(supported and not busy)
            ml4w_button.set_sensitive(installed and not busy)
            if not supported:
                notice.set_text('A supported Wayland session with QuickShell or Waybar is required.')
            elif not installed:
                notice.set_text('ML4W is unavailable. It requires Hyprland and the ML4W QuickShell status bar.')
            else:
                notice.set_text(error or ('Switching…' if busy else 'Your PoeDeck bar settings are kept when switching.'))

        def finish(error):
            self.switching_bar = False
            if self.closing:
                return False
            self.sync_quicklauncher()
            self.apply_dashboard_size()
            if generation == self.drawer_generation:
                refresh(error)
            elif self.drawer_route and self.drawer_route[0] == 'Bar provider':
                self.top_bar_settings()
            return False

        def choose(choice):
            if getattr(self, 'switching_bar', False):
                return
            self.switching_bar = True
            refresh()

            def switch():
                try:
                    quicklauncher.select_bar(self.root, choice)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    GLib.idle_add(finish, f'Could not switch bars. {exc}')
                else:
                    GLib.idle_add(finish, 'Top bar saved.')
            threading.Thread(target=switch, daemon=True).start()

        native_button = button('PoeDeck Native', lambda: choose('native'))
        ml4w_button = button('ML4W', lambda: choose('ml4w'))
        for control in (native_button, ml4w_button):
            row.pack_start(control, True, True, 0)
        refresh()
        reveal(self.drawer)

    def confirm_dashboard_reset(self):
        content = self.drawer_page('Reset dashboard to defaults?', editable=False,
                                   reopen=self.confirm_dashboard_reset, footer=False)
        content.pack_start(label(
            'Restore the original decks, layouts, card appearance, and refresh intervals. '
            'Custom decks and layouts are removed. Notes, tasks, and integrations are kept. '
            'PoeDeck saves a backup of your current dashboard settings first.', wrap=True),
            False, False, 0)
        reset = button('Reset dashboard', self.reset_dashboard_defaults)
        reset.get_style_context().add_class('destructive-action')
        content.pack_start(reset, False, False, 0)
        content.pack_start(button('Cancel', self.close_panel), False, False, 0)
        reveal(self.drawer)

    def reset_dashboard_defaults(self):
        self.begin()
        draft = deepcopy(self.data)
        try:
            fresh = first_install_settings(self.root)
            for key in ('active_deck', 'inactive_decks', 'active_profile', 'profiles', 'deck_preferences'):
                draft[key] = fresh[key]
            if self.settings.path.is_file():
                backup_dir = self.root / 'state'
                backup_dir.mkdir(parents=True, exist_ok=True)
                backup = backup_dir / f'dashboard-before-reset-{time.time_ns()}.json'
                atomic_json(backup, self.settings.data)
            self.settings.save(draft)
        except (OSError, ValueError) as exc:
            self.message(f'Could not reset the dashboard: {exc}')
            return
        self.transaction = None
        self.finish_edit()
        self.engine.configure(self.data)
        self.sync_dashboard_visibility()
        self.message('Dashboard reset to defaults')

    def edit_layout(self):
        self.begin()
        self.drawer.hide()
        self.editing=True
        self.control_stack.set_visible_child(self.toolbar); self.status.show()
        self.snap_check.set_active(self.deck_preferences['appearance']['snap'])
        self.store_layout()
        for card in self.cards.values(): card.set_editing(True)
        self.status.set_text('Move cards by dragging inside · resize with any edge or corner · Ctrl+Z undoes')
        self.update_edit_buttons(); self.guide_layer.queue_draw()

    def update_edit_buttons(self):
        if not self.transaction: return
        self.undo_button.set_sensitive(bool(self.transaction.undo_stack))
        self.redo_button.set_sensitive(bool(self.transaction.redo_stack))

    def undo(self):
        if self.transaction and self.transaction.undo():
            self.apply_appearance(); self.build_cards()
            viewport=self.board_view.get_child()
            self.allocate(viewport,viewport.get_allocation())
            self.update_edit_buttons()
            self.snap_check.set_active(self.deck_preferences['appearance']['snap'])

    def redo(self):
        if self.transaction and self.transaction.redo():
            self.apply_appearance(); self.build_cards()
            viewport=self.board_view.get_child()
            self.allocate(viewport,viewport.get_allocation())
            self.update_edit_buttons()
            self.snap_check.set_active(self.deck_preferences['appearance']['snap'])

    def reset_layout(self):
        if not self.transaction: return
        self.transaction.checkpoint()
        self.profile['layouts'][self.display_key] = {}
        self.profile.get('layout_sizes',{}).pop(self.display_key,None)
        self.reflow(); self.store_layout(); self.update_edit_buttons()

    def snap_changed(self,widget):
        if self.transaction:
            self.deck_preferences['appearance']['snap']=widget.get_active()
            self.guide_layer.queue_draw()

    def save(self):
        if not self.transaction: return
        if self.note_timer:
            GLib.source_remove(self.note_timer); self.save_note()
        try:
            if self.editing: self.store_layout()
            validate(deepcopy(self.transaction.data))
            if self.guard:
                self.guard.arm()
                if self.guard_timer:
                    GLib.source_remove(self.guard_timer)
                self.guard_timer = GLib.timeout_add_seconds(20, self.confirm_layout)
            if self.hub_save_bar:
                if not self.hub_save_bar():
                    self.message('Could not save the bar. Review Top bar settings and try again.')
                    return
            self.settings.save(self.transaction.data)
        except (ValueError,OSError) as exc:
            self.message('Could not save: '+str(exc)); return
        self.transaction=None
        self.finish_edit()
        self.engine.configure(self.data)
        self.message('Changes saved')
        self.sync_dashboard_visibility()

    def cancel(self):
        if self.note_timer:
            GLib.source_remove(self.note_timer); self.note_timer=None
        self.transaction=None
        self.finish_edit()
        self.message('Edits discarded')

    def confirm_layout(self):
        self.guard_timer = 0
        return self.guard.confirm()

    def release_hub_bar(self):
        if self.hub_bar is not None:
            self.hub_bar.destroy()
            self.hub_bar = self.hub_save_bar = None

    def finish_edit(self):
        self.release_hub_bar()
        self.editing=False; self.guides=[]; self.preview=None
        self.swap_hint=None;self.gap_guides=[]
        self.control_stack.set_visible_child(self.healthbar); self.drawer.hide()
        self.drawer_history.clear()
        self.drawer_route = None
        self.populate_profiles(); self.apply_appearance(); self.build_cards()
        self.update_health()
        self.guide_layer.queue_draw()

    def key_press(self,widget,event):
        if event.keyval == Gdk.KEY_Escape:
            if self.drawer.get_visible():
                self.close_panel()
                return True
            if self.transaction:
                self.cancel()
                return True
        ctrl=bool(event.state&Gdk.ModifierType.CONTROL_MASK)
        if ctrl and event.keyval in (Gdk.KEY_l, Gdk.KEY_L) and self.wallpaper_location_entry is not None:
            self.wallpaper_location_entry.grab_focus()
            self.wallpaper_location_entry.select_region(0, -1)
            return True
        if not self.transaction or not self.editing:
            return False
        if ctrl and event.keyval in (Gdk.KEY_z,Gdk.KEY_Z):
            self.redo() if event.state&Gdk.ModifierType.SHIFT_MASK else self.undo()
            return True
        if ctrl and event.keyval in (Gdk.KEY_y,Gdk.KEY_Y): self.redo(); return True
        return False

    def message(self,text):
        self.status.set_text(text); self.status.show()
        if getattr(self, 'hub_active', False) and hasattr(self, 'hub_notice'):
            self.hub_notice.set_text(text)

    def close_panel(self):
        if self.close_wallpaper_picker is not None:
            self.close_wallpaper_picker()
        elif self.drawer_history:
            previous = self.drawer_history.pop()
            self.drawer_route = None
            previous()
        elif self.transaction and not self.editing:
            self.cancel()
        else:
            self.drawer.hide()

    def close_hub(self):
        if self.transaction:
            self.save()
        else:
            self.drawer.hide()
        if not self.drawer.get_visible():
            self.hub_active = False
            self.drawer_history.clear()
            self.drawer_route = None

    def update_process_highlight(self):
        card = self.cards.get('processes')
        if card is not None and hasattr(card, 'process_list'):
            card.update_process_selection()

    def drawer_page(self, title, editable=True, *, compact=False, reopen=None, footer=True, search=None, fixed_size=None):
        if self.close_wallpaper_picker is not None:
            self.close_wallpaper_picker()
        if not self.drawer.get_visible():
            self.drawer_history.clear()
        elif self.drawer_route and self.drawer_route[0] != title:
            self.drawer_history.append(self.drawer_route[1])
        self.drawer_route = (title, reopen) if reopen else None
        self.drawer_generation=getattr(self,'drawer_generation',0)+1
        self.update_process_highlight()
        host = self.drawer_host()
        preferred_width = 1080 if self.hub_active else 820 if compact else 710
        if host is self.hub_layer:
            bounds = self.monitor.get_geometry()
            width = min(preferred_width, max(1, bounds.width - 144))
            height = min(780, max(1, bounds.height - 144))
        elif host is self.rail_settings_window:
            bounds = self.monitor.get_geometry()
            width = min(preferred_width, max(1, bounds.width - 48))
            height = (min(780, max(1, bounds.height - 120)) if self.hub_active
                      else min(700, max(1, round(bounds.height * .75))))
            # A layer window otherwise opens at the scrolled drawer's minimum height.
            host.set_size_request(width, height)
            if host.get_visible():
                host.resize(width, height)
        else:
            width = min(preferred_width, max(1, self.window.get_allocated_width() - 24))
            height = self.window.get_allocated_height()
        if fixed_size:
            width = min(width, fixed_size[0])
            height = min(fixed_size[1], max(1, height - 24))
            if host is not self.rail_settings_window:
                self.drawer_position = None
                self.drawer.set_margin_start(0)
                self.drawer.set_margin_top(0)
                self.drawer.set_halign(Gtk.Align.CENTER)
                self.drawer.set_valign(Gtk.Align.CENTER)
            else:
                host.set_size_request(width, height)
                host.resize(width, height)
        if self.hub_active and host is self.window:
            height = min(780, max(1, height - 96))
            width = min(width, max(1, self.window.get_allocated_width() - 72))
        self.drawer.set_border_width(12 if self.hub_active else 24)
        if host is self.hub_native_window:
            self.drawer.set_size_request(-1, -1)
        else:
            self.drawer.set_size_request(width, height if fixed_size or self.hub_active else -1)
        if self.hub_bar is not None and self.hub_bar.get_parent() is not None:
            self.hub_bar.get_parent().remove(self.hub_bar)
        clear(self.drawer)
        heading = box(False, 6)
        if self.hub_active:
            heading.set_margin_top(6)
            heading.set_margin_end(8)
        heading_text = ('Dashboard' if title == 'Edit dashboard' else
                        'PoeDeck Frame · ' + title if title in self.HUB_BAR_PAGES else title)
        caption = label('PoeDeck Control Hub  ·  ' + heading_text if self.hub_active else title, 'card-title')
        caption.get_style_context().add_class('panel-title')
        caption.set_xalign(.5)
        heading.set_center_widget(caption)
        if not fixed_size and host is not self.hub_native_window:
            heading.set_tooltip_text('Drag to move this panel')
        drag_surface = host if host in (self.hub_layer, self.rail_settings_window) else self.overlay
        if getattr(self, 'drawer_drag_gesture', None):
            self.drawer_drag_gesture.set_propagation_phase(Gtk.PropagationPhase.NONE)
        drag = Gtk.GestureDrag.new(drag_surface)
        drag.set_propagation_phase(Gtk.PropagationPhase.NONE if fixed_size or host is self.hub_native_window
                                   else Gtk.PropagationPhase.CAPTURE)
        close = button('×', self.close_hub if self.hub_active else self.close_panel, 'Close panel')
        drag.connect('drag-begin', self.begin_drawer_drag, heading, close)
        drag.connect('drag-update', self.move_drawer)
        drag.connect('drag-end', self.end_drawer_drag)
        self.drawer_drag_gesture = drag
        spacer = box(False, 0)
        balance = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        balance.add_widget(spacer)
        balance.add_widget(close)
        heading.pack_start(spacer, False, False, 0)
        heading.pack_end(close, False, False, 0)
        self.drawer.pack_start(heading, False, False, 0)
        if search is not None:
            search.set_margin_start(12)
            search.set_margin_end(12)
            self.drawer.pack_start(search, False, False, 0)
        content = box(True, 10)
        content.set_border_width(12)
        pane = scroll(content)
        pane.set_propagate_natural_height(not fixed_size)
        pane.set_max_content_height(max(80, height - 164))
        pane.set_margin_bottom(12)
        if self.hub_active:
            self.hub_body = box(False, 12)
            self.hub_body.set_margin_start(10)
            self.hub_body.set_margin_end(10)
            self.hub_pane = pane
            pane.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            pane.set_propagate_natural_height(False)
            self.hub_body.pack_start(self.hub_navigation(title), False, False, 0)
            self.hub_body.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
            self.hub_body.pack_start(pane, True, True, 0)
            self.drawer.pack_start(self.hub_body, True, True, 0)
            self.hub_notice = label('', 'muted')
            self.hub_notice.set_margin_start(12)
            self.drawer.pack_start(self.hub_notice, False, False, 0)
        else:
            self.drawer.pack_start(pane, True, True, 0)
        if footer:
            self.add_drawer_footer(editable)
        if host in (self.hub_layer, self.rail_settings_window, self.hub_native_window) and self.drawer.get_visible():
            # Reparenting an already visible drawer emits no visibility notification.
            host.show()
        return content

    def add_drawer_footer(self, editable=True, save_action=None):
        controls = box(False, 7)
        controls.set_margin_start(12)
        controls.set_margin_end(12)
        controls.set_margin_bottom(6)
        save = None
        if editable:
            save = button('Save', save_action or self.save)
            controls.pack_start(save, True, True, 0)
            controls.pack_start(button('Cancel', self.cancel), True, True, 0)
        if self.drawer_history:
            controls.pack_end(button('Back', self.close_panel), False, False, 0)
        elif not editable:
            controls.pack_end(button('Close', self.close_panel), False, False, 0)
        self.drawer.pack_end(controls, False, False, 0)
        return save

    def settings_tabs(self, parent, pages, active, *, spacing=0):
        stack = Gtk.Stack()
        stack.set_hhomogeneous(False)
        stack.set_vhomogeneous(False)
        switcher = Gtk.StackSwitcher(stack=stack)
        if spacing:
            switcher.set_spacing(spacing)
            switcher.get_style_context().remove_class('linked')
        switcher.set_halign(Gtk.Align.START)
        parent.pack_start(switcher, False, False, 0)
        parent.pack_start(stack, True, True, 0)
        for key, title, build in pages:
            panel = box(True, 10)
            build(panel)
            stack.add_titled(panel, key, title)
        stack.show_all()
        stack.set_visible_child_name(active)
        return stack

    def remember_settings_tab(self, title, stack, current, reopen):
        def changed(widget, _property):
            nonlocal current
            tab = widget.get_visible_child_name()
            if tab:
                current = tab

        stack.connect('notify::visible-child-name', changed)
        self.drawer_route = (title, lambda: reopen(current))

    def open_settings(self, section, tab='general'):
        if section == 'App rail':
            self.hub_bar_page(2)
            return
        self.enter_hub()
        if section == 'Colours & transparency':
            section, tab = 'Appearance', 'colours'
        elif section == 'Refresh intervals':
            section = 'Card refresh intervals'
        elif section == 'Favorite Apps':
            section = 'Add apps'
        self.begin()
        self.editing=False; self.control_stack.set_visible_child(self.healthbar)
        for card in self.cards.values(): card.set_editing(False)
        content = self.drawer_page(section, reopen=lambda: self.open_settings(section, tab),
                                   footer=section != 'Appearance')
        if section == 'Appearance':
            self.appearance_tabs(content, tab)
        else:
            pages = {'Card refresh intervals': self.refresh_settings, 'Clock & date': self.clock_settings,
                     'Cards': self.card_settings, 'Layouts': self.profile_settings, 'Decks': self.deck_settings,
                     'Health monitoring': self.health_settings, 'Add apps': self.favorite_apps_settings}
            pages[section](content)
        reveal(self.drawer)
        self.message('Changes remain a preview until you Save · Cancel restores previous settings')

    def refresh_settings(self, parent):
        parent.pack_start(label('Intervals apply to all layouts in this deck.', 'muted'), False, False, 0)
        cards = [key for key in self.profile['visible'] if SOURCES.get(key)]
        if not cards:
            parent.pack_start(label('No visible cards have refresh intervals.', 'muted'), False, False, 0)
        for key in cards:
            parent.pack_start(button(CARDS[key][0], lambda card=key: self.card_refresh_settings(card)),
                              False, False, 0)
        if cards:
            parent.pack_start(button('Restore default intervals', self.reset_intervals), False, False, 0)

    def card_refresh_settings(self, key):
        title = CARDS[key][0]
        content = self.drawer_page(f'{title} refresh intervals',
                                   reopen=lambda: self.card_refresh_settings(key))
        sources = SOURCES[key] + (('health',) if key == 'system' else ())
        for source in sources:
            caption = 'Health checks' if source == 'health' else SOURCE_TITLES.get(source, title)
            self.card_interval_controls(content, source, caption)
        reveal(self.drawer)

    def set_interval(self,source,value): self.deck_preferences['refresh'][source]=value

    def reset_intervals(self):
        self.transaction.checkpoint(); self.deck_preferences['refresh']=deepcopy(REFRESH)
        self.open_settings('Card refresh intervals')

    def font_family_setting(self, parent, title, key, *, follow_dashboard=False):
        appearance = self.deck_preferences['appearance']
        chooser = Gtk.MenuButton()
        chooser.get_accessible().set_name(title)
        popup = Gtk.Popover.new(chooser)
        popup.set_position(Gtk.PositionType.LEFT)
        chooser.set_popover(popup)

        content = box(True, 6)
        search = Gtk.SearchEntry(placeholder_text='Find an installed font')
        content.pack_start(search, False, False, 0)
        font_list = Gtk.ListBox()
        font_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(270, 235)
        scroll.add(font_list)
        content.pack_start(scroll, True, True, 0)
        popup.add(content)

        rows = {}
        families = {family.get_name() for family in chooser.get_pango_context().list_families()}
        families.update((appearance[key] or appearance['font_family'], appearance['font_family']))
        for family in sorted(families, key=str.casefold):
            item = Gtk.ListBoxRow()
            name = label(family)
            name.set_margin_start(8)
            name.set_margin_end(8)
            name.set_margin_top(4)
            name.set_margin_bottom(4)
            item.add(name)
            item.family = family
            font_list.add(item)
            rows[family] = item

        font_list.set_filter_func(lambda item: search.get_text().casefold() in item.family.casefold())
        search.connect('search-changed', lambda _entry: font_list.invalidate_filter())

        def set_chooser_family(family):
            chooser.set_label(family)
            font_list.select_row(rows.get(family))

        def save_family(family):
            if self.deck_preferences['appearance'][key] != family:
                self.transaction.checkpoint()
                self.deck_preferences['appearance'][key] = family
                self.apply_appearance()

        def select_font(_list, item):
            set_chooser_family(item.family)
            save_family(item.family)

        def activate_search(_entry):
            item = next((row for row in rows.values() if row.get_child_visible()), None)
            if item is not None:
                select_font(font_list, item)

        font_list.connect('row-activated', select_font)
        search.connect('activate', activate_search)

        def open_picker(_popup):
            if chooser not in self.workspace_popups:
                search.set_text('')
            font_list.invalidate_filter()
            set_chooser_family(self.deck_preferences['appearance'][key] or self.deck_preferences['appearance']['font_family'])
            search.grab_focus()

        popup.connect('show', open_picker)
        content.show_all()
        set_chooser_family(appearance[key] or appearance['font_family'])
        if follow_dashboard:
            inherit = Gtk.CheckButton.new_with_label('Use dashboard font')
            inherit.set_active(not appearance[key])
            chooser.set_sensitive(bool(appearance[key]))

            def toggle_inherit(widget):
                inherit_dashboard = widget.get_active()
                chooser.set_sensitive(not inherit_dashboard)
                if inherit_dashboard:
                    set_chooser_family(self.deck_preferences['appearance']['font_family'])
                save_family('' if inherit_dashboard else chooser.get_label())

            inherit.connect('toggled', toggle_inherit)
            parent.pack_start(inherit, False, False, 0)

        line = box(False, 8)
        line.pack_start(label(title), True, True, 0)
        line.pack_end(chooser, False, False, 0)
        parent.pack_start(line, False, False, 0)

    def clock_settings(self, parent):
        self.font_family_setting(parent, 'Clock and date font', 'clock_font_family', follow_dashboard=True)
        fields = (
            ('Clock style', 'clock_style'),
            ('Time format', 'clock_time_format'),
            ('Date format', 'clock_date_format'),
            ('Date position', 'clock_date_position'),
        )
        for title, key in fields:
            line = box(False, 8)
            line.pack_start(label(title), True, True, 0)
            combo = Gtk.ComboBoxText()
            combo.get_accessible().set_name(title)
            for choice, option in CLOCK_OPTIONS[key].items():
                combo.append(choice, option[0] if isinstance(option, tuple) else option)
            combo.set_active_id(self.deck_preferences['appearance'][key])
            combo.connect('changed', self.clock_setting_changed, key)
            line.pack_end(combo, False, False, 0)
            parent.pack_start(line, False, False, 0)

    def clock_setting_changed(self, combo, key):
        choice = combo.get_active_id()
        if not choice or choice == self.deck_preferences['appearance'][key]:
            return
        self.transaction.checkpoint()
        self.deck_preferences['appearance'][key] = choice
        self.apply_appearance()

    def appearance_settings(self,parent):
        def section(title):
            parent.pack_start(label(title, 'heading'), False, False, 0)

        parent.pack_start(label('Appearance applies to all layouts in this deck.', 'muted'), False, False, 0)
        section('Dashboard typography')
        self.font_family_setting(parent, 'Dashboard font', 'font_family')
        font_size = Gtk.SpinButton.new_with_range(9, 24, 1)
        font_size.set_value(self.deck_preferences['appearance']['font_size'])
        font_size.get_accessible().set_name('Font size')
        def change_font_size(widget):
            self.transaction.checkpoint()
            self.deck_preferences['appearance']['font_size'] = widget.get_value_as_int()
            self.apply_appearance()
        font_size.connect('value-changed', change_font_size)
        font_row = box(False, 8)
        font_row.pack_start(label('Font size'), True, True, 0)
        quicklauncher.pack_number(font_row, font_size)
        parent.pack_start(font_row, False, False, 0)
        appearance=self.deck_preferences['appearance']
        section('Dashboard size')
        for title,key,low,high in [('Dashboard width (%)','dashboard_width',40,100),
                                   ('Dashboard height (%)','dashboard_height',40,100),
                                   ('Content size (%)','scale',50,200)]:
            line=box(False,8);line.pack_start(label(title),True,True,0)
            spin=Gtk.SpinButton.new_with_range(low,high,1)
            spin.set_numeric(True)
            spin.set_value(round(appearance.get(key,1)*100) if key=='scale' else appearance.get(key,100))
            spin.get_accessible().set_name(title)
            def resized(widget,k=key):
                self.transaction.checkpoint()
                appearance[k]=widget.get_value_as_int()/(100 if k=='scale' else 1)
                self.apply_appearance()
                if k=='scale':self.build_cards()
            spin.connect('value-changed',resized)
            quicklauncher.pack_number(line, spin);parent.pack_start(line,False,False,0)
        section('Card shape and spacing')
        for key, title, tip in (
                ('card_radius', 'Card corner radius', 'Corner radius for cards in this deck'),
                ('workspace_radius', 'Workspace corner radius', 'Rounding for the dashboard background and its blur')):
            if quicklauncher.is_hyprland():
                parent.pack_start(label('Corner radius follows Hyprland.', 'muted'), False, False, 0)
                break
            corners = box(False, 8)
            corners.pack_start(label(title), True, True, 0)
            radius = Gtk.SpinButton.new_with_range(0, CARD_RADIUS_LIMIT, 1)
            radius.set_value(appearance[key])
            radius.get_accessible().set_name(title)
            radius.set_tooltip_text(tip)
            quicklauncher.pack_number(corners, radius)
            parent.pack_start(corners, False, False, 0)

            def change_radius(widget, setting=key):
                self.transaction.checkpoint()
                self.deck_preferences['appearance'][setting] = widget.get_value_as_int()
                self.apply_appearance()

            radius.connect('value-changed', change_radius)
        for edge in ('left', 'right', 'bottom'):
            key = 'card_margin_' + edge
            title = edge.capitalize() + ' edge (px)'
            line = box(False, 8)
            line.pack_start(label(title), True, True, 0)
            spin = Gtk.SpinButton.new_with_range(0, 96, 1)
            spin.set_numeric(True)
            spin.set_value(appearance[key])
            spin.get_accessible().set_name(title)

            def move_edge(widget, setting=key):
                self.transaction.checkpoint()
                self.deck_preferences['appearance'][setting] = widget.get_value_as_int()
                self.apply_appearance()
                self.schedule_allocate()

            spin.connect('value-changed', move_edge)
            quicklauncher.pack_number(line, spin)
            parent.pack_start(line, False, False, 0)
        for title,key,low,high,step in [('Card spacing','spacing',4,24,1),('Snap sensitivity','grid_size',4,40,1)]:
            line=box(False,8); line.pack_start(label(title),True,True,0)
            spin=Gtk.SpinButton.new_with_range(low,high,step); spin.set_value(appearance[key])
            spin.get_accessible().set_name(title)
            def changed(widget,k=key):
                self.transaction.checkpoint()
                appearance[k]=widget.get_value_as_int()
                self.apply_appearance()
                if k=='spacing': self.reflow()
            spin.connect('value-changed',changed); quicklauncher.pack_number(line, spin); parent.pack_start(line,False,False,0)
        check = Gtk.CheckButton.new_with_label('Snap cards and show alignment guides')
        check.set_active(appearance['snap'])
        check.connect('toggled', self.snap_changed)
        parent.pack_start(check, False, False, 0)
        section('Graphs and history')
        for title,key in [('Show history graphs','graphs')]:
            check=Gtk.CheckButton.new_with_label(title); check.set_active(appearance[key])
            def toggled(widget,k=key):
                self.transaction.checkpoint()
                appearance[k]=widget.get_active()
                if k=='graphs':
                    for card in self.cards.values():
                        if card.key in ('performance','connectivity','power'): card.render()
            check.connect('toggled',toggled); parent.pack_start(check,False,False,0)
        combo=Gtk.ComboBoxText()
        for minutes in (5,15,30,60): combo.append_text(str(minutes)+' minutes of history')
        combo.set_active((5,15,30,60).index(appearance['history_minutes']))
        combo.get_accessible().set_name('Graph history')
        def change_history(widget):
            index = widget.get_active()
            if index >= 0:
                self.transaction.checkpoint()
                appearance['history_minutes'] = (5, 15, 30, 60)[index]
        combo.connect('changed', change_history)
        parent.pack_start(combo,False,False,0)
        parent.pack_start(button('Restore appearance defaults',self.reset_appearance),False,False,0)

    def appearance_tabs(self, parent, current_tab):
        stack = self.settings_tabs(parent, (
            ('general', 'General', self.appearance_settings),
            ('colours', 'Colours & transparency', self.card_colour_settings),
        ), current_tab, spacing=8)
        self.add_drawer_footer()
        self.remember_settings_tab('Appearance', stack, current_tab,
                                   lambda selected: self.open_settings('Appearance', selected))

    def open_login_image(self, profile_picture):
        self.enter_hub()
        title = 'Profile picture' if profile_picture else 'SDDM login'
        parent = self.drawer_page(title, editable=False, reopen=lambda: self.open_login_image(profile_picture))
        save_image = Gtk.Button(label='Save image')

        def refresh():
            save_image.set_sensitive(bool(ready and ready()))

        apply, ready = self.sddm_appearance_settings(parent, refresh, profile_picture=profile_picture)
        if apply:
            save_image.connect('clicked', lambda *_: apply())
            parent.pack_start(save_image, False, False, 0)
            refresh()
        reveal(self.drawer)

    def sddm_appearance_settings(self, parent, refresh_save, *, profile_picture=False):
        image_name = 'profile picture' if profile_picture else 'wallpaper'
        try:
            if profile_picture:
                avatar = profile_picture_path(os.getuid())
            else:
                theme, preset, override, images = wallpaper_status()
        except (OSError, ValueError, KeyError, configparser.Error) as exc:
            parent.pack_start(label(str(exc), 'muted', wrap=True), False, False, 0)
            return None, None

        def path_field(title, value):
            parent.pack_start(label(title, 'heading'), False, False, 0)
            field = label(value, wrap=True)
            field.set_selectable(True)
            parent.pack_start(field, False, False, 0)
            return field

        if profile_picture:
            path_field('Current SDDM profile picture', avatar if avatar.is_file() else 'Default picture')
            current_images = (avatar,)
            write_image = save_profile_picture
        else:
            parent.pack_start(label(f'SDDM theme · {theme}', 'heading'), False, False, 0)
            path_field('Current login wallpaper', images['LoginScreen'] or 'Solid colour')
            if images['LockScreen'] != images['LoginScreen']:
                path_field('Current welcome wallpaper', images['LockScreen'] or 'Solid colour')
            path_field('Settings file', override if override.exists() else preset)
            current_images = tuple(images.values())
            write_image = lambda content: save_wallpaper(preset, content)
        selected = path_field(f'New {image_name}', 'Choose a PNG or JPEG image.')
        notice = label('', 'muted', wrap=True)
        replacement = None
        generation = self.drawer_generation

        def choose():
            def select_path(filename):
                nonlocal replacement
                replacement = Path(filename)
                selected.set_text(str(replacement))
                refresh_save()

            self.show_wallpaper_picker(replacement, select_path, title=f'Choose SDDM {image_name}')

        def apply():
            if replacement is None or self.sddm_wallpaper_busy:
                return
            source = replacement
            self.sddm_wallpaper_busy = True
            select.set_sensitive(False)
            refresh_save()
            notice.set_text('Preparing image…')
            restore_panel = None

            def work():
                try:
                    content = prepare_wallpaper_image(source)
                    if wallpaper_already_in_use(content, current_images):
                        raise ValueError(f'This image is already the SDDM {image_name}. Choose a different image.')
                    GLib.idle_add(authenticate, content)
                except (OSError, ValueError, RuntimeError, GLib.Error) as exc:
                    GLib.idle_add(finished, None, str(exc))

            def authenticate(content):
                nonlocal restore_panel
                if self.closing:
                    return False
                if self.drawer_generation != generation or not self.drawer.get_visible():
                    self.sddm_wallpaper_busy = False
                    return False
                self.message(f'Authenticate in the system prompt to save the SDDM {image_name}.')
                restore_panel = self.suspend_settings_panel()

                def authorize():
                    try:
                        destination = write_image(content)
                        GLib.idle_add(finished, destination, '')
                    except (OSError, RuntimeError) as exc:
                        GLib.idle_add(finished, None, str(exc))

                threading.Thread(target=authorize, daemon=True, name='poedeck-sddm-authentication').start()
                return False

            def finished(destination, error):
                self.sddm_wallpaper_busy = False
                if self.closing:
                    return False
                if restore_panel is not None:
                    restore_panel()
                message = error or f'{image_name.capitalize()} saved. SDDM will show it next time the login screen opens.'
                if self.drawer_generation == generation and self.drawer.get_visible():
                    if destination:
                        self.close_panel()
                    else:
                        notice.set_text(message)
                        select.set_sensitive(True)
                        refresh_save()
                self.message(message)
                return False

            threading.Thread(target=work, daemon=True, name='poedeck-sddm-wallpaper').start()

        select = button('Choose image…', choose)
        select.set_halign(Gtk.Align.START)
        parent.pack_start(select, False, False, 0)
        description = ('Updates your picture on the SDDM login screen.' if profile_picture else
                       'Updates the SDDM welcome and login screens.')
        parent.pack_start(label(description + ' Saving requires administrator authentication.',
                                'muted', wrap=True), False, False, 0)
        parent.pack_start(notice, False, False, 0)
        return apply, lambda: replacement is not None and not self.sddm_wallpaper_busy

    def suspend_settings_panel(self):
        drawer = self.drawer
        host = drawer.get_parent()
        if host is self.hub_canvas and self.hub_layer is not None:
            self.hub_layer.hide()
            def restore():
                if drawer.get_parent() is host and drawer.get_visible():
                    self.hub_layer.show()
            return restore
        if host in (self.rail_settings_window, self.hub_native_window):
            host.hide()

            def restore():
                if drawer.get_parent() is host and drawer.get_visible():
                    host.show()
        else:
            opacity = drawer.get_opacity()
            pass_through = self.overlay.get_overlay_pass_through(drawer)
            drawer.set_opacity(0)
            self.overlay.set_overlay_pass_through(drawer, True)

            def restore():
                drawer.set_opacity(opacity)
                if drawer.get_parent() is self.overlay:
                    self.overlay.set_overlay_pass_through(drawer, pass_through)
        return restore

    def show_wallpaper_picker(self, initial, on_selected, *, title='Choose SDDM wallpaper'):
        drawer = self.drawer
        previous_size = drawer.get_size_request()
        previous_alignment = drawer.get_halign(), drawer.get_valign()
        previous_position = drawer.get_margin_start(), drawer.get_margin_top()
        previous_children = [child for child in drawer.get_children() if child.get_visible()]
        host = drawer.get_parent()
        rail_host = host is self.rail_settings_window
        if rail_host:
            previous_window_size = host.get_size()
            previous_anchors = {edge: GtkLayerShell.get_anchor(host, edge)
                                for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.TOP)}
            bounds = self.monitor.get_geometry()
            available = bounds.width, bounds.height
        else:
            available = host.get_allocated_width(), host.get_allocated_height()
        width, height = (min(preferred, max(1, space - 24))
                         for preferred, space in zip((1040, 660), available))

        picker = box(True, 10)
        heading = label(title, 'card-title')
        heading.get_style_context().add_class('panel-title')
        heading.set_xalign(.5)
        picker.pack_start(heading, False, False, 0)

        location_row = box(False, 8)
        location_label = Gtk.Label.new_with_mnemonic('_Location')
        location = Gtk.Entry()
        location.set_placeholder_text('Enter a folder or image path')
        location.set_tooltip_text('Go to a path (Ctrl+L)')
        location_label.set_mnemonic_widget(location)
        location_row.pack_start(location_label, False, False, 0)
        location_row.pack_start(location, True, True, 0)
        shares = Gtk.ComboBoxText()
        shares.set_tooltip_text('Browse a mounted or configured network share')
        for renderer in shares.get_cells():
            renderer.set_property('ellipsize', Pango.EllipsizeMode.MIDDLE)
            renderer.set_property('max-width-chars', 24)
        picker.pack_start(location_row, False, False, 0)
        location_error = label('', 'warning', wrap=True)
        location_error.set_no_show_all(True)
        picker.pack_start(location_error, False, False, 0)

        chooser = Gtk.FileChooserWidget.new(Gtk.FileChooserAction.OPEN)
        images_filter = Gtk.FileFilter()
        images_filter.set_name('PNG and JPEG images')
        for mime in ('image/png', 'image/jpeg'):
            images_filter.add_mime_type(mime)
        chooser.add_filter(images_filter)
        chooser.set_local_only(True)
        chooser.get_style_context().add_class('wallpaper-file-chooser')
        browser = box(width < 780, 12)
        browser.pack_start(chooser, True, True, 0)
        preview = Gtk.Image()
        preview_width, preview_height = (min(260, width // 4), 360) if width >= 780 else (240, 110)
        preview.set_size_request(preview_width, preview_height)
        preview_notice = label('Select an image to preview', 'muted', wrap=True)
        preview_notice.set_xalign(.5)
        preview_panel = box(True, 4)
        preview_panel.pack_start(preview, True, True, 0)
        preview_panel.pack_start(preview_notice, False, False, 0)
        browser.pack_start(preview_panel, False, False, 0)
        picker.pack_start(browser, True, True, 0)
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='poedeck-wallpaper-picker')
        preview_job = None

        def dismiss():
            self.close_wallpaper_picker = None
            self.wallpaper_location_entry = None
            worker.shutdown(wait=False, cancel_futures=True)
            picker.destroy()
            drawer.set_size_request(*previous_size)
            drawer.set_halign(previous_alignment[0])
            drawer.set_valign(previous_alignment[1])
            drawer.set_margin_start(previous_position[0])
            drawer.set_margin_top(previous_position[1])
            for child in previous_children:
                child.show()
            if rail_host:
                for edge, anchored in previous_anchors.items():
                    GtkLayerShell.set_anchor(host, edge, anchored)
                host.set_size_request(*previous_window_size)
                host.resize(*previous_window_size)

        def accept(filename):
            if filename and Path(filename).is_file():
                dismiss()
                on_selected(filename)
                return True
            return False

        def open_location():
            try:
                path = Path(location.get_text().strip()).expanduser()
                if path.is_absolute():
                    if path.is_dir() and chooser.set_current_folder(str(path)):
                        chooser.grab_focus()
                        return
                    if path.is_file():
                        image_format, _, _ = GdkPixbuf.Pixbuf.get_file_info(str(path))
                        if image_format and image_format.get_name() in ('png', 'jpeg') and chooser.set_filename(str(path)):
                            chooser.grab_focus()
                            return
                        location_error.set_text('Choose a readable PNG or JPEG image.')
                        location_error.show()
                        return
            except (OSError, RuntimeError, GLib.Error):
                pass
            location_error.set_text('Enter an accessible folder or image path.')
            location_error.show()

        location.connect('activate', lambda *_: open_location())
        location.connect('changed', lambda *_: location_error.hide())
        chooser.connect('current-folder-changed', lambda widget: location.set_text(widget.get_current_folder() or ''))
        location_row.pack_end(button('Go', open_location), False, False, 0)
        location_row.pack_end(shares, False, False, 0)

        def populate_shares(paths):
            if self.close_wallpaper_picker is dismiss:
                for path in paths:
                    shares.append(path, path)
                shares.set_sensitive(bool(paths))
            return False

        def open_share(widget):
            path = widget.get_active_id()
            if path:
                location.set_text(path)
                open_location()
                widget.set_active(0)

        shares.append('', 'Shares')
        shares.set_active(0)
        shares.set_sensitive(False)
        shares.connect('changed', open_share)

        def load_preview(filename):
            try:
                if Path(filename).stat().st_size > MAX_IMAGE_BYTES:
                    return None
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(filename, preview_width, preview_height, True)
                return pixbuf.apply_embedded_orientation()
            except (OSError, GLib.Error):
                return None

        def show_preview(job):
            if self.close_wallpaper_picker is dismiss and job is preview_job and not job.cancelled():
                pixbuf = job.result()
                preview.set_from_pixbuf(pixbuf)
                preview_notice.set_text('' if pixbuf else 'Preview unavailable')
            return False

        def update_selection(widget):
            nonlocal preview_job
            if self.close_wallpaper_picker is not dismiss:
                return
            if preview_job is not None:
                preview_job.cancel()
                preview_job = None
            filename = widget.get_filename()
            can_choose = bool(filename and Path(filename).is_file())
            confirm.set_sensitive(can_choose)
            preview.clear()
            preview_notice.set_text('Loading preview…' if can_choose else 'Select an image to preview')
            if can_choose:
                preview_job = worker.submit(load_preview, filename)
                preview_job.add_done_callback(lambda job: GLib.idle_add(show_preview, job))

        controls = box(False, 8)
        confirm = button('Choose', lambda: accept(chooser.get_filename()))
        confirm.set_sensitive(False)
        chooser.connect('selection-changed', update_selection)
        chooser.connect('file-activated', lambda *_: accept(chooser.get_filename()))
        controls.pack_end(confirm, False, False, 0)
        controls.pack_end(button('Cancel', dismiss), False, False, 0)
        picker.pack_end(controls, False, False, 0)

        self.close_wallpaper_picker = dismiss
        self.wallpaper_location_entry = location
        share_job = worker.submit(wallpaper_share_paths)
        share_job.add_done_callback(lambda job: None if job.cancelled() else GLib.idle_add(populate_shares, job.result()))
        for child in previous_children:
            child.hide()
        drawer.set_size_request(width, height)
        if rail_host:
            for edge in previous_anchors:
                GtkLayerShell.set_anchor(host, edge, False)
            host.set_size_request(width, height)
            host.resize(width, height)
        else:
            drawer.set_margin_start(0)
            drawer.set_margin_top(0)
            drawer.set_halign(Gtk.Align.CENTER)
            drawer.set_valign(Gtk.Align.CENTER)
        drawer.pack_start(picker, True, True, 0)
        picker.show_all()
        pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        folder = initial.parent if initial else Path(pictures) if pictures else Path.home()
        chooser.set_current_folder(str(folder if folder.is_dir() else Path.home()))
        if initial and initial.is_file():
            chooser.set_filename(str(initial))
        location.grab_focus()

    def reset_appearance(self):
        self.transaction.checkpoint(); self.deck_preferences['appearance']=deepcopy(DEFAULT_APPEARANCE)
        self.apply_appearance(); self.build_cards(); self.open_settings('Appearance')

    def weather_location_settings(self,parent,cfg):
        parent.pack_start(label('WEATHER LOCATION','heading'),False,False,0)
        selected=label(cfg.get('location') or ('Existing saved location' if cfg.get('latitude','')!='' else 'No location selected'),'muted',True)
        parent.pack_start(selected,False,False,0)
        line=box(False,6)
        entry=Gtk.Entry(); entry.set_placeholder_text('Town or city, e.g. Cambridge, United Kingdom')
        line.pack_start(entry,True,True,0)
        results=box(True,4)
        status=label('Search, then choose a matching place. Save to keep your choice.','muted',True)
        transaction=self.transaction; generation=self.drawer_generation
        request_version=[0]
        def choose(location):
            cfg.update(location); selected.set_text(location['location'])
            clear(results); status.set_text('Location selected. Save to apply.')
        def search():
            query=entry.get_text().strip()
            if len(query)<2:
                status.set_text('Enter at least two characters.'); return
            request_version[0]+=1; request=request_version[0]
            search_button.set_sensitive(False); clear(results); status.set_text('Searching…')
            def lookup():
                try: return search_weather_locations(query),''
                except Exception: return [],'Search unavailable. Check your connection and try again.'
            def deliver(value):
                if self.closing or self.transaction is not transaction or self.drawer_generation!=generation or request_version[0]!=request: return False
                search_button.set_sensitive(True)
                if entry.get_text().strip()!=query:
                    status.set_text('Search again for the edited name.'); return False
                locations,error=value
                status.set_text(error or ('Choose a place:' if locations else 'No matching places. Try a nearby city or add the country.'))
                for location in locations:
                    results.pack_start(button(location['location'],lambda location=location:choose(location)),False,False,0)
                results.show_all(); return False
            future=self.calendar_pool.submit(lookup)
            future.add_done_callback(lambda result: None if result.cancelled() else GLib.idle_add(deliver,result.result()))
        search_button=button('Search',search)
        line.pack_end(search_button,False,False,0)
        entry.connect('activate',lambda *_: search_button.clicked() if search_button.get_sensitive() else None)
        parent.pack_start(line,False,False,0)
        parent.pack_start(status,False,False,0)
        parent.pack_start(results,False,False,0)
        def remove():
            request_version[0]+=1; search_button.set_sensitive(True)
            cfg.update(location='',latitude='',longitude=''); selected.set_text('No location selected'); clear(results)
            status.set_text('Location cleared. Save to apply.')
        parent.pack_start(button('Clear weather location',remove),False,False,0)

    def open_app_launcher(self):
        if shutil.which('rofi') or shutil.which('walker'):
            self.run('desktop.py', 'launcher')
        else:
            self.message('Install Rofi or Walker to open the app launcher.')

    def move_favorite(self, source, group, target):
        profile = self.deck_preferences
        favorites = profile['favorite_apps']
        if (source not in favorites or source == target
                or (target is not None and target not in favorites)
                or (group is not None and group not in profile['favorite_rows'])):
            return False
        data = self.data if self.transaction else deepcopy(self.data)
        profile = data['deck_preferences']
        order = favorite_order(profile, getattr(self, 'app_catalog', {}), getattr(self, 'app_usage', {}))
        if self.transaction:
            self.transaction.checkpoint()
        profile['favorite_sort'] = 'manual'
        assignments = profile['favorite_row_assignments']
        source_group = assignments.pop(source, None)
        if target is None:
            order.remove(source)
            order.append(source)
            target_group = group
        else:
            first, second = order.index(source), order.index(target)
            order[first], order[second] = order[second], order[first]
            target_group = assignments.pop(target, None)
            if source_group is not None:
                assignments[target] = source_group
        if target_group is not None:
            assignments[source] = target_group
        profile['favorite_manual_order'] = order
        if not self.transaction:
            try:
                self.settings.save(data)
            except (ValueError, OSError) as exc:
                self.message('Could not save Favorite Apps: ' + str(exc))
                return False
        GLib.idle_add(self.refresh_favorite_order)
        return True

    def refresh_favorite_order(self):
        if 'favorites' in self.cards:
            self.cards['favorites'].render()
        if self.drawer.get_visible() and getattr(self, 'favorite_settings_generation', None) == self.drawer_generation:
            self.open_settings('Favorite Apps')
        return False

    def favorite_apps_settings(self, parent):
        self.favorite_settings_generation = self.drawer_generation
        favorites = self.deck_preferences['favorite_apps']
        groups = self.deck_preferences['favorite_rows']
        assignments = self.deck_preferences['favorite_row_assignments']
        catalog = getattr(self, 'app_catalog', {})

        def preview():
            if 'favorites' in self.cards:
                self.cards['favorites'].render()

        parent.pack_start(label('Rows · optional'), False, False, 0)
        def move_row(name, offset):
            index = groups.index(name)
            neighbor = index + offset
            if 0 <= neighbor < len(groups):
                self.transaction.checkpoint()
                groups[index], groups[neighbor] = groups[neighbor], groups[index]
                preview()
                self.open_settings('Add apps')

        for index, group in enumerate(groups):
            row = box(False, 6)
            row.pack_start(label(group, wrap=True), True, True, 0)

            def remove_row(name=group):
                self.transaction.checkpoint()
                groups.remove(name)
                for identifier, assigned in list(assignments.items()):
                    if assigned == name:
                        del assignments[identifier]
                preview()
                self.open_settings('Favorite Apps')

            row.pack_end(button('Remove', remove_row, 'Keep its apps in Ungrouped'), False, False, 0)
            for offset, symbol, direction in ((1, '↓', 'down'), (-1, '↑', 'up')):
                name = f'Move {group} {direction}'
                control = button(symbol, lambda target=group, delta=offset: move_row(target, delta), name)
                control.get_accessible().set_name(name)
                control.set_sensitive(0 <= index + offset < len(groups))
                row.pack_end(control, False, False, 0)
            parent.pack_start(row, False, False, 0)
        new_row = box(False, 6)
        description = Gtk.Entry(placeholder_text='Row description', max_length=50)
        new_row.pack_start(description, True, True, 0)

        def add_row():
            name = description.get_text().strip()
            if not name or not name.isprintable() or name in groups or len(groups) >= 20:
                self.message('Enter a unique row description. A layout can have up to 20 rows.')
                return
            self.transaction.checkpoint()
            groups.append(name)
            preview()
            self.open_settings('Favorite Apps')

        description.connect('activate', lambda _entry: add_row())
        new_row.pack_end(button('Add row', add_row), False, False, 0)
        parent.pack_start(new_row, False, False, 0)
        if not catalog:
            self.waiting_for_favorite_catalog = self.drawer_generation
        search = Gtk.SearchEntry(placeholder_text='Find an installed app')
        parent.pack_start(search, False, False, 0)
        parent.pack_start(label('Tick apps to add them to this deck. Untick them to remove them.',
                                wrap=True), False, False, 0)
        entries = Gtk.ListBox()
        entries.set_selection_mode(Gtk.SelectionMode.NONE)
        parent.pack_start(entries, False, False, 0)
        for identifier in dict.fromkeys([*favorites, *catalog]):
            title = catalog.get(identifier, {}).get('name', identifier.removesuffix('.desktop'))
            check = Gtk.CheckButton.new_with_label(title)
            check.set_active(identifier in favorites)
            item = Gtk.ListBoxRow()
            item.search_text = (title + ' ' + identifier).casefold()
            line = box(False, 6)
            line.pack_start(application_icon(catalog.get(identifier, {}).get('icon'), 26), False, False, 0)
            line.pack_start(check, True, True, 0)
            row_choice = Gtk.ComboBoxText()
            row_choice.get_accessible().set_name('Row for ' + title)
            row_choice.append('0', 'Ungrouped')
            for index, group in enumerate(groups, 1):
                row_choice.append(str(index), group)
            assigned = assignments.get(identifier)
            row_choice.set_active(groups.index(assigned) + 1 if assigned in groups else 0)
            row_choice.set_no_show_all(True)
            row_choice.set_visible(bool(groups) and identifier in favorites)
            line.pack_end(row_choice, False, False, 0)
            item.add(line)
            entries.add(item)

            def assign_row(widget, target=identifier):
                self.transaction.checkpoint()
                position = widget.get_active()
                if position > 0:
                    assignments[target] = groups[position - 1]
                else:
                    assignments.pop(target, None)
                preview()

            handler = row_choice.connect('changed', assign_row)

            def toggle(widget, target=identifier, choice=row_choice, assignment_handler=handler):
                enabled = widget.get_active()
                if enabled == (target in favorites):
                    return
                if enabled and len(favorites) >= 100:
                    widget.set_active(False)
                    self.message('Keep at most 100 favorite apps per deck.')
                    return
                self.transaction.checkpoint()
                if enabled:
                    favorites.append(target)
                else:
                    favorites.remove(target)
                    assignments.pop(target, None)
                    manual = self.deck_preferences['favorite_manual_order']
                    if target in manual:
                        manual.remove(target)
                    with choice.handler_block(assignment_handler):
                        choice.set_active(0)
                choice.set_visible(bool(groups) and enabled)
                preview()

            check.connect('toggled', toggle)
        if not catalog and not favorites:
            parent.pack_start(label('Reading installed applications…', 'muted'), False, False, 0)
        entries.set_filter_func(lambda item: search.get_text().strip().casefold() in item.search_text)
        search.connect('search-changed', lambda _entry: entries.invalidate_filter())

    def app_rail_settings(self, parent):
        appearance = self.deck_preferences['appearance']
        spins = {}

        def preview(key, value):
            previous = appearance[key]
            if value == previous:
                return
            bottom = appearance['app_rail_position'] == 'bottom'
            dimension = 'app_rail_bottom_height' if bottom else 'app_rail_width'
            changes = {key: value}
            if key == 'app_rail_position':
                sizes = appearance['app_rail_position_sizes']
                changes['app_rail_position_sizes'] = {
                    **sizes, previous: {setting: appearance[setting] for setting in APP_RAIL_POSITION_SIZES[previous]},
                }
                changes.update(sizes.get(value, {}))
            grow = (key == 'recent_icon_size' or
                    (key == 'recent_text_size' and appearance['app_rail_show_names'])) and value > previous
            zoom = appearance['scale']
            if grow and bottom and appearance[dimension] < APP_RAIL_COMPACT_HEIGHT:
                # Make room before compact mode scales the new icon down.
                draft = {**appearance, **changes}
                pixels = round(max(APP_RAIL_MIN_BOTTOM_ICON_SIZE, draft['recent_icon_size']) * zoom)
                pixels += self.compact_rail_overhead(self.dashboard_rail, draft)
                if pixels > round(appearance[dimension] * zoom):
                    changes[dimension] = min(APP_RAIL_COMPACT_HEIGHT, math.ceil(pixels / zoom))
            elif grow and not bottom and key == 'recent_icon_size':
                minimum = value + math.ceil(self.side_rail_icon_overhead(appearance) / zoom)
                changes[dimension] = min(APP_RAIL_MAX_WIDTH, max(appearance[dimension], minimum))
            self.transaction.checkpoint()
            appearance.update(changes)
            for setting, updated in changes.items():
                if setting != key and setting in spins:
                    control, handler = spins[setting]
                    with control.handler_block(handler):
                        control.set_value(updated)
            self.apply_appearance()
            if grow and (bottom or key == 'recent_text_size'):
                view = self.dashboard_rail
                # GTK measures the current font, padding, animation travel and workspace strip.
                if bottom:
                    required = self.bottom_rail_content_height(view)
                    limit = APP_RAIL_BOTTOM_HEIGHT[1]
                else:
                    required = view.rail_body.get_preferred_width().natural_width + 8
                    limit = APP_RAIL_MAX_WIDTH
                if required > round(appearance[dimension] * zoom):
                    appearance[dimension] = min(limit, math.ceil(required / zoom))
                    control, handler = spins[dimension]
                    with control.handler_block(handler):
                        control.set_value(appearance[dimension])
                    self.position_app_rail()
                    self.render_app_rail()
            self.schedule_allocate()

        def section(title):
            heading = label(title, 'heading')
            heading.set_margin_top(10)
            parent.pack_start(heading, False, False, 0)

        def controls(caption, widget):
            line = box(False, 8)
            line.pack_start(label(caption), True, True, 0)
            widget.get_accessible().set_name(caption)
            if isinstance(widget, Gtk.SpinButton):
                quicklauncher.pack_number(line, widget)
            else:
                line.pack_end(widget, False, False, 0)
            parent.pack_start(line, False, False, 0)
            return line

        def choice(caption, key, options):
            combo = Gtk.ComboBoxText()
            for value, title in options:
                combo.append(value, title)
            combo.set_active_id(appearance[key])
            combo.connect('changed', lambda widget: preview(key, widget.get_active_id()))
            controls(caption, combo)
            return combo

        def toggle(caption, key):
            check = Gtk.CheckButton(label=caption)
            check.set_active(appearance[key])
            check.connect('toggled', lambda widget: preview(key, widget.get_active()))
            parent.pack_start(check, False, False, 0)
            return check

        def spin(caption, key, limits, *, step=1):
            control = Gtk.SpinButton.new_with_range(*limits, step)
            control.set_numeric(True)
            control.set_value(appearance[key])
            read = control.get_value_as_int if step == 1 else control.get_value
            handler = control.connect('value-changed', lambda _widget: preview(key, read()))
            spins[key] = control, handler
            return control, controls(caption, control)

        section('Rail layout')
        toggle('Show app rail', 'show_recent_apps')
        blur = toggle('Blur behind the rail', 'app_rail_blur')
        blur.set_tooltip_text('Blur behind a detached or bottom rail. A joined side rail shares Frame blur.')
        mirror = None
        editor = self.ensure_hub_bar()
        parent.pack_start(label('Joined side rails share the Frame colour, opacity and blur strength.',
                                'muted', wrap=True), False, False, 0)
        quicklauncher.pack_blur_size(parent, editor.blur_adjustment)
        if not quicklauncher.is_hyprland():
            from gi.repository import GObject
            mirror = Gtk.CheckButton(label=editor.blur_toggle.get_label())
            editor.blur_toggle.bind_property('active', mirror, 'active',
                GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
            mirror.set_no_show_all(True)
            parent.pack_start(mirror, False, False, 0)
        else:
            parent.pack_start(label('Frame blur strength controls Hyprland blur for all blurred surfaces. '
                                    'Corner radius follows Hyprland.', 'muted', wrap=True), False, False, 0)
        blur.set_no_show_all(True)
        toggle('Show rail on all workspaces', 'app_rail_standalone')
        toggle('Show workspace strip', 'app_rail_show_workspaces')
        toggle('Show empty workspaces', 'app_rail_show_empty_workspaces')
        choice('Show apps', 'app_rail_mode', APP_RAIL_MODES.items())
        position = choice('Position', 'app_rail_position', (('left', 'Left'), ('right', 'Right'), ('bottom', 'Bottom')))
        choice('Alignment', 'app_rail_alignment', (('start', 'Top / Left'), ('center', 'Middle'), ('end', 'Bottom / Right')))
        _, side_width = spin('Side rail width', 'app_rail_width', (APP_RAIL_MIN_WIDTH, APP_RAIL_MAX_WIDTH))
        _, bottom_width = spin('Bottom rail width (%)', 'app_rail_bottom_width', APP_RAIL_BOTTOM_WIDTH)
        height_control, bottom_height = spin('Bottom rail height (px)', 'app_rail_bottom_height', APP_RAIL_BOTTOM_HEIGHT)
        height_control.set_tooltip_text('Short rails shrink icons only when needed. Increasing height keeps the selected icon size.')

        def update_dimensions(widget):
            bottom = widget.get_active_id() == 'bottom'
            side_width.set_sensitive(not bottom)
            bottom_width.set_sensitive(bottom)
            bottom_height.set_sensitive(bottom)
            icon_size, handler = spins['recent_icon_size']
            minimum = APP_RAIL_MIN_BOTTOM_ICON_SIZE if bottom else 16
            with icon_size.handler_block(handler):
                icon_size.set_range(minimum, 80)
                icon_size.set_value(max(minimum, appearance['recent_icon_size']))

        section('Icons and labels')
        toggle('Show app names', 'app_rail_show_names')
        spin('App icon size', 'recent_icon_size', (16, 80))
        position.connect('changed', update_dimensions)
        update_dimensions(position)
        spin('App text size', 'recent_text_size', (1, 48))
        choice('App animation', 'app_rail_effect',
               (('highlight', 'Highlight'), ('bounce', 'Bounce'), ('wiggle', 'Wiggle'), ('none', 'Off')))

        section('Rail appearance')
        spin('Workspace text size', 'app_rail_workspace_text', (1, 54))
        choice('Running indicator', 'rail_indicator', RAIL_INDICATORS.items())
        shared = label('This rail uses PoeDeck Frame settings for rounding, opacity, blur, edges and control style.',
                       'muted', wrap=True)
        standalone = box(True, 8)
        for group in (shared, standalone):
            parent.pack_start(group, False, False, 0)
        outer, parent = parent, standalone
        toggle('Sleek controls', 'app_rail_sleek')
        choice('Rail density', 'app_rail_density', [('compact', 'Compact'), ('comfortable', 'Comfortable'),
                                                    ('spacious', 'Spacious')])
        if not quicklauncher.is_hyprland():
            rounding, _ = spin('Rail rounding', 'app_rail_radius', (0, 64))
            rounding.set_tooltip_text('Up to half the rail thickness.')
        toggle('Highlight rail edges', 'app_rail_edge')
        toggle('Transparent rail border', 'app_rail_transparent_border')
        opacity = Gtk.SpinButton.new_with_range(0, 1, .05)
        opacity.set_digits(2)
        opacity.set_tooltip_text('Fade the rail background and border without fading the apps')
        layout_opacity = appearance['opacity']
        opacity.set_value(layout_opacity if appearance['app_rail_opacity'] is None else appearance['app_rail_opacity'])
        handler = opacity.connect('value-changed', lambda widget: preview('app_rail_opacity', widget.get_value()))

        def reset_opacity():
            preview('app_rail_opacity', None)
            with opacity.handler_block(handler):
                opacity.set_value(layout_opacity)

        line = controls('Rail opacity', opacity)
        line.pack_end(button('Use deck opacity', reset_opacity), False, False, 0)
        parent = outer
        standalone.show_all()
        shared.set_no_show_all(True)
        standalone.set_no_show_all(True)

        def update_style_controls(*_):
            merged = self.gradient_settings[3] and position.get_active_id() != 'bottom'
            blur.set_visible(not merged and not quicklauncher.is_hyprland())
            if mirror is not None:
                mirror.set_visible(merged)
            shared.set_visible(merged)
            standalone.set_visible(not merged)

        position.connect('changed', update_style_controls)
        update_style_controls()
        tile_opacity, _ = spin('App box opacity', 'app_tile_opacity', (0, 1), step=.05)
        tile_opacity.set_digits(2)
        if not quicklauncher.is_hyprland():
            spin('App box rounding', 'app_tile_radius', (0, CARD_RADIUS_LIMIT))

    def card_settings(self,parent):
        parent.pack_start(label('Choose cards for this profile. New cards use free space first. If the dashboard is full, the cards in a column share the space. Hidden cards remember their slot.',wrap=True),False,False,0)
        for key,(title,description) in CARDS.items():
            check=Gtk.CheckButton.new_with_label(title); check.set_active(key in self.profile['visible'])
            check.set_tooltip_text(description)
            def toggle(widget,k=key):
                if self.toggle_card(k,widget.get_active()) is False:widget.set_active(k in self.profile['visible'])
            check.connect('toggled',toggle)
            parent.pack_start(check,False,False,0)
    def card_integration_settings(self, parent, key):
        integrations = self.data['integrations']
        if key == 'weather':
            self.weather_location_settings(parent, integrations['weather'])
            return
        options = {
            'projects': (('Project folders (one absolute path or ~/ path per line)', 'paths', False),),
            'feeds': (('RSS / Atom URLs (one per line)', 'urls', False),),
            'nas': (('NAS JSON URL', 'url', False), ('NAS bearer token (optional)', 'token', True)),
            'remote': (('Remote machine JSON URL', 'url', False), ('Remote bearer token (optional)', 'token', True)),
        }
        if key not in options:
            return
        parent.pack_start(label('Data source', 'heading'), False, False, 0)
        config = integrations.setdefault(key, {})
        for title, field, secret in options[key]:
            parent.pack_start(label(title, 'muted'), False, False, 0)
            if field in ('urls', 'paths'):
                widget = Gtk.TextView()
                widget.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                widget.set_size_request(-1, 90)
                widget.get_accessible().set_name(title)
                buffer = widget.get_buffer()
                buffer.set_text(config.get(field, ''))

                def edited(buffer, setting=field):
                    config[setting] = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

                buffer.connect('changed', edited)
            else:
                widget = Gtk.Entry()
                widget.set_text(str(config.get(field, '')))
                widget.set_visibility(not secret)
                widget.get_accessible().set_name(title)
                widget.connect('changed', lambda entry, setting=field: config.update({setting: entry.get_text().strip()}))
            parent.pack_start(widget, False, False, 0)
        if key in ('nas', 'remote'):
            parent.pack_start(label('The endpoint should return a JSON object with fields to display.', wrap=True),
                              False, False, 0)

    def health_settings(self, parent):
        parent.pack_start(label('Choose what the health bar should report on this system.', wrap=True),
                          False, False, 0)
        checks = self.data['health_checks']
        for key, title in HEALTH_CHECKS.items():
            check = Gtk.CheckButton.new_with_label(title)
            check.set_active(key in checks)

            def toggle(widget, category=key):
                if widget.get_active():
                    checks.append(category)
                else:
                    checks.remove(category)

            check.connect('toggled', toggle)
            parent.pack_start(check, False, False, 0)
        parent.pack_start(label('MONITORED SHARE PATHS','heading'),False,False,0)
        expected=Gtk.Entry(); expected.set_text(', '.join(self.data.get('expected_shares',[])))
        expected.set_placeholder_text('/mnt/media, /mnt/backups')
        expected.connect('changed',lambda widget:self.data.update(expected_shares=[p.strip() for p in widget.get_text().split(',') if p.strip()]))
        parent.pack_start(expected,False,False,0)
        parent.pack_start(label('VPN CONNECTIONS TO MONITOR','heading'),False,False,0)
        for key,title in [('tailscale','Tailscale'),('proton','Proton VPN')]:
            check=Gtk.CheckButton.new_with_label(title)
            check.set_active(key in self.data.get('expected_vpns',[]))
            def changed(widget,name=key):
                monitored=self.data.setdefault('expected_vpns',[])
                if widget.get_active() and name not in monitored: monitored.append(name)
                elif not widget.get_active() and name in monitored: monitored.remove(name)
            check.connect('toggled',changed); parent.pack_start(check,False,False,0)


    def fit_cards_to_screen(self):
        width,_=self.canvas_size
        height=max(1,self.board_view.get_allocated_height())
        gap=self.deck_preferences['appearance']['spacing']*self.deck_preferences['appearance'].get('scale',1)
        minima={key:(max(80,card.content.get_preferred_width()[0]+2),
                     max(100,card.content.get_preferred_height()[0]+2)) for key,card in self.cards.items()}
        plan=fill_layout(self.layout,width,height,gap,minima)
        if plan is None:
            self.message('The cards cannot fit at their minimum sizes. Hide a card or reduce the spacing.');return False
        autosave=self.transaction is None
        self.begin()
        self.transaction.checkpoint()
        self.canvas_size=(width,height);self.layout=plan;self.store_layout()
        self.board.set_size_request(width,round(height));self.fixed.set_size_request(width,round(height))
        self.reflow()
        if autosave:
            self.save()
            if self.transaction is None:
                self.message('Cards fitted and saved at the configured spacing');return True
            error=self.status.get_text()
            self.edit_layout();self.message(error)
            return False
        self.edit_layout()
        self.message('Cards fitted at the configured spacing · Save to keep, or Undo to restore')
        return True

    def toggle_card(self,key,enabled):
        visible=self.profile['visible']
        if enabled==(key in visible):return True
        self.transaction.checkpoint()
        self.store_layout()
        saved=self.profile['layouts'][self.display_key]
        if enabled:
            width,height=self.canvas_size
            viewport=max(1,self.board_view.get_allocated_height())
            plan=deepcopy(self.layout)
            minima={name:card.content.get_preferred_height()[0]+2 for name,card in self.cards.items()}
            probe=Card(self,key);minima[key]=probe.content.get_preferred_height()[0]+2;probe.destroy()
            previous=saved.get(key)
            gap=self.deck_preferences['appearance']['spacing']*self.deck_preferences['appearance'].get('scale',1)
            if height>viewport+4:
                plan,height=fit_layout_height(plan,width,height,viewport,gap,minima)
            if plan is None:
                self.message('Not enough room at the cards’ minimum sizes. Hide a card or reduce the spacing.');return False
            if previous and previous[3]*height>=max(100,minima[key]) and valid_move(key,previous,plan) and all(spaced(previous,r,width,height,gap) for r in plan.values()):plan[key]=deepcopy(previous)
            else:plan,height=insert_card(key,plan,width,height,gap,minimums=minima)
            if plan is None:
                self.message('Not enough room at the cards’ minimum sizes. Hide a card or reduce the spacing.');return False
            self.canvas_size=(width,height)
            self.board.set_size_request(width,round(height));self.fixed.set_size_request(width,round(height))
            saved.update(plan)
            self.profile.setdefault('layout_sizes',{})[self.display_key]=[width,height]
            visible.append(key)
        else:
            height = self.canvas_size[1]
            gap = self.deck_preferences['appearance']['spacing'] * self.deck_preferences['appearance'].get('scale', 1)
            if key in self.layout:
                saved.update(reclaim_card_space(key, self.layout, height, gap))
            visible.remove(key)
        self.build_cards()
        return True

    def deck_settings(self, parent):
        self.organizer_settings(parent, 'deck', self.data['active_deck'], bool(self.data['inactive_decks']))

    def profile_settings(self, parent):
        parent.pack_start(label('Layouts control which cards are visible and where they appear.', 'muted'), False, False, 0)
        self.organizer_settings(parent, 'layout', self.data['active_profile'], len(self.data['profiles']) > 1)

    def organizer_settings(self, parent, kind, current, removable):
        parent.pack_start(label(f'Current {kind}: {current}', 'heading'), False, False, 0)
        for action, title in (('add', 'Add'), ('rename', 'Rename'), ('duplicate', 'Duplicate'), ('remove', 'Remove')):
            control = button(f'{title} {kind}', lambda operation=action: self.organizer_action(kind, operation))
            control.set_sensitive(action != 'remove' or removable)
            parent.pack_start(control, False, False, 0)

    def organizer_target_picker(self, kind, action):
        is_deck = kind == 'deck'
        current = self.data['active_deck' if is_deck else 'active_profile']
        names = deck_names(self.data) if is_deck else sorted(self.data['profiles'], key=str.casefold)
        content = self.drawer_page(f'Choose a {kind} to {action}', editable=False,
                                   reopen=lambda: self.organizer_target_picker(kind, action))
        ordered = [current, *(name for name in names if name != current)]
        for name in ordered:
            title = f'{name} (current)' if name == current else name
            content.pack_start(button(title, lambda target=name: self.organizer_action(kind, action, target)),
                               False, False, 0)
        reveal(self.drawer)

    def organizer_action(self, kind, action, target=None):
        if action in ('rename', 'remove') and target is None:
            self.organizer_target_picker(kind, action)
            return
        is_deck = kind == 'deck'
        current = self.data['active_deck' if is_deck else 'active_profile']
        caption = {'add': 'Add', 'rename': 'Rename', 'duplicate': 'Duplicate', 'remove': 'Remove'}[action]
        content = self.drawer_page(f'{caption} {kind}', editable=False,
                                   reopen=lambda: self.organizer_action(kind, action, target), footer=False)
        name = template = None
        if action == 'remove':
            description = f'Remove “{target}” and its layouts?' if is_deck else f'Remove “{target}”?'
            content.pack_start(label(description, wrap=True), False, False, 0)
        else:
            name = Gtk.Entry(placeholder_text=f'{kind.capitalize()} name')
            name.set_max_length(40)
            name.get_accessible().set_name(f'{kind.capitalize()} name')
            if action == 'rename':
                name.set_text(target)
            elif action == 'duplicate':
                name.set_text(f'{current[:35]} copy')
            content.pack_start(name, False, False, 0)
            if is_deck and action == 'add':
                template = Gtk.ComboBoxText()
                template.get_accessible().set_name('Deck template')
                for preset in DECK_TEMPLATES:
                    template.append(preset, preset)
                template.set_active_id('Blank')
                content.pack_start(template, False, False, 0)
            elif action == 'add':
                content.pack_start(label('Starts with the current layout’s visible cards and uses the deck’s settings.', wrap=True),
                                   False, False, 0)

        feedback = label('', 'warning', wrap=True)
        content.pack_start(feedback, False, False, 0)

        def apply():
            if not self.transaction:
                return
            draft = deepcopy(self.data)
            entered = name.get_text().strip() if name is not None else ''
            try:
                if is_deck:
                    change_deck(draft, action, entered, template.get_active_id() if template else 'Blank', target=target)
                else:
                    self.change_layout(draft, action, entered, target=target)
            except ValueError as exc:
                feedback.set_text(str(exc))
                return
            previous = self.transaction.data
            self.transaction.data = draft
            self.save()
            if self.transaction:
                self.transaction.data = previous
                feedback.set_text(self.status.get_text())

        controls = box(False, 8)
        controls.pack_start(button('Remove' if action == 'remove' else 'Save', apply), False, False, 0)
        controls.pack_start(button('Cancel', self.close_panel), False, False, 0)
        content.pack_start(controls, False, False, 0)
        reveal(self.drawer)
        if name is not None:
            name.connect('activate', lambda *_: apply())
            name.grab_focus()
            if action == 'rename':
                name.select_region(0, -1)

    @staticmethod
    def change_layout(data, action, name, *, target=None):
        profiles, current = data['profiles'], data['active_profile']
        target = current if target is None else target
        if action in ('rename', 'remove') and target not in profiles:
            raise ValueError('That layout no longer exists')
        if action == 'remove':
            if len(profiles) == 1:
                raise ValueError('Keep at least one layout')
            del profiles[target]
            if target == current:
                data['active_profile'] = next(iter(profiles))
            return
        if not name or len(name) > 40 or not name.isprintable():
            raise ValueError('Choose a layout name with 1–40 printable characters')
        if action == 'rename' and name == target:
            return
        if any(existing.casefold() == name.casefold() for existing in profiles
               if action != 'rename' or existing != target):
            raise ValueError('That layout name already exists')
        if action == 'rename':
            profiles[name] = profiles.pop(target)
            if target == current:
                data['active_profile'] = name
            return
        else:
            if len(profiles) >= 30:
                raise ValueError('You can keep up to 30 layouts')
            profiles[name] = (deepcopy(profiles[current]) if action == 'duplicate'
                              else {'visible': list(profiles[current]['visible']), 'layouts': {}})
        data['active_profile'] = name

    def edit_layout_profile(self, action, name=''):
        draft = deepcopy(self.data)
        try:
            self.change_layout(draft, action, name.strip())
        except ValueError as exc:
            self.message(str(exc))
            return
        self.transaction.checkpoint()
        self.transaction.data = draft
        self.populate_profiles()
        self.apply_appearance()
        self.build_cards()
        self.open_settings('Layouts')

    def card_interval_controls(self,parent,source,title):
        line=box(False,6);line.pack_start(label(title),True,True,0)
        controls=box(False,8)
        entry=Gtk.Entry();entry.set_width_chars(5);entry.set_max_width_chars(6)
        entry.set_alignment(.5);entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
        entry.set_text(str(self.deck_preferences['refresh'].get(source,REFRESH[source])))
        entry.get_accessible().set_name(title+' refresh interval in seconds')
        def change(delta):
            value=self.deck_preferences['refresh'].get(source,REFRESH[source])
            entry.set_text(str(max(1,min(86400,value+delta))))
        minus=button('−',lambda:change(-1),'Refresh more often')
        plus=button('+',lambda:change(1),'Refresh less often')
        minus.get_accessible().set_name('Decrease '+title+' refresh interval')
        plus.get_accessible().set_name('Increase '+title+' refresh interval')
        def edited(widget):
            text=widget.get_text().strip()
            value=int(text) if text.isdecimal() and len(text)<=5 else 0
            valid=1<=value<=86400
            style=widget.get_style_context()
            if valid:
                self.set_interval(source,value);style.remove_class('warning')
            else:style.add_class('warning')
            current=self.deck_preferences['refresh'].get(source,REFRESH[source])
            minus.set_sensitive(current>1);plus.set_sensitive(current<86400)
        # A logarithmic scale keeps short intervals usable across the full day.
        slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, math.log(86400), .001)
        slider.get_accessible().set_name('Adjust ' + title + ' refresh interval')
        slider.set_draw_value(False)
        slider.set_size_request(110, -1)
        def slide(widget):
            entry.set_text(str(round(math.exp(widget.get_value()))))
        slide_handler = slider.connect('value-changed', slide)
        def sync_slider(widget):
            with slider.handler_block(slide_handler):
                slider.set_value(math.log(self.deck_preferences['refresh'].get(source, REFRESH[source])))
        entry.connect('changed',edited)
        entry.connect('changed',sync_slider)
        sync_slider(entry)
        line.pack_start(slider, True, True, 0)
        entry.connect('focus-out-event',lambda widget,event:(widget.set_text(str(self.deck_preferences['refresh'].get(source,REFRESH[source]))),False)[1])
        entry.set_tooltip_text('Seconds between updates · enter a value from 1 to 86400')
        edited(entry)
        for control in (minus,entry,plus,label('sec','muted')):controls.pack_start(control,False,False,0)
        line.pack_end(controls,False,False,0);parent.pack_start(line,False,False,0)

    def card_menu(self, card):
        self.enter_hub()
        key = card.key
        self.begin()
        self.editing = False
        self.control_stack.set_visible_child(self.healthbar)
        for item in self.cards.values():
            item.set_editing(False)
        title = CARDS[key][0] + ' - Settings'
        content = self.drawer_page(title, reopen=lambda: self.card_menu(self.cards.get(key, card)))
        errors = [(SOURCE_TITLES.get(source, source), self.samples.get(source, {}).get('error'))
                  for source in SOURCES.get(key, ())]
        errors = [(source, error) for source, error in errors if error]
        if key == 'system' or errors:
            content.pack_start(label('Details', 'heading'), False, False, 0)
            if key == 'system':
                content.pack_start(button('Open update list', lambda: self.run('launch.sh', 'updates')),
                                   False, False, 0)
            for source, error in errors:
                content.pack_start(label(f'{source}: {error}', 'warning', wrap=True), False, False, 0)
        def disable():
            if self.toggle_card(key, False):
                disable_button.set_sensitive(False)
                self.message(f'{CARDS[key][0]} hidden in this preview · Save to keep, or Cancel to restore')

        disable_button = button('Disable this card', disable,
                                'Hide this card in the current layout. Save to keep the change.')
        disable_button.set_sensitive(key in self.profile['visible'])
        content.pack_start(disable_button, False, False, 0)
        self.card_options(content, key)
        reveal(self.drawer)
        self.message('Changes remain a preview until you Save · Cancel restores previous settings')

    def favorite_order_control(self):
        menu = Gtk.MenuButton(label='Order cards')
        popover = Gtk.Popover.new(menu)
        menu.set_popover(popover)
        content = box(True, 8)
        content.set_border_width(10)
        sorting = Gtk.ComboBoxText()
        for key, title in FAVORITE_SORTS.items():
            sorting.append(key, title)
        sorting.set_active_id(self.deck_preferences['favorite_sort'])
        sorting.get_accessible().set_name('Sort favorite apps')
        content.pack_start(sorting, False, False, 0)
        content.pack_start(label('Drag one app onto another to swap them and keep the new order.',
                                 'muted', wrap=True), False, False, 0)

        def change_sort(widget):
            mode = widget.get_active_id()
            if not mode or mode == self.deck_preferences['favorite_sort']:
                return
            self.transaction.checkpoint()
            self.deck_preferences['favorite_sort'] = mode
            if 'favorites' in self.cards:
                self.cards['favorites'].render()

        sorting.connect('changed', change_sort)
        popover.add(content)
        content.show_all()
        return menu

    def card_opacity_control(self, parent, key):
        line = box(False, 8)
        line.pack_start(label('Card opacity'), True, True, 0)
        opacity = Gtk.SpinButton.new_with_range(0, 1, .05)
        opacity.set_digits(2)
        opacity.get_accessible().set_name('Card opacity')
        layout = self.deck_preferences['appearance']['opacity']
        opacity.set_value(self.deck_preferences.get('card_opacity', {}).get(key, layout))

        def set_opacity(value):
            overrides = self.deck_preferences.setdefault('card_opacity', {})
            if overrides.get(key) == value:
                return
            self.transaction.checkpoint()
            if value is None:
                overrides.pop(key, None)
            else:
                overrides[key] = value
            self.apply_appearance()

        handler = opacity.connect('value-changed', lambda widget: set_opacity(widget.get_value()))

        def reset():
            set_opacity(None)
            with opacity.handler_block(handler):
                opacity.set_value(layout)

        line.pack_end(button('Use deck opacity', reset), False, False, 0)
        quicklauncher.pack_number(line, opacity)
        parent.pack_start(line, False, False, 0)

    def card_options(self, parent, key):
        self.card_integration_settings(parent, key)
        if key == 'favorites':
            actions = box(False, 8)
            actions.pack_start(self.favorite_order_control(), True, True, 0)
            actions.pack_start(button('Add apps', lambda: self.open_settings('Add apps'),
                                      'Choose installed apps and organize them into rows'), True, True, 0)
            parent.pack_start(actions, False, False, 0)
            self.favorite_icon_setting(parent)
            self.card_opacity_control(parent, key)
        elif key == 'player':
            parent.pack_start(button('Spotify connection', self.spotify_library_settings), False, False, 0)
        sources = SOURCES.get(key, ())
        if sources:
            parent.pack_start(label('Refresh intervals', 'heading'), False, False, 0)
            for source in sources:
                self.card_interval_controls(parent, source, SOURCE_TITLES.get(source, CARDS[key][0]))
        self.card_colour_controls(parent, key)

    def favorite_icon_setting(self, parent):
        line = box(False, 8)
        line.pack_start(label('Icon effect'), True, True, 0)
        choices = Gtk.ComboBoxText()
        choices.get_accessible().set_name('Favorite Apps icon effect')
        for mode, title in (('none', 'Static'), ('bounce', 'Bounce'), ('wiggle', 'Wiggle')):
            choices.append(mode, title)
        choices.set_active_id(self.deck_preferences['appearance']['favorite_icon_effect'])

        def preview(widget):
            effect = widget.get_active_id()
            if not effect or effect == self.deck_preferences['appearance']['favorite_icon_effect']:
                return
            self.transaction.checkpoint()
            self.deck_preferences['appearance']['favorite_icon_effect'] = effect
            if 'favorites' in self.cards:
                self.cards['favorites'].render()

        choices.connect('changed', preview)
        line.pack_end(choices, False, False, 0)
        parent.pack_start(line, False, False, 0)

    def card_colour_settings(self,parent):
        appearance = self.deck_preferences['appearance']
        glass = Gtk.CheckButton(label='Glass cards', active=appearance['card_glass'])
        def toggle_glass(widget):
            self.transaction.checkpoint()
            appearance['card_glass'] = widget.get_active()
            self.apply_appearance()
        glass.connect('toggled', toggle_glass)
        parent.pack_start(glass, False, False, 0)
        parent.pack_start(label('Glass uses the opacity below and any individual card opacity settings. '
                                'Switch it off for solid cards.', 'muted', wrap=True), False, False, 0)
        if quicklauncher.is_hyprland():
            parent.pack_start(label('Dashboard blur and corners follow Hyprland.', 'muted'), False, False, 0)
        else:
            editor = self.ensure_hub_bar()
            if hasattr(editor, 'blur_adjustment'):
                quicklauncher.pack_blur_size(parent, editor.blur_adjustment)
            blur_row = box(False, 8)
            blur_row.pack_start(label('Dashboard blur'), True, True, 0)
            blur = Gtk.ComboBoxText()
            blur.get_accessible().set_name('Dashboard blur')
            for mode, title in DASHBOARD_BLUR.items():
                blur.append(mode, title)
            blur.set_active_id(appearance['dashboard_blur'])

            def preview_blur(widget):
                self.transaction.checkpoint()
                appearance['dashboard_blur'] = widget.get_active_id()
                (self.tint_window or self.window).queue_draw()

            blur.connect('changed', preview_blur)
            blur_row.pack_end(blur, False, False, 0)
            parent.pack_start(blur_row, False, False, 0)

        text_row = box(False, 8)
        text_row.pack_start(label('Text colour'), True, True, 0)
        choices = Gtk.ComboBoxText()
        choices.get_accessible().set_name('Text colour')
        for mode, title in (('auto', 'Automatic'), ('dark', 'Dark'), ('light', 'Light')):
            choices.append(mode, title)
        choices.set_active_id(self.deck_preferences['appearance']['text_colour'])

        def preview_text_colour(widget):
            mode = widget.get_active_id()
            appearance = self.deck_preferences['appearance']
            if mode is None or mode == appearance['text_colour']:
                return
            self.transaction.checkpoint()
            appearance['text_colour'] = mode
            self.apply_appearance()

        choices.connect('changed', preview_text_colour)
        text_row.pack_end(choices, False, False, 0)
        parent.pack_start(text_row, False, False, 0)

        opacity_row = box(False, 8)
        opacity_row.pack_start(label('Background opacity'), True, True, 0)
        opacity = Gtk.SpinButton.new_with_range(0, 1, .05)
        opacity.set_digits(2)
        opacity.set_value(self.deck_preferences['appearance']['opacity'])
        opacity.get_accessible().set_name('Background opacity')
        quicklauncher.pack_number(opacity_row, opacity)
        parent.pack_start(opacity_row, False, False, 0)

        def change_opacity(widget):
            self.transaction.checkpoint()
            self.deck_preferences['appearance']['opacity'] = widget.get_value()
            self.apply_appearance()

        opacity.connect('value-changed', change_opacity)
        parent.pack_start(label('Choose All cards to replace every individual background colour, including Recent Apps and any cards you add later. You can customise individual cards again afterwards. Save keeps the preview; Cancel restores your previous colours.',wrap=True),False,False,0)
        target=Gtk.ComboBoxText()
        target.append('all','All cards')
        for key,(title,_) in CARDS.items():target.append(key,title)
        target.set_active_id('all')
        target.get_accessible().set_name('Card colour target')
        parent.pack_start(target,False,False,0)
        controls=box(True,8);parent.pack_start(controls,False,False,0)
        def selected(widget):
            clear(controls)
            self.card_colour_controls(controls,None if widget.get_active_id()=='all' else widget.get_active_id(),expanded=True)
            controls.show_all()
        target.connect('changed',selected)
        selected(target)

    def card_colour_controls(self,parent,key=None,expanded=False):
        parent.pack_start(label('BACKGROUND COLOUR','heading'),False,False,0)
        colour=Gtk.ColorChooserWidget()
        colour.set_use_alpha(False)
        colours=self.deck_preferences.get('card_colors',{})
        default = self.deck_preferences.get('card_background') or self.theme['card']
        initial = colours.get(key, default)
        rgba=Gdk.RGBA();rgba.parse(initial);colour.set_rgba(rgba)
        colour.get_accessible().set_name('All cards background colour' if key is None else 'Card background colour')
        def chosen(widget,*_):
            value=widget.get_rgba()
            self.set_card_color(key,'#{:02x}{:02x}{:02x}'.format(
                round(value.red*255),round(value.green*255),round(value.blue*255)))
        handler=colour.connect('notify::rgba',chosen)
        palette=Gtk.Expander(label='Choose background colour')
        palette.set_expanded(expanded)
        palette_body=box(True,6)
        palette_body.pack_start(colour,False,False,0)
        if key is None:
            palette_body.pack_start(button('Apply selected colour to all cards',lambda:chosen(colour)),False,False,0)
        palette.add(palette_body);parent.pack_start(palette,False,False,0)
        parent.pack_start(label('Colour selections preview immediately. Save to keep them.',style='muted',wrap=True),False,False,0)
        def reset():
            self.set_card_color(key,None)
            with colour.handler_block(handler):
                rgba=Gdk.RGBA();rgba.parse(self.deck_preferences.get('card_background') or self.theme['card']);colour.set_rgba(rgba)
        parent.pack_start(button('Use theme default for all cards' if key is None else 'Use deck background',reset),False,False,0)

    def set_card_color(self,key,value):
        colours = self.deck_preferences.get('card_colors', {}).copy()
        background = self.deck_preferences.get('card_background')
        if key is None:
            background = value
            colours.clear()
        elif value is None:
            colours.pop(key, None)
        else:
            colours[key] = value
        if background == self.deck_preferences.get('card_background') and colours == self.deck_preferences.get('card_colors', {}):
            return
        self.transaction.checkpoint()
        self.deck_preferences['card_background'] = background
        self.deck_preferences['card_colors'] = colours
        self.apply_appearance()
        self.update_edit_buttons()

    def refresh_card(self,key):
        if key=='snapshots':
            self.snapshot_action('list'); return
        if key == 'poedeck':
            self.cards[key].render(); return
        if key == 'shares' and self.mount_result.get('failed'):
            if self.status.get_text() == self.mount_result.get('message'):
                self.status.set_text('')
            self.show_mount_result('')
        for source in SOURCES.get(key,()): self.engine.request(source)

    def snapshot_page(self, title, reopen):
        if self.transaction:
            self.message('Save or cancel your dashboard edits before managing snapshots.'); return None
        if self.snapshot_busy:
            self.message('Wait for the current snapshot operation to finish.'); return None
        parent=self.drawer_page(title, editable=False, reopen=reopen)
        self.snapshot_form=parent
        reveal(self.drawer)
        return parent

    def snapshot_data(self):
        return self.samples.get('snapshots',{}).get('value') or {}

    def open_timeshift(self):
        if self.snapshot_busy:
            self.message('Wait for the current snapshot operation to finish.'); return
        try:
            subprocess.Popen(['/usr/bin/timeshift-launcher'],stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,start_new_session=True)
        except OSError as exc: self.message('Could not open Timeshift: '+str(exc))

    def show_snapshots(self):
        parent=self.snapshot_page('Snapshots', self.show_snapshots)
        if parent is None:return
        data=self.snapshot_data()
        if data.get('list_loaded'):
            checked=datetime.datetime.fromtimestamp(data['checked']).strftime('%d %b %Y, %H:%M:%S')
            parent.pack_start(label('Snapshot list checked '+checked+'. Refresh to include changes made by Timeshift or its scheduler.','muted',True),False,False,0)
        else:
            parent.pack_start(label('Load the snapshot list using administrator authentication. Background checks never request a password.',wrap=True),False,False,0)
        parent.pack_start(button('Refresh snapshot list',lambda:self.snapshot_action('list')),False,False,0)
        controls=box(False,6)
        controls.set_homogeneous(True)
        controls.pack_start(button('Create snapshot',self.show_snapshot_create),True,True,0)
        controls.pack_start(button('Schedule',self.show_snapshot_schedule),True,True,0)
        parent.pack_start(controls,False,False,0)
        if data.get('list_loaded') and not data.get('items'):
            parent.pack_start(label('No snapshots found on the configured snapshot device.','muted',True),False,False,0)
        for item in data.get('items',[]):
            entry=box(True,4)
            entry.pack_start(label(snapshot_display_date(item['name']),'heading'),False,False,0)
            entry.pack_start(label(item.get('description') or 'No description',wrap=True),False,False,0)
            entry.pack_start(label(snapshot_types(item),'muted'),False,False,0)
            entry.pack_start(button('Delete snapshot',lambda item=deepcopy(item):self.confirm_snapshot_delete(item)),False,False,0)
            parent.pack_start(entry,False,False,4)
        parent.pack_start(button('Open Timeshift',self.open_timeshift),False,False,0)
        parent.show_all()

    def show_snapshot_create(self):
        parent=self.snapshot_page('Create snapshot', self.show_snapshot_create)
        if parent is None:return
        parent.pack_start(label('Create a manual snapshot on your configured Timeshift device. Administrator authentication is required.',wrap=True),False,False,0)
        entry=Gtk.Entry();entry.set_placeholder_text('Description, e.g. Before updating packages')
        entry.set_max_length(200);entry.get_accessible().set_name('Snapshot description')
        parent.pack_start(entry,False,False,0)
        parent.pack_start(button('Create snapshot',lambda:self.snapshot_action('create',{'description':entry.get_text()})),False,False,0)
        parent.pack_start(button('Back to snapshots', self.close_panel if self.drawer_history else self.show_snapshots),False,False,0)
        parent.show_all();entry.grab_focus()

    def confirm_snapshot_delete(self,item):
        parent=self.snapshot_page('Delete snapshot?', lambda: self.confirm_snapshot_delete(item))
        if parent is None:return
        parent.pack_start(label(item['name'].replace('_',' '),'heading'),False,False,0)
        parent.pack_start(label(item.get('description') or 'No description',wrap=True),False,False,0)
        parent.pack_start(label('This permanently removes this snapshot and its recovery point. Your current files are kept. Administrator authentication is required.',wrap=True),False,False,0)
        parent.pack_start(button('Permanently delete snapshot',lambda:self.snapshot_action('delete',{'name':item['name']})),False,False,0)
        parent.pack_start(button('Keep snapshot',self.close_panel),False,False,0)
        parent.show_all()

    def show_snapshot_schedule(self):
        parent=self.snapshot_page('Snapshot schedule', self.show_snapshot_schedule)
        if parent is None:return
        data=deepcopy(self.snapshot_data())
        if not data.get('configured'):
            parent.pack_start(label('Finish Timeshift setup before editing its schedule.',wrap=True),False,False,0)
            parent.pack_start(button('Open Timeshift',self.open_timeshift),False,False,0)
            parent.show_all();return
        parent.pack_start(label('Choose automatic snapshots and how many to keep at each level. Timeshift checks hourly and creates snapshots when due; boot snapshots are delayed after startup.',wrap=True),False,False,0)
        controls={}
        for level in SNAPSHOT_LEVELS:
            item=data['schedule'][level]
            line=box(False,6)
            enabled=Gtk.CheckButton(label=level.title());enabled.set_active(item['enabled'])
            keep=Gtk.SpinButton.new_with_range(1,100,1);keep.set_value(item['keep'])
            keep.get_accessible().set_name(level.title()+' snapshots to keep')
            keep.set_sensitive(item['enabled'])
            enabled.connect('toggled',lambda check,spin=keep:spin.set_sensitive(check.get_active()))
            line.pack_start(enabled,True,True,0);quicklauncher.pack_number(line, keep)
            line.pack_end(label('Keep','muted'),False,False,0)
            parent.pack_start(line,False,False,0);controls[level]=(enabled,keep)
        if any(item['enabled'] for item in data['schedule'].values()):
            message, warning = snapshot_scheduler_message(data)
            parent.pack_start(label('Scheduler: ' + message, 'warning' if warning else 'muted', True), False, False, 0)
            if warning and data.get('scheduler') in ('active', 'inactive'):
                parent.pack_start(button('Enable and start scheduler', lambda: self.snapshot_action('repair-scheduler'),
                                         'Start the cron service and enable it at startup'), False, False, 0)
        if data.get('mode')=='Btrfs':
            parent.pack_start(label('Home snapshots: '+('included' if data.get('home_backup') else 'excluded')+
                                    ' · Home restoration: '+('enabled' if data.get('home_restore') else 'disabled'),'muted',True),False,False,0)
        parent.pack_start(label('Applying an enabled schedule starts cron if needed. Lower retention limits can remove older scheduled snapshots on a later Timeshift run. Manual snapshots are managed separately.',wrap=True),False,False,0)
        def apply():
            schedule={level:{'enabled':enabled.get_active(),'keep':keep.get_value_as_int()}
                      for level,(enabled,keep) in controls.items()}
            self.snapshot_action('schedule',{'schedule':schedule,'expected':data['fingerprint'],
                                             'repository':data['repository']})
        parent.pack_start(button('Apply schedule',apply),False,False,0)
        parent.pack_start(button('Back to snapshots',self.show_snapshots),False,False,0)
        parent.show_all()

    def snapshot_action(self,action,payload=None):
        if self.transaction:
            self.message('Save or cancel your dashboard edits before managing snapshots.'); return
        if self.snapshot_busy:
            self.message('Wait for the current snapshot operation to finish.'); return
        data=self.snapshot_data()
        if not data.get('available') or not data.get('configured'):
            self.message('Open Timeshift to finish setup first.');self.engine.request('snapshots');return
        request={'repository':data['repository'],**(payload or {})}
        self.snapshot_busy=True;self.snapshot_notice='Waiting for authentication or Timeshift…'
        generation=getattr(self,'drawer_generation',0)
        form=getattr(self,'snapshot_form',None)
        if form is not None:form.set_sensitive(False)
        if 'snapshots' in self.cards:self.cards['snapshots'].render()
        self.message(self.snapshot_notice)
        def work():
            try:
                result=snapshot_perform(self.root,action,request)
                error=''
            except (OSError,ValueError,RuntimeError) as exc:
                result={};error=str(exc)
            try:reading=snapshot_status(self.root)
            except (OSError,ValueError):reading=None
            GLib.idle_add(finished,result,error,reading)
        def finished(result,error,reading):
            if self.closing:return False
            self.snapshot_busy=False
            self.snapshot_notice=error or result.get('message','Snapshot operation finished.')
            if result.get('refresh_error'):self.snapshot_notice+=' '+result['refresh_error']
            if reading is not None:
                self.receive({'snapshots':{'value':reading,'updated':time.time(),'error':''}})
            elif 'snapshots' in self.cards:self.cards['snapshots'].render()
            if getattr(self,'drawer_generation',0)==generation:
                if form is not None:form.set_sensitive(True)
                if not error and self.drawer.get_visible():
                    if self.drawer_history and self.drawer_history[-1] == self.show_snapshots:
                        self.close_panel()
                    else:
                        self.drawer_route = None
                        self.show_snapshots()
            self.message(self.snapshot_notice)
            return False
        threading.Thread(target=work,daemon=True,name='poedeck-snapshots').start()

    def open_project(self, folder, action):
        path = Path(folder)
        try:
            if not path.is_dir():
                raise OSError('Project folder is unavailable')
            if action == 'folder':
                Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)
                return
            if action == 'terminal':
                command = ['kitty', '--directory', str(path)]
            else:
                editor = next((program for program in ('code', 'codium', 'zed') if shutil.which(program)), None)
                if not editor:
                    self.message('Install VS Code, VSCodium, or Zed to open projects in an editor.')
                    return
                command = [editor, str(path)]
            subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, GLib.Error) as error:
            self.message('Could not open project: ' + str(error))

    def run(self,script,*arguments):
        path=self.root/'scripts'/script
        argv=[str(path),*map(str,arguments)]
        if script.endswith('.py'): argv.insert(0,sys.executable)
        try:
            child=subprocess.Popen(argv,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            # Launchers hand off to desktop apps. Do not kill them when the dashboard exits.
            if script in ('idle-control.py','power-control.py'):
                def completed():
                    code=child.wait()
                    GLib.idle_add(self.action_done,script,code)
                threading.Thread(target=completed,daemon=True).start()
        except OSError as exc:
            self.message('Could not open: '+str(exc))
            if script == 'idle-control.py' and (card := self.cards.get('session')) and getattr(card, 'idle_saving', False):
                card.idle_apply_finished(1)

    def action_done(self,script,code):
        if self.closing: return False
        if code: self.message('The action could not complete. Check the card’s status and try again.')
        if script=='idle-control.py':
            card = self.cards.get('session')
            if card and getattr(card, 'idle_saving', False):
                card.idle_apply_finished(code)
            self.engine.request('session')
        elif 'power' in self.cards: self.cards['power'].render()
        return False

    def idle_action(self,*arguments): self.run('idle-control.py',*arguments)

    def like_spotify_track(self, track):
        if spotify_authorization():
            self.spotify_library_action('save', track)
        else:
            self.spotify_library_settings()

    def spotify_library_settings(self):
        parent = self.drawer_page('Spotify connection', editable=bool(self.transaction), reopen=self.spotify_library_settings)
        connected = bool(spotify_authorization())
        parent.pack_start(label('Spotify connected' if connected else 'Connect Spotify to like tracks from the Player.',
                                'heading', True), False, False, 0)
        parent.pack_start(button('Open Spotify Developer Dashboard',
                                 lambda: self.open_url('https://developer.spotify.com/dashboard')),
                          False, False, 0)
        parent.pack_start(label('In your Spotify app settings, add this Redirect URI:', wrap=True), False, False, 0)
        redirect = Gtk.Entry(text=REDIRECT_URI, editable=False)
        parent.pack_start(redirect, False, False, 0)
        client = Gtk.Entry(placeholder_text='Spotify Client ID')
        client.get_accessible().set_name('Spotify Client ID')
        parent.pack_start(client, False, False, 0)
        connect = button('Connect in browser', lambda: self.spotify_library_action('connect', client.get_text().strip()))
        connect.set_sensitive(not getattr(self, 'spotify_library_busy', False))
        parent.pack_start(connect, False, False, 0)
        if connected:
            parent.pack_start(button('Disconnect Spotify', lambda: self.spotify_library_action('disconnect')),
                              False, False, 0)
        reveal(self.drawer)

    def spotify_library_action(self, action, value=''):
        if getattr(self, 'spotify_library_busy', False):
            self.message('A Spotify action is already running.')
            return
        self.spotify_library_busy = True
        generation = self.drawer_generation if hasattr(self, 'drawer_generation') else None
        if action == 'connect':
            self.message('Complete Spotify authorization in your browser.')
        elif action == 'save':
            self.message('Adding track to Spotify Liked Songs…')

        def finished(message):
            if self.closing:
                return False
            self.spotify_library_busy = False
            if action != 'save' and self.drawer_generation == generation and self.drawer.get_visible():
                self.spotify_library_settings()
            if 'player' in self.cards:
                self.cards['player'].render()
            self.message(message)
            return False

        def work():
            try:
                result = subprocess.run([sys.executable, str(self.root/'scripts/spotify_library.py'), action, value],
                                        capture_output=True, text=True, timeout=220)
                output = result.stderr if result.returncode else result.stdout
                message = output.strip() or 'Spotify did not return a result.'
            except (OSError, subprocess.SubprocessError):
                message = 'The Spotify request could not be completed.'
            GLib.idle_add(finished, message)

        threading.Thread(target=work, daemon=True, name='poedeck-spotify-library').start()

    def seek(self,value):
        self.run('media-actions.py','seek',str(value))
        GLib.timeout_add(400,lambda:(self.engine.request('media'),False)[1])
        return False

    def open_url(self,url):
        from urllib.parse import urlparse
        if urlparse(url).scheme in ('http','https'):
            subprocess.Popen(['gio','open',url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)

    def open_folder(self,path):
        target=Path(path)
        if target.is_absolute() and target.is_dir():
            subprocess.Popen(['gio','open',target.as_uri()],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        else: self.message('That mount folder is no longer available')

    def show_mount_types(self):
        content = self.drawer_page('Add a network mount', editable=False,
                                   fixed_size=(620, 480), reopen=self.show_mount_types)
        content.pack_start(button('NFS', lambda: self.show_mount_form('nfs')), False, False, 0)
        content.pack_start(button('SMB / Windows share', lambda: self.show_mount_form('smb')), False, False, 0)
        reveal(self.drawer)

    def show_mount_form(self, kind):
        title = 'Add an NFS mount' if kind == 'nfs' else 'Add an SMB mount'
        content = self.drawer_page(title, editable=False, fixed_size=(620, 480),
                                   reopen=lambda: self.show_mount_form(kind))
        notice = label('', 'muted', wrap=True)
        notice.set_selectable(True)
        content.pack_start(notice, False, False, 0)
        fields = [
            ('host', 'Server', 'nas.local or 192.168.1.20'),
            ('remote', 'Export path' if kind == 'nfs' else 'Share name',
             '/exports/projects' if kind == 'nfs' else 'Projects'),
            ('target', 'Local folder', '/mnt/projects'),
        ]
        if kind == 'smb':
            fields.extend((
                ('username', 'Username', 'Leave blank for guest access'),
                ('password', 'Password', ''),
                ('domain', 'Domain', 'Optional'),
            ))
        entries = {}
        for key, title, hint in fields:
            line = box(False, 10)
            caption = label(title)
            caption.set_width_chars(12)
            line.pack_start(caption, False, False, 0)
            entry = Gtk.Entry(placeholder_text=hint)
            entry.set_max_length(1024)
            entry.get_accessible().set_name(title)
            if key == 'password':
                entry.set_visibility(False)
                entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            line.pack_start(entry, True, True, 0)
            content.pack_start(line, False, False, 0)
            entries[key] = entry
        content.pack_start(label('Choose an empty or new folder under /mnt, /media, or /srv. '
                                 'PoeDeck installs the mount helper if needed and saves successful mounts to /etc/fstab.',
                                 'muted', wrap=True), False, False, 0)
        def mount():
            payload = {'type': kind, **{key: entry.get_text() for key, entry in entries.items()}}
            try:
                mount_request(payload)
            except ValueError as exc:
                notice.set_text(str(exc))
                return
            self.run_system_setting('mount', payload, 'shares', submit, notice,
                                    on_success=lambda: entries['password'].set_text('') if 'password' in entries else None)

        submit = button('Add and mount', mount)
        content.pack_start(submit, False, False, 0)
        reveal(self.drawer)
        entries['host'].grab_focus()

    def show_lid_settings(self, policy):
        actions = policy.get('actions')
        if not actions:
            return
        content = self.drawer_page('Laptop lid', editable=False,
                                   fixed_size=(620, 380))
        controls = {}
        for key, title in zip(LID_KEYS, ('On battery', 'Plugged in', 'Docked or using an external display')):
            line = box(False, 8)
            line.pack_start(label(title, wrap=True), True, True, 0)
            combo = Gtk.ComboBoxText()
            for action in dict.fromkeys((*LID_CHOICES, actions[key])):
                combo.append(action, LID_LABELS.get(action, action))
            combo.set_active_id(actions[key])
            combo.get_accessible().set_name(title)
            controls[key] = combo
            line.pack_end(combo, False, False, 0)
            content.pack_start(line, False, False, 0)
        if policy.get('inhibited'):
            content.pack_start(label('The desktop currently overrides systemd’s lid handling.',
                                     'warning', wrap=True), False, False, 0)
        notice = label('', 'muted', wrap=True)

        def apply():
            self.run_system_setting('lid', {key: control.get_active_id() for key, control in controls.items()},
                                    'session', submit, notice)

        submit = button('Apply lid settings', apply)
        submit.set_sensitive(False)
        for combo in controls.values():
            combo.connect('changed', lambda *_: submit.set_sensitive(not self.system_settings_busy and any(
                control.get_active_id() != actions[key] for key, control in controls.items())))
        content.pack_start(submit, False, False, 0)
        content.pack_start(notice, False, False, 0)
        reveal(self.drawer)

    def show_mount_result(self, message, *, failed=False, pending=False):
        self.mount_result = {'message': message, 'failed': failed}
        if not pending:
            try:
                atomic_json(self.mount_result_path, self.mount_result)
            except OSError:
                pass
        if 'shares' in self.cards:
            self.cards['shares'].render()

    def run_system_setting(self, action, payload, source, submit, notice, *, on_success=None):
        if self.system_settings_busy:
            notice.set_text('Wait for the current system change to finish.')
            return
        self.system_settings_busy = True
        generation = self.drawer_generation
        submit.set_sensitive(False)
        restoring_panel = self.suspend_settings_panel() if action != 'mount' else None

        def progress(message):
            if self.closing:
                return False
            if action == 'mount':
                self.show_mount_result(message, pending=True)
            if self.drawer_generation == generation and self.drawer.get_visible():
                notice.set_text(message)
                pane = notice.get_ancestor(Gtk.ScrolledWindow)
                if pane is not None:
                    adjustment = pane.get_vadjustment()
                    adjustment.set_value(adjustment.get_lower())
            self.message(message)
            return False

        progress('Waiting for administrator authentication…')

        def work():
            try:
                message = apply_system_setting(action, payload, lambda text: GLib.idle_add(progress, text))
                error = ''
            except (OSError, RuntimeError) as exc:
                message, error = '', str(exc)
            GLib.idle_add(finished, message, error)

        def finished(message, error):
            self.system_settings_busy = False
            if self.closing:
                return False
            if restoring_panel:
                restoring_panel()
            status = f'Mount failed. {error}' if action == 'mount' and error else error or message
            if action == 'mount':
                self.show_mount_result(status, failed=bool(error))
            self.engine.request(source)
            if self.drawer_generation == generation and self.drawer.get_visible():
                if action in ('mount', 'retry-share') or error:
                    if on_success and not error:
                        on_success()
                    notice.set_text(status)
                    submit.set_sensitive(bool(error))
                else:
                    self.close_panel()
            self.message(status)
            return False

        threading.Thread(target=work, daemon=True, name='poedeck-system-settings').start()

    def schedule_note(self,buffer):
        if self.note_timer: GLib.source_remove(self.note_timer)
        text=buffer.get_text(buffer.get_start_iter(),buffer.get_end_iter(),True)
        self.pending_note=text
        self.note_timer=GLib.timeout_add(600,self.save_note)

    def save_note(self):
        self.note_timer=None
        if len(self.pending_note)>100000:
            self.message('Keep notes under 100,000 characters to save them'); return False
        if self.transaction:
            self.data['notes']=self.pending_note
        else:
            self.settings.data['notes']=self.pending_note
            try: self.settings.save()
            except (ValueError,OSError) as exc: self.message('Could not save note: '+str(exc))
        return False

    def add_task(self,entry):
        text=entry.get_text().strip()
        if not text: return
        if len(text)>1000: self.message('Keep each task under 1000 characters'); return
        if len(self.data['tasks'])>=500: self.message('Keep up to 500 tasks; remove one before adding another'); return
        self.data['tasks'].append({'text':text,'done':False}); entry.set_text('')
        self.save_tasks()

    def toggle_task(self,index,done):
        if index<len(self.data['tasks']): self.data['tasks'][index]['done']=done; self.save_tasks()

    def delete_task(self,index):
        if index<len(self.data['tasks']): self.data['tasks'].pop(index); self.save_tasks()

    def save_tasks(self):
        if not self.transaction:
            try: self.settings.save()
            except (ValueError,OSError) as exc: self.message('Could not save tasks: '+str(exc))
        if 'tasks' in self.cards:
            clear(self.cards['tasks'].body); self.cards['tasks'].render()

    def process_details(self,process):
        parent=self.drawer_page('Process details', editable=False, reopen=lambda: self.process_details(process))
        row(parent,'Name',process.get('name','—')); row(parent,'PID',process.get('pid','—'))
        row(parent,'CPU',process.get('cpu','—')); row(parent,'Memory',process.get('memory','—'))
        pid=str(process.get('pid',''))
        if pid.isdigit():
            try:
                path=Path('/proc')/pid
                status=(path/'status').read_text()
                fields=dict(line.split(':',1) for line in status.splitlines() if ':' in line)
                for title,key in [('State','State'),('Threads','Threads'),('Resident memory','VmRSS'),('Virtual memory','VmSize')]: row(parent,title,fields.get(key,'—').strip())
                row(parent,'Executable',os.readlink(path/'exe'))
            except (OSError,ValueError): parent.pack_start(label('This process ended or its details are restricted.',wrap=True),False,False,0)
        if pid.isdigit() and int(pid) > 1 and int(pid) != os.getpid() and process.get('start_time'):
            parent.pack_start(button('Kill process', lambda: self.confirm_process_termination(process)),
                              False, False, 0)
        if not self.apt_preview or shutil.which('btop'):
            parent.pack_start(button('Open btop for more details',lambda:self.run('launch.sh','system')),False,False,0)
        reveal(self.drawer)

    def confirm_process_termination(self, process):
        parent = self.drawer_page('Kill process?', editable=False,
                                  reopen=lambda: self.confirm_process_termination(process))
        row(parent, 'Name', process['name'])
        row(parent, 'PID', process['pid'])
        parent.pack_start(label('Send a termination request to this process? Any unsaved work may be lost.',
                                wrap=True), False, False, 0)
        feedback = label('', wrap=True)
        parent.pack_start(feedback, False, False, 0)

        def stop():
            try:
                terminate_process(int(process['pid']), process['start_time'])
            except ProcessLookupError:
                feedback.set_text('This process has already ended.')
                confirm.set_sensitive(False)
            except PermissionError:
                feedback.set_text('You do not have permission to stop this process.')
            except (OSError, ValueError, NotImplementedError) as exc:
                feedback.set_text(f'Could not stop the process: {exc}')
            else:
                confirm.set_sensitive(False)
                feedback.set_text('Termination requested.')
                self.refresh_card('processes')

        confirm = button('Kill process', stop)
        confirm.get_style_context().add_class('destructive-action')
        parent.pack_start(confirm, False, False, 0)
        parent.pack_start(button('Back to process details', self.close_panel), False, False, 0)
        reveal(self.drawer)

    def power_profile(self):
        base=Path(os.environ.get('XDG_STATE_HOME',Path.home()/'.local/state'))/'poedeck'
        # Existing power-policy service is retained; this surface only reads it.
        return read_json(base/'power-policy.json',{})

    def receive(self,payload):
        if self.closing: return False
        gate=payload.pop('_gate',None)
        if gate:
            if gate['visible'] and not self.visible and self.calendar_selection is not None:
                self.select_calendar_date(datetime.date.today())
            self.home_visible = gate['visible']
            self.paused = (self.root / 'disabled').exists() or (gate['on_battery'] and not self.home_visible)
            self.sync_dashboard_visibility()
            if self.closing:
                return False
        changed=set(payload)
        self.samples.update(payload)
        numeric={}
        for source in ('cpu','ram'):
            sample=payload.get(source,{})
            if not sample.get('error') and isinstance(sample.get('value'),(int,float)): numeric[source]=sample['value']
        temperature=payload.get('cpu_temperature',{}).get('value')
        if isinstance(temperature,str):
            try: numeric['temperature']=float(temperature.replace('°C',''))
            except ValueError: pass
        network=payload.get('network',{}).get('value') or {}
        if isinstance(network,dict):
            for key in ('rx_bps','tx_bps'):
                if isinstance(network.get(key),(int,float)): numeric[key]=network[key]
        power=payload.get('power',{}).get('value') or {}
        if isinstance(power,dict):
            try: numeric['watts']=float(str(power.get('watts','')).rstrip(' W'))
            except ValueError: pass
        if numeric: self.history.add(numeric)
        if 'media' in changed:
            media=payload['media'].get('value') or {}
            if isinstance(media,dict):
                playing=media.get('status')=='Playing'
                (self.root/'state/media-playing').write_text(str(playing).lower())
                atomic_json(self.root/'state/media-timeline.json',{'progress':media.get('progress',0),'position':media.get('position_seconds',0),
                    'length':media.get('length_seconds',0),'playing':playing,'sampled':media.get('sampled_at',time.monotonic())})
                uri=media.get('uri','')
                if playing and 'spotify' in media.get('player','').lower() and uri: atomic_json(self.root/'state/spotify-last.json',{'uri':uri})
        if 'shares' in changed and self.saved_layout_key() not in self.profile['layouts']:
            self.reflow()
        if 'calendar' in changed and self.calendar_selection is not None:
            self.select_calendar_date(self.calendar_selection)
        for key,card in self.cards.items():
            if changed.intersection(SOURCES.get(key,())): card.render()
            card.update_freshness()
        self.update_health()
        self.diagnostic_payload=json.dumps({'backend':'gtk','profile':self.data['active_profile'],'deck':self.data['active_deck'],'visible':self.visible,'paused':self.paused,'canvas':self.canvas_size,'cards':list(self.cards),'zoom':self.deck_preferences['appearance'].get('scale',1),'samples':{key:{'updated':value.get('updated',0),'error':value.get('error','')} for key,value in self.samples.items()}})
        return False

    def health_status_text(self):
        sources = health_sources(self.settings.data)
        if not sources:
            return 'No health checks enabled'
        if any(self.samples.get(source, {}).get('error') for source in sources):
            return 'Some health checks are unavailable'
        if not all(self.samples.get(source, {}).get('value') is not None for source in sources):
            return 'Checking system health…'
        return 'No health issues detected'

    def update_health(self):
        settings = self.settings.data
        values = {key: sample['value'] for key, sample in self.samples.items() if sample.get('value') is not None}
        self.issues = health_issues(values, settings.get('expected_shares', []),
                                    settings.get('expected_vpns', []), settings['health_checks'])
        if self.issues:
            summary = self.issues[0]['text']
            if len(self.issues) > 1:
                summary += f' · {len(self.issues) - 1} more'
            self.health_label.set_text('● ' + summary)
            self.health_label.get_style_context().add_class('warning')
        else:
            self.health_label.set_text('● ' + self.health_status_text())
            self.health_label.get_style_context().remove_class('warning')

        if (self.drawer_route and self.drawer_route[0] == 'System health'
                and self.drawer.get_visible()):
            self.render_health_issues()

    def show_health(self):
        self.health_body = self.drawer_page('System health', editable=False, footer=False,
                                            reopen=self.show_health)
        self.health_rows = None
        self.render_health_issues()
        controls = box(False, 7)
        controls.set_border_width(12)
        check = button('Check again', self.refresh_health)
        check.set_sensitive(bool(health_sources(self.settings.data)))
        controls.pack_start(check, False, False, 0)
        controls.pack_end(button('Configure health monitors', lambda: self.open_settings('Health monitoring')),
                          False, False, 0)
        self.drawer.pack_end(controls, False, False, 0)
        reveal(self.drawer)

    def refresh_health(self):
        for source in sorted(health_sources(self.settings.data)):
            self.engine.request(source)
        self.message('Checking system health…')

    def render_health_issues(self):
        rows = list(getattr(self, 'issues', []))
        for source in sorted(health_sources(self.settings.data)):
            error = self.samples.get(source, {}).get('error')
            if error:
                rows.append({'source': source, 'text': SOURCE_TITLES.get(source, source.title()) + ': ' + error})
        state = (rows, self.health_status_text() if not rows else '')
        if self.health_rows == state:
            return
        self.health_rows = state
        parent = self.health_body
        clear(parent)
        if not rows:
            parent.pack_start(label(state[1], wrap=True), False, False, 0)
        for issue in rows:
            entry = button(issue['text'], lambda item=issue: self.open_health_issue(item))
            entry.get_child().set_line_wrap(True)
            entry.get_child().set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            parent.pack_start(entry, False, False, 0)
        parent.show_all()

    def open_health_issue(self, issue):
        if 'unit' in issue:
            self.show_service_details(issue['unit'], issue['scope'])
            return
        parent = self.drawer_page('Health issue', editable=False, reopen=lambda: self.open_health_issue(issue))
        parent.pack_start(label(issue['text'], 'warning', True), False, False, 0)
        card = issue.get('card')
        target = issue.get('target')
        repairable = target and configured_share(target)
        if target:
            advice = ('Connect to the network or VLAN that hosts the share. Connect the required VPN, '
                      'or disconnect a VPN that blocks local access if permitted. Check that the server '
                      'is online and your credentials are current. ')
            if repairable:
                advice += ('Fix now asks for administrator approval, reloads /etc/fstab, retries only '
                           'this share and verifies the mount.')
            else:
                advice += 'Check that /etc/fstab has one NFS or SMB entry for this exact mount point.'
        elif issue.get('vpn'):
            advice = 'Open the VPN client, sign in and reconnect. Check your internet connection first.'
        else:
            advice = {
                'system': 'Review large files on this disk. Move files to another disk or empty the trash after checking its contents.',
                'power': 'Connect the charger and check the charging indicator. Enable power saver until the battery recovers.',
                'connectivity': 'Check the Ethernet cable or reconnect to Wi-Fi. Turn off airplane mode and complete any network sign-in.',
            }.get(card, 'Check the reported error and access permissions. Retry the monitor with Check again.')
        parent.pack_start(label(advice, wrap=True), False, False, 0)
        if repairable:
            notice = label('', wrap=True)
            submit = button('Fix now', lambda: self.run_system_setting(
                'retry-share', {'target': target}, 'shares', submit, notice))
            parent.pack_start(submit, False, False, 0)
            parent.pack_start(notice, False, False, 0)
        if card in self.cards:
            parent.pack_start(button('Open card', lambda: self.focus_card(card)), False, False, 0)
        def recheck():
            self.close_panel()
            self.refresh_health()
        parent.pack_start(button('Check again', recheck), False, False, 0)
        reveal(self.drawer)

    def show_service_details(self,unit,scope):
        parent=self.drawer_page('Unit diagnostics', editable=False, reopen=lambda: self.show_service_details(unit, scope))
        generation=self.drawer_generation
        row(parent,'Unit',unit)
        row(parent,'Manager','Your user session' if scope=='user' else 'System')
        parent.pack_start(label('Check the latest failure below for missing files, permissions or unavailable dependencies. Correct the cause before restarting the unit.',wrap=True),False,False,0)
        buffers={}
        for key,title in [('status','Current status'),('journal','Recent logs')]:
            parent.pack_start(label(title,'heading'),False,False,0)
            view=Gtk.TextView(editable=False,cursor_visible=False,monospace=True)
            view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            buffers[key]=view.get_buffer(); buffers[key].set_text('Loading…')
            pane=scroll(view); pane.set_size_request(-1,180 if key=='status' else 240)
            parent.pack_start(pane,False,False,0)
        refresh=button('Refresh details',lambda:self.show_service_details(unit,scope))
        refresh.set_sensitive(False)
        parent.pack_start(refresh,False,False,0)
        if not self.drawer_history:
            parent.pack_start(button('System health', self.show_health), False, False, 0)
        reveal(self.drawer)
        def receive_details(result):
            if self.closing or self.drawer_generation!=generation or not self.drawer.get_visible():
                return False
            for key,buffer in buffers.items(): buffer.set_text(result[key])
            refresh.set_sensitive(True)
            self.engine.request('health')
            return False
        def read_details():
            try: result=service_details(unit,scope)
            except (OSError,ValueError) as exc: result={'status':str(exc),'journal':'Details unavailable.'}
            GLib.idle_add(receive_details,result)
        threading.Thread(target=read_details,daemon=True,name='poedeck-service-details').start()

    def focus_card(self,key):
        self.drawer.hide()
        if key not in self.cards:
            self.message(CARDS[key][0]+' is hidden in this profile. Enable it from Edit → Cards.'); return
        card=self.cards[key]
        card.get_style_context().add_class('drawer')
        GLib.timeout_add_seconds(2,lambda:(card.get_style_context().remove_class('drawer'),False)[1])
        if key=='system': self.engine.request('health')

    def spawn_listener(self,name,arguments,callback):
        path=self.root/'scripts'/name
        if not path.exists(): return
        try:
            child=subprocess.Popen([sys.executable,str(path),*arguments],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,start_new_session=True)
            self.children.append(child)
            def read():
                try:
                    for line in child.stdout:
                        if self.closing: break
                        try: payload=json.loads(line)
                        except ValueError: continue
                        GLib.idle_add(callback,payload)
                except (OSError,ValueError): pass
            threading.Thread(target=read,daemon=True,name='poedeck-'+name).start()
        except OSError: pass

    def calendar_preferences(self):
        config = read_json(self.root / 'state/calendar-sources.json', {})
        return config if isinstance(config, dict) else {}

    def save_calendar_preferences(self, config):
        try:
            atomic_json(self.root / 'state/calendar-sources.json', config)
            self.calendar_setup_error = ''
        except OSError:
            self.calendar_setup_error = 'Could not save calendar preferences.'
            self.cards['calendar'].render()
            return
        self.refresh_card('calendar')

    def choose_calendar_profile(self, identifier):
        if identifier:
            config = self.calendar_preferences()
            config['profile'] = identifier
            self.save_calendar_preferences(config)

    def toggle_calendar_source(self, identifier, enabled):
        config = self.calendar_preferences()
        disabled = config.get('disabled')
        disabled = {item for item in disabled if isinstance(item, str)} if isinstance(disabled, list) else set()
        if enabled:
            disabled.discard(identifier)
        else:
            disabled.add(identifier)
        config['disabled'] = sorted(disabled)
        self.save_calendar_preferences(config)

    def add_calendar_file(self):
        if self.calendar_file_chooser is not None:
            return
        chooser = Gtk.FileChooserNative.new('Add local calendar', self.window, Gtk.FileChooserAction.OPEN,
                                            'Add calendar', 'Cancel')
        chooser.set_local_only(True)
        calendar_filter = Gtk.FileFilter()
        calendar_filter.set_name('iCalendar files')
        for suffix in ('ics', 'icS', 'iCs', 'iCS', 'Ics', 'IcS', 'ICs', 'ICS'):
            calendar_filter.add_pattern('*.' + suffix)
        chooser.add_filter(calendar_filter)

        def chosen(dialog, response):
            self.calendar_file_chooser = None
            filename = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
            dialog.destroy()
            if not filename:
                return
            if Path(filename).suffix.lower() != '.ics':
                self.calendar_setup_error = 'Choose a local .ics file.'
                self.cards['calendar'].render()
                return
            config = self.calendar_preferences()
            files = config.get('files')
            files = [item for item in files if isinstance(item, str)] if isinstance(files, list) else []
            if filename not in files:
                if len(files) >= 16:
                    self.calendar_setup_error = 'The Calendar card can read up to 16 local files.'
                    self.cards['calendar'].render()
                    return
                config['files'] = [*files, filename]
                self.save_calendar_preferences(config)

        self.calendar_file_chooser = chooser
        chooser.connect('response', chosen)
        chooser.show()

    def calendar_command(self, script, args, timeout):
        result = subprocess.run([sys.executable, str(self.root / 'scripts' / script), *args],
                                capture_output=True, text=True, timeout=timeout, check=True)
        return json.loads(result.stdout)

    def enable_calendar_offline(self, profile, *, enable=True):
        if self.calendar_setup_busy:
            return
        self.calendar_setup_busy = True
        self.calendar_setup_error = ''
        self.cards['calendar'].render()

        def enable():
            try:
                args = ['--restart-thunderbird']
                if enable:
                    args.append('--enable-offline-cache')
                if isinstance(profile, str) and profile:
                    args.extend(['--profile', profile])
                return self.calendar_command('thunderbird-calendar.py', args, 22)
            except (OSError, ValueError, subprocess.SubprocessError):
                return {'setup_error': 'Could not enable Thunderbird offline support in this profile.'}

        def done(future):
            if not future.cancelled():
                GLib.idle_add(self.receive_calendar_setup, future.result())

        self.calendar_pool.submit(enable).add_done_callback(done)

    def receive_calendar_setup(self, result):
        if self.closing:
            return False
        self.calendar_setup_busy = False
        self.calendar_setup_error = result.get('setup_error', '')
        if result.get('restart_needed'):
            self.message('Quit and reopen Thunderbird to sync its calendar cache.')
        elif result.get('relaunch_requested'):
            self.calendar_restart_until = time.monotonic() + 30
            GLib.timeout_add_seconds(3, self.poll_thunderbird_sync)
        self.refresh_card('calendar')
        self.cards['calendar'].render()
        return False

    def poll_thunderbird_sync(self):
        if self.closing:
            return False
        self.refresh_card('calendar')
        if time.monotonic() >= self.calendar_restart_until:
            return False
        sample = self.samples.get('calendar', {}).get('value') or {}
        if sample.get('setup_pending'):
            return True
        self.calendar_restart_until = 0
        return False

    def select_calendar_date(self,day):
        if self.closing: return
        self.calendar_generation+=1
        generation=self.calendar_generation
        if self.calendar_future: self.calendar_future.cancel()
        self.calendar_selection=None if day==datetime.date.today() else day
        self.calendar_day_data={'status':'Reading calendars','events':[]}
        if 'calendar' in self.cards: self.cards['calendar'].render()
        if self.calendar_selection is None: return
        def read_day():
            try:
                return self.calendar_command('calendar-sources.py',
                                             ['--root', str(self.root), '--date', day.isoformat()], 11)
            except (OSError,ValueError,subprocess.SubprocessError):
                return {'status':'Calendar sources are temporarily unavailable','events':[]}
        def ready(future):
            if not future.cancelled(): GLib.idle_add(self.receive_calendar_day,generation,future.result())
        self.calendar_future=self.calendar_pool.submit(read_day)
        self.calendar_future.add_done_callback(ready)

    def receive_calendar_day(self,generation,payload):
        if self.closing or generation!=self.calendar_generation: return False
        self.calendar_day_data=payload
        if 'calendar' in self.cards: self.cards['calendar'].render()
        return False

    def receive_workspace(self,visible):
        if self.closing: return False
        if isinstance(visible,bool):
            self.engine.visibility_override=visible
            self.receive({'_gate':{'visible':visible,'on_battery':self.engine.on_battery}})
        return False

    def receive_apps(self,payload):
        if self.closing: return False
        catalog = {app['id']: app for app in payload.get('catalog', [])}
        catalog_changed = catalog != getattr(self, 'app_catalog', {})
        usage = payload.get('usage', {})
        usage_changed = usage != getattr(self, 'app_usage', {})
        self.app_catalog = catalog
        self.app_usage = usage
        if 'favorites' in self.cards and (catalog_changed or (usage_changed and self.deck_preferences['favorite_sort'] == 'usage')):
            self.cards['favorites'].render()
        if catalog_changed:
            waiting = getattr(self, 'waiting_for_favorite_catalog', None)
            if waiting is not None and waiting == self.drawer_generation and self.drawer.get_visible():
                self.open_settings('Favorite Apps')
            self.refresh_rail_favourites_picker(catalog_changed=True)
        self.app_lists = payload
        shoulder = self.corner_radius(self.gradient_settings[5])
        if self.rail_shoulder != shoulder:
            self.rail_shoulder = shoulder
            self.publish_rail_geometry(self.dashboard_rail.rail)
            self.dashboard_rail.rail.queue_draw()
        workspaces = payload.get('workspaces', {})
        active = workspaces.get('active')
        if (active and self.hub_active and self.hub_layer is not None
                and self.drawer.get_visible() and self.drawer.get_parent() is self.hub_canvas):
            if self.hub_workspace is None:
                self.hub_workspace = active
            if self.hub_layer.get_visible() != (self.hub_workspace == active):
                self.hub_layer.set_visible(self.hub_workspace == active)
        paths = {}
        kora = kora_icon_theme()
        theme = Gtk.IconTheme.get_default()
        for space in workspaces.get('items', []):
            for app in space['apps']:
                icon = app['icon']
                if icon not in paths:
                    match = None
                    if not os.path.isabs(icon):
                        match = ((kora and kora.lookup_icon(icon, 16, Gtk.IconLookupFlags.FORCE_SIZE))
                                 or theme.lookup_icon(icon, 16, Gtk.IconLookupFlags.FORCE_SIZE))
                    paths[icon] = match.get_filename() if match else None
        self.quicklauncher_workspaces = {
            **workspaces,
            'items': [{**space, 'apps': [{**app, 'path': paths[app['icon']]} for app in space['apps']]}
                      for space in workspaces.get('items', [])],
        }
        self.render_app_rail()
        return False

    def app_rail_actions(self, target=None):
        favourites = self.deck_preferences['appearance']['app_rail_mode'] == 'favorites'
        if target:
            if target in self.deck_preferences['rail_pins']:
                return [('Unpin from rail', lambda: self.change_rail_favourites('pin-remove', target))]
            return [('Pin to rail', lambda: self.change_rail_favourites('pin-add', target))]
        next_mode = 'recent' if favourites else 'favorites'
        actions = [
            (f'Switch to {APP_RAIL_MODES[next_mode]}', lambda: self.switch_app_rail_mode(next_mode)),
            ('Edit Rail', self.open_app_rail_context_settings),
        ]
        if favourites:
            actions.append(('Add apps', self.open_add_rail_favourites))
        else:
            actions.append(('Clean recent apps', lambda: self.change_rail_favourites('recent-clean')))
        return actions

    def open_app_rail_context_settings(self):
        self.open_hub('rail')

    def switch_app_rail_mode(self, mode):
        saved = deepcopy(self.settings.data)
        saved['deck_preferences']['appearance']['app_rail_mode'] = mode
        try:
            self.settings.save(saved)
        except (OSError, ValueError) as exc:
            self.message('Could not save app rail mode: ' + str(exc))
            return
        if self.transaction:
            for draft in (self.transaction.data, *self.transaction.undo_stack, *self.transaction.redo_stack):
                draft['deck_preferences']['appearance']['app_rail_mode'] = mode
        self.render_app_rail()

    def app_rail_context_menu(self, view, gesture, _presses, x, y):
        event = gesture.get_last_event(gesture.get_last_updated_sequence())
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.show_rail_context_menu(view.rail, event, self.app_rail_actions(self.rail_target_at(view, x, y)))

    def show_rail_context_menu(self, widget, event, actions):
        menu = Gtk.Menu()
        menu.get_style_context().add_class('rail-context')
        def run_action(callback):
            if not self.closing:
                callback()
            return False

        for title, action in actions:
            item = Gtk.MenuItem(label=title)
            item.set_sensitive(action is not None)
            if action is not None:
                item.connect('activate', lambda _item, callback=action: GLib.idle_add(run_action, callback))
            menu.append(item)
        menu.attach_to_widget(widget, None)
        menu.connect('selection-done', lambda popup: popup.destroy())
        menu.show_all()
        menu.popup_at_pointer(event)

    def app_picker_context_menu(self, widget, event, identifier):
        if event.button != 3:
            return False
        actions = self.app_rail_actions(identifier)
        self.show_rail_context_menu(widget, event, actions)
        return True

    def animated_app_icon(self, tile, icon, size, effect, *, travel=8, on_activation=False):
        if effect == 'none':
            return icon
        if effect == 'highlight':
            self.highlight_rail_icon(tile)
            return icon
        frame = Gtk.Fixed()
        frame.set_size_request(size + 8, size + travel + 1)
        frame.set_halign(Gtk.Align.CENTER)
        frame.put(icon, 4, travel)
        timer = 0

        def stop(*_):
            nonlocal timer
            if timer:
                GLib.source_remove(timer)
                timer = 0

        def play(widget, event=None):
            nonlocal timer
            if (getattr(event, 'detail', None) == Gdk.NotifyType.INFERIOR or
                    getattr(event, 'button', 1) != 1 or
                    getattr(widget, 'app_dragged', False) or
                    not widget.get_settings().get_property('gtk-enable-animations')):
                return False
            stop()
            start = time.monotonic()

            def advance():
                nonlocal timer
                progress = min(1, (time.monotonic() - start) / .28)
                x, y = 4, travel
                if effect == 'bounce':
                    y -= round(travel * math.sin(math.pi * progress))
                else:
                    x += round(4 * math.sin(4 * math.pi * progress) * (1 - progress))
                frame.move(icon, x, y)
                if progress >= 1:
                    timer = 0
                    return False
                return True

            timer = GLib.timeout_add(16, advance)
            return False

        tile.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK)
        tile.connect('enter-notify-event', play)
        if on_activation:
            tile.connect('clicked', play)
        else:
            tile.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            tile.connect('button-press-event', play)
        tile.connect('destroy', stop)
        return frame

    @staticmethod
    def highlight_rail_icon(tile):
        style = tile.get_style_context()
        style.add_class('rail-highlight')
        timer = 0

        def clear_highlight():
            nonlocal timer
            timer = 0
            style.remove_class('rail-icon-hovered')
            style.remove_class('rail-icon-activated')
            return GLib.SOURCE_REMOVE

        def cancel(*_):
            if timer:
                GLib.source_remove(timer)
                clear_highlight()

        def flash(effect_class, duration):
            nonlocal timer
            if getattr(tile, 'app_dragged', False):
                return
            cancel()
            style.add_class(effect_class)
            timer = GLib.timeout_add(duration, clear_highlight)

        def hover(_widget, event):
            if event.detail != Gdk.NotifyType.INFERIOR and not style.has_class('rail-icon-activated'):
                flash('rail-icon-hovered', 250)
            return False

        tile.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK)
        tile.connect('enter-notify-event', hover)
        tile.connect('clicked', lambda _widget: flash('rail-icon-activated', 350))
        tile.connect('destroy', cancel)

    def arrange_rail_contents(self, view):
        appearance = self.deck_preferences['appearance']
        bottom = appearance['app_rail_position'] == 'bottom'
        alignment = appearance['app_rail_alignment']
        inline = bottom and view.workspace_strip.get_visible()
        arrangement = (bottom, inline, alignment if inline else None)
        if arrangement == view.rail_arrangement:
            return
        view.rail_arrangement = arrangement
        layout = view.rail_layout
        for child in layout.get_children():
            layout.remove(child)
        layout.set_orientation(Gtk.Orientation.HORIZONTAL if bottom else Gtk.Orientation.VERTICAL)
        view.workspace_divider.set_visible(not bottom)
        view.workspace_scroll.set_propagate_natural_width(bottom)
        view.workspace_scroll.set_max_content_width(260 if bottom else -1)
        view.workspace_scroll.set_min_content_width(56 if inline else 0)
        view.rail_scroll.set_min_content_width(68 if inline else 0)
        view.rail_scroll.set_propagate_natural_width(inline)
        view.workspace_strip.set_valign(Gtk.Align.END if bottom else Gtk.Align.FILL)
        view.rail_scroll.set_valign(Gtk.Align.END if inline else Gtk.Align.FILL)
        if not inline:
            layout.pack_start(view.workspace_strip, False, False, 0)
            layout.pack_start(view.rail_scroll, True, True, 0)
        elif alignment == 'center':
            layout.set_center_widget(view.rail_scroll)
            layout.pack_start(view.workspace_strip, False, True, 0)
        else:
            layout.set_center_widget(view.workspace_strip)
            pack_apps = layout.pack_start if alignment == 'start' else layout.pack_end
            pack_apps(view.rail_scroll, False, True, 0)

    def render_workspace_strip(self, view, workspaces, bottom):
        appearance = self.deck_preferences['appearance']
        items = workspaces.get('items', []) if appearance['app_rail_show_workspaces'] else []
        current = workspaces.get('active')
        logo = self.root / ('workspace-logo-dark.png' if current == '1' else 'workspace-logo-light.png')
        if (appearance['app_rail_show_workspaces'] and (current or items)
                and not (self.root / 'disabled').exists() and logo.is_file()):
            home = next((item for item in items if item['key'] == '1'),
                        {'key': '1', 'name': '1', 'apps': []})
            items = [{**home, 'apps': [{'name': 'PoeDeck', 'icon': str(logo)}]},
                     *(item for item in items if item['key'] != '1')]
        if appearance['app_rail_show_empty_workspaces'] and current and appearance['app_rail_show_workspaces']:
            # Keep the first five slots available even before Hyprland creates them.
            slots = tuple(str(number) for number in range(1, 6))
            entries = {item['key']: item for item in items
                       if item['key'] in slots or item['apps'] or item['key'] == current}
            for key in slots:
                entries.setdefault(key, {'key': key, 'name': key, 'apps': []})
            items = sorted(entries.values(), key=lambda item: (1, item['name'].casefold())
                           if item['key'].startswith('name:') else (0, int(item['key'])))
        else:
            items = [item for item in items if item['apps'] or item['key'] == current]
        side_width = self.rail_content_width(view)
        strip_margins = view.workspace_strip.get_margin_start() + view.workspace_strip.get_margin_end()
        logo_size = round(.7 * (32 if bottom else min(32, max(13, side_width - strip_margins - 24))))
        sleek = bool(getattr(self, "rail_sleek", None))
        signature = (items, current, bottom, side_width, sleek)
        if signature == view.workspace_strip_signature:
            return
        view.workspace_strip_signature = signature
        clear(view.workspace_buttons)
        if not items:
            view.workspace_strip.hide()
            self.arrange_rail_contents(view)
            return
        view.workspace_buttons.set_orientation(Gtk.Orientation.HORIZONTAL if bottom else Gtk.Orientation.VERTICAL)
        view.workspace_buttons.set_halign(Gtk.Align.CENTER if bottom else Gtk.Align.FILL)
        view.workspace_scroll.set_policy(Gtk.PolicyType.AUTOMATIC if bottom else Gtk.PolicyType.NEVER,
                                         Gtk.PolicyType.NEVER if bottom else Gtk.PolicyType.AUTOMATIC)
        view.workspace_scroll.set_max_content_height(64 if bottom else 170)
        for item in items:
            key = item['key']
            active = key == current
            tile = Gtk.Button()
            style = tile.get_style_context()
            style.add_class('rail-workspace')
            if active:
                style.add_class('rail-workspace-current')
            elif not item['apps']:
                style.add_class('rail-workspace-empty')
            caption = f"Workspace {item['name']}" + (' · Current' if active else '')
            tile.get_accessible().set_name(caption)
            names = ', '.join(app['name'] for app in item['apps'])
            tile.set_tooltip_text(f'{caption}\n{names}' if names else caption)
            tile.connect('clicked', lambda _widget, target=key: self.run('desktop.py', 'workspace', target))
            content = box(False, 4)
            if sleek:
                content.set_halign(Gtk.Align.CENTER)
            title = label(item['name'])
            title.set_max_width_chars(10 if bottom else 3 if key.startswith('name:') else 2)
            title.set_ellipsize(Pango.EllipsizeMode.END)
            content.pack_start(title, False, False, 0)
            two_icon_width = 90 if key.startswith('name:') else 78
            icon_limit = 2 if bottom or side_width >= two_icon_width else 1
            icon_size = 13 if not bottom and side_width < 90 else 15
            for app in item['apps'][:icon_limit]:
                size = logo_size if app['icon'] == str(logo) else icon_size
                content.pack_start(application_icon(app['icon'], size), False, False, 0)
            tile.add(content)
            view.workspace_buttons.pack_start(tile, False, False, 0)
        reveal(view.workspace_strip)
        self.arrange_rail_contents(view)

    @staticmethod
    def rail_content_width(view):
        return (view.rail.get_size_request().width - view.rail_layout.get_margin_start()
                - view.rail_layout.get_margin_end())

    @staticmethod
    def side_rail_icon_overhead(appearance):
        # Rail and tile borders, 3 px outer insets, 4 px tile padding and animation travel.
        return 18 + (8 if appearance['app_rail_effect'] in ('bounce', 'wiggle') else 0)

    def compact_rail_overhead(self, view, appearance):
        # Two borders and the 4 px inset at the bottom of the rail.
        overhead = 8 + (4 if appearance['app_rail_effect'] in ('bounce', 'wiggle') else 0)
        if appearance['app_rail_show_names']:
            text = view.rail_body.create_pango_layout('Ag')
            font = text.get_context().get_font_description().copy()
            font.set_absolute_size(max(1, round(appearance['recent_text_size'] * appearance['scale'])) * Pango.SCALE)
            text.set_font_description(font)
            overhead += text.get_pixel_size()[1] + 2
        return overhead + stand_height(appearance, True)

    def draw_rail_stand(self, tile, cr, frame, size, space, running):
        origin = frame.translate_coordinates(tile, 0, 0)
        if origin is None:
            return False
        width, height = tile.get_allocated_width(), tile.get_allocated_height()
        x = origin[0] + frame.get_allocated_width() / 2
        y = origin[1] + frame.get_allocated_height() + (2 if space == 5 else 3)
        radius = min(width * .43, size * .73)
        depth = min(height - y, space - (2 if space == 5 else 3))
        if radius < 2 or depth < 1:
            return False
        color = blend_colors(self.theme['accent'], self.theme['foreground'], .18)
        rgb = [channel / 255 for channel in rgb_channels(color)]
        cr.save()
        corner = getattr(self, 'system_radius', None)
        rounded_path(cr, 0, 0, width, height, corner if corner is not None else self.deck_preferences['appearance']['app_tile_radius'])
        cr.clip()
        if not running:
            foreground = rgb_channels(self.theme['foreground'])
            cr.set_source_rgba(*(v / 255 for v in foreground), .22)
            cr.rectangle(x - radius, y, radius * 2, 1)
            cr.fill()
            cr.restore()
            return False
        cr.translate(x, y)
        cr.scale(radius, depth)
        # Clip the upper half so no light spills upwards onto the icon.
        cr.rectangle(-1, 0, 2, 1)
        cr.clip()
        glow = cairo.RadialGradient(0, 0, 0, 0, 0, 1)
        for stop, alpha in ((0, .85), (.35, .52), (.72, .18), (1, 0)):
            glow.add_color_stop_rgba(stop, *rgb, alpha)
        cr.set_source(glow)
        cr.paint()
        cr.scale(.93, .22)
        cr.set_source(glow)
        cr.paint()
        cr.restore()
        return False

    def render_app_rail(self):
        self.render_rail_view(self.dashboard_rail)

    def render_rail_view(self, view):
        if view.rail_dragging:
            return
        mode = self.deck_preferences['appearance']['app_rail_mode']
        payload = getattr(self, 'app_lists', {})
        favourites = mode == 'favorites'
        catalog = getattr(self, 'app_catalog', {})
        pins = self.deck_preferences['rail_pins']
        pinned = set(pins)
        running = set(payload.get('running', []))
        history = payload.get('history', payload.get('recent', []))
        items = {}
        if favourites:
            order = [app['id'] for app in history] + payload.get('running', [])
            items.update((identifier, catalog[identifier]) for identifier in order
                         if identifier in running and identifier not in pinned and identifier in catalog)
        items.update((identifier, catalog[identifier]) for identifier in pins if identifier in catalog)
        if not favourites:
            for app in history:
                items.setdefault(app['id'], app)
        for identifier in payload.get('running', []):
            if identifier in catalog:
                items.setdefault(identifier, catalog[identifier])
        items = list(items.values())
        appearance = self.deck_preferences['appearance']
        bottom = appearance['app_rail_position'] == 'bottom'
        preferred_size = max(appearance['recent_icon_size'], APP_RAIL_MIN_BOTTOM_ICON_SIZE) if bottom else appearance['recent_icon_size']
        icon_size = round(preferred_size * appearance['scale'])
        effect = appearance['app_rail_effect']
        self.render_workspace_strip(view, payload.get('workspaces', {}), bottom)
        show_names = appearance['app_rail_show_names']
        compact = bottom and appearance['app_rail_bottom_height'] < APP_RAIL_COMPACT_HEIGHT
        travel = 3 if compact else 8
        if compact:
            height = round(appearance['app_rail_bottom_height'] * appearance['scale'])
            icon_size = min(icon_size, max(12, height - self.compact_rail_overhead(view, appearance)))
        elif not bottom:
            available = self.rail_content_width(view) - self.side_rail_icon_overhead(appearance)
            icon_size = min(icon_size, max(12, available))
        space = stand_height(appearance, compact)
        sleek = bool(getattr(self, 'rail_sleek', None))
        signature = (mode, icon_size, effect, bottom, compact, space, show_names, appearance['recent_text_size'], sleek,
                     [(entry['id'], entry.get('name'), entry.get('icon'), entry['id'] in running,
                       entry['id'] in pinned) for entry in items])
        if signature == view.rail_signature:
            if bottom:
                self.fit_bottom_rail(view)
            return
        view.rail_signature = signature
        # Release animation callbacks while GTK is active. Removing a tile
        # alone can defer its destroy signal until Python finalization.
        for tile in view.rail_body.get_children():
            tile.destroy()
        view.rail_targets = {}
        grid = self.root / 'templates/quickshell/icons/lucide/layout-grid.svg'
        launcher = str(grid) if sleek and grid.is_file() else 'view-app-grid-symbolic'
        items = [{'id': None, 'name': 'App launcher', 'icon': launcher}, *items]
        for app in items:
            identifier = app['id']
            action = Gtk.Button()
            action.set_focus_on_click(False)
            action.get_style_context().add_class('rail-tile')
            if bottom:
                action.set_size_request(max(68, icon_size + 26), -1)
            content = box(True, 2 if compact else 4)
            icon = application_icon(app.get('icon'), icon_size)
            if identifier is None and sleek:
                icon.connect('draw', self.draw_launcher_icon)
            if space:
                align_rail_icon(icon, icon_size)
            icon = self.animated_app_icon(action, icon, icon_size, effect, travel=travel, on_activation=True)
            is_running = identifier is not None and identifier in running
            if is_running:
                action.get_accessible().set_description('App is open')
            if space:
                icon.set_margin_bottom(space)
                icon.set_halign(Gtk.Align.CENTER)
                action.connect_after('draw', self.draw_rail_stand, icon, icon_size, space, is_running)
            elif bottom:
                icon.set_margin_end(13)
            else:
                icon.set_margin_bottom(14)
            if is_running and not space:
                icon_frame = Gtk.Overlay()
                icon_frame.set_halign(Gtk.Align.CENTER)
                icon_frame.add(icon)
                indicator = label('●', 'rail-running')
                indicator.set_halign(Gtk.Align.END)
                indicator.set_valign(Gtk.Align.END)
                indicator.get_accessible().set_name('App is open')
                icon_frame.add_overlay(indicator)
                icon_frame.set_overlay_pass_through(indicator, True)
                icon = icon_frame
            content.pack_start(icon, False, False, 0)
            if show_names:
                title = label(app.get('name', 'App'), 'app-name')
                title.set_max_width_chars(9)
                title.set_xalign(.5)
                content.pack_start(title, False, False, 0)
            action.add(content)
            action.get_accessible().set_name(app.get('name', 'App'))
            tip = app.get('name', '') + (' · Open' if identifier in running else '')
            if identifier is None:
                action.connect('clicked', lambda _widget: self.open_rail_launcher())
            elif identifier in pinned:
                tip += ' · Drag to reorder · Right-click to unpin'
                action.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, view.drag_targets, Gdk.DragAction.MOVE)
                action.connect('drag-begin', self.begin_rail_drag, view)
                action.connect('drag-end', self.end_rail_drag, view)
            else:
                tip += ' · Right-click to pin to rail'
            action.set_tooltip_text(tip)
            if identifier is not None:
                view.rail_targets[identifier] = action
                action.connect('clicked', lambda widget, app_id=identifier:
                               self.run('desktop.py', 'launch', app_id) if not getattr(widget, 'app_dragged', False) else None)
            view.rail_body.pack_start(action, False, False, 0)
        view.rail_body.show_all()
        if bottom:
            self.fit_bottom_rail(view)

    def rail_target_at(self, view, x, y):
        position = view.rail.translate_coordinates(view.rail_scroll, round(x), round(y))
        if (not position or not 0 <= position[0] < view.rail_scroll.get_allocated_width()
                or not 0 <= position[1] < view.rail_scroll.get_allocated_height()):
            return None
        for identifier, widget in view.rail_targets.items():
            coords = view.rail.translate_coordinates(widget, round(x), round(y))
            if coords and 0 <= coords[0] < widget.get_allocated_width() and 0 <= coords[1] < widget.get_allocated_height():
                return identifier
        return None

    def begin_rail_drag(self, tile, context, view):
        width, height = tile.get_allocated_width(), tile.get_allocated_height()
        scale = tile.get_scale_factor()
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * scale, height * scale)
        surface.set_device_scale(scale, scale)
        tile.draw(cairo.Context(surface))
        surface.set_device_offset(-width * scale / 2, -height * scale / 2)
        Gtk.drag_set_icon_surface(context, surface)
        view.rail_dragging = True
        tile.app_dragged = True
        tile.set_opacity(.3)

    def rail_pin_drop_location(self, view, source, x, y):
        pins = self.deck_preferences['rail_pins']
        target = self.rail_target_at(view, x, y)
        tile = view.rail_targets.get(target)
        if target not in pins or tile is source:
            return None
        local_x, local_y = view.rail.translate_coordinates(tile, x, y)
        side = view.rail_body.get_orientation() == Gtk.Orientation.VERTICAL
        if side:
            edge = 'top' if local_y < tile.get_allocated_height() / 2 else 'bottom'
        else:
            edge = 'left' if local_x < tile.get_allocated_width() / 2 else 'right'
        return target, edge

    def highlight_rail_target(self, view, location):
        if location == view.rail_drag_target:
            return
        if view.rail_drag_target:
            target, edge = view.rail_drag_target
            view.rail_targets[target].get_style_context().remove_class('rail-drop-' + edge)
        if location:
            target, edge = location
            view.rail_targets[target].get_style_context().add_class('rail-drop-' + edge)
        view.rail_drag_target = location

    def rail_drag_motion(self, view, context, x, y, time):
        source = Gtk.drag_get_source_widget(context)
        if not view.rail_dragging or source not in view.rail_targets.values():
            return False
        location = self.rail_pin_drop_location(view, source, x, y)
        self.highlight_rail_target(view, location)
        Gdk.drag_status(context, Gdk.DragAction.MOVE if location else Gdk.DragAction(0), time)
        return True

    def drop_rail_pin(self, view, context, x, y, time):
        tile = Gtk.drag_get_source_widget(context)
        source = next((identifier for identifier, widget in view.rail_targets.items() if widget is tile), None)
        if not view.rail_dragging or source is None:
            return False
        location = self.rail_pin_drop_location(view, tile, x, y)
        if location is None:
            return False
        target, edge = location
        moved = self.change_rail_favourites('pin-move', source, target, edge)
        Gtk.drag_finish(context, moved, False, time)
        return True

    def end_rail_drag(self, tile, _context, view):
        self.highlight_rail_target(view, None)
        tile.set_opacity(1)

        def finish():
            tile.app_dragged = False
            view.rail_dragging = False
            self.render_app_rail()
            return False

        GLib.idle_add(finish)

    def refresh_rail_favourites_picker(self, *, catalog_changed=False):
        window = self.rail_favourites_window
        if window is not None and window.get_visible():
            search = self.standalone_favourites_search
        elif (self.visible and self.drawer.get_visible() and self.drawer_route
              and self.drawer_route[0] in ('Add favourites', 'Search apps')):
            search = self.rail_favourites_search
        else:
            return
        if catalog_changed or not search.browse_apps:
            self.open_add_rail_favourites(search.get_text(), browse=search.browse_apps)

    def standalone_favourites_page(self, search, title):
        window = self.rail_favourites_window
        if window is None:
            window = self.create_rail_surface('poedeck-rail-favourites', GtkLayerShell.Layer.TOP)
            GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)
            window.set_resizable(False)
            window.connect('delete-event', lambda widget, _event: widget.hide() or True)
            window.connect('key-press-event', lambda widget, event:
                           widget.hide() or True if event.keyval == Gdk.KEY_Escape else False)
            self.rail_favourites_window = window
        previous = window.get_child()
        if previous is not None:
            previous.destroy()
        bounds = self.monitor.get_geometry()
        window.set_size_request(min(710, max(1, bounds.width - 48)), min(580, max(1, bounds.height - 48)))
        panel = box(True, 10)
        panel.set_border_width(24)
        panel.get_style_context().add_class('drawer')
        heading = box(False, 8)
        caption = label(title, 'card-title')
        caption.get_style_context().add_class('panel-title')
        caption.set_xalign(.5)
        heading.set_center_widget(caption)
        close = button('×', window.hide, 'Close')
        spacer = box(False, 0)
        balance = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        balance.add_widget(spacer)
        balance.add_widget(close)
        heading.pack_start(spacer, False, False, 0)
        heading.pack_end(close, False, False, 0)
        panel.pack_start(heading, False, False, 0)
        panel.pack_start(search, False, False, 0)
        content = box(True)
        panel.pack_start(scroll(content), True, True, 0)
        window.add(panel)
        self.standalone_favourites_search = search
        return content

    def open_rail_launcher(self):
        if getattr(self, 'rail_launcher_open', False):
            return
        catalog = getattr(self, 'app_catalog', {})
        if not catalog or not shutil.which('rofi') or not (self.root / 'templates/launcher.rasi').is_file():
            self.open_add_rail_favourites(browse=True)
            return
        apps = sorted(catalog.values(), key=lambda app: app['name'].casefold())
        pins = set(self.deck_preferences['rail_pins'])
        self.rail_launcher_open = True

        def finish(result, fallback=False):
            self.rail_launcher_open = False
            if fallback:
                self.open_add_rail_favourites(browse=True)
            elif result:
                action, identifier = result
                if action == 'launch':
                    self.run('desktop.py', action, identifier)
                else:
                    self.change_rail_favourites(action, identifier)
            return False

        def work():
            try:
                from app_launcher import choose
                result = choose(self.root, apps, pins, set(getattr(self, 'app_lists', {}).get('running', [])))
            except (ImportError, OSError, ValueError, subprocess.SubprocessError):
                GLib.idle_add(finish, None, True)
            else:
                GLib.idle_add(finish, result)

        threading.Thread(target=work, daemon=True).start()

    def open_add_rail_favourites(self, query='', *, browse=False):
        title = 'Search apps' if browse else 'Add favourites'
        search = Gtk.SearchEntry(placeholder_text='Find an installed app')
        search.set_text(query)
        search.browse_apps = browse
        standalone = not self.visible and self.tint_window is not None
        if standalone:
            parent = self.standalone_favourites_page(search, title)
        else:
            parent = self.drawer_page(title, editable=False, search=search,
                                      fixed_size=(710, 580) if browse else None, footer=not browse,
                                      reopen=lambda: self.open_add_rail_favourites(search.get_text(), browse=browse))
            self.rail_favourites_search = search
        entries = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        entries.set_margin_start(16)
        entries.set_margin_end(16)
        entries.set_margin_top(10)
        entries.set_margin_bottom(14)
        catalog = getattr(self, 'app_catalog', {})
        saved = set(self.deck_preferences['rail_pins'])
        for app in sorted(catalog.values(), key=lambda entry: entry['name'].casefold()):
            if not browse and app['id'] in saved:
                continue
            entry = Gtk.ListBoxRow()
            entry.search_text = (app['name'] + ' ' + app['id']).casefold()
            identifier = app['id']
            if browse:
                control = button(app['name'], lambda app_id=identifier: self.run('desktop.py', 'launch', app_id))
                control.connect('button-press-event', self.app_picker_context_menu, identifier)
            else:
                control = button(app['name'], lambda app_id=identifier: self.change_rail_favourites('pin-add', app_id))
            control.get_accessible().set_name(app['name'])
            caption = control.get_child()
            control.remove(caption)
            line = box(False, 10)
            line.pack_start(application_icon(app.get('icon'), 26), False, False, 0)
            caption.set_xalign(0)
            caption.set_ellipsize(Pango.EllipsizeMode.END)
            caption.set_max_width_chars(1)
            control.set_tooltip_text(app['name'])
            line.pack_start(caption, True, True, 0)
            control.add(line)
            entry.add(control)
            entries.add(entry)
        if entries.get_children():
            empty_message = 'No apps match your search'
        else:
            empty_message = 'All installed apps are already added' if catalog else 'Reading installed apps…'
        placeholder = label(empty_message, 'muted', True)
        placeholder.show()
        entries.set_placeholder(placeholder)
        entries.set_filter_func(lambda entry: search.get_text().strip().casefold() in entry.search_text)
        search.connect('search-changed', lambda _entry: entries.invalidate_filter())
        parent.pack_start(entries, False, False, 0)
        if standalone:
            self.rail_favourites_window.show_all()
        else:
            reveal(self.drawer)
        search.grab_focus()

    def update_deck_rail_pins(self, operation, *identifiers):
        immediate = not self.visible and self.rail_window is not None
        draft = deepcopy(self.settings.data if immediate else self.data)
        pins = draft['deck_preferences']['rail_pins']
        identifier = identifiers[0]
        if operation == 'pin-add' and identifier not in pins:
            pins.append(identifier)
        elif operation == 'pin-remove' and identifier in pins:
            pins.remove(identifier)
        elif operation == 'pin-move':
            target, edge = identifiers[1:]
            if identifier == target or identifier not in pins or target not in pins:
                return False
            pins.remove(identifier)
            pins.insert(pins.index(target) + (edge in ('bottom', 'right')), identifier)
        else:
            return False
        if self.transaction and not immediate:
            self.transaction.checkpoint()
            self.deck_preferences['rail_pins'] = pins
        else:
            try:
                self.settings.save(draft)
            except (OSError, ValueError) as exc:
                self.message(f'Could not update the app rail favourites: {exc}')
                return False
            if self.transaction:
                for pending in (self.transaction.data, *self.transaction.undo_stack, *self.transaction.redo_stack):
                    pending['deck_preferences']['rail_pins'] = pins.copy()
        self.render_app_rail()
        if operation == 'pin-add':
            self.refresh_rail_favourites_picker()
        return True

    def change_rail_favourites(self, operation, *identifiers):
        if operation != 'recent-clean':
            return self.update_deck_rail_pins(operation, *identifiers)
        if getattr(self, 'rail_change_pending', False):
            return False
        self.rail_change_pending = True

        def work():
            try:
                command = [sys.executable, str(self.root / 'scripts/desktop.py'), operation, *identifiers]
                result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=8)
                entries = json.loads(result.stdout)
            except (OSError, ValueError, subprocess.SubprocessError):
                entries = None
            GLib.idle_add(finished, entries)

        def finished(entries):
            self.rail_change_pending = False
            if self.closing:
                return False
            if entries is None:
                self.message('Could not clean recent apps.')
                return False
            self.app_lists = {**getattr(self, 'app_lists', {}), 'history': entries}
            self.render_app_rail()
            return False

        threading.Thread(target=work, daemon=True, name='poedeck-rail-favourites').start()
        return True

    def receive_wave(self,payload):
        if self.closing: return False
        self.wave=payload
        if self.visible and 'player' in self.cards: self.cards['player'].update_wave()
        return False

    def poll_profile(self):
        if self.closing: return False
        if not self.preview_window and not self.smoke:
            self.sync_quicklauncher()
        if 'power' in self.cards and not self.paused: self.cards['power'].render()
        return True

    def refresh_system_radius(self):
        radius = quicklauncher.hyprland_rounding()
        def update():
            if not self.closing and radius is not None and radius != self.system_radius:
                self.system_radius = radius
                self.apply_appearance()
        GLib.idle_add(update)

    def tick(self):
        if self.closing: return False
        now=datetime.datetime.now()
        if not (self.preview_window or self.smoke) and (self.root / 'disabled').exists():
            self.sync_dashboard_visibility()
            if self.closing:
                return False
        if self.visible:
            self.update_clock(now)
            for card in self.cards.values():
                if card.key=='calendar' and card.calendar_date!=now.date(): self.select_calendar_date(now.date())
                card.update_freshness()
                for widget in card.body.get_children():
                    if isinstance(widget,Graph): widget.queue_draw()
        if self.visible or self.quicklauncher_process is not None or (self.rail_window is not None and self.rail_window.get_visible()):
            if self.guard and quicklauncher.is_hyprland() and time.monotonic() >= self.next_radius_check:
                self.next_radius_check = time.monotonic() + 5
                threading.Thread(target=self.refresh_system_radius, daemon=True).start()
            theme_stamps = []
            paths = [self.root / 'colors.scss', self.root / 'state/active-wallpaper.json']
            for path in paths:
                try:
                    theme_stamps.append(path.stat().st_mtime_ns)
                except OSError:
                    theme_stamps.append(None)
            if (theme_stamps != self.theme_stamp or
                    self.surface_settings() != self.gradient_settings):
                self.theme_stamp = theme_stamps
                self.apply_appearance()
        bar_height = self.native_bar_height()
        if bar_height != getattr(self, 'last_bar_height', None):
            self.last_bar_height = bar_height
            self.apply_dashboard_size()
        self.children=[child for child in self.children if child.poll() is None]
        return True

    def start_ipc(self):
        self.ipc_path.parent.mkdir(parents=True,exist_ok=True)
        self.ipc_path.unlink(missing_ok=True)
        self.server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.server.bind(str(self.ipc_path)); self.ipc_path.chmod(0o600)
        self.server.listen(4); self.server.settimeout(.5)
        def serve():
            while not self.closing:
                try:
                    connection,_=self.server.accept()
                    with connection:
                        connection.settimeout(1)
                        command=connection.recv(100).decode(errors='replace').strip()
                        if command in ('open-hub dashboard', 'open-hub bar', 'open-hub rail', 'open-hub appearance'):
                            GLib.idle_add(self.open_hub, command.split()[1])
                            connection.sendall(b'ok\n')
                        elif command=='open-appearance':
                            GLib.idle_add(self.open_settings,'Appearance');connection.sendall(b'ok\n')
                        elif command in ('open-sddm', 'open-profile-picture'):
                            GLib.idle_add(self.open_login_image, command == 'open-profile-picture')
                            connection.sendall(b'ok\n')
                        elif command == 'app-launcher':
                            GLib.idle_add(self.open_rail_launcher)
                            connection.sendall(b'ok\n')
                        elif command == 'toggle-theme':
                            GLib.idle_add(self.toggle_theme, None); connection.sendall(b'ok\n')
                        elif command=='visibility':
                            GLib.idle_add(self.sync_dashboard_visibility); connection.sendall(b'ok\n')
                        elif command=='quit': GLib.idle_add(self.quit); connection.sendall(b'ok\n')
                        elif command == 'status' or command.startswith('ready '):
                            # Do not let the listener thread report UI readiness on its own.
                            if command != 'status' and command != 'ready ' + self.ready_token:
                                connection.sendall(b'not-ready\n')
                                continue
                            ready = threading.Event()
                            def mark_ready(event=ready):
                                event.set()
                                return False
                            source = GLib.idle_add(mark_ready)
                            if ready.wait(.5) and not self.closing:
                                connection.sendall((('active' if command == 'status' else command) + '\n').encode())
                            else:
                                if not ready.is_set():
                                    GLib.source_remove(source)
                                connection.sendall(b'not-ready\n')
                        elif command in ('bar-show', 'bar-hide'):
                            GLib.idle_add(self.set_bar_revealed, command == 'bar-show')
                            connection.sendall(b'ok\n')
                        elif command == 'quicklauncher-state':
                            state = {'rail': getattr(self, 'rail_join', {}),
                                     'dashboardOpacity': self.deck_preferences['appearance']['opacity'] if self.visible else 0,
                                     'workspaces': getattr(self, 'quicklauncher_workspaces', {}),
                                     'palette': getattr(self, 'quicklauncher_palette', {})}
                            connection.sendall(json.dumps(state).encode() + b'\n')
                        elif command=='diagnostics': connection.sendall(self.diagnostic_payload.encode()+b'\n')
                        elif command=='reload': GLib.idle_add(self.reload); connection.sendall(b'ok\n')
                except (OSError,TimeoutError): continue
        threading.Thread(target=serve,daemon=True,name='poedeck-control').start()

    def reload(self):
        if self.closing: return False
        if self.transaction:
            self.message('Finish your current edits before reloading settings'); return False
        kora_icon_theme.cache_clear()
        self.dashboard_rail.rail_signature = None
        self.dashboard_rail.workspace_strip_signature = None
        self.settings=Settings(self.root); self.populate_profiles(); self.apply_appearance(); self.build_cards()
        self.engine.configure(self.data)
        if not self.preview_window and not self.smoke:
            self.sync_quicklauncher()
        return self.sync_dashboard_visibility()

    def smoke_test(self):
        """Exercise the actual widgets on an offscreen GTK window."""
        try:
            if not self.cards: raise RuntimeError('No cards were created')
            if not getattr(self,'smoke_zoomed',False):
                self.change_zoom(.25)
                if self.deck_preferences['appearance']['scale']!=1.25: raise RuntimeError('Zoom in failed')
                self.change_zoom(reset=True)
                if self.deck_preferences['appearance']['scale']!=1: raise RuntimeError('Zoom reset failed')
                self.smoke_zoomed=True
                GLib.timeout_add(400,self.smoke_test)
                return False
            self.edit_layout()
            if not self.toolbar.get_mapped(): raise RuntimeError('Editing toolbar is hidden')
            for control in self.toolbar.get_children():
                if not control.get_visible(): raise RuntimeError('Editing control is hidden')
            if not all(card.cover.get_visible() for card in self.cards.values()): raise RuntimeError('Drag overlay is hidden')
            from types import SimpleNamespace
            if 'system' in self.cards and 'connectivity' in self.cards:
                original=deepcopy(self.layout)
                card=self.cards['system']; target=self.layout['connectivity']
                origin=self.layout['system']; width,height=self.canvas_size
                press=SimpleNamespace(button=1,x=card.get_allocated_width()/2,y=card.get_allocated_height()/2,x_root=100,y_root=100)
                card.press(card.cover,press)
                dx=((target[0]+target[2]/2)-(origin[0]+origin[2]/2))*width
                dy=((target[1]+target[3]/2)-(origin[1]+origin[3]/2))*height
                card.motion(card.cover,SimpleNamespace(x_root=100+dx,y_root=100+dy))
                card.release(card.cover,SimpleNamespace(x_root=100+dx,y_root=100+dy))
                if self.layout['system']!=original['connectivity']: raise RuntimeError('Pointer-driven card swap failed')
                self.undo()
                # Fitting a saved layout can round normalized coordinates by subpixel amounts.
                if self.layout.keys() != original.keys() or any(
                    not math.isclose(restored, previous, abs_tol=1e-6)
                    for key in original
                    for restored, previous in zip(self.layout[key], original[key])
                ):
                    raise RuntimeError('Undo did not restore the layout')
                self.redo()
            for card in self.cards.values():
                for point in ((1,1),(card.get_allocated_width()-1,1),(1,card.get_allocated_height()-1)):
                    if not card.edge(*point): raise RuntimeError('Missing resize handle')
            self.reset_layout(); self.undo(); self.redo()
            for section in ('Refresh intervals','Appearance','Clock & date','Cards','Layouts','Decks'):
                self.open_settings(section)
                if not self.drawer.get_visible(): raise RuntimeError(section+' panel is hidden')
            self.edit_layout_profile('duplicate', 'Smoke profile')
            self.edit_layout_profile('rename', 'Smoke renamed')
            self.edit_layout_profile('remove')
            for key in ('notes','tasks','weather','feeds','containers','nas','remote'):
                if self.toggle_card(key,True):self.cards[key].render()
            self.cancel()
            before=deepcopy(self.settings.data)
            self.open_settings('Refresh intervals')
            self.set_interval('cpu',17)
            self.save()
            if Settings(self.root).deck_preferences['refresh']['cpu']!=17: raise RuntimeError('Save did not persist interval')
            self.open_settings('Refresh intervals'); self.set_interval('cpu',19); self.cancel()
            if (self.settings.deck_preferences['refresh']['cpu']!=17 or
                    Settings(self.root).deck_preferences['refresh']['cpu']!=17): raise RuntimeError('Cancel did not restore interval')
            self.settings.save(before); self.engine.configure(self.data)
            self.show_health()
            if not self.drawer.get_visible(): raise RuntimeError('Health panel is hidden')
            self.drawer.hide()
            validate(self.data)
            allocation=self.fixed.get_allocation()
            for card in self.cards.values():
                bounds=card.get_allocation()
                if bounds.width<1 or bounds.height<1: raise RuntimeError('A card has no size')
            atomic_json(self.root/'state/smoke-result.json',{'ok':True,'cards':list(self.cards),'canvas':[allocation.width,allocation.height]})
            GLib.timeout_add(500,self.capture_smoke)
        except Exception as exc:
            atomic_json(self.root/'state/smoke-result.json',{'ok':False,'error':str(exc)})
            self.quit()
        return False

    def capture_smoke(self):
        try:
            width,height=self.canvas_size
            for key,card in self.cards.items():
                allocation=card.get_allocation()
                if allocation.x<0 or allocation.y<0 or allocation.x+allocation.width>width+2 or allocation.y+allocation.height>height+2:
                    raise RuntimeError(f'{key} extends beyond the dashboard canvas: {allocation.x},{allocation.y} {allocation.width}x{allocation.height} in {width}x{height}')
        except Exception as exc:
            atomic_json(self.root/'state/smoke-result.json',{'ok':False,'error':str(exc)})
        if isinstance(self.window,Gtk.OffscreenWindow):
            pixbuf=self.window.get_pixbuf()
            if pixbuf: pixbuf.savev(str(self.root/'state/smoke.png'),'png',[],[])
        self.quit()
        return False

    def quit(self):
        if self.closing: return False
        self.closing=True
        if self.guard_timer:
            GLib.source_remove(self.guard_timer)
            self.confirm_layout()
        self.release_hub_bar()
        if self.note_timer:
            GLib.source_remove(self.note_timer); self.save_note()
        self.set_surface_visible(False)
        for window in (self.rail_window, self.rail_settings_window, self.hub_layer, self.hub_native_window, self.rail_favourites_window):
            if window is not None:
                window.destroy()
        if self.blur_window is not None:
            self.blur_window.destroy()
        if self.tint_window is not None:
            self.tint_window.destroy()
        if self.calendar_file_chooser is not None:
            self.calendar_file_chooser.destroy()
            self.calendar_file_chooser = None
        self.calendar_pool.shutdown(wait=False,cancel_futures=True)
        if hasattr(self,'engine'): self.engine.close()
        for child in self.children:
            try: os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError: pass
        for child in self.children:
            try: child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try: os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError: pass
        if hasattr(self,'server'): self.server.close(); self.ipc_path.unlink(missing_ok=True)
        self.history.close()
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(),self.provider)
        Gtk.main_quit()
        return False


def ipc(root,command):
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(2); connection.connect(str(Path(root)/'state/native.sock'))
            connection.sendall(command.encode()); result=connection.recv(65536).decode().strip()
        if command=='quit':
            deadline=time.monotonic()+12
            while (Path(root)/'state/native.sock').exists() and time.monotonic()<deadline:
                time.sleep(.05)
        return result
    except OSError: return ''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--preview',action='store_true')
    parser.add_argument('--smoke',action='store_true')
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--check-session',action='store_true')
    parser.add_argument('--size',default='1440x960',help='Preview/offscreen window size')
    parser.add_argument('--control',choices=['quit','status','reload','diagnostics','visibility','toggle-theme'])
    args=parser.parse_args()
    if args.check_session:
        display, _ = Gtk.init_check([])
        print(json.dumps({'basic_window': bool(display),
                          'layer_shell_installed': GtkLayerShell is not None,
                          'layer_shell': bool(display and GtkLayerShell is not None and GtkLayerShell.is_supported())}))
        return 0
    if args.check:
        if shutdown_signal_registrar() is None:
            print('GLib does not provide a POSIX signal registrar.', file=sys.stderr)
            return 1
        if not load_bundled_font(args.root):
            print('PoeDeck could not load its bundled Fira Sans font.', file=sys.stderr)
            return 1
        print('GTK 3 and the bundled dashboard font are available')
        return 0
    if args.control:
        result=ipc(args.root,args.control)
        if result: print(result)
        return 0 if result else 1
    args.root.mkdir(parents=True,exist_ok=True)
    with (args.root/'.native.lock').open('w') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            ipc(args.root,'reload'); return 0
        try:
            size=tuple(int(value) for value in args.size.split('x'))
            if len(size)!=2 or min(size)<320: raise ValueError()
        except ValueError: parser.error('Use a preview size such as 1440x960, with both dimensions at least 320')
        app=Dashboard(args.root,args.preview,args.smoke,size)
        add_shutdown_signal(signal.SIGTERM, app.quit)
        add_shutdown_signal(signal.SIGINT, app.quit)
        Gtk.main()
        if args.smoke:
            return 0 if read_json(args.root/'state/smoke-result.json',{}).get('ok') else 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
