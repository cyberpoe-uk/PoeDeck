"""Read the active Silent SDDM wallpaper and write an authenticated override.

The elevated entry point imports only the standard library. The caller decodes
and re-encodes the selected image as PNG before sending it on standard input.
"""
import configparser
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile

SYSTEM_CONFIG = Path('/etc')
VENDOR_CONFIG = Path('/usr/lib/sddm/sddm.conf.d')
THEMES = Path('/usr/share/sddm/themes')
SCREENS = ('LoginScreen', 'LockScreen')
MAX_IMAGE_BYTES = 64 * 1024 * 1024
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
SECTION = re.compile(r'(?m)^[ \t]*\[([^\]\r\n]+)\][^\n]*\n?')


def config():
    parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=('=',))
    parser.optionxform = str
    return parser


def setting(parser, section, key, default=''):
    return parser.get(section, key, fallback=default).strip().strip('"')


def system_config():
    system = config()
    system.read([*sorted(VENDOR_CONFIG.glob('*.conf')),
                 *sorted((SYSTEM_CONFIG / 'sddm.conf.d').glob('*.conf')),
                 SYSTEM_CONFIG / 'sddm.conf'], encoding='utf-8')
    return system


def profile_picture_path(uid):
    system = system_config()
    if not system.getboolean('Theme', 'EnableAvatars', fallback=True):
        raise ValueError('Profile pictures are disabled in the SDDM configuration.')
    directory = Path(setting(system, 'Theme', 'FacesDir', '/usr/share/sddm/faces'))
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError('The configured SDDM faces directory is unavailable.')
    username = pwd.getpwuid(uid).pw_name
    if not username or username in ('.', '..') or Path(username).name != username:
        raise ValueError('The current user has an invalid account name.')
    return directory / (username + '.face.icon')


def theme_files():
    system = system_config()
    name = setting(system, 'Theme', 'Current')
    if not name or name in ('.', '..') or Path(name).name != name:
        raise ValueError('No external SDDM theme is configured.')
    theme_root = Path(setting(system, 'Theme', 'ThemeDir', str(THEMES)))
    if not theme_root.is_absolute():
        raise ValueError('The configured SDDM theme directory must be an absolute path.')
    theme = theme_root / name
    metadata = config()
    metadata.read(theme / 'metadata.desktop', encoding='utf-8')
    if setting(metadata, 'SddmGreeterTheme', 'Theme-Id') != 'silent':
        raise ValueError(f'The active SDDM theme ({name}) is unsupported. This control works with Silent SDDM, including ML4W.')
    preset = theme / setting(metadata, 'SddmGreeterTheme', 'ConfigFile', 'theme.conf')
    if not preset.resolve().is_relative_to(theme.resolve()) or not preset.is_file():
        raise ValueError('The active SDDM theme preset could not be found.')
    return name, preset, preset.with_name(preset.name + '.user'), theme / 'backgrounds'


def wallpaper_status():
    name, preset, override, backgrounds = theme_files()
    if not backgrounds.is_dir():
        raise ValueError('The SDDM theme background directory could not be found.')
    defaults, custom = config(), config()
    defaults.read(preset, encoding='utf-8')
    custom.read(override, encoding='utf-8')
    images = {}
    for screen in SCREENS:
        value = (setting(custom, screen, 'background')
                 or setting(defaults, screen, 'background') or 'default.jpg')
        path = backgrounds / value
        if not path.resolve().is_relative_to(backgrounds.resolve()):
            raise ValueError('The configured SDDM background is outside the theme directory.')
        solid = (setting(custom, screen, 'use-background-color')
                 or setting(defaults, screen, 'use-background-color'))
        images[screen] = None if solid.lower() in ('true', '1') else path
    return name, preset, override, images


