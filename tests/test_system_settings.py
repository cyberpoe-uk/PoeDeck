import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import system_settings as settings


class NetworkMounts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.fstab = root / 'fstab'
        self.original = b'# existing fstab\n'
        self.fstab.write_bytes(self.original)
        self.credentials = root / 'poedeck/smb'
        self.mount_root = root / 'mnt'
        self.mount_root.mkdir()
        self.target = self.mount_root / 'Team Documents'
        mocked = patch.multiple(settings, FSTAB=self.fstab, CREDENTIALS=self.credentials,
                                MOUNT_ROOTS=(self.mount_root,))
        mocked.start()
        self.addCleanup(mocked.stop)
        for name, replacement in {
            'checked_read': lambda path: (path.read_bytes(), 0o644),
            'directory_lock': lambda path: nullcontext(),
            'safe_directory': lambda path: path,
            'ensure_mount_helper': lambda kind: None,
        }.items():
            mocked = patch.object(settings, name, replacement)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.payload = {'type': 'smb', 'host': 'nas.local', 'remote': 'Team Documents',
                        'target': str(self.target), 'username': 'test', 'password': 'sample,pass'}

    def test_retry_only_the_selected_share_and_verify(self):
        entry = r'//nas/team /mnt/Team\040Documents cifs defaults 0 0' + '\n'
        self.fstab.write_text(entry + 'nas:/other /mnt/other nfs defaults 0 0\n')
        target = '/mnt/Team Documents'
        with patch.object(settings, 'run') as command, patch.object(
                settings, 'share_active', side_effect=[False, True, False, False, True]):
            self.assertIn('verified', settings.retry_share(target))
            self.assertEqual(command.call_args_list[0].args, ('/usr/bin/systemctl', 'daemon-reload'))
            self.assertEqual(command.call_args.args[-3:], ('/usr/bin/mount', '--target', target))
            with self.assertRaisesRegex(RuntimeError, 'still disconnected'):
                settings.retry_share(target)
            self.assertIn('already mounted', settings.retry_share(target))
            self.assertEqual(command.call_count, 4)

    def test_retry_rejects_unknown_local_and_duplicate_entries(self):
        entry = 'nas:/data /mnt/data nfs defaults 0 0\n'
        with patch.object(settings, 'run') as command:
            for contents in ('', entry * 2, entry.replace('nfs', 'ext4')):
                self.fstab.write_text(contents)
                with self.assertRaises(ValueError):
                    settings.retry_share('/mnt/data')
            command.assert_not_called()

    def test_mount_persists_after_success_and_protects_credentials(self):
        def command(*args, **kwargs):
            if args[0] == '/usr/bin/timeout':
                self.assertEqual(self.fstab.read_bytes(), self.original)
                draft = Path(args[args.index('--fstab') + 1]).read_text()
                self.assertIn(r'//nas.local/Team\040Documents', draft)
                self.assertIn('nofail', draft)
                self.assertNotIn(self.payload['password'], draft)
            return ''

        with patch.object(settings, 'mount_is_active', side_effect=[False, True]), \
             patch.object(settings, 'run', side_effect=command):
            self.assertIn('saved to /etc/fstab', settings.add_mount(self.payload, 1000, 1000))
        self.assertTrue(self.target.is_dir())
        credentials, = self.credentials.glob('*.credentials')
        self.assertEqual(stat.S_IMODE(credentials.stat().st_mode), 0o600)
        self.assertIn('password=sample,pass', credentials.read_text())
        self.assertIn(f'credentials={credentials}', self.fstab.read_text())
        self.assertEqual(settings.fstab_target(self.fstab.read_text().splitlines()[-1]), str(self.target))

    def test_failed_mount_leaves_fstab_and_target_unchanged(self):
        with patch.object(settings, 'mount_is_active', return_value=False), \
             patch.object(settings, 'run', side_effect=RuntimeError('Connection failed')):
            with self.assertRaisesRegex(RuntimeError, 'Connection failed'):
                settings.add_mount(self.payload, 1000, 1000)
        self.assertEqual(self.fstab.read_bytes(), self.original)
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.credentials.glob('*.credentials')))

    def test_rejects_system_directories_and_injected_password_lines(self):
        for changed in ({'target': '/etc'}, {'password': 'sample\nusername=other'}, {'host': 'fe80::1%eth0\ninjected'}):
            with self.assertRaises(ValueError):
                settings.mount_request({**self.payload, **changed})


    def test_timeout_shows_mount_specific_message(self):
        process = subprocess.CompletedProcess([], 124, '', '')
        with patch.object(settings.subprocess, 'run', return_value=process):
            with self.assertRaisesRegex(RuntimeError, 'Mounting the share timed out'):
                settings.run('/usr/bin/timeout', '35', '/usr/bin/mount',
                             timeout_message='Mounting the share timed out.')

    def test_progress_and_result_use_separate_channels(self):
        progress = []

        def command(*args, **kwargs):
            kwargs['stdout'].write(b'PROGRESS Connecting to the share\n')
            kwargs['stdout'].write(b'Mounted at /mnt/share.\n')
            kwargs['stdout'].flush()
            return subprocess.CompletedProcess(args, 0, '', '')

        with patch.object(settings.subprocess, 'run', side_effect=command):
            result = settings.apply_system_setting('mount', self.payload, progress.append)
        self.assertEqual(progress, ['Connecting to the share'])
        self.assertEqual(result, 'Mounted at /mnt/share.')


class LaptopLid(unittest.TestCase):
    def test_live_policy_respects_external_power_fallback_and_docking(self):
        for docked, expected in ((False, 'suspend'), (True, 'ignore')):
            lines = ['suspend', '', 'ignore', docked, True, 'sleep:handle-lid-switch']
            with patch.object(settings, 'lid_present', return_value=True), \
                 patch.object(settings, 'run', return_value='\n'.join(json.dumps({'data': item}) for item in lines)):
                status = settings.lid_status()
            self.assertEqual(status['active'], expected)
            self.assertTrue(status['inhibited'])
            self.assertEqual(status['actions']['HandleLidSwitchExternalPower'], 'suspend')

    def test_lid_policy_is_verified_after_reload(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'logind.conf.d/90-poedeck-lid.conf'
            old = dict(zip(settings.LID_KEYS, ('suspend', 'suspend', 'ignore')))
            new = {**old, settings.LID_KEYS[0]: 'lock'}
            with patch.object(settings, 'LID_CONFIG', path), \
                 patch.object(settings, 'safe_directory', side_effect=lambda path: path), \
                 patch.object(settings, 'directory_lock', side_effect=lambda path: nullcontext()), \
                 patch.object(settings, 'lid_status', side_effect=[{'actions': old}, {'actions': new}]), \
                 patch.object(settings, 'run', side_effect=['yes\n', '']) as run:
                self.assertEqual(settings.set_lid(new), 'Lid settings applied.')
            run.assert_any_call('/usr/bin/systemctl', 'reload', 'systemd-logind')
            self.assertIn('HandleLidSwitch=lock\n', path.read_text())


if __name__ == '__main__':
    unittest.main()
