"""Wallpaper-aware Rofi theme and rail actions."""
import json
import re
import subprocess

from surface_theme import dashboard_palette, read_palette


def theme_args(root):
    theme = root / 'templates/launcher.rasi'
    palette = read_palette(root, dashboard_palette(root))
    bg, fg, card = palette['surface'], palette['foreground'], palette['card']
    start, end = palette['start'], palette['end']
    direction = 'bottom' if palette['vertical'] else 'right'
    alpha = round(palette['tint'] * 255)
    stops = ', '.join(f'{color}{alpha:02x}' for color in palette['stops'])
    rules = (f'* {{ text-color: {fg}; }} window {{ background-color: {bg}f5; border-color: {start}; '
             f'background-image: linear-gradient(to {direction}, {stops}); }} '
             'banner { background-color: transparent; } '
             f'inputbar {{ background-color: {card}ee; }} '
             f'entry {{ placeholder-color: {fg}bb; }} element selected {{ background-color: {end}55; }}')
    style = palette.get('style', {})
    if style.get('radius') is not None:
        rules += (f' window {{ border-radius: {style["radius"]}px; }}'
                  f' element {{ border-radius: {style["button"]}px; }}')
    return ['-no-config', '-show-icons', '-theme', str(theme), '-theme-str', rules,
            '-me-select-entry', '', '-me-accept-entry', 'MousePrimary', '-hover-select', '-click-to-exit']


def clean(value):
    return re.sub(r'[\x00-\x1f]', ' ', str(value or ''))


def choose(root, apps, pins):
    """Return a desktop action, None on dismissal, or raise for GTK fallback."""
    args = ['rofi', '-dmenu', '-i', '-no-custom', '-format', 'i', *theme_args(root)]
    base_args = args.copy()
    active = [str(i) for i, app in enumerate(apps) if app['id'] in pins]
    if active:
        marker = json.dumps(str(root / 'templates/launcher-pin.svg'), ensure_ascii=False)
        args += ['-a', ','.join(active), '-theme-str',
                 'element { padding: 8px 14px 8px 30px; } '
                 f'element normal active, element alternate active, element selected active {{ background-image: url({marker}, width); }}']
    rows = [clean(app['name']) +
            '\0icon\x1f' + clean(app.get('icon')) + '\x1fmeta\x1f' + clean(app['id']) for app in apps]
    result = subprocess.run([*args, '-kb-cancel', 'Escape,Control+g', '-kb-custom-1', 'MouseSecondary',
                             '-mesg', 'Left-click to open    ·    Right-click to pin or unpin    ·    <span foreground="#ffad42">●</span> Pinned'],
                            input='\n'.join(rows) + '\n', text=True, stdout=subprocess.PIPE)
    if result.returncode == 1:
        return None
    if result.returncode not in (0, 10):
        raise OSError('Rofi launcher unavailable')
    index = int(result.stdout)
    if not 0 <= index < len(apps):
        return None
    app = apps[index]
    identifier = app['id']
    if result.returncode == 0:
        return 'launch', identifier
    pinned = identifier in pins
    action = 'Unpin from rail' if pinned else 'Pin to rail'
    confirm = subprocess.run([*base_args, '-theme-str', 'listview { lines: 2; } entry { placeholder: "Rail actions"; }'],
                             input=f"{action} — {clean(app['name'])}\nCancel\n", text=True, stdout=subprocess.PIPE)
    if confirm.returncode == 0 and confirm.stdout.strip() == '0':
        return ('pin-remove' if pinned else 'pin-add'), identifier
    return None
