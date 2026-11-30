"""Opt-in Spotify library access for the native Player."""
import argparse
import base64
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from dashboard_model import atomic_json, read_json


REDIRECT_URI = 'http://127.0.0.1:8765/callback'
TOKEN_URL = 'https://accounts.spotify.com/api/token'
RECORD = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'poedeck/spotify-library.json'
CLIENT = re.compile(r'[A-Za-z0-9]{32}\Z')
TRACK = re.compile(r'[A-Za-z0-9]{22}\Z')


def spotify_track_uri(player, uri):
    if not isinstance(player, str) or player.casefold() != 'spotify' or not isinstance(uri, str):
        return None
    if uri.startswith('spotify:track:'):
        identifier = uri.removeprefix('spotify:track:')
    else:
        try:
            url = urlsplit(uri)
        except ValueError:
            return None
        if url.scheme != 'https' or url.netloc != 'open.spotify.com' or not url.path.startswith('/track/'):
            return None
        identifier = url.path.removeprefix('/track/')
    return 'spotify:track:' + identifier if TRACK.fullmatch(identifier) else None


def authorization():
    data = read_json(RECORD, {})
    if not isinstance(data, dict) or not isinstance(data.get('client_id'), str):
        return {}
    return data if CLIENT.fullmatch(data['client_id']) and isinstance(data.get('refresh_token'), str) and data['refresh_token'] else {}


class CallbackServer(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address


def authorization_code(client_id, verifier):
    state = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # The callback contains an authorization code.

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            accepted = (url.path == '/callback' and len(params.get('state', [])) == 1
                        and secrets.compare_digest(params['state'][0].encode(), state.encode()))
            if accepted:
                codes = params.get('code', [])
                self.server.code = codes[0] if len(codes) == 1 and 'error' not in params else ''
            message = ('Spotify response received. You can return to PoeDeck.' if accepted
                       else 'This is not the current PoeDeck authorization request.')
            body = message.encode()
            self.send_response(200 if accepted else 400)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with CallbackServer(('127.0.0.1', 8765), Callback) as server:
        server.timeout = .5
        server.code = None
        query = urlencode({'client_id': client_id, 'response_type': 'code', 'redirect_uri': REDIRECT_URI,
                           'scope': 'user-library-modify', 'state': state, 'code_challenge_method': 'S256',
                           'code_challenge': challenge})
        subprocess.run(['gio', 'open', 'https://accounts.spotify.com/authorize?' + query], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        deadline = time.monotonic() + 180
        while server.code is None and time.monotonic() < deadline:
            server.handle_request()
        if not server.code:
            raise RuntimeError('Spotify authorization was declined or timed out.')
        return server.code


def store_tokens(client_id, fields, previous_refresh=''):
    request = Request(TOKEN_URL, data=urlencode({**fields, 'client_id': client_id}).encode(),
                      headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urlopen(request, timeout=12) as response:
        data = json.loads(response.read(64 * 1024))
    token = data.get('access_token')
    refresh = data.get('refresh_token', previous_refresh)
    if not isinstance(token, str) or not token or not isinstance(refresh, str) or not refresh:
        raise RuntimeError('Spotify returned incomplete authorization.')
    expires = data.get('expires_in', 0)
    record = {'client_id': client_id, 'access_token': token, 'refresh_token': refresh,
              'expires_at': time.time() + (expires if isinstance(expires, int) else 0)}
    atomic_json(RECORD, record)
    return record


def connect(client_id):
    if not CLIENT.fullmatch(client_id):
        raise ValueError('Enter the 32-character Client ID from your Spotify app.')
    verifier = secrets.token_urlsafe(64)
    code = authorization_code(client_id, verifier)
    store_tokens(client_id, {'grant_type': 'authorization_code', 'code': code,
                             'redirect_uri': REDIRECT_URI, 'code_verifier': verifier})


def refresh(record):
    return store_tokens(record['client_id'], {'grant_type': 'refresh_token',
                        'refresh_token': record['refresh_token']}, record['refresh_token'])


def save_track(uri):
    if spotify_track_uri('spotify', uri) != uri:
        raise ValueError('The current item is not a Spotify track.')
    record = authorization()
    if not record:
        raise RuntimeError('Connect Spotify in the Player first.')
    expires = record.get('expires_at', 0)
    if not isinstance(expires, (int, float)) or expires < time.time() + 30 or not record.get('access_token'):
        record = refresh(record)

    def save(record):
        request = Request('https://api.spotify.com/v1/me/library?' + urlencode({'uris': uri}), method='PUT',
                          headers={'Authorization': 'Bearer ' + record['access_token']})
        with urlopen(request, timeout=12):
            pass

    try:
        save(record)
    except HTTPError as error:
        if error.code != 401:
            raise
        save(refresh(record))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('connect', 'save', 'disconnect'))
    parser.add_argument('value', nargs='?', default='')
    args = parser.parse_args()
    try:
        RECORD.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(RECORD.with_suffix('.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('A Spotify action is already running.') from None
            if args.action == 'connect':
                connect(args.value)
                print('Spotify connected. You can now like tracks.')
            elif args.action == 'save':
                save_track(args.value)
                print('Added to Spotify Liked Songs.')
            else:
                RECORD.unlink(missing_ok=True)
                print('Spotify disconnected from PoeDeck.')
    except HTTPError as error:
        messages = {
            400: 'Spotify did not accept the request. Check the app settings or reconnect Spotify.',
            401: 'Spotify authorization expired. Reconnect Spotify in PoeDeck.',
            403: 'Spotify denied access. Check the developer app’s account access and permissions.',
            429: 'Spotify is limiting requests. Try again later.',
        }
        print(messages.get(error.code, f'Spotify returned HTTP {error.code}.'), file=sys.stderr)
        return 1
    except URLError:
        print('PoeDeck could not reach Spotify.', file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        # Never display browser command arguments or raw HTTP response bodies.
        print(str(error) if isinstance(error, (RuntimeError, ValueError)) else
              'PoeDeck could not complete Spotify authorization or access its local settings.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
