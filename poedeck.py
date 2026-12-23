#!/usr/bin/python3
"""PoeDeck installer and management CLI; Python standard library only."""
import argparse
import datetime
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent
DEFAULT_ROOT = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'poedeck'
BEGIN, END = '-- BEGIN POEDECK', '-- END POEDECK'
THEME_BEGIN, THEME_END = '# BEGIN POEDECK', '# END POEDECK'
SESSION_SERVICE = 'poedeck-session.service'
SERVICE_HEADER = '# Managed by PoeDeck\n'
PACKAGES = (SOURCE / 'pacman-packages.txt').read_text().splitlines()
CORE_COMMANDS = ('bash', '/usr/bin/python3', 'flock', 'setsid', 'realpath', 'dirname', 'mkdir', 'sleep', 'timeout')
OPTIONAL_COMMANDS = {
    'ip': 'network details', 'jq': 'network details', 'free': 'memory figures',
    'gio': 'launching desktop applications', 'checkupdates': 'Arch update counts',
    'kitty': 'terminal actions', 'btop': 'interactive system monitor',
    'nvtop': 'interactive GPU monitor', 'rofi': 'optional desktop prompts',
    'notify-send': 'command-line notifications', 'matugen': 'optional ML4W or manual palette generation',
    'playerctl': 'media player controls', 'parec': 'audio visualiser',
    'timeshift': 'system snapshots', 'findmnt': 'mounted share inventory',
    'pkexec': 'authenticated actions such as mounting shares', 'docker': 'container inventory',
}



def run(argv, **kw):
    return subprocess.run([str(x) for x in argv], check=True, **kw)


def native_control(root, command):
    script = root / 'scripts/dashboard_native.py'
    if not script.is_file():
        return False
    return subprocess.run([sys.executable, str(script), '--root', str(root), '--control', command],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15).returncode == 0


def refresh(root):
    subprocess.Popen([str(root / 'scripts/start.sh')], start_new_session=True)


def ensure_kora_icons():
    data_home = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    icon_dir = data_home / 'icons'
    system_dirs = (os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share').split(':')
    search_paths = [icon_dir, Path.home() / '.icons', *(Path(path) / 'icons' for path in system_dirs if path)]
    if any((path / 'kora/index.theme').is_file() for path in search_paths):
        return

    target = icon_dir / 'kora'
    try:
        icon_dir.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            raise OSError(f'{target} exists without a valid icon theme')
        with tempfile.TemporaryDirectory(prefix='.poedeck-kora-', dir=icon_dir) as staging:
            source = Path(staging) / 'source'
            git_options = {'env': {**os.environ, 'GIT_TERMINAL_PROMPT': '0'},
                           'capture_output': True, 'text': True}
            run(['git', 'clone', '--quiet', '--depth', '1', '--branch', 'v2.0.6',
                 'https://github.com/bikass/kora.git', source], timeout=45, **git_options)
            revision = run(['git', '-C', source, 'rev-parse', 'HEAD'], timeout=5, **git_options).stdout.strip()
            if revision != '58ed0dd8bfda26fbff0b424c46c9bd2c43fa1527':
                raise ValueError('The Kora release did not match the expected commit')
            theme = source / 'kora'
            if not (theme / 'index.theme').is_file():
                raise ValueError('The Kora release did not contain an icon theme')
            try:
                theme.rename(target)
            except OSError:
                if not (target / 'index.theme').is_file():
                    raise
        print('Kora icons are available for PoeDeck.')
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'WARNING: Could not install Kora icons. PoeDeck can use the desktop icon theme. {exc}',
              file=sys.stderr)


def restore_ml4w_palette(root, *, activate=True, default_two_color=False):
    script = root / 'scripts/ml4w-palette.py'
    if not script.is_file():
        return
    config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    command = [sys.executable, script, '--root', root, '--config', config]
    if default_two_color:
        command.append('--default-two-color')
    if activate and os.environ.get('HYPRLAND_INSTANCE_SIGNATURE') and os.environ.get('WAYLAND_DISPLAY'):
        command.append('--activate')
    log_path = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'poedeck/palette.log'
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # A blocked network mount can hold both the helper and its output descriptors open.
        with log_path.open('w') as log:
            process = subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT)
        try:
            if process.wait(timeout=15):
                print(f'WARNING: ML4W palette refresh failed. Details: {log_path}', file=sys.stderr)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            print(f'WARNING: Skipped ML4W palette refresh after 15 seconds. Details: {log_path}', file=sys.stderr)
    except OSError as exc:
        print(f'WARNING: Could not check the ML4W palette integration: {exc}', file=sys.stderr)


def configure_ml4w_palette(root, action):
    script = root / 'scripts/ml4w-palette.py'
    config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    command = [sys.executable, script, '--root', root, '--config', config]
    if action == 'repair':
        command.extend(('--repair', '--activate'))
    else:
        command.extend(('--mode', action))
    run(command)
    manifest_path = root / 'install.json'
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        if not manifest.get('ml4w_palette_integration'):
            manifest['ml4w_palette_integration'] = True
            atomic(manifest_path, json.dumps(manifest, indent=2) + '\n')