def updated_override(previous, image):
    lines = f'background = "{image}"\nuse-background-color = false\n'
    sections = list(SECTION.finditer(previous))
    for index in reversed(range(len(sections))):
        section = sections[index]
        if section[1] not in SCREENS:
            continue
        end = sections[index + 1].start() if index + 1 < len(sections) else len(previous)
        body = previous[section.end():end]
        body = re.sub(r'(?m)^[ \t]*(?:background|use-background-color)[ \t]*=[^\n]*\n?', '', body)
        separator = '' if section[0].endswith('\n') else '\n'
        previous = previous[:section.end()] + separator + lines + body + previous[end:]
    present = {section[1] for section in sections}
    for screen in SCREENS:
        if screen not in present:
            previous = previous.rstrip('\n') + ('\n\n' if previous else '') + f'[{screen}]\n' + lines
    return previous


def secure_directory(path):
    resolved = path.resolve(strict=True)
    for directory in (resolved, *resolved.parents):
        info = directory.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f'SDDM directory has unsafe ownership or permissions: {directory}')
    return resolved


def atomic_write(path, data, mode=0o644):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.poedeck-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def install_wallpaper(expected_preset, content):
    if len(content) > MAX_IMAGE_BYTES or not content.startswith(PNG_SIGNATURE):
        raise ValueError('Choose a supported wallpaper image.')
    _, preset, override, backgrounds = theme_files()
    if str(preset) != expected_preset:
        raise ValueError('The active SDDM theme changed. Reopen Appearance and choose the image again.')
    backgrounds = secure_directory(backgrounds)
    override = secure_directory(override.parent) / override.name
    descriptor = os.open(override.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        if override.is_symlink():
            raise ValueError('The SDDM theme override is a symbolic link.')
        previous = ''
        mode = 0o644
        if override.exists():
            info = override.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError('The SDDM theme override must be a root-owned regular file.')
            previous = override.read_text(encoding='utf-8')
            mode = stat.S_IMODE(info.st_mode)
        image = backgrounds / ('poedeck-login-' + hashlib.sha256(content).hexdigest() + '.png')
        atomic_write(image, content)
        atomic_write(override, updated_override(previous, image.name).encode(), mode)
        return image
    finally:
        os.close(descriptor)


def install_profile_picture(content, uid):
    if len(content) > MAX_IMAGE_BYTES or not content.startswith(PNG_SIGNATURE):
        raise ValueError('Choose a supported profile picture.')
    path = profile_picture_path(uid)
    destination = secure_directory(path.parent) / path.name
    atomic_write(destination, content)
    return destination


def save_wallpaper(preset, content):
    return save_sddm_image(str(preset), content, 'SDDM wallpaper')


def save_profile_picture(content):
    return save_sddm_image('--profile-picture', content, 'SDDM profile picture')


def save_sddm_image(target, content, description):
    if not Path('/usr/bin/pkexec').is_file():
        raise RuntimeError(f'Administrator authentication is unavailable. Install pkexec to save the {description}.')
    source = Path(__file__).read_text(encoding='utf-8')
    try:
        result = subprocess.run(['/usr/bin/pkexec', '--disable-internal-agent',
                                 '/usr/bin/python3', '-I', '-c', source, target],
                                input=content, capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Administrator authentication timed out. Click Save to try again.') from exc
    if result.returncode in (126, 127):
        raise RuntimeError('Administrator authentication was cancelled or unavailable.')
    if result.returncode:
        detail = result.stderr.decode(errors='replace').strip()
        raise RuntimeError(detail[-800:] or f'Could not save the {description}.')
    return Path(os.fsdecode(result.stdout).strip())


if __name__ == '__main__':
    try:
        if os.geteuid() != 0 or len(sys.argv) != 2:
            raise ValueError('Administrator authentication is required.')
        content = sys.stdin.buffer.read(MAX_IMAGE_BYTES + 1)
        if sys.argv[1] == '--profile-picture':
            uid = int(os.environ['PKEXEC_UID'])
            if uid <= 0:
                raise ValueError('A desktop user is required to save the profile picture.')
            print(install_profile_picture(content, uid))
        else:
            print(install_wallpaper(sys.argv[1], content))
    except (OSError, ValueError, KeyError, configparser.Error) as exc:
        sys.exit(str(exc))
