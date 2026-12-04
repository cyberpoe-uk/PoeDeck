from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import boot_options as boot


ARCH = {'kind': 'loader', 'id': 'arch-linux.efi', 'label': 'Arch Linux', 'current': False}
KALI = {'kind': 'loader', 'id': 'kali.conf', 'label': 'Kali', 'current': True}
WINDOWS = {'kind': 'firmware', 'id': '0001', 'label': 'Windows Boot Manager', 'current': False}


class Discover(unittest.TestCase):
    def test_active_disk_entries_exclude_placeholder_devices(self):
        output = ('BootCurrent: 0002\nBootNext: 0003\n'
                  'Boot0001* Windows Boot Manager\tHD(5,GPT,example)/File(bootmgfw.efi)\n'
                  'Boot0002* Linux Boot Manager\tHD(5,GPT,example)/File(systemd-bootx64.efi)\n'
                  'Boot0003 Inactive\tHD(5,GPT,example)/File(old.efi)\n'
                  'Boot2001* EFI USB Device\tRC\n')
        with patch.object(Path, 'is_file', return_value=True), patch.object(boot, 'command', return_value=output):
            current, pending, entries = boot.firmware_state()
        self.assertEqual((current, pending), ('0002', '0003'))
        self.assertEqual(entries, [WINDOWS, {'kind': 'firmware', 'id': '0002',
                                             'label': 'Linux Boot Manager', 'current': True}])

    def test_loader_entries_preserve_arch_and_deduplicate_windows_and_kali(self):
        firmware = [WINDOWS, {'kind': 'firmware', 'id': '0002', 'label': 'Linux Boot Manager', 'current': True},
                    {'kind': 'firmware', 'id': '0003', 'label': 'kali', 'current': False}]
        loader = [ARCH, KALI, {'kind': 'loader', 'id': 'auto-windows', 'label': 'Windows Boot Manager', 'current': False}]
        with patch.object(Path, 'is_dir', return_value=True), \
             patch.object(boot, 'firmware_state', return_value=('0002', '', firmware)), \
             patch.object(boot, 'loader_entries', return_value=loader):
            self.assertEqual(boot.boot_options(), [ARCH, KALI, WINDOWS])


class Restart(unittest.TestCase):
    def test_firmware_restart_sets_only_next_boot(self):
        with patch.object(boot, 'boot_options', return_value=[ARCH, KALI, WINDOWS]), \
             patch.object(boot, 'firmware_state', side_effect=[('0002', '', [WINDOWS]), ('0002', '0001', [WINDOWS])]), \
             patch.object(boot, 'command', return_value='') as command:
            boot.restart_once('firmware', '0001')
        self.assertEqual([call.args for call in command.call_args_list], [
            ('/usr/bin/efibootmgr', '-n', '0001'),
            ('/usr/bin/busctl', '--json=short', 'call', *boot.LOGIN, 'RebootWithFlags', 't', '1'),
        ])

    def test_reboot_refusal_restores_both_previous_one_time_choices(self):
        with patch.object(boot, 'boot_options', return_value=[ARCH, KALI, WINDOWS]), \
             patch.object(Path, 'is_file', return_value=True), \
             patch.object(boot, 'firmware_state', side_effect=[('0002', '0001', []), ('0002', '0002', []), ('0002', '0002', [])]), \
             patch.object(boot, 'loader_variable', side_effect=['old.conf', 'arch-linux.efi', '', '1', '1', 'arch-linux.efi']), \
             patch.object(boot, 'set_loader_timeout') as timeout, \
             patch.object(boot, 'set_firmware_next') as firmware, \
             patch.object(boot, 'set_loader_next') as loader, \
             patch.object(boot, 'login_call', side_effect=RuntimeError('Restart inhibited')):
            with self.assertRaisesRegex(RuntimeError, 'Restart inhibited'):
                boot.restart_once('loader', ARCH['id'])
        self.assertEqual([call.args for call in loader.call_args_list], [('arch-linux.efi',), ('old.conf',)])
        self.assertEqual([call.args for call in firmware.call_args_list], [('0002',), ('0001',)])
        self.assertEqual([call.args for call in timeout.call_args_list], [('1',), ('',)])

    def test_arch_uses_efi_one_shot_without_rewriting_normal_loader(self):
        order = []
        with patch.object(boot, 'boot_options', return_value=[ARCH, KALI, WINDOWS]), \
             patch.object(Path, 'is_file', return_value=True), \
             patch.object(boot, 'firmware_state', return_value=('0002', '', [])), \
             patch.object(boot, 'first_disk_boot_entry', return_value='0002'), \
             patch.object(boot, 'loader_variable', side_effect=['', ARCH['id'], '', '1']), \
             patch.object(boot, 'set_firmware_next') as firmware, \
             patch.object(boot, 'set_loader_next', side_effect=lambda entry: order.append(entry)), \
             patch.object(boot, 'set_loader_timeout', side_effect=lambda value: order.append(value)), \
             patch.object(boot, 'login_call', side_effect=lambda method, *args: order.append(method)):
            boot.restart_once('loader', ARCH['id'])
        firmware.assert_not_called()
        self.assertEqual(order, [ARCH['id'], '1', 'RebootWithFlags'])

    def test_missing_efi_readback_prevents_reboot(self):
        with patch.object(boot, 'boot_options', return_value=[ARCH, KALI]), \
             patch.object(Path, 'is_file', return_value=False), \
             patch.object(boot, 'loader_variable', return_value=''), \
             patch.object(boot, 'set_loader_next'), \
             patch.object(boot, 'login_call') as reboot:
            with self.assertRaisesRegex(RuntimeError, 'EFI did not retain'):
                boot.restart_once('loader', ARCH['id'])
        reboot.assert_not_called()

    def test_current_or_removed_entry_cannot_trigger_restart(self):
        with patch.object(boot, 'boot_options', return_value=[ARCH, KALI]), \
             patch.object(boot, 'command') as command:
            for identifier in ('kali.conf', 'removed.conf'):
                with self.assertRaisesRegex(ValueError, 'no longer available'):
                    boot.restart_once('loader', identifier)
        command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
