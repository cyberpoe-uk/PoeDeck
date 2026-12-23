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
    def test_desktop_colour_preview_and_save(self):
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
            quicklauncher.bar_settings_panel(root, window, body)
            window.show_all()
            tabs = next(w for w in children(body) if isinstance(w, Gtk.Notebook))
            tabs.set_current_page(2)
            control(Gtk.ComboBoxText, 'Gradient colours').set_active_id('manual')
            control(Gtk.ComboBoxText, 'Direction').set_active_id('top')
            control(Gtk.SpinButton, 'Number of colours').set_value(4)
            control(Gtk.SpinButton, 'Gradient opacity (%)').set_value(51)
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
            control(Gtk.CheckButton, 'Mirror the gradient').set_active(True)
            swatch = control(Gtk.Button, 'Colour 4')
            self.assertTrue(swatch.get_visible())
            chooser = Gtk.ColorChooserWidget(use_alpha=False, show_editor=True)
            with patch.object(Gtk, 'ColorChooserWidget', return_value=chooser):
                swatch.clicked()
            color = Gdk.RGBA()
            color.parse('#ab67cd')
            chooser.set_rgba(color)
            chooser.emit('color-activated', color)
            preview = quicklauncher.effective_bar_preferences(root)
            self.assertEqual(preview['gradient']['colors'][3], '#ab67cd')
            self.assertEqual(preview['buttonSize'], 42)
            self.assertEqual(preview['textSize'], 22)
            tabs.set_current_page(3)
            mode = control(Gtk.ComboBoxText, 'Button style')
            mode.set_active_id('solid')
            self.assertTrue(control(Gtk.Button, 'Button Colour 1').get_visible())
            self.assertFalse(control(Gtk.Button, 'Button Colour 2').get_visible())
            mode.set_active_id('gradient')
            control(Gtk.SpinButton, 'Button Number of colours').set_value(3)
            control(Gtk.ComboBoxText, 'Button Direction').set_active_id('bottom')
            preview = quicklauncher.effective_bar_preferences(root)
            self.assertEqual(preview['buttons']['count'], 3)
            self.assertEqual(preview['buttons']['direction'], 'bottom')
            self.assertEqual(preview['gradient']['direction'], 'top')
            save_button = control(Gtk.Button, 'Save')
            with patch.object(quicklauncher, 'update_bar_preferences', side_effect=OSError('test failure')):
                save_button.clicked()
            self.assertTrue(window.get_visible())
            save_button.clicked()
            self.assertFalse(window.get_visible())
            self.assertEqual(quicklauncher.bar_preferences(root), preview)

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
            next(w for w in children(body) if isinstance(w, Gtk.Notebook)).set_current_page(5)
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
