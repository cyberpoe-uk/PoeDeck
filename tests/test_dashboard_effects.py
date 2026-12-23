"""Pixel-level checks for the dashboard blur mask and rail indicators."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
try:
    import dashboard_native as native
except (ImportError, ValueError):
    native = None


def region(x, y, width, height):
    return SimpleNamespace(get_allocated_width=lambda: width, get_allocated_height=lambda: height,
                           translate_coordinates=lambda *_: (x, y), get_mapped=lambda: True)


@unittest.skipUnless(native, 'Requires GTK and Cairo')
class DashboardEffects(unittest.TestCase):
    def setUp(self):
        self.surface = native.cairo.ImageSurface(native.cairo.FORMAT_ARGB32, 120, 100)
        self.appearance = dict(native.DEFAULT_APPEARANCE)
        self.app = SimpleNamespace(deck_preferences={'appearance': self.appearance}, visible=True,
                                   theme={'accent': '#86baff', 'foreground': '#ffffff'})

    def alpha(self, x, y):
        offset = y * self.surface.get_stride() + 4 * x
        return int.from_bytes(self.surface.get_data()[offset:offset+4], sys.byteorder) >> 24

    def test_blur_shapes_and_visibility(self):
        self.app.window = region(0, 0, 120, 100)
        self.app.board_view = SimpleNamespace(get_child=lambda: region(0, 0, 120, 75))
        self.app.cards = {'test': region(20, 20, 60, 65)}
        self.appearance.update(card_radius=20, workspace_radius=24)

        def draw(mode):
            self.appearance['dashboard_blur'] = mode
            with patch.object(native, 'GtkLayerShell', SimpleNamespace(
                    Edge=SimpleNamespace(TOP=0), get_margin=lambda w, _: 10 if w is self.app.window else 0)):
                native.Dashboard.draw_blur_mask(self.app, region(0, 0, 120, 100), native.cairo.Context(self.surface))

        draw('whole')
        self.assertEqual(self.alpha(0, 0), 0)
        self.assertGreater(self.alpha(100, 55), 0)
        draw('cards')
        self.assertEqual(self.alpha(100, 55), 0)
        self.assertEqual(self.alpha(21, 31), 0)
        self.assertGreater(self.alpha(40, 55), 0)
        self.assertEqual(self.alpha(40, 88), 0)
        self.appearance['card_radius'] = 0
        draw('cards')
        self.assertGreater(self.alpha(21, 31), 0)
        draw('off')
        self.assertEqual(self.alpha(40, 55), 0)
        self.app.visible = False
        draw('whole')
        self.assertEqual(self.alpha(40, 55), 0)

    def test_only_running_apps_glow_below_the_baseline(self):
        for running in (False, True):
            native.Dashboard.draw_rail_stand(self.app, region(0, 0, 60, 60),
                                             native.cairo.Context(self.surface),
                                             region(10, 3, 40, 40), 40, 10, running)
            self.assertEqual(self.alpha(30, 45), 0)
            self.assertGreater(self.alpha(30, 46), 0)
            self.assertEqual(self.alpha(30, 49) > 0, running)
            self.assertEqual(self.alpha(30, 54), 0)
