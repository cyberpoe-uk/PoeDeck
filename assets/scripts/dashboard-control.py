#!/usr/bin/env python3
"""Persistent dashboard controls for QuickShell, Waybar and the installer."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid


DASHBOARD_ID = 'poedeck'
DASHBOARD_NAME = 'PoeDeck'


def validate_update_target(root):
    selection = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'poedeploy/dashboard'
    if selection.is_file() and selection.read_text().strip() != DASHBOARD_ID:
        raise RuntimeError('This is an outdated dashboard control. Use the selected dashboard updater or reinstall its bar integration.')
    identity = root / 'dashboard-id'
    if identity.is_file() and identity.read_text().strip() != DASHBOARD_ID:
        raise RuntimeError('The update control points to another dashboard. Reinstall the intended dashboard to repair the bar integration.')


def rail_enabled(root):
    try:
        data = json.loads((root / 'dashboard.json').read_text())
        preferences = data.get('deck_preferences')
        if preferences is None:
            preferences = data['profiles'][data['active_profile']]
        appearance = preferences['appearance']
        return appearance.get('app_rail_standalone') is True and appearance.get('show_recent_apps', True) is True
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return False


def switch(root, action):
    if not (root / 'scripts/start.sh').is_file():
        raise RuntimeError('Dashboard is not installed.')
    with (root / '.toggle.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        marker = root / 'disabled'
        enabled = marker.exists() if action == 'toggle' else action == 'enable'
        if enabled:
            marker.unlink(missing_ok=True)
            with (root / 'toggle.log').open('a') as log:
                subprocess.Popen([str(root / 'scripts/start.sh')], stdout=log, stderr=log,
                                 start_new_session=True)
        else:
            marker.write_text('Dashboard disabled\n')
            native = root / 'scripts/dashboard_native.py'
            if native.is_file():
                result = subprocess.run([sys.executable, str(native), '--root', str(root), '--control', 'visibility'],
                                        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                if result.returncode and rail_enabled(root):
                    with (root / 'toggle.log').open('a') as log:
                        subprocess.Popen([str(root / 'scripts/start.sh')], stdout=log, stderr=log,
                                         start_new_session=True)


def module(root):
    command = shlex.join(['python3', str(root / 'scripts/dashboard-control.py'), '--root', str(root)])
    return {'exec-if': shlex.join(['test', '-f', str(root / 'scripts/start.sh')]), 'exec': command + ' status', 'return-type': 'json', 'interval': 2,
            'on-click': command + ' toggle', 'format': ' {text} ', 'escape': True}


def update_cache():
    return Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'poedeck'


def update_notice(message, failed=False):
    if shutil.which('notify-send'):
        try:
            subprocess.run(['notify-send', '-a', DASHBOARD_NAME, '-u', 'normal',
                            DASHBOARD_NAME + (' update failed' if failed else ' update'), message],
                           check=False, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass


def session_service_cgroup():
    try:
        return any('poedeck-session.service' in line.split('/')
                   for line in Path('/proc/self/cgroup').read_text().splitlines())
    except OSError:
        return False


def update(root):
    validate_update_target(root)
    command = [sys.executable, str(root / 'scripts/dashboard-control.py'),
               '--root', str(root), 'update-run']
    options = dict(start_new_session=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=Path.home())
    if session_service_cgroup():
        # setsid alone does not escape the user service's cgroup when GTK stops.
        launcher = shutil.which('systemd-run')
        if not launcher:
            raise RuntimeError('Run poedeck update from a terminal; the dashboard service cannot launch a separate updater.')
        cache = update_cache()
        cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        log_path = cache / 'update-launch.log'
        with log_path.open('a') as log:
            log_path.chmod(0o600)
            subprocess.Popen([launcher, '--user', '--scope', '--quiet', *command],
                             **dict(options, stdout=log, stderr=log))
        return
    subprocess.Popen(command, **options)


def update_status(state, stage, progress, detail=''):
    cache = update_cache()
    cache.mkdir(parents=True, exist_ok=True)
    payload = dict(state=state, stage=stage, progress=progress, detail=detail, updated=time.time())
    fd, temporary = tempfile.mkstemp(prefix='.update-status-', dir=cache)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(payload, stream)
        os.replace(temporary, cache / 'update-status.json')
    finally:
        Path(temporary).unlink(missing_ok=True)


def terminate_child(process):
    """Stop only the subprocess group launched by this updater."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except ProcessLookupError:
            process.wait()
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)


