from pathlib import Path
from subprocess import CompletedProcess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import app_launcher


@patch.object(app_launcher, 'theme_args', return_value=[])
class RailLauncher(unittest.TestCase):
    apps = [{'id': 'one.desktop', 'name': 'Editor'},
            {'id': 'two.desktop', 'name': 'Editor', 'icon': 'text-editor'}]

    def select(self, *responses, pins=()):
        results = [CompletedProcess([], code, output) for code, output in responses]
        with patch.object(app_launcher.subprocess, 'run', side_effect=results):
            return app_launcher.choose(Path('.'), self.apps, pins)

    def test_launch_by_original_index(self, theme):
        self.assertEqual(self.select((0, '1\n')), ('launch', 'two.desktop'))

    def test_pin_and_unpin(self, theme):
        self.assertEqual(self.select((10, '1'), (0, '0')), ('pin-add', 'two.desktop'))
        self.assertEqual(self.select((10, '1'), (0, '0'), pins=['two.desktop']),
                         ('pin-remove', 'two.desktop'))

    def test_marker_stays_with_pinned_index_and_out_of_confirmation(self, theme):
        with patch.object(app_launcher.subprocess, 'run', side_effect=[
                CompletedProcess([], 10, '1'), CompletedProcess([], 1, '')]) as run:
            app_launcher.choose(Path('.'), self.apps, {'two.desktop'})
        picker, confirm = run.call_args_list
        args = picker.args[0]
        self.assertEqual(args[args.index('-a') + 1], '1')
        self.assertIn('element selected active', ' '.join(args))
        self.assertNotIn('•', picker.kwargs['input'])
        self.assertNotIn('-a', confirm.args[0])

    def test_cancel_and_invalid_indices(self, theme):
        for result in [(1, ''), (0, '-1'), (10, '2')]:
            self.assertIsNone(self.select(result))
        self.assertIsNone(self.select((10, '1'), (0, '1')))
        self.assertIsNone(self.select((10, '1'), (1, '')))

    def test_group_shortcut_selects_pinned_app_with_filtered_index(self, theme):
        with patch.object(app_launcher.subprocess, 'run', side_effect=[
                CompletedProcess([], 11, ''), CompletedProcess([], 0, '0')]) as run:
            action = app_launcher.choose(Path('.'), self.apps, {'two.desktop'})
        self.assertEqual(action, ('launch', 'two.desktop'))
        self.assertIn('Editor', run.call_args_list[1].kwargs['input'])
        self.assertEqual(run.call_args_list[1].kwargs['input'].count('\n'), 1)


class LauncherPalette(unittest.TestCase):
    def test_reload_palette_for_each_open_without_wallpaper_file(self):
        with patch.object(app_launcher, 'dashboard_palette', side_effect=[
                {'start': '#123456', 'end': '#654321', 'surface': '#010203'},
                {'start': '#ff8844', 'end': '#776655', 'surface': '#ffffff'}]):
            first, second = [app_launcher.theme_args(Path('.')) for _ in range(2)]
        for args, colors in [(first, ['#123456', '#010203']),
                             (second, ['#ff8844', '#ffffff'])]:
            rules = args[args.index('-theme-str') + 1]
            self.assertIn('linear-gradient', rules)
            self.assertNotIn('url(', rules)
            self.assertNotIn('#654321', rules)
            self.assertNotIn('#776655', rules)
            for color in colors:
                self.assertIn(color, rules)
