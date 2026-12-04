from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import sddm_wallpaper as sddm


class WallpaperTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        system = root / 'etc'
        local = system / 'sddm.conf.d'
        local.mkdir(parents=True)
        vendor = root / 'vendor'
        vendor.mkdir()
        self.themes = root / 'themes'
        self.theme = self.themes / 'ml4w'
        self.backgrounds = self.theme / 'backgrounds'
        self.backgrounds.mkdir(parents=True)
        self.preset = self.theme / 'configs/ml4w.conf'
        self.preset.parent.mkdir()
        self.override = self.preset.with_suffix('.conf.user')
        (self.theme / 'metadata.desktop').write_text(
            '[SddmGreeterTheme]\nTheme-Id=silent\nConfigFile=configs/ml4w.conf\n')
        self.defaults = '[LoginScreen]\nbackground = "login.jpg"\n[LockScreen]\nbackground = "welcome.jpg"\n'
        self.preset.write_text(self.defaults)
        (vendor / 'default.conf').write_text('[Theme]\nCurrent=breeze\n')
        (local / '50-local.conf').write_text('[Theme]\nCurrent=ml4w\n')
        paths = patch.multiple(sddm, SYSTEM_CONFIG=system, VENDOR_CONFIG=vendor, THEMES=self.themes)
        paths.start()
        self.addCleanup(paths.stop)

    def test_resolves_preset_and_preserves_unrelated_override_settings(self):
        self.override.write_text(
            '# Local theme settings\n[LoginScreen]\nbackground=\nblur=12\n[Other]\nkeep=true\n')
        _, preset, override, images = sddm.wallpaper_status()
        self.assertEqual((preset, override), (self.preset, self.override))
        self.assertEqual(images, {'LoginScreen': self.backgrounds / 'login.jpg',
                                  'LockScreen': self.backgrounds / 'welcome.jpg'})

        payload = sddm.PNG_SIGNATURE + b'test-payload'
        with patch.object(sddm, 'secure_directory', side_effect=lambda path: path), \
             patch.object(sddm.os, 'geteuid', return_value=0):
            self.override.unlink()
            image = sddm.install_wallpaper(str(preset), payload)
        self.assertEqual(image.read_bytes(), payload)
        self.assertEqual(self.preset.read_text(), self.defaults)
        self.assertEqual(set(sddm.wallpaper_status()[3].values()), {image})

        existing = '# Local theme settings\n[LoginScreen]\nbackground=old.jpg\nblur=12\n[Other]\nkeep=true\n'
        rendered = sddm.updated_override(existing, 'new.png')
        self.assertIn('# Local theme settings\n', rendered)
        self.assertIn('blur=12\n[Other]\nkeep=true\n', rendered)
        self.assertNotIn('old.jpg', rendered)
        self.assertEqual(rendered.count('background = "new.png"'), 2)

    def test_rejects_wrong_preset_and_invalid_image_before_writing(self):
        with self.assertRaisesRegex(ValueError, 'theme changed'):
            sddm.install_wallpaper('/elsewhere/theme.conf', sddm.PNG_SIGNATURE)
        with self.assertRaisesRegex(ValueError, 'supported wallpaper'):
            sddm.install_wallpaper(str(self.preset), b'not an image')
        self.assertFalse(self.override.exists())
        self.assertEqual(list(self.backgrounds.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