def install_update(root, stage, log):
    stages = {'download': ('Downloading', .2), 'install': ('Installing', .6)}
    with subprocess.Popen(['bash', str(root / 'scripts/update.sh'), str(stage), str(root)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, cwd=Path.home(),
                          start_new_session=True) as process:
        try:
            for line in process.stdout:
                log.write(line)
                log.flush()
                phase = line.strip().removeprefix('POEDECK_UPDATE_STAGE=')
                if line.startswith('POEDECK_UPDATE_STAGE=') and phase in stages:
                    name, progress = stages[phase]
                    update_status('running', name, progress)
            code = process.wait()
        except BaseException:
            terminate_child(process)
            raise
    if code:
        raise RuntimeError(f'Installer exited with status {code}')


def control_reply(root, command, *, allow_missing=False):
    native = root / 'state/native.sock'
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(2)
            connection.connect(str(native))
            connection.sendall(command.encode())
            return connection.recv(256).strip()
    except (FileNotFoundError, ConnectionRefusedError):
        if allow_missing:
            return b''
        raise


def surface_ready(root, token=None):
    if not (root / 'state/native.sock').exists():
        return False
    try:
        command = 'status' if token is None else 'ready ' + token
        expected = b'active' if token is None else ('ready ' + token).encode()
        return control_reply(root, command) == expected
    except OSError:
        return False


def stop_old_surface(root):
    native = root / 'state/native.sock'
    if not native.exists() or not native.is_socket():
        return False
    # Unlike a status probe, a timeout is not evidence the old app stopped.
    response = control_reply(root, 'quit', allow_missing=True)
    if not response:
        return False
    if response != b'ok':
        raise RuntimeError('The running dashboard did not acknowledge shutdown.')
    deadline = time.monotonic() + 15
    while native.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError('The running dashboard did not finish shutting down.')
        time.sleep(.1)
    return True


def copy_installation(root, stage):
    def exclude(directory, entries):
        skip = []
        for name in entries:
            item = Path(directory) / name
            mode = item.lstat().st_mode
            if name in {'.native.lock', '.toggle.lock', '__pycache__', 'native.sock'} or stat.S_ISSOCK(mode):
                skip.append(name)
            elif stat.S_ISLNK(mode):
                raise RuntimeError(f'Cannot stage an installation containing a symbolic link: {item}')
        return skip
    shutil.copytree(root, stage, symlinks=True, ignore=exclude)


def launch_checked(root, log):
    token = uuid.uuid4().hex
    process = subprocess.Popen(['bash', str(root / 'scripts/start.sh'), '--update-candidate'],
                               stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                               cwd=Path.home(), start_new_session=True,
                               env=dict(os.environ, POEDECK_READY_TOKEN=token))
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f'Dashboard exited before it was ready (status {process.returncode}).')
            if surface_ready(root, token) and process.poll() is None:
                return process
            time.sleep(.1)
        raise RuntimeError('The replacement dashboard did not respond through its GTK event loop.')
    except BaseException:
        terminate_child(process)
        raise


class InterruptedUpdate(RuntimeError):
    pass


