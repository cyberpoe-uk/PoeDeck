#!/usr/bin/env python3
"""NVIDIA first, then the first AMD DRM device exposing gpu_busy_percent."""
import json
import argparse
from pathlib import Path
import re
import subprocess


def nvidia_reading(bus_id=None):
    command = ['nvidia-smi', '--query-gpu=utilization.gpu,temperature.gpu', '--format=csv,noheader,nounits']
    if bus_id:
        command.extend(['-i', bus_id])
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=3)
        fields = result.stdout.splitlines()[0].split(',')
        usage = int(fields[0].strip())
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None, None
    if not 0 <= usage <= 100:
        return None, None
    try:
        temperature = round(float(fields[1].strip()))
    except (ValueError, IndexError, OverflowError):
        temperature = None
    return usage, temperature


def reading(sysfs=Path('/sys/class/drm'), passive=False):
    usage = temperature = None
    asleep = False
    devices = sorted(sysfs.glob('card[0-9]*/device'))
    if passive:
        for device in devices:
            try:
                if (device / 'vendor').read_text().strip() != '0x10de':
                    continue
                state = (device / 'power/runtime_status').read_text().strip()
                asleep |= state == 'suspended'
                if state != 'active':
                    continue
                bus_id = device.resolve().name
                if re.fullmatch(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]', bus_id):
                    usage, temperature = nvidia_reading(bus_id)
                    if usage is not None:
                        break
            except OSError:
                continue
    else:
        usage, temperature = nvidia_reading()
    if usage is None:
        for device in devices:
            try:
                usage = int((device / 'gpu_busy_percent').read_text())
            except (OSError, ValueError):
                continue
            for sensor in sorted(device.glob('hwmon/hwmon*/temp1_input')):
                try:
                    temperature = round(int(sensor.read_text()) / 1000)
                    break
                except (OSError, ValueError):
                    pass
            break
    valid = usage is not None and 0 <= usage <= 100
    return {'usage': usage if valid else 0, 'label': f'{usage}%' if valid else 'Asleep' if asleep else '--',
            'temperature': f'{temperature}°C' if temperature is not None else '--'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--passive', action='store_true')
    print(json.dumps(reading(passive=parser.parse_args().passive)))
