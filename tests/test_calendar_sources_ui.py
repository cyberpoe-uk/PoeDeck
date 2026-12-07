"""Exercise the inline opt-in with a real helper and a disposable GTK card."""
import importlib
import os
from pathlib import Path
import shutil
import sys
import time
import unittest
from unittest.mock import patch

import test_dashboard_calendar


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'assets/scripts'))


@unittest.skipUnless(os.environ.get('POEDECK_GUI_TEST') == '1', 'Requires an isolated GTK display')
class CalendarCard(unittest.TestCase):
    def test_one_click_writes_consent_then_shows_restart_pending(self):
        fixture = test_dashboard_calendar.ThunderbirdCalendar()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.uncached()
        env = patch.dict(os.environ, {'HOME': str(fixture.home), 'TZ': 'UTC'})
        env.start()
        self.addCleanup(env.stop)
        native = importlib.import_module('dashboard_native')
        root = fixture.home / 'poedeck'
        scripts = root / 'scripts'
        scripts.mkdir(parents=True)
        for filename in ('thunderbird-calendar.py', 'calendar-sources.py'):
            shutil.copy2(ROOT / 'shared' / filename, scripts)
        shutil.copytree(ROOT / 'shared/calendar-vendor', scripts / 'calendar-vendor')
        settings = native.Settings(root)
        settings.profile['visible'] = ['calendar']
        settings.save()
        with patch.object(native.Engine, 'start'), patch.object(native.Dashboard, 'spawn_listener'), \
             patch.object(native.Dashboard, 'start_ipc'), patch.object(native.Dashboard, 'smoke_test', return_value=False):
            app = native.Dashboard(root, preview=True, smoke=True, size=(1200, 800))
        def close():
            with patch.object(native.Gtk, 'main_quit'):
                app.quit()
                app.window.destroy()
        self.addCleanup(close)
        card = app.cards['calendar']

        def load():
            app.samples['calendar'] = {'value': app.calendar_command('calendar-sources.py', [], 11)}
            card.render()

        def children(widget):
            yield widget
            if isinstance(widget, native.Gtk.Container):
                for child in widget.get_children():
                    yield from children(child)

        def widget_with_text(kind, text):
            return next((item for item in children(card.body)
                         if isinstance(item, kind) and item.get_label() == text), None)

        prefs = fixture.profile / 'prefs.js'
        original = prefs.read_bytes()
        load()
        button = widget_with_text(native.Gtk.Button, 'Enable Thunderbird offline support')
        self.assertIsNotNone(button)
        self.assertFalse((fixture.profile / 'user.js').exists())
        first = native.datetime.date.today().replace(day=1)
        app.samples['calendar']['value']['event_days'] = [first.isoformat()]
        card.render()
        dot = next(widget for widget in children(card.body)
                   if widget.get_style_context().has_class('calendar-event-dot'))
        self.assertTrue(dot.get_parent().get_overlay_pass_through(dot))
        cell = dot.get_parent().get_child()
        self.assertIn('Has events', cell.get_accessible().get_name())
        with patch.object(app, 'select_calendar_date') as select:
            cell.clicked()
        select.assert_called_once_with(first)
        button = widget_with_text(native.Gtk.Button, 'Enable Thunderbird offline support')
        with patch.object(app, 'refresh_card', side_effect=lambda key: load()), \
             patch.dict(os.environ, {'WAYLAND_DISPLAY': '', 'DISPLAY': ''}):
            button.clicked()
            deadline = time.monotonic() + 6
            while app.calendar_setup_busy and time.monotonic() < deadline:
                native.GLib.MainContext.default().iteration(False)
                time.sleep(.01)
        self.assertFalse(app.calendar_setup_busy)
        self.assertIsNotNone(widget_with_text(native.Gtk.Button, 'Restart Thunderbird to sync'))
        self.assertIsNone(widget_with_text(native.Gtk.Button, 'Enable Thunderbird offline support'))
        self.assertEqual(prefs.read_bytes(), original)
        self.assertIn('calendar.registry.work.cache.enabled', (fixture.profile / 'user.js').read_text())
