#!/usr/bin/python3
"""Read upcoming events from Thunderbird's enabled local calendars without syncing."""
import argparse
import configparser
import fcntl
from contextlib import closing
from hashlib import sha256
from datetime import datetime, timedelta, timezone
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# A small, licensed source subset is bundled to keep refreshes package-free.
sys.path.insert(0, str(Path(__file__).with_name('calendar-vendor')))
from dateutil import rrule

UTC = timezone.utc
WEEKDAYS = {name: getattr(rrule, name) for name in ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')}


def local_zone():
    try:
        name = os.environ.get('TZ') or str(Path('/etc/localtime').resolve()).split('/zoneinfo/', 1)[1]
        return ZoneInfo(name)
    except (IndexError, ValueError, ZoneInfoNotFoundError):
        return datetime.now().astimezone().tzinfo


def profiles(home):
    roots = (home / '.thunderbird', home / '.config/thunderbird',
             home / '.var/app/org.mozilla.Thunderbird/.thunderbird',
             home / 'snap/thunderbird/common/.thunderbird')
    found = {}
    for root in roots:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(root / 'profiles.ini')
            for section in parser.sections():
                item = parser[section]
                if section.startswith('Install'):
                    location = item.get('Default')
                elif section.startswith('Profile'):
                    location = item.get('Path')
                else:
                    continue
                if location:
                    path = (root / location).resolve()
                    if (path / 'prefs.js').is_file():
                        found.setdefault(path, item.get('Name', path.name))
        except (OSError, UnicodeError, ValueError, configparser.Error):
            continue
    return {sha256(os.fsencode(path)).hexdigest(): (path, name) for path, name in found.items()}


def profile(home, identifier=None):
    found = profiles(home)
    if identifier:
        return found.get(identifier, (None, ''))[0]
    if len(found) == 1:
        return next(iter(found.values()))[0]
    return None


def calendars(path):
    result = {}
    try:
        prefs = (path / 'prefs.js').read_text()
    except (OSError, UnicodeError):
        return result
    pattern = r'user_pref\("calendar\.registry\.([^".]+)\.([^" ]+)",\s*(.+)\);'
    for identifier, key, raw in re.findall(pattern, prefs):
        try:
            result.setdefault(identifier, {})[key] = json.loads(raw)
        except ValueError:
            continue
    return {key: value for key, value in result.items()
            if value.get('type') and not value.get('disabled', False)}


def zone(name, fallback):
    if not name or name == 'floating':
        return fallback
    if name.startswith('BEGIN:VTIMEZONE'):
        match = re.search(r'(?:^|\n)TZID:([^\r\n]+)', name)
        name = match[1] if match else 'UTC'
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return UTC


def native_time(value, tz, local, all_day=False):
    result = datetime.fromtimestamp(int(value) / 1_000_000, UTC)
    if all_day or not tz or tz == 'floating':
        return result.replace(tzinfo=local)
    return result.astimezone(zone(tz, local))


def ical_time(value, tz):
    value = value.strip()
    if re.fullmatch(r'\d{8}', value):
        return datetime.strptime(value, '%Y%m%d').replace(tzinfo=tz)
    if value.endswith('Z'):
        return datetime.strptime(value, '%Y%m%dT%H%M%SZ').replace(tzinfo=UTC)
    return datetime.strptime(value, '%Y%m%dT%H%M%S').replace(tzinfo=tz)


def rule(value, start):
    fields = dict(part.split('=', 1) for part in value.split(';'))
    frequency = fields.pop('FREQ')
    # Sub-day rules can generate unbounded historical data in a dashboard poll.
    if frequency not in ('DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'):
        raise ValueError('Unsupported sub-day recurrence')
    args = {'dtstart': start}
    for key, raw in fields.items():
        if key in ('INTERVAL', 'COUNT'):
            args[key.lower()] = int(raw)
        elif key == 'UNTIL':
            args['until'] = ical_time(raw, start.tzinfo)
        elif key == 'WKST':
            args['wkst'] = WEEKDAYS[raw]
        elif key == 'BYDAY':
            values = []
            for item in raw.split(','):
                match = re.fullmatch(r'([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)', item)
                if not match:
                    raise ValueError('Invalid recurrence weekday')
                day = WEEKDAYS[match[2]]
                values.append(day(int(match[1])) if match[1] else day)
            args['byweekday'] = values
        elif key in ('BYSETPOS', 'BYMONTH', 'BYMONTHDAY', 'BYYEARDAY', 'BYWEEKNO', 'BYHOUR', 'BYMINUTE', 'BYSECOND'):
            args[key.lower()] = [int(item) for item in raw.split(',')]
        else:
            raise ValueError('Unsupported recurrence field')
    return rrule.rrule(getattr(rrule, frequency), **args)


def occurrences(start, lines, lower, upper):
    schedule = rrule.rruleset()
    schedule.rdate(start)
    for text in lines:
        for line in re.sub(r'\r?\n[ \t]', '', text).splitlines():
            header, value = line.split(':', 1)
            kind = header.split(';')[0]
            if kind in ('RRULE', 'EXRULE'):
                getattr(schedule, 'rrule' if kind == 'RRULE' else 'exrule')(rule(value, start))
            elif kind in ('RDATE', 'EXDATE'):
                match = re.search(r'TZID=([^;]+)', header)
                tz = zone(match[1], start.tzinfo) if match else start.tzinfo
                for date in value.split(','):
                    getattr(schedule, 'rdate' if kind == 'RDATE' else 'exdate')(ical_time(date, tz))
    for item in itertools.islice(schedule.xafter(lower, inc=True), 64):
        if item >= upper:
            break
        yield item


def event_identity_time(value, all_day):
    return value.date().isoformat() if all_day else value.astimezone(UTC).isoformat()


def _database_events(path, enabled, now, local, window=None, observed=None):
    lower, end = window if window else (now.replace(hour=0, minute=0, second=0, microsecond=0), now + timedelta(days=14))
    cutoff = lower if window else now
    events, partial = [], False
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.2)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        identifiers = list(enabled)
        if observed is not None:
            observed.update(identifier for identifier in identifiers if connection.execute(
                'SELECT 1 FROM cal_events WHERE cal_id = ? LIMIT 1', (identifier,)).fetchone())
            # CalDAV persists calendar properties even for an empty calendar.
            # Check only for the marker, without reading its contents.
            if connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'cal_metadata'").fetchone():
                observed.update(identifier for identifier in identifiers if enabled[identifier].get('type') == 'caldav'
                                and connection.execute(
                                    "SELECT 1 FROM cal_metadata WHERE cal_id = ? AND item_id = 'calendar-properties' LIMIT 1",
                                    (identifier,)).fetchone())
        placeholders = ','.join('?' for _ in identifiers)
        rows = [dict(row) for row in connection.execute(
            'SELECT * FROM cal_events WHERE cal_id IN (' + placeholders + ') AND '
            '(recurrence_id IS NOT NULL OR (event_start < ? AND (event_end >= ? OR flags & 16 != 0))) LIMIT 5000',
            (*identifiers, int((end + timedelta(days=1)).timestamp() * 1_000_000),
             int((lower - timedelta(days=1)).timestamp() * 1_000_000)))]
        partial = len(rows) == 5000
        recurring = {}
        try:
            for row in connection.execute('SELECT cal_id, item_id, icalString FROM cal_recurrence WHERE cal_id IN (' + placeholders + ') LIMIT 10000', identifiers):
                if row['cal_id'] in enabled:
                    recurring.setdefault((row['cal_id'], row['item_id']), []).append(row['icalString'])
        except sqlite3.Error:
            partial = True
    overrides = {}
    for row in rows:
        if row.get('recurrence_id') is not None:
            try:
                day = bool((row.get('flags') or 0) & 512)
                original = native_time(row['recurrence_id'], row.get('recurrence_id_tz'), local, day)
                overrides[(row['cal_id'], row['id'], original)] = row
            except (ValueError, TypeError, OverflowError):
                partial = True
    for row in rows:
        try:
            if row.get('ical_status') == 'CANCELLED' or row.get('offline_journal') == 3:
                continue
            all_day = bool((row.get('flags') or 0) & 8)
            start = native_time(row['event_start'], row.get('event_start_tz'), local, all_day)
            finish = native_time(row.get('event_end') or row['event_start'], row.get('event_end_tz'), local, all_day)
            duration = max(timedelta(0), finish - start)
            recurrence = recurring.get((row['cal_id'], row['id']), []) if row.get('recurrence_id') is None else []
            starts = occurrences(start, recurrence, lower - duration, end) if recurrence else [start]
            for occurrence in starts:
                if row.get('recurrence_id') is None and (row['cal_id'], row['id'], occurrence) in overrides:
                    continue
                last = occurrence + duration
                if occurrence >= end or (last <= cutoff and not (duration == timedelta(0) and occurrence >= cutoff)):
                    continue
                displayed = occurrence.astimezone(local)
                day = 'Today' if displayed.date() == now.date() else displayed.strftime('%a %d %b')
                when = day + (' · All day' if all_day else displayed.strftime(' · %H:%M'))
                original = row.get('recurrence_id')
                recurrence_id = None
                if original is not None:
                    recurrence_id = event_identity_time(native_time(
                        original, row.get('recurrence_id_tz'), local, all_day), all_day)
                elif recurrence:
                    recurrence_id = event_identity_time(occurrence, all_day)
                events.append({'uid': row['id'], 'recurrence': recurrence_id,
                               'start': event_identity_time(occurrence, all_day),
                               'end': event_identity_time(last, all_day), 'all_day': all_day,
                               'calendar_id': row['cal_id'],
                               'key': (row['cal_id'], row['id'], occurrence.isoformat()),
                               'sort': occurrence.timestamp(), 'when': when,
                               'title': row.get('title') or 'Untitled event',
                               'calendar': enabled[row['cal_id']].get('name', 'Calendar')})
        except (ValueError, TypeError, KeyError, OverflowError):
            partial = True
    return events, partial



