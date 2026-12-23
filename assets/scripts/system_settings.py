"""Read laptop lid policy and apply explicitly authenticated system settings."""
from contextlib import contextmanager
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time

FSTAB = Path('/etc/fstab')
CREDENTIALS = Path('/etc/poedeck/smb')
MOUNT_ROOTS = (Path('/mnt'), Path('/media'), Path('/srv'))
LID_CONFIG = Path('/etc/systemd/logind.conf.d/90-poedeck-lid.conf')
LID_KEYS = ('HandleLidSwitch', 'HandleLidSwitchExternalPower', 'HandleLidSwitchDocked')
LID_LABELS = {
    'ignore': 'Do nothing', 'lock': 'Lock screen', 'suspend': 'Suspend',
    'hibernate': 'Hibernate', 'hybrid-sleep': 'Hybrid sleep',
    'suspend-then-hibernate': 'Suspend, then hibernate', 'sleep': 'Sleep',
    'poweroff': 'Shut down', 'reboot': 'Restart', 'halt': 'Halt',
}
LID_CHOICES = ('ignore', 'lock', 'suspend', 'hibernate', 'suspend-then-hibernate', 'poweroff')
MOUNT_TYPES = {'nfs': ('mount.nfs', 'nfs-common', 'nfs-utils'), 'smb': ('mount.cifs', 'cifs-utils', 'cifs-utils')}
HEADER = '# Managed by PoeDeck\n'


def run(*args, timeout=8, timeout_message=None):
    result = subprocess.run([str(arg) for arg in args], stdin=subprocess.DEVNULL,
                            text=True, capture_output=True, timeout=timeout)
    if timeout_message and result.returncode in (124, 137):
        raise RuntimeError(timeout_message)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-650:] or result.stdout.strip()[-650:]
                           or f'{Path(args[0]).name} did not complete.')
    return result.stdout


def lid_present():
    if any(Path('/proc/acpi/button/lid').glob('*/state')):
        return True
    for device in Path('/sys/class/input').glob('event*/device/capabilities/sw'):
        try:
            if int(device.read_text().split()[-1], 16) & 1:
                return True
        except (OSError, ValueError, IndexError):
            continue
    return False


def lid_status():
    if not lid_present():
        return {}
    try:
        output = run('/usr/bin/busctl', '--json=short', 'get-property', 'org.freedesktop.login1',
                     '/org/freedesktop/login1', 'org.freedesktop.login1.Manager', *LID_KEYS,
                     'Docked', 'OnExternalPower', 'BlockInhibited', timeout=2)
        battery, external, docked, is_docked, on_ac, blocked = [
            json.loads(line)['data'] for line in output.splitlines()]
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        return {'message': 'Could not read the current lid policy from systemd-logind.'}
    actions = dict(zip(LID_KEYS, (battery, external or battery, docked)))
    active = LID_KEYS[2] if is_docked else LID_KEYS[1] if on_ac else LID_KEYS[0]
    inhibited = 'handle-lid-switch' in blocked.split(':')
    return {'actions': actions, 'active': actions[active], 'inhibited': inhibited}


def safe_directory(path):
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('Choose a system directory without symbolic links.')
    for directory in (*reversed(path.parents), path):
        info = directory.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f'{directory} must be a root-owned directory protected from other users.')
    return path


