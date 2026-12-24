"""Shared wallpaper colours for PoeDeck surfaces."""
import json
import math
import re
import socket


def dashboard_palette(root):
    """Use the same live colours as the bar, including unsaved theme previews."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(.5)
            connection.connect(str(root / 'state/native.sock'))
            connection.sendall(b'quicklauncher-state\n')
            with connection.makefile('rb') as stream:
                palette = json.loads(stream.readline()).get('palette', {})
        return {key: value for key, value in palette.items()
                if isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value)}
    except (OSError, ValueError, AttributeError):
        return {}


def rgb_channels(color):
    return tuple(int(color[index:index+2], 16) for index in (1, 3, 5))


def blend_colors(base, tint, strength):
    channels = (round(first * (1 - strength) + second * strength)
                for first, second in zip(rgb_channels(base), rgb_channels(tint)))
    return '#{:02x}{:02x}{:02x}'.format(*channels)


def sample_stops(stops, fraction):
    """Sample the same evenly spaced stops used by GTK and QuickShell."""
    if not stops:
        raise ValueError('Gradient needs at least one colour')
    if len(stops) == 1:
        return stops[0]
    position = max(0, min(1, fraction)) * (len(stops) - 1)
    index = min(len(stops) - 2, int(position))
    return blend_colors(stops[index], stops[index + 1], position - index)


# Rofi overlays each wallpaper colour at alpha 0x45 on the same surface.
TINT = 0x45 / 255


DIRECTIONS = {'right': 'Left to right', 'left': 'Right to left',
              'bottom': 'Top to bottom', 'top': 'Bottom to top'}
DEFAULT_COLORS = ['#547cbf', '#9e46ab', '#e48362', '#39aeaf']


def gradient_preferences(value):
    raw = value if isinstance(value, dict) else {}
    colors = raw.get('colors')
    colors = colors if isinstance(colors, list) else []
    def number(key, low, high, default):
        value = raw.get(key)
        return min(high, max(low, value)) if type(value) is int else default

    return {'manual': raw.get('manual') is True,
            'count': number('count', 1, 4, 2),
            'direction': raw.get('direction') if raw.get('direction') in tuple(DIRECTIONS) else 'right',
            'mirror': raw.get('mirror') is True,
            'opacity': number('opacity', 0, 100, 27),
            'colors': [colors[i] if i < len(colors) and isinstance(colors[i], str)
                       and re.fullmatch(r'#[0-9a-fA-F]{6}', colors[i]) else default
                       for i, default in enumerate(DEFAULT_COLORS)]}


def button_preferences(raw):
    raw = raw if isinstance(raw, dict) else {}
    spec = gradient_preferences(raw)
    spec.pop('manual')
    spec['mode'] = raw.get('mode') if raw.get('mode') in ('follow', 'solid', 'gradient') else 'follow'
    spec['count'] = max(2, spec['count'])
    if 'opacity' not in raw:
        spec['opacity'] = 75
    return spec


def apply_gradient(palette, spec):
    """Keep the original wallpaper pair available when leaving manual mode."""
    spec = gradient_preferences(spec)
    first = palette.setdefault('wallStart', palette['start'])
    last = palette.setdefault('wallEnd', palette['end'])
    stops = spec['colors'][:spec['count']] if spec['manual'] else [first, last]
    if spec['direction'] in ('left', 'top'):
        stops.reverse()
    if spec['mirror']:
        stops += stops[-2::-1]
    if len(stops) == 1:
        stops *= 2
    palette.update(start=stops[0], end=stops[-1], stops=stops,
                   vertical=spec['direction'] in ('top', 'bottom'),
                   tint=round(spec['opacity'] * 255 / 100) / 255)
    palette['fills'] = surface_colors(palette)
    palette.update(left=palette['fills'][0], right=palette['fills'][-1])
    return palette


def surface_colors(palette, base=None, strength=None):
    base = base or palette['surface']
    amount = palette.get('tint', TINT)
    if strength is not None:
        amount = min(1, amount * strength / TINT)
    return [blend_colors(base, color, amount)
            for color in palette.get('stops', [palette['start'], palette['end']])]


def surface_stops(palette, base=None, strength=None):
    colors = surface_colors(palette, base, strength)
    return {'left': colors[0], 'right': colors[-1]}


def button_styles(palette, raw=None):
    """Resolve the same three button states for GTK, Rofi and Quickshell."""
    spec = button_preferences(raw)
    custom = spec['mode'] != 'follow'
    base = palette['card']
    if palette.get('singleAccent'):
        accent = palette['accent']
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055)**2.4
                  for v in (channel / 255 for channel in rgb_channels(accent))]
        luminance = sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))
        return dict(custom=False, flat=True, vertical=False, ink=palette['foreground'],
                    activeInk='#000000' if luminance > .179 else '#ffffff',
                    normal=[base, base], hover=[accent, accent], selected=[accent, accent])
    if custom:
        if spec['mode'] == 'solid':
            spec.update(count=1, mirror=False)
        colors = apply_gradient(dict(palette), dict(spec, manual=True))
        normal = surface_colors(colors, base)
        # Choose a label colour from the centre of the button, where text sits.
        mid = len(normal) // 2
        centre = blend_colors(normal[(len(normal)-1)//2], normal[mid], .5)
        channels = [v / 255 for v in rgb_channels(centre)]
        linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in channels]
        luminance = sum(v*w for v, w in zip(linear, (.2126, .7152, .0722)))
        ink = '#14121a' if luminance > .18 else '#ffffff'
        highlight = '#000000' if luminance > .18 else '#ffffff'
        hover = [blend_colors(c, highlight, .12) for c in normal]
        selected = [blend_colors(c, highlight, .20) for c in normal]
    else:
        colors = palette
        ink = palette['foreground']
        normal, hover, selected = [surface_colors(colors, base, amount) for amount in (.18, .34, .44)]
    return dict(custom=custom, vertical=colors.get('vertical', False), ink=ink,
                normal=normal, hover=hover, selected=selected)


def button_css(styles, state='normal', opacity=1):
    if styles.get('flat') and state == 'normal':
        red, green, blue = rgb_channels(styles['ink'])
        return f'rgba({red},{green},{blue},{.07 * opacity:g})'
    return stops_css(styles[state], styles['vertical'], opacity)


def gradient_css(palette, base=None, strength=None, opacity=1):
    return stops_css(surface_colors(palette, base, strength), palette.get('vertical'), opacity)


def stops_css(colors, vertical, opacity):
    def color(value):
        if opacity == 1:
            return value
        red, green, blue = rgb_channels(value)
        return f'rgba({red},{green},{blue},{opacity})'
    direction = 'bottom' if vertical else 'right'
    stops = ', '.join(color(c) for c in colors)
    return f'linear-gradient(to {direction}, {stops})'


def read_palette(root, palette=None, *, prefs=None):
    from quicklauncher import read_settings, effective_bar_preferences

    from theme_manager import colors_for, styling, surface_specs
    deck = read_settings(root / 'dashboard.json').get('deck_preferences', {})
    light = deck.get('appearance', {}).get('theme_mode') == 'light'
    if prefs is None:
        prefs = effective_bar_preferences(root)
    theme = prefs['theme']
    try:
        colors = dict(re.findall(r'\$(\w+):\s*(#[0-9a-fA-F]{6})', (root / 'colors.scss').read_text()))
    except OSError:
        colors = {}
    if palette is None:
        palette = dashboard_palette(root)
    bg = palette.get('surface', '#f1f4fa' if light else colors.get('background', '#161421'))
    fg = palette.get('foreground', '#202a3b' if light else colors.get('foreground', '#f5f0ff'))
    card = palette.get('card', '#ffffff' if light else colors.get('card', bg))
    accent = palette.get('accent', palette.get('start', colors.get('accent', '#91b6ed')))
    result = dict(surface=bg, foreground=fg, card=card, singleAccent=True)
    selected = colors_for(theme, 'light' if light else 'dark')
    if selected and not palette.get('accent'):
        result.update(surface=selected['background'], card=selected['card'], foreground=selected['foreground'])
        accent = selected['accent']
    result.update(start=accent, end=accent, accent=accent)
    result['style'] = styling(theme)
    gradient, buttons = surface_specs(prefs, 'light' if light else 'dark')
    apply_gradient(result, gradient)
    result['buttons'] = button_styles(result, buttons)
    return result


def desktop_css(root, template='native-desktop.css', palette=None):
    colors = read_palette(root, palette)
    buttons = colors['buttons']
    tokens = {'SURFACE': colors['surface'], 'PANEL': colors['card'], 'TEXT': colors['foreground'],
              'ACCENT': colors['accent'], 'START': colors['start'], 'END': colors['end'],
              'GRADIENT': gradient_css(colors), 'BUTTON': button_css(buttons),
              'HOVER': button_css(buttons, 'hover'), 'SELECTED': button_css(buttons, 'selected'),
              'BUTTON_TEXT': buttons['ink'], 'ACTIVE_TEXT': buttons['activeInk']}
    css = (root / 'templates' / template).read_text()
    for key, value in tokens.items():
        css = css.replace('@' + key + '@', value)
    style = colors['style']
    if style['radius'] is not None:
        css = re.sub(r'border-radius: (\d+)px;', lambda m: 'border-radius: ' +
                     str(style['button'] if int(m[1]) < 10 else style['radius']) + 'px;', css)
    return css.encode()


def rounded_path(cr, x, y, width, height, radius):
    r = min(radius, width / 2, height / 2)
    if r <= 0:
        cr.rectangle(x, y, width, height)
        return
    cr.new_sub_path()
    centers = ((x+width-r, y+r), (x+width-r, y+height-r), (x+r, y+height-r), (x+r, y+r))
    for i, (cx, cy) in enumerate(centers):
        cr.arc(cx, cy, r, (i-1)*math.pi/2, i*math.pi/2)
    cr.close_path()
