"""Portable colour profiles. Theme packs contain data only, never CSS or executable code."""
from copy import deepcopy
import json
from pathlib import Path
import re

from surface_theme import blend_colors, button_preferences, gradient_preferences

DATA = Path(__file__).resolve().parents[1] / 'templates/themes'
PALETTES = json.loads((DATA / 'palettes.json').read_text(encoding='utf-8'))
ROLES = ('background', 'card', 'foreground', 'muted', 'border', 'accent', 'secondary')
MODES = ('dark', 'light')
# Radius, button radius, card opacity, bar opacity, accent edge.
STYLES = {
    'classic': ('Classic', None, None, None, None, 0),
    'glass': ('Glass', 16, 10, .52, 30, 1),
    'material': ('Material', 22, 18, .96, 96, 0),
    'floating': ('Floating', 24, 24, .80, 72, 2),
    'minimal': ('Minimal', 4, 4, .91, 88, 0),
    'angular': ('Angular', 0, 0, .86, 90, 4),
    'chrome': ('Chrome', 14, 20, .98, 100, 3),
}
FORMAT = 'poedeck-theme-v1'
OVERRIDES = {'cards': 'Card colours', 'geometry': 'Card shape and opacity', 'rail': 'Rail style',
             'bar': 'Bar shape and opacity', 'gradient': 'Gradient', 'buttons': 'Buttons'}
PROFILE_KEYS = ('theme', 'gradient', 'buttons')


def variant(key, mode):
    colors = {role: PALETTES[key][role] for role in ROLES}
    if mode == 'light':
        accent = colors['accent']
        colors.update(background=blend_colors('#ffffff', accent, .21),
                      card=blend_colors('#ffffff', accent, .075),
                      foreground=colors['card'], border=blend_colors('#ffffff', accent, .66),
                      muted=blend_colors(colors['background'], accent, .40),
                      accent=blend_colors(colors['background'], accent, .49),
                      secondary=blend_colors(colors['background'], colors['secondary'], .60))
    return colors


def preferences(raw=None):
    raw = raw if isinstance(raw, dict) else {}
    def choice(key, options, fallback):
        return raw[key] if isinstance(raw.get(key), str) and raw[key] in options else fallback
    result = {'style': choice('style', STYLES, 'classic'), 'custom': {}}
    result['keep'] = [key for key in OVERRIDES if isinstance(raw.get('keep'), list) and key in raw['keep']]
    custom = raw.get('custom')
    for mode in MODES:
        result[mode] = choice(mode, (*PALETTES, 'custom', 'wallpaper'), 'wallpaper')
        values = custom.get(mode) if isinstance(custom, dict) else None
        defaults = variant('cobalt-night', mode)
        if isinstance(values, dict):
            defaults.update({key: value for key, value in values.items() if key in ROLES
                             and isinstance(value, str) and re.fullmatch('#[0-9a-fA-F]{6}', value)})
        result['custom'][mode] = defaults
    return result


def colors_for(theme, mode):
    key = theme[mode]
    if key == 'wallpaper':
        return {}
    return theme['custom'][mode].copy() if key == 'custom' else variant(key, mode)


def profile(data):
    return {key: deepcopy(data[key]) for key in PROFILE_KEYS}


def apply_profile(prefs, values):
    # The existing colour editors retain references to these dictionaries.
    for key in PROFILE_KEYS:
        prefs[key].clear()
        prefs[key].update(deepcopy(values[key]))


def parse_profile(raw):
    if not isinstance(raw, dict):
        raise ValueError('Expected a PoeDeck theme.')
    normalized = dict(theme=preferences(raw.get('theme')), gradient=gradient_preferences(raw.get('gradient')),
                      buttons=button_preferences(raw.get('buttons')))
    if json.dumps(raw, sort_keys=True) != json.dumps(normalized, sort_keys=True):
        raise ValueError('Invalid colours, preset or unsupported theme settings.')
    return normalized


def library(raw):
    result = {}
    if isinstance(raw, dict):
        for name, data in raw.items():
            if isinstance(name, str) and 0 < len(name) <= 4096 and name.isprintable():
                try:
                    result[name] = parse_profile(data)
                except (TypeError, ValueError, RecursionError):
                    continue
    return result


def pack(prefs):
    return json.dumps({'format': FORMAT, 'profile': profile(prefs)}, indent=2) + '\n'


def unpack(text):
    if len(text) > 32768:
        raise ValueError('Theme packs must be under 32 KB.')
    try:
        data = json.loads(text)
        if isinstance(data, dict) and data.get('format') == FORMAT:
            return parse_profile(data.get('profile'))
    except (RecursionError, TypeError, json.JSONDecodeError):
        pass
    raise ValueError('Choose a valid PoeDeck theme pack.')


def wallpaper(root):
    for filename, field in [('active-wallpaper.json', 'path'), ('native-desktop.json', 'wallpaper')]:
        try:
            path = json.loads((root / 'state' / filename).read_text()).get(field)
            if isinstance(path, str) and path:
                return path
        except (ValueError, OSError, AttributeError):
            pass
    return ''


def active_preferences(root, saved):
    if saved.get('wallpaperThemes'):
        selected = saved['wallpaperThemes'].get(wallpaper(root))
        if selected:
            return {**saved, **deepcopy(selected)}
    return saved


def styling(theme):
    name, radius, button, opacity, bar, edge = STYLES[theme['style']]
    return dict(name=name, radius=radius, button=button, opacity=opacity, bar=bar, edge=edge)


def surface_specs(prefs, mode):
    theme = prefs['theme']
    gradient, buttons = prefs['gradient'], prefs['buttons']
    if theme[mode] != 'wallpaper':
        if 'gradient' not in theme['keep']:
            gradient = dict(gradient, manual=False)
        if 'buttons' not in theme['keep']:
            buttons = dict(buttons, mode='follow')
    return gradient, buttons


def card_radius(theme, appearance):
    radius = styling(theme)['radius']
    return appearance['card_radius'] if radius is None or 'geometry' in theme['keep'] else radius