@contextmanager
def directory_lock(path):
    descriptor = os.open(safe_directory(path), os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def checked_read(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f'{path} must be a root-owned regular file.')
    return path.read_bytes(), stat.S_IMODE(info.st_mode)


def atomic_write(path, content, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.poedeck-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def set_lid(actions):
    current = lid_status().get('actions')
    if not current:
        raise ValueError('No supported laptop lid switch was detected.')
    if set(actions) != set(LID_KEYS) or any(
        value not in LID_CHOICES and value != current[key] for key, value in actions.items()
    ):
        raise ValueError('Choose a supported action for each lid-close condition.')
    if any(not re.fullmatch(r'[a-z][a-z-]*', value) for value in actions.values()):
        raise ValueError('Invalid lid-close action.')
    safe_directory(LID_CONFIG.parent.parent)
    LID_CONFIG.parent.mkdir(mode=0o755, exist_ok=True)
    with directory_lock(LID_CONFIG.parent):
        try:
            previous, mode = checked_read(LID_CONFIG)
            if not previous.startswith(HEADER.encode()):
                raise ValueError(f'{LID_CONFIG} already exists and is not managed by PoeDeck.')
        except FileNotFoundError:
            previous, mode = None, 0o644
        content = HEADER + '[Login]\n' + ''.join(f'{key}={actions[key]}\n' for key in LID_KEYS)
        atomic_write(LID_CONFIG, content.encode(), mode)
        try:
            can_reload = run('/usr/bin/systemctl', 'show', '-p', 'CanReload', '--value', 'systemd-logind').strip()
            if can_reload != 'yes':
                return 'Lid settings saved. They will take effect on the next boot.'
            run('/usr/bin/systemctl', 'reload', 'systemd-logind')
            for _ in range(5):
                if lid_status().get('actions') == actions:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('Logind did not apply these settings. Check for a later lid policy override.')
        except (OSError, RuntimeError, subprocess.SubprocessError):
            if previous is None:
                LID_CONFIG.unlink()
            else:
                atomic_write(LID_CONFIG, previous, mode)
            try:
                run('/usr/bin/systemctl', 'reload', 'systemd-logind')
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
            raise
    return 'Lid settings applied.'


def fstab_escape(value):
    return value.replace('\\', r'\134').replace(' ', r'\040').replace('\t', r'\011').replace('#', r'\043')


def unescape_mount_field(value):
    return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), value)


def fstab_target(line):
    fields = line.split()
    if len(fields) >= 2 and not fields[0].startswith('#'):
        return unescape_mount_field(fields[1])
    return ''


def mount_is_active(target):
    with Path('/proc/self/mountinfo').open() as mounts:
        return any(unescape_mount_field(line.split()[4]) == str(target) for line in mounts)


SHARE_TYPES = {'nfs', 'nfs4', 'cifs', 'smb3'}


def configured_share(target):
    if (not isinstance(target, str) or not target.startswith('/') or target.startswith('//')
            or target == '/' or os.path.normpath(target) != target or not target.isprintable()):
        return False
    try:
        lines = checked_read(FSTAB)[0].decode().splitlines()
    except (OSError, ValueError):
        return False
    matches = [line.split() for line in lines if os.path.normpath(fstab_target(line)) == target]
    return (len(matches) == 1 and len(matches[0]) >= 3
            and unescape_mount_field(matches[0][1]) == target and matches[0][2] in SHARE_TYPES)


def share_active(target):
    with Path('/proc/self/mountinfo').open() as mounts:
        for line in mounts:
            if unescape_mount_field(line.split()[4]) == target:
                kind = line.split(' - ', 1)[1].split()[0]
                if kind in SHARE_TYPES:
                    return True
                if kind != 'autofs':
                    raise RuntimeError('Another filesystem already occupies this mount point.')
    return False


def retry_share(target):
    if not configured_share(target):
        raise ValueError('Check the network share entry in /etc/fstab.')
    if share_active(target):
        return 'The share is already mounted.'
    run('/usr/bin/systemctl', 'daemon-reload', timeout=20)
    run('/usr/bin/timeout', '--kill-after=3', '35', '/usr/bin/mount', '--target', target,
        timeout=42, timeout_message='Mount timed out. Check the network and server, then try again.')
    if not share_active(target):
        raise RuntimeError('The share is still disconnected. Check the server and credentials.')
    return 'Share mounted and verified.'


