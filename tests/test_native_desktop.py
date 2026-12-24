from itertools import count
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
try:
    import native_desktop
except (ImportError, ValueError):
    native_desktop = None


@unittest.skipUnless(native_desktop is not None, 'GTK 3 PyGObject required')
class NativeDesktop(unittest.TestCase):
    def test_video_wallpaper_needs_renderer_before_touching_existing_wallpaper(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'scene.webm'
            path.touch()
            with patch.object(native_desktop.shutil, 'which', return_value=None):
                with self.assertRaisesRegex(ValueError, 'mpvpaper'):
                    self.desktop.render_wallpaper(path)

    def test_video_wallpaper_starts_owned_pausing_renderer(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'scene.webm'
            path.touch()
            process = Mock()
            process.wait.side_effect = native_desktop.subprocess.TimeoutExpired('mpvpaper', .3)
            with patch.object(native_desktop.shutil, 'which', return_value='/usr/bin/mpvpaper'), \
                 patch.object(native_desktop.subprocess, 'Popen', return_value=process) as popen:
                self.assertIs(self.desktop.render_wallpaper(path), process)
            self.assertEqual(popen.call_args.args[0],
                             ['/usr/bin/mpvpaper', '-p', '-o', 'no-audio loop-file=inf', 'ALL', str(path)])

    def setUp(self):
        desktop = self.desktop = native_desktop.Desktop.__new__(native_desktop.Desktop)
        desktop.notices = {}
        desktop.serial = count(1)
        desktop.banner_id = None
        desktop.panel = None
        desktop.dnd = False
        desktop.bus = Mock()
        desktop.show_banner = Mock()

    def notice(self, sender=':1.3', replace=0, hints=None):
        return self.desktop.add_notice(sender, 'Calendar', replace, '', 'Meeting', 'Starts soon',
                                       ['open', 'Open event'], hints or {}, 0)

    def test_notification_replacement_and_actions_belong_to_original_sender(self):
        first = self.notice()
        self.assertEqual(first, self.notice(replace=first))
        other = self.notice(sender=':1.4', replace=first)
        self.assertNotEqual(first, other)
        self.desktop.action(first, 'open')
        action, closed, _status = self.desktop.bus.emit_signal.call_args_list[-3:]
        self.assertEqual(action.args[:4], (':1.3', native_desktop.NOTIFICATION_PATH,
                                          native_desktop.NOTIFICATIONS, 'ActionInvoked'))
        self.assertEqual(action.args[4].unpack(), (first, 'open'))
        self.assertEqual(closed.args[4].unpack(), (first, 2))
        self.assertIn(other, self.desktop.notices)

    def test_dnd_keeps_history_and_expiry_removes_transient_notifications(self):
        self.desktop.dnd = True
        retained = self.notice()
        transient = self.notice(hints={'transient': True})
        self.desktop.show_banner.assert_not_called()
        self.desktop.expire(retained)
        self.desktop.expire(transient)
        self.assertEqual(self.desktop.status(), (1, True))
        self.assertFalse(self.desktop.notices[retained].active)

    def test_detects_external_wallpaper_on_the_configured_output(self):
        with TemporaryDirectory() as directory:
            first = Path(directory) / 'wallpaper with spaces.png'
            second = Path(directory) / 'other.jpg'
            first.touch()
            second.touch()
            output = f': DP-1: 3440x1440, currently displaying: image: {first}\n'
            output += f': DP-2: 1920x1080, currently displaying: image: {second}\n'
            with patch.object(native_desktop.shutil, 'which', return_value='/usr/bin/awww'), \
                 patch.object(native_desktop.subprocess, 'check_output', return_value=output):
                self.assertEqual(native_desktop.Desktop.current_wallpaper('DP-2'), second)
                self.assertEqual(native_desktop.Desktop.current_wallpaper(1), second)
                self.assertEqual(native_desktop.Desktop.current_wallpaper(), first)

    def test_bar_samples_top_zones_only(self):
        pixels = bytes([0, 0, 0, 128, 128, 128, 255, 255, 255] + [255] * 9)
        pixbuf = native_desktop.GdkPixbuf.Pixbuf.new_from_bytes(
            native_desktop.GLib.Bytes.new(pixels), native_desktop.GdkPixbuf.Colorspace.RGB, False, 8, 3, 2, 9)
        palette = native_desktop.colors_for_image(pixbuf)
        self.assertEqual([palette['bar_' + side] for side in ('left', 'center', 'right')],
                         ['#000000', '#808080', '#ffffff'])

    def test_wallpaper_palette_uses_one_accent(self):
        pixbuf = native_desktop.GdkPixbuf.Pixbuf.new_from_bytes(
            native_desktop.GLib.Bytes.new(bytes([255, 25, 15, 40, 90, 255])),
            native_desktop.GdkPixbuf.Colorspace.RGB, False, 8, 2, 1, 6)
        palette = native_desktop.colors_for_image(pixbuf)
        self.assertIn('accent', palette)
        self.assertNotIn('wallpaper_gradient_end', palette)
        self.assertNotIn('secondary', palette)
        self.assertTrue(all(len(color) == 7 and color.startswith('#') for color in palette.values()))
