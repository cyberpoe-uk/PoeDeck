"""Calendar combinations use only configured, disposable fixture sources."""
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_dashboard_calendar

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('calendar_sources', ROOT / 'shared/calendar-sources.py')
sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sources)
NOW = datetime(2026, 11, 1, 8, tzinfo=timezone.utc)


def event(*lines):
    return '\n'.join(('BEGIN:VEVENT', *lines, 'END:VEVENT'))


class CalendarSources(unittest.TestCase):
    def setUp(self):
        fixture = test_dashboard_calendar.ThunderbirdCalendar()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.root = fixture.home / 'poedeck'
        (self.root / 'state').mkdir(parents=True)
        self.calendar = fixture.home / 'Test.ics'
        self.environment = patch.dict(os.environ, {'HOME': str(fixture.home), 'TZ': 'UTC'})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def configure(self, contents, disabled=()):
        text = '\n'.join(('BEGIN:VCALENDAR', 'VERSION:2.0', *contents, 'END:VCALENDAR'))
        self.calendar.write_text(text)
        (self.root / 'state/calendar-sources.json').write_text(json.dumps({
            'files': [str(self.calendar)], 'disabled': list(disabled), 'custom': 'preserved'}))
        return text

    def test_combines_two_real_fixture_providers_by_uid_and_occurrence(self):
        self.fixture.event(NOW.replace(hour=10))
        ics = self.configure([
            event('UID:event', 'DTSTART:20261101T100000Z', 'DTEND:20261101T110000Z', 'SUMMARY:Duplicate'),
            event('UID:different', 'DTSTART:20261101T100000Z', 'DTEND:20261101T110000Z', 'SUMMARY:Planning'),
            event('UID:event', 'DTSTART:20261101T120000Z', 'DTEND:20261101T130000Z', 'SUMMARY:Different time'),
        ])
        for day in (None, NOW.date()):
            data = sources.collect(self.root, day, NOW)
            self.assertEqual(len(data['events']), 3, data)
            self.assertEqual(sorted(len(item['sources']) for item in data['events']), [1, 1, 2])
        self.assertEqual(self.calendar.read_text(), ics)

    def test_recurrence_all_day_and_time_zone_are_preserved(self):
        self.configure([
            event('UID:series', 'DTSTART;TZID=America/New_York:20261101T090000',
                  'DTEND;TZID=America/New_York:20261101T100000', 'RRULE:FREQ=DAILY;COUNT=3',
                  'SUMMARY:Series'),
            event('UID:series', 'RECURRENCE-ID;TZID=America/New_York:20261102T090000',
                  'DTSTART;TZID=America/New_York:20261102T100000',
                  'DTEND;TZID=America/New_York:20261102T110000', 'SUMMARY:Moved'),
            event('UID:allday', 'DTSTART;VALUE=DATE:20261102', 'SUMMARY:All-day'),
        ])
        agenda = sources.collect(self.root, now=NOW)['events']
        self.assertEqual([item['title'] for item in agenda], ['Series', 'All-day', 'Moved', 'Series'])
        self.assertEqual([item['when'] for item in agenda],
                         ['Today · 14:00', 'Mon 02 Nov · All day', 'Mon 02 Nov · 15:00', 'Tue 03 Nov · 14:00'])
        day = sources.collect(self.root, NOW.date().replace(day=2), NOW)['events']
        self.assertEqual([item['title'] for item in day], ['All-day', 'Moved'])

    def test_month_marks_past_and_late_events_without_expanding_the_agenda(self):
        now = datetime(2026, 12, 12, 8, tzinfo=timezone.utc)
        self.fixture.event(now.replace(day=2, hour=10))
        self.configure([
            event('UID:overlap', 'DTSTART;VALUE=DATE:20261130', 'DTEND;VALUE=DATE:20261203',
                  'SUMMARY:Month boundary'),
            event('UID:future', 'DTSTART:20261213T090000Z', 'SUMMARY:Upcoming'),
            event('UID:late', 'DTSTART:20261229T090000Z', 'SUMMARY:Outside the agenda'),
            event('UID:next', 'DTSTART:20270101T090000Z', 'SUMMARY:Next month'),
        ])
        data = sources.collect(self.root, now=now)
        self.assertEqual(data['event_days'], ['2026-12-01', '2026-12-02', '2026-12-13', '2026-12-29'])
        self.assertEqual([item['title'] for item in data['events']], ['Upcoming'])
        chosen = sources.collect(self.root, now.date().replace(day=29), now)
        self.assertEqual([item['title'] for item in chosen['events']], ['Outside the agenda'])

    def test_disabling_and_missing_file_leave_other_sources_readable(self):
        self.fixture.event(NOW.replace(hour=10))
        content = [event('UID:other', 'DTSTART:20261101T090000Z', 'SUMMARY:Other')]
        self.configure(content)
        data = sources.collect(self.root, now=NOW)
        file = next(item for item in data['sources'] if item['provider'] == 'Local file')
        self.configure(content, disabled=[file['id']])
        self.calendar.unlink()
        data = sources.collect(self.root, now=NOW)
        self.assertEqual([item['title'] for item in data['events']], ['Planning'])
        self.assertFalse(next(item for item in data['sources'] if item['id'] == file['id'])['enabled'])
        self.assertEqual(data['event_days'], [NOW.date().isoformat()])
        self.assertNotIn('unavailable', data['status'])
        self.configure(content)
        self.calendar.unlink()
        data = sources.collect(self.root, now=NOW)
        self.assertEqual([item['title'] for item in data['events']], ['Planning'])
        self.assertIn('unavailable', data['status'])

    def test_failed_evolution_calendar_does_not_hide_another_source(self):
        self.fixture.event(NOW.replace(hour=10))
        actual_worker = sources.worker

        def worker(script, args):
            if args == ['--worker', 'evolution-list']:
                return {'sources': [{'id': 'evolution:locked', 'label': 'Locked', 'provider': 'Evolution'}]}
            if args[:2] == ['--worker', 'evolution']:
                return {'partial': True}
            return actual_worker(script, args)

        with patch.object(sources, 'worker', side_effect=worker):
            data = sources.collect(self.root, now=NOW)
        self.assertEqual([item['title'] for item in data['events']], ['Planning'])
        self.assertIn('unavailable', data['status'])

    def test_evolution_adapter_lists_enabled_calendars_and_reads_occurrences(self):
        api_source = Mock()
        api_source.get_uid.return_value = 'fixture'
        api_source.get_display_name.return_value = 'Work'
        registry = Mock()
        registry.list_enabled.return_value = [api_source]
        registry.ref_source.return_value = api_source
        registry.check_enabled.return_value = True
        text = event('UID:eds-series', 'RECURRENCE-ID:20261101T090000Z',
                     'DTSTART:20261101T100000Z', 'DTEND:20261101T110000Z', 'SUMMARY:Moved')
        client = Mock()
        client.get_object_list_sync.return_value = True, [SimpleNamespace(as_ical_string=lambda: text)]
        ecal = SimpleNamespace(Client=Mock(), ClientSourceType=SimpleNamespace(EVENTS=0))
        ecal.Client.connect_sync.return_value = client
        data_server = SimpleNamespace(SourceRegistry=Mock(), SOURCE_EXTENSION_CALENDAR='Calendar')
        data_server.SourceRegistry.new_sync.return_value = registry
        with patch.dict(sys.modules, {'gi': SimpleNamespace(require_version=Mock()),
                                      'gi.repository': SimpleNamespace(ECal=ecal, EDataServer=data_server)}):
            listing = sources.evolution()
            payload = sources.evolution('fixture', NOW, NOW.date())
        registry.list_enabled.assert_called_once_with('Calendar')
        client.get_object_list_sync.assert_called_once_with('#t', None)
        self.assertEqual(listing['sources'][0]['id'], 'evolution:fixture')
        self.assertEqual(payload['events'][0]['recurrence'], '2026-11-01T09:00:00+00:00')

    def test_equal_times_do_not_merge_distinct_recurrence_ids(self):
        common = {'uid': 'uid', 'start': '2026-11-01T10:00:00+00:00', 'end': '2026-11-01T11:00:00+00:00',
                  'all_day': False, 'sort': 1, 'when': 'Today · 10:00', 'title': 'Recurring'}
        first = {**common, 'source_id': 'tb', 'recurrence': '2026-11-01T09:00:00+00:00'}
        duplicate = {**first, 'source_id': 'eds'}
        distinct = {**duplicate, 'recurrence': '2026-11-01T08:00:00+00:00'}
        enabled = [{'id': 'tb', 'provider': 'Thunderbird', 'label': 'Work', 'enabled': True},
                   {'id': 'eds', 'provider': 'Evolution', 'label': 'Work', 'enabled': True}]
        rows = sources.combined_events(enabled, [{'events': [first, duplicate, distinct]}], None)
        self.assertEqual([len(item['sources']) for item in rows], [2, 1])

    def test_worker_timeout_is_partial_without_leaking_output(self):
        helper = self.root / 'slow.py'
        helper.write_text('import time\nprint("PRIVATE", flush=True)\ntime.sleep(60)\n')
        with patch.object(sources, 'PROVIDER_TIMEOUT', .15):
            self.assertEqual(sources.worker(helper, []), {'partial': True})


if __name__ == '__main__':
    unittest.main()
