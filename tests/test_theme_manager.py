import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import quicklauncher
import theme_manager as themes


class ThemeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.prefs = quicklauncher.bar_preferences(self.root)

    def test_modes_and_styles(self):
        self.assertEqual(len(themes.PALETTES), 6)
        for key in themes.PALETTES:
            dark, light = (themes.variant(key, mode) for mode in themes.MODES)
            self.assertEqual(dark['card'], themes.PALETTES[key]['card'])
            self.assertNotEqual(light['card'], dark['card'])
            for style in themes.STYLES:
                self.prefs['theme'].update(dark=key, style=style)
                self.assertEqual(themes.unpack(themes.pack(self.prefs)), themes.profile(self.prefs))

    def test_data_only(self):
        pack = json.loads(themes.pack(self.prefs))
        pack['profile']['theme']['custom']['light']['card'] = 'url(example)'
        for bad in (json.dumps(pack), 'x'*32769, '{}', 'null'):
            with self.assertRaises(ValueError):
                themes.unpack(bad)

    def test_overrides(self):
        self.prefs['gradient']['manual'] = True
        self.prefs['buttons']['mode'] = 'solid'
        self.prefs['theme']['dark'] = 'amethyst'
        gradient, buttons = themes.surface_specs(self.prefs, 'dark')
        self.assertFalse(gradient['manual'])
        self.assertEqual(buttons['mode'], 'follow')
        self.prefs['theme']['keep'] = ['gradient', 'buttons']
        for mode in themes.MODES:
            gradient, buttons = themes.surface_specs(self.prefs, mode)
            self.assertTrue(gradient['manual'])
            self.assertEqual(buttons['mode'], 'solid')
