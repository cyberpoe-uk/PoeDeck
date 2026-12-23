"""Prevent invisible dashboards and stale workspace state during IPC recovery."""
import contextlib
import importlib.util
import io
import os
import fcntl
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('workspace_state', ROOT / 'shared/workspace-state.py')
workspace = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workspace)


def monitor(identifier=7, name='eDP-1', active=1, focused=False, special=0, dpms=True):
    return {'id': identifier, 'name': name, 'focused': focused,
            'activeWorkspace': {'id': active, 'name': str(active)},
            'specialWorkspace': {'id': special, 'name': '' if special == 0 else 'scratchpad'},
            'dpmsStatus': dpms}


class MonitorVisibility(unittest.TestCase):
    def test_nonzero_monitor_ids_and_unfocused_home_are_visible(self):
        self.assertTrue(workspace.visible([monitor(identifier=42, focused=False)]))

    def test_monitor_selection_uses_array_index_or_connector_name(self):
        monitors = [monitor(identifier=8, name='DP-1', active=2), monitor(identifier=3)]
        self.assertFalse(workspace.visible(monitors, 0))
        self.assertTrue(workspace.visible(monitors, 1))
        self.assertTrue(workspace.visible(monitors, 'eDP-1'))
        self.assertFalse(workspace.visible(monitors, 'disconnected-monitor'))

    def test_other_workspaces_special_workspaces_and_dpms_are_hidden(self):
        self.assertFalse(workspace.visible([monitor(active=2)]))
        self.assertFalse(workspace.visible([monitor(special=-99)]))
        self.assertFalse(workspace.visible([monitor(dpms=False)]))

    def test_missing_special_workspace_is_not_treated_as_active(self):
        item = monitor()
        del item['specialWorkspace']
        self.assertTrue(workspace.visible([item]))

    def test_incomplete_monitor_data_is_unknown(self):
        for monitors in ([], None, [{}], [{'activeWorkspace': None}]):
            with self.subTest(monitors=monitors):
                self.assertIsNone(workspace.visible(monitors))


class ReturnHome(unittest.TestCase):
    def test_last_window_returns_to_home_without_requiring_focus_of_a_new_app(self):
        with patch.object(workspace.subprocess, 'run', side_effect=[
                subprocess.CompletedProcess([], 0, '[]'),
                subprocess.CompletedProcess([], 0, '{"id":2}'),
                subprocess.CompletedProcess([], 0, 'ok')]) as run:
            self.assertTrue(workspace.return_home_if_empty(Path('/unused')))
            self.assertIn('workspace="1"', run.call_args.args[0][-1])

    def test_other_workspace_windows_and_ipc_failure_do_not_move_the_user(self):
        with patch.object(workspace.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '[{"mapped":true}]')) as run:
            self.assertFalse(workspace.return_home_if_empty(Path('/unused')))
            self.assertEqual(run.call_count, 1)
        with patch.object(workspace.subprocess, 'run', side_effect=OSError):
            self.assertFalse(workspace.return_home_if_empty(Path('/unused')))

    def test_already_on_workspace_one_does_not_dispatch_again(self):
        with patch.object(workspace.subprocess, 'run', side_effect=[
                subprocess.CompletedProcess([], 0, '[]'),
                subprocess.CompletedProcess([], 0, '{"id":1}')]) as run:
            self.assertFalse(workspace.return_home_if_empty(Path('/unused')))
            self.assertEqual(run.call_count, 2)


