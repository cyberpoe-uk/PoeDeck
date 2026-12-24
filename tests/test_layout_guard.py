from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
from dashboard_model import LayoutGuard, atomic_json, read_json


class LayoutRecovery(unittest.TestCase):
    def test_interrupted_pair_recovers_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dashboard = root / 'dashboard.json'
            bar = root / 'bar-preferences.json'
            atomic_json(dashboard, {'position': 'left'})
            guard = LayoutGuard(root)
            guard.arm()
            atomic_json(bar, {'height': 40})
            guard.arm()
            atomic_json(dashboard, {'position': 'bottom'})
            self.assertTrue(LayoutGuard(root).recover())
            self.assertFalse(bar.exists())
            self.assertEqual(read_json(dashboard)['position'], 'left')
            self.assertFalse(guard.recover())
            failed = read_json(root / 'state/interrupted-layout.json')
            self.assertEqual(failed[dashboard.name]['position'], 'bottom')

    def test_confirmed_pair_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            guard = LayoutGuard(root)
            guard.arm()
            for name in guard.files:
                atomic_json(root / name, {'saved': True})
            guard.confirm()
            self.assertFalse(LayoutGuard(root).recover())
            for name in guard.files:
                self.assertTrue(read_json(root / name)['saved'])
