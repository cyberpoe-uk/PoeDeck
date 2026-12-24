import argparse
from contextlib import redirect_stdout
import io
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'assets/scripts'))
import poedeck


class Installation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='poedeck test ')
        self.home = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home / '.config'),
            'XDG_DATA_HOME': str(self.home / '.local/share'), 'XDG_STATE_HOME': str(self.home / '.local/state'), 'XDG_CACHE_HOME': str(self.home / '.cache')})
        self.env.start()
        real_run = poedeck.run

        def run_in_fixture(argv, **kwargs):
            # The fixture uses an isolated HOME but shares the user's D-Bus session.
            if list(argv[:2]) == ['systemctl', '--user']:
                return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
            return real_run(argv, **kwargs)

        runner = patch.object(poedeck, 'run', side_effect=run_in_fixture)
        runner.start()
        self.addCleanup(runner.stop)
        self.root = self.home / '.config/poedeck'
        self.hypr = self.home / '.config/hypr/hyprland.lua'
        self.hypr.parent.mkdir(parents=True)
        self.hypr.write_text('-- keep my compositor config\n')
        self.ml4w = self.home / '.config/ml4w-statusbar/config.json'
        self.ml4w.parent.mkdir(parents=True)
        self.ml4w.write_text('{}')
        self.monitor = patch.object(poedeck, 'monitor_info', return_value={'name': 'TEST-1', 'width': 1920, 'height': 1080, 'scale': 1})
        self.monitor.start()
        icons = patch.object(poedeck, 'ensure_kora_icons')
        self.ensure_icons = icons.start()
        self.addCleanup(icons.stop)
        self.args = argparse.Namespace(skip_deps=True, dry_run=False, no_integrate=False,
                                       hyprland_config=None, name=None, non_interactive=True,
                                       no_start=True)

    def tearDown(self):
        self.monitor.stop()
        self.env.stop()
        self.temp.cleanup()

    def install(self):
        poedeck.install(self.args, self.root)

    def test_initial_theme(self):
        self.args.theme = 'amethyst'
        self.install()
        self.assertTrue((self.root / 'templates/themes/LICENSE.cxOrz').is_file())
        data = json.loads((self.root / 'bar-preferences.json').read_text())
        self.assertEqual(data['theme'], dict(light='amethyst', dark='amethyst'))

    def test_install_and_reload_check_for_kora_icons(self):
        self.install()
        self.ensure_icons.assert_called_once()
        self.ensure_icons.reset_mock()
        with patch.object(poedeck, 'native_control') as native, \
             patch.object(poedeck.subprocess, 'Popen'), patch.object(poedeck, 'restore_ml4w_palette'), \
             patch.object(poedeck, 'run') as run, \
             patch.object(sys, 'argv', ['poedeck', '--root', str(self.root), 'reload']):
            self.assertEqual(poedeck.main(), 0)
        self.ensure_icons.assert_called_once()
        native.assert_called_once_with(self.root, 'reload')
        run.assert_any_call([sys.executable, self.root / 'scripts/dashboard-control.py',
                             '--root', self.root, 'quickshell'])

    def test_session_autostart_replaces_legacy_service_and_repairs_on_reload(self):
        unit, link = poedeck.session_service_paths()
        legacy = unit.with_name('poedeck.service')
        legacy_link = unit.parent / 'hyprland-session.target.wants' / legacy.name
        legacy_link.parent.mkdir(parents=True)
        legacy.write_text(poedeck.SERVICE_HEADER + '[Service]\n')
        legacy_link.symlink_to(Path('..') / legacy.name)
        default_link = unit.parent / 'default.target.wants' / unit.name
        default_link.parent.mkdir()
        unit.write_text(poedeck.SERVICE_HEADER + '[Install]\nWantedBy=default.target\n')
        default_link.symlink_to(Path('..') / unit.name)
        entry = poedeck.session_autostart_path()
        entry.parent.mkdir()
        entry.write_text(poedeck.SERVICE_HEADER + '[Desktop Entry]\n')
        self.install()
        original = unit.read_text()
        self.assertIn(f'"{self.root}/scripts/session-start.py" quickshell', original)
        self.assertIn('PartOf=graphical-session.target\n', original)
        self.assertIn('WantedBy=graphical-session.target\n', original)
        self.assertEqual(link.parent.name, 'graphical-session.target.wants')
        self.assertFalse(default_link.is_symlink())
        self.assertEqual(link.resolve(), unit.resolve())
        self.assertFalse(entry.exists())
        self.assertFalse(legacy.exists())
        self.assertFalse(legacy_link.is_symlink())
        self.assertNotIn('hyprland.start', (self.root / 'hyprland.lua').read_text())
        link.unlink()
        with patch.object(poedeck, 'native_control'), patch.object(poedeck.subprocess, 'Popen'), \
             patch.object(poedeck, 'restore_ml4w_palette'), patch.object(poedeck, 'run'), \
             patch.object(sys, 'argv', ['poedeck', '--root', str(self.root), 'reload']):
            self.assertEqual(poedeck.main(), 0)
        self.assertEqual(unit.read_text(), original)
        self.assertEqual(link.resolve(), unit.resolve())
        poedeck.configure_session_autostart(self.root, remove=True)
        self.assertFalse(unit.exists())
        self.assertFalse(link.is_symlink())

    def test_native_quicklauncher_install_on_apt_without_hyprland(self):
        self.hypr.unlink()
        self.args.launcher = 'native'
        with patch.object(poedeck, 'apt_platform', return_value=True), \
             patch.object(poedeck, 'restore_ml4w_palette') as palette:
            self.install()
            palette.assert_not_called()
        manifest = json.loads((self.root / 'install.json').read_text())
        self.assertEqual(manifest['quicklauncher'], 'native')
        self.assertTrue(manifest['session_autostart'])
        self.assertFalse(manifest['ml4w_palette_integration'])
        self.assertNotIn('hyprland_config', manifest)
        self.assertTrue((self.root / 'templates/quicklauncher.css').is_file())
        self.assertTrue((self.root / 'scripts/quicklauncher.py').is_file())
        self.assertIn('--session', poedeck.session_autostart_path().read_text())

    def test_clean_auto_installs_native_desktop_without_ml4w(self):
        self.ml4w.unlink()
        self.install()
        manifest = json.loads((self.root / 'install.json').read_text())
        self.assertEqual(manifest['quicklauncher'], 'auto')
        self.assertFalse(manifest['ml4w_integration'])
        self.assertFalse(manifest['ml4w_palette_integration'])
        self.assertTrue((self.root / 'scripts/native_desktop.py').is_file())
        self.assertTrue((self.root / 'templates/native-desktop.css').is_file())
        self.assertFalse((self.home / '.config/matugen').exists())
        self.assertIn('hyprland.start', self.hypr.read_text())
        self.assertNotIn(' quickshell', poedeck.session_service_paths()[0].read_text())

    def test_native_classic_hyprland_installs_removable_login_hook(self):
        self.args.launcher = 'native'
        self.hypr.unlink()
        classic = self.hypr.with_suffix('.conf')
        classic.write_text('# user setup\nmonitor = ,preferred,auto,1\n')
        self.install()
        contents = classic.read_text()
        self.assertIn('# BEGIN POEDECK\nexec-once = ', contents)
        self.assertIn('start.sh', contents)
        self.assertIn('--session', contents)
        self.assertNotIn('dofile', contents)
        manifest = json.loads((self.root / 'install.json').read_text())
        self.assertEqual(manifest['hyprland_config'], str(classic))
        with patch.object(poedeck, 'run'), patch.object(poedeck, 'native_control'):
            poedeck.uninstall(self.root)
        self.assertEqual(classic.read_text().strip(), '# user setup\nmonitor = ,preferred,auto,1')

    def test_apt_autostart_without_hyprland_integration(self):
        self.args.no_integrate = True
        self.args.autostart = True
        self.hypr.unlink()
        with patch.object(poedeck, 'apt_platform', return_value=True):
            self.install()
        unit, link = poedeck.session_service_paths()
        contents = unit.read_text()
        self.assertIn(f'"{self.root}/scripts/session-start.py"\n', contents)
        self.assertNotIn('quickshell', contents)
        self.assertEqual(link.resolve(), unit.resolve())
        manifest = json.loads((self.root / 'install.json').read_text())
        self.assertTrue(manifest['session_autostart'])
        self.assertNotIn('hyprland_config', manifest)
        self.args.autostart = False
        with patch.object(poedeck, 'apt_platform', return_value=True):
            self.install()
        self.assertEqual(unit.read_text(), contents)

    def test_user_service_waits_for_wayland_without_hyprland(self):
        self.install()
        script = self.root / 'scripts/session-start.py'
        with patch.object(sys, 'path', [str(script.parent), *sys.path]):
            main = runpy.run_path(str(script))['main']
        display = self.home / 'wayland-7'
        display.touch()
        displays = iter([[], [display]])
        launcher = script.with_name('start.sh')

        def run_dashboard(command, env):
            self.assertEqual(command, [str(launcher), '--session', 'quickshell'])
            self.assertEqual(env['WAYLAND_DISPLAY'], display.name)
            self.assertEqual(env['GDK_BACKEND'], 'wayland')
            self.assertEqual(env['XDG_SESSION_TYPE'], 'wayland')
            self.assertNotIn('HYPRLAND_INSTANCE_SIGNATURE', env)
            launcher.unlink()
            return subprocess.CompletedProcess(command, 0)

        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.home), HYPRLAND_INSTANCE_SIGNATURE='stale'), \
             patch.dict(main.__globals__, available_displays=lambda runtime: next(displays)), \
             patch.object(sys, 'argv', [str(script), 'quickshell']), \
             patch.object(subprocess, 'run', side_effect=run_dashboard) as child, \
             patch('time.sleep') as wait:
            self.assertEqual(main(), 0)
        wait.assert_called_once_with(2)
        child.assert_called_once()

    def test_blocked_ml4w_palette_refresh_does_not_hold_up_installer(self):
        helper = self.root / 'scripts/ml4w-palette.py'
        helper.parent.mkdir(parents=True)
        helper.touch()
        with patch.object(poedeck.subprocess, 'Popen') as launch, \
             patch.object(poedeck.os, 'killpg') as stop, patch('sys.stderr') as errors:
            process = launch.return_value
            process.pid = 123
            process.wait.side_effect = subprocess.TimeoutExpired('ml4w-palette.py', 15)
            poedeck.restore_ml4w_palette(self.root)
        process.wait.assert_called_once_with(timeout=15)
        stop.assert_called_once_with(process.pid, poedeck.signal.SIGKILL)
        self.assertTrue(launch.call_args.kwargs['start_new_session'])
        self.assertTrue(launch.call_args.kwargs['stdout'].closed)
        self.assertIn('Skipped ML4W palette refresh after 15 seconds', str(errors.write.call_args_list))

    def test_ml4w_palette_restores_a_replaced_file_and_preserves_preferences(self):
        config = self.root.parent
        sidebar = config / 'quickshell/SidebarApp/SidebarWindow.qml'
        wallpaper = config / 'ml4w/scripts/ml4w-wallpaper'
        style = config / 'ml4w/settings/wallpaper-palette-style'
        for path, contents in ((sidebar, 'Fastfetch\n'), (wallpaper, 'Matugen\n'), (style, 'faithful\n')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        bundle = self.root / 'templates/ml4w-wallpaper-palette'
        bundle.mkdir(parents=True)
        (bundle / 'integration.patch').write_text(
            'diff --git a/dotfiles/.config/quickshell/SidebarApp/SidebarWindow.qml '
            'b/dotfiles/.config/quickshell/SidebarApp/SidebarWindow.qml\n'
            '--- a/dotfiles/.config/quickshell/SidebarApp/SidebarWindow.qml\n'
            '+++ b/dotfiles/.config/quickshell/SidebarApp/SidebarWindow.qml\n'
            '@@ -1 +1,2 @@\n Fastfetch\n+Wallpaper Palette\n'
            'diff --git a/dotfiles/.config/ml4w/scripts/ml4w-wallpaper '
            'b/dotfiles/.config/ml4w/scripts/ml4w-wallpaper\n'
            '--- a/dotfiles/.config/ml4w/scripts/ml4w-wallpaper\n'
            '+++ b/dotfiles/.config/ml4w/scripts/ml4w-wallpaper\n'
            '@@ -1 +1,2 @@\n Matugen\n+Use palette style\n'
        )
        profile = self.home / '.mydotfiles' / 'managed' / '.config'
        profile.mkdir(parents=True)
        (config / 'ml4w').rename(profile / 'ml4w')
        (config / 'ml4w').symlink_to(profile / 'ml4w', target_is_directory=True)
        spec = importlib.util.spec_from_file_location('ml4w_palette', REPO / 'assets/scripts/ml4w-palette.py')
        palette = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(palette)
        self.assertTrue(palette.restore(self.root, config))
        self.assertFalse(palette.restore(self.root, config))
        wallpaper.write_text('Matugen\n')
        self.assertTrue(palette.restore(self.root, config))
        self.assertEqual(sidebar.read_text(), 'Fastfetch\n')
        self.assertEqual(wallpaper.read_text(), 'Matugen\nUse palette style\n')
        self.assertTrue((config / 'ml4w').is_symlink())
        self.assertEqual(style.read_text(), 'faithful\n')

        sidebar.write_text('Different sidebar format\n')
        wallpaper.write_text('Different wallpaper script\n')
        with self.assertRaises(RuntimeError):
            palette.restore(self.root, config)
        self.assertEqual(sidebar.read_text(), 'Different sidebar format\n')
        self.assertEqual(wallpaper.read_text(), 'Different wallpaper script\n')

    def test_apt_install_and_update_leave_ml4w_palette_alone(self):
        with patch.object(poedeck, 'apt_platform', return_value=True), \
                patch.object(poedeck, 'restore_ml4w_palette') as restore:
            self.install()
            restore.assert_not_called()
            manifest_path = self.root / 'install.json'
            manifest = json.loads(manifest_path.read_text())
            # Earlier button updates could write false even for an integrated install.
            manifest['ml4w_palette_integration'] = False
            manifest_path.write_text(json.dumps(manifest))
            self.args.no_integrate = True
            restore.reset_mock()
            self.install()
            restore.assert_not_called()
            self.assertFalse(json.loads(manifest_path.read_text())['ml4w_palette_integration'])

    def test_recovers_legacy_provenance_from_successful_update_log(self):
        from dashboard_install import installation_details
        cache = self.home / '.cache'
        log = cache / 'poedeck/update.log'
        log.parent.mkdir(parents=True)
        backup = self.home / 'backup'
        log.write_text(f'Installing PoeDeck v1.0.2 ({"a" * 40})\nInstalled. Backup: {backup}\n')
        self.assertEqual(installation_details(self.root, {'backup': str(backup)}, cache)['version'], 'v1.0.2')
        self.assertEqual(installation_details(self.root, {'backup': 'different'}, cache)['version'], '')

    def test_install_records_release_provenance_without_credentials(self):
        release = {'POEDECK_INSTALL_TAG': 'v1.0.3', 'POEDECK_INSTALL_COMMIT': 'a' * 40,
                   'POEDECK_INSTALL_REPOSITORY': 'https://user:secret@example.test/owner/PoeDeck.git?secret=x'}
        self.args.no_integrate = True
        with patch.dict(os.environ, release), patch.object(poedeck, 'apt_platform', return_value=True):
            self.install()
        manifest = json.loads((self.root / 'install.json').read_text())
        self.assertEqual(manifest['package_backend'], 'apt')
        self.assertEqual(manifest['installation'], {
            'version': 'v1.0.3', 'source': 'GitHub release', 'repository': 'example.test/owner/PoeDeck',
            'commit': 'a' * 40,
        })

    def test_both_backends_install_the_dashboard_visual_assets(self):
        assets = ('dashboard-logo.png', 'dashboard-logo-light.png', 'first-install-layout.json', 'fonts/JetBrainsMono.ttf', 'fonts/OFL.txt',
                  'fonts/FiraSans-SemiBold.ttf', 'fonts/FiraSans-OFL.txt')
        self.args.no_integrate = True
        for is_apt in (False, True):
            with self.subTest(apt=is_apt), patch.object(poedeck, 'apt_platform', return_value=is_apt):
                self.install()
                for notice in ('LICENSE', 'NOTICE', 'LICENSE.PoeDash', 'LICENSE.PoeDeploy'):
                    self.assertEqual((self.root / notice).read_bytes(), (poedeck.SOURCE / notice).read_bytes())
                for asset in assets:
                    self.assertEqual((self.root / asset).read_bytes(),
                                     (poedeck.SOURCE / 'assets' / asset).read_bytes())

    def test_first_install_seeds_portable_daily_layout_once(self):
        self.args.no_integrate = True
        self.install()
        path = self.root / 'dashboard.json'
        data = json.loads(path.read_text())
        daily = data['profiles'][data['active_profile']]
        self.assertEqual(set(daily['visible']), daily['starter_layout'].keys())
        self.assertEqual(daily['layouts'], {})
        self.assertEqual(data['deck_preferences']['appearance']['font_family'], 'Fira Sans')
        self.assertEqual(data['deck_preferences']['appearance']['opacity'], .7)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        data['deck_preferences']['appearance']['opacity'] = .85
        daily['layouts']['TEST-1:1920x1080@1'] = daily['starter_layout']
        path.write_text(json.dumps(data))
        customized = path.read_bytes()
        self.install()
        self.assertEqual(path.read_bytes(), customized)
        path.unlink()
        self.install()
        self.assertFalse(path.exists())

    def test_fresh_install_from_cli_loads_its_own_modules(self):
        theme = self.home / '.local/share/icons/kora/index.theme'
        theme.parent.mkdir(parents=True)
        theme.write_text('[Icon Theme]\nName=Fixture\n')
        result = subprocess.run(
            [sys.executable, '-I', str(REPO / 'poedeck.py'), 'install', '--skip-deps',
             '--no-integrate', '--no-start', '--non-interactive'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.root / 'dashboard.json').read_text())
        self.assertTrue(data['profiles'][data['active_profile']]['starter_layout'])
        self.assertEqual(data['deck_preferences']['appearance']['font_family'], 'Fira Sans')

    def test_install_upgrade_uninstall_preserves_user_data(self):
        self.install()
        cfg = json.loads((self.root / 'settings.json').read_text())
        cfg['name'] = 'My Workstation'
        cfg.pop('calendar')  # Earlier installations stored this in layout.json.
        (self.root / 'settings.json').write_text(json.dumps(cfg))
        (self.root / 'colors.scss').write_text('// custom palette')
        (self.root / 'obsolete-interface-file').write_text('remove me')
        (self.root / 'disabled').touch()
        (self.root / 'layout.json').write_text('{"density":"comfortable","calendar":"google"}')
        dashboard = '{"version":1,"notes":"keep my private note"}'
        (self.root / 'dashboard.json').write_text(dashboard)
        (self.root / 'state').mkdir(exist_ok=True)
        (self.root / 'state/history.fixture').write_text('saved history')
        self.hypr.write_text(self.hypr.read_text() + '-- later user edit\n')
        self.install()
        self.assertEqual(self.hypr.read_text().count(poedeck.BEGIN), 1)
        self.assertEqual(poedeck.settings(self.root)['name'], 'My Workstation')
        self.assertEqual((self.root / 'colors.scss').read_text(), '// custom palette')
        self.assertFalse((self.root / 'obsolete-interface-file').exists())
        self.assertTrue((self.root / 'disabled').exists())
        self.assertFalse((self.root / 'layout.json').exists())
        self.assertEqual(poedeck.settings(self.root)['calendar'], 'google')
        self.assertEqual((self.root / 'dashboard.json').read_text(), dashboard)
        self.assertEqual((self.root / 'dashboard.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / 'state/history.fixture').read_text(), 'saved history')
        self.assertTrue((self.root / 'scripts/dashboard_native.py').is_file())
        launcher = self.home / '.local/share/applications/poedeck-settings.desktop'
        self.assertIn('display-settings.py', launcher.read_text())
        self.assertIn('Name=PoeDeck Control Hub', launcher.read_text())
        self.assertTrue((self.root / 'scripts/workspace.py').stat().st_mode & 0o111)
        self.assertEqual((self.root / 'dashboard-id').read_text(), 'poedeck\n')
        self.assertEqual((self.home / '.config/poedeploy/dashboard').read_text(), 'poedeck\n')
        import tomllib
        theme = self.home / '.config/matugen/config.toml'
        self.assertIn('poedeck', tomllib.loads(theme.read_text())['templates'])
        self.assertIn('config', tomllib.loads(theme.read_text()))
        with patch.object(poedeck.shutil, 'which', return_value=None):
            poedeck.uninstall(self.root)
        self.assertIn('-- later user edit', self.hypr.read_text())
        self.assertNotIn(poedeck.BEGIN, self.hypr.read_text())
        self.assertNotIn('poedeck', theme.read_text())
        self.assertTrue((self.root / 'settings.json').exists())
        self.assertFalse((self.home / '.local/bin/poedeck').exists())
        self.assertFalse(launcher.exists())
        self.assertEqual(len(list((self.home / '.local/state/poedeck/backups').iterdir())), 2)

    def test_dry_run_writes_nothing(self):
        before = sorted(str(p) for p in self.home.rglob('*'))
        self.args.dry_run = True
        self.install()
        self.assertEqual(before, sorted(str(p) for p in self.home.rglob('*')))

    def test_dependency_installation_uses_only_native_runtime_packages(self):
        with patch.object(poedeck, 'apt_platform', return_value=False), \
                patch.object(poedeck.shutil, 'which', return_value='/usr/bin/pacman'), \
                patch.object(poedeck.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)), \
                patch.object(poedeck, 'run') as install:
            poedeck.dependencies()
        packages=install.call_args.args[0]
        self.assertEqual(packages[:4],['sudo','pacman','-S','--needed'])
        for needed in ('python-gobject','python-cairo','gtk-layer-shell','gtk3'):
            self.assertIn(needed,packages)
        self.assertTrue(set(packages).isdisjoint({'eww','gcc','pkgconf','socat'}))

    def test_apt_dependencies_use_shared_transaction_and_distribution_gtk(self):
        with patch.object(poedeck, 'apt_platform', return_value=True), \
                patch.object(poedeck, 'run') as install:
            poedeck.dependencies(dry_run=True)
            install.assert_not_called()
            poedeck.dependencies()
        argv = install.call_args.args[0]
        self.assertIn('poedeploy_package_install "$@"', argv[2])
        self.assertIn('gir1.2-gtklayershell-0.1', argv)
        self.assertIn('python3-gi', argv)
        self.assertIn('librsvg2-common', argv)
        self.assertIn('rofi', argv)
        self.assertIn('shared-mime-info', argv)
        self.assertNotIn('pacman-contrib', argv)

    def test_apt_native_bar_uses_quickshell_when_the_repository_offers_it(self):
        for candidate, package in (('0.3.0-1', 'quickshell'), ('(none)', 'waybar')):
            with self.subTest(package=package), patch.object(poedeck, 'apt_platform', return_value=True), \
                 patch.object(poedeck.subprocess, 'check_output', return_value=f'  Candidate: {candidate}\n'), \
                 patch.object(poedeck, 'run') as install:
                poedeck.dependencies(native_bar=True)
            packages = install.call_args.args[0]
            self.assertEqual(packages[-1], package)
            for needed in ('swaybg', 'grim', 'slurp', 'wl-clipboard', 'power-profiles-daemon'):
                self.assertIn(needed, packages)
            for optional in ('awww', 'matugen', 'sway-notification-center'):
                self.assertEqual(optional in packages, package == 'quickshell')
            self.assertIn('rofi', packages)

    def test_apt_native_install_without_hyprland_skips_panel_packages(self):
        self.args.launcher = 'native'
        self.args.skip_deps = False
        self.args.dry_run = True
        with patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'GNOME'}), \
             patch.object(poedeck, 'apt_platform', return_value=True), \
             patch.object(poedeck, 'apt_has_package') as policy, \
             redirect_stdout(io.StringIO()) as output:
            self.install()
        packages = next(line.split() for line in output.getvalue().splitlines()
                        if line.startswith('APT dependencies:'))
        self.assertIn('rofi', packages)
        self.assertTrue(set(packages).isdisjoint({'quickshell', 'waybar'}))
        policy.assert_not_called()

    def test_upgrade_preserves_bar_button_preferences(self):
        self.install()
        prefs = self.root / 'bar-preferences.json'
        prefs.write_text('{"hidden": ["workspaces", "clock"]}')
        self.install()
        self.assertEqual(json.loads(prefs.read_text()), {'hidden': ['workspaces', 'clock']})

    def test_apt_manual_install_preserves_compositor_config(self):
        self.args.no_integrate = True
        before = self.hypr.read_text()
        with patch.object(poedeck, 'apt_platform', return_value=True):
            self.install()
        self.assertEqual(self.hypr.read_text(), before)
        ref = (self.root / 'update-ref').read_text().strip()
        self.assertEqual(ref, 'stable')
        self.assertEqual((self.root / 'update-checkout').is_file(), False)
        self.assertTrue((self.root / 'scripts/dashboard_native.py').is_file())

    def test_files_only_refresh_preserves_existing_startup_registration(self):
        self.install()
        self.args.no_integrate = True
        self.install()
        manifest = json.loads((self.root / 'install.json').read_text())
        self.assertEqual(manifest['hyprland_config'], str(self.hypr))
        self.assertEqual(self.hypr.read_text().count(poedeck.BEGIN), 1)

    def test_doctor_succeeds_without_eww_or_a_host_compiler(self):
        self.install()
        def available(command):
            return None if command in ('eww','cc','pkg-config') else '/usr/bin/'+command
        def execute(argv,**kwargs):
            payload=json.dumps({'version':'0.57.1'}) if argv[0]=='hyprctl' else ''
            return subprocess.CompletedProcess(argv,0,payload,'')
        with patch.object(poedeck.shutil,'which',side_effect=available), patch.object(poedeck,'run',side_effect=execute):
            self.assertEqual(poedeck.doctor(self.root),0)

    def test_doctor_treats_integrations_as_optional_on_arch_without_hyprland(self):
        self.root.mkdir()
        output = io.StringIO()
        with patch.object(poedeck, 'apt_platform', return_value=False), \
             patch.object(poedeck.shutil, 'which', side_effect=lambda name: name if name in poedeck.CORE_COMMANDS else None), \
             patch.object(poedeck, 'run', return_value=subprocess.CompletedProcess([], 0, '{}', '')) as check, redirect_stdout(output):
            self.assertEqual(poedeck.doctor(self.root), 0)
        self.assertEqual(check.call_count, 2)
        self.assertIn('Optional limitations:', output.getvalue())
        self.assertIn('Hyprland workspace integration: not configured', output.getvalue())
        self.assertIn('timeshift not installed', output.getvalue())

    def test_arch_no_integrate_skips_hyprland_and_optional_tools(self):
        with patch.object(poedeck, 'apt_platform', return_value=False), \
             patch.object(poedeck.shutil, 'which', return_value='/usr/bin/pacman'), \
             patch.object(poedeck.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run:
            poedeck.dependencies(True, integrate=False)
        packages = {call.args[0][-1] for call in run.call_args_list}
        self.assertIn('python-gobject', packages)
        self.assertTrue(packages.isdisjoint({'hyprland', 'kitty', 'matugen', 'rofi'}))

    def test_installed_cli_ignores_path_python(self):
        self.install()
        binpath = self.home / '.local/bin'
        impostor = binpath / 'python3'
        impostor.write_text('#!/bin/sh\nexit 88\n')
        impostor.chmod(0o755)
        result = subprocess.run([str(binpath / 'poedeck'), '--help'],
                                env=dict(os.environ, PATH=str(binpath) + ':' + os.environ['PATH']),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('usage: poedeck', result.stdout)

    def test_doctor_does_not_hide_a_core_startup_error(self):
        self.root.mkdir()
        output = io.StringIO()
        failure = subprocess.CalledProcessError(1, ['--check'], stderr='GTK dependency unavailable')
        with patch.object(poedeck.shutil, 'which', return_value=None), \
             patch.object(poedeck, 'run', side_effect=failure), redirect_stdout(output):
            self.assertEqual(poedeck.doctor(self.root), 1)
        self.assertIn('Core startup failures:', output.getvalue())
        self.assertIn('GTK dependency unavailable', output.getvalue())

    def test_theme_update_does_not_start_another_renderer_when_dashboard_is_closed(self):
        self.install()
        wallpaper=self.home/'wallpaper.png'; wallpaper.touch()
        with patch.object(poedeck,'run') as generate, patch.object(poedeck,'native_control',return_value=False):
            poedeck.theme(self.root,wallpaper)
        generate.assert_called_once()
        self.assertEqual(generate.call_args.args[0][0],'matugen')

    def test_upgrade_excludes_running_native_socket_from_backup(self):
        self.install()
        (self.root / 'state').mkdir(exist_ok=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(self.root / 'state/native.sock'))
            with patch.object(poedeck, 'native_control'):
                self.install()
        for backup in (self.home / '.local/state/poedeck/backups').iterdir():
            self.assertFalse((backup / 'config/state/native.sock').exists())

    def test_interactive_desktop_install_refreshes_running_dashboard(self):
        self.args.no_start = False
        with patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': 'test', 'WAYLAND_DISPLAY': 'wayland-1'}), \
                patch.object(poedeck, 'refresh') as launch:
            self.install()
        launch.assert_called_once_with(self.root)

    def test_upgrade_removes_obsolete_renderer_without_losing_user_state(self):
        self.install()
        (self.root/'surface-backend').write_text('eww\n')
        (self.root/'eww.yuck').write_text('old renderer')
        (self.root/'scripts/refresh.py').write_text('old scheduler')
        (self.root/'state').mkdir(exist_ok=True)
        (self.root/'state/surface-backend').write_text('eww')
        (self.root/'state/eww-host').mkdir()
        (self.root/'state/eww-host/module.so').write_bytes(b'old module')
        (self.root/'state/user-data.json').write_text('{"keep":true}')
        with patch.object(poedeck, 'retire_legacy_surface'):
            self.install()
        for filename in ('surface-backend','eww.yuck','eww.scss','scripts/refresh.py',
                         'scripts/eww-host.py','scripts/eww_embed.py','scripts/layout.py',
                         'state/surface-backend','state/eww-host'):
            self.assertFalse((self.root/filename).exists(), filename)
        self.assertEqual((self.root/'state/user-data.json').read_text(),'{"keep":true}')

    def test_startup_uses_installed_directory(self):
        self.install()
        self.assertIn('cd "$root"', (self.root / 'scripts/start.sh').read_text())

    def test_clean_install_leaves_poedash_and_other_dashboards_untouched(self):
        old = self.home / '.config/poedash'
        old.mkdir(parents=True)
        (old / 'dashboard.json').write_text('{"keep":true}')
        legacy = self.home / '.config/eww'
        legacy.mkdir()
        (legacy / 'eww.yuck').write_text('MY DASHBOARD')
        self.install()
        self.assertEqual((old / 'dashboard.json').read_text(), '{"keep":true}')
        self.assertEqual((legacy / 'eww.yuck').read_text(), 'MY DASHBOARD')

    def test_old_launcher_settings_are_migrated_to_general_dashboard(self):
        self.install()
        old = {'monitor': 0, 'layout': {'scale': 'auto', 'system_width': 540,
               'network_width': 450, 'lower_height': 210}, 'launchers': {}, 'web_ctf': {}}
        (self.root / 'settings.json').write_text(json.dumps(old))
        self.install()
        cfg = poedeck.settings(self.root)
        self.assertEqual(cfg['name'], 'PoeDeck')
        self.assertEqual(set(cfg), {'name', 'monitor', 'calendar'})

    def test_render_preserves_named_monitor_and_user_settings(self):
        self.install()
        cfg = poedeck.settings(self.root)
        cfg['monitor'] = 'eDP-1'
        (self.root / 'settings.json').write_text(json.dumps(cfg))
        before = (self.root / 'settings.json').read_text()
        poedeck.render(self.root)
        self.assertEqual((self.root / 'settings.json').read_text(), before)
        self.assertIn(str(self.root / 'disabled'), (self.root / 'hyprland.lua').read_text())
        self.assertNotIn('eww', (self.root / 'hyprland.lua').read_text().lower())

    def test_lua_syntax_and_cli_path_with_spaces(self):
        self.install()
        if shutil.which('luac'):
            subprocess.run(['luac', '-p', str(self.root / 'hyprland.lua')], check=True)
        result = subprocess.run([str(self.home / '.local/bin/poedeck'), 'render'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_custom_name_and_general_monitor_collectors(self):
        self.args.name = 'Studio PC'
        self.install()
        self.assertEqual(poedeck.settings(self.root)['name'], 'Studio PC')
        self.assertIn('desktop.py', (self.root / 'scripts/media-control.sh').read_text())
        self.assertTrue((self.root / 'scripts/desktop.py').stat().st_mode & 0o111)
        for script in ('system-info.py', 'processes.py', 'power.py', 'media.py', 'thunderbird-calendar.py'):
            result = subprocess.run([str(self.root / 'scripts' / script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            json.loads(result.stdout)
        rows = json.loads(subprocess.run([str(self.root / 'scripts/processes.py')],
                          capture_output=True, text=True, check=True).stdout)
        self.assertLessEqual(len(rows), 10)

    def test_passive_nvidia_reads_only_the_active_device(self):
        spec = importlib.util.spec_from_file_location('gpu', REPO / 'assets/scripts/gpu.py')
        gpu = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gpu)
        device = self.home / '0000:01:00.0'
        (device / 'power').mkdir(parents=True)
        (device / 'vendor').write_text('0x10de')
        (self.home / 'card0').mkdir()
        (self.home / 'card0/device').symlink_to(device, target_is_directory=True)
        status = device / 'power/runtime_status'
        status.write_text('suspended')
        with patch.object(gpu.subprocess, 'run') as run:
            self.assertEqual(gpu.reading(self.home, passive=True)['label'], 'Asleep')
            run.assert_not_called()
            status.write_text('active')
            run.return_value.stdout = '24, 37.91\n'
            self.assertEqual(gpu.reading(self.home, passive=True),
                             {'usage': 24, 'label': '24%', 'temperature': '38°C'})
            self.assertEqual(run.call_args.args[0][-2:], ['-i', '0000:01:00.0'])
            run.return_value.stdout = '0, [N/A]\n'
            self.assertEqual(gpu.reading(self.home, passive=True),
                             {'usage': 0, 'label': '0%', 'temperature': '--'})

    def test_amd_gpu_and_unavailable(self):
        spec = importlib.util.spec_from_file_location('gpu', REPO / 'assets/scripts/gpu.py')
        gpu = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gpu)
        with patch.object(gpu.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertEqual(gpu.reading(self.home)['label'], '--')
            device = self.home / 'card0/device'
            device.mkdir(parents=True)
            (device / 'gpu_busy_percent').write_text('23')
            hwmon = device / 'hwmon/hwmon0'
            hwmon.mkdir(parents=True)
            (hwmon / 'temp1_input').write_text('54000')
            self.assertEqual(gpu.reading(self.home), {'usage': 23, 'label': '23%', 'temperature': '54°C'})


if __name__ == '__main__':
    unittest.main()
