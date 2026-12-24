import json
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
    def test_monitor_overrides_validate_and_clamp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bar-preferences.json').write_text(json.dumps({'monitorOverrides': {
                'DP-1': {'height': 200, 'opacity': 0, 'autoHide': True, 'width': False},
                'HDMI-A-1': {'textSize': 3},
                '': {'height': 40}, 'DP-2': {'height': 'big'}}}))
            self.assertEqual(quicklauncher.bar_preferences(root)['monitorOverrides'], {
                'DP-1': {'height': 90, 'opacity': 0, 'autoHide': True},
                'HDMI-A-1': {'textSize': 3}})

    def test_only_release_an_owned_legacy_override(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE='test'):
            root = Path(directory)
            (root / 'state').mkdir()
            path = root / 'state/blur-override.json'
            for current in (7, 8):
                quicklauncher.write_bar_preferences(path, dict(session='test', applied=7, original=4))
                replies = [json.dumps({'int': current}), 'ok', json.dumps({'int': 4})]
                with patch.object(quicklauncher, 'hypr_command', side_effect=replies) as command:
                    quicklauncher.release_blur_override(root)
                self.assertFalse(path.exists())
                if current == 7:
                    self.assertIn('size=4', command.call_args_list[1].args[1])
                else:
                    self.assertEqual(command.call_count, 1)

    def test_frame_blur_strength_preview_restores_original_hyprland_value(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE='test'):
            root = Path(directory)
            replies = [json.dumps({'int': 7}), 'ok', json.dumps({'int': 12})]
            with patch.object(quicklauncher, 'hypr_command', side_effect=replies) as command:
                quicklauncher.set_frame_blur_strength(root, 12)
            state = quicklauncher.read_settings(root / 'state/blur-override.json')
            self.assertEqual(state, {'session': 'test', 'original': 7, 'applied': 12})
            self.assertIn('size=12', command.call_args_list[1].args[1])
            replies = [json.dumps({'int': 12}), 'ok', json.dumps({'int': 7})]
            with patch.object(quicklauncher, 'hypr_command', side_effect=replies) as command:
                quicklauncher.set_frame_blur_strength(root, 0)
            self.assertFalse((root / 'state/blur-override.json').exists())
            self.assertIn('size=7', command.call_args_list[1].args[1])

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

    def test_workspace_icon_limit_bounds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for value, expected in ((None, 0), (True, 0), (-1, 0), (3, 3), (1000, 99)):
                (root / 'bar-preferences.json').write_text(json.dumps({'workspaceIconLimit': value}))
                self.assertEqual(quicklauncher.bar_preferences(root)['workspaceIconLimit'], expected)

    def test_density_is_independent_of_sizes_and_theme(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'bar-preferences.json'
            path.write_text('{"density": [], "height": 39, "buttonSize": 30}')
            original = quicklauncher.bar_preferences(root)
            self.assertEqual(original['density'], 'comfortable')
            for density in ('compact', 'spacious', 'comfortable'):
                quicklauncher.update_bar_preferences(root, lambda prefs: prefs.update(density=density))
                self.assertEqual(quicklauncher.bar_preferences(root), dict(original, density=density))

    def test_sleek_opt_in_preserves_colours_and_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'bar-preferences.json'
            path.write_text('{"sleek":"false","buttons":{"mode":"gradient"},"width":70}')
            original = quicklauncher.bar_preferences(root)
            self.assertFalse(original['sleek'])
            quicklauncher.update_bar_preferences(root, lambda prefs: prefs.update(sleek=True))
            self.assertEqual(quicklauncher.bar_preferences(root), dict(original, sleek=True))

    def test_text_and_icons_have_independent_sizes_and_reserve_room(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prefs = quicklauncher.bar_preferences(root)
            self.assertEqual(prefs['textSize'], 14)
            prefs.update(height=32, buttonSize=27, textSize=24)
            quicklauncher.write_bar_preferences(root / 'bar-preferences.json', prefs)
            self.assertEqual(quicklauncher.bar_height(quicklauncher.bar_preferences(root)), 44)
            prefs.update(buttonSize=79, textSize=14)
            self.assertEqual(quicklauncher.bar_height(prefs), 48)
            self.assertEqual(quicklauncher.bar_height(prefs, 'textSize'), 32)

    def test_previous_workspace_size_becomes_bar_button_size(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'bar-preferences.json'
            path.write_text('{"workspaceSize":27,"opacity":0}')
            prefs = quicklauncher.bar_preferences(root)
            self.assertEqual(prefs['buttonSize'], 27)
            self.assertEqual(prefs['opacity'], 0)
            self.assertNotIn('workspaceSize', prefs)
            prefs['buttonSize'] = 41
            quicklauncher.write_bar_preferences(path, prefs)
            self.assertEqual(quicklauncher.bar_preferences(root)['buttonSize'], 41)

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

    def test_dashboard_provider_switch_and_fallback(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(quicklauncher, 'native_supported', return_value=True), \
                patch.object(quicklauncher, 'ml4w_installed', return_value=True), \
                patch.object(quicklauncher, 'ml4w_running', return_value=True) as running, \
                patch.object(quicklauncher, 'ml4w_enabled', return_value=False) as enabled, \
                patch.object(quicklauncher, 'set_ml4w_bar') as toggle:
            root = Path(temporary)
            path = root / 'bar-preferences.json'
            path.write_text('{"height": 45}')
            quicklauncher.select_bar(root, 'ml4w')
            toggle.assert_called_once_with(True)
            enabled.return_value = True
            self.assertFalse(quicklauncher.available(root))
            self.assertEqual(json.loads(path.read_text()), {'height': 45, 'barProvider': 'ml4w'})
            running.return_value = False
            self.assertTrue(quicklauncher.available(root))
            running.return_value = True
            quicklauncher.select_bar(root, 'native')
            toggle.assert_called_with(False)
            self.assertTrue(quicklauncher.available(root))
            self.assertEqual(quicklauncher.bar_preferences(root)['barProvider'], 'native')

    def test_unavailable_provider_and_failed_save_preserve_current_bar(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(quicklauncher, 'native_supported', return_value=True), \
                patch.object(quicklauncher, 'ml4w_installed', return_value=False) as installed, \
                patch.object(quicklauncher, 'ml4w_running', return_value=True), \
                patch.object(quicklauncher, 'ml4w_enabled', return_value=False), \
                patch.object(quicklauncher, 'set_ml4w_bar') as toggle:
            root = Path(temporary)
            with self.assertRaises(RuntimeError):
                quicklauncher.select_bar(root, 'ml4w')
            toggle.assert_not_called()
            installed.return_value = True
            with patch.object(quicklauncher, 'write_bar_preferences', side_effect=OSError), self.assertRaises(OSError):
                quicklauncher.select_bar(root, 'ml4w')
            self.assertEqual([item.args for item in toggle.call_args_list], [(True,), (False,)])
            self.assertFalse((root / 'bar-preferences.json').exists())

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
