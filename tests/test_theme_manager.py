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

    def test_rail_follows_effective_bar_style_and_respects_overrides(self):
        self.assertIsNone(themes.matched_rail(self.prefs))
        self.prefs.update(sleek=True, height=39, opacity=0, rounding=2, transparentBorder=True)
        theme = self.prefs['theme']
        theme['style'] = 'glass'
        match = themes.matched_rail(self.prefs)
        self.assertEqual((match['radius'], match['opacity']), (16, .30))
        theme['style'] = 'floating'
        self.assertEqual(themes.matched_rail(self.prefs)['radius'], 19.5)
        theme['keep'] = ['bar']
        match = themes.matched_rail(self.prefs)
        self.assertEqual((match['radius'], match['opacity']), (2, 0))
        theme['keep'].append('rail')
        self.assertIsNone(themes.matched_rail(self.prefs))

    def test_rail_settings_are_independent_after_migration(self):
        import dashboard_model as model
        data = model.defaults()
        self.prefs.update(sleek=True, density='compact', opacity=41)
        self.prefs['theme']['keep'] = ['bar']
        for deck in [data, *data['inactive_decks'].values()]:
            del deck['deck_preferences']['appearance']['app_rail_sleek']
        validated = model.validate(json.loads(json.dumps(data)))
        self.assertTrue(themes.migrate_rail_styles(data, validated, self.prefs))
        self.prefs.update(sleek=False, density='spacious', opacity=100)
        self.assertFalse(themes.migrate_rail_styles(validated, validated, self.prefs))
        for deck in [validated, *validated['inactive_decks'].values()]:
            appearance = deck['deck_preferences']['appearance']
            self.assertTrue(appearance['app_rail_sleek'])
            self.assertEqual(appearance['app_rail_opacity'], .41)
            self.assertEqual(appearance['app_rail_density'], 'compact')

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
            self.assertFalse(gradient['manual'])
            self.assertEqual(buttons['mode'], 'follow')
            self.assertTrue(self.prefs['gradient']['manual'])
            self.assertEqual(self.prefs['buttons']['mode'], 'solid')
