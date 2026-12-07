#!/usr/bin/python3
"""Read configured calendar providers in bounded workers and combine their agendas."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


SCRIPT = Path(__file__).resolve()
spec = importlib.util.spec_from_file_location('thunderbird_calendar', SCRIPT.with_name('thunderbird-calendar.py'))
thunderbird = importlib.util.module_from_spec(spec)
spec.loader.exec_module(thunderbird)
MAX_FILE_BYTES = 4 * 1024 * 1024
PROVIDER_TIMEOUT = 4.5


def settings(root):
    try:
        result = json.loads((root / 'state/calendar-sources.json').read_text())
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def read_file(path):
    if not path.is_absolute() or path.suffix.lower() != '.ics':
        raise ValueError('Choose a local .ics file')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Choose a regular calendar file')
        value = stream.read(MAX_FILE_BYTES + 1)
    if len(value) > MAX_FILE_BYTES:
        raise ValueError('Calendar file exceeds the size limit')
    return value.decode('utf-8-sig')


def parse_events(text):
    stack = []
    fields = None
    for line in re.sub(r'\r?\n[ \t]', '', text).splitlines():
        # Quoted parameter values can contain colons.
        match = re.match(r'^((?:"[^"]*"|[^":])*):(.*)$', line)
        if not match:
            continue
        header, value = match.groups()
        name = header.split(';', 1)[0].upper()
        if name == 'BEGIN':
            stack.append(value.upper())
            if stack[-1] == 'VEVENT':
                fields = defaultdict(list)
        elif name == 'END':
            if stack and stack.pop() == 'VEVENT' and fields is not None:
                yield fields
                fields = None
        elif fields is not None and stack[-1:] == ['VEVENT']:
            fields[name].append((header, value))


def ical_text(value):
    return re.sub(r'\\([nN,;\\])', lambda match: '\n' if match[1].lower() == 'n' else match[1], value)


def ical_datetime(field, local):
    header, value = field
    tzid = re.search(r'(?:^|;)TZID=(?:"([^"]+)"|([^;]+))', header, re.IGNORECASE)
    tz = ZoneInfo(tzid[1] or tzid[2]) if tzid and not value.endswith('Z') else local
    return thunderbird.ical_time(value, tz)


def duration(value):
    match = re.fullmatch(r'P(?:(\d+)W|(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)', value)
    if not match:
        raise ValueError('Unsupported iCalendar duration')
    weeks, days, hours, minutes, seconds = (int(unit or 0) for unit in match.groups())
    return timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def agenda_bounds(now, date, include_month=False):
    midnight = datetime.combine(date or now.date(), datetime.min.time(), tzinfo=now.tzinfo)
    if date:
        return midnight, midnight + timedelta(days=1)
    upper = now + timedelta(days=14)
    if include_month:
        first, last = thunderbird.month_bounds(now)
        return first, max(last, upper)
    return now, upper


def ical_events(texts, source_id, now, date, include_month=False):
    lower, upper = agenda_bounds(now, date, include_month)
    local = now.tzinfo
    components = [fields for text in texts for fields in parse_events(text)]
    detached, events = set(), []
    partial = False
    for fields in components:
        if fields['UID'] and fields['RECURRENCE-ID']:
            header, value = fields['RECURRENCE-ID'][0]
            try:
                original = ical_datetime((header, value), local)
                detached.add((fields['UID'][0][1], original.timestamp()))
            except (ValueError, OverflowError, ZoneInfoNotFoundError):
                partial = True
    for fields in components:
        if fields['STATUS'] and fields['STATUS'][0][1].upper() == 'CANCELLED':
            continue
        try:
            start_field = fields['DTSTART'][0]
            all_day = bool(re.fullmatch(r'\d{8}', start_field[1]))
            start = ical_datetime(start_field, local)
            length = timedelta(days=1) if all_day else timedelta()
            if fields['DTEND']:
                length = ical_datetime(fields['DTEND'][0], local) - start
            elif fields['DURATION']:
                length = duration(fields['DURATION'][0][1])
            raw_id = fields['UID'][0][1] if fields['UID'] else ''
            override = fields['RECURRENCE-ID']
            rules = [f'{header}:{value}' for name in ('RRULE', 'EXRULE') for header, value in fields[name]]
            for name in ('RDATE', 'EXDATE'):
                for header, values in fields[name]:
                    for value in values.split(','):
                        original = ical_datetime((header, value), start.tzinfo)
                        utc = original.astimezone(thunderbird.UTC).strftime('%Y%m%dT%H%M%SZ')
                        rules.append(f'{name}:{utc}')
            starts = thunderbird.occurrences(start, rules, lower - length, upper) if rules and not override else (start,)
            for occurrence in starts:
                if not override and (raw_id, occurrence.timestamp()) in detached:
                    continue
                end = occurrence + length
                if occurrence >= upper or end < lower or (end == lower and length):
                    continue
                displayed = occurrence.astimezone(local)
                when = 'Today' if displayed.date() == now.date() else displayed.strftime('%a %d %b')
                when += ' · All day' if all_day else displayed.strftime(' · %H:%M')
                identity = thunderbird.event_identity_time
                original = ical_datetime(override[0], local) if override else occurrence
                summary = fields['SUMMARY'][0][1] if fields['SUMMARY'] else 'Untitled event'
                events.append({'uid': raw_id, 'recurrence': identity(original, all_day) if rules or override else None,
                               'start': identity(occurrence, all_day), 'end': identity(end, all_day),
                               'all_day': all_day, 'sort': occurrence.timestamp(), 'when': when,
                               'title': ical_text(summary)[:1000], 'source_id': source_id})
        except (IndexError, ValueError, KeyError, OverflowError, ZoneInfoNotFoundError):
            partial = True
    return {'events': events, 'partial': partial}


def evolution(calendar_id=None, now=None, date=None, include_month=False):
    try:
        import gi
        gi.require_version('EDataServer', '1.2')
        gi.require_version('ECal', '2.0')
        from gi.repository import EDataServer, ECal
    except (ImportError, ValueError):
        return {'sources': []}
    registry = EDataServer.SourceRegistry.new_sync(None)
    extension = EDataServer.SOURCE_EXTENSION_CALENDAR
    if calendar_id is None:
        return {'sources': [{'id': 'evolution:' + source.get_uid(), 'label': source.get_display_name(),
                             'provider': 'Evolution'}
                            for source in registry.list_enabled(extension)]}
    source = registry.ref_source(calendar_id)
    if source is None or not source.has_extension(extension) or not registry.check_enabled(source):
        return {'partial': True}
    client = ECal.Client.connect_sync(source, ECal.ClientSourceType.EVENTS, 2, None)
    found, objects = client.get_object_list_sync('#t', None)
    if not found:
        return {'partial': True}
    result = ical_events((component.as_ical_string() for component in (objects or [])[:4000]),
                         'evolution:' + calendar_id, now, date, include_month)
    result['partial'] |= len(objects or []) > 4000
    return result


def worker(script, arguments):
    try:
        result = subprocess.run([sys.executable, str(script), *arguments], capture_output=True,
                                text=True, check=True, timeout=PROVIDER_TIMEOUT)
        payload = json.loads(result.stdout)
        if isinstance(payload, dict):
            return payload
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {'partial': True}


def combined_events(sources, batches, limit):
    by_id = {source['id']: source for source in sources if source['enabled']}
    identities = defaultdict(list)
    events = []
    for event in sorted((event for batch in batches for event in batch.get('events', [])),
                        key=lambda item: item['sort']):
        source = by_id.get(event['source_id'])
        if source is None:
            continue
        label = source['label'] + ' · ' + source['provider']
        identity = tuple(event.get(key) for key in ('uid', 'recurrence', 'start', 'end', 'all_day'))
        match = (next((pair for pair in identities[identity] if source['provider'] not in pair[1]), None)
                 if identity[0] and identity[2] else None)
        if match is not None:
            item, providers = match
            item['sources'].append(label)
            providers.add(source['provider'])
            continue
        item = {'when': event['when'], 'title': event['title'], 'sources': [label]}
        identities[identity].append((item, {source['provider']}))
        events.append(item)
    return events[:limit] if limit is not None else events


def month_agenda(sources, batches, now):
    first, last = thunderbird.month_bounds(now)
    enabled = {source['id'] for source in sources if source['enabled']}
    marked = set()
    upcoming = []
    for batch in batches:
        for event in batch.get('events', []):
            if event['source_id'] not in enabled:
                continue
            start, end = (datetime.fromisoformat(event[key]) for key in ('start', 'end'))
            if event['all_day']:
                start, end = (value.replace(tzinfo=now.tzinfo) for value in (start, end))
            else:
                start, end = (value.astimezone(now.tzinfo) for value in (start, end))
            if (start < now + timedelta(days=14)
                    and (end > now or start >= now)):
                upcoming.append(event)
            # End timestamps are exclusive. A zero-duration event still marks its start date.
            end_day = (end - timedelta(microseconds=1)).date() if end > start else start.date()
            day = max(start.date(), first.date())
            while day < last.date() and day <= end_day:
                marked.add(day.isoformat())
                day += timedelta(days=1)
    return [{'events': upcoming}], sorted(marked)


def collect(root, date=None, now=None):
    now = now or datetime.now(thunderbird.local_zone())
    config = settings(root)
    disabled = config.get('disabled', [])
    disabled = set(item for item in disabled if isinstance(item, str)) if isinstance(disabled, list) else set()
    files = config.get('files', [])
    files = list(dict.fromkeys(item for item in files if isinstance(item, str))) if isinstance(files, list) else []
    window = ['--now', now.isoformat()] + (['--date', date.isoformat()] if date else ['--include-month'])
    profile = config.get('profile')
    if profile is None:
        try:
            profile = json.loads((root / 'state/calendar-profile.json').read_text()).get('profile')
        except (OSError, ValueError, AttributeError):
            pass
    tb_args = ['--profile', profile] if isinstance(profile, str) and profile else []
    with ThreadPoolExecutor(max_workers=34) as pool:
        tb = pool.submit(worker, SCRIPT.with_name('thunderbird-calendar.py'), ['--details', *tb_args, *window])
        discovery = pool.submit(worker, SCRIPT, ['--worker', 'evolution-list'])
        sources = []
        reads = []
        for filename in files[:16]:
            source_id = 'ics:' + sha256(os.fsencode(filename)).hexdigest()
            sources.append({'id': source_id, 'label': Path(filename).name, 'provider': 'Local file'})
            if source_id not in disabled:
                reads.append(pool.submit(worker, SCRIPT, ['--worker', 'ics', '--target=' + filename, *window]))
        registry = discovery.result()
        for source in registry.get('sources', [])[:16]:
            sources.append(source)
            if source['id'] not in disabled:
                reads.append(pool.submit(worker, SCRIPT,
                                         ['--worker', 'evolution', '--target=' + source['id'].removeprefix('evolution:'), *window]))
        thunderbird_data = tb.result()
        sources.extend(thunderbird_data.get('sources', []))
        for source in sources:
            source['enabled'] = source['id'] not in disabled
        batches = [thunderbird_data, *(request.result() for request in reads)]
    marked = []
    if not date:
        batches_for_agenda, marked = month_agenda(sources, batches, now)
    else:
        batches_for_agenda = batches
    events = combined_events(sources, batches_for_agenda, None if date else 8)
    partial = (registry.get('partial') or any(batch.get('partial') for batch in batches)
               or len(files) > 16 or len(registry.get('sources', [])) > 16)
    status = (('No events for this day' if date else 'No events in the next 14 days') if sources
              else 'No readable calendar sources configured')
    if events:
        status = ''
    if partial:
        status = 'Some calendar sources are unavailable or incomplete'
    return {**{key: thunderbird_data[key] for key in ('profiles', 'profile_id', 'needs_offline', 'setup_pending', 'setup_error')
               if key in thunderbird_data}, 'sources': sources, 'status': status, 'events': events, 'event_days': marked,
            'available': thunderbird_data.get('available', False)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=SCRIPT.parents[1])
    parser.add_argument('--include-month', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--date', type=lambda value: datetime.fromisoformat(value).date())
    parser.add_argument('--now', type=datetime.fromisoformat, help=argparse.SUPPRESS)
    parser.add_argument('--worker', choices=['evolution-list', 'evolution', 'ics'], help=argparse.SUPPRESS)
    parser.add_argument('--target', help=argparse.SUPPRESS)
    args = parser.parse_args()
    now = args.now.astimezone(thunderbird.local_zone()) if args.now else datetime.now(thunderbird.local_zone())
    try:
        if args.worker == 'ics':
            source_id = 'ics:' + sha256(os.fsencode(args.target)).hexdigest()
            result = ical_events([read_file(Path(args.target))], source_id, now, args.date, args.include_month)
        elif args.worker:
            result = evolution(args.target, now, args.date, args.include_month)
        else:
            result = collect(args.root, args.date, now)
    except Exception:
        # Provider details can include private event text or server addresses.
        result = {'status': 'Calendar source temporarily unavailable', 'partial': True, 'events': []}
    print(json.dumps(result))


if __name__ == '__main__':
    main()