def atomic(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(text)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def session_service_paths():
    directory = session_autostart_path().parent.parent / 'systemd/user'
    return directory / SESSION_SERVICE, directory / 'graphical-session.target.wants' / SESSION_SERVICE


def session_autostart_path():
    config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    return config / 'autostart/poedeck.desktop'


def is_managed_startup_file(path):
    return not path.is_symlink() and path.is_file() and path.read_text().startswith(SERVICE_HEADER)


def configure_session_autostart(root, *, quickshell=False, xdg=False, start=False, remove=False):
    unit, link = session_service_paths()
    owned_unit = is_managed_startup_file(unit)
    owned_link = link.is_symlink() and link.resolve() == unit.resolve()
    if not remove and ((unit.exists() or unit.is_symlink()) and not owned_unit
                       or (link.exists() or link.is_symlink()) and not owned_link):
        print(f'WARNING: Leaving unmanaged startup registration at {unit}', file=sys.stderr)
        return
    changed = False
    entry = session_autostart_path()
    if xdg and not remove:
        if is_managed_startup_file(entry) or not (entry.exists() or entry.is_symlink()):
            executable = str(root / 'scripts/start.sh').replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')
            content = (SERVICE_HEADER + '[Desktop Entry]\nType=Application\nName=PoeDeck\n'
                       + f'Exec="{executable}" --session\nTerminal=false\n')
            if not entry.is_file() or entry.read_text() != content:
                atomic(entry, content, 0o644)
    elif is_managed_startup_file(entry):
        entry.unlink()
        changed = True

    legacy = unit.with_name('poedeck.service')
    legacy_link = unit.parent / 'hyprland-session.target.wants' / legacy.name
    if is_managed_startup_file(legacy):
        if legacy_link.is_symlink() and legacy_link.resolve() == legacy.resolve():
            legacy_link.unlink()
        legacy.unlink()
        changed = True

    if remove and owned_unit:
        try:
            run(['systemctl', '--user', 'stop', SESSION_SERVICE], capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
        if owned_link:
            link.unlink()
        unit.unlink()
        changed = True
    elif not remove:
        command = ' '.join(json.dumps(str(value), ensure_ascii=False).replace('%', '%%')
                           for value in (sys.executable, root / 'scripts/session-start.py'))
        if quickshell:
            command += ' quickshell'
        contents = (SERVICE_HEADER + '[Unit]\nDescription=PoeDeck Wayland dashboard launcher\n'
                    'PartOf=graphical-session.target\nAfter=graphical-session-pre.target\n'
                    '[Service]\nType=simple\n'
                    f'ExecStart=:{command}\nRestart=on-failure\nRestartSec=5\n'
                    '[Install]\nWantedBy=graphical-session.target\n')
        if not owned_unit or unit.read_text() != contents:
            atomic(unit, contents, 0o644)
            changed = True
        if not owned_link:
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(Path('..') / unit.name)
            changed = True
    old_link = unit.parent / 'default.target.wants' / unit.name
    if (remove or owned_unit) and old_link.is_symlink() and old_link.resolve() == unit.resolve():
        old_link.unlink()
        changed = True
    try:
        if changed:
            run(['systemctl', '--user', 'daemon-reload'], capture_output=True, timeout=5)
        if start and not remove:
            run(['systemctl', '--user', 'start', '--no-block', SESSION_SERVICE], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        if not remove:
            print('WARNING: PoeDeck startup is registered for the next user session.', file=sys.stderr)


def settings(root, code_root=None):
    script = (code_root or root) / 'scripts/config.py'
    spec = importlib.util.spec_from_file_location('poedeck_config', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.load(root)


def monitor_info(monitor):
    try:
        result = run(['hyprctl', 'monitors', '-j'], capture_output=True, text=True, timeout=3)
        monitors = json.loads(result.stdout)
        for index, item in enumerate(monitors):
            item['_index'] = index
        if isinstance(monitor, int):
            # Match GTK's monitor index, not Hyprland's potentially sparse output ID.
            return monitors[monitor]
        return next(m for m in monitors if m['name'] == monitor)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, StopIteration):
        return None


def render(root, *, installed_root=None):
    settings(root)  # Validate before replacing the compositor integration.
    lua = (root / 'templates/hyprland.lua').read_text()
    lua = lua.replace('@@DISABLED@@', json.dumps(str((installed_root or root) / 'disabled')))
    atomic(root / 'hyprland.lua', lua)
    print(f'Rendered GTK integration in {root}')


def apt_has_package(package):
    try:
        policy = subprocess.check_output(['apt-cache', 'policy', package], text=True,
                                         timeout=5, env={**os.environ, 'LC_ALL': 'C'})
    except (OSError, subprocess.SubprocessError):
        return False
    candidate = re.search(r'^\s*Candidate:\s*(\S+)', policy, re.MULTILINE)
    return bool(candidate and candidate[1] != '(none)')


def dependencies(dry_run=False, *, integrate=True, native_bar=False, hyprland=True):
    if apt_platform():
        packages = (SOURCE / 'apt-packages.txt').read_text().splitlines()
        if not shutil.which('x-terminal-emulator') and not shutil.which('kitty'):
            packages.append('xterm')
        if native_bar and hyprland:
            packages += ['swaybg', 'grim', 'slurp', 'wl-clipboard', 'libnotify-bin',
                         'pavucontrol', 'power-profiles-daemon', 'blueman', 'swaylock', 'upower']
            if shutil.which('nmcli'):
                packages.append('network-manager-gnome')
            for choices in (('awww', 'swww'), ('matugen',), ('sway-notification-center',), ('fastfetch',), ('hypridle',)):
                if package := next((name for name in choices if apt_has_package(name)), None):
                    packages.append(package)
            packages.append('quickshell' if apt_has_package('quickshell') else 'waybar')
        print('APT dependencies:', ' '.join(packages), flush=True)
        if not dry_run:
            installer = SOURCE / 'installer'
            run(['bash', '-euc', """
                source "$1/distribution.sh"
                source "$1/repositories.sh"
                source "$1/packages.sh"
                shift
                poedeploy_detect_os && poedeploy_package_install "$@"
            """, 'poedeck-dependencies', installer, *packages])
        return
    if not shutil.which('pacman'):
        raise RuntimeError('Automatic dependency installation supports Arch-based systems only.')
    packages = [*PACKAGES, *(['hyprland'] if integrate else []), *(['quickshell'] if native_bar else [])]
    if native_bar:
        packages += ['swaybg', 'grim', 'slurp', 'wl-clipboard', 'libnotify', 'pavucontrol',
                     'power-profiles-daemon', 'blueman', 'hyprlock', 'rofi', 'awww', 'matugen', 'swaync', 'upower', 'fastfetch', 'hypridle']
        if shutil.which('nmcli'):
            packages.append('network-manager-applet')
    missing = [p for p in packages if subprocess.run(['pacman', '-Q', p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode]
    if missing:
        argv = ['sudo', 'pacman', '-S', '--needed', *missing]
        print('Dependencies:', shlex.join(argv), flush=True)
        if not dry_run:
            run(argv)


def apt_platform():
    try:
        info = platform.freedesktop_os_release()
        family = {info.get('ID', ''), *info.get('ID_LIKE', '').split()}
        return bool(family & {'debian', 'ubuntu'} and shutil.which('apt-get'))
    except OSError:
        return False


def doctor(root):
    failures, limitations = [], []
    print('Core startup checks (GTK 3)')
    try:
        run([sys.executable, root / 'scripts/dashboard_native.py', '--check'],
            capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        stderr = getattr(exc, 'stderr', None)
        detail = stderr.strip().splitlines()[-1] if isinstance(stderr, str) and stderr.strip() else ''
        failures.append('Check GTK 3, PyGObject, Cairo and the bundled dashboard font'
                        + (f': {detail}' if detail else ''))
    for command in CORE_COMMANDS:
        found = shutil.which(command)
        print(f'{"OK" if found else "MISSING"}: {command}')
        if not found:
            failures.append(f'{command} is missing')
    manifest = {}
    path = root / 'install.json'
    if path.is_file():
        try:
            manifest = json.loads(path.read_text())
            if not isinstance(manifest, dict):
                raise ValueError('Install manifest must be a JSON object')
        except (OSError, ValueError):
            manifest = {}
            failures.append('Install manifest could not be read')
    try:
        probe = run([sys.executable, root / 'scripts/dashboard_native.py', '--check-session'],
                    capture_output=True, text=True, timeout=5)
        capabilities = json.loads(probe.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        capabilities = {}
    display = capabilities.get('basic_window')
    layer_shell = capabilities.get('layer_shell')
    print('Basic GTK window: ' + ('display available' if display else 'no usable display in this session'))
    if layer_shell:
        print('Standalone dock / Apps rail: layer-shell available')
    else:
        reason = ('GTK Layer Shell typelib missing' if capabilities.get('layer_shell_installed') is False
                  else 'layer-shell unavailable in this session')
        print(f'Standalone dock / Apps rail: {reason}')
    integrated = bool(manifest.get('hyprland_config'))
    workspace = 'not configured'
    if integrated:
        if not shutil.which('hyprctl'):
            workspace = 'hyprctl missing'
        elif not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
            workspace = 'no Hyprland session'
        else:
            try:
                version = run(['hyprctl', 'version', '-j'], capture_output=True, text=True, timeout=3)
                data = json.loads(version.stdout)
                match = re.search(r'(\d+)\.(\d+)', data.get('version', '') or data.get('tag', ''))
                if Path(manifest['hyprland_config']).suffix == '.conf':
                    workspace = 'classic Hyprland startup configured'
                elif not match or tuple(map(int, match.groups())) < (0, 55):
                    workspace = 'requires Hyprland 0.55+ with Lua'
                else:
                    workspace = 'configured, Hyprland session reachable'
            except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
                workspace = 'session query failed'
    print(f'Hyprland workspace integration: {workspace}')
    if (root / 'settings.json').exists():
        try:
            cfg = settings(root)
        except (OSError, ValueError, TypeError, KeyError):
            failures.append('Dashboard display settings are invalid')
        else:
            if integrated and os.environ.get('HYPRLAND_INSTANCE_SIGNATURE') and not monitor_info(cfg['monitor']):
                limitations.append('Configured monitor is not connected or could not be checked')
    for command, feature in OPTIONAL_COMMANDS.items():
        if command == 'checkupdates' and apt_platform():
            continue
        if not shutil.which(command):
            limitations.append(f'{command} not installed ({feature})')
    config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    if manifest.get('quicklauncher') != 'ml4w':
        if not any(shutil.which(command) for command in ('swaybg', 'awww', 'swww')):
            limitations.append('Install swaybg to apply wallpapers from PoeDeck')
        if not all(shutil.which(command) for command in ('grim', 'slurp')):
            limitations.append('Install grim and slurp for region screenshots')
    elif not (config / 'ml4w/scripts/ml4w-wallpaper').is_file():
        limitations.append('ML4W wallpaper integration not configured')
    if failures:
        print('Core startup failures:')
        for failure in failures:
            print('  - ' + failure)
    else:
        print('Core startup checks passed.')
    if limitations:
        print('Optional limitations:')
        for limitation in limitations:
            print('  - ' + limitation)
    return int(bool(failures))


def hook_text(root, config=None, *, native=False):
    startup = shlex.join([str(root / 'scripts/start.sh'), '--session'])
    if native and config is not None and config.suffix == '.conf':
        content = 'exec-once = ' + startup
    else:
        content = 'dofile(' + json.dumps(str(root / 'hyprland.lua'), ensure_ascii=False) + ')'
        if native:
            content += ('\nhl.on("hyprland.start", function() hl.exec_cmd('
                        + json.dumps(startup, ensure_ascii=False) + ') end)')
    markers = (THEME_BEGIN, THEME_END) if config is not None and config.suffix == '.conf' else (BEGIN, END)
    return markers[0] + '\n' + content + '\n' + markers[1]


def without_hook(text):
    for begin, end in ((BEGIN, END), (THEME_BEGIN, THEME_END)):
        text = re.sub(r'(?ms)^' + begin + r'\n.*?^' + end + r'\n?', '', text)
    return text


def chosen_name(args, root):
    value = args.name
    if value is None:
        try:
            saved = json.loads((root / 'settings.json').read_text())
            value = saved.get('name') if isinstance(saved, dict) else None
        except (OSError, ValueError):
            pass
        value = value.strip() if isinstance(value, str) and value.strip() else 'PoeDeck'
    else:
        value = value.strip()
    if not 1 <= len(value) <= 32 or any(ord(char) < 32 for char in value):
        raise ValueError('Dashboard name must contain 1–32 printable characters.')
    return value


def retire_legacy_dashboard(config_home, backup, root=None):
    source = SOURCE / 'migration.py'
    spec = importlib.util.spec_from_file_location('retire_dashboard', source)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration.retire(config_home, backup, root or config_home / 'poedeck')


def retire_legacy_surface(root):
    source = SOURCE / 'migration.py'
    spec = importlib.util.spec_from_file_location('retire_surface', source)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    migration.stop_legacy_surface(root)


def show_install_banner():
    if not sys.stdout.isatty():
        return
    version = os.environ.get('POEDECK_INSTALL_TAG') or (SOURCE / 'VERSION').read_text().strip()
    color = 'NO_COLOR' not in os.environ and os.environ.get('TERM') != 'dumb'
    white = '\033[97m' if color else ''
    purple = '\033[38;5;141m' if color else ''
    reset = '\033[0m' if color else ''
    art = (
        (' ╭─────────╮ ', '████  ▄██▄  █████', '████   █████  ▄████  █   █', 183),
        ('╭┤ ● ● ●   │ ', '█   █ █  █  █    ', '█   █  █      █      █  █ ', 183),
        ('││ ▄▄▄  ▂▄ │ ', '████  █  █  ████ ', '█   █  ████   █      ███  ', 177),
        ('││ ███  ██ │ ', '█     █  █  █    ', '█   █  █      █      █  █ ', 141),
        ('╰┤ ▀▀▀  ▀▀ │ ', '█     ▀██▀  █████', '████   █████  ▀████  █   █', 135),
        (' ╰─────────╯ ', '                 ', '                         ', 135),
    )
    print()
    if shutil.get_terminal_size().columns >= 58 and sys.stdout.encoding:
        try:
            '╭█'.encode(sys.stdout.encoding)
        except UnicodeEncodeError:
            print(f'  {white}Poe{purple}Deck{reset}')
        else:
            for icon, poe, deck, shade in art:
                tint = f'\033[38;5;{shade}m' if color else ''
                print(f'  {tint}{icon}{white}{poe}  {tint}{deck}{reset}'.rstrip())
    else:
        print(f'  {white}Poe{purple}Deck{reset}')
    print(f'  {purple}Desktop dashboard installer{reset}  {version}\n', flush=True)


def show_install_progress(completed, label):
    total = 5
    percent = 100 * completed // total
    if not sys.stdout.isatty():
        print(f'[{percent:3d}%] {label}', flush=True)
        return

    width = max(10, min(30, shutil.get_terminal_size().columns - 13))
    filled = width * completed // total
    color = 'NO_COLOR' not in os.environ and os.environ.get('TERM') != 'dumb'
    purple = '\033[38;5;141m' if color else ''
    reset = '\033[0m' if color else ''
    bar = f"{purple}{'#' * filled}{reset}{'-' * (width - filled)}"
    print(f'\n  [{bar}] {percent:3d}%\n  {label}', flush=True)


def install(args, root):
    staged = getattr(args, 'update_stage', None) is not None
    if staged and not (args.skip_deps and args.no_integrate and args.no_start):
        raise RuntimeError('A staged update must not change packages or desktop integration.')
    if staged and (not (root / 'dashboard-id').is_file() or (root / 'state').is_symlink() or
                   (root / 'dashboard-id').read_text().strip() != 'poedeck' or
                   args.update_target is None or args.update_target.resolve() == root):
        raise RuntimeError('A staged update requires a separate copy of a PoeDeck installation with local state.')
    assets = SOURCE / 'assets'
    if not assets.is_dir() or not (SOURCE / 'migration.py').is_file():
        raise RuntimeError('Run install from a cloned PoeDeck repository.')
    config_home = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    hypr = Path(args.hyprland_config).expanduser().resolve() if args.hyprland_config else config_home / 'hypr/hyprland.lua'
    launcher = runpy.run_path(os.fspath(assets / 'scripts/quicklauncher.py'))
    launcher_mode = getattr(args, 'launcher', None) or launcher['mode'](root)
    native_bar = launcher_mode != 'ml4w'
    ml4w_integration = launcher_mode == 'ml4w' or (launcher_mode == 'auto' and (
        (config_home / 'ml4w/scripts/ml4w-wallpaper').is_file() or
        (config_home / 'quickshell/StatusbarApp/StatusbarWindow.qml').is_file() or
        (config_home / 'ml4w-statusbar/config.json').is_file()))
    native_session = not ml4w_integration
    if not staged and native_session and not hypr.is_file() and not args.hyprland_config:
        classic = config_home / 'hypr/hyprland.conf'
        if classic.is_file():
            hypr = classic
        else:
            args.no_integrate = True
    hyprland_session = bool(args.hyprland_config or launcher['is_hyprland']() or
                            (not os.environ.get('XDG_CURRENT_DESKTOP') and hypr.is_file()))
    if not staged and apt_platform() and not hyprland_session:
        args.no_integrate = True
    binpath = Path.home() / '.local/bin/poedeck'
    launcher = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'applications/poedeck-settings.desktop'
    matugen = config_home / 'matugen/config.toml'
    matugen_text = matugen.read_text() if ml4w_integration and not args.no_integrate and matugen.exists() else ''
    name = chosen_name(args, root)
    if ml4w_integration and not args.no_integrate:
        import tomllib
        parsed = tomllib.loads(matugen_text)
        if 'poedeck' in parsed.get('templates', {}) and THEME_BEGIN not in matugen_text:
            raise RuntimeError('Matugen already has an unmanaged templates.poedeck entry.')
    if not args.no_integrate:
        supported_configs = ('.lua', '.conf') if native_session else ('.lua',)
        if not hypr.is_file() or hypr.suffix not in supported_configs:
            raise RuntimeError('An existing Hyprland Lua configuration is required. Start Hyprland once or use --hyprland-config PATH / --no-integrate.')
    if args.dry_run:
        if not args.skip_deps:
            dependencies(True, integrate=not args.no_integrate, native_bar=native_bar,
                         hyprland=hyprland_session)
        print(f'Would back up and install into {root}; preserve settings, palette and state.')
        print(f'Would install CLI: {binpath}')
        print(f'Quicklauncher mode: {launcher_mode}')
        if getattr(args, 'theme', None):
            print(f'Initial palette: {args.theme}')
        print('No integration requested.' if args.no_integrate else f'Would append a managed block to {hypr}')
        if not args.no_integrate or getattr(args, 'autostart', False):
            print(f'Would register login startup at {session_service_paths()[0]}.')
        return
    show_install_progress(0, 'Preparing dependencies' if not args.skip_deps else 'Using installed dependencies')
    if not args.skip_deps:
        dependencies(integrate=not args.no_integrate, native_bar=native_bar,
                     hyprland=hyprland_session)
    show_install_progress(1, 'Backing up existing settings')
    # Versioned snapshots are never overwritten; uninstall does not delete user data.
    backup = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'poedeck/backups' / datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup.mkdir(parents=True, mode=0o700)
    if root.exists():
        if not staged:
            native_control(root, 'quit')
            retire_legacy_surface(root)
        shutil.copytree(root, backup / 'config', symlinks=staged,
                        ignore=shutil.ignore_patterns('native.sock', '__pycache__', '*.pyc'))
    if not staged and binpath.exists():
        shutil.copy2(binpath, backup / 'poedeck-command')
    if not staged and launcher.exists():
        shutil.copy2(launcher, backup / launcher.name)
    if not args.no_integrate:
        shutil.copy2(hypr, backup / hypr.name)
    if not args.no_integrate and ml4w_integration:
        if matugen.exists():
            shutil.copy2(matugen, backup / 'matugen.toml')
        matugen_text = matugen.read_text() if matugen.exists() else ''
        parsed = tomllib.loads(matugen_text)
    preserved = {}
    existing_install = any((root / marker).is_file() for marker in ('dashboard-id', 'install.json'))
    legacy_backup = backup / 'retired-legacy-eww'
    for preserved_name in ('settings.json', 'colors.scss', 'disabled', 'layout.json', 'dashboard.json', 'bar-preferences.json'):
        path = root / preserved_name
        if path.is_file():
            preserved[preserved_name] = path.read_bytes()
        elif (legacy_backup / preserved_name).is_file():
            preserved[preserved_name] = (legacy_backup / preserved_name).read_bytes()
    show_install_progress(2, 'Installing dashboard files')
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    for state_source in (legacy_backup / 'state', backup / 'config/state'):
        if state_source.is_dir():
            shutil.copytree(state_source, root / 'state', dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('native.sock', 'surface-backend', 'eww-host', 'share-count.json', 'wave-size.json', '__pycache__'))
    for directory in ('scripts', 'templates', 'fonts'):
        shutil.copytree(assets / directory, root / directory, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    if not staged:
        fonts = runpy.run_path(os.fspath(root / 'scripts/dashboard_fonts.py'))
        try:
            fonts['expose_bundled_font'](root, fonts['DEFAULT_FONT'])
        except (OSError, subprocess.SubprocessError) as exc:
            print(f'WARNING: Fira Sans could not be installed for other apps: {exc}', file=sys.stderr)
    shutil.copy2(SOURCE / 'bootstrap.sh', root / 'scripts/release.sh')
    shutil.copy2(SOURCE / 'shared/workspace-state.py', root / 'scripts/workspace.py')
    (root / 'scripts/workspace.py').chmod(0o755)
    shutil.copy2(SOURCE / 'shared/desktop-actions.py', root / 'scripts/desktop.py')
    (root / 'scripts/desktop.py').chmod(0o755)
    for calendar_script in ('thunderbird-calendar.py', 'calendar-sources.py'):
        shutil.copy2(SOURCE / 'shared' / calendar_script, root / 'scripts' / calendar_script)
        (root / 'scripts' / calendar_script).chmod(0o755)
    shutil.copytree(SOURCE / 'shared/calendar-vendor', root / 'scripts/calendar-vendor', dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    atomic(root / 'dashboard-id', 'poedeck\n', 0o600)
    atomic(root / 'update-ref', 'stable\n', 0o600)
    (root / 'update-checkout').unlink(missing_ok=True)
    for filename in ('colors.scss', 'dashboard-logo.png', 'dashboard-logo-light.png',
                     'workspace-logo-dark.png', 'workspace-logo-light.png',
                     'settings.example.json', 'first-install-layout.json'):
        shutil.copy2(assets / filename, root / filename)
    if 'colors.scss' in preserved:
        (root / 'colors.scss').write_bytes(preserved['colors.scss'])
    if 'settings.json' in preserved:
        try:
            old_settings = json.loads(preserved['settings.json'])
        except ValueError:
            old_settings = {}
    else:
        old_settings = {}
    if not isinstance(old_settings, dict): old_settings = {}
    new_settings = json.loads((assets / 'settings.example.json').read_text())
    new_settings['name'] = name
    if 'monitor' in old_settings:
        new_settings['monitor'] = old_settings['monitor']
    # Only the calendar preference survives from the retired layout settings.
    try:
        old_layout = json.loads(preserved.get('layout.json', b'{}'))
    except (ValueError, TypeError):
        old_layout = {}
    calendar = old_settings.get('calendar', old_layout.get('calendar', 'thunderbird') if isinstance(old_layout, dict) else 'thunderbird')
    if isinstance(calendar, str) and 1 <= len(calendar) <= 200 and not any(ord(c) < 32 for c in calendar):
        new_settings['calendar'] = calendar
    atomic(root / 'settings.json', json.dumps(new_settings, indent=2) + '\n')
    if 'bar-preferences.json' in preserved:
        atomic(root / 'bar-preferences.json', preserved['bar-preferences.json'].decode(), 0o600)
    if getattr(args, 'theme', None):
        preferences = root / 'bar-preferences.json'
        saved = json.loads(preferences.read_text()) if preferences.is_file() else {}
        saved.setdefault('theme', {}).update(dark=args.theme, light=args.theme)
        atomic(preferences, json.dumps(saved, indent=2) + '\n', 0o600)
    if 'disabled' in preserved:
        (root / 'disabled').write_bytes(preserved['disabled'])
    if 'dashboard.json' in preserved:
        atomic(root / 'dashboard.json', preserved['dashboard.json'].decode(), 0o600)
    elif not existing_install and not preserved:
        sys.path.insert(0, os.fspath(root / 'scripts'))
        try:
            model = runpy.run_path(os.fspath(root / 'scripts/dashboard_model.py'))
            data = model['first_install_settings'](root)
            model['atomic_json'](root / 'dashboard.json', data)
        finally:
            sys.path.pop(0)
    shutil.copy2(SOURCE / 'poedeck.py', root / 'poedeck.py')
    for manifest_name in ('pacman-packages.txt', 'apt-packages.txt'):
        shutil.copy2(SOURCE / manifest_name, root / manifest_name)
    show_install_progress(3, 'Configuring launchers and desktop integration')
    render(root, installed_root=getattr(args, 'update_target', None) if staged else None)
    if ml4w_integration and not args.no_integrate:
        run([sys.executable, root / 'scripts/dashboard-control.py', '--root', root, 'quickshell'])
    cli = '#!/usr/bin/env bash\nexec /usr/bin/python3 ' + shlex.quote(str(root / 'poedeck.py')) + ' --root ' + shlex.quote(str(root)) + ' "$@"\n'
    if not staged:
        atomic(binpath, cli, 0o755)
    manifest_path = root / 'install.json'
    previous_manifest = backup / 'config/install.json'
    manifest = json.loads(previous_manifest.read_text()) if previous_manifest.is_file() else {}
    launcher_command = ' '.join(json.dumps(str(value), ensure_ascii=False).replace('%', '%%')
                                for value in (sys.executable, root / 'scripts/display-settings.py'))
    if not staged:
        atomic(launcher, '[Desktop Entry]\nType=Application\nName=PoeDeck Settings\n'
           'Comment=Change dashboard size and appearance\nExec=' + launcher_command +
           '\nIcon=preferences-desktop-display\nTerminal=false\nCategories=Settings;DesktopSettings;\n')
    # The in-app updater skips rewriting compositor integration. Maintain the
    # palette hook if this installation already opted into integration.
    palette_enabled = ml4w_integration and (not args.no_integrate or
                                            manifest.get('ml4w_palette_integration', False) or
                                            bool(manifest.get('hyprland_config')))
    manifest.update({'bin': str(binpath), 'backup': str(backup), 'settings_launcher': str(launcher),
                     'package_backend': 'apt' if apt_platform() else 'pacman',
                     'ml4w_palette_integration': palette_enabled, 'ml4w_integration': ml4w_integration,
                     'quicklauncher': launcher_mode})
    metadata = runpy.run_path(os.fspath(root / 'scripts/dashboard_install.py'))
    manifest['installation'] = metadata['provenance'](SOURCE)
    if not args.no_integrate:
        previous = hypr.read_text()
        atomic(hypr, without_hook(previous).rstrip() + '\n\n' + hook_text(root, hypr, native=native_session) + '\n', hypr.stat().st_mode & 0o777)
        manifest['hyprland_config'] = str(hypr)
    if ml4w_integration and not args.no_integrate:
        if 'config' not in parsed:
            matugen_text = '[config]\n' + matugen_text
        clean_theme = re.sub(r'(?ms)^# BEGIN POEDECK\n.*?^# END POEDECK\n?', '', matugen_text)
        block = THEME_BEGIN + '\n[templates.poedeck]\ninput_path = ' + json.dumps(str(root / 'templates/matugen.scss'))
        block += '\noutput_path = ' + json.dumps(str(root / 'colors.scss'))
        block += '\n' + THEME_END + '\n'
        atomic(matugen, clean_theme.rstrip() + '\n\n' + block)
        manifest['matugen_config'] = str(matugen)
    manifest['session_autostart'] = bool(manifest.get('hyprland_config') or
                                         manifest.get('session_autostart') or getattr(args, 'autostart', False) or
                                         native_session)
    atomic(manifest_path, json.dumps(manifest, indent=2) + '\n')
    if not staged and manifest['session_autostart']:
        configure_session_autostart(root, quickshell=ml4w_integration and bool(manifest.get('hyprland_config')),
                                    xdg=native_session and not manifest.get('hyprland_config'),
                                    start=not args.no_start)
    show_install_progress(4, 'Checking icons and finishing setup')
    if not staged:
        ensure_kora_icons()
        if palette_enabled:
            restore_ml4w_palette(root, activate=not args.no_start or args.no_integrate,
                                 default_two_color=not args.no_integrate)
        atomic(config_home / 'poedeploy/dashboard', 'poedeck\n', 0o600)
    if not args.no_start:
        try:
            run([sys.executable, root / 'scripts/power-control.py', 'install'])
        except (OSError, subprocess.SubprocessError) as exc:
            print(f'WARNING: Dashboard installed. Power-profile integration needs attention: {exc}', file=sys.stderr)

    if (not args.no_start and
            os.environ.get('HYPRLAND_INSTANCE_SIGNATURE') and os.environ.get('WAYLAND_DISPLAY')):
        try:
            refresh(root)
        except OSError as exc:
            print(f'WARNING: PoeDeck was installed but could not be refreshed automatically: {exc}', file=sys.stderr)
    show_install_progress(5, 'PoeDeck installation complete')
    print(f'Installed. Backup: {backup}\nRun ~/.local/bin/poedeck doctor, then ~/.local/bin/poedeck start.')
    print('Log in again to activate workspace protection, or reload Hyprland after reviewing the appended block.')


def uninstall(root):
    native_control(root, 'quit')
    if (root / 'scripts/power-control.py').is_file():
        run([sys.executable, root / 'scripts/power-control.py', 'uninstall'])
    manifest = json.loads((root / 'install.json').read_text())
    configure_session_autostart(root, remove=True)
    if manifest.get('hyprland_config'):
        hypr = Path(manifest['hyprland_config'])
        if hypr.exists():
            text = hypr.read_text()
            if any(block in text for block in (hook_text(root),
                   hook_text(root, hypr, native=not manifest.get('ml4w_integration', manifest.get('quicklauncher') != 'native')))):
                atomic(hypr, without_hook(text), hypr.stat().st_mode & 0o777)
            elif BEGIN in text or hypr.suffix == '.conf' and THEME_BEGIN in text:
                raise RuntimeError('Managed block was edited; remove it manually before uninstalling.')
    if manifest.get('matugen_config'):
        matugen = Path(manifest['matugen_config'])
        if matugen.exists():
            text = re.sub(r'(?ms)^# BEGIN POEDECK\n.*?^# END POEDECK\n?', '', matugen.read_text())
            atomic(matugen, text)
    if manifest.get('settings_launcher'):
        launcher = Path(manifest['settings_launcher'])
        if launcher.exists() and str(root / 'scripts/display-settings.py') in launcher.read_text():
            launcher.unlink()
    binary = Path(manifest['bin'])
    if binary.exists() and str(root / 'poedeck.py') in binary.read_text():
        binary.unlink()
    print(f'Autostart and CLI removed. Settings remain at {root}; state and backups are retained. Log in again to reset workspace bindings.')


def theme(root, wallpaper):
    wallpaper = Path(wallpaper).expanduser().resolve(strict=True)
    # A separate Matugen config avoids modifying another desktop theme setup.
    cfg = '[config]\n[templates.poedeck]\ninput_path = ' + json.dumps(str(root / 'templates/matugen.scss')) + '\noutput_path = ' + json.dumps(str(root / 'colors.scss')) + '\n'
    with tempfile.TemporaryDirectory(prefix='poedeck-matugen-') as tmp:
        path = Path(tmp) / 'config.toml'
        path.write_text(cfg)
        run(['matugen', '--config', path, 'image', wallpaper])
    native_control(root, 'reload')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    sub = parser.add_subparsers(dest='action', required=True)
    ins = sub.add_parser('install', help='install from this repository')
    ins.add_argument('--skip-deps', action='store_true')
    ins.add_argument('--dry-run', action='store_true')
    ins.add_argument('--no-integrate', action='store_true')
    palettes = SOURCE / 'assets/templates/themes/palettes.json'
    if not palettes.is_file():
        palettes = SOURCE / 'templates/themes/palettes.json'
    theme_choices = ('wallpaper', *json.loads(palettes.read_text())) if palettes.is_file() else ('wallpaper',)
    ins.add_argument('--theme', choices=theme_choices, help='set the initial dark and light palettes')
    ins.add_argument('--launcher', choices=('auto', 'native', 'ml4w'),
                     help='top bar provider (default: keep current choice, or auto on new installs)')
    ins.add_argument('--autostart', action='store_true', help='start at graphical login even with --no-integrate')
    ins.add_argument('--hyprland-config')
    ins.add_argument('--name')
    ins.add_argument('--non-interactive', action='store_true')
    ins.add_argument('--no-start', action='store_true', help=argparse.SUPPRESS)
    ins.add_argument('--update-stage', type=Path, help=argparse.SUPPRESS)
    ins.add_argument('--update-target', type=Path, help=argparse.SUPPRESS)
    for name in ('render', 'reload', 'doctor', 'uninstall', 'start', 'stop', 'enable', 'disable', 'update'):
        sub.add_parser(name)
    sub.add_parser('palette').add_argument('palette_action', choices=('classic', 'faithful', 'repair'))
    sub.add_parser('theme').add_argument('wallpaper')
    sub.add_parser('power', help='manage automatic power profiles').add_argument('power_action', choices=['status', 'enable', 'disable'])
    args = parser.parse_args()
    root = (getattr(args, 'update_stage', None) or args.root).expanduser().resolve()
    if args.action == 'install':
        if os.geteuid() == 0:
            raise RuntimeError('Run as your desktop user, without sudo. Only package installation uses sudo.')
        show_install_banner()
        install(args, root)
    elif args.action == 'doctor':
        return doctor(root)
    elif args.action in ('render', 'reload'):
        render(root)
        if args.action == 'reload':
            ensure_kora_icons()
            manifest_path = root / 'install.json'
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text())
                ml4w_integration = manifest.get('ml4w_integration', manifest.get('quicklauncher') != 'native')
                if manifest.get('session_autostart') or manifest.get('hyprland_config'):
                    configure_session_autostart(root, quickshell=ml4w_integration and bool(manifest.get('hyprland_config')),
                                                xdg=not ml4w_integration and not manifest.get('hyprland_config'),
                                                start=True)
                if ml4w_integration and manifest.get('hyprland_config'):
                    try:
                        run([sys.executable, root / 'scripts/dashboard-control.py', '--root', root, 'quickshell'])
                    except (OSError, subprocess.SubprocessError) as exc:
                        print(f'WARNING: Could not restore the PoeDeck status bar controls: {exc}', file=sys.stderr)
                if ml4w_integration and manifest.get('ml4w_palette_integration', bool(manifest.get('hyprland_config'))):
                    restore_ml4w_palette(root)
            native_control(root, 'reload')
    elif args.action == 'start':
        run([root / 'scripts/start.sh'])
    elif args.action == 'stop':
        native_control(root, 'quit')
    elif args.action in ('enable', 'disable', 'update'):
        run([sys.executable, root / 'scripts/dashboard-control.py', '--root', root, args.action])
    elif args.action == 'uninstall':
        uninstall(root)
    elif args.action == 'power':
        run([sys.executable, root / 'scripts/power-control.py', args.power_action])
    elif args.action == 'palette':
        configure_ml4w_palette(root, args.palette_action)
    elif args.action == 'theme':
        theme(root, args.wallpaper)
    return 0


if __name__ == '__main__':
    if sys.executable != '/usr/bin/python3':
        os.execv('/usr/bin/python3', ['/usr/bin/python3', *sys.argv])
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print('PoeDeck: ' + str(exc), file=sys.stderr)
        sys.exit(1)