class ObserverRecovery(unittest.TestCase):
    def test_unknown_readings_keep_last_confirmed_state(self):
        output = io.StringIO()
        with patch.object(workspace, 'query', side_effect=[None, False, None, True, None]), contextlib.redirect_stdout(output):
            observer = workspace.Observer(Path('/unused'))
            for _ in range(5):
                observer.refresh()
        self.assertEqual(output.getvalue().splitlines(), ['true', 'false', 'true'])

    def test_query_recovers_signature_missing_from_startup_environment(self):
        reading = subprocess.CompletedProcess([], 0, '[{"activeWorkspace":{"id":2}}]')
        with patch.object(workspace, 'hyprland_instance', return_value='live-instance'), \
             patch.object(workspace.subprocess, 'run', return_value=reading) as run, \
             patch.dict(os.environ, {'XDG_RUNTIME_DIR': '/fixture', 'WAYLAND_DISPLAY': 'wayland-1'}, clear=True):
            self.assertFalse(workspace.query(Path('/unused')))
        self.assertEqual(run.call_args.kwargs['env']['HYPRLAND_INSTANCE_SIGNATURE'], 'live-instance')

    def test_socket_failure_does_not_hide_a_visible_dashboard(self):
        connection = MagicMock()
        connection.connect.side_effect = OSError('event socket not ready')
        manager = MagicMock()
        manager.__enter__.return_value = connection
        output = io.StringIO()
        with patch.dict(os.environ, {'XDG_RUNTIME_DIR': '/unused', 'HYPRLAND_INSTANCE_SIGNATURE': 'fixture'}), \
                patch.object(workspace, 'query', return_value=True), \
                patch.object(workspace.socket, 'socket', return_value=manager), \
                patch.object(workspace.time, 'sleep', side_effect=KeyboardInterrupt), contextlib.redirect_stdout(output):
            with self.assertRaises(KeyboardInterrupt):
                workspace.listen(Path('/unused'))
        self.assertEqual(output.getvalue(), 'true\n')

    def test_idle_event_socket_rechecks_state_to_recover_missed_events(self):
        manager = MagicMock()
        output = io.StringIO()
        with patch.dict(os.environ, {'XDG_RUNTIME_DIR': '/unused', 'HYPRLAND_INSTANCE_SIGNATURE': 'fixture'}), \
                patch.object(workspace, 'query', side_effect=[False, False, True, KeyboardInterrupt]), \
                patch.object(workspace.socket, 'socket', return_value=manager), \
                patch.object(workspace.select, 'select', return_value=([], [], [])), contextlib.redirect_stdout(output):
            with self.assertRaises(KeyboardInterrupt):
                workspace.listen(Path('/unused'))
        self.assertEqual(output.getvalue().splitlines(), ['false', 'true'])


