import importlib.util
import json
import os
import socket
import signal
import shutil
from contextlib import contextmanager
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
        environment = patch.dict(os.environ, {'XDG_CONFIG_HOME': temporary.name, 'XDG_CACHE_HOME': temporary.name})
        environment.start()
        self.addCleanup(environment.stop)
        home = patch.object(c.Path, 'home', return_value=Path(temporary.name))
        home.start()
        self.addCleanup(home.stop)
        prepare = patch.object(c, 'prepare_update', return_value=False)
        prepare.start()
        self.addCleanup(prepare.stop)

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

    def update_fixture(self, tmp, *, disabled=False, rail=False):
        root = Path(tmp) / 'poedeck'
        (root / 'scripts').mkdir(parents=True)
        (root / 'state').mkdir()
        (root / 'poedeck.py').write_text('old release')
        (root / 'scripts/start.sh').touch()
        (root / 'scripts/dashboard_native.py').touch()
        (root / 'dashboard.json').write_text(json.dumps({
            'decks': ['Homelab'], 'layouts': ['Daily'], 'notes': ['keep'], 'tasks': ['keep'],
            'deck_preferences': {'appearance': {'app_rail_standalone': rail}},
        }))
        (root / 'state/history.sqlite3').write_bytes(b'old history schema')
        if disabled:
            (root / 'disabled').touch()
        return root, Path(tmp) / 'cache'

    @staticmethod
    def prepare_candidate(_root, stage, _log):
        (stage / 'poedeck.py').write_text('new release')
        (stage / 'state/history.sqlite3').write_bytes(b'new history schema')

    def test_staged_installer_does_not_modify_desktop_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cache = self.update_fixture(tmp)
            home = Path(tmp) / 'home'
            config = home / '.config'
            data = home / '.local/share'
            for directory in (config / 'hypr', config / 'matugen', config / 'poedeploy',
                              config / 'systemd/user', data / 'applications', home / '.local/bin'):
                directory.mkdir(parents=True)
            desktop_files = (config / 'hypr/hyprland.lua', config / 'matugen/config.toml',
                             config / 'poedeploy/dashboard', config / 'systemd/user/poedeck-session.service',
                             data / 'applications/poedeck-settings.desktop', home / '.local/bin/poedeck')
            for path in desktop_files:
                path.write_text('leave this unchanged')
            (root / 'dashboard-id').write_text('poedeck')
            (root / 'install.json').write_text(json.dumps({'session_autostart': True,
                'hyprland_config': str(desktop_files[0]), 'ml4w_palette_integration': True}))
            stage = Path(tmp) / 'candidate'
            c.copy_installation(root, stage)
            env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(config),
                       XDG_DATA_HOME=str(data), XDG_STATE_HOME=str(home / 'state'), XDG_CACHE_HOME=str(cache))
            result = c.subprocess.run(['bash', str(REPO / 'install.sh'), '--skip-deps',
                '--non-interactive', '--no-integrate', '--no-start', '--update-stage',
                str(stage), '--update-target', str(root)], env=env, text=True,
                capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for path in desktop_files:
                self.assertEqual(path.read_text(), 'leave this unchanged')
            self.assertEqual((root / 'poedeck.py').read_text(), 'old release')
            self.assertEqual((stage / 'dashboard.json').read_bytes(), (root / 'dashboard.json').read_bytes())
            self.assertIn(str(root / 'disabled'), (stage / 'hyprland.lua').read_text())
            self.assertEqual((stage / 'state/history.sqlite3').read_bytes(), b'old history schema')

    def test_staging_refuses_to_follow_user_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = self.update_fixture(tmp)
            outside = Path(tmp) / 'outside'
            outside.write_text('untouched')
            (root / 'state/link').symlink_to(outside)
            with self.assertRaisesRegex(RuntimeError, 'symbolic link'):
                c.copy_installation(root, Path(tmp) / 'stage')
            self.assertEqual(outside.read_text(), 'untouched')

    def test_update_launched_from_systemd_session_uses_independent_scope(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(c, 'session_service_cgroup', return_value=True), \
             patch.object(c, 'update_cache', return_value=Path(tmp)), \
             patch.object(c.shutil, 'which', return_value='/usr/bin/systemd-run'), \
             patch.object(c.subprocess, 'Popen') as launch:
            c.update(Path(tmp) / 'poedeck')
            self.assertEqual(launch.call_args.args[0][:4],
                             ['/usr/bin/systemd-run', '--user', '--scope', '--quiet'])

    def test_background_update_notifies_after_surface_reopens(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cache = self.update_fixture(tmp)
            settings = (root / 'dashboard.json').read_bytes()
            with patch.object(c, 'update_cache', return_value=cache), \
                 patch.object(c, 'install_update', side_effect=self.prepare_candidate) as install, \
                 patch.object(c, 'launch_checked') as launch, \
                 patch.object(c, 'update_notice') as notice:
                self.assertEqual(c.run_update(root), 0)
            self.assertEqual(install.call_args.args[0], root)
            self.assertNotEqual(install.call_args.args[1], root)
            self.assertEqual(launch.call_args.args[0], root)
            self.assertEqual((root / 'poedeck.py').read_text(), 'new release')
            self.assertEqual((root / 'dashboard.json').read_bytes(), settings)
            state = json.loads((cache / 'update-status.json').read_text())
            self.assertEqual(state['state'], 'complete')
            backup = next(Path(tmp).glob('.poedeck-update-*/previous'))
            self.assertEqual((backup / 'state/history.sqlite3').read_bytes(), b'old history schema')
            notice.assert_called_once_with('Updated successfully.')

    def test_failed_or_interrupted_staging_leaves_previous_data_and_restarts(self):
        for failure in (RuntimeError('Installer exited with status 42'),
                        c.InterruptedUpdate('Update interrupted by SIGTERM.')):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root, cache = self.update_fixture(tmp)
                settings = (root / 'dashboard.json').read_bytes()
                def partial(_root, stage, _log):
                    self.prepare_candidate(_root, stage, _log)
                    raise failure
                with patch.object(c, 'update_cache', return_value=cache), \
                     patch.object(c, 'install_update', side_effect=partial), \
                     patch.object(c, 'stop_old_surface', return_value=True), \
                     patch.object(c, 'launch_checked') as launch, \
                     patch.object(c, 'update_notice') as notice:
                    c.run_update(root)
                launch.assert_called_once()
                self.assertEqual((root / 'poedeck.py').read_text(), 'old release')
                self.assertEqual((root / 'dashboard.json').read_bytes(), settings)
                self.assertEqual((root / 'state/history.sqlite3').read_bytes(), b'old history schema')
                self.assertTrue(notice.call_args.kwargs['failed'])
                self.assertIn(str(failure), (cache / 'update.log').read_text())
                state = json.loads((cache / 'update-status.json').read_text())
                self.assertEqual(state['state'], 'failed')
                self.assertIn(str(failure), state['detail'])

    def test_replacement_timeout_restores_previous_version_and_standalone_rail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cache = self.update_fixture(tmp, disabled=True, rail=True)
            settings = (root / 'dashboard.json').read_bytes()
            versions = []
            @contextmanager
            def launch(install, _log, _lock):
                versions.append((install / 'poedeck.py').read_text())
                if versions[-1] == 'new release':
                    raise RuntimeError('The replacement dashboard did not respond through its GTK event loop.')
                yield
            with patch.object(c, 'update_cache', return_value=cache), \
                 patch.object(c, 'install_update', side_effect=self.prepare_candidate), \
                 patch.object(c, 'stop_old_surface', return_value=True), \
                 patch.object(c, 'launch_checked', side_effect=launch), \
                 patch.object(c, 'update_notice'):
                self.assertEqual(c.run_update(root), 1)
            self.assertEqual(versions, ['new release', 'old release'])
            self.assertEqual((root / 'dashboard.json').read_bytes(), settings)
            self.assertEqual((root / 'state/history.sqlite3').read_bytes(), b'old history schema')
            self.assertTrue((root / 'disabled').exists())
            self.assertTrue(c.rail_enabled(root))
            self.assertTrue(list(Path(tmp).glob('.poedeck-update-*/previous/poedeck.py')))
            state = json.loads((cache / 'update-status.json').read_text())
            self.assertEqual(state['state'], 'failed')
            self.assertIn('Previous dashboard restarted.', state['detail'])

    def test_legacy_early_socket_does_not_count_as_gtk_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = self.update_fixture(tmp)
            (root / 'state/native.sock').touch()
            with patch.object(c, 'control_reply', return_value=b'active') as reply:
                self.assertFalse(c.surface_ready(root, 'candidate-token'))
                reply.assert_called_once_with(root, 'ready candidate-token')
            with patch.object(c, 'control_reply', return_value=b'ready different-token'):
                self.assertFalse(c.surface_ready(root, 'candidate-token'))
            with patch.object(c, 'control_reply', return_value=b'ready candidate-token'):
                self.assertTrue(c.surface_ready(root, 'candidate-token'))

    def test_early_socket_process_exit_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cache = self.update_fixture(tmp)
            previous = (root / 'dashboard.json').read_bytes()
            def install(_root, stage, _log):
                self.prepare_candidate(_root, stage, _log)
                (stage / 'scripts/start.sh').write_text(
                    'touch "$(dirname "$0")/../state/native.sock"\nsleep .3\nexit 12\n')
            with patch.object(c, 'update_cache', return_value=cache), \
                 patch.object(c, 'install_update', side_effect=install), \
                 patch.object(c, 'control_reply', return_value=b'active') as reply, \
                 patch.object(c, 'update_notice'):
                c.run_update(root)
            self.assertTrue(any(call.args[1].startswith('ready ') for call in reply.call_args_list))
            self.assertEqual((root / 'poedeck.py').read_text(), 'old release')
            self.assertEqual((root / 'dashboard.json').read_bytes(), previous)
            state = json.loads((cache / 'update-status.json').read_text())
            self.assertEqual(state['state'], 'failed')
            self.assertIn('exited before it was ready (status 12)', state['detail'])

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
            root, cache = self.update_fixture(tmp, disabled=True)
            with patch.object(c, 'update_cache', return_value=cache), \
                 patch.object(c, 'install_update', side_effect=self.prepare_candidate), \
                 patch.object(c, 'launch_checked') as launch, \
                 patch.object(c, 'update_notice'):
                c.run_update(root)
            launch.assert_not_called()
            self.assertTrue((root / 'disabled').exists())
            self.assertEqual(json.loads((cache / 'update-status.json').read_text())['state'], 'complete')

    def test_installer_reports_progress_and_keeps_failure_output(self):
        for code in (0, 42):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'scripts').mkdir()
                (root / 'scripts/update.sh').write_text('echo installer-details >&2\nexit ' + str(code) + '\n')
                with patch.object(c, 'update_cache', return_value=root / 'cache'), \
                     patch.object(c, 'update_status', wraps=c.update_status) as status, \
                     (root / 'test.log').open('w') as log:
                    if code:
                        with self.assertRaisesRegex(RuntimeError, 'status 42'):
                            c.install_update(root, root / 'candidate', log)
                    else:
                        c.install_update(root, root / 'candidate', log)
                self.assertEqual(status.call_args.args[1], 'Installing')
                self.assertIn('installer-details', (root / 'test.log').read_text())

    def test_sigkill_on_either_side_of_swap_recovers_on_normal_start(self):
        for after_exchange in (False, True):
            with self.subTest(after_exchange=after_exchange), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                root, _ = self.update_fixture(home, disabled=True, rail=True)
                (root / 'settings.json').write_text('{"name":"Preserve"}')
                (root / 'poedeck.py').write_text('print("working")')
                for name in ('start.sh', 'dashboard-control.py'):
                    shutil.copy2(SCRIPT.parent / name, root / 'scripts' / name)
                (root / 'scripts/dashboard_native.py').write_text(
                    'import pathlib, sys\n'
                    'marker = pathlib.Path(__file__).parents[1] / "launched"\n'
                    'if "--check" in sys.argv: sys.exit(0)\n'
                    'if "--control" in sys.argv: sys.exit(0 if marker.exists() else 1)\n'
                    'marker.touch()\n')
                saved = {name: (root / name).read_bytes() for name in
                         ('settings.json', 'dashboard.json', 'disabled', 'state/history.sqlite3')}
                exchange = c.exchange_installations
                candidate_started = home / 'candidate-started'

                def interrupt_before_swap(install, stage):
                    if not after_exchange:
                        os.kill(os.getpid(), signal.SIGKILL)
                    exchange(install, stage)

                def candidate(install, stage, log):
                    self.prepare_candidate(install, stage, log)
                    (stage / 'poedeck.py').write_text('print("candidate")')
                    (stage / 'scripts/dashboard_native.py').write_text(
                        'import pathlib, sys, time\n'
                        'if "--check" in sys.argv: sys.exit(0)\n'
                        f'pathlib.Path({str(candidate_started)!r}).touch()\n'
                        'time.sleep(120)\n')

                def interrupt_before_ready(_install, token=None):
                    if token and candidate_started.exists():
                        os.kill(os.getpid(), signal.SIGKILL)
                    return False

                env = dict(os.environ, XDG_CACHE_HOME=str(home / 'cache'), XDG_CONFIG_HOME=tmp)
                with patch.dict(os.environ, env), \
                     patch.object(c, 'install_update', side_effect=candidate), \
                     patch.object(c, 'exchange_installations', side_effect=interrupt_before_swap), \
                     patch.object(c, 'surface_ready', side_effect=interrupt_before_ready):
                    child = os.fork()
                    if not child:
                        os._exit(c.run_update(root))
                    self.assertEqual(os.waitpid(child, 0)[1], signal.SIGKILL,
                                     (home / 'cache/poedeck/update.log').read_text())
                self.assertEqual(candidate_started.exists(), after_exchange)
                self.assertTrue(c.journal_path(root).exists())
                self.assertEqual((root / 'poedeck.py').read_text() == 'print("candidate")', after_exchange)
                fake_path = home / 'bin'
                fake_path.mkdir()
                fake = fake_path / 'python3'
                fake.write_text('#!/bin/sh\nexit 99\n')
                fake.chmod(0o755)
                env['PATH'] = str(fake_path) + ':' + env['PATH']
                result = c.subprocess.run(['bash', str(root / 'scripts/start.sh')], env=env, timeout=15)
                self.assertEqual(result.returncode, 0)
                self.assertTrue((root / 'launched').exists())
                self.assertTrue(c.rail_enabled(root))
                self.assertEqual({name: (root / name).read_bytes() for name in saved}, saved)
                self.assertFalse(c.journal_path(root).exists())
                self.assertTrue(list(home.glob('.poedeck-update-*/previous/poedeck.py')))
                status = json.loads((home / 'cache/poedeck/update-status.json').read_text())
                self.assertEqual(status['state'], 'failed')

    def test_stalled_download_does_not_stop_or_stage_the_current_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cache = self.update_fixture(tmp)
            (root / 'scripts/update.sh').write_text('sleep 60\n')
            def short_download(install, transaction, log):
                c.update_command(install, ['prepare', transaction], log, timeout=.1)
            with patch.object(c, 'update_cache', return_value=cache), \
                 patch.object(c, 'prepare_update', side_effect=short_download), \
                 patch.object(c, 'stop_old_surface') as stop, \
                 patch.object(c, 'install_update') as install, \
                 patch.object(c, 'update_notice'):
                self.assertEqual(c.run_update(root), 1)
            stop.assert_not_called()
            install.assert_not_called()
            self.assertEqual((root / 'poedeck.py').read_text(), 'old release')
            self.assertIn('timed out', (cache / 'update.log').read_text())

    def test_current_release_never_stops_or_stages_the_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cache = self.update_fixture(tmp)
            with patch.object(c, 'update_cache', return_value=cache), \
                 patch.object(c, 'prepare_update', return_value=True), \
                 patch.object(c, 'stop_old_surface') as stop, \
                 patch.object(c, 'install_update') as install, \
                 patch.object(c, 'update_notice'):
                self.assertEqual(c.run_update(root), 0)
            stop.assert_not_called()
            install.assert_not_called()
            self.assertEqual(json.loads((cache / 'update-status.json').read_text())['stage'], 'Up to date')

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

    def test_update_refreshes_only_this_installations_ml4w_module(self):
        root = Path.home() / '.config/poedeck'
        module = Path.home() / '.config/quickshell/StatusbarApp/DashboardModule.qml'
        c.refresh_dashboard_module(root)
        self.assertFalse(module.exists())
        module.parent.mkdir(parents=True)
        module.write_text('property string dashboardRoot: "/other"')
        c.refresh_dashboard_module(root)
        self.assertEqual(module.read_text(), 'property string dashboardRoot: "/other"')
        module.write_text('property string dashboardRoot: ' + json.dumps(str(root)))
        c.refresh_dashboard_module(root)
        self.assertEqual(module.read_text(), c.render_dashboard_module(root))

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
            self.assertIn('maintenance.toggle()', module)
            self.assertIn('model: ["Reload ", "Update "]', module)
            self.assertIn('"/scripts/dashboard_native.py", "--root", root, "--control", "reload"', module)
            self.assertIn('"/scripts/dashboard-control.py", "--root", root, "update"', module)
            self.assertNotIn('execDetached', module.split('id: updateButton', 1)[1])
            self.assertIn('id: monitorIcon', module)
            self.assertIn('visible: !dashboardControls.dashboardEnabled', module)
            self.assertNotRegex(module, r'[\ue000-\uf8ff\U000f0000-\U0010fffd]')
