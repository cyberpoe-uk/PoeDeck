"""Editor/save geometry regressions on an isolated GTK display."""
import json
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
        self.enterContext(patch.object(native.quicklauncher, 'is_hyprland', return_value=False))
        self.temporary=tempfile.TemporaryDirectory(prefix='poedeck-edit-layout-')
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        settings=native.Settings(self.root)
        settings.profile['visible']=['power','system','connectivity','performance','calendar','player']
        settings.deck_preferences['appearance'].update(spacing=6,graphs=False)
        settings.save()
        with patch.object(native.Engine,'start'), patch.object(native.Dashboard,'spawn_listener'), \
                patch.object(native.Dashboard,'start_ipc'), patch.object(native.Dashboard,'smoke_test',return_value=False):
            self.app=native.Dashboard(self.root,preview=True,smoke=True,size=(1920,1080))
        self.pump()
        width,height=self.app.canvas_size
        self.app.profile['layouts'][self.app.display_key]=self.uniform_layout(width,height)
        self.app.profile.setdefault('layout_sizes',{})[self.app.display_key]=[width,height]
        self.app.settings.save();self.app.reflow();self.pump()

    def test_idle_entries_hold_position_and_preserve_keyboard_draft(self):
        app = self.app
        app.samples['session'] = {'value': {'supported': True, 'screen': 9, 'lock': 10, 'suspend': 0}}
        card = self.native.Card(app, 'session')
        self.addCleanup(card.destroy)
        card.render()
        entry = card.idle_entries['screen']
        width = entry.get_preferred_width()
        card.idle_buttons[1].clicked()
        self.assertEqual(entry.get_text(), '10')
        entry.set_text('1440')
        self.assertEqual(entry.get_preferred_width(), width)
        card.idle_entries['suspend'].set_text('1')
        app.samples['session']['value']['lock'] = 20
        card.render()
        self.assertEqual(entry.get_text(), '1440')
        self.assertEqual(card.idle_entries['lock'].get_text(), '20')
        card.idle_entries['suspend'].set_text('0')
        with patch.object(app, 'idle_action') as action:
            card.apply_idle_entries()
        command, payload = action.call_args.args
        self.assertEqual(command, 'apply')
        self.assertEqual(json.loads(payload), {'screen': 1440, 'lock': 20, 'suspend': 0})

    def test_drawer_can_move_and_reopens_centered(self):
        app = self.app
        app.open_settings('Appearance')
        self.pump()
        start = app.drawer.translate_coordinates(app.overlay, 0, 0)
        caption = app.drawer.get_children()[0].get_center_widget()
        point = caption.translate_coordinates(app.overlay, 1, 1)
        app.begin_drawer_drag(app.drawer_drag_gesture, *point, caption.get_parent(), caption.get_parent().get_children()[-1])
        app.move_drawer(app.drawer_drag_gesture, 45, 20)
        self.pump()
        self.assertEqual(app.drawer.translate_coordinates(app.overlay, 0, 0),
                         (start[0] + 45, start[1] + 20))
        app.close_panel()
        app.open_settings('Appearance')
        self.pump()
        self.assertEqual(app.drawer.translate_coordinates(app.overlay, 0, 0), start)

    def test_layer_hub_drag_tracks_motion_before_release(self):
        app, Gtk = self.app, self.native.Gtk
        host = Gtk.OffscreenWindow()
        host.set_size_request(1600, 1000)
        canvas = Gtk.Overlay()
        canvas.add(Gtk.Box())
        host.add(canvas)
        host.show_all()
        app.hub_layer, app.hub_canvas = host, canvas
        with patch.object(app, 'drawer_host', app.hub_layer_host):
            app.open_hub()
        self.pump()
        start = app.drawer.translate_coordinates(canvas, 0, 0)
        heading = app.drawer.get_children()[0]
        close = next(item for item in heading if isinstance(item, Gtk.Button))
        point = heading.translate_coordinates(host, 12, 12)
        drag = app.drawer_drag_gesture
        app.begin_drawer_drag(drag, *point, heading, close)
        for dx, dy in ((30, 15), (85, 42), (-12, 24)):
            app.move_drawer(drag, dx, dy)
            self.pump(.06)
            self.assertEqual(app.drawer.translate_coordinates(canvas, 0, 0),
                             (start[0] + dx, start[1] + dy))
        app.end_drawer_drag(drag, -12, 24)
        app.close_panel()
        self.assertFalse(host.get_visible())

    def test_disable_card_shares_space_and_saves_in_current_layout(self):
        app = self.app
        original = self.geometry()
        app.card_menu(app.cards['system'])
        content = app.hub_pane.get_child().get_child()
        disable = next(widget for widget in content.get_children()
                       if isinstance(widget, self.native.Gtk.Button)
                       and widget.get_label() == 'Disable this card')
        disable.clicked()
        self.pump()
        self.assertNotIn('system', app.cards)
        updated = self.geometry()
        upper_growth = updated['power'][3] - original['power'][3]
        lower_growth = updated['connectivity'][3] - original['connectivity'][3]
        self.assertGreater(upper_growth, 0)
        self.assertAlmostEqual(upper_growth, lower_growth, delta=1)
        self.assertEqual(updated['performance'], original['performance'])
        app.cancel()
        self.pump()
        self.assertEqual(self.geometry(), original)
        app.card_menu(app.cards['system'])
        content = app.hub_pane.get_child().get_child()
        next(widget for widget in content.get_children()
             if isinstance(widget, self.native.Gtk.Button)
             and widget.get_label() == 'Disable this card').clicked()
        app.save()
        app.reload()
        self.pump()
        self.assertEqual(self.geometry(), updated)

    def test_side_rails_reach_top_and_bottom(self):
        app = self.app
        for side in ('left', 'right', 'bottom', 'left'):
            app.deck_preferences['appearance']['app_rail_position'] = side
            app.position_app_rail()
            self.pump()
            rail_x, rail_y = app.dashboard_rail.rail.translate_coordinates(app.window, 0, 0)
            header_x, header_y = app.header.translate_coordinates(app.window, 0, 0)
            health_x, health_y = app.health_summary.translate_coordinates(app.window, 0, 0)
            cards_x, _ = app.board_view.translate_coordinates(app.window, 0, 0)
            self.assertEqual(health_x + app.health_summary.get_allocated_width(),
                             cards_x + app.board_view.get_allocated_width())
            if side != 'bottom':
                self.assertEqual(rail_y, 0)
                self.assertEqual(app.dashboard_rail.rail.get_allocated_height(), app.window.get_allocated_height())
            if side == 'left':
                self.assertGreaterEqual(header_x, rail_x + app.dashboard_rail.rail.get_allocated_width())
                self.assertGreaterEqual(health_x, rail_x + app.dashboard_rail.rail.get_allocated_width())
            elif side == 'right':
                self.assertEqual(rail_y, 0)
                self.assertLessEqual(header_x + app.header.get_allocated_width(), rail_x)
                self.assertLessEqual(health_x + app.health_summary.get_allocated_width(), rail_x)

    def test_resolution_changes_scale_the_same_monitor_layout(self):
        app = self.app
        app.display_key = 'DP-1'
        width, height = app.canvas_size
        original = self.uniform_layout(width, height)
        different = dict(original, power=original['calendar'], calendar=original['power'])
        app.profile['layouts'] = {'DP-1:3440x1440@1': original,
                                  'DP-1:2560x1440@1': different,
                                  'HDMI-1:3840x2160@1': different}
        app.profile['layout_sizes'] = {'DP-1:3440x1440@1': [width, height]}
        self.assertEqual(app.saved_layout_key(), 'DP-1:3440x1440@1')
        self.assertEqual(app.layout_for_size(width, height), original)

        def check_scaled_spacing(w, h):
            scaled = app.layout_for_size(w, h)
            self.assertEqual(set(scaled), set(original))
            bounds = {key: self.native.card_pixel_bounds(rect, w, h) for key, rect in scaled.items()}
            for key, rect in original.items():
                self.assertEqual(bounds[key][:2], self.native.card_pixel_bounds(rect, w, h)[:2])
            cards = list(bounds.values())
            for i, (x, y, right, bottom) in enumerate(cards):
                for other_x, other_y, other_right, other_bottom in cards[i + 1:]:
                    self.assertGreaterEqual(max(other_x - right, x - other_right,
                                                other_y - bottom, y - other_bottom), 6)

        check_scaled_spacing(round(width * .75), round(height * .85))
        self.assertEqual(app.layout_for_size(width, height), original)
        self.assertEqual(set(app.profile['layouts']), {'DP-1:3440x1440@1', 'DP-1:2560x1440@1', 'HDMI-1:3840x2160@1'})
        app.layout = original
        app.store_layout()
        self.assertEqual(app.saved_layout_key(), 'DP-1')
        check_scaled_spacing(round(width * .75), height)
        app.display_key = 'HDMI-1'
        self.assertEqual(app.saved_layout_key(), 'HDMI-1:3840x2160@1')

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
        rail_before = app.dashboard_rail.rail.translate_coordinates(app.window, 0, 0)
        app.open_settings('Appearance')
        controls = {widget.get_accessible().get_name(): widget for widget in descendants(app.drawer)
                    if isinstance(widget, Gtk.SpinButton)}
        for edge in ('Left', 'Right', 'Bottom'):
            controls[edge + ' edge (px)'].set_value(0)
        self.pump()
        self.assertEqual(app.canvas_size, (before[0] + 24, before[1] + 8))
        self.assertEqual(app.dashboard_rail.rail.translate_coordinates(app.window, 0, 0),
                         (rail_before[0] - 12, rail_before[1]))
        self.assertTrue(app.fit_cards_to_screen())
        self.pump()
        self.assert_fills_canvas()
        app.cancel()
        self.pump()
        self.assertEqual(app.canvas_size, before)

    def test_audio_card_switch(self):
        app = self.app
        app.begin()
        app.samples['audio'] = {'value': {kind: {'options': [('one', 'One'), ('two', 'Two')],
                                                'default': 'one'} for kind in ('sink', 'source')}}
        self.assertTrue(app.toggle_card('audio', True))
        self.pump()
        card = app.cards['audio']
        output, microphone = [line.get_children()[1] for line in card.body.get_children()]
        self.assertEqual(microphone.get_active_id(), 'one')
        with patch.object(self.native, 'select_audio_device') as select, patch.object(app.engine, 'request') as request:
            output.set_active_id('two')
            self.pump()
            select.assert_called_once_with('sink', 'two')
            request.assert_any_call('audio')
        app.cancel()

    def test_share_guidance_and_verified_refresh(self):
        app, Gtk = self.app, self.native.Gtk
        target = '/mnt/test'
        app.settings.data['expected_shares'] = [target]
        app.samples['shares'] = {'value': []}
        app.update_health()
        app.show_health()

        def buttons(widget):
            if isinstance(widget, Gtk.Button):
                yield widget
            elif isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from buttons(child)

        def find(title):
            return next(b for b in buttons(app.drawer) if b.get_label() == title)

        self.assertIs(find('Check again').get_parent(), find('Configure health monitors').get_parent())
        with patch.object(self.native, 'configured_share', return_value=True), patch.object(
                app, 'run_system_setting') as run:
            find('Share disconnected: ' + target).clicked()
            find('Fix now').clicked()
            self.assertEqual(run.call_args.args[:3], ('retry-share', {'target': target}, 'shares'))
        with patch.object(app.engine, 'request') as request:
            find('Check again').clicked()
            request.assert_any_call('shares')
        app.samples['shares']['value'] = [{'target': target}]
        app.update_health()
        self.assertNotIn('Share disconnected: ' + target, [b.get_label() for b in buttons(app.drawer)])

    def test_health_menu_previews_settings_and_applies_only_on_save(self):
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
            app.health_summary.clicked()
            configure = next(widget for widget in descendants(app.drawer)
                             if isinstance(widget, Gtk.Button)
                             and widget.get_label() == 'Configure health monitors')
            configure.clicked()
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

    def test_hub_x_closes_every_page_while_back_traces_history(self):
        app = self.app
        app.open_hub()
        app.open_settings('Appearance')
        app.open_settings('App rail')
        self.assertTrue(app.drawer_history)
        app.close_panel()
        self.assertTrue(app.drawer.get_visible())
        app.close_hub()
        self.assertFalse(app.drawer.get_visible())
        self.assertFalse(app.drawer_history)

    def test_control_hub_centers_sidebar_and_back_keeps_draft(self):
        app, Gtk, Gdk = self.app, self.native.Gtk, self.native.Gdk
        app.edit_button.clicked()
        self.pump()
        self.assertEqual(app.drawer.get_halign(), Gtk.Align.CENTER)
        self.assertEqual(app.drawer.get_valign(), Gtk.Align.CENTER)
        x, y = app.drawer.translate_coordinates(app.window, 0, 0)
        self.assertAlmostEqual(x + app.drawer.get_allocated_width() / 2,
                               app.window.get_allocated_width() / 2, delta=2)
        self.assertAlmostEqual(y + app.drawer.get_allocated_height() / 2,
                               app.window.get_allocated_height() / 2, delta=2)

        actions = app.edit_actions
        self.assertTrue(app.hub_active)
        self.assertIs(actions['Appearance'].get_parent(), actions['Top bar'].get_parent())
        self.assertIs(actions['Decks'].get_parent(), actions['Side bar'].get_parent())
        self.assertIn('Theme Manager', actions)
        search = app.hub_body.get_children()[0].get_children()[0]
        search.set_text('workspace icons')
        self.assertTrue(actions['Top bar'].get_visible())
        self.assertFalse(actions['Layouts'].get_visible())
        search.set_text('')
        self.assertTrue(all(button.get_tooltip_text() for button in actions.values()))
        self.assertNotIn('Colours & transparency', actions)

        actions['Appearance'].clicked()
        self.assertEqual(app.drawer_route[0], 'Appearance')
        app.deck_preferences['appearance']['opacity'] = .49
        self.assertTrue(app.key_press(None, SimpleNamespace(keyval=Gdk.KEY_Escape)))
        self.assertTrue(app.drawer.get_visible())
        self.assertEqual(app.drawer_route[0], 'Edit dashboard')
        self.assertEqual(app.deck_preferences['appearance']['opacity'], .49)
        app.edit_actions['Clock & date'].clicked()
        header = app.drawer.get_children()[0]
        close = next(control for control in header.get_children() if isinstance(control, Gtk.Button))
        close.clicked()
        self.assertFalse(app.drawer.get_visible())
        self.assertIsNone(app.drawer_route)
        self.assertEqual(app.deck_preferences['appearance']['opacity'], .49)
        self.assertEqual(self.native.Settings(self.root).deck_preferences['appearance']['opacity'], .49)

    def test_control_hub_shared_preview_and_direct_routes(self):
        app, Gtk = self.app, self.native.Gtk
        app.visible = False
        with patch.object(app, 'run') as run:
            app.open_app_rail_context_settings()
            self.assertEqual(app.drawer_route[0], 'Side bar')
            self.assertTrue(app.hub_active)
            run.assert_not_called()
        app.visible = True
        app.deck_preferences['appearance']['app_rail_radius'] = 25
        app.open_hub('bar')
        editor = app.hub_bar
        self.assertIsNotNone(editor)
        controls = editor.pages.get_nth_page(0).get_child().get_child().get_children()
        sleek = next(item for item in controls if isinstance(item, Gtk.CheckButton)
                     and item.get_label().startswith('Sleek'))
        sleek.set_active(True)
        app.edit_actions['Appearance'].clicked()
        self.assertTrue(self.native.quicklauncher.effective_bar_preferences(self.root)['sleek'])
        app.edit_actions['Theme Manager'].clicked()
        self.assertIs(app.hub_bar, editor)
        self.assertEqual(editor.pages.get_current_page(), 5)
        app.cancel()
        self.assertFalse(self.native.quicklauncher.bar_preferences(self.root)['sleek'])
        self.assertFalse((self.root / 'bar-preview.json').exists())
        self.assertNotEqual(app.deck_preferences['appearance']['app_rail_radius'], 25)
        app.open_hub('bar')
        app.edit_actions['Side bar'].clicked()
        app.deck_preferences['appearance']['app_rail_radius'] = 25
        app.save()
        self.assertFalse(app.drawer.get_visible())
        self.assertFalse((self.root / 'bar-preview.json').exists())
        self.assertEqual(self.native.Settings(self.root).deck_preferences['appearance']['app_rail_radius'], 25)

    def test_weather_configuration_lives_in_the_centered_card_settings(self):
        app, Gtk = self.app, self.native.Gtk
        app.profile.update(visible=['weather'], layouts={})
        app.build_cards()
        card = app.cards['weather']
        configure = next(child for child in card.body.get_children() if isinstance(child, Gtk.Button))
        configure.clicked()
        self.assertEqual(app.drawer_route[0], 'Weather - Settings')
        self.assertEqual(app.drawer.get_valign(), Gtk.Align.CENTER)
        pane = app.hub_pane
        self.assertGreaterEqual(pane.get_margin_bottom(), 12)
        page = pane.get_child().get_child()
        titles = [child.get_text() for child in page.get_children() if isinstance(child, Gtk.Label)]
        self.assertNotIn('Settings', titles)
        self.assertIn('WEATHER LOCATION', titles)
        self.assertNotIn('Details', titles)
        self.assertLess(titles.index('WEATHER LOCATION'), titles.index('Refresh intervals'))
        self.assertLess(titles.index('Refresh intervals'), titles.index('BACKGROUND COLOUR'))

    def test_system_specs_align_with_system_rows(self):
        app, Gtk = self.app, self.native.Gtk
        app.profile.update(visible=['system'], layouts={})
        app.samples['system_info'] = {'value': {'cpu': 'Fixture processor', 'gpu': 'Fixture graphics'}}
        app.build_cards()
        rows = [widget for widget in app.cards['system'].body.get_children() if isinstance(widget, Gtk.Box)]
        values = {items[0].get_text(): items[1] for row in rows
                  if len(items := row.get_children()) == 2 and all(isinstance(item, Gtk.Label) for item in items)}
        self.assertEqual(list(values), ['CPU', 'GPU', 'Memory', 'Home disk', 'Hostname',
                                         'OS', 'Kernel', 'Uptime', 'Packages'])
        children = app.cards['system'].body.get_children()
        self.assertEqual(children, rows)
        last = children[-1].get_children()
        self.assertEqual(last[0].get_text(), 'Updates')
        self.assertIsInstance(last[1], Gtk.Button)
        for name in ('Hostname', 'CPU', 'GPU', 'Memory', 'Home disk'):
            self.assertEqual(values[name].get_xalign(), 1)

    def test_card_corner_radius_is_previewed_and_saved_per_layout(self):
        app, Gtk = self.app, self.native.Gtk

        def controls(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from controls(child)

        (self.root / 'bar-preferences.json').write_text(json.dumps({'theme': {'style': 'glass'}}))

        def assert_corner(value):
            self.pump()
            cairo = self.native.cairo
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
            Gtk.render_background(app.cards['power'].get_style_context(), cairo.Context(surface), 0, 0, 100, 100)
            alpha = int.from_bytes(surface.get_data()[808:812], sys.byteorder) >> 24
            self.assertEqual(alpha > 0, value == 0)

        def edit_radius(value):
            app.open_settings('Appearance')
            radius = next(widget for widget in controls(app.drawer)
                          if isinstance(widget, Gtk.SpinButton)
                          and widget.get_accessible().get_name() == 'Card corner radius')
            radius.set_value(value)
            self.assertEqual(app.deck_preferences['appearance']['card_radius'], value)
            assert_corner(value)

        edit_radius(0)
        app.cancel()
        self.assertEqual(app.deck_preferences['appearance']['card_radius'], 10)
        edit_radius(26)
        app.save()
        app.reload()
        self.assertEqual(app.deck_preferences['appearance']['card_radius'], 26)
        assert_corner(26)

    def test_process_highlight_follows_selection_and_drawer(self):
        app = self.app
        app.profile.update(visible=['processes'], layouts={})
        app.samples['processes'] = {'value': [
            {'name': 'First', 'pid': 'fixture-1', 'cpu': '4%', 'memory': '1%'},
            {'name': 'Second', 'pid': 'fixture-2', 'cpu': '2%', 'memory': '1%'}]}
        app.build_cards()
        card = app.cards['processes']

        def classes():
            return [button.get_style_context().has_class('process-selected')
                    for button in card.process_list.get_children()]

        self.assertEqual(classes(), [False, False])
        card.process_list.get_children()[0].clicked()
        self.assertEqual(classes(), [True, False])
        card.render_processes()
        self.assertEqual(classes(), [True, False])
        app.close_panel()
        self.assertEqual(classes(), [False, False])
        self.assertTrue(app.health_summary.get_style_context().has_class('health-summary'))
        self.assertEqual(app.healthbar.get_children(), [app.health_summary])

    def test_wallpaper_accent_ignores_old_palette_and_glass_is_reversible(self):
        app, Gtk = self.app, self.native.Gtk
        self.assertFalse(hasattr(app, 'palette_picker'))
        (self.root / 'colors.scss').write_text('$accent: #acccee; $wallpaper_gradient_end: #ff0000;')
        app.apply_appearance()
        self.assertEqual(app.quicklauncher_palette['stops'], ['#acccee', '#acccee'])
        self.assertTrue(app.quicklauncher_palette['buttons']['flat'])
        app.open_settings('Appearance', 'colours')
        glass = next(widget for widget in self.app_rail_controls().values()
                     if isinstance(widget, Gtk.CheckButton) and widget.get_label() == 'Glass cards')
        glass.set_active(False)
        self.assertFalse(app.deck_preferences['appearance']['card_glass'])
        app.cancel()
        self.assertTrue(app.deck_preferences['appearance']['card_glass'])
        app.profile.update(visible=['poedeck'], layouts={})
        app.build_cards()
        self.assertIn('Desktop appearance', [w.get_label() for w in app.cards['poedeck'].body
                                             if isinstance(w, Gtk.Button)])

    def test_favorites_grid_uses_fixed_tiles_and_has_a_launcher(self):
        app, Gtk = self.app, self.native.Gtk
        catalog = [{'id': f'app-{i}.desktop', 'name': f'App {i}', 'icon': ''} for i in range(6)]
        app.receive_apps({'catalog': catalog})
        app.profile['visible'] = ['favorites']
        app.deck_preferences['favorite_apps'] = [item['id'] for item in catalog]
        app.profile['layouts'] = {}
        app.build_cards()
        card = app.cards['favorites']
        grid = card.body.get_children()[0]
        tiles = [child.get_child() for child in grid.get_children()]
        self.assertTrue(all(tile.get_size_request() == (94, 70) for tile in tiles))

        def rows_for_width(fraction):
            app.place_card('favorites', [0, 0, fraction, .8])
            self.pump()
            return len({child.get_allocation().y for child in grid.get_children()})

        self.assertGreater(rows_for_width(.19), rows_for_width(.75))
        launcher = next(child for child in card.content.get_children()[-1].get_children()
                        if child.get_label() == 'All apps')
        with patch.object(app, 'run') as run, patch.object(self.native.shutil, 'which', return_value='/usr/bin/rofi'):
            launcher.clicked()
            run.assert_called_once_with('desktop.py', 'launcher')
        self.assertEqual([child.get_label() for child in launcher.get_parent().get_children()], ['All apps'])
        card.menu_button.clicked()

        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        controls = list(descendants(app.drawer))
        title = next(widget for widget in controls if isinstance(widget, Gtk.Label)
                     and widget.get_style_context().has_class('panel-title'))
        self.assertEqual(title.get_xalign(), .5)
        self.assertEqual(title.get_text(), 'PoeDeck Control Hub  ·  Favorite Apps - Settings')
        self.assertFalse(any(isinstance(widget, Gtk.Button) and widget.get_label() == 'Layout'
                             for widget in controls))
        effects = next(widget for widget in controls if isinstance(widget, Gtk.ComboBoxText)
                       and widget.get_accessible().get_name() == 'Favorite Apps icon effect')
        effects.set_active_id('wiggle')
        self.assertEqual(app.deck_preferences['appearance']['favorite_icon_effect'], 'wiggle')
        opacity = next(widget for widget in controls if isinstance(widget, Gtk.SpinButton)
                       and widget.get_accessible().get_name() == 'Card opacity')
        opacity.set_value(.35)
        self.assertEqual(app.deck_preferences['card_opacity']['favorites'], .35)
        next(widget for widget in controls if isinstance(widget, Gtk.Button)
             and widget.get_label() == 'Add apps').clicked()
        favorite = next(widget for widget in descendants(app.drawer)
                        if isinstance(widget, Gtk.CheckButton) and widget.get_label() == 'App 0')
        favorite.set_active(False)
        self.assertNotIn('app-0.desktop', app.deck_preferences['favorite_apps'])
        app.cancel()
        self.assertIn('app-0.desktop', app.deck_preferences['favorite_apps'])
        self.assertNotIn('favorites', app.deck_preferences.get('card_opacity', {}))
        self.assertEqual(app.deck_preferences['appearance']['favorite_icon_effect'], 'none')

    def test_favorites_order_and_named_rows_survive_reload(self):
        app, Gtk = self.app, self.native.Gtk
        chrome, editor, terminal = ('chrome.desktop', 'editor.desktop', 'terminal.desktop')
        app.receive_apps({'catalog': [
            {'id': chrome, 'name': 'Browser', 'icon': ''}, {'id': editor, 'name': 'Editor', 'icon': ''},
            {'id': terminal, 'name': 'Terminal', 'icon': ''}], 'usage': {editor: 5}})
        app.profile.update(visible=['favorites'], layouts={})
        app.deck_preferences['favorite_apps'] = [terminal, chrome, editor]
        app.build_cards()
        app.cards['favorites'].menu_button.clicked()

        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        def widgets(kind):
            return (widget for widget in descendants(app.drawer) if isinstance(widget, kind))

        next(button for button in widgets(Gtk.Button) if button.get_label() == 'Add apps').clicked()
        description = next(entry for entry in widgets(Gtk.Entry) if entry.get_placeholder_text() == 'Row description')
        description.set_text('Development')
        next(button for button in widgets(Gtk.Button) if button.get_label() == 'Add row').clicked()
        row_choice = next(combo for combo in widgets(Gtk.ComboBoxText)
                          if combo.get_accessible().get_name() == 'Row for Terminal')
        row_choice.set_active(1)
        app.close_panel()
        order_menu = next(menu for menu in widgets(Gtk.MenuButton) if menu.get_label() == 'Order cards')
        sort = next(combo for combo in descendants(order_menu.get_popover())
                    if isinstance(combo, Gtk.ComboBoxText))

        def tile_names():
            return [[child.get_child().get_accessible().get_name() for child in grid.get_children()]
                    for grid in app.cards['favorites'].body.get_children() if isinstance(grid, Gtk.FlowBox)]

        self.assertEqual(tile_names(), [['Terminal'], ['Browser', 'Editor']])
        sort.set_active_id('usage')
        self.assertEqual(tile_names(), [['Terminal'], ['Editor', 'Browser']])
        sort.set_active_id('alphabetical')
        self.assertEqual(tile_names(), [['Terminal'], ['Browser', 'Editor']])
        app.save()
        self.assertFalse(app.move_favorite(editor, 'Development', 'absent.desktop'))
        self.assertEqual(app.deck_preferences['favorite_sort'], 'alphabetical')
        self.assertTrue(app.move_favorite(editor, 'Development', terminal))
        self.pump()
        self.assertEqual(app.deck_preferences['favorite_sort'], 'manual')
        self.assertEqual(tile_names(), [['Editor'], ['Browser', 'Terminal']])
        app.reload()
        self.pump()
        self.assertEqual(tile_names(), [['Editor'], ['Browser', 'Terminal']])
        self.assertEqual(app.deck_preferences['favorite_apps'], [terminal, chrome, editor])

        app.cards['favorites'].menu_button.clicked()
        next(widget for widget in widgets(Gtk.Button) if widget.get_label() == 'Add apps').clicked()
        description = next(entry for entry in widgets(Gtk.Entry) if entry.get_placeholder_text() == 'Row description')
        description.set_text('Reference')
        next(widget for widget in widgets(Gtk.Button) if widget.get_label() == 'Add row').clicked()
        move_up = next(widget for widget in widgets(Gtk.Button)
                       if widget.get_accessible().get_name() == 'Move Reference up')
        move_up.clicked()
        self.assertEqual(app.deck_preferences['favorite_rows'], ['Reference', 'Development'])
        app.save()
        app.reload()
        self.assertEqual(app.deck_preferences['favorite_rows'], ['Reference', 'Development'])

    def test_app_rail_recent_and_favourites_have_different_controls(self):
        app, Gtk = self.app, self.native.Gtk
        app.deck_preferences['appearance']['rail_indicator'] = 'dot'
        recent = {'id': 'recent.desktop', 'name': 'Recent fixture', 'icon': ''}
        pinned = {'id': 'pinned.desktop', 'name': 'Favourite fixture', 'icon': ''}
        other = {'id': 'other.desktop', 'name': 'Other favourite', 'icon': ''}
        running_only = {'id': 'running.desktop', 'name': 'Running fixture', 'icon': ''}
        app.deck_preferences['rail_pins'] = [pinned['id'], other['id']]
        app.receive_apps({'history': [recent, pinned], 'pinned': [pinned, other],
                          'catalog': [recent, pinned, other, running_only], 'running': ['recent.desktop', 'running.desktop']})

        def names():
            return [item.get_accessible().get_name() for item in app.dashboard_rail.rail_body.get_children()
                    if isinstance(item, Gtk.Button)]

        self.assertEqual(app.deck_preferences['appearance']['app_rail_mode'], 'recent')
        self.assertEqual(names(), ['App launcher', 'Favourite fixture', 'Other favourite', 'Recent fixture', 'Running fixture'])
        tile = app.dashboard_rail.rail_targets['recent.desktop'].get_child()
        icon_frame, title = tile.get_children()
        indicator = next(child for child in icon_frame.get_children()
                         if child.get_accessible().get_name() == 'App is open')
        self.assertEqual(indicator.get_halign(), Gtk.Align.END)
        self.assertEqual(indicator.get_valign(), Gtk.Align.END)
        self.assertEqual(title.get_text(), 'Recent fixture')
        recent_tile = app.dashboard_rail.rail_targets['recent.desktop']
        pinned_tile = app.dashboard_rail.rail_targets['pinned.desktop']
        self.assertEqual(app.deck_preferences['appearance']['app_rail_effect'], 'highlight')
        self.assertFalse(recent_tile.get_focus_on_click())
        self.assertTrue(recent_tile.get_can_focus())
        style = recent_tile.get_style_context()
        self.assertTrue(style.has_class('rail-highlight'))

        def tile_background(state):
            surface = self.native.cairo.ImageSurface(self.native.cairo.FORMAT_ARGB32, 24, 24)
            style.save()
            style.set_state(state)
            Gtk.render_background(style, self.native.cairo.Context(surface), 0, 0, 24, 24)
            style.restore()
            return bytes(surface.get_data())

        normal = tile_background(Gtk.StateFlags.PRELIGHT)
        enter = self.native.Gdk.Event.new(self.native.Gdk.EventType.ENTER_NOTIFY)
        enter.detail = self.native.Gdk.NotifyType.NONLINEAR
        recent_tile.emit('enter-notify-event', enter)
        self.assertTrue(style.has_class('rail-icon-hovered'))
        hovered = tile_background(Gtk.StateFlags.PRELIGHT)
        self.assertNotEqual(normal, hovered)
        self.pump(.3)
        self.assertFalse(style.has_class('rail-icon-hovered'))
        self.assertEqual(normal, tile_background(Gtk.StateFlags.PRELIGHT))
        with patch.object(app, 'run') as run:
            recent_tile.clicked()
            run.assert_called_once_with('desktop.py', 'launch', 'recent.desktop')
            self.assertTrue(style.has_class('rail-icon-activated'))
            self.assertNotEqual(hovered, tile_background(Gtk.StateFlags.PRELIGHT))
            self.assertFalse(pinned_tile.get_style_context().has_class('rail-icon-activated'))
            self.pump(.4)
            self.assertFalse(style.has_class('rail-icon-activated'))
        with patch.object(app, 'change_rail_favourites') as change:
            actions = dict(app.app_rail_actions())
            self.assertEqual(list(actions), ['Switch to Favourites', 'Edit Rail', 'Clean recent apps'])
            actions['Clean recent apps']()
            change.assert_called_once_with('recent-clean')
        self.pump()
        with patch.object(app, 'change_rail_favourites') as change:
            tile = app.dashboard_rail.rail_targets['recent.desktop']
            point = tile.translate_coordinates(app.dashboard_rail.rail, 1, 1)
            actions = dict(app.app_rail_actions(app.rail_target_at(app.dashboard_rail, *point)))
            self.assertEqual(list(actions), ['Pin to rail'])
            actions['Pin to rail']()
            change.assert_called_once_with('pin-add', 'recent.desktop')
        recent_width = app.dashboard_rail.rail.get_allocated_width()
        dict(app.app_rail_actions())['Switch to Favourites']()
        self.pump()
        self.assertEqual(app.dashboard_rail.rail.get_allocated_width(), recent_width)
        self.assertEqual(names(), ['App launcher', 'Recent fixture', 'Running fixture', 'Favourite fixture', 'Other favourite'])
        self.assertEqual(app.deck_preferences['appearance']['app_rail_mode'], 'favorites')
        find = app.dashboard_rail.rail_body.get_children()[0]
        first = app.dashboard_rail.rail_targets['pinned.desktop']
        self.assertEqual(find.get_child().get_children()[0].get_pixel_size(),
                         first.get_child().get_children()[0].get_pixel_size())
        self.assertEqual(find.get_allocated_width(), first.get_allocated_width())
        self.assertEqual(find.get_allocated_height(), first.get_allocated_height())
        with patch.object(app, 'change_rail_favourites') as change:
            tile = app.dashboard_rail.rail_targets['pinned.desktop']
            point = tile.translate_coordinates(app.dashboard_rail.rail, 1, 1)
            actions = dict(app.app_rail_actions(app.rail_target_at(app.dashboard_rail, *point)))
            self.assertEqual(list(actions), ['Unpin from rail'])
            actions['Unpin from rail']()
            change.assert_called_once_with('pin-remove', 'pinned.desktop')
        actions = dict(app.app_rail_actions())
        self.assertEqual(list(actions), ['Switch to Recent', 'Edit Rail', 'Add apps'])
        actions['Add apps']()
        self.assertEqual(app.drawer_route[0], 'Add favourites')
        entries = app.drawer.get_children()[2].get_child().get_child().get_children()[-1]
        self.assertEqual([entry.get_child().get_accessible().get_name() for entry in entries.get_children()], ['Recent fixture', 'Running fixture'])
        with patch.object(app, 'change_rail_favourites') as change:
            entries.get_children()[0].get_child().clicked()
            change.assert_called_once_with('pin-add', 'recent.desktop')
        app.close_panel()
        app.reload()
        self.assertEqual(app.deck_preferences['appearance']['app_rail_mode'], 'favorites')
        self.assertEqual(names(), ['App launcher', 'Recent fixture', 'Running fixture', 'Favourite fixture', 'Other favourite'])
        dict(app.app_rail_actions())['Switch to Recent']()
        app.reload()
        self.assertEqual(app.deck_preferences['appearance']['app_rail_mode'], 'recent')
        self.assertEqual(names(), ['App launcher', 'Favourite fixture', 'Other favourite', 'Recent fixture', 'Running fixture'])

    def test_rail_pin_drop_inserts_and_preserves_intervening_order(self):
        app = self.app
        catalog = [{'id': f'{name}.desktop', 'name': name, 'icon': ''} for name in 'ABCD']
        pins = [item['id'] for item in catalog]
        app.deck_preferences['rail_pins'] = pins.copy()
        app.receive_apps({'catalog': catalog})
        self.pump()
        view = app.dashboard_rail
        first, second, third, last = pins
        target = view.rail_targets[first]
        source = view.rail_targets[last]
        point = target.translate_coordinates(view.rail, 2, 2)
        self.assertEqual(app.rail_pin_drop_location(view, source, *point), (first, 'top'))
        lower = target.translate_coordinates(view.rail, 2, target.get_allocated_height() - 2)
        self.assertEqual(app.rail_pin_drop_location(view, source, *lower), (first, 'bottom'))
        Gtk, Gdk = self.native.Gtk, self.native.Gdk
        with patch.object(Gtk, 'drag_set_icon_surface') as icon, \
             patch.object(Gtk, 'drag_get_source_widget', return_value=source), \
             patch.object(Gdk, 'drag_status'), patch.object(Gtk, 'drag_finish') as finish:
            app.begin_rail_drag(source, None, view)
            self.assertTrue(view.rail_dragging)
            icon.assert_called_once()
            app.rail_drag_motion(view, None, *point, 1)
            self.assertTrue(target.get_style_context().has_class('rail-drop-top'))
            self.assertTrue(app.drop_rail_pin(view, None, *point, 1))
            finish.assert_called_once_with(None, True, False, 1)
            app.end_rail_drag(source, None, view)
        self.pump()
        self.assertEqual(app.deck_preferences['rail_pins'], [last, first, second, third])
        self.assertTrue(app.change_rail_favourites('pin-move', first, third, 'bottom'))
        app.reload()
        self.assertEqual(app.deck_preferences['rail_pins'], [last, second, third, first])

    def test_empty_favourites_picker_can_recover_from_no_matches(self):
        app, Gtk = self.app, self.native.Gtk
        editor = {'id': 'editor.desktop', 'name': 'Editor', 'icon': ''}
        long_name = {'id': 'long.desktop', 'name': 'Long application name ' * 20, 'icon': ''}
        app.receive_apps({'catalog': [editor, long_name], 'pinned': []})
        dict(app.app_rail_actions())['Switch to Favourites']()
        find, = app.dashboard_rail.rail_body.get_children()
        self.assertEqual(find.get_accessible().get_name(), 'App launcher')
        find.clicked()
        search = app.rail_favourites_search
        self.pump()
        width = search.get_allocated_width()
        height = app.drawer.get_allocated_height()
        x, _ = search.translate_coordinates(app.overlay, 0, 0)
        self.assertAlmostEqual(x + width / 2, app.overlay.get_allocated_width() / 2, delta=1)
        self.assertLessEqual(app.drawer.get_allocated_width(), app.drawer.get_size_request().width)
        search.set_text('zzzz')
        self.pump(.35)
        self.assertIs(app.rail_favourites_search, search)
        self.assertTrue(search.get_mapped())
        self.assertGreater(search.get_allocated_height(), 1)
        self.assertEqual(search.get_allocated_width(), width)
        self.assertEqual(app.drawer.get_allocated_height(), height)
        entries = app.drawer.get_children()[2].get_child().get_child().get_children()[-1]
        self.assertFalse(entries.get_children()[0].get_child_visible())
        children = []
        entries.forall(children.append)
        self.assertTrue(any(isinstance(child, Gtk.Label) and child.get_mapped()
                            and child.get_text() == 'No apps match your search'
                            for child in children))
        search.set_text('editor')
        self.pump(.35)
        self.assertTrue(entries.get_children()[0].get_child_visible())
        self.assertEqual(search.get_allocated_width(), width)
        control = entries.get_children()[0].get_child()
        with patch.object(app, 'run') as launch:
            control.clicked()
            launch.assert_called_once_with('desktop.py', 'launch', editor['id'])
        with patch.object(app, 'show_rail_context_menu') as menu:
            event = self.native.Gdk.Event.new(self.native.Gdk.EventType.BUTTON_PRESS)
            event.button = 3
            self.assertTrue(control.emit('button-press-event', event))
            actions = dict(menu.call_args.args[2])
            actions['Pin to rail']()
            control.emit('button-press-event', event)
            unpin = dict(menu.call_args.args[2])
            self.assertEqual(list(unpin), ['Unpin from rail'])
            unpin['Unpin from rail']()
            self.assertNotIn(editor['id'], app.deck_preferences['rail_pins'])
            actions['Pin to rail']()
        find, tile = app.dashboard_rail.rail_body.get_children()
        self.assertEqual(find.get_accessible().get_name(), 'App launcher')
        self.assertIs(tile, app.dashboard_rail.rail_targets[editor['id']])
        self.assertTrue(entries.get_children()[0].get_child_visible())
        app.reload()
        self.assertEqual(app.deck_preferences['rail_pins'], [editor['id']])

    def app_rail_controls(self):
        app, Gtk = self.app, self.native.Gtk

        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        return {widget.get_accessible().get_name(): widget for widget in descendants(app.drawer)
                if isinstance(widget, (Gtk.ComboBoxText, Gtk.SpinButton, Gtk.CheckButton))}

    def test_joined_rail_shares_bar_style_without_overwriting_bottom_rail(self):
        app = self.app
        app.deck_preferences['appearance'].update(show_recent_apps=True, app_rail_position='left',
            app_rail_radius=6, app_rail_blur=False, app_rail_opacity=.2, app_rail_edge=True,
            app_rail_transparent_border=True)
        settings = app.surface_settings()
        style = dict(settings[-1], rounding=32, blur=True, transparentBorder=True,
                     edgeHighlight=True, opacity=75)
        theme = dict(settings[2], keep=['bar'])
        with patch.object(app, 'surface_settings', return_value=(*settings[:2], theme, True, False, 39, style)):
            app.apply_appearance()
            app.open_settings('App rail')
            controls = self.app_rail_controls()
            self.assertEqual(app.rail_radius, 19.5)
            self.assertTrue(app.rail_blur)
            self.assertEqual(app.rail_edge_alpha, .75)
            self.assertFalse(controls['Rail rounding'].get_parent().get_parent().get_visible())
            controls['Position'].set_active_id('bottom')
            self.assertTrue(controls['Rail rounding'].get_parent().get_parent().get_visible())
            self.assertEqual(app.rail_radius, 6)
            self.assertFalse(app.rail_blur)
            self.assertEqual(app.rail_edge_alpha, .2)
            style.update(rounding=0, edgeHighlight=False)
            controls['Position'].set_active_id('right')
            self.assertEqual(app.rail_radius, 0)
            self.assertEqual(app.rail_edge_alpha, 0)
            self.assertEqual(app.deck_preferences['appearance']['app_rail_radius'], 6)
        app.cancel()

    def test_rail_sliders_share_adjustments_and_cancel(self):
        app, Gtk = self.app, self.native.Gtk
        original = app.deck_preferences['appearance']['app_rail_opacity']
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        for name, value in [('Rail opacity', .28), ('Rail rounding', 11), ('App box opacity', .33)]:
            spin = controls[name]
            slider = next(w for w in spin.get_parent().get_children() if isinstance(w, Gtk.Scale))
            self.assertEqual(slider.get_adjustment(), spin.get_adjustment())
            slider.set_value(value)
            self.assertAlmostEqual(spin.get_value(), value)
        self.assertAlmostEqual(app.deck_preferences['appearance']['app_rail_opacity'], .28)
        app.cancel()
        self.assertEqual(app.deck_preferences['appearance']['app_rail_opacity'], original)

    def test_system_radius_is_visual_only(self):
        app = self.app
        appearance = app.deck_preferences['appearance']
        saved = dict(appearance)
        for radius in (12, 0):
            app.system_radius = radius
            app.apply_appearance()
            self.assertEqual(app.quicklauncher_palette['systemRadius'], radius)
            self.assertEqual(app.rail_radius, radius)
            self.assertEqual(appearance, saved)

    def test_software_blur_paints_wallpaper(self):
        app, native = self.app, self.native
        path = self.root / 'wallpaper.png'
        surface = native.cairo.ImageSurface(native.cairo.FORMAT_ARGB32, 120, 60)
        cr = native.cairo.Context(surface)
        cr.set_source_rgb(1, 0, 0)
        cr.paint()
        surface.write_to_png(str(path))
        with patch.object(native.theme_manager, 'wallpaper', return_value=str(path)):
            app.load_wallpaper_sample(8)
            app.wallpaper_source(cr, 0, 0)
            self.assertEqual(cr.get_source().get_filter(), native.cairo.FILTER_BILINEAR)
            cr.paint()
            app.load_wallpaper_sample(0)
            self.assertIsNone(app.wallpaper_sample)

    def test_shared_blur_slider_across_hub_pages(self):
        app = self.app
        with patch.object(self.native.quicklauncher, 'is_hyprland', return_value=False):
            app.open_settings('App rail')
            rail = self.app_rail_controls()['Frame blur strength']
            rail.set_value(7)
            app.open_hub('bar')
            bar = self.app_rail_controls()['Frame blur strength']
            self.assertEqual(bar.get_value_as_int(), 7)
            bar.set_value(3)
            app.open_settings('App rail')
            self.assertEqual(self.app_rail_controls()['Frame blur strength'].get_value_as_int(), 3)
            app.cancel()

    def test_rail_blur_preview_cancel_and_save(self):
        app = self.app
        for commit in (False, True):
            app.open_settings('App rail')
            blur = self.app_rail_controls()['Blur behind the rail']
            self.assertFalse(blur.get_active())
            blur.set_active(True)
            self.assertTrue(app.deck_preferences['appearance']['app_rail_blur'])
            if commit:
                app.save()
            else:
                app.cancel()
            app.reload()
            self.assertEqual(app.deck_preferences['appearance']['app_rail_blur'], commit)

    def test_app_rail_position_and_appearance_preview_and_save(self):
        app, Gtk = self.app, self.native.Gtk
        app.deck_preferences['appearance']['rail_indicator'] = 'dot'
        app.edit_menu()
        app.edit_actions['Side bar'].clicked()
        controls = self.app_rail_controls()
        recent = {'id': 'fixture.desktop', 'name': 'A long application label', 'icon': ''}
        app.deck_preferences['rail_pins'] = [recent['id']]
        app.receive_apps({'history': [recent], 'pinned': [recent], 'catalog': [recent], 'running': ['fixture.desktop']})
        controls['Side rail width'].set_value(64)
        self.pump()
        recent_width = app.dashboard_rail.rail.get_allocated_width()
        self.assertEqual(app.dashboard_rail.rail.get_size_request().width, 64)
        self.assertLessEqual(recent_width, 64)
        controls['Show apps'].set_active_id('favorites')
        self.pump()
        self.assertEqual(app.dashboard_rail.rail.get_allocated_width(), recent_width)
        controls['Side rail width'].set_value(90)
        self.assertEqual(app.dashboard_rail.rail.get_size_request().width, 90)
        controls['App box rounding'].set_value(3)
        controls['Position'].set_active_id('right')
        controls['Alignment'].set_active_id('end')
        self.pump()
        viewport = app.dashboard_rail.rail_scroll.get_child()
        _, tile_y = app.dashboard_rail.rail_body.translate_coordinates(viewport, 0, 0)
        self.assertGreater(tile_y, viewport.get_allocated_height() / 2)
        self.assertIs(app.main.get_children()[-1], app.dashboard_rail.rail)
        self.assertEqual(app.main.get_orientation(), Gtk.Orientation.HORIZONTAL)
        controls['Position'].set_active_id('bottom')
        self.assertEqual(app.main.get_orientation(), Gtk.Orientation.VERTICAL)
        self.assertEqual(app.dashboard_rail.rail_body.get_orientation(), Gtk.Orientation.HORIZONTAL)
        controls['Bottom rail width (%)'].set_value(35)
        self.pump()
        self.assertAlmostEqual(app.dashboard_rail.rail.get_allocated_width(), app.main.get_allocated_width() * .35, delta=1)
        controls['Bottom rail width (%)'].set_value(60)
        controls['Bottom rail height (px)'].set_value(130)
        controls['Alignment'].set_active_id('center')
        controls['App text size'].set_value(18)
        controls['App icon size'].set_value(48)
        self.pump()
        self.assertAlmostEqual(app.dashboard_rail.rail.get_allocated_width(), app.main.get_allocated_width() * .6, delta=1)
        bottom_height = controls['Bottom rail height (px)'].get_value_as_int()
        self.assertEqual(bottom_height, 130)
        self.assertEqual(app.dashboard_rail.rail.get_allocated_height(), bottom_height)
        tile = app.dashboard_rail.rail_targets[recent['id']]
        icon_frame, title = tile.get_child().get_children()
        find = app.dashboard_rail.rail_body.get_children()[0]
        self.assertEqual(find.get_allocated_width(), tile.get_allocated_width())
        self.assertEqual(find.get_child().get_children()[0].get_pixel_size(),
                         icon_frame.get_child().get_pixel_size())
        indicator = next(child for child in icon_frame.get_children()
                         if child.get_accessible().get_name() == 'App is open')
        dot_x, dot_y = indicator.translate_coordinates(icon_frame, 0, 0)
        self.assertTrue(indicator.get_mapped())
        self.assertEqual(dot_x + indicator.get_allocated_width(), icon_frame.get_allocated_width())
        self.assertEqual(dot_y + indicator.get_allocated_height(), icon_frame.get_allocated_height())
        _, title_y = title.translate_coordinates(icon_frame, 0, 0)
        self.assertGreaterEqual(title_y, icon_frame.get_allocated_height())
        tile_x, _ = app.dashboard_rail.rail_body.translate_coordinates(app.dashboard_rail.rail, 0, 0)
        self.assertAlmostEqual(tile_x + app.dashboard_rail.rail_body.get_allocated_width() / 2,
                               app.dashboard_rail.rail.get_allocated_width() / 2, delta=1)
        pinned = [{'id': f'app-{index}.desktop', 'name': f'App {index}', 'icon': ''}
                  for index in range(24)]
        app.deck_preferences['rail_pins'] = [item['id'] for item in pinned]
        app.receive_apps({'history': [recent], 'pinned': pinned, 'catalog': [recent, *pinned]})
        self.pump()
        scrollbar = app.dashboard_rail.rail_scroll.get_hadjustment()
        self.assertGreater(scrollbar.get_upper(), scrollbar.get_page_size())
        scrollbar.set_value(scrollbar.get_upper() - scrollbar.get_page_size())
        last_tile = app.dashboard_rail.rail_body.get_children()[-1]
        tile_x, _ = last_tile.translate_coordinates(app.dashboard_rail.rail_scroll, 0, 0)
        self.assertGreaterEqual(tile_x, 0)
        self.assertLessEqual(tile_x + last_tile.get_allocated_width(), app.dashboard_rail.rail_scroll.get_allocated_width())
        controls['Show app names'].set_active(False)
        first_tile = app.dashboard_rail.rail_targets[pinned[0]['id']]
        icon_box = first_tile.get_child()
        self.assertFalse(any(isinstance(widget, Gtk.Label) for widget in icon_box.get_children()))
        self.assertEqual(first_tile.get_accessible().get_name(), 'App 0')
        self.assertIn('App 0', first_tile.get_tooltip_text())
        controls['Rail opacity'].set_value(.24)
        controls['App box opacity'].set_value(.35)
        controls['App animation'].set_active_id('wiggle')
        app.save()
        app.reload()
        self.assertEqual(app.deck_preferences['appearance']['app_rail_position'], 'bottom')
        self.assertEqual(app.deck_preferences['appearance']['app_rail_width'], 90)
        self.assertAlmostEqual(app.deck_preferences['appearance']['app_rail_opacity'], .24)
        self.assertEqual(app.deck_preferences['appearance']['app_rail_bottom_width'], 60)
        self.assertEqual(app.deck_preferences['appearance']['app_rail_bottom_height'], bottom_height)
        self.assertEqual(app.deck_preferences['appearance']['app_rail_alignment'], 'center')
        self.assertEqual(app.deck_preferences['appearance']['recent_text_size'], 18)
        self.assertEqual(app.deck_preferences['appearance']['recent_icon_size'], 48)
        self.assertFalse(app.deck_preferences['appearance']['app_rail_show_names'])
        self.assertEqual(app.deck_preferences['appearance']['app_tile_radius'], 3)
        self.assertEqual(app.deck_preferences['appearance']['app_tile_opacity'], .35)
        self.assertEqual(app.deck_preferences['appearance']['app_rail_effect'], 'wiggle')

    def test_bottom_rail_fits_selected_icon_size_with_labels_and_animation(self):
        app, Gtk = self.app, self.native.Gtk
        app.deck_preferences['appearance']['rail_indicator'] = 'dot'
        item = {'id': 'fixture.desktop', 'name': 'Fixture app', 'icon': ''}
        app.receive_apps({'history': [item], 'running': [item['id']]})
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        controls['Position'].set_active_id('bottom')
        controls['Bottom rail height (px)'].set_value(75)
        controls['App text size'].set_value(14)
        controls['App icon size'].set_value(40)

        def tile_parts():
            content = app.dashboard_rail.rail_targets['fixture.desktop'].get_child()
            frame = content.get_children()[0]
            image = next(child for child in frame.get_children() if isinstance(child, Gtk.Image))
            indicator = next(child for child in frame.get_children()
                             if child.get_accessible().get_name() == 'App is open')
            return content, frame, image, indicator

        self.pump()
        content, frame, image, indicator = tile_parts()
        self.assertEqual(image.get_pixel_size(), 40)
        dot_x, _ = indicator.translate_coordinates(frame, 0, 0)
        image_x, _ = image.translate_coordinates(frame, 0, 0)
        self.assertGreaterEqual(dot_x - image_x - image.get_allocated_width(), 4)
        controls['Show app names'].set_active(False)
        self.pump()
        self.assertEqual(tile_parts()[2].get_pixel_size(), 40)
        controls['Show app names'].set_active(True)
        controls['App icon size'].set_value(70)
        self.pump()
        self.assertEqual(tile_parts()[2].get_pixel_size(), 70)
        controls['App animation'].set_active_id('bounce')
        self.pump()
        self.assertGreater(app.dashboard_rail.rail.get_allocated_height(), 75)
        tile = app.dashboard_rail.rail_targets['fixture.desktop']
        _, tile_y = tile.translate_coordinates(app.dashboard_rail.rail_scroll, 0, 0)
        self.assertGreaterEqual(tile_y, 0)
        self.assertLessEqual(tile_y + tile.get_allocated_height(), app.dashboard_rail.rail_scroll.get_allocated_height())

    def test_compact_bottom_rail_scales_icons_when_shrunk(self):
        app, Gtk = self.app, self.native.Gtk
        app.deck_preferences['appearance']['rail_indicator'] = 'dot'
        item = {'id': 'fixture.desktop', 'name': 'Fixture app', 'icon': ''}
        app.receive_apps({'history': [item]})
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        controls['Position'].set_active_id('bottom')
        controls['Show app names'].set_active(False)
        controls['App icon size'].set_value(24)
        controls['App animation'].set_active_id('bounce')

        for height, expected_icon in ((40, 24), (32, 20), (40, 24), (48, 24), (80, 24)):
            controls['Bottom rail height (px)'].set_value(height)
            self.pump()
            self.assertEqual(app.dashboard_rail.rail.get_allocated_height(), height)
            tile = app.dashboard_rail.rail_body.get_children()[0].get_child()
            image = tile.get_children()[0].get_children()[0]
            self.assertIsInstance(image, Gtk.Image)
            self.assertEqual(image.get_pixel_size(), expected_icon)
            self.assertEqual(app.deck_preferences['appearance']['recent_icon_size'], 24)

        controls['Bottom rail height (px)'].set_value(40)
        controls['App icon size'].set_value(28)
        self.pump()
        self.assertEqual(app.dashboard_rail.rail.get_allocated_height(), 40)
        app_tile = app.dashboard_rail.rail_body.get_children()[0]
        image = app_tile.get_child().get_children()[0].get_children()[0]
        self.assertEqual(image.get_pixel_size(), 28)
        _, tile_y = app_tile.translate_coordinates(app.dashboard_rail.rail, 0, 0)
        gap = app.dashboard_rail.rail.get_allocated_height() - tile_y - app_tile.get_allocated_height()
        self.assertEqual(gap, 4)

        controls['Bottom rail height (px)'].set_value(80)
        controls['App icon size'].set_value(40)
        self.pump()
        self.assertEqual(controls['Bottom rail height (px)'].get_value_as_int(), 80)
        self.assertEqual(app.dashboard_rail.rail.get_allocated_height(), 80)

    def test_rail_text_and_icons_only_grow_to_fit(self):
        app = self.app
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        controls['Show app names'].set_active(True)
        width, font = controls['Side rail width'], controls['App text size']
        width.set_value(55)
        font.set_value(8)
        self.assertEqual(width.get_value_as_int(), 55)
        font.set_value(32)
        grown = width.get_value_as_int()
        self.assertGreater(grown, 55)
        font.set_value(8)
        self.assertEqual(width.get_value_as_int(), grown)
        controls['Position'].set_active_id('bottom')
        height = controls['Bottom rail height (px)']
        height.set_value(40)
        font.set_value(30)
        grown = height.get_value_as_int()
        self.assertGreater(grown, 40)
        font.set_value(7)
        self.assertEqual(height.get_value_as_int(), grown)
        app.save()
        app.reload()
        self.assertEqual(app.deck_preferences['appearance']['app_rail_bottom_height'], grown)

    def test_side_rail_width_and_icon_size_are_linked(self):
        app = self.app
        app.deck_preferences['appearance']['rail_indicator'] = 'dot'
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        controls['Position'].set_active_id('right')
        controls['Side rail width'].set_value(64)
        controls['App animation'].set_active_id('bounce')
        controls['App icon size'].set_value(36)
        fixture = {'id': 'fixture.desktop', 'name': 'Fixture', 'icon': 'application-x-executable'}
        app.receive_apps({'history': [fixture], 'running': ['fixture.desktop'], 'workspaces': {
            'active': '1', 'items': [{'key': '1', 'name': '1', 'apps': [fixture]}]}})
        self.pump()
        self.assertEqual(app.dashboard_rail.rail.get_allocated_width(), 64)
        icon_frame = app.dashboard_rail.rail_targets['fixture.desktop'].get_child().get_children()[0]
        icon = icon_frame.get_child().get_children()[0]
        self.assertEqual(icon.get_pixel_size(), 36)
        controls['Side rail width'].set_value(44)
        self.pump()
        self.assertEqual(app.dashboard_rail.rail.get_allocated_width(), 44)
        icon_frame = app.dashboard_rail.rail_targets['fixture.desktop'].get_child().get_children()[0]
        self.assertLess(icon_frame.get_child().get_children()[0].get_pixel_size(), 36)
        self.assertEqual(controls['App icon size'].get_value_as_int(), 36)
        controls['App icon size'].set_value(42)
        self.assertEqual(controls['Side rail width'].get_value_as_int(), 68)

    def test_rail_remembers_sizes_for_each_position_after_reload(self):
        app = self.app
        app.open_settings('App rail')
        controls = self.app_rail_controls()

        def side_sizes():
            return (controls['Side rail width'].get_value_as_int(),
                    controls['App icon size'].get_value_as_int())

        def bottom_sizes():
            return (controls['Bottom rail width (%)'].get_value_as_int(),
                    controls['Bottom rail height (px)'].get_value_as_int(),
                    controls['App icon size'].get_value_as_int())

        controls['Position'].set_active_id('left')
        controls['Side rail width'].set_value(130)
        left = side_sizes()
        controls['Position'].set_active_id('right')
        self.assertEqual(side_sizes(), left)
        controls['Side rail width'].set_value(150)
        controls['App icon size'].set_value(left[1] + 10)
        right = side_sizes()
        controls['Position'].set_active_id('bottom')
        self.assertEqual(bottom_sizes()[2], right[1])
        controls['Bottom rail height (px)'].set_value(88)
        controls['Bottom rail width (%)'].set_value(50)
        bottom = bottom_sizes()
        self.assertEqual(right[1], bottom[2])
        controls['App icon size'].set_value(right[1] + 4)
        bottom = bottom_sizes()

        app.save()
        app.reload()
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        self.assertEqual(bottom_sizes(), bottom)
        for position, expected in (('left', left), ('right', right)):
            controls['Position'].set_active_id(position)
            self.assertEqual(side_sizes(), expected)
        controls['Position'].set_active_id('bottom')
        self.assertEqual(bottom_sizes(), bottom)
        app.cancel()

    def test_app_rail_workspace_strip_shows_logo_only_when_dashboard_enabled(self):
        app, Gtk = self.app, self.native.Gtk
        assets = Path(__file__).resolve().parents[1] / 'assets'
        for name in ('workspace-logo-dark.png', 'workspace-logo-light.png'):
            (self.root / name).write_bytes((assets / name).read_bytes())
        workspaces = {'active': '2', 'items': [{'key': '2', 'name': '2', 'apps': []}]}
        app.receive_apps({'workspaces': workspaces})
        home = app.dashboard_rail.workspace_buttons.get_children()[0]
        self.assertIn('PoeDeck', home.get_tooltip_text())
        icon = next(child for child in home.get_child().get_children() if isinstance(child, Gtk.Image))
        size = icon.get_pixbuf().get_width()
        self.assertLessEqual(size, 22)
        light = self.native.application_icon(str(self.root / 'workspace-logo-light.png'), size)
        self.assertEqual(icon.get_pixbuf().get_pixels(), light.get_pixbuf().get_pixels())
        workspaces['active'] = '1'
        app.render_app_rail()
        home = app.dashboard_rail.workspace_buttons.get_children()[0]
        icon = next(child for child in home.get_child().get_children() if isinstance(child, Gtk.Image))
        dark = self.native.application_icon(str(self.root / 'workspace-logo-dark.png'), size)
        self.assertEqual(icon.get_pixbuf().get_pixels(), dark.get_pixbuf().get_pixels())
        workspaces['active'] = '2'
        marker = self.root / 'disabled'
        marker.touch()
        app.render_app_rail()
        self.assertEqual(len(app.dashboard_rail.workspace_buttons.get_children()), 1)
        workspaces['items'].append({'key': '1', 'name': '1', 'apps': [
            {'name': 'Editor', 'icon': 'accessories-text-editor'}]})
        app.render_app_rail()
        home = next(button for button in app.dashboard_rail.workspace_buttons.get_children()
                    if button.get_accessible().get_name() == 'Workspace 1')
        self.assertIn('Editor', home.get_tooltip_text())
        marker.unlink()
        app.render_app_rail()
        self.assertIn('PoeDeck', app.dashboard_rail.workspace_buttons.get_children()[0].get_tooltip_text())

    def test_app_rail_workspace_strip_highlights_and_switches(self):
        app, Gtk = self.app, self.native.Gtk
        workspaces = {'active': '3', 'items': [
            {'key': '2', 'name': '2', 'apps': [
                {'name': 'Firefox', 'icon': 'firefox'}, {'name': 'Files', 'icon': 'system-file-manager'},
            ]},
            {'key': '3', 'name': '3', 'apps': []},
            {'key': '5', 'name': '5', 'apps': []},
        ]}
        app.receive_apps({'workspaces': workspaces, 'history': [
            {'id': 'firefox.desktop', 'name': 'Firefox', 'icon': 'firefox'},
        ]})
        self.pump()
        first, second = app.dashboard_rail.workspace_buttons.get_children()
        self.assertTrue(second.get_style_context().has_class('rail-workspace-current'))
        self.assertIn('Firefox', first.get_tooltip_text())
        with patch.object(app, 'run') as run:
            first.clicked()
            run.assert_called_once_with('desktop.py', 'workspace', '2')
        app.receive_apps({**app.app_lists, 'workspaces': {**workspaces, 'active': '2'}})
        self.assertTrue(app.dashboard_rail.workspace_buttons.get_children()[0].get_style_context().has_class('rail-workspace-current'))
        app.open_settings('App rail')
        controls = self.app_rail_controls()
        controls['Position'].set_active_id('left')
        controls['Side rail width'].set_value(80)
        self.pump()
        first = app.dashboard_rail.workspace_buttons.get_children()[0]
        icons = [child for child in first.get_child().get_children() if isinstance(child, Gtk.Image)]
        self.assertEqual(len(icons), 2)
        self.assertEqual(app.dashboard_rail.rail.get_allocated_width(), 80)
        self.assertEqual(len(app.dashboard_rail.workspace_buttons.get_children()), 1)
        controls['Show empty workspaces'].set_active(True)
        buttons = app.dashboard_rail.workspace_buttons.get_children()
        self.assertEqual(len(buttons), 5)
        self.assertEqual(buttons[0].get_accessible().get_name(), 'Workspace 1')
        self.assertEqual(buttons[-1].get_accessible().get_name(), 'Workspace 5')
        with patch.object(app, 'run') as run:
            buttons[-1].clicked()
            run.assert_called_once_with('desktop.py', 'workspace', '5')
        extra = [
            {'key': '6', 'name': '6', 'apps': [{'name': 'Terminal', 'icon': 'utilities-terminal'}]},
            {'key': '7', 'name': '7', 'apps': []},
        ]
        app.receive_apps({**app.app_lists, 'workspaces': {**workspaces, 'active': '2',
                                                           'items': workspaces['items'] + extra}})
        buttons = app.dashboard_rail.workspace_buttons.get_children()
        self.assertEqual(len(buttons), 6)
        self.assertEqual(buttons[-1].get_accessible().get_name(), 'Workspace 6')
        controls['Show empty workspaces'].set_active(False)
        self.assertEqual(len(app.dashboard_rail.workspace_buttons.get_children()), 2)
        controls['Position'].set_active_id('bottom')
        self.pump()
        self.assertEqual(app.dashboard_rail.workspace_buttons.get_orientation(), Gtk.Orientation.HORIZONTAL)
        self.assertFalse(app.dashboard_rail.workspace_divider.get_visible())

        def center(widget):
            x, y = widget.translate_coordinates(app.dashboard_rail.rail_layout, 0, 0)
            return x + widget.get_allocated_width() / 2, y + widget.get_allocated_height()

        for alignment in ('start', 'center', 'end'):
            controls['Alignment'].set_active_id(alignment)
            self.pump()
            apps_x, apps_y = center(app.dashboard_rail.rail_scroll)
            workspaces_x, workspaces_y = center(app.dashboard_rail.workspace_strip)
            middle = app.dashboard_rail.rail_layout.get_allocated_width() / 2
            midpoint = apps_x if alignment == 'center' else workspaces_x
            self.assertAlmostEqual(midpoint, middle, delta=9)
            self.assertAlmostEqual(apps_y, workspaces_y, delta=1)
            if alignment in ('center', 'end'):
                self.assertGreater(apps_x, workspaces_x)
            else:
                self.assertLess(apps_x, workspaces_x)
        app.receive_apps({**app.app_lists, 'history': [
            {'id': f'app-{i}.desktop', 'name': f'App {i}', 'icon': ''} for i in range(12)
        ]})
        controls['Bottom rail width (%)'].set_value(20)
        for alignment in ('start', 'center', 'end'):
            controls['Alignment'].set_active_id(alignment)
            self.pump()
            scrollbar = app.dashboard_rail.rail_scroll.get_hadjustment()
            self.assertGreater(scrollbar.get_upper(), scrollbar.get_page_size())
            self.assertGreaterEqual(app.dashboard_rail.workspace_strip.get_allocated_width(), 35)
        controls['Show workspace strip'].set_active(False)
        self.assertFalse(app.dashboard_rail.workspace_strip.get_visible())

    def test_recent_apps_rail_can_be_hidden_and_restored(self):
        app, Gtk = self.app, self.native.Gtk
        previous = app.canvas_size
        app.open_settings('App rail')
        def descendants(widget):
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)
        rail_toggle = next(widget for widget in descendants(app.drawer)
                           if isinstance(widget, Gtk.CheckButton) and widget.get_label() == 'Show app rail')
        rail_toggle.set_active(False)
        self.pump()
        self.assertFalse(app.dashboard_rail.rail.get_visible())
        self.assertGreater(app.canvas_size[0], previous[0])
        app.cancel()
        self.pump()
        self.assertTrue(app.dashboard_rail.rail.get_visible())
        self.assertEqual(app.canvas_size, previous)

    def test_header_labels_and_status_leave_health_bar_full_width(self):
        app = self.app
        self.assertEqual(app.deck_picker.get_accessible().get_name(), 'Decks')
        self.assertEqual(app.layout_picker.get_accessible().get_name(), 'Layouts')
        app.message('Layout saved')
        self.pump()
        theme_x, _ = app.theme_button.translate_coordinates(app.window, 0, 0)
        _, edit_y = app.edit_button.translate_coordinates(app.window, 0, 0)
        status_x, status_y = app.status.translate_coordinates(app.window, 0, 0)
        _, health_y = app.healthbar.translate_coordinates(app.window, 0, 0)
        self.assertEqual(status_x, theme_x)
        edit_bottom = edit_y + app.edit_button.get_allocated_height()
        self.assertLess(edit_bottom, status_y)
        self.assertLess(status_y + app.status.get_allocated_height(), health_y)
        self.assertAlmostEqual(status_y + app.status.get_allocated_height() / 2,
                               (edit_bottom + health_y) / 2, delta=4)
        self.assertEqual(app.health_summary.get_allocated_width(), app.healthbar.get_allocated_width())

    def test_player_title_and_waveform_use_the_album_artwork(self):
        app, Gtk, cairo = self.app, self.native.Gtk, self.native.cairo
        cover = self.root / 'cover.png'
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 96, 96)
        context = cairo.Context(surface)
        colors = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
        for index, color in enumerate(colors):
            context.set_source_rgb(*color)
            context.rectangle(index * 32, 0, 32, 96)
            context.fill()
        surface.write_to_png(str(cover))
        card = app.cards['player']
        app.samples['media'] = {'value': {'title': 'Track title', 'artist': 'Artist', 'art': str(cover)}}
        card.render()
        self.pump()
        track, = card.body.get_children()
        cover_widget = track.get_child_at(0, 0)
        details = track.get_child_at(3, 0)
        title = next(child for child in details.get_children() if isinstance(child, Gtk.Label))
        self.assertEqual(title.get_text(), 'Track title')
        self.assertGreater(details.translate_coordinates(track, 0, 0)[0], 0)
        self.assertGreater(cover_widget.get_allocated_width(), details.get_allocated_width())
        self.assertEqual(set(card.wave_image.colors), set(colors))
        app.samples['media']['value']['art'] = ''
        card.render()
        self.assertEqual(len(card.wave_image.colors), 3)
        self.assertNotEqual(set(card.wave_image.colors), set(colors))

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
