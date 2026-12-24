"""Keep GTK surfaces and the Quickshell palette in step with Rofi."""
from pathlib import Path
import sys
import unittest

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
sys.path.insert(0, str(ASSETS / 'scripts'))
import surface_theme as theme


class SurfaceTheme(unittest.TestCase):
    def test_join_colour_samples_the_bar_gradient(self):
        self.assertEqual(theme.sample_stops(['#000000', '#ffffff'], .25), '#404040')
        self.assertEqual(theme.sample_stops(['#000000', '#ff0000', '#ffffff'], .5), '#ff0000')
        self.assertEqual(theme.sample_stops(['#000000', '#ffffff'], 2), '#ffffff')

    palette = dict(surface='#000000', start='#ff0000', end='#0000ff',
                   foreground='#ffffff', card='#121212')

    def test_rofi_tint_is_applied_to_both_ends(self):
        self.assertEqual(theme.surface_stops(self.palette), dict(left='#450000', right='#000045'))
        self.assertEqual(theme.gradient_css(self.palette),
                         'linear-gradient(to right, #450000, #000045)')

    def test_custom_rail_opacity_is_preserved_at_both_ends(self):
        for opacity in (0, .37):
            self.assertEqual(theme.gradient_css(self.palette, '#ffffff', opacity=opacity),
                             f'linear-gradient(to right, rgba(255,186,186,{opacity}), rgba(186,186,255,{opacity}))')

    def test_gtk_templates_follow_the_live_palette(self):
        for surface in ['#161421', '#f1f4fa']:
            palette = dict(self.palette, surface=surface)
            for name in ['native-desktop.css', 'swaync.css', 'quicklauncher.css']:
                with self.subTest(surface=surface, name=name):
                    css = theme.desktop_css(ASSETS, name, palette).decode()
                    resolved = theme.read_palette(ASSETS, palette)
                    self.assertEqual(resolved['start'], resolved['end'])
                    self.assertIn(theme.gradient_css(resolved), css)
                    self.assertRegex(theme.button_css(resolved['buttons']), r'^rgba\(\d+,\d+,\d+,0\.07\)$')
                    self.assertNotRegex(css, r'@[A-Z]+@')
                    self.assertNotRegex(css, r'linear-gradient\((?!to right,)')

    def test_manual_gradients_mirror_and_restore_wallpaper_pair(self):
        palette = self.palette.copy()
        colors = ['#090909', '#123456', '#25b8ff', '#808080']
        theme.apply_gradient(palette, dict(manual=True, count=4, colors=colors,
                                           direction='top', mirror=True, opacity=100))
        self.assertEqual(palette['fills'], colors[::-1] + colors[1:])
        self.assertTrue(theme.gradient_css(palette).startswith('linear-gradient(to bottom,'))
        theme.apply_gradient(palette, {})
        self.assertEqual(palette['fills'], ['#450000', '#000045'])
        self.assertFalse(palette['vertical'])

    def test_solid_tint_and_independent_transparency(self):
        palette = self.palette.copy()
        theme.apply_gradient(palette, dict(manual=True, count=1, colors=['#123456'], opacity=100))
        self.assertEqual(palette['fills'], ['#123456', '#123456'])
        theme.apply_gradient(palette, dict(opacity=0))
        self.assertEqual(palette['fills'], ['#000000', '#000000'])
        self.assertIn('rgba(0,0,0,0.5)', theme.gradient_css(palette, opacity=.5))

    def test_invalid_gradient_falls_back_to_valid_colours(self):
        spec = theme.gradient_preferences(dict(colors=['not-css', '#123456', None],
                                               count=50, direction=[], opacity=-1))
        self.assertEqual(spec['colors'][:2], [theme.DEFAULT_COLORS[0], '#123456'])
        self.assertEqual((spec['count'], spec['direction'], spec['opacity']), (4, 'right', 0))

    def test_solid_buttons_and_contrast_do_not_change_desktop(self):
        palette = theme.apply_gradient(self.palette.copy(), {})
        before = theme.gradient_css(palette)
        for color, ink in [('#ffffff', '#14121a'), ('#000000', '#ffffff')]:
            styles = theme.button_styles(palette, dict(mode='solid', opacity=100, colors=[color]))
            self.assertEqual(styles['ink'], ink)
            self.assertEqual(styles['normal'], [color, color])
            self.assertNotEqual(styles['normal'], styles['hover'])
            self.assertNotEqual(styles['hover'], styles['selected'])
        self.assertEqual(theme.gradient_css(palette), before)

    def test_custom_buttons_can_differ_from_desktop_direction(self):
        palette = theme.apply_gradient(self.palette.copy(), {})
        styles = theme.button_styles(palette, dict(mode='gradient', direction='bottom',
                                                    count=3, mirror=True, opacity=100))
        self.assertEqual(styles['normal'], theme.DEFAULT_COLORS[:3] + theme.DEFAULT_COLORS[1::-1])
        self.assertIn('to bottom', theme.button_css(styles))
        self.assertIn('to right', theme.gradient_css(palette))
        self.assertFalse(theme.button_styles(palette)['custom'])
