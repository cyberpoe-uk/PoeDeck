"""Exercise the Desktop editor without changing the logged-in user's settings."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import quicklauncher


@unittest.skipUnless(os.environ.get('POEDECK_GUI_TEST') == '1', 'Requires a GTK display')
class BarGradientUI(unittest.TestCase):
    @patch.object(quicklauncher, 'is_hyprland', return_value=True)
    def test_desktop_colour_preview_and_save(self, _hyprland):
        from native_desktop import Gtk, Gdk

        def children(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from children(child)

        def control(kind, name):
            return next(w for w in children(body) if isinstance(w, kind)
                        and w.get_accessible().get_name() == name)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            window = Gtk.Window()
            self.addCleanup(window.destroy)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            window.add(body)
            quicklauncher.write_bar_preferences(root / 'bar-preferences.json', {'theme': {'style': 'floating'}})
            quicklauncher.bar_settings_panel(root, window, body)
            window.show_all()
            tabs = next(w for w in children(body) if isinstance(w, Gtk.Notebook))
            self.assertTrue(control(Gtk.RadioButton, 'Comfortable').get_active())
            for density in ('Compact', 'Spacious'):
                control(Gtk.RadioButton, density).clicked()
                self.assertEqual(quicklauncher.effective_bar_preferences(root)['density'], density.lower())
                self.assertEqual(quicklauncher.bar_preferences(root)['density'], 'comfortable')
            style = control(Gtk.ComboBoxText, 'Workspace style')
            icons = control(Gtk.CheckButton, 'Show app icons in workspace buttons')
            limit = control(Gtk.SpinButton, 'Icons per workspace')
            self.assertEqual(limit.get_value_as_int(), 0)
            icons.set_active(False)
            self.assertFalse(limit.is_sensitive())
            icons.set_active(True)
            limit.set_value(2)
            self.assertEqual(quicklauncher.effective_bar_preferences(root)['workspaceIconLimit'], 2)
            self.assertEqual(quicklauncher.bar_preferences(root)['workspaceIconLimit'], 0)
            for key in quicklauncher.WORKSPACE_STYLES:
                style.set_active_id(key)
                self.assertEqual(quicklauncher.effective_bar_preferences(root)['workspaceStyle'], key)
                self.assertEqual(limit.is_sensitive(), key in ('classic', 'pills', 'applications'))
                self.assertEqual(icons.get_sensitive(), key in ('classic', 'pills'))
                self.assertEqual(quicklauncher.bar_preferences(root)['workspaceStyle'], 'classic')
            media = control(Gtk.CheckButton, 'Now playing beside the clock')
            self.assertTrue(media.get_active())
            media.set_active(False)
            self.assertFalse(quicklauncher.effective_bar_preferences(root)['nowPlaying'])
            self.assertTrue(quicklauncher.bar_preferences(root)['nowPlaying'])
            sleek = control(Gtk.CheckButton, 'Sleek controls (QuickShell)')
            self.assertFalse(sleek.get_active())
            sleek.set_active(True)
            self.assertTrue(quicklauncher.effective_bar_preferences(root)['sleek'])
            self.assertFalse(quicklauncher.bar_preferences(root)['sleek'])
            tabs.set_current_page(2)
            for retired in ('Gradient colours', 'Button style', 'Number of colours'):
                self.assertFalse(any(w.get_accessible().get_name() == retired for w in children(body)))
            opacity = control(Gtk.Scale, 'Adjust Opacity')
            self.assertEqual(opacity.get_value(), 72)
            opacity.set_value(34)
            self.assertEqual(control(Gtk.SpinButton, 'Opacity').get_value(), 34)
            self.assertIn('bar', quicklauncher.effective_bar_preferences(root)['theme']['keep'])
            self.assertFalse(any(w.get_accessible().get_name() in ('Wallpaper blur size', 'Corner rounding')
                                 for w in children(body)))
            height = control(Gtk.SpinButton, 'Height')
            font = control(Gtk.SpinButton, 'Top bar text size')
            buttons = control(Gtk.SpinButton, 'Top bar button size')
            height.set_value(32)
            font.set_value(8)
            buttons.set_value(42)
            self.assertEqual(height.get_value_as_int(), 32)
            buttons.set_value(72)
            self.assertEqual(height.get_value_as_int(), 44)
            buttons.set_value(42)
            self.assertEqual(height.get_value_as_int(), 44)
            height.set_value(32)
            font.set_value(24)
            self.assertEqual(height.get_value_as_int(), 44)
            font.set_value(8)
            self.assertEqual(height.get_value_as_int(), 44)
            control(Gtk.SpinButton, 'Top bar text size').set_value(22)
            preview = quicklauncher.effective_bar_preferences(root)
            self.assertEqual(preview['buttonSize'], 42)
            self.assertEqual(preview['textSize'], 22)
            save_button = control(Gtk.Button, 'Save')
            with patch.object(quicklauncher, 'update_bar_preferences', side_effect=OSError('test failure')):
                save_button.clicked()
            self.assertTrue(window.get_visible())
            save_button.clicked()
            self.assertFalse(window.get_visible())
            self.assertEqual(quicklauncher.bar_preferences(root), preview)
            self.assertTrue(quicklauncher.bar_preferences(root)['sleek'])
            self.assertFalse(quicklauncher.bar_preferences(root)['nowPlaying'])
            self.assertEqual(quicklauncher.bar_preferences(root)['density'], 'spacious')
            self.assertEqual(quicklauncher.bar_preferences(root)['workspaceStyle'], 'minimal')
            self.assertEqual(quicklauncher.bar_preferences(root)['workspaceIconLimit'], 2)

    def test_theme_manager(self):
        from native_desktop import Gtk

        def children(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from children(child)

        def control(kind, name):
            return next(w for w in children(body) if isinstance(w, kind)
                        and w.get_accessible().get_name() == name)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'state').mkdir()
            (root / 'state/active-wallpaper.json').write_text('{"path":"/a.png"}')
            window = Gtk.Window()
            self.addCleanup(window.destroy)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            window.add(body)
            quicklauncher.bar_settings_panel(root, window, body)
            window.show_all()
            next(w for w in children(body) if isinstance(w, Gtk.Notebook)).set_current_page(4)
            dark = control(Gtk.ComboBoxText, 'Dark palette')
            link = control(Gtk.CheckButton, 'Remember this theme for a.png')
            link.set_active(True)
            dark.set_active_id('amethyst')
            control(Gtk.Button, 'Undo preview').clicked()
            self.assertFalse(link.get_active())
            self.assertEqual(dark.get_active_id(), 'wallpaper')
            link.set_active(True)
            dark.set_active_id('cobalt-night')
            control(Gtk.ComboBoxText, 'Visual style').set_active_id('glass')
            next(w for w in children(body) if isinstance(w, Gtk.Entry)
                 and w.get_placeholder_text() == 'New theme name').set_text('Test')
            control(Gtk.Button, 'Add').clicked()
            control(Gtk.Button, 'Reset theme').clicked()
            control(Gtk.Button, 'Apply').clicked()
            self.assertEqual(quicklauncher.effective_bar_preferences(root)['theme']['style'], 'glass')
            control(Gtk.Button, 'Export…').clicked()
            control(Gtk.Button, 'Cancel').clicked()
            control(Gtk.Button, 'Save').clicked()
            self.assertFalse((root / 'bar-preview.json').exists())
            self.assertEqual(quicklauncher.bar_preferences(root)['theme']['dark'], 'wallpaper')
            self.assertEqual(quicklauncher.effective_bar_preferences(root)['theme']['dark'], 'cobalt-night')
            (root / 'state/active-wallpaper.json').unlink()
            self.assertEqual(quicklauncher.effective_bar_preferences(root)['theme']['dark'], 'wallpaper')
