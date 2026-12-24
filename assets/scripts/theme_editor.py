"""GTK controls for the native bar's Theme Manager."""
from pathlib import Path
import re
from gi.repository import Gtk, Gdk

import theme_manager as themes
from surface_theme import button_preferences, gradient_preferences, rgb_channels


def build_editor(root, page, prefs, refresh, wallpaper, linked, set_linked, base):
    from quicklauncher import read_settings
    stack = Gtk.Stack(homogeneous=False)
    page.pack_start(stack, True, True, 0)
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    stack.add_named(page, 'editor')
    theme = prefs['theme']
    saved = prefs['savedThemes']
    original = themes.profile(prefs)
    mode = read_settings(root / 'dashboard.json').get('deck_preferences', {}).get('appearance', {}).get('theme_mode', 'dark')
    if mode not in themes.MODES:
        mode = 'dark'
    updating = False

    def add(widget):
        page.pack_start(widget, False, False, 0)
        return widget

    def row():
        return add(Gtk.Box(spacing=7))

    def caption(text):
        return Gtk.Label(label=text, xalign=0)

    def button(line, title, callback):
        item = Gtk.Button(label=title)
        item.connect('clicked', lambda *_: callback())
        line.pack_start(item, False, False, 0)
        return item

    def combo(line, title, options):
        line.pack_start(caption(title), False, False, 0)
        item = Gtk.ComboBoxText()
        item.get_accessible().set_name(title)
        for key, label in options.items():
            item.append(key, label)
        line.pack_start(item, True, True, 0)
        return item

    heading = add(caption('PoeDeck Theme Manager'))
    heading.get_style_context().add_class('summary')
    add(Gtk.Label(label=f'Currently in {mode} mode. Choose a palette for each mode or apply one to both.',
                  wrap=True, xalign=0))
    names = {'wallpaper': 'Follow wallpaper', **{k: v['name'] for k, v in themes.PALETTES.items()},
             'custom': 'Custom colours'}
    line = row()
    choices = {key: combo(line, key.title() + ' palette', names) for key in themes.MODES}
    line = row()
    style = combo(line, 'Visual style', {k: v[0] for k, v in themes.STYLES.items()})
    button(line, 'Use current palette for both', lambda: use_both())
    preview = add(Gtk.DrawingArea(height_request=66))
    preview.get_accessible().set_name('Light and dark palette preview')

    def draw(area, cr):
        from surface_theme import rounded_path
        width = area.get_allocated_width() / 2
        for index, variant in enumerate(themes.MODES):
            colors = themes.colors_for(theme, variant)
            if not colors:
                # No artwork is embedded in a theme pack.
                colors = wallpaper_colors[variant]
            def paint(role):
                cr.set_source_rgb(*(v / 255 for v in rgb_channels(colors[role])))
            x = index * width + 2
            radius = themes.styling(theme)['radius']
            radius = 10 if radius is None else radius
            paint('background')
            rounded_path(cr, x, 1, width-4, 64, radius)
            cr.fill()
            paint('card')
            rounded_path(cr, x+9, 9, width-22, 48, radius)
            cr.fill()
            paint('foreground')
            cr.set_font_size(13)
            cr.move_to(x+21, 29)
            cr.show_text(names[theme[variant]])
            for j, role in enumerate(('accent', 'muted', 'border')):
                paint(role)
                rounded_path(cr, x+21+j*31, 37, 26, 7, 3)
                cr.fill()
        return False

    try:
        colors = dict(re.findall(r'\$(\w+):\s*(#[0-9a-fA-F]{6})', (root/'colors.scss').read_text()))
    except OSError:
        colors = {}
    wallpaper_colors = {key: {**themes.variant('cobalt-night', key),
                              **{k: v for k, v in colors.items() if k in themes.ROLES and
                                 (key == 'dark' or k in ('accent', 'secondary'))}} for key in themes.MODES}
    preview.connect('draw', draw)
    summary = add(Gtk.Label(xalign=0, wrap=True))
    line = row()
    editor = combo(line, 'Edit colours', {'dark': 'Dark', 'light': 'Light'})
    editor.set_active_id(mode)
    swatches = {}
    for role in themes.ROLES:
        if role == 'secondary':
            continue
        widget = Gtk.Button()
        widget.get_accessible().set_name('Edit ' + role)
        sample = Gtk.DrawingArea(width_request=25, height_request=18)
        def paint(area, cr):
            Gdk.cairo_set_source_rgba(cr, area.color)
            cr.paint()
        sample.connect('draw', paint)
        widget.add(sample)
        line.pack_start(widget, False, False, 0)
        swatches[role] = widget

    def edit_color(widget, role):
        key = editor.get_active_id()
        popup = Gtk.Popover.new(widget)
        popup.set_constrain_to(Gtk.PopoverConstraint.NONE)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, border_width=8)
        layout.pack_start(caption(key.title() + ' · ' + role.title()), False, False, 0)
        chooser = Gtk.ColorChooserWidget(use_alpha=False, show_editor=True)
        chooser.set_rgba(widget.get_child().color)
        layout.pack_start(chooser, True, True, 0)

        def apply(*_):
            c = chooser.get_rgba()
            custom = themes.colors_for(theme, key) or wallpaper_colors[key].copy()
            custom[role] = '#{:02x}{:02x}{:02x}'.format(*(round(channel*255) for channel in (c.red, c.green, c.blue)))
            theme['custom'][key] = custom
            theme[key] = 'custom'
            popup.popdown()
            sync()
        button(layout, 'Use colour', apply)
        chooser.connect('color-activated', apply)
        popup.add(layout)
        popup.connect('closed', lambda w: w.destroy())
        popup.show_all()
        popup.popup()

    for role, widget in swatches.items():
        widget.connect('clicked', edit_color, role)
    keep_controls = {}
    grid = Gtk.Grid(column_spacing=14, row_spacing=2)
    grid.attach(caption('Keep my settings'), 0, 0, 1, 2)
    def keep_changed(widget, key):
        if updating:
            return
        theme['keep'] = [k for k, checkbox in keep_controls.items() if checkbox.get_active()]
        refresh()
    for index, (key, title) in enumerate((k, v) for k, v in themes.OVERRIDES.items() if k not in ('rail', 'gradient', 'buttons', 'geometry')):
        item = Gtk.CheckButton(label=title)
        keep_controls[key] = item
        item.connect('toggled', keep_changed, key)
        grid.attach(item, 1+index%3, index//3, 1, 1)
    add(grid)
    link = add(Gtk.CheckButton(label='Remember this theme for ' + (Path(wallpaper).name or 'the current wallpaper')))
    link.set_sensitive(bool(wallpaper))
    link.set_tooltip_text(wallpaper or 'Choose a wallpaper in PoeDeck first.')
    link.set_active(linked)

    def link_changed(widget):
        set_linked(widget.get_active())
        if not widget.get_active():
            themes.apply_profile(prefs, base)
            sync()
    link.connect('toggled', link_changed)
    add(Gtk.Separator())
    line = row()
    library = combo(line, 'My themes', {})
    name = Gtk.Entry(placeholder_text='New theme name', max_length=64, width_chars=16)
    line.pack_start(name, True, True, 0)
    message = Gtk.Label(xalign=0, wrap=True)

    def update_list(selected=None):
        library.remove_all()
        for label in sorted(saved, key=str.casefold):
            library.append(label, label)
        if selected in saved:
            library.set_active_id(selected)
        elif saved:
            library.set_active(0)

    def store():
        label = name.get_text().strip()
        if not label or not label.isprintable() or label in saved:
            message.set_text('Enter a new, unique theme name.')
            return
        saved[label] = themes.profile(prefs)
        update_list(label)
        name.set_text('')
        message.set_text('Added to My themes. Save to keep this change.')

    def recall():
        item = saved.get(library.get_active_id())
        if item:
            themes.apply_profile(prefs, item)
            sync()
    def remove():
        if saved.pop(library.get_active_id(), None):
            update_list()
            message.set_text('Removed from My themes. Close without saving to undo.')
    button(line, 'Add', store)
    button(line, 'Apply', recall)
    button(line, 'Remove', remove)
    update_list()
    line = row()
    files = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    stack.add_named(files, 'files')

    def close_files():
        stack.set_visible_child(page)
        for child in files.get_children():
            child.destroy()

    def file_panel(export):
        for child in files.get_children():
            files.remove(child)
        chooser = Gtk.FileChooserWidget(action=Gtk.FileChooserAction.SELECT_FOLDER if export else Gtk.FileChooserAction.OPEN)
        chooser.set_size_request(-1, 280)
        chooser.set_local_only(True)
        if export:
            filename_entry = Gtk.Entry(text='PoeDeck-theme.json')
            files.pack_start(filename_entry, False, False, 0)
        chooser.set_current_folder(str(Path.home()))
        files.pack_start(chooser, True, True, 0)
        actions = Gtk.Box(spacing=6)
        files.pack_start(actions, False, False, 0)
        status = Gtk.Label(xalign=0, wrap=True)
        files.pack_start(status, False, False, 0)

        def complete(*_):
            filename = chooser.get_filename()
            if export:
                filename = filename or chooser.get_current_folder()
                leaf = filename_entry.get_text().strip()
                if not leaf or Path(leaf).name != leaf or leaf == '..':
                    status.set_text('Enter a filename without a directory.')
                    return
                if filename:
                    filename = str(Path(filename) / leaf)
            if not filename:
                status.set_text('Choose a JSON file.')
                return
            path = Path(filename)
            try:
                if export:
                    if path.suffix.lower() != '.json':
                        path = Path(str(path) + '.json')
                    with path.open('x', encoding='utf-8') as stream:
                        stream.write(themes.pack(prefs))
                    message.set_text(f'Exported {path.name}.')
                else:
                    if not path.is_file():
                        raise ValueError('Choose a regular JSON file.')
                    with path.open(encoding='utf-8') as stream:
                        incoming = themes.unpack(stream.read(32769))
                    themes.apply_profile(prefs, incoming)
                    name.set_text(path.stem[:64])
                    sync()
                    message.set_text('Imported preview. Use Add to keep a named copy or Save to apply.')
            except (OSError, ValueError) as error:
                status.set_text(str(error))
                return
            close_files()
        button(actions, 'Export JSON' if export else 'Import JSON', complete)
        button(actions, 'Cancel', close_files)
        chooser.connect('file-activated', complete)
        files.show_all()
        stack.set_visible_child(files)
        chooser.grab_focus()

    def restore(values):
        if values is original:
            link.set_active(linked)
        themes.apply_profile(prefs, values)
        sync()
    button(line, 'Import…', lambda: file_panel(False))
    button(line, 'Export…', lambda: file_panel(True))
    button(line, 'Undo preview', lambda: restore(original))
    button(line, 'Reset theme', lambda: restore(dict(theme=themes.preferences(),
           gradient=gradient_preferences({}), buttons=button_preferences({}))))
    add(message)

    def update_colors(*_):
        key = editor.get_active_id()
        current = themes.colors_for(theme, key) or wallpaper_colors[key]
        for role, widget in swatches.items():
            sample = widget.get_child()
            sample.color = Gdk.RGBA()
            sample.color.parse(current[role])
            widget.set_tooltip_text(role.title() + '  ' + current[role])
            sample.queue_draw()
        preview.queue_draw()
        summary.set_text('Pick a swatch to create a custom palette. Tick options below to keep your own overrides.')

    def sync(apply=True):
        nonlocal updating
        updating = True
        for key, widget in choices.items():
            widget.set_active_id(theme[key])
        style.set_active_id(theme['style'])
        for key, checkbox in keep_controls.items():
            checkbox.set_active(key in theme['keep'])
        updating = False
        message.set_text('')
        update_colors()
        if apply:
            refresh()

    def use_both():
        key = theme[mode]
        if key == 'custom':
            message.set_text('Custom colours are saved separately for light and dark modes.')
            return
        theme.update(dark=key, light=key)
        sync()

    def changed(widget, key):
        if updating:
            return
        theme[key] = widget.get_active_id()
        sync()
    for key, widget in choices.items():
        widget.connect('changed', changed, key)
    style.connect('changed', changed, 'style')
    editor.connect('changed', update_colors)
    sync(False)
    return sync
