#!/usr/bin/python3
"""Open the PoeDeck Control Hub on the current workspace."""
import argparse
from pathlib import Path
import socket
ROOT=Path(__file__).resolve().parent.parent

def open_dashboard_settings(section='dashboard'):
    import subprocess
    def send():
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(str(ROOT/'state/native.sock'))
            client.sendall(('open-hub ' + section + '\n').encode())
            if client.recv(100).strip()!=b'ok':raise OSError('Could not open dashboard settings')
    try:send()
    except (FileNotFoundError,ConnectionRefusedError):
        subprocess.run(['bash',str(ROOT/'scripts/start.sh')],check=True,timeout=15)
        send()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--current-workspace', action='store_true',
                        help='Open settings without switching workspaces')
    parser.add_argument('--section', choices=('dashboard', 'bar', 'rail', 'appearance'), default='dashboard')
    open_dashboard_settings(parser.parse_args().section)
