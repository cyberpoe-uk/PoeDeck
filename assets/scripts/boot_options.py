"""List boot targets and request a one-time restart after authentication."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

EFI_VARS = Path('/sys/firmware/efi/efivars')
LOADER_GUID = '4a67b082-0a4c-41cf-b6c7-440b29bb8c4f'
FIRMWARE_GUID = '8be4df61-93ca-11d2-aa0d-00e098032b8c'
LOGIN = ('org.freedesktop.login1', '/org/freedesktop/login1', 'org.freedesktop.login1.Manager')
FIRMWARE_ID = re.compile(r'[0-9A-F]{4}')
LOADER_ID = re.compile(r'[A-Za-z0-9_.+-]{1,240}')
ERRORS = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)


def command(*args):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-650:] or result.stdout.strip()[-650:]
                           or f'{Path(args[0]).name} did not complete.')
    return result.stdout.strip()


def login_call(method, *args):
    return command('/usr/bin/busctl', '--json=short', 'call', *LOGIN, method, *args)


def login_property(name):
    output = command('/usr/bin/busctl', '--json=short', 'get-property', *LOGIN, name)
    return json.loads(output)['data']


def firmware_state():
    if not Path('/usr/bin/efibootmgr').is_file():
        return '', '', []
    output = command('/usr/bin/efibootmgr')
    variables = dict(re.findall(r'(?m)^(BootCurrent|BootNext):\s*([0-9A-Fa-f]{4})\s*$', output))
    current = variables.get('BootCurrent', '').upper()
    pending = variables.get('BootNext', '').upper()
    entries = []
    for match in re.finditer(r'(?m)^Boot([0-9A-Fa-f]{4})\*[ \t]+([^\n]+)', output):
        identifier, entry = match.groups()
        parts = re.split(r'\t+|\s+(?=(?:HD|File)\()', entry.strip(), maxsplit=1)
        # Placeholder slots for USB, optical media, and PXE are not installed OS entries.
        if len(parts) != 2 or not re.search(r'(?:HD|File)\(', parts[1]):
            continue
        title = ''.join(character for character in parts[0].strip() if character.isprintable())
        if title:
            entries.append(dict(kind='firmware', id=identifier.upper(), label=title[:160],
                                current=identifier.upper() == current))
    return current, pending, entries


def loader_variable(name):
    try:
        return (EFI_VARS / f'{name}-{LOADER_GUID}').read_bytes()[4:].decode('utf-16-le').rstrip('\0')
    except FileNotFoundError:
        return ''


def selected_loader_entry():
    try:
        return loader_variable('LoaderEntrySelected')
    except (OSError, UnicodeError):
        return ''


def first_disk_boot_entry(entries):
    # Generic USB and PXE slots are not entries backed by an installed EFI file.
    try:
        data = (EFI_VARS / f'BootOrder-{FIRMWARE_GUID}').read_bytes()[4:]
    except OSError:
        return ''
    if len(data) % 2:
        return ''
    ids = {entry['id'] for entry in entries}
    for offset in range(0, len(data), 2):
        identifier = f'{int.from_bytes(data[offset:offset + 2], "little"):04X}'
        if identifier in ids:
            return identifier
    return ''


def loader_label(identifier):
    if identifier == 'auto-windows':
        return 'Windows Boot Manager'
    label = re.sub(r'\.(?:conf|efi)$', '', identifier, flags=re.I)
    return re.sub(r'[-_]+', ' ', label).strip().title() or identifier


def loader_entries():
    capability = json.loads(login_call('CanRebootToBootLoaderEntry'))['data']
    if capability not in (['yes'], ['challenge'], 'yes', 'challenge'):
        return []
    selected = selected_loader_entry()
    titles = {}
    if Path('/usr/bin/bootctl').is_file():
        try:
            entries = json.loads(command('/usr/bin/bootctl', 'list', '--json=short'))
            for entry in entries:
                title = entry.get('title')
                if isinstance(title, str) and isinstance(entry.get('id'), str):
                    titles[entry['id']] = ''.join(char for char in title if char.isprintable())[:160]
        except (*ERRORS, AttributeError, TypeError):
            pass
    return [dict(kind='loader', id=identifier, label=titles.get(identifier) or loader_label(identifier),
                 current=identifier == selected)
            for identifier in login_property('BootLoaderEntries')
            if isinstance(identifier, str) and LOADER_ID.fullmatch(identifier)
            and identifier not in ('auto-reboot-to-firmware-setup', 'auto-efi-shell')]


def boot_options():
    if not EFI_VARS.is_dir():
        return []
    try:
        _, _, firmware = firmware_state()
    except ERRORS:
        firmware = []
    try:
        loader = loader_entries()
    except (*ERRORS, KeyError, TypeError):
        loader = []
    if any(entry['label'].casefold().startswith('windows boot manager') for entry in firmware):
        loader = [entry for entry in loader if entry['id'] != 'auto-windows']
    titles = {entry['label'].casefold() for entry in loader}
    if loader:
        firmware = [entry for entry in firmware if not entry['current'] and entry['label'].casefold() not in titles]
    return [*loader, *firmware]


def set_firmware_next(identifier):
    if identifier:
        command('/usr/bin/efibootmgr', '-n', identifier)
    else:
        command('/usr/bin/efibootmgr', '-N')


def set_loader_next(identifier):
    login_call('SetRebootToBootLoaderEntry', 's', identifier)


def set_loader_timeout(seconds):
    if seconds == '':
        microseconds = 2**64 - 1
    else:
        aliases = {'menu-force': str(2**32 - 1), 'menu-hidden': '0'}
        value = aliases.get(seconds, seconds)
        if not value.isdecimal() or int(value) > 2**32 - 1:
            raise ValueError('A custom one-time boot menu timeout is already scheduled.')
        microseconds = int(value) * 1_000_000
    login_call('SetRebootToBootLoaderMenu', 't', str(microseconds))


def restart_once(kind, identifier):
    pattern = {'loader': LOADER_ID, 'firmware': FIRMWARE_ID}.get(kind)
    if pattern is None or not pattern.fullmatch(identifier):
        raise ValueError('Choose a valid boot entry.')
    descriptor = os.open('/run', os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        if not any(entry['kind'] == kind and entry['id'] == identifier and not entry['current']
                   for entry in boot_options()):
            raise ValueError('That boot entry is no longer available. Reopen the Boot menu.')
        firmware_before = loader_before = firmware_target = menu_before = None
        try:
            if kind == 'loader':
                loader_before = loader_variable('LoaderEntryOneShot')
                if Path('/usr/bin/efibootmgr').is_file():
                    current, firmware_before, firmware_entries = firmware_state()
                    if current and current != firmware_before and (
                        firmware_before or first_disk_boot_entry(firmware_entries) != current
                    ):
                        firmware_target = current
                        set_firmware_next(current)
                # Arm the boot loader after any firmware change, and verify EFI
                # itself rather than relying on logind's successful return.
                set_loader_next(identifier)
                if loader_variable('LoaderEntryOneShot') != identifier:
                    raise RuntimeError('EFI did not retain the requested boot loader entry. The computer was not restarted.')
                menu_before = loader_variable('LoaderConfigTimeoutOneShot')
                if menu_before not in ('', 'menu-hidden', 'menu-force') and (
                    not menu_before.isdecimal() or int(menu_before) > 2**32 - 1
                ):
                    raise ValueError('A custom one-time boot menu timeout is already scheduled.')
                # A forced menu with a zero countdown waits indefinitely.
                if menu_before != '1':
                    set_loader_timeout('1')
                if loader_variable('LoaderConfigTimeoutOneShot') != '1':
                    raise RuntimeError('EFI did not retain the one-second boot menu timeout.')
            else:
                _, firmware_before, _ = firmware_state()
                firmware_target = identifier
                if identifier != firmware_before:
                    set_firmware_next(identifier)
            if firmware_target is not None and firmware_state()[1] != firmware_target:
                raise RuntimeError('EFI did not retain the requested firmware boot entry. The computer was not restarted.')
            # Request a real reboot and honour shutdown inhibitors, even as root.
            login_call('RebootWithFlags', 't', '1')
        except ERRORS as failure:
            recovery = []
            if firmware_target is not None and firmware_target != firmware_before:
                try:
                    if firmware_state()[1] == firmware_target:
                        set_firmware_next(firmware_before)
                except ERRORS as error:
                    recovery.append(f'Could not restore the previous UEFI selection: {error}')
            if menu_before is not None and menu_before != '1':
                try:
                    if loader_variable('LoaderConfigTimeoutOneShot') == '1':
                        set_loader_timeout(menu_before)
                except ERRORS as error:
                    recovery.append(f'Could not restore the previous boot menu timeout: {error}')
            if loader_before is not None:
                try:
                    if loader_variable('LoaderEntryOneShot') == identifier:
                        set_loader_next(loader_before)
                except ERRORS as error:
                    recovery.append(f'Could not restore the previous boot loader selection: {error}')
            if recovery:
                raise RuntimeError(' '.join([str(failure), *recovery])) from failure
            raise
    finally:
        os.close(descriptor)


def restart_as_admin(kind, identifier):
    if not Path('/usr/bin/pkexec').is_file():
        raise RuntimeError('Administrator authentication is unavailable. Install pkexec first.')
    source = Path(__file__).read_text(encoding='utf-8')
    try:
        result = subprocess.run(['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/python3', '-I', '-c',
                                 source, kind, identifier], text=True, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=150)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('The restart request timed out.') from exc
    if result.returncode in (126, 127):
        raise RuntimeError('Administrator authentication was cancelled or unavailable.')
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-1000:] or 'Could not schedule the restart.')


if __name__ == '__main__':
    try:
        if os.geteuid() != 0 or len(sys.argv) != 3:
            raise ValueError('Administrator authentication is required.')
        restart_once(*sys.argv[1:])
    except (*ERRORS, KeyError, TypeError) as exc:
        sys.exit(str(exc))
