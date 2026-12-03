import importlib.util
import json
import os
import socket
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1] / '.'
SCRIPT = next(REPO.glob('**/scripts/dashboard-control.py'))
spec = importlib.util.spec_from_file_location('control', SCRIPT)
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

class DashboardControl(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        environment = patch.dict(os.environ, {'XDG_CONFIG_HOME': temporary.name})
        environment.start()
        self.addCleanup(environment.stop)
        home = patch.object(c.Path, 'home', return_value=Path(temporary.name))
        home.start()
        self.addCleanup(home.stop)

    def test_disable_enable_preserves_settings_and_stops_only_its_native_surface(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'poedeck'
            (root / 'scripts').mkdir(parents=True)
            (root / 'scripts/start.sh').write_text('#!/bin/sh\nexit 0\n')
            (root / 'settings.json').write_text('{"keep": true}')
            with patch.object(c.subprocess, 'run') as run, patch.object(c.subprocess, 'Popen') as start:
                c.switch(root, 'disable')
                self.assertTrue((root / 'disabled').exists())
                run.assert_not_called()
                c.switch(root, 'toggle')
                self.assertFalse((root / 'disabled').exists())
                start.assert_called_once()
            self.assertEqual((root / 'settings.json').read_text(), '{"keep": true}')
            self.assertEqual((root / 'scripts/start.sh').read_text(), '#!/bin/sh\nexit 0\n')

    def test_disable_signals_visibility_without_stopping_the_rail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / 'scripts'
            scripts.mkdir()
            (scripts / 'start.sh').touch()
            native = scripts / 'dashboard_native.py'
            native.touch()
            result = c.subprocess.CompletedProcess([], 0)
            with patch.object(c.subprocess, 'run', return_value=result) as notify, \
                 patch.object(c.subprocess, 'Popen') as start:
                c.switch(root, 'disable')
                self.assertTrue((root / 'disabled').exists())
                self.assertEqual(notify.call_args.args[0][-2:], ['--control', 'visibility'])
                start.assert_not_called()

    def test_standalone_rail_startup_requires_visible_rail_in_active_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'dashboard.json'
            appearance = {'app_rail_standalone': True, 'show_recent_apps': True}
            data = {'active_profile': 'Daily', 'profiles': {'Daily': {'appearance': appearance}}}
            command = [c.sys.executable, str(SCRIPT), '--root', tmp, 'rail-enabled']
            path.write_text(json.dumps(data))
            self.assertEqual(c.subprocess.run(command, check=False).returncode, 0)
            appearance['show_recent_apps'] = False
            path.write_text(json.dumps(data))
            self.assertEqual(c.subprocess.run(command, check=False).returncode, 1)

    def test_disabled_startup_does_not_launch_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'poedeck'
            (root / 'scripts').mkdir(parents=True)
            start = root / 'scripts/start.sh'
            start.write_text((Path(__file__).resolve().parents[1] / 'assets/scripts/start.sh').read_text())
            (root / 'disabled').touch()
            result = c.subprocess.run(['bash', str(start)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '')

    def test_waybar_preserves_modules_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config'
            config.write_text('{"modules-right": ["clock"], "clock": {"format": "{:%H:%M}"}}')
            root = Path(tmp) / 'poedeck'
            c.install_waybar(root, config)
            first = config.read_text()
            c.install_waybar(root, config)
            self.assertEqual(config.read_text(), first)
            data = json.loads(first)
            self.assertEqual(data['modules-right'], ['custom/poedeck', 'custom/poedeck-update', 'clock'])
            self.assertIn(' toggle', data['custom/poedeck']['on-click'])

    def test_waybar_empty_array(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config'
            config.write_text('{"modules-right": []}')
            c.install_waybar(Path(tmp) / 'poedeck', config)
            self.assertEqual(json.loads(config.read_text())['modules-right'], ['custom/poedeck', 'custom/poedeck-update'])


    def test_existing_switch_gets_one_adjacent_update_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config'
            config.write_text('{"modules-right": ["clock", "custom/poedeck"], "custom/poedeck": {"on-click": "keep"}}')
            c.install_waybar(Path(tmp) / 'poedeck', config)
            c.install_waybar(Path(tmp) / 'poedeck', config)
            data = json.loads(config.read_text())
            self.assertEqual(data['modules-right'], ['clock', 'custom/poedeck', 'custom/poedeck-update'])
            self.assertEqual(data['custom/poedeck']['on-click'], 'keep')
            self.assertIn(' update', data['custom/poedeck-update']['on-click'])

    def test_update_detaches_background_worker_without_terminal(self):
        root = Path('/tmp/path with spaces/poedeck')
        with patch.object(c.subprocess, 'Popen') as launch:
            c.update(root)
        launch.assert_called_once_with([c.sys.executable, str(root / 'scripts/dashboard-control.py'),
                                       '--root', str(root), 'update-run'], start_new_session=True,
                                      stdin=c.subprocess.DEVNULL, stdout=c.subprocess.DEVNULL,
                                      stderr=c.subprocess.DEVNULL, cwd=c.Path.home())

    def test_background_update_notifies_after_surface_reopens(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = c.subprocess.CompletedProcess([], 0, stdout='dashboard: dashboard\n')
            with patch.object(c, 'update_cache', return_value=root / 'cache'), \
                 patch.object(c, 'install_update') as install, \
                 patch.object(c, 'surface_ready', return_value=True), \
                 patch.object(c.subprocess, 'run', return_value=result) as run, \
                 patch.object(c, 'update_notice') as notice:
                c.run_update(root)
            self.assertEqual(install.call_args.args[0], root)
            self.assertEqual(run.call_args_list[0].args[0], ['bash', str(root / 'scripts/start.sh')])
            self.assertEqual(run.call_args_list[0].kwargs['stdin'], c.subprocess.DEVNULL)
            self.assertEqual(json.loads((root / 'cache/update-status.json').read_text())['state'], 'complete')
            notice.assert_called_once_with('Updated successfully.')

    def test_failed_background_update_retains_error_log_and_notifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(c, 'update_cache', return_value=root / 'cache'), \
                 patch.object(c, 'install_update', side_effect=RuntimeError('Installer exited with status 42')), \
                 patch.object(c, 'update_notice') as notice:
                c.run_update(root)
            self.assertTrue(notice.call_args.kwargs['failed'])
            self.assertIn('status 42', (root / 'cache/update.log').read_text())
            state = json.loads((root / 'cache/update-status.json').read_text())
            self.assertEqual(state['state'], 'failed')
            self.assertIn('status 42', state['detail'])

    def test_native_surface_is_ready_without_external_commands(self):
        with tempfile.TemporaryDirectory(prefix='/tmp/pd-') as tmp:
            root = Path(tmp)
            (root / 'state').mkdir()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(root / 'state/native.sock'))
                server.listen()
                import threading
                def respond():
                    with server.accept()[0] as connection:
                        self.assertEqual(connection.recv(64), b'status')
                        connection.sendall(b'active\n')
                worker = threading.Thread(target=respond, daemon=True)
                worker.start()
                with patch.object(c.subprocess, 'run') as external:
                    self.assertTrue(c.surface_ready(root))
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
                external.assert_not_called()

    def test_stale_native_socket_is_not_reported_as_ready(self):
        with tempfile.TemporaryDirectory(prefix='/tmp/pd-') as tmp:
            root = Path(tmp)
            (root / 'state').mkdir()
            (root / 'state/native.sock').touch()
            with patch.object(c.subprocess, 'run') as external:
                self.assertFalse(c.surface_ready(root))
            external.assert_not_called()

    def test_disabled_dashboard_stays_disabled_after_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'disabled').touch()
            with patch.object(c, 'update_cache', return_value=root / 'cache'), \
                 patch.object(c, 'install_update'), patch.object(c.subprocess, 'run') as launch, \
                 patch.object(c, 'update_notice'):
                c.run_update(root)
            launch.assert_not_called()
            self.assertTrue((root / 'disabled').exists())
            self.assertEqual(json.loads((root / 'cache/update-status.json').read_text())['state'], 'complete')

    def test_installer_streams_progress_and_keeps_failure_output(self):
        for code in (0, 42):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'scripts').mkdir()
                (root / 'scripts/update.sh').write_text(
                    'echo POEDECK_UPDATE_STAGE=download\n'
                    'echo POEDECK_UPDATE_STAGE=install\n'
                    'echo installer-details >&2\nexit ' + str(code) + '\n')
                with patch.object(c, 'update_cache', return_value=root / 'cache'), \
                     patch.object(c, 'update_status', wraps=c.update_status) as status, \
                     (root / 'test.log').open('w') as log:
                    if code:
                        with self.assertRaisesRegex(RuntimeError, 'status 42'):
                            c.install_update(root, log)
                    else:
                        c.install_update(root, log)
                self.assertEqual([call.args[1] for call in status.call_args_list], ['Downloading', 'Installing'])
                self.assertIn('installer-details', (root / 'test.log').read_text())

    def test_duplicate_background_updates_do_not_run_installer(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            with (cache / 'update.lock').open('w') as lock:
                c.fcntl.flock(lock, c.fcntl.LOCK_EX)
                with patch.object(c, 'update_cache', return_value=cache), \
                     patch.object(c.subprocess, 'run') as run, patch.object(c, 'update_notice') as notice:
                    c.run_update(cache)
                run.assert_not_called()
                notice.assert_called_once_with('An update is already running.')

    def test_quickshell_integration_adds_two_button_module_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            root = home / '.config/poedeck'
            scripts = root / 'scripts'
            scripts.mkdir(parents=True)
            (scripts / 'start.sh').write_text('#!/bin/sh\n')
            (scripts / 'DashboardModule.qml').write_text(
                'old installed template')
            statusbar = home / '.config/quickshell/StatusbarApp'
            statusbar.mkdir(parents=True)
            window = statusbar / 'StatusbarWindow.qml'
            window.write_text('''PanelWindow {
    Component { id: cTerminal;   TerminalModule {} }
    readonly property var moduleComponents: ({
        "terminal":   cTerminal
    })
    property var settings: ({"modules": {"left": ["terminal"], "center": ["launcher", "clock"], "right": ["updates"]}})
}
''')
            upstream = window.read_text()
            with patch.object(c.Path, 'home', return_value=home), \
                 patch.object(c.shutil, 'which', return_value='/usr/bin/qs'), \
                 patch.object(c.subprocess, 'run') as reload_bar:
                self.assertTrue(c.install_quickshell(root, statusbar))
                first = window.read_text()
                self.assertTrue(c.install_quickshell(root, statusbar))
                reload_bar.assert_called_once_with(
                    ['qs', 'ipc', 'call', 'statusbar', 'reload'], check=False,
                    stdout=c.subprocess.DEVNULL, stderr=c.subprocess.DEVNULL)
                window.write_text(upstream.replace('"launcher", "clock"', '"launcher", "swaync", "clock"'))
                self.assertTrue(c.install_quickshell(root, statusbar))
                self.assertEqual(reload_bar.call_count, 2)
                self.assertIn('"dashboard", "launcher", "swaync", "clock"', window.read_text())
                self.assertEqual(window.read_text().count('id: cDashboard'), 1)
            self.assertEqual(first.count('id: cDashboard'), 1)
            self.assertEqual(first.count('"dashboard":'), 1)
            self.assertIn('"dashboard"', first)
            self.assertIn('"center": ["dashboard", "launcher", "clock"]', first)
            self.assertIn('"right": ["updates"]', first)
            module = (statusbar / 'DashboardModule.qml').read_text()
            self.assertIn(str(root), module)
            self.assertIn('toggleButton', module)
            self.assertIn('updateButton', module)
            self.assertIn('id: monitorIcon', module)
            self.assertIn('visible: !dashboardControls.dashboardEnabled', module)
            self.assertNotRegex(module, r'[\ue000-\uf8ff\U000f0000-\U0010fffd]')