@contextmanager
def update_signals():
    previous = {}
    def interrupt(number, _frame):
        # Preserve a second chance to repair even if another termination signal arrives.
        for sig in previous:
            signal.signal(sig, signal.SIG_IGN)
        raise InterruptedUpdate(f'Update interrupted by {signal.Signals(number).name}.')
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.signal(sig, interrupt)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def run_update(root):
    validate_update_target(root)
    cache = update_cache()
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Outside the installation tree: replacing that tree must not release the lock.
    with (cache / 'update.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            update_notice('An update is already running.')
            return 1
        log_path = cache / 'update.log'
        with (log_path.open('w') as log, update_signals()):
            log_path.chmod(0o600)
            transaction = None
            previous = None
            was_running = False
            candidate_process = None
            try:
                update_status('running', 'Starting', .05)
                if not root.is_dir() or root == root.parent or cache.is_relative_to(root):
                    raise RuntimeError('The update requires an installed dashboard and a separate cache directory.')
                was_running = surface_ready(root)
                was_running = stop_old_surface(root) or was_running
                keep_running = not (root / 'disabled').exists() or rail_enabled(root)
                transaction = Path(tempfile.mkdtemp(prefix='.poedeck-update-', dir=root.parent))
                print(f'Update transaction: {transaction}', file=log, flush=True)
                stage = transaction / 'candidate'
                previous = transaction / 'previous'
                copy_installation(root, stage)
                install_update(root, stage, log)
                for name in ('poedeck.py', 'scripts/start.sh', 'scripts/dashboard_native.py'):
                    if not (stage / name).is_file():
                        raise RuntimeError(f'Candidate is missing {name}.')
                if (stage / 'disabled').exists() != (root / 'disabled').exists() or rail_enabled(stage) != rail_enabled(root):
                    raise RuntimeError('Candidate changed dashboard or standalone Apps rail availability.')
                root.rename(previous)
                stage.rename(root)
                if keep_running:
                    update_status('running', 'Restarting', .9)
                    candidate_process = launch_checked(root, log)
                print(f'Previous installation retained at {previous}', file=log)
            except (OSError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
                print(str(exc), file=log, flush=True)
                try:
                    if candidate_process is not None:
                        terminate_child(candidate_process)
                    if previous is not None and previous.exists():
                        if root.exists():
                            root.rename(transaction / 'failed')
                        previous.rename(root)
                        recovery = 'Previous installation restored.'
                    else:
                        recovery = 'Previous installation was not replaced.'
                    if was_running and not surface_ready(root):
                        launch_checked(root, log)
                        recovery += ' Previous dashboard restarted.'
                except (OSError, RuntimeError, subprocess.SubprocessError) as recovery_error:
                    recovery = (f'Recovery could not finish: {recovery_error}. '
                                f'Keep transaction files at {transaction or root.parent}; '
                                'see the recovery guide before retrying.')
                retained = f' Transaction files: {transaction}.' if transaction else ''
                detail = f'{exc} {recovery}{retained} Log: {log_path}'
                print(detail, file=log, flush=True)
                update_status('failed', 'Update failed', 0, detail)
                update_notice(detail, failed=True)
                return 1
        update_status('complete', 'Updated', 1, f'Previous installation retained at {previous}.')
        update_notice('Updated successfully.')
        return 0


def install_waybar(root, config):
    text = config.read_text()
    slug = DASHBOARD_ID
    name = 'custom/' + slug
    command = shlex.join(['python3', str(root / 'scripts/dashboard-control.py'), '--root', str(root)])
    entries = {name: module(root), name + '-update': {
        'exec-if': shlex.join(['test', '-f', str(root / 'scripts/start.sh')]),
        'exec': "printf '↻'", 'interval': 60, 'format': ' {} ',
        'tooltip-format': 'Update ' + DASHBOARD_NAME,
        'on-click': command + ' update'}}
    missing = {key: value for key, value in entries.items() if json.dumps(key) not in text}
    if not missing:
        return
    # Preserve JSONC comments and formatting; support a single bar object.
    clean = re.sub(r'//[^\n]*|/\*.*?\*/', '', text, flags=re.S).lstrip()
    if not clean.startswith('{') or not re.search(r'"modules-right"\s*:\s*\[', text):
        raise RuntimeError('Expected a single Waybar object with modules-right.')
    backup = config.with_name(config.name + '.before-dashboard-update')
    if not backup.exists():
        shutil.copy2(config, backup)
    for key, value in reversed(list(missing.items())):
        # On upgrade place the update button immediately after the existing switch.
        if key.endswith('-update') and name not in missing:
            pattern = r'("modules-right"\s*:\s*\[[^\]]*?' + re.escape(json.dumps(name)) + ')'
            text, count = re.subn(pattern, lambda m: m[1] + ', ' + json.dumps(key), text, count=1)
            if not count:
                raise RuntimeError('Existing dashboard switch is not in modules-right.')
        else:
            text = re.sub(r'("modules-right"\s*:\s*\[)(\s*)(\]?)', lambda m: m[1] + '\n        ' + json.dumps(key) + (',' if not m[3] else '') + m[2] + m[3], text, count=1)
        pos = text.index('{') + 1
        text = text[:pos] + '\n    ' + json.dumps(key) + ': ' + json.dumps(value) + ',\n' + text[pos:]
    config.write_text(text)


def _add_quickshell_module(text):
    if 'id: cDashboard' not in text:
        anchor = '    Component { id: cTerminal;   TerminalModule {} }'
        if anchor not in text:
            raise RuntimeError('Unsupported QuickShell StatusbarWindow.qml layout.')
        text = text.replace(anchor, anchor + '\n    Component { id: cDashboard;  DashboardModule {} }', 1)
    if '"dashboard":' not in text:
        anchor = '        "terminal":'
        if anchor not in text:
            raise RuntimeError('Unsupported QuickShell module map.')
        text = text.replace(anchor, '        "dashboard":  cDashboard,\n' + anchor, 1)
    return _place_dashboard_before_launcher(text)


def _place_dashboard_before_launcher(text):
    pattern = re.compile(r'("(left|center|right)"\s*:\s*\[)([^\]]*)(\])')
    groups = list(pattern.finditer(text))
    if not groups:
        raise RuntimeError('QuickShell status bar has no module placement lists.')
    modules = {match.group(2): re.findall(r'"([^"\\]+)"', match.group(3)) for match in groups}
    for names in modules.values():
        names[:] = [name for name in names if name != 'dashboard']
    if 'launcher' in modules.get('center', []):
        modules['center'].insert(modules['center'].index('launcher'), 'dashboard')
    else:
        modules.setdefault('right', []).insert(0, 'dashboard')
    return pattern.sub(lambda match: match.group(1) + ', '.join(json.dumps(name) for name in modules[match.group(2)]) + match.group(4), text)


def install_quickshell(root, statusbar=None):
    statusbar = statusbar or Path.home() / '.config/quickshell/StatusbarApp'
    window = statusbar / 'StatusbarWindow.qml'
    if not window.is_file():
        return False
    source = Path(__file__).with_name('DashboardModule.qml')
    if not source.is_file():
        raise RuntimeError('Bundled QuickShell dashboard module is missing.')
    original = window.read_text()
    updated = _add_quickshell_module(original)
    integration_changed = updated != original
    rendered = source.read_text().replace('"@@DASHBOARD_ROOT@@"', json.dumps(str(root))).replace('"@@DASHBOARD_NAME@@"', json.dumps(DASHBOARD_NAME))
    module_path = statusbar / 'DashboardModule.qml'
    if not module_path.is_file() or module_path.read_text() != rendered:
        module_path.write_text(rendered)
        integration_changed = True
    if updated != original:
        backup = window.with_name(window.name + '.before-dashboard-controls')
        if not backup.exists():
            shutil.copy2(window, backup)
        window.write_text(updated)
    for config in (Path.home() / '.config/ml4w-statusbar/config.json',
                   Path.home() / '.config/ml4w-statusbar/statusbar.json',
                   Path.home() / '.config/ml4w/settings/statusbar.json'):
        if not config.is_file():
            continue
        text = config.read_text()
        try:
            changed = _add_quickshell_module(text)
        except RuntimeError:
            # Settings files only contain the module list, not QML components.
            try:
                changed = _place_dashboard_before_launcher(text)
            except RuntimeError:
                continue
        if changed != text:
            integration_changed = True
            config_backup = config.with_name(config.name + '.before-dashboard-controls')
            if not config_backup.exists():
                shutil.copy2(config, config_backup)
            config.write_text(changed)
    if integration_changed and shutil.which('qs'):
        subprocess.run(['qs', 'ipc', 'call', 'statusbar', 'reload'], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('action', choices=['status', 'rail-enabled', 'toggle', 'enable', 'disable', 'waybar', 'quickshell', 'update', 'update-run'])
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if args.action == 'rail-enabled':
        raise SystemExit(0 if rail_enabled(root) else 1)
    if args.action == 'status':
        if not (root / 'scripts/start.sh').is_file():
            print(json.dumps({'text': '', 'tooltip': 'Dashboard not installed'}))
            return
        name = DASHBOARD_NAME
        enabled = not (root / 'disabled').exists()
        state = 'on' if enabled else 'off'
        print(json.dumps({'text': name + ' ' + ('●' if enabled else '○'), 'class': state,
                          'tooltip': name + ' ' + state + ' — click to toggle (saved across logins)'}))
    elif args.action == 'waybar':
        if not args.config:
            parser.error('waybar requires --config')
        install_waybar(root, args.config.expanduser())
    elif args.action == 'update':
        update(root)
    elif args.action == 'update-run':
        return run_update(root)
    elif args.action == 'quickshell':
        install_quickshell(root, args.config.expanduser() if args.config else None)
    else:
        switch(root, args.action)


if __name__ == '__main__':
    raise SystemExit(main())
