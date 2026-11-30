"""Editor/save geometry regressions on an isolated GTK display."""
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))


@unittest.skipUnless(os.environ.get('POEDECK_GUI_TEST') == '1', 'Requires an isolated GTK display')
class EditLayoutGeometry(unittest.TestCase):
    def setUp(self):
        import dashboard_native as native
        self.native=native
        self.temporary=tempfile.TemporaryDirectory(prefix='poedeck-edit-layout-')
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        settings=native.Settings(self.root)
        settings.profile['visible']=['power','system','connectivity','performance','calendar','player']
        settings.profile['appearance'].update(spacing=6,graphs=False)
        settings.save()
        with patch.object(native.Engine,'start'), patch.object(native.Dashboard,'spawn_listener'), \
                patch.object(native.Dashboard,'start_ipc'), patch.object(native.Dashboard,'smoke_test',return_value=False):
            self.app=native.Dashboard(self.root,preview=True,smoke=True,size=(1920,1080))
        self.pump()
        width,height=self.app.canvas_size
        self.app.profile['layouts'][self.app.display_key]=self.uniform_layout(width,height)
        self.app.profile.setdefault('layout_sizes',{})[self.app.display_key]=[width,height]
        self.app.settings.save();self.app.reflow();self.pump()

    def uniform_layout(self,width,height):
        half=(width-6)/2
        pixels={'power':[0,0,half,150], 'system':[0,156,half,300],
                'connectivity':[0,462,half,height-462],
                'performance':[half+6,0,half,230], 'calendar':[half+6,236,half,170],
                'player':[half+6,412,half,height-412]}
        return {key:[x/width,y/height,w/width,h/height] for key,(x,y,w,h) in pixels.items()}

    def pump(self,seconds=.2):
        context=self.native.GLib.MainContext.default()
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            while context.pending():context.iteration(False)
            time.sleep(.003)

    def geometry(self):
        return {key:(*card.translate_coordinates(self.app.window,0,0),
                     card.get_allocated_width(),card.get_allocated_height()) for key,card in self.app.cards.items()}

    def swap_cards(self):
        app=self.app;card=app.cards['power']
        origin=app.layout['power'];target=app.layout['performance']
        width,height=app.canvas_size
        card.press(card.cover,SimpleNamespace(button=1,x=card.get_allocated_width()/2,
                   y=card.get_allocated_height()/2,x_root=100,y_root=100))
        dx=((target[0]+target[2]/2)-(origin[0]+origin[2]/2))*width
        dy=((target[1]+target[3]/2)-(origin[1]+origin[3]/2))*height
        event=SimpleNamespace(x_root=100+dx,y_root=100+dy)
        card.motion(card.cover,event);card.release(card.cover,event);self.pump()
        self.assertNotEqual(app.layout['power'],origin)

    def test_edit_controls_do_not_move_or_resize_cards(self):
        before=self.geometry();canvas=self.app.canvas_size
        self.app.edit_layout();self.pump()
        self.assertTrue(self.app.toolbar.get_mapped())
        toolbar_x, _ = self.app.toolbar.translate_coordinates(self.app.window, 0, 0)
        edit_x, _ = self.app.edit_button.translate_coordinates(self.app.window, 0, 0)
        self.assertEqual(toolbar_x + self.app.toolbar.get_allocated_width(),
                         edit_x + self.app.edit_button.get_allocated_width())
        self.assertEqual(self.app.canvas_size,canvas)
        self.assertEqual(self.geometry(),before)
        self.app.cancel();self.pump()
        self.assertEqual(self.geometry(),before)

    def test_drag_save_reload_and_repeated_editing_keep_the_preview_geometry(self):
        self.app.edit_layout();self.pump();self.swap_cards()
        card=self.app.cards['player']
        card.press(card.cover,SimpleNamespace(button=1,x=card.get_allocated_width()-1,
                   y=card.get_allocated_height()-1,x_root=100,y_root=100))
        event=SimpleNamespace(x_root=88,y_root=88)
        card.motion(card.cover,event);card.release(card.cover,event);self.pump()
        preview=self.geometry();canvas=self.app.canvas_size
        self.app.save();self.pump()
        self.assertEqual(self.app.canvas_size,canvas)
        self.assertEqual(self.geometry(),preview)
        self.app.reload();self.pump()
        self.assertEqual(self.geometry(),preview)
        for _ in range(3):
            self.app.edit_layout();self.pump();self.app.save();self.pump()
            self.assertEqual(self.geometry(),preview)

    def test_cancel_restores_the_arrangement_after_dragging(self):
        original=self.geometry()
        self.app.edit_layout();self.pump();self.swap_cards()
        self.app.cancel();self.pump()
        self.assertEqual(self.geometry(),original)

    def test_layout_saved_by_the_older_shorter_editor_keeps_six_pixel_gaps(self):
        width,height=self.app.canvas_size
        oldheight=height-40
        self.app.profile['layouts'][self.app.display_key]=self.uniform_layout(width,oldheight)
        self.app.profile['layout_sizes'][self.app.display_key]=[width,oldheight]
        self.app.settings.save();self.app.reflow();self.pump()
        geometry=self.geometry()
        for first,second in [('power','system'),('system','connectivity'),
                             ('performance','calendar'),('calendar','player')]:
            self.assertEqual(geometry[second][1]-geometry[first][1]-geometry[first][3],6)
        self.app.edit_layout();self.pump();self.app.save();self.pump()
        self.assertEqual(self.geometry(),geometry)

    def test_card_edge_spacing_expands_cards_and_rail_without_moving_the_top(self):
        Gtk = self.native.Gtk
        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        app = self.app
        before = app.canvas_size
        rail_before = app.rail.translate_coordinates(app.window, 0, 0)
        app.open_settings('Appearance')
        controls = {widget.get_accessible().get_name(): widget for widget in descendants(app.drawer)
                    if isinstance(widget, Gtk.SpinButton)}
        for edge in ('Left', 'Right', 'Bottom'):
            controls[edge + ' edge (px)'].set_value(0)
        self.pump()
        self.assertEqual(app.canvas_size, (before[0] + 24, before[1] + 8))
        self.assertEqual(app.rail.translate_coordinates(app.window, 0, 0),
                         (rail_before[0] - 12, rail_before[1]))
        self.assertTrue(app.fit_cards_to_screen())
        self.pump()
        self.assert_fills_canvas()
        app.cancel()
        self.pump()
        self.assertEqual(app.canvas_size, before)

    def test_health_button_previews_settings_and_applies_only_on_save(self):
        app, Gtk = self.app, self.native.Gtk
        app.samples['network'] = {'value': {'state': 'Offline'}}
        app.update_health()
        self.assertIn('Network disconnected', app.health_label.get_text())

        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        def turn_off_network():
            app.health_button.clicked()
            check = next(widget for widget in descendants(app.drawer)
                         if isinstance(widget, Gtk.CheckButton) and widget.get_label() == 'Network connectivity')
            check.set_active(False)

        turn_off_network()
        app.update_health()
        self.assertIn('Network disconnected', app.health_label.get_text())
        app.cancel()
        self.assertIn('network', app.settings.data['health_checks'])
        turn_off_network()
        app.save()
        self.assertNotIn('network', app.settings.data['health_checks'])
        self.assertNotIn('Network disconnected', app.health_label.get_text())

    def test_edit_menu_groups_actions_in_compact_columns(self):
        app = self.app
        app.edit_button.clicked()
        self.pump()
        self.assertGreaterEqual(app.drawer.get_allocated_width(), 750)
        self.assertLess(app.drawer.get_allocated_height(), 360)
        actions = app.edit_actions
        first = actions['Move & resize cards'].get_parent()
        second = actions['Clock & date'].get_parent()
        third = actions['Decks'].get_parent()
        self.assertIs(actions['Fit cards to screen'].get_parent(), first)
        self.assertIs(actions['Card background colours'].get_parent(), second)
        self.assertIs(actions['Layouts'].get_parent(), third)
        self.assertEqual(len({first, second, third}), 3)
        self.assertTrue(all(button.get_tooltip_text() for button in actions.values()))
        actions['Clock & date'].clicked()
        self.pump()
        self.assertEqual(app.drawer.get_valign(), self.native.Gtk.Align.FILL)
        self.assertGreater(app.drawer.get_allocated_height(), 360)

    def test_header_labels_and_status_leave_health_bar_full_width(self):
        app = self.app
        self.assertEqual(app.deck_combo.get_accessible().get_name(), 'Decks')
        self.assertEqual(app.profile_combo.get_accessible().get_name(), 'Layouts')
        app.message('Layout saved')
        self.pump()
        _, buttons_y = app.header_controls.translate_coordinates(app.window, 0, 0)
        _, status_y = app.status.translate_coordinates(app.window, 0, 0)
        _, health_y = app.healthbar.translate_coordinates(app.window, 0, 0)
        self.assertLessEqual(buttons_y + app.header_controls.get_allocated_height(), status_y)
        self.assertLessEqual(status_y + app.status.get_allocated_height(), health_y)
        self.assertEqual(app.healthbar.get_allocated_width(), app.header.get_allocated_width())

    def test_status_messages_do_not_change_the_canvas(self):
        before=self.geometry();canvas=self.app.canvas_size
        self.app.message('A much longer message about the saved card arrangement')
        self.pump()
        self.assertEqual(self.app.canvas_size,canvas)
        self.assertEqual(self.geometry(),before)

    def leave_excess_gaps(self):
        width,height=self.app.canvas_size
        for rect in self.app.profile['layouts'][self.app.display_key].values():
            rect[2]-=40/width;rect[3]-=30/height
        self.app.settings.save();self.app.reflow();self.pump()

    def assert_fills_canvas(self):
        origin=self.app.fixed.translate_coordinates(self.app.window,0,0)
        width,height=self.app.canvas_size
        bounds={key:(x-origin[0],y-origin[1],w,h) for key,(x,y,w,h) in self.geometry().items()}
        self.assertEqual(min(r[0] for r in bounds.values()),0)
        self.assertEqual(min(r[1] for r in bounds.values()),0)
        for key,(x,y,w,h) in bounds.items():
            right=width;bottom=height
            for other,(ox,oy,ow,oh) in bounds.items():
                if key==other:continue
                if min(y+h,oy+oh)>max(y,oy) and ox>=x+w:right=min(right,ox-6)
                if min(x+w,ox+ow)>max(x,ox) and oy>=y+h:bottom=min(bottom,oy-6)
            self.assertLessEqual(abs(x+w-right),1,(key,bounds))
            self.assertLessEqual(abs(y+h-bottom),1,(key,bounds))

    def test_fit_fills_gaps_and_saves_in_one_click_from_the_menu(self):
        self.leave_excess_gaps()
        self.app.edit_menu()
        self.app.edit_actions['Fit cards to screen'].clicked();self.pump()
        self.assertIsNone(self.app.transaction)
        self.assertFalse(self.app.editing)
        self.assert_fills_canvas()
        fitted=self.geometry()
        self.app.reload();self.pump()
        self.assertEqual(self.geometry(),fitted)
        self.assertTrue(self.app.fit_cards_to_screen());self.pump()
        self.assertEqual(self.geometry(),fitted)

    def test_fit_in_an_existing_draft_supports_undo_redo_and_cancel(self):
        self.leave_excess_gaps()
        before=self.geometry();saved=(self.root/'dashboard.json').read_bytes()
        self.app.edit_layout();self.pump()
        self.assertTrue(self.app.fit_cards_to_screen());self.pump()
        self.assert_fills_canvas()
        fitted=self.geometry()
        self.assertIsNotNone(self.app.transaction)
        self.assertEqual((self.root/'dashboard.json').read_bytes(),saved)
        self.app.undo();self.pump();self.assertEqual(self.geometry(),before)
        self.app.redo();self.pump();self.assertEqual(self.geometry(),fitted)
        self.app.cancel();self.pump();self.assertEqual(self.geometry(),before)
        self.assertEqual((self.root/'dashboard.json').read_bytes(),saved)

    def test_failed_fit_save_keeps_a_cancellable_preview(self):
        self.leave_excess_gaps()
        before=self.geometry();saved=(self.root/'dashboard.json').read_bytes()
        with patch.object(self.app.settings,'save',side_effect=OSError('disk full')):
            self.assertFalse(self.app.fit_cards_to_screen())
        self.pump()
        self.assertTrue(self.app.toolbar.get_mapped())
        self.assertIn('Could not save',self.app.status.get_text())
        self.assertEqual((self.root/'dashboard.json').read_bytes(),saved)
        self.app.cancel();self.pump()
        self.assertEqual(self.geometry(),before)

    def tearDown(self):
        with patch.object(self.native.Gtk,'main_quit'):
            self.app.quit();self.app.window.destroy()
        self.pump()
