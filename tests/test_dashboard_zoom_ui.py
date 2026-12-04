"""GTK zoom/profile checks. Run with POEDECK_GUI_TEST=1 GDK_BACKEND=x11 xvfb-run -a."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))


@unittest.skipUnless(os.environ.get('POEDECK_GUI_TEST') == '1', 'Requires an isolated GTK display')
class ProfileZoom(unittest.TestCase):
    def setUp(self):
        import dashboard_native as native
        self.native=native
        self.temporary=tempfile.TemporaryDirectory(prefix='poedeck-zoom-')
        self.addCleanup(self.temporary.cleanup)
        with patch.object(native.Engine,'start'), patch.object(native.Dashboard,'spawn_listener'), \
                patch.object(native.Dashboard,'start_ipc'), patch.object(native.Dashboard,'smoke_test',return_value=False):
            self.app=native.Dashboard(Path(self.temporary.name),preview=True,smoke=True,size=(1920,1080))
        self.pump()

    def pump(self):
        context=self.native.GLib.MainContext.default()
        deadline=time.monotonic()+.15
        while time.monotonic()<deadline:
            while context.pending():context.iteration(False)
            time.sleep(.003)

    def test_zoom_persists_without_replacing_the_saved_layout(self):
        app=self.app
        app.store_layout(); saved=deepcopy(app.profile['layouts'])
        for zoom in (.5,1,1.25,1.5,2,1):
            with self.subTest(zoom=zoom):
                app.change_zoom(zoom-app.deck_preferences['appearance']['scale']);self.pump()
                self.assertEqual(self.native.Settings(app.root).deck_preferences['appearance']['scale'],zoom)
                self.assertEqual(app.profile['layouts'],saved)
                self.assertLessEqual(app.canvas_size[1],app.board_view.get_allocated_height())

    def test_editing_zoom_supports_undo_redo_and_cancel(self):
        app=self.app;app.settings.save()
        before=deepcopy(app.settings.data)
        app.edit_layout();app.change_zoom(.25);self.pump()
        self.assertEqual(app.deck_preferences['appearance']['scale'],1.25)
        self.assertEqual(self.native.Settings(app.root).deck_preferences['appearance']['scale'],1)
        app.undo();self.pump();self.assertEqual(app.deck_preferences['appearance']['scale'],1)
        app.redo();self.pump();self.assertEqual(app.deck_preferences['appearance']['scale'],1.25)
        app.cancel();self.pump();self.assertEqual(app.settings.data,before)

    def test_display_changes_keep_profiles_and_saved_arrangements(self):
        app=self.app;app.store_layout()
        saved=deepcopy(app.profile['layouts'])
        for width,height in ((1440,960),(2560,1440),(1920,1080)):
            display=f'test:{width}x{height}@1'
            with patch.object(app,'choose_monitor',side_effect=lambda:setattr(app,'display_key',display)):
                app.monitor_changed()
            app.window.set_size_request(width,height);app.window.resize(width,height);self.pump()
            self.assertEqual(app.profile['layouts'],saved)
            self.assertLessEqual(app.canvas_size[1],app.board_view.get_allocated_height())

    def test_card_heading_and_appearance_drafts(self):
        app=self.app
        card=next(iter(app.cards.values()))
        key=card.key
        title=card.title.get_allocation()
        heading=card.title.get_parent().get_allocation()
        self.assertAlmostEqual(title.x+title.width/2,heading.x+heading.width/2,delta=2)
        app.card_menu(card)
        app.set_card_color(key,'#28456a')
        app.save();self.pump()
        self.assertEqual(self.native.Settings(app.root).deck_preferences['card_colors'][key],'#28456a')
        app.card_menu(app.cards[key]);app.set_card_color(key,'#bb2244');app.cancel();self.pump()
        self.assertEqual(app.deck_preferences['card_colors'][key],'#28456a')
        app.card_menu(app.cards[key]);app.set_card_color(key,None);app.save();self.pump()
        self.assertNotIn(key,self.native.Settings(app.root).deck_preferences['card_colors'])
        app.open_settings('Appearance')
        def descendants(widget):
            yield widget
            if isinstance(widget,self.native.Gtk.Container):
                for child in widget.get_children():yield from descendants(child)
        controls={widget.get_accessible().get_name():widget for widget in descendants(app.drawer)
                  if isinstance(widget,self.native.Gtk.SpinButton)}
        controls['Dashboard width (%)'].set_value(80)
        controls['Dashboard height (%)'].set_value(90)
        controls['Content size (%)'].set_value(110)
        self.assertEqual(app.deck_preferences['appearance']['dashboard_width'],80)
        self.assertEqual(app.deck_preferences['appearance']['scale'],1.1)
        app.cancel();self.pump()
        self.assertEqual(app.deck_preferences['appearance'].get('dashboard_width',100),100)
        self.assertEqual(app.deck_preferences['appearance']['scale'],1)

    def test_colours_and_transparency_share_one_edit_preview(self):
        app, Gtk = self.app, self.native.Gtk
        initial = app.deck_preferences['appearance']['opacity']
        app.open_settings('Colours & transparency')

        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        controls = list(descendants(app.drawer))
        self.assertTrue(any(isinstance(widget, Gtk.ColorChooserWidget) for widget in controls))
        opacity = next(widget for widget in controls if isinstance(widget, Gtk.SpinButton)
                       and widget.get_accessible().get_name() == 'Background opacity')
        opacity.set_value(.45)
        self.assertEqual(app.deck_preferences['appearance']['opacity'], .45)
        app.cancel()
        self.assertEqual(app.deck_preferences['appearance']['opacity'], initial)

    def test_colour_picker_saves_without_an_extra_preview_click(self):
        app=self.app
        app.card_menu(app.cards['processes'])
        def find(widget, kind, name=None):
            if isinstance(widget, kind) and (name is None or widget.get_accessible().get_name() == name):
                return widget
            if isinstance(widget,self.native.Gtk.Container):
                for child in widget.get_children():
                    result=find(child,kind,name)
                    if result is not None:return result
        chooser=find(app.drawer,self.native.Gtk.ColorChooserWidget)
        orange=self.native.Gdk.RGBA();orange.parse('#ff7800')
        chooser.set_rgba(orange);self.pump()
        self.assertEqual(app.deck_preferences['card_colors']['processes'],'#ff7800')
        app.save();self.pump()
        self.assertEqual(self.native.Settings(app.root).deck_preferences['card_colors']['processes'],'#ff7800')
        background=app.cards['processes'].get_style_context().get_background_color(self.native.Gtk.StateFlags.NORMAL)
        self.assertAlmostEqual(background.red,1,places=2)
        self.assertAlmostEqual(background.green,120/255,places=2)
        self.assertAlmostEqual(background.blue,0,places=2)
        # Opening or changing targets must not replace saved individual colours.
        app.edit_menu();app.edit_actions['Appearance'].clicked();self.pump()
        find(app.drawer, self.native.Gtk.Stack).set_visible_child_name('colours')
        self.assertEqual(app.deck_preferences['card_colors'],{'processes':'#ff7800'})
        target=find(app.drawer,self.native.Gtk.ComboBoxText,'Card colour target')
        target.set_active_id('power');self.pump()
        purple=self.native.Gdk.RGBA();purple.parse('#9141ac')
        find(app.drawer,self.native.Gtk.ColorChooserWidget).set_rgba(purple)
        app.save();self.pump()
        self.assertEqual(app.deck_preferences['card_colors'],{'processes':'#ff7800','power':'#9141ac'})
        before=deepcopy(app.deck_preferences['card_colors'])
        app.open_settings('Colours & transparency')
        find(app.drawer,self.native.Gtk.ColorChooserWidget).set_rgba(orange)
        self.assertEqual(app.deck_preferences['card_background'], '#ff7800')
        self.assertEqual(app.deck_preferences['card_colors'], {})
        app.cancel();self.pump()
        self.assertEqual(app.deck_preferences['card_colors'],before)
        app.open_settings('Colours & transparency')
        find(app.drawer,self.native.Gtk.ColorChooserWidget).set_rgba(orange)
        app.save();self.pump()
        self.assertEqual(self.native.Settings(app.root).deck_preferences['card_background'], '#ff7800')
        app.profile['visible'].append('poedeck')
        app.build_cards()
        self.pump()
        state = self.native.Gtk.StateFlags.NORMAL
        for widget in (app.dashboard_rail.rail, app.cards['poedeck']):
            color = widget.get_style_context().get_background_color(state)
            self.assertAlmostEqual(color.red, 1)
            self.assertAlmostEqual(color.green, 120 / 255)
            self.assertAlmostEqual(color.blue, 0)
        # A later individual choice affects that card alone.
        app.card_menu(app.cards['power'])
        find(app.drawer,self.native.Gtk.ColorChooserWidget).set_rgba(purple)
        app.save();self.pump()
        self.assertEqual(app.deck_preferences['card_colors']['power'],'#9141ac')
        self.assertEqual(app.deck_preferences['card_background'], '#ff7800')
        app.card_menu(app.cards['power'])
        app.set_card_color('power',None);app.save();self.pump()
        self.assertNotIn('power',app.deck_preferences['card_colors'])

    def tearDown(self):
        with patch.object(self.native.Gtk,'main_quit'):
            self.app.quit();self.app.window.destroy()
        self.pump()