def fingerprint(paths):
    result = []
    for path in paths:
        try:
            stat = path.stat()
            result.append((stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
        except FileNotFoundError:
            result.append(None)
    return result


def database_events(path, enabled, now, local, window=None, observed=None):
    try:
        return _database_events(path, enabled, now, local, window, observed)
    except sqlite3.OperationalError as exc:
        if getattr(exc, 'sqlite_errorcode', 0) & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
    # Thunderbird can use exclusive SQLite locking. Never bypass locks on its
    # live database or use immutable=1 (which would ignore uncheckpointed WAL).
    # Recover a private, stable copy including WAL/rollback journal instead.
    sources = [path, Path(str(path) + '-wal'), Path(str(path) + '-journal')]
    with tempfile.TemporaryDirectory(prefix='poedeck-calendar-') as tmp:
        copied = Path(tmp) / path.name
        for _ in range(3):
            before = fingerprint(sources)
            if sum(item[1] for item in before if item) > 64 * 1024 * 1024:
                raise sqlite3.OperationalError('Locked calendar exceeds snapshot size limit')
            for source, state in zip(sources, before):
                destination = Path(tmp) / source.name
                if state:
                    shutil.copyfile(source, destination)
                else:
                    destination.unlink(missing_ok=True)
            if before != fingerprint(sources):
                continue
            # Recovery and shared-memory creation affect the private copy only.
            with closing(sqlite3.connect(copied)) as connection:
                if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise sqlite3.DatabaseError('Calendar snapshot failed integrity check')
            return _database_events(copied, enabled, now, local, window, observed)
    raise sqlite3.OperationalError('Calendar changed while copying. Retry next refresh')


def uncached_calendars(enabled):
    return {key: value for key, value in enabled.items()
            if value.get('type') in ('caldav', 'ics')
            and isinstance(value.get('uri'), str)
            and value['uri'].lower().startswith(('https://', 'http://', 'webcal://', 'webcals://'))
            and value.get('cache.enabled') is not True}


def user_preferences(path):
    if path.is_symlink():
        raise OSError('Thunderbird user.js is a symbolic link.')
    try:
        return path.read_bytes().decode('utf-8')
    except FileNotFoundError:
        return ''


def preference(key):
    return json.dumps(f'calendar.registry.{key}.cache.enabled')


def pending_preference(original, key):
    values = re.findall(r'user_pref\(\s*' + re.escape(preference(key))
                        + r'\s*,\s*(true|false)\s*\);', original)
    return bool(values and values[-1] == 'true')


def enable_offline_cache(home=None, identifiers=None, profile_id=None):
    """Explicit opt-in only. Thunderbird imports user.js on its next startup."""
    home = Path.home() if home is None else home
    selected = profile(home, profile_id)
    if selected is None:
        raise ValueError('Choose an available Thunderbird profile.')
    with (selected / '.poedeck-calendar.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        missing = uncached_calendars(calendars(selected))
        if identifiers is not None:
            missing = {key: value for key, value in missing.items() if key in identifiers}
        path = selected / 'user.js'
        original = user_preferences(path)
        additions = [f'user_pref({preference(key)}, true);' for key in sorted(missing)
                     if not pending_preference(original, key)]
        if not additions:
            return False
        if path.exists():
            backup = path.with_name('user.js.poedeck-backup-' + datetime.now().strftime('%Y%m%d%H%M%S%f'))
            shutil.copy2(path, backup)
            with backup.open('rb') as stream:
                os.fsync(stream.fileno())
        updated = original + ('\n' if original and not original.endswith('\n') else '')
        updated += '// PoeDeck: retain remote calendar events for the local agenda.\n' + '\n'.join(additions) + '\n'
        descriptor, temporary = tempfile.mkstemp(prefix='.poedeck-user-', dir=selected)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                if path.exists():
                    os.fchmod(stream.fileno(), path.stat().st_mode & 0o777)
                stream.write(updated.encode('utf-8'))
                stream.flush()
                os.fsync(stream.fileno())
            if user_preferences(path) != original:
                raise OSError('Thunderbird user.js changed during setup.')
            os.replace(temporary, path)
            directory = os.open(selected, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return True


def command_json(argv):
    result = subprocess.run(argv, capture_output=True, check=True, text=True, timeout=2)
    return json.loads(result.stdout)


def profile_owner(selected):
    lock = str(selected / '.parentlock')
    rows = command_json(['lslocks', '--json', '--notruncate', '--output', 'PID,PATH']).get('locks', [])
    owners = {row['pid'] for row in rows if row.get('path') == lock and type(row.get('pid')) is int}
    if len(owners) > 1:
        raise ValueError('Ambiguous Thunderbird profile lock.')
    return next(iter(owners), None)


def request_thunderbird_close(owner):
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        return False
    windows = [window for window in command_json(['hyprctl', 'clients', '-j'])
               if window.get('pid') == owner]
    if len(windows) != 1 or windows[0].get('class', '').lower() not in (
            'thunderbird', 'org.mozilla.thunderbird'):
        return False
    address = windows[0].get('address', '')
    if not re.fullmatch(r'0x[0-9a-fA-F]+', address):
        return False
    # Pass an actual window object. A missing or string target can close the
    # focused window on some Hyprland versions.
    expression = (f'for _, window in ipairs(hl.get_windows()) do '
                  f'if tostring(window.address):gsub("^0x", "") == "{address[2:]}" then '
                  'hl.dispatch(hl.dsp.window.close(window)); break end end')
    result = subprocess.run(['hyprctl', 'eval', expression], capture_output=True, text=True, timeout=2)
    return result.returncode == 0 and result.stdout.strip() == 'ok'


def restart_thunderbird(selected):
    home = Path.home()
    binary = Path('/usr/bin/thunderbird')
    if not (os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY')):
        return False
    if not binary.is_file() or not any(selected.is_relative_to(root) for root in (
            home / '.thunderbird', home / '.config/thunderbird')):
        return False
    owner = profile_owner(selected)
    if owner is not None:
        if not request_thunderbird_close(owner):
            return False
        deadline = time.monotonic() + 10
        while (current := profile_owner(selected)) is not None:
            if current != owner or time.monotonic() >= deadline:
                return False
            time.sleep(.25)
    subprocess.Popen([str(binary), '--profile', str(selected), '--new-instance', '-calendar'],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return True


def thunderbird_installed(home):
    if shutil.which('thunderbird'):
        return True
    # Native desktop entries and Flatpak installations need not expose a binary.
    data = Path(os.environ.get('XDG_DATA_HOME', home / '.local/share'))
    locations = [data / 'applications', data / 'flatpak/exports/share/applications',
                 Path('/var/lib/flatpak/exports/share/applications')]
    locations += [Path(item) / 'applications' for item in
                  os.environ.get('XDG_DATA_DIRS', '/usr/local/share:/usr/share').split(':') if item]
    return any((root / name).is_file() for root in locations
               for name in ('thunderbird.desktop', 'org.mozilla.Thunderbird.desktop'))


def cache_setup(selected, enabled, observed):
    missing = uncached_calendars(enabled)
    try:
        original = user_preferences(selected / 'user.js')
    except (OSError, UnicodeError):
        return {'setup_error': 'Thunderbird preferences cannot be read in this profile.'}
    pending = {key for key in missing if pending_preference(original, key)}
    opted_in = {key for key in enabled if pending_preference(original, key)}
    if pending & observed:
        # Thunderbird can apply user.js in memory before flushing prefs.js.
        # A newer cache containing this calendar is evidence of usable data.
        try:
            consent_time = (selected / 'user.js').stat().st_mtime_ns
            cache = selected / 'calendar-data/cache.sqlite'
            timestamps = []
            for path in (cache, cache.with_name('cache.sqlite-wal')):
                try:
                    timestamps.append(path.stat().st_mtime_ns)
                except FileNotFoundError:
                    continue
            if timestamps and max(timestamps) >= consent_time:
                pending -= observed
        except OSError:
            pass
    result = {'needs_offline': any(not pending_preference(original, key) for key in missing)}
    if pending:
        result['setup_pending'] = 'Restart Thunderbird to sync'
    elif opted_in - observed:
        result['setup_pending'] = 'Waiting for Thunderbird to sync its calendar cache'
    return result


def month_bounds(now):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start, (start + timedelta(days=32)).replace(day=1)


def reading(home=None, now=None, selected_date=None, profile_id=None, *, details=False, include_month=False):
    home = Path.home() if home is None else home
    local = local_zone()
    now = datetime.now(local) if now is None else now.astimezone(local)
    window = None
    if selected_date is not None:
        lower = datetime.combine(selected_date, datetime.min.time(), tzinfo=local)
        window = (lower, lower + timedelta(days=1))
    elif include_month:
        first, last = month_bounds(now)
        window = (first, max(last, now + timedelta(days=14)))
    selected = profile(home, profile_id)
    enabled = calendars(selected) if selected else {}
    choices = profiles(home) if selected is None else {}
    if choices and (profile_id or len(choices) > 1):
        return {'connected': False, 'available': True, 'status': 'Choose a Thunderbird profile',
                'profiles': [{'id': key, 'label': label} for key, (_, label) in choices.items()], 'events': []}
    if not enabled:
        installed = thunderbird_installed(home)
        return {'connected': False, 'available': installed,
                'status': ('No Thunderbird calendars connected' if installed else
                           'Thunderbird is not installed'), 'events': []}
    if not profile_id:
        profile_id = next(key for key, (path, _) in profiles(home).items() if path == selected)
    source_ids = {identifier: f'thunderbird:{profile_id}:{identifier}' for identifier in enabled}
    values, partial, observed = {}, False, set()
    for filename in ('local.sqlite', 'cache.sqlite'):
        path = selected / 'calendar-data' / filename
        if not path.is_file():
            continue
        try:
            events, failed = database_events(path, enabled, now, local, window,
                                             observed if filename == 'cache.sqlite' else None)
            partial = partial or failed
            for event in events:
                values[event['key']] = event
        except (OSError, sqlite3.Error):
            partial = True
    events = sorted(values.values(), key=lambda event: event['sort'])
    if selected_date is None and not details: events = events[:8]
    status = 'Thunderbird · next 14 days' if events else 'No cached events · next 14 days'
    if selected_date is not None:
        status = 'Thunderbird · ' + selected_date.strftime('%a %d %b %Y') if events else 'No cached events for this day'
    setup = cache_setup(selected, enabled, observed)
    if setup.get('needs_offline'):
        status = 'Remote calendar events need Thunderbird offline support'
    if partial:
        status = 'Some Thunderbird calendar data is unavailable'
    if details:
        return {'connected': True, 'available': True, 'status': status, 'partial': partial, **setup,
                'profile_id': profile_id,
                'sources': [{'id': source_ids[key], 'label': value.get('name') or 'Calendar',
                             'provider': 'Thunderbird'} for key, value in enabled.items()],
                'events': [{**event, 'source_id': source_ids[event['calendar_id']]} for event in events]}
    return {'connected': True, 'available': True, 'status': status, **setup,
            'events': [{key: event[key] for key in ('when', 'title', 'calendar')} for event in events]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--enable-offline-cache', action='store_true',
                        help='opt in to remote calendar caching on the next Thunderbird restart')
    parser.add_argument('--profile')
    parser.add_argument('--restart-thunderbird', action='store_true')
    parser.add_argument('--include-month', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--details', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--now', type=datetime.fromisoformat, help=argparse.SUPPRESS)
    parser.add_argument('--date', type=lambda value: datetime.strptime(value, '%Y-%m-%d').date(),
                        help='show all cached events overlapping this local date')
    args = parser.parse_args()
    try:
        def timeout(signum, frame):
            raise TimeoutError('Calendar operation exceeded its time budget')
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(20 if args.restart_thunderbird else 4)
        if args.enable_offline_cache:
            enable_offline_cache(profile_id=args.profile)
        if args.restart_thunderbird:
            selected = profile(Path.home(), args.profile)
            if selected is None or not any(pending_preference(user_preferences(selected / 'user.js'), key)
                                           for key in calendars(selected)):
                raise ValueError('No Thunderbird offline preference has been enabled for this profile.')
            try:
                started = restart_thunderbird(selected)
            except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
                started = False
            print(json.dumps({'accepted': True, 'relaunch_requested': started,
                              'restart_needed': not started}))
        elif args.enable_offline_cache:
            print(json.dumps({'accepted': True}))
        else:
            print(json.dumps(reading(now=args.now, selected_date=args.date, profile_id=args.profile, details=args.details,
                                     include_month=args.include_month)))
    except (OSError, ValueError, sqlite3.Error, TimeoutError):
        if args.enable_offline_cache or args.restart_thunderbird:
            print(json.dumps({'setup_error': 'Could not enable Thunderbird offline support in this profile.'}))
        else:
            print(json.dumps({'connected': False, 'status': 'Thunderbird calendar is temporarily unavailable', 'partial': True, 'events': []}))
