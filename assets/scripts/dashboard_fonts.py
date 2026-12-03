"""Font assets used by the installer and dashboard."""
import os
from pathlib import Path
import subprocess
import tempfile


DEFAULT_FONT = 'Fira Sans'
BUNDLED_FONTS = {DEFAULT_FONT: 'FiraSans-SemiBold.ttf', 'JetBrains Mono': 'JetBrainsMono.ttf'}


def expose_bundled_font(root, family):
    font = root / 'fonts' / BUNDLED_FONTS[family]
    try:
        pattern = f'{family}:weight=demibold' if family == DEFAULT_FONT else family
        match = subprocess.run(['fc-match', '-f', '%{family}\\n%{weight}', pattern],
                               check=True, capture_output=True, text=True, timeout=3)
        families, _, weight = match.stdout.partition('\n')
        if family in families.split(',') and (family != DEFAULT_FONT or weight == '180'):
            return
    except (OSError, subprocess.SubprocessError):
        pass
    destination = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'fonts/poedeck'
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.staging-', dir=destination) as staging:
        names = (font.name, 'FiraSans-OFL.txt' if family == DEFAULT_FONT else 'OFL.txt')
        for name in names:
            staged = Path(staging) / name
            staged.write_bytes((font.parent / name).read_bytes())
            staged.replace(destination / name)
    subprocess.run(['fc-cache', '-f', str(destination)], check=True, timeout=15)
