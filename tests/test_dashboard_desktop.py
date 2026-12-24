"""Application history, safe desktop activation and the playing application's UI."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dashboard_desktop', ROOT / 'shared/desktop-actions.py')
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)


def app(name):
    return {'id': name + '.desktop', 'name': name.title(), 'icon': name,
            'path': '/applications/' + name + '.desktop', 'aliases': {name}, 'calendar': False}


def window(name, order=0, address='0x123'):
    return {'class': name, 'initialClass': name, 'address': address, 'focusHistoryID': order,
            'title': 'Private document title that must never be stored'}


class DesktopEntries(unittest.TestCase):
    def test_rofi_uses_running_rail_launcher(self):
        with patch.object(desktop.shutil, 'which', return_value='/usr/bin/rofi'), \
                patch.object(sys, 'argv', ['desktop.py', 'launcher', 'rofi']), \
                patch.object(desktop.socket, 'socket') as client, patch.object(desktop.os, 'execv') as launch:
            connection = client.return_value.__enter__.return_value
            connection.recv.return_value = b'ok\n'
            desktop.main()
            connection.sendall.assert_called_once_with(b'app-launcher\n')
            launch.assert_not_called()

    def test_launcher_uses_rofi_and_falls_back_to_walker(self):
        for available, expected in (
            ({'rofi': '/usr/bin/rofi', 'walker': '/usr/bin/walker'}, ['/usr/bin/rofi', '-show', 'drun']),
            ({'walker': '/usr/bin/walker'}, ['/usr/bin/walker']),
        ):
            with self.subTest(program=expected[0]), patch.object(desktop.shutil, 'which', side_effect=available.get), \
                 patch.object(sys, 'argv', ['desktop.py', 'launcher']), \
                 patch.object(desktop.os, 'execv', side_effect=SystemExit) as launch:
                with self.assertRaises(SystemExit):
                    desktop.main()
                launch.assert_called_once_with(expected[0], expected)

    def test_user_entries_override_system_and_hidden_entries_mask_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            user, system = root / 'user', root / 'system'
            for base in (user, system):
                (base / 'applications').mkdir(parents=True)
            def entry(base, name, extra=''):
                (base / 'applications' / (name + '.desktop')).write_text(
                    '[Desktop Entry]\nType=Application\nName=' + base.name + '\nExec=/bin/true %U\n' + extra)
            entry(system, 'example')
            entry(user, 'example', 'StartupWMClass=ExampleWindow\n')
            entry(system, 'masked')
            entry(user, 'masked', 'Hidden=true\n')
            entry(user, 'hidden', 'NoDisplay=true\n')
            entry(user, 'bad;id')
            with patch.dict(os.environ, {'XDG_DATA_HOME': str(user), 'XDG_DATA_DIRS': str(system)}):
                apps = desktop.applications()
            self.assertEqual(apps['example.desktop']['name'], 'user')
            self.assertEqual(desktop.match_app(apps, 'EXAMPLEWINDOW')['id'], 'example.desktop')
            self.assertNotIn('masked.desktop', apps)
            self.assertNotIn('hidden.desktop', apps)
            self.assertNotIn('bad;id.desktop', apps)


class RecentApplications(unittest.TestCase):
    def test_focus_counts_are_local_and_persist(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop, 'STATE', Path(tmp) / 'recent.json'):
            self.assertEqual(desktop.record_focus_usage(None), {})
            desktop.record_focus_usage('code.desktop')
            desktop.record_focus_usage('firefox.desktop')
            desktop.record_focus_usage('code.desktop')
            self.assertEqual(desktop.record_focus_usage(None), {'code.desktop': 2, 'firefox.desktop': 1})
            self.assertEqual(desktop.STATE.with_name('app-usage.json').stat().st_mode & 0o777, 0o600)

    def test_pins_persist_above_recents_and_right_click_unpins_them(self):
        apps = {name + '.desktop': app(name) for name in ('firefox', 'code')}
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop, 'STATE', Path(tmp) / 'recent.json'), \
                patch.object(desktop, 'clients', return_value=[window('code'), window('firefox', 1)]):
            desktop.toggle_pin('firefox.desktop')
            data = desktop.app_lists(apps)
            self.assertEqual([item['id'] for item in data['pinned']], ['firefox.desktop'])
            self.assertEqual([item['id'] for item in data['recent']], ['code.desktop'])
            self.assertEqual(desktop.STATE.with_name('pinned-apps.json').stat().st_mode & 0o777, 0o600)
            desktop.toggle_pin('firefox.desktop')
            data = desktop.app_lists(apps)
            self.assertEqual(data['pinned'], [])
            self.assertEqual([item['id'] for item in data['recent']], ['code.desktop', 'firefox.desktop'])

    def test_rail_favourites_add_remove_and_swap_existing_pins(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop, 'STATE', Path(tmp) / 'recent.json'):
            one, two, three = ('one.desktop', 'two.desktop', 'three.desktop')
            desktop.toggle_pin(one)
            self.assertEqual(desktop.change_pin(two, 'add'), [one, two])
            self.assertEqual(desktop.change_pin(three, 'add'), [one, two, three])
            self.assertEqual(desktop.change_pin(two, 'add'), [one, two, three])
            self.assertEqual(desktop.change_pin(one, 'swap', three), [three, two, one])
            self.assertEqual(desktop.change_pin(three, 'swap', 'missing.desktop'), [three, two, one])
            self.assertEqual(desktop.change_pin(two, 'remove'), [three, one])
            self.assertEqual(desktop.pinned(), [three, one])

    def test_history_remembers_closed_apps_deduplicates_and_stores_only_ids(self):
        apps = {name + '.desktop': app(name) for name in ('firefox', 'code', 'spotify')}
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop, 'STATE', Path(tmp) / 'recent.json'):
            with patch.object(desktop, 'clients', return_value=[window('firefox'), window('code', 1)]):
                self.assertEqual([item['id'] for item in desktop.recent(apps)], ['firefox.desktop', 'code.desktop'])
            with patch.object(desktop, 'clients', return_value=[window('spotify'), window('code', 1)]):
                self.assertEqual([item['id'] for item in desktop.recent(apps)],
                                 ['spotify.desktop', 'firefox.desktop', 'code.desktop'])
            content = desktop.STATE.read_text()
            self.assertNotIn('Private', content)
            self.assertEqual(json.loads(content), ['spotify.desktop', 'firefox.desktop', 'code.desktop'])
            self.assertEqual(desktop.STATE.stat().st_mode & 0o777, 0o600)
            with patch.object(desktop, 'clients', return_value=[]):
                self.assertEqual(desktop.recent(apps)[0]['id'], 'spotify.desktop')
                del apps['spotify.desktop']
                self.assertNotIn('spotify.desktop', [item['id'] for item in desktop.recent(apps)])

    def test_clean_recent_apps_keeps_open_apps_and_favourites(self):
        apps = {name + '.desktop': app(name) for name in ('firefox', 'code')}
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop, 'STATE', Path(tmp) / 'recent.json'):
            desktop.remember(['firefox.desktop', 'removed.desktop'])
            desktop.change_pin('firefox.desktop', 'add')
            self.assertEqual([item['id'] for item in desktop.recent(apps, [window('code')], clean=True)],
                             ['code.desktop'])
            self.assertEqual(desktop.history(), ['code.desktop'])
            self.assertEqual(desktop.pinned(), ['firefox.desktop'])

    def test_broken_history_and_unavailable_compositor_are_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop, 'STATE', Path(tmp) / 'recent.json'):
            desktop.STATE.write_text('{broken')
            with patch.object(desktop, 'call', side_effect=OSError('no IPC')):
                self.assertEqual(desktop.recent({}), [])
            desktop.STATE.write_text('["example.desktop", "; command", 123]')
            self.assertEqual(desktop.history(), ['example.desktop'])


class Workspaces(unittest.TestCase):
    def test_corner_clearance_uses_tighter_gap_and_handles_missing_settings(self):
        for value, expected in [('3 3 3 3', (3, 3)), ('6 2 0 8', (6, 2)), ('0', (0, 0)),
                                ('4 6', (4, 4)), ('8 3 0', (3, 3))]:
            with patch.object(desktop, 'call', return_value=json.dumps({'css': value})):
                self.assertEqual(desktop.corner_gaps(), dict(zip(('left', 'right'), expected)))
        with patch.object(desktop, 'call', side_effect=OSError()):
            self.assertEqual(desktop.corner_gaps(), {})


    def test_current_workspace_and_open_apps_exclude_special_workspaces(self):
        apps = {'firefox.desktop': app('firefox'), 'code.desktop': app('code')}
        windows = [
            {**window('firefox'), 'workspace': {'id': 2, 'name': '2'}},
            {**window('firefox'), 'workspace': {'id': 2, 'name': '2'}},
            {**window('code'), 'workspace': {'id': -1337, 'name': 'Development'}},
            {**window('code'), 'workspace': {'id': -99, 'name': 'special:scratch'}},
        ]
        with patch.object(desktop, 'call', side_effect=[
            '{"id":3,"name":"3"}', '[{"id":5,"name":"5"},{"id":-99,"name":"special:scratch"}]'
        ]):
            strip = desktop.workspace_strip(apps, windows)
        self.assertEqual(strip, {'active': '3', 'items': [
            {'key': '2', 'name': '2', 'apps': [{'name': 'Firefox', 'icon': 'firefox'}]},
            {'key': '3', 'name': '3', 'apps': []},
            {'key': '5', 'name': '5', 'apps': []},
            {'key': 'name:Development', 'name': 'Development', 'apps': [{'name': 'Code', 'icon': 'code'}]},
        ]})

    def test_hyprctl_queries_use_resolved_wayland_session(self):
        environment = {'HYPRLAND_INSTANCE_SIGNATURE': 'resolved-instance'}
        with patch.object(desktop, 'hyprland_environment', return_value=environment), \
             patch.object(desktop.subprocess, 'run') as run:
            run.return_value.stdout = '[]'
            self.assertEqual(desktop.call('hyprctl', 'clients', '-j'), '[]')
            self.assertEqual(run.call_args.kwargs['env'], environment)

    def test_switch_workspace_uses_validated_dispatch_target(self):
        with patch.object(desktop, 'hypr_eval', return_value=True) as dispatch:
            desktop.switch_workspace('3')
            dispatch.assert_called_once_with('hl.dispatch(hl.dsp.focus({workspace = "3"}))')
            with self.assertRaises(ValueError):
                desktop.switch_workspace('special:scratch')


class Activation(unittest.TestCase):
    def test_spotify_follows_manual_activation_except_on_the_dashboard(self):
        for workspace, disabled, move in [(3, False, True), (1, False, False), (1, True, True), (2, False, False)]:
            with self.subTest(workspace=workspace, disabled=disabled), tempfile.TemporaryDirectory() as tmp:
                if disabled:
                    (Path(tmp) / 'disabled').touch()
                existing = dict(window('spotify'), workspace={'id': 2})
                with patch.object(desktop, 'ROOT', Path(tmp)), patch.object(desktop, 'clients', return_value=[existing]), \
                     patch.object(desktop, 'call', return_value=json.dumps({'id': workspace})), \
                     patch.object(desktop, 'hypr_eval', return_value=True) as dispatch, \
                     patch.object(desktop, 'start') as start, patch.object(desktop, 'remember'):
                    desktop.launch(app('spotify'))
                start.assert_not_called()
                self.assertEqual(dispatch.call_count, 2 if move else 1)
                if move:
                    self.assertIn(f'workspace = "{workspace}"', dispatch.call_args_list[0].args[0])
                self.assertIn('focus({window = "address:0x123"', dispatch.call_args.args[0])

    def test_existing_window_is_focused_without_launching_a_duplicate(self):
        with patch.object(desktop, 'clients', return_value=[window('firefox')]), \
                patch.object(desktop, 'call', return_value='ok') as command, \
                patch.object(desktop, 'remember') as remember:
            desktop.launch(app('firefox'))
        self.assertEqual(command.call_args.args, ('hyprctl', 'eval', 'hl.dispatch(hl.dsp.focus({window = "address:0x123"}))'))
        remember.assert_called_once_with(['firefox.desktop'])

    def test_closed_app_launches_via_gio_on_a_free_non_home_workspace(self):
        commands = []
        def call(*argv):
            commands.append(argv)
            if argv[1:3] == ('activeworkspace', '-j'):
                return '{"id":1}'
            if argv[1:3] == ('workspaces', '-j'):
                return '[{"id":1},{"id":2},{"id":4}]'
            return 'ok'
        with patch.object(desktop, 'clients', return_value=[]), \
                patch.object(desktop, 'call', side_effect=call), \
                patch.object(desktop, 'start', side_effect=call), patch.object(desktop, 'remember'):
            desktop.launch(app('firefox'))
        self.assertEqual(commands[0], ('gio', 'launch', '/applications/firefox.desktop'))
        self.assertEqual(commands[-1], ('hyprctl', 'eval', 'hl.dispatch(hl.dsp.focus({workspace = "3"}))'))

    def test_launch_stays_on_current_workspace_when_dashboard_is_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'disabled').touch()
            with patch.object(desktop, 'ROOT', root), patch.object(desktop, 'focus', return_value=False), \
                    patch.object(desktop, 'start') as start, patch.object(desktop, 'call') as call, \
                    patch.object(desktop, 'remember'):
                desktop.launch(app('firefox'))
        start.assert_called_once_with('gio', 'launch', '/applications/firefox.desktop')
        call.assert_not_called()

    def test_failed_launch_reports_the_app_and_does_not_switch_workspaces(self):
        with patch.object(desktop, 'focus', return_value=False), \
                patch.object(desktop, 'start', side_effect=FileNotFoundError('gio')), \
                patch.object(desktop, 'leave_home') as switch, patch.object(desktop, 'remember') as remember:
            with self.assertRaisesRegex(RuntimeError, 'Could not open Firefox'):
                desktop.launch(app('firefox'))
        switch.assert_not_called()
        remember.assert_not_called()

    def test_application_launched_from_dashboard_service_gets_its_own_scope(self):
        with patch.object(desktop, 'in_dashboard_service', return_value=True), \
             patch.object(desktop.shutil, 'which', return_value='/usr/bin/systemd-run'), \
             patch.object(desktop.subprocess, 'run') as run:
            desktop.start('gio', 'launch', '/applications/firefox.desktop')
        self.assertEqual(run.call_args.args[0], ('/usr/bin/systemd-run', '--user', '--scope', '--collect',
                                                 '--quiet', '--', 'gio', 'launch', '/applications/firefox.desktop'))

    def test_gui_child_does_not_keep_the_launch_action_waiting_on_output_pipes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            launcher = root / 'gio'
            pidfile = root / 'child.pid'
            launcher.write_text('#!' + sys.executable + '\nimport subprocess, sys\n'
                                'from pathlib import Path\n'
                                'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])\n'
                                'Path(' + repr(str(pidfile)) + ').write_text(str(child.pid))\n')
            launcher.chmod(0o755)
            try:
                with patch.dict(os.environ, {'PATH': str(root) + os.pathsep + os.environ['PATH']}), \
                        patch.object(desktop, 'focus', return_value=False), \
                        patch.object(desktop, 'leave_home'), patch.object(desktop, 'remember'):
                    desktop.launch(app('firefox'))
                self.assertTrue(pidfile.exists())
            finally:
                if pidfile.exists():
                    try:
                        os.kill(int(pidfile.read_text()), signal.SIGTERM)
                    except ProcessLookupError:
                        pass

    def test_playing_player_wins_and_its_window_is_opened(self):
        def call(*argv):
            if argv == ('playerctl', '-l'):
                return 'spotify\nfirefox.instance123'
            if argv[0] == 'playerctl':
                return 'Playing' if argv[2].startswith('firefox') else 'Paused'
            return 's "firefox"'
        apps = {'firefox.desktop': app('firefox'), 'spotify.desktop': app('spotify')}
        with patch.object(desktop, 'call', side_effect=call), \
                patch.object(desktop, 'focus', return_value=True) as focus, patch.object(desktop, 'remember'):
            desktop.open_player(apps)
            focus.assert_called_once_with(apps['firefox.desktop'])

    def test_mpris_raise_handles_players_without_matching_desktop_entries(self):
        def call(*argv):
            if argv[-1] == 'CanRaise':
                return 'b true'
            if argv[-1] == 'DesktopEntry':
                return 's "unknown"'
            return ''
        with patch.object(desktop, 'selected_player', return_value='custom.instance'), \
                patch.object(desktop, 'call', side_effect=call) as command:
            desktop.open_player({})
        self.assertEqual(command.call_args.args[-1], 'Raise')
        self.assertIn('org.mpris.MediaPlayer2.custom.instance', command.call_args.args)

    def test_calendar_opens_thunderbird_and_targets_only_its_calendar_tab(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(desktop, 'launch') as launch, \
                patch.object(desktop, 'clients', return_value=[window('firefox', address='0x999'), window('thunderbird')]), \
                patch.object(desktop, 'hypr_eval', return_value=True) as evaluate:
            thunderbird = app('thunderbird')
            desktop.open_calendar({'thunderbird.desktop': thunderbird}, Path(tmp))
            launch.assert_called_once_with(thunderbird)
            self.assertEqual(evaluate.call_args.args[0],
                             'hl.dispatch(hl.dsp.send_shortcut({window = "address:0x123", mods = "CTRL", key = "3"}))')

    def test_missing_player_and_calendar_give_useful_feedback(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(desktop, 'selected_player', return_value=None), patch.object(desktop, 'notify') as notify:
            desktop.open_player({})
            self.assertIn('No player', notify.call_args.args[0])
            desktop.open_calendar({}, Path(tmp))
            self.assertIn('Thunderbird is not installed', notify.call_args.args[0])

    def test_calendar_uses_the_migrated_setting(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(desktop,'leave_home'), patch.object(desktop,'start') as launch:
            (Path(tmp)/'settings.json').write_text('{"calendar":"google"}')
            desktop.open_calendar({},Path(tmp))
            launch.assert_called_once_with('xdg-open','https://calendar.google.com/')


if __name__ == '__main__':
    unittest.main()
