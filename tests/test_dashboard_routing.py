"""Dashboard controls must keep their identity and refresh without setup actions."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CONTROLS = {
    'poedeck': ROOT / 'assets/scripts/dashboard-control.py',
}


class DashboardRouting(unittest.TestCase):
    def test_provider_identity_does_not_depend_on_directory_name(self):
        for slug, script in CONTROLS.items():
            with self.subTest(slug=slug), tempfile.TemporaryDirectory() as tmp:
                spec = importlib.util.spec_from_file_location('control_' + slug, script)
                control = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(control)
                root = Path(tmp) / 'custom-name'
                root.mkdir()
                (root / 'dashboard-id').write_text(slug + '\n')
                with patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp}), patch.object(control.subprocess, 'Popen') as launch:
                    control.update(root)
                self.assertEqual(control.DASHBOARD_ID, slug)
                argv = launch.call_args.args[0]
                self.assertEqual(argv[1], str(root / 'scripts/dashboard-control.py'))
                self.assertEqual(argv[2:], ['--root', str(root), 'update-run'])

    def test_stale_controls_and_mismatched_installed_files_never_launch_updates(self):
        for slug, script in CONTROLS.items():
            other = 'unknown-dashboard'
            for mismatch in ('selection', 'installed identity'):
                with self.subTest(slug=slug, mismatch=mismatch), tempfile.TemporaryDirectory() as tmp:
                    spec = importlib.util.spec_from_file_location('control_' + slug, script)
                    control = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(control)
                    root = Path(tmp) / 'dashboard'
                    root.mkdir()
                    (root / 'dashboard-id').write_text(other if mismatch == 'installed identity' else slug)
                    selection = Path(tmp) / 'poedeploy/dashboard'
                    selection.parent.mkdir()
                    selection.write_text(other if mismatch == 'selection' else slug)
                    with patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp}), patch.object(control.subprocess, 'Popen') as launch:
                        with self.assertRaises(RuntimeError):
                            control.update(root)
                        launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
