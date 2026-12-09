import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import requests
from fastapi.testclient import TestClient
from backend import persistence, youtube_auth
from backend.main import app


class YouTubeAuthTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        youtube_auth._flow = None
        self.client = TestClient(app)
        self.secret = 'not-a-real-test-secret'
        self.client_id = '123-example.apps.googleusercontent.com'
        self.protect = patch('backend.credential_vault.protect', side_effect=lambda value: value[::-1].encode())
        self.unprotect = patch('backend.credential_vault.unprotect', side_effect=lambda value: bytes(value).decode()[::-1])
        self.protect.start(); self.unprotect.start()

    def tearDown(self):
        self.protect.stop(); self.unprotect.stop()
        persistence.DATABASE = self.original
        self.temp.cleanup()

    def test_local_pkce_authorization_discovery_refresh_and_disconnect(self):
        response = self.client.put('/api/integrations/youtube/credentials', json={'client_id':self.client_id, 'client_secret':self.secret})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.secret, response.text)
        auth = self.client.post('/api/integrations/youtube/authorize').json()
        query = parse_qs(urlsplit(auth['authorization_url']).query)
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertEqual(query['scope'], [youtube_auth.READ_SCOPE])
        callback = query['redirect_uri'][0]
        self.assertTrue(callback.startswith('http://127.0.0.1:'))
        self.assertEqual(requests.get(callback, params={'state':'wrong','code':'code'}, timeout=3).status_code, 400)
        with patch.object(youtube_auth, '_post_token', return_value={'scope':youtube_auth.READ_SCOPE, 'refresh_token':'refresh-secret', 'access_token':'access-secret'}) as exchange, patch.object(youtube_auth, '_channels', return_value=[('UC123', 'Example channel')]):
            result = requests.get(callback, params={'state':query['state'][0], 'code':'code'}, timeout=5)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(exchange.call_args.args[0]['grant_type'], 'authorization_code')
            self.assertIn('code_verifier', exchange.call_args.args[0])
        for _ in range(50):
            if youtube_auth.flow_status() != 'pending': break
            time.sleep(.01)
        state = self.client.get('/api/integrations/youtube').json()
        self.assertEqual(state['authorization'], 'connected')
        self.assertEqual(state['accounts'][0]['channel_id'], 'UC123')
        self.assertNotIn('refresh-secret', str(state))
        with patch.object(youtube_auth, '_post_token', return_value={'access_token':'access-secret'}), patch.object(youtube_auth, '_channels', return_value=[('UC123', 'Example channel')]):
            self.assertTrue(self.client.post('/api/integrations/youtube/accounts/UC123/validate').json()['verified'])
        self.assertTrue(self.client.post('/api/integrations/youtube/accounts/UC123/disconnect').json()['disconnected'])
        self.assertEqual(self.client.post('/api/integrations/youtube/accounts/UC123/validate').status_code, 400)

    def _begin_authorization(self, payload=None):
        response = self.client.post('/api/integrations/youtube/authorize', json=payload) if payload is not None else self.client.post('/api/integrations/youtube/authorize')
        self.assertEqual(response.status_code, 200, response.text)
        query = parse_qs(urlsplit(response.json()['authorization_url']).query)
        youtube_auth._flow['status'] = 'failed'
        return query

    def test_authorization_endpoint_contract_selects_only_requested_scopes(self):
        youtube_auth.configure(self.client_id, self.secret)
        read = self._begin_authorization({})
        publish = self._begin_authorization({'upload': True})
        manage = self._begin_authorization({'upload': True, 'manage': True})
        self.assertEqual(set(read['scope'][0].split()), {youtube_auth.READ_SCOPE})
        self.assertEqual(set(publish['scope'][0].split()), {youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE})
        self.assertEqual(set(manage['scope'][0].split()), {youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE, youtube_auth.MANAGE_SCOPE})

    def test_authorization_endpoint_rejects_unknown_and_ambiguous_modes(self):
        youtube_auth.configure(self.client_id, self.secret)
        for payload in ({'manage': True}, {'unexpected': True}, {'upload': True, 'manage': True, 'scopes': []}):
            response = self.client.post('/api/integrations/youtube/authorize', json=payload)
            self.assertEqual(response.status_code, 422, payload)
            self.assertIn('detail', response.json())

    def test_missing_scope_fails_closed_without_storing_account(self):
        youtube_auth.configure(self.client_id, self.secret)
        auth = youtube_auth.start()
        query = parse_qs(urlsplit(auth['authorization_url']).query)
        with patch.object(youtube_auth, '_post_token', return_value={'scope':'', 'refresh_token':'r', 'access_token':'a'}):
            requests.get(query['redirect_uri'][0], params={'state':query['state'][0], 'code':'code'}, timeout=5)
        self.assertEqual(youtube_auth.flow_status(), 'failed')
        self.assertEqual(youtube_auth.status()['accounts'], [])

    def test_upload_permission_requires_explicit_consent_and_both_scopes(self):
        youtube_auth.configure(self.client_id, self.secret)
        auth = youtube_auth.start(upload=True)
        query = parse_qs(urlsplit(auth['authorization_url']).query)
        self.assertEqual(set(query['scope'][0].split()), {youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE})
        with patch.object(youtube_auth, '_post_token', return_value={'scope':youtube_auth.READ_SCOPE, 'refresh_token':'r', 'access_token':'a'}):
            requests.get(query['redirect_uri'][0], params={'state':query['state'][0], 'code':'code'}, timeout=5)
        self.assertEqual(youtube_auth.flow_status(), 'failed')
        self.assertEqual(youtube_auth.status()['accounts'], [])

    def test_provider_errors_are_sanitized(self):
        with patch('requests.post', side_effect=requests.ConnectionError('secret-provider-response')):
            with self.assertRaises(youtube_auth.YouTubeError) as error:
                youtube_auth._post_token({'client_secret':self.secret})
        self.assertNotIn(self.secret, str(error.exception))
        self.assertNotIn('secret-provider-response', str(error.exception))