def mount_request(payload):
    kind = payload.get('type')
    if kind not in MOUNT_TYPES:
        raise ValueError('Choose SMB or NFS.')
    host = payload.get('host', '').strip()
    if not re.fullmatch(r'[A-Za-z0-9.:%_\[\]-]+', host):
        raise ValueError('Enter a server hostname or IP address without a protocol prefix.')
    try:
        address = ipaddress.ip_address(host.strip('[]'))
        host = address.compressed if address.version == 4 else f'[{address.compressed}]'
    except ValueError:
        if len(host) > 253 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', host):
            raise ValueError('Enter a server hostname or IP address without a protocol prefix.') from None
    remote = payload.get('remote', '').strip()
    if not remote or re.search(r'[\x00-\x1f\x7f\\]', remote):
        raise ValueError('Enter a valid share name or export path.')
    if kind == 'nfs':
        if not remote.startswith('/'):
            raise ValueError('An NFS export starts with a slash.')
        source = f'{host}:{remote}'
    else:
        if '/' in remote or remote in ('.', '..'):
            raise ValueError('Enter the SMB share name without slashes.')
        source = f'//{host}/{remote}'
    raw_target = payload.get('target', '').strip()
    target = Path(raw_target)
    if (not target.is_absolute() or '..' in target.parts or re.search(r'[\x00-\x1f\x7f\\]', raw_target)
            or not any(target != root and target.is_relative_to(root) for root in MOUNT_ROOTS)):
        raise ValueError('Choose a folder under /mnt, /media, or /srv.')
    username = payload.get('username', '').strip() if kind == 'smb' else ''
    password = payload.get('password', '') if kind == 'smb' else ''
    domain = payload.get('domain', '').strip() if kind == 'smb' else ''
    if any(re.search(r'[\x00-\x1f\x7f]', value) for value in (username, password, domain)):
        raise ValueError('SMB credentials cannot contain control characters.')
    if not username and (password or domain):
        raise ValueError('Enter a username with the password or domain, or leave all three blank for guest access.')
    return kind, source, target, username, password, domain


def ensure_mount_helper(kind):
    helper, apt_package, arch_package = MOUNT_TYPES[kind]
    if any((Path(folder) / helper).is_file() for folder in ('/usr/sbin', '/sbin', '/usr/bin')):
        return
    if Path('/usr/bin/apt-get').is_file():
        run('/usr/bin/env', 'DEBIAN_FRONTEND=noninteractive', '/usr/bin/apt-get', '-y',
            '--no-install-recommends', '-o', 'Acquire::Retries=0',
            '-o', 'Acquire::http::Timeout=20', 'install', apt_package, timeout=180)
    elif Path('/usr/bin/pacman').is_file():
        run('/usr/bin/pacman', '-S', '--needed', '--noconfirm', arch_package, timeout=180)
    else:
        raise ValueError(f'Install the system mount helper {helper} and try again.')


def ensure_mount_folder(target, created):
    if target.exists() or target.is_symlink():
        safe_directory(target)
        if any(target.iterdir()):
            raise ValueError('The mount folder must be empty.')
        return
    missing = []
    parent = target
    while not parent.exists() and not parent.is_symlink():
        missing.append(parent)
        parent = parent.parent
    safe_directory(parent)
    for folder in reversed(missing):
        folder.mkdir(mode=0o755)
        created.append(folder)


