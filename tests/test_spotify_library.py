import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/scripts'))
import spotify_library as spotify


TRACK = 'spotify:track:7a3LWj5xSFhFRYmztS8wgK'
CLIENT = 'a' * 32


class SpotifyLibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.record = Path(directory.name) / 'spotify.json'
        record = patch.object(spotify, 'RECORD', self.record)
        record.start()
        self.addCleanup(record.stop)

    def test_only_likes_real_spotify_song_uris(self):
        self.assertEqual(spotify.spotify_track_uri('Spotify', TRACK), TRACK)
        self.assertEqual(spotify.spotify_track_uri('Spotify', 'https://open.spotify.com/track/' + TRACK.split(':')[-1] + '?si=abc'), TRACK)
        for player, uri in [('Other', TRACK), ('Spotify', TRACK + '/'), ('Spotify', None),
                            ('Spotify', 'https://other.example/track/' + TRACK.split(':')[-1]),
                            ('Spotify', TRACK.replace(':track:', ':episode:'))]:
            self.assertIsNone(spotify.spotify_track_uri(player, uri))

    def test_pkce_exchange_writes_private_credentials(self):
        payload = json.dumps({'access_token': 'access', 'refresh_token': 'refresh', 'expires_in': 3600}).encode()
        with patch.object(spotify, 'authorization_code', return_value='authorization-code'), \
             patch.object(spotify, 'urlopen', return_value=io.BytesIO(payload)) as request:
            spotify.connect(CLIENT)
        token_request = request.call_args.args[0]
        fields = parse_qs(token_request.data.decode())
        self.assertEqual(fields['grant_type'], ['authorization_code'])
        self.assertEqual(fields['client_id'], [CLIENT])
        self.assertIn('code_verifier', fields)
        self.assertNotIn('client_secret', fields)
        self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)
        self.assertEqual(spotify.authorization()['refresh_token'], 'refresh')

    def test_save_uses_library_endpoint_and_retries_expired_access_token(self):
        record = {'client_id': CLIENT, 'refresh_token': 'refresh', 'access_token': 'old',
                  'expires_at': time.time() + 3600}
        unauthorized = HTTPError('https://api.spotify.com', 401, 'Rejected', {}, None)
        with patch.object(spotify, 'authorization', return_value=record), \
             patch.object(spotify, 'refresh', return_value={**record, 'access_token': 'new'}) as refresh, \
             patch.object(spotify, 'urlopen', side_effect=[unauthorized, io.BytesIO()]) as request:
            spotify.save_track(TRACK)
        refresh.assert_called_once_with(record)
        saved = request.call_args.args[0]
        self.assertEqual(saved.get_method(), 'PUT')
        self.assertEqual(urlsplit(saved.full_url).path, '/v1/me/library')
        self.assertEqual(parse_qs(urlsplit(saved.full_url).query), {'uris': [TRACK]})
        self.assertEqual(saved.get_header('Authorization'), 'Bearer new')
