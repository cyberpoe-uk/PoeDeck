"""Read-only Thunderbird calendar selection, cached events and recurrence."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dashboard_calendar', ROOT / 'shared/thunderbird-calendar.py')
calendar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(calendar)
UTC = timezone.utc
NOW = datetime(2026, 11, 1, 8, tzinfo=UTC)


class ThunderbirdCalendar(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        root = self.home / '.thunderbird'
        root.mkdir()
        (root / 'profiles.ini').write_text('[InstallExample]\nDefault=chosen\n\n[Profile0]\nPath=other\nIsRelative=1\nDefault=1\n')
        self.profile = root / 'chosen'
        self.profile.mkdir()
        (self.profile / 'prefs.js').write_text(
            'user_pref("calendar.registry.work.type", "caldav");\n'
            'user_pref("calendar.registry.work.name", "Work");\n'
            'user_pref("calendar.registry.work.uri", "https://example.invalid/cal");\n'
            'user_pref("calendar.registry.work.cache.enabled", true);\n')
        (self.profile / 'calendar-data').mkdir()
        self.database = self.profile / 'calendar-data/cache.sqlite'
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executescript('''CREATE TABLE cal_events (
                cal_id TEXT, id TEXT, title TEXT, flags INTEGER, event_start INTEGER,
                event_end INTEGER, event_start_tz TEXT, event_end_tz TEXT,
                recurrence_id INTEGER, recurrence_id_tz TEXT, ical_status TEXT, offline_journal INTEGER);
                CREATE TABLE cal_recurrence (cal_id TEXT, item_id TEXT, icalString TEXT);''')

    def event(self, start, end=None, **extra):
        value = {'cal_id': 'work', 'id': 'event', 'title': 'Planning', 'flags': 0,
                 'event_start': int(start.timestamp() * 1_000_000),
                 'event_end': int((end or start.replace(hour=start.hour + 1)).timestamp() * 1_000_000),
                 'event_start_tz': 'UTC', 'event_end_tz': 'UTC',
                 'recurrence_id': None, 'recurrence_id_tz': 'UTC', 'ical_status': 'CONFIRMED', 'offline_journal': None}
        value.update(extra)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute('INSERT INTO cal_events (' + ','.join(value) + ') VALUES (' + ','.join('?' for _ in value) + ')', tuple(value.values()))

    def recurrence(self, text):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute('INSERT INTO cal_recurrence VALUES (?,?,?)', ('work', 'event', text))

    def read(self, now=NOW, tz=UTC):
        with patch.object(calendar, 'local_zone', return_value=tz):
            return calendar.reading(self.home, now)

    def test_missing_thunderbird_and_unconfigured_calendars_are_distinct(self):
        (self.profile / 'prefs.js').write_text('')
        for installed, expected in ((False, 'Thunderbird is not installed'),
                                    (True, 'No Thunderbird calendars connected')):
            with self.subTest(installed=installed), \
                 patch.object(calendar, 'thunderbird_installed', return_value=installed):
                result = self.read()
                self.assertEqual(result['status'], expected)
                self.assertEqual(result['available'], installed)
                self.assertEqual(result['events'], [])

    def test_selected_past_day_includes_finished_events_and_excludes_neighbors(self):
        day=NOW.date()-timedelta(days=4)
        start=datetime.combine(day,datetime.min.time(),tzinfo=UTC)
        self.event(start+timedelta(hours=9),id='chosen',title='Chosen day')
        self.event(start-timedelta(hours=3),end=start,id='ends-at-boundary',title='Previous day')
        self.event(start+timedelta(days=1),id='next',title='Next day')
        with patch.object(calendar,'local_zone',return_value=UTC):
            result=calendar.reading(self.home,NOW,selected_date=day)
        self.assertEqual([e['title'] for e in result['events']],['Chosen day'])

    def test_selected_day_is_not_limited_to_upcoming_eight_events(self):
        day=NOW.date()+timedelta(days=24)
        start=datetime.combine(day,datetime.min.time(),tzinfo=UTC)
        for hour in range(10):self.event(start+timedelta(hours=hour),id=str(hour))
        with patch.object(calendar,'local_zone',return_value=UTC):
            result=calendar.reading(self.home,NOW,selected_date=day)
        self.assertEqual(len(result['events']),10)
        self.assertEqual(self.read()['events'],[])

    def test_selected_day_includes_overnight_and_recurring_occurrences(self):
        day=NOW.date()+timedelta(days=20)
        start=datetime.combine(day,datetime.min.time(),tzinfo=UTC)
        self.event(start-timedelta(hours=1),end=start+timedelta(hours=1),id='overnight',title='Overnight')
        self.event(NOW.replace(hour=10),title='Daily',flags=16)
        self.recurrence('RRULE:FREQ=DAILY;COUNT=30')
        with patch.object(calendar,'local_zone',return_value=UTC):
            result=calendar.reading(self.home,NOW,selected_date=day)
        self.assertEqual([e['title'] for e in result['events']],['Overnight','Daily'])

    def test_install_default_profile_wins_over_legacy_profile_default(self):
        self.assertEqual(calendar.profile(self.home), self.profile)

    def test_no_profile_or_calendar_configuration_stays_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(calendar.reading(Path(tmp), NOW)['connected'])
            self.assertEqual(list(Path(tmp).iterdir()), [])
        (self.profile / 'prefs.js').write_text('')
        self.assertEqual(self.read()['events'], [])
        self.assertFalse(self.read()['connected'])

    def test_upcoming_window_is_fourteen_days_not_the_entire_month(self):
        self.event(NOW+timedelta(days=13),id='within',title='Within window')
        self.event(NOW+timedelta(days=14),id='boundary',title='At boundary')
        self.event(NOW+timedelta(days=20),id='later',title='Later this month')
        data=self.read()
        self.assertEqual([event['title'] for event in data['events']],['Within window'])
        self.assertIn('14 days',data['status'])

    def test_upcoming_events_are_read_without_changing_the_database(self):
        self.event(NOW.replace(hour=10))
        before = self.database.read_bytes()
        result = self.read()
        self.assertEqual(result['events'], [{'when': 'Today · 10:00', 'title': 'Planning', 'calendar': 'Work'}])
        self.assertEqual(self.database.read_bytes(), before)

    def test_cancelled_disabled_and_removed_calendars_do_not_appear(self):
        self.event(NOW.replace(hour=10), ical_status='CANCELLED')
        self.event(NOW.replace(hour=11), id='removed', cal_id='removed')
        self.assertEqual(self.read()['events'], [])
        with (self.profile / 'prefs.js').open('a') as stream:
            stream.write('user_pref("calendar.registry.work.disabled", true);\n')
        self.assertFalse(self.read()['connected'])

    def test_recurring_events_obey_count_exclusions_and_moved_occurrences(self):
        start = NOW.replace(hour=10)
        self.event(start, flags=16)
        self.recurrence('RRULE:FREQ=DAILY;COUNT=4')
        self.recurrence('EXDATE:20261103T100000Z')
        original = datetime(2026, 11, 2, 10, tzinfo=UTC)
        self.event(original.replace(hour=12), title='Moved planning', recurrence_id=int(original.timestamp() * 1_000_000))
        result = self.read()['events']
        self.assertEqual(len(result), 3)
        self.assertEqual([item['title'] for item in result], ['Planning', 'Moved planning', 'Planning'])
        self.assertIn('12:00', result[1]['when'])

    def test_all_day_events_keep_their_calendar_date(self):
        self.event(NOW.replace(hour=0), datetime(2026, 11, 2, tzinfo=UTC), flags=8)
        self.assertEqual(self.read()['events'][0]['when'], 'Today · All day')

    def test_weekly_recurrence_preserves_wall_time_across_dst(self):
        london = ZoneInfo('Europe/London')
        start = datetime(2026, 10, 18, 9, tzinfo=london)
        self.event(start, flags=16, event_start_tz='Europe/London', event_end_tz='Europe/London')
        self.recurrence('RRULE:FREQ=WEEKLY;COUNT=2;BYDAY=SU')
        result = self.read(datetime(2026, 10, 24, 8, tzinfo=UTC), london)['events']
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['when'], 'Sun 25 Oct · 09:00')

    def test_missing_offline_cache_and_corrupt_database_are_nonfatal(self):
        self.database.unlink()
        self.assertEqual(self.read()['events'], [])
        self.database.write_bytes(b'not a database')
        self.assertIn('unavailable', self.read()['status'])

    def test_exclusive_wal_database_includes_uncheckpointed_events(self):
        self.event(NOW.replace(hour=10))
        with closing(sqlite3.connect(self.database, isolation_level=None)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('PRAGMA locking_mode=EXCLUSIVE')
            writer.execute('BEGIN EXCLUSIVE')
            writer.execute("UPDATE cal_events SET title='Committed in WAL'")
            writer.execute('COMMIT')
            wal = Path(str(self.database) + '-wal')
            self.assertGreater(wal.stat().st_size, 0)
            before = (self.database.read_bytes(), wal.read_bytes())
            result = self.read()
            self.assertEqual(result['events'][0]['title'], 'Committed in WAL')
            self.assertEqual(before, (self.database.read_bytes(), wal.read_bytes()))

    def test_exclusive_rollback_transaction_never_displays_uncommitted_edits(self):
        self.event(NOW.replace(hour=10))
        with closing(sqlite3.connect(self.database)) as writer:
            writer.execute('PRAGMA locking_mode=EXCLUSIVE')
            writer.execute('BEGIN EXCLUSIVE')
            writer.execute("UPDATE cal_events SET title='Uncommitted edit'")
            result = self.read()
            self.assertEqual(result['events'][0]['title'], 'Planning')
            writer.rollback()

    def test_uncached_remote_calendar_has_actionable_status(self):
        with (self.profile / 'prefs.js').open('a') as stream:
            stream.write('user_pref("calendar.registry.work.cache.enabled", false);\n')
        self.assertIn('offline support', self.read()['status'])

    def test_enabling_cache_is_explicit_targeted_and_idempotent(self):
        prefs = self.profile / 'prefs.js'
        with prefs.open('a') as stream:
            stream.write('user_pref("calendar.registry.work.cache.enabled", false);\n'
                         'user_pref("calendar.registry.local.type", "storage");\n'
                         'user_pref("calendar.registry.disabled.type", "caldav");\n'
                         'user_pref("calendar.registry.disabled.disabled", true);\n')
        user = self.profile / 'user.js'
        original = 'user_pref("unrelated.preference", 42);\n'
        user.write_text(original)
        before = prefs.read_bytes()
        self.read()  # Normal polls must never alter settings.
        self.assertEqual(user.read_text(), original)
        self.assertTrue(calendar.enable_offline_cache(self.home))
        self.assertTrue(user.read_text().startswith(original))
        self.assertIn('calendar.registry.work.cache.enabled", true', user.read_text())
        self.assertNotIn('calendar.registry.local', user.read_text())
        self.assertNotIn('calendar.registry.disabled', user.read_text())
        self.assertFalse(calendar.enable_offline_cache(self.home))
        self.assertEqual(len(list(self.profile.glob('user.js.poedeck-backup-*'))), 1)
        self.assertEqual(prefs.read_bytes(), before)

    def uncached(self):
        with (self.profile / 'prefs.js').open('a') as stream:
            stream.write('user_pref("calendar.registry.work.cache.enabled", false);\n')

    def test_setup_pending_until_restart_and_cache_is_readable(self):
        self.uncached()
        self.assertTrue(self.read()['needs_offline'])
        self.assertTrue(calendar.enable_offline_cache(self.home))
        self.assertEqual(self.read()['setup_pending'], 'Restart Thunderbird to sync')
        with (self.profile / 'prefs.js').open('a') as stream:
            stream.write('user_pref("calendar.registry.work.cache.enabled", true);\n')
        self.assertIn('Waiting for Thunderbird', self.read()['setup_pending'])
        self.event(NOW.replace(hour=10))
        self.assertNotIn('setup_pending', self.read())
        self.assertEqual(self.read()['events'][0]['title'], 'Planning')

    def test_a_new_readable_cache_can_precede_the_prefs_js_flush(self):
        self.uncached()
        self.assertTrue(calendar.enable_offline_cache(self.home))
        self.assertEqual(self.read()['setup_pending'], 'Restart Thunderbird to sync')
        self.event(NOW.replace(hour=10))
        self.assertNotIn('setup_pending', self.read())
        self.assertFalse(self.read()['needs_offline'])

    def test_empty_caldav_calendar_with_cached_properties_clears_pending(self):
        self.uncached()
        self.assertTrue(calendar.enable_offline_cache(self.home))
        with (self.profile / 'prefs.js').open('a') as stream:
            stream.write('user_pref("calendar.registry.work.cache.enabled", true);\n')
        self.assertIn('setup_pending', self.read())
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('CREATE TABLE cal_metadata (cal_id TEXT, item_id TEXT, value TEXT)')
            db.execute('INSERT INTO cal_metadata VALUES (?, ?, ?)', ('work', 'calendar-properties', '{}'))
        result = self.read()
        self.assertNotIn('setup_pending', result)
        self.assertEqual(result['events'], [])

    def test_pending_setup_observes_an_exclusively_locked_cache_snapshot(self):
        self.uncached()
        self.assertTrue(calendar.enable_offline_cache(self.home))
        with (self.profile / 'prefs.js').open('a') as stream:
            stream.write('user_pref("calendar.registry.work.cache.enabled", true);\n')
        self.event(NOW.replace(hour=10))
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('PRAGMA locking_mode=EXCLUSIVE')
            db.execute('BEGIN EXCLUSIVE')
            self.assertNotIn('setup_pending', self.read())
            db.rollback()

    def test_ambiguous_profile_requires_an_explicit_selection(self):
        other = self.profile.parent / 'other'
        other.mkdir()
        (other / 'prefs.js').write_bytes((self.profile / 'prefs.js').read_bytes())
        self.uncached()
        result = self.read()
        self.assertEqual(len(result['profiles']), 2)
        with self.assertRaises(ValueError):
            calendar.enable_offline_cache(self.home)
        self.assertFalse((self.profile / 'user.js').exists())
        identifier = next(item['id'] for item in result['profiles'] if item['label'] == 'chosen')
        self.assertTrue(calendar.enable_offline_cache(self.home, profile_id=identifier))
        self.assertFalse((other / 'user.js').exists())

    def test_symlinked_preferences_are_not_edited(self):
        self.uncached()
        external = self.home / 'external.js'
        external.write_text('user_pref("unrelated", true);\n')
        (self.profile / 'user.js').symlink_to(external)
        with self.assertRaises(OSError):
            calendar.enable_offline_cache(self.home)
        self.assertEqual(external.read_text(), 'user_pref("unrelated", true);\n')

    def test_restart_waits_for_the_identified_profile_to_close(self):
        with patch.dict(calendar.os.environ, {'DISPLAY': ':1'}), \
             patch.object(calendar.Path, 'home', return_value=self.home), \
             patch.object(calendar.Path, 'is_file', return_value=True), \
             patch.object(calendar, 'profile_owner', side_effect=[4321, 4321, None]) as owner, \
             patch.object(calendar, 'request_thunderbird_close', return_value=True) as close, \
             patch.object(calendar.subprocess, 'Popen') as launch:
            self.assertTrue(calendar.restart_thunderbird(self.profile))
        close.assert_called_once_with(4321)
        self.assertEqual(owner.call_count, 3)
        self.assertEqual(launch.call_args.args[0][1:], ['--profile', str(self.profile), '--new-instance', '-calendar'])

    def test_ambiguous_windows_are_left_open(self):
        with patch.dict(calendar.os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': 'fixture'}), \
             patch.object(calendar, 'command_json', return_value=[{'pid': 42}, {'pid': 42}]), \
             patch.object(calendar.subprocess, 'run') as dispatch:
            self.assertFalse(calendar.request_thunderbird_close(42))
        dispatch.assert_not_called()

    def test_monthly_ordinal_rules_use_the_bundled_recurrence_engine(self):
        start = datetime(2026, 10, 5, 9, tzinfo=UTC)
        self.event(start, flags=16)
        self.recurrence('RRULE:FREQ=MONTHLY;BYDAY=1MO;COUNT=3')
        self.assertEqual(self.read()['events'][0]['when'], 'Mon 02 Nov · 09:00')


if __name__ == '__main__':
    unittest.main()