def add_mount(payload, uid, gid, progress=None):
    kind, source, target, username, password, domain = mount_request(payload)
    with directory_lock(FSTAB.parent):
        previous, mode = checked_read(FSTAB)
        if any(Path(fstab_target(line)) == target for line in os.fsdecode(previous).splitlines()):
            raise ValueError('That folder already has an entry in /etc/fstab.')
        if mount_is_active(target):
            raise ValueError('That folder is already mounted.')
        created = []
        credentials = None
        mounted = False
        options = ['_netdev', 'nofail', 'nosuid', 'nodev', 'x-systemd.mount-timeout=35s']
        try:
            ensure_mount_folder(target, created)
            if progress:
                progress('Checking mount support…')
            ensure_mount_helper(kind)
            if kind == 'smb':
                options.extend((f'uid={uid}', f'gid={gid}'))
                if username:
                    for directory in (CREDENTIALS.parent, CREDENTIALS):
                        safe_directory(directory.parent)
                        directory.mkdir(mode=0o700, exist_ok=True)
                        safe_directory(directory)
                    data = f'username={username}\npassword={password}\n'
                    if domain:
                        data += f'domain={domain}\n'
                    with tempfile.NamedTemporaryFile(dir=CREDENTIALS, suffix='.credentials', delete=False) as stream:
                        credentials = Path(stream.name)
                        stream.write(data.encode())
                    options.append(f'credentials={credentials}')
                else:
                    options.append('guest')
            filesystem = 'cifs' if kind == 'smb' else 'nfs'
            prefix = f'{fstab_escape(source)}\t{fstab_escape(str(target))}\t{filesystem}\t'
            entry = os.fsencode(prefix + ','.join(options) + '\t0\t0\n')
            # NFS otherwise retries its foreground connection for up to two minutes.
            attempt_options = [*options, 'retry=0'] if kind == 'nfs' else options
            with tempfile.NamedTemporaryFile(dir=FSTAB.parent, prefix='.poedeck-fstab-') as table:
                table.write(os.fsencode(prefix + ','.join(attempt_options) + '\t0\t0\n'))
                table.flush()
                if progress:
                    progress('Connecting to the share…')
                try:
                    run('/usr/bin/timeout', '--kill-after=3', '35', '/usr/bin/mount', '--fstab', table.name,
                        '--target', target, timeout=43,
                        timeout_message=f'Mounting {source} timed out after 35 seconds. '
                                        'Check that the server is reachable and the share or export path is correct.')
                finally:
                    mounted = mount_is_active(target)
            if not mounted:
                raise RuntimeError('The share did not appear in the system mount table.')
            if checked_read(FSTAB)[0] != previous:
                raise RuntimeError('/etc/fstab changed while mounting. Try again.')
            if progress:
                progress('Saving the mount to /etc/fstab…')
            atomic_write(FSTAB, previous.rstrip(b'\n') + b'\n' + entry, mode)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            if mounted:
                try:
                    run('/usr/bin/umount', target, timeout=10)
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    raise RuntimeError(f'The share mounted at {target}, but could not be saved or unmounted: {exc}') from exc
            if credentials is not None:
                credentials.unlink(missing_ok=True)
            for folder in reversed(created):
                try:
                    folder.rmdir()
                except OSError:
                    break
            raise
    try:
        run('/usr/bin/systemctl', 'daemon-reload')
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return f'Mounted at {target} and saved to /etc/fstab. systemd will read it at the next boot.'
    return f'Mounted at {target} and saved to /etc/fstab.'


def apply_system_setting(action, payload, on_progress=None):
    if not Path('/usr/bin/pkexec').is_file():
        raise RuntimeError('Administrator authentication is unavailable. Install pkexec first.')
    source = Path(__file__).read_text(encoding='utf-8')
    command = ['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/python3', '-I', '-c', source, action]
    output = []
    read_fd, write_fd = os.pipe()

    def read_output():
        with os.fdopen(read_fd, encoding='utf-8', errors='replace') as stream:
            for line in stream:
                if line.startswith('PROGRESS '):
                    if on_progress:
                        on_progress(line.removeprefix('PROGRESS ').strip())
                else:
                    output.append(line)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        with os.fdopen(write_fd, 'wb') as writer:
            result = subprocess.run(command, input=json.dumps(payload), text=True,
                                    stdout=writer, stderr=subprocess.PIPE, timeout=370)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('The administrator operation timed out.') from exc
    finally:
        reader.join(timeout=2)
    if result.returncode in (126, 127):
        raise RuntimeError('Administrator authentication was cancelled or unavailable.')
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-800:] or 'Could not apply the system setting.')
    return ''.join(output).strip()


if __name__ == '__main__':
    try:
        if os.geteuid() != 0 or len(sys.argv) != 2 or sys.argv[1] not in ('mount', 'lid', 'retry-share'):
            raise ValueError('Administrator authentication is required.')
        os.umask(0o022)
        payload = json.loads(sys.stdin.read(16384))
        if not isinstance(payload, dict):
            raise ValueError('Invalid system settings request.')
        if sys.argv[1] == 'lid':
            print(set_lid(payload))
        elif sys.argv[1] == 'retry-share':
            print(retry_share(payload.get('target')))
        else:
            import pwd
            account = pwd.getpwuid(int(os.environ['PKEXEC_UID']))
            print(add_mount(payload, account.pw_uid, account.pw_gid,
                            lambda message: print('PROGRESS ' + message, flush=True)))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
