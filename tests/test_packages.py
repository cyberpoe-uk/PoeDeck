"""Shared package handling works by distribution family, without host writes."""
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import poedeck

ROOT = Path(__file__).resolve().parents[1]


class PackageHandling(unittest.TestCase):
    def test_derivatives_use_debian_family_and_native_apt_commands(self):
        with patch.object(poedeck.platform, 'freedesktop_os_release',
                          return_value={'ID': 'derivative', 'ID_LIKE': 'ubuntu debian'}), \
             patch.object(poedeck.shutil, 'which', return_value='/usr/bin/apt-get'):
            self.assertTrue(poedeck.apt_platform())
        with patch.object(poedeck.platform, 'freedesktop_os_release',
                          return_value={'ID': 'fedora', 'ID_LIKE': 'rhel'}):
            self.assertFalse(poedeck.apt_platform())

    def test_one_apt_transaction_uses_only_missing_packages_after_preflight(self):
        body = r'''
source installer/packages.sh
POE_BACKEND=apt
poedeploy_package_installed() { [[ "$1" == jq ]]; }
poedeploy_apt_preflight() { [[ "$*" == 'python3 python3-gi' ]] || exit 91; echo CHECKED; }
sudo() { [[ "$*" == 'apt-get -y --no-remove --no-install-recommends install -- python3 python3-gi' ]] || exit 92; echo INSTALLED; }
poedeploy_package_install python3 jq python3-gi
'''
        result = subprocess.run(['bash', '-euo', 'pipefail', '-c', body],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ['CHECKED', 'INSTALLED'])

    def test_no_integrate_never_registers_a_bar_or_writes_compositor_config(self):
        # Installation fixtures exercise both Waybar/QuickShell on clean installs;
        # this branch must not call any integration tool at all.
        from test_poedeck import Installation
        fixture = Installation()
        fixture.setUp()
        try:
            fixture.args.no_integrate = True
            before = fixture.hypr.read_text()
            with patch.object(poedeck, 'run') as commands:
                fixture.install()
            commands.assert_not_called()
            self.assertEqual(fixture.hypr.read_text(), before)
        finally:
            fixture.tearDown()


if __name__ == '__main__':
    unittest.main()
