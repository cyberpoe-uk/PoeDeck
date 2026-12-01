#!/usr/bin/env python3
"""Return the ten busiest processes without exposing their arguments."""
import json
import os
from pathlib import Path
import signal
import subprocess


def process_start_time(pid):
    stat = (Path('/proc') / str(pid) / 'stat').read_text()
    # The parenthesized command can contain spaces and closing parentheses.
    return stat.rsplit(')', 1)[1].split()[19]


def terminate_process(pid, start_time):
    if pid <= 1 or pid == os.getpid() or not start_time:
        raise ValueError('This process cannot be stopped from PoeDeck.')
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise NotImplementedError('Safe process termination is unavailable on this system.')
    descriptor = os.pidfd_open(pid)
    try:
        if process_start_time(pid) != start_time:
            raise ProcessLookupError(pid)
        signal.pidfd_send_signal(descriptor, signal.SIGTERM)
    finally:
        os.close(descriptor)


def busiest_processes():
    result = subprocess.run(
        ['ps', '-eo', 'pid=,comm=,%cpu=,%mem=', '--sort=-%cpu'],
        capture_output=True, text=True, check=True, timeout=3)
    rows = []
    for line in result.stdout.splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4 and fields[1] != 'ps':
            pid, command, cpu, memory = fields
            try:
                start_time = process_start_time(pid)
            except (OSError, IndexError):
                start_time = None
            rows.append({'name': command, 'pid': pid, 'cpu': cpu + '%',
                         'memory': memory + '%', 'start_time': start_time})
        if len(rows) == 10:
            break
    return rows


if __name__ == '__main__':
    try:
        rows = busiest_processes()
    except (OSError, subprocess.SubprocessError):
        rows = []
    print(json.dumps(rows or [{'name': 'No process data available', 'pid': '', 'cpu': '', 'memory': ''}]))
