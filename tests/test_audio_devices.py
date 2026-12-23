import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import dashboard_collect as audio


class AudioDevices(unittest.TestCase):
    def test_defaults_and_loopback_filter(self):
        run = Mock(side_effect=['[{"name":"usb","description":"Headset"}]', 'usb',
                                json.dumps([{'name': 'usb.monitor'}, {'name': 'mic'},
                                            {'name': 'loop', 'properties': {'device.class': 'monitor'}}]), 'mic'])
        result = audio.audio_devices(run)
        self.assertEqual(result['source']['options'], [('mic', 'mic')])
        self.assertEqual(result['sink']['default'], 'usb')
        self.assertEqual(result['sink']['options'], [('usb', 'Headset')])

    def test_no_devices_or_missing_client(self):
        self.assertFalse(audio.audio_devices(Mock(return_value='[]'))['sink']['options'])
        with self.assertRaisesRegex(RuntimeError, 'Install pactl'):
            audio.audio_devices(Mock(side_effect=FileNotFoundError))

    def test_switch_and_verify_both_directions(self):
        with patch.object(audio.subprocess, 'run') as run, patch.object(
                audio.subprocess, 'check_output', return_value='usb\n'):
            for kind in ('sink', 'source'):
                audio.select_audio_device(kind, 'usb')
                self.assertEqual(run.call_args.args[0], ['pactl', 'set-default-' + kind, 'usb'])
            with self.assertRaises(RuntimeError):
                audio.select_audio_device('source', 'other')
