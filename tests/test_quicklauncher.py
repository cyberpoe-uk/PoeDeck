import os
import fcntl
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import quicklauncher


class Quicklauncher(unittest.TestCase):
    def test_bar_keeps_workspaces_and_moves_app_search_out_of_the_top_bar(self):
        with patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'Hyprland'}):
            config = quicklauncher.bar_config(Path('/tmp/PoeDeck example'))
        self.assertEqual(config['modules-left'], ['hyprland/workspaces'])
        self.assertEqual(config['modules-center'],
                         ['custom/dashboard', 'custom/deck-update', 'clock', 'custom/notifications'])
        self.assertIn('tray', config['modules-right'])
        self.assertNotIn('on-click', config['clock'])
        self.assertIn("'/tmp/PoeDeck example/scripts/dashboard-control.py'", config['custom/dashboard']['on-click'])

    def test_bar_button_preferences_preserve_independent_toggles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(quicklauncher.hidden_bar_buttons(root), [])
            quicklauncher.set_bar_button(root, 'clock', False)
            quicklauncher.set_bar_button(root, 'volume', False)
            quicklauncher.set_bar_button(root, 'clock', True)
            self.assertEqual(quicklauncher.hidden_bar_buttons(root), ['volume'])
            with self.assertRaises(ValueError):
                quicklauncher.set_bar_button(root, 'poedeck-menu', False)

    def test_bar_appearance_and_order_accept_existing_and_invalid_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bar-preferences.json').write_text(
                '{"hidden":["clock"],"height":62,"width":300,"appIcons":false,'
                '"groups":{"left":["clock","clock","unknown"],"right":["workspaces"]}}')
            settings = quicklauncher.bar_preferences(root)
            self.assertEqual(settings['height'], 62)
            self.assertEqual(settings['width'], 100)
            self.assertFalse(settings['appIcons'])
            self.assertEqual(settings['groups']['left'], ['clock'])
            self.assertEqual(settings['groups']['right'][0], 'workspaces')
            quicklauncher.set_bar_button(root, 'clock', True)
            self.assertEqual(quicklauncher.bar_preferences(root)['groups'], settings['groups'])
            self.assertEqual(quicklauncher.bar_preferences(root)['height'], 62)

    def test_centering_workspaces_swaps_in_the_previous_center_group(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs = quicklauncher.bar_preferences(Path(directory))
            previous = prefs['groups']['center'][:]
            quicklauncher.move_bar_control(prefs, 'workspaces', 'center')
            self.assertEqual(prefs['groups']['left'], previous)
            self.assertEqual(prefs['groups']['center'], ['workspaces'])

    def test_moving_workspaces_back_restores_displaced_controls_after_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prefs = quicklauncher.bar_preferences(root)
            prefs['groups']['left'].append('menu')
            prefs['groups']['right'].remove('menu')
            original = {group: keys[:] for group, keys in prefs['groups'].items()}
            quicklauncher.move_bar_control(prefs, 'workspaces', 'center')
            self.assertFalse(prefs['autoHide'])
            prefs['autoHide'] = True
            prefs['opacity'] = 0
            quicklauncher.write_bar_preferences(root / 'bar-preferences.json', prefs)
            prefs = quicklauncher.bar_preferences(root)
            self.assertEqual(prefs['opacity'], 0)
            self.assertTrue(prefs['autoHide'])
            quicklauncher.move_bar_control(prefs, 'workspaces', 'left')
            self.assertEqual(prefs['groups'], original)
            self.assertNotIn('workspaceCenterSwap', prefs)

    def test_bar_preview_is_only_used_while_the_editor_holds_the_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            saved = quicklauncher.bar_preferences(root)
            quicklauncher.write_bar_preferences(root / 'bar-preview.json', {**saved, 'height': 58})
            with (root / 'bar-preview.lock').open('w') as editor:
                fcntl.flock(editor, fcntl.LOCK_EX)
                self.assertEqual(quicklauncher.effective_bar_preferences(root)['height'], 58)
                self.assertEqual(quicklauncher.bar_preferences(root)['height'], saved['height'])
            self.assertEqual(quicklauncher.effective_bar_preferences(root)['height'], saved['height'])

    def test_update_count_uses_system_card_thresholds(self):
        self.assertEqual([quicklauncher.update_count_state(count) for count in (-1, 0, 10, 11, 50, 51)],
                         ['unknown', 'current', 'current', 'pending', 'pending', 'critical'])

    def test_automatic_mode_uses_native_when_installed_ml4w_bar_is_down(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary)
            bar = config / 'quickshell/StatusbarApp/StatusbarWindow.qml'
            bar.parent.mkdir(parents=True)
            bar.touch()
            with patch.dict(os.environ, {'XDG_CONFIG_HOME': temporary, 'XDG_CURRENT_DESKTOP': 'Hyprland',
                                         'WAYLAND_DISPLAY': 'wayland-test'}), \
                 patch.object(quicklauncher.shutil, 'which', side_effect=lambda command: '/bin/' + command), \
                 patch.object(quicklauncher, 'ml4w_running', return_value=False) as running:
                root = config / 'poedeck'
                self.assertTrue(quicklauncher.available(root))
                running.return_value = True
                self.assertFalse(quicklauncher.available(root))

    def test_non_hyprland_apt_session_leaves_existing_bars_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'install.json').write_text('{"package_backend": "apt", "quicklauncher": "native"}')
            with patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'GNOME', 'WAYLAND_DISPLAY': 'test'}), \
                 patch.object(quicklauncher.shutil, 'which', return_value='/usr/bin/qs') as which:
                self.assertFalse(quicklauncher.available(root))
                which.assert_not_called()

    def test_hyprmod_uses_installed_program_or_offers_supported_install_command(self):
        with patch.object(quicklauncher.shutil, 'which', return_value='/usr/bin/hyprmod'):
            self.assertEqual(quicklauncher.hyprmod_plan(), ('/usr/bin/hyprmod', None))
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(quicklauncher.Path, 'home', return_value=Path(temporary)), \
             patch.object(quicklauncher.platform, 'freedesktop_os_release', return_value={'ID': 'debian'}), \
             patch.object(quicklauncher.shutil, 'which', side_effect=lambda name: '/usr/bin/pipx' if name == 'pipx' else None):
            executable, installer = quicklauncher.hyprmod_plan()
        self.assertIsNone(executable)
        self.assertEqual(installer, ['/usr/bin/pipx', 'install', 'git+https://github.com/BlueManCZ/hyprmod.git'])

    def test_native_launcher_prefers_the_bundled_quickshell_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / 'templates/quickshell/shell.qml'
            shell.parent.mkdir(parents=True)
            shell.touch()
            with patch.object(quicklauncher, 'available', return_value=True), \
                 patch.object(quicklauncher, 'quickshell_path', return_value='/usr/bin/qs'), \
                 patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'sway'}), \
                 patch.object(quicklauncher.subprocess, 'Popen') as launch:
                quicklauncher.start(root)
            self.assertEqual(launch.call_args.args[0], ['/usr/bin/qs', '-p', str(shell)])
            self.assertEqual(launch.call_args.kwargs['env']['POEDECK_ROOT'], str(root))

    def test_hyprmod_is_hidden_in_a_non_hyprland_session(self):
        with patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'sway', 'HYPRLAND_INSTANCE_SIGNATURE': 'inherited'}):
            self.assertFalse(quicklauncher.is_hyprland())

    def test_upstream_hyprmod_fallback_checks_installer_before_running_it(self):
        with patch.object(quicklauncher, 'urlopen', return_value=BytesIO(b'unexpected content')), \
             patch.object(quicklauncher.subprocess, 'run') as run, \
             patch.object(quicklauncher.sys, 'stderr'), patch.object(quicklauncher.sys, 'stdin') as stdin:
            stdin.isatty.return_value = False
            self.assertEqual(quicklauncher.install_hyprmod(), 1)
        run.assert_not_called()