@unittest.skipUnless(os.environ.get('POEDECK_GUI_TEST') == '1', 'Requires GTK bindings and display')
class LayerStartup(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, 'path', [str(ROOT / 'assets/scripts'), *sys.path]):
            import dashboard_native
        self.native = dashboard_native

    def test_workspace_transition_preserves_dashboard_dropdown_and_draft(self):
        native = self.native
        Gtk = native.Gtk
        app = native.Dashboard.__new__(native.Dashboard)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app.root = Path(directory.name)
        app.preview_window = app.smoke = app.closing = app.dashboard_disabled = False
        app.home_visible = app.visible = True
        app.rail_window = app.rail_favourites_window = app.blur_window = app.tint_window = None
        app.settings = SimpleNamespace(deck_preferences={'appearance': {}})
        app.workspace_popups = []
        app.window = Gtk.Window()
        self.addCleanup(app.window.destroy)
        app.header_controls = Gtk.Box()
        app.window.add(app.header_controls)
        picker, caption, choices = app.header_picker('Decks')
        selected = MagicMock()
        app.populate_picker(picker, caption, choices, ['Home', 'Work'], 'Home', selected)
        draft = Gtk.Entry(text='Unsaved changes')
        app.header_controls.add(draft)
        app.window.show_all()
        picker.set_active(True)
        popup = picker.get_popover()
        self.assertTrue(popup.get_mapped())
        # Match the layer-shell dashboard, which remains mapped between workspaces.
        app.set_surface_visible = MagicMock()
        for _ in range(2):
            app.home_visible = False
            app.sync_dashboard_visibility()
            app.sync_dashboard_visibility()
            self.assertFalse(popup.get_mapped())
            self.assertIsNot(Gtk.grab_get_current(), popup)
            app.home_visible = True
            app.sync_dashboard_visibility()
            self.assertTrue(popup.get_mapped())
            self.assertEqual(draft.get_text(), 'Unsaved changes')
            selected.assert_not_called()
        app.home_visible = False
        app.sync_dashboard_visibility()
        picker.destroy()
        app.home_visible = True
        app.sync_dashboard_visibility()
        self.assertFalse(app.workspace_popups)

    def test_restart_off_home_does_not_map_dashboard_over_the_apps_rail(self):
        native = self.native
        dashboard = SimpleNamespace(window=MagicMock(), tint_window=MagicMock(), blur_window=None, surface_visible=None)
        dashboard.set_layer_input = native.Dashboard.set_layer_input
        with patch.object(native.Gtk.Widget, 'set_opacity'), patch.object(native.GtkLayerShell, 'set_keyboard_mode'):
            native.Dashboard.set_surface_visible(dashboard, False, keep_mapped=True)
            dashboard.window.show.assert_not_called()
            dashboard.tint_window.show.assert_not_called()

            native.Dashboard.set_surface_visible(dashboard, True, keep_mapped=True)
            dashboard.window.show.assert_called_once()
            dashboard.window.get_window().set_pass_through.assert_called_with(False)

            native.Dashboard.set_surface_visible(dashboard, False, keep_mapped=True)
            dashboard.window.get_window().set_pass_through.assert_called_with(True)

    def test_first_standalone_rail_map_accepts_pointer_input(self):
        native = self.native
        rail = native.Gtk.Window()
        self.addCleanup(rail.destroy)
        dashboard = SimpleNamespace(
            root=ROOT, visible=False, home_visible=False, closing=False, preview_window=False,
            smoke=False, dashboard_disabled=False, rail_window=rail, set_surface_visible=MagicMock(),
            settings=SimpleNamespace(deck_preferences={'appearance': {}}),
            deck_preferences={'appearance': {'app_rail_standalone': True}})
        native.Dashboard.sync_dashboard_visibility(dashboard)
        self.assertTrue(rail.get_mapped())
        self.assertFalse(rail.get_window().get_pass_through())



class SurfaceVisibility(unittest.TestCase):
    def test_native_startup_releases_lock_and_reloads_only_its_own_surface(self):
        with tempfile.TemporaryDirectory(prefix='poedeck startup ') as tmp:
            home = Path(tmp)
            root = home / 'dashboard with spaces'
            (root / 'scripts').mkdir(parents=True)
            script = root / 'scripts/start.sh'
            script.write_text((ROOT / 'assets/scripts/start.sh').read_text())
            (root / 'poedeck.py').write_text('')
            (root / 'scripts/dashboard_native.py').write_text('''import os, sys, time
from pathlib import Path
root = Path(__file__).resolve().parents[1]
if '--check' in sys.argv: raise SystemExit(0)
if '--control' in sys.argv:
    command = sys.argv[sys.argv.index('--control')+1]
    if command == 'status': raise SystemExit(0 if (root/'ready').exists() else 1)
    if command == 'reload': (root/'reloaded').touch()
    raise SystemExit(0)
(root/'pid').write_text(str(os.getpid()))
(root/'ready').touch()
time.sleep(30)
''')
            binaries = home / 'bin'; binaries.mkdir()
            (binaries / 'sleep').write_text('#!/bin/sh\nexit 0\n')
            (binaries / 'sleep').chmod(0o755)
            env = dict(os.environ, HOME=str(home), XDG_CACHE_HOME=str(home / '.cache'),
                       PATH=str(binaries) + os.pathsep + os.environ['PATH'])
            try:
                subprocess.run(['bash', str(script)], env=env, check=True, timeout=10)
                pid = (root / 'pid').read_text()
                with (home / '.cache/poedeck/start.lock').open() as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                subprocess.run(['bash', str(script)], env=env, check=True, timeout=10)
                self.assertTrue((root / 'reloaded').exists())
                self.assertEqual((root / 'pid').read_text(), pid)
            finally:
                if (root / 'pid').exists(): os.kill(int((root / 'pid').read_text()), signal.SIGTERM)


if __name__ == '__main__': unittest.main()
