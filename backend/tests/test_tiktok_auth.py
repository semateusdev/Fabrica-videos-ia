import json
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

import requests
from fastapi.testclient import TestClient

from backend import persistence,publishing,tiktok_auth
from backend.main import app


class TikTokAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.previous=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize()
        self.protect=patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode())
        self.unprotect=patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1])
        self.protect.start();self.unprotect.start();self.client=TestClient(app)
        self.config={'client_key':'client_key_123456','client_secret':'client_secret_123456','redirect_uri':'https://example.org/tiktok/callback'}

    def tearDown(self):
        self.client.close();self.protect.stop();self.unprotect.stop();persistence.DATABASE=self.previous;self.temp.cleanup()

    def token(self,refresh='refresh-1',access='access-1'):
        return {'access_token':access,'expires_in':7200,'open_id':'open-123','refresh_expires_in':15552000,
                'refresh_token':refresh,'scope':','.join(tiktok_auth.SCOPES),'token_type':'Bearer'}

    def begin(self):
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',json=self.config).status_code,200)
        response=self.client.post('/api/integrations/tiktok/authorize').json()
        query=parse_qs(urlsplit(response['authorization_url']).query)
        self.assertEqual(query['client_key'],['client_key_123456'])
        return query['state'][0]

    def test_official_flow_verifies_identity_and_rotates_refresh_token(self):
        state=self.begin()
        user={'open_id':'open-123','display_name':'Cuenta verificada','avatar_url':'https://cdn.example/a.jpg'}
        with patch('backend.tiktok_auth._token_request',return_value=self.token()) as token, patch('backend.tiktok_auth._user_info',return_value=user):
            result=self.client.post('/api/integrations/tiktok/callback',json={'callback_url':self.config['redirect_uri']+'?code=code123&state='+state})
        self.assertEqual(result.status_code,200);account=result.json()['accounts'][0]
        self.assertEqual((account['open_id'],account['state'],account['upload_ready']),('open-123','connected',True))
        self.assertNotIn('access-1',result.text);self.assertNotIn('refresh-1',result.text)
        with persistence.connect() as db:
            first_refresh=db.execute("SELECT refresh_token_cipher FROM tiktok_accounts WHERE open_id='open-123'").fetchone()[0]
            db.execute("UPDATE tiktok_accounts SET access_expires_at='2000-01-01T00:00:00+00:00' WHERE open_id='open-123'")
        with patch('backend.tiktok_auth._token_request',return_value=self.token('refresh-2','access-2')) as rotated, patch('backend.tiktok_auth._user_info',return_value=user):
            self.assertEqual(self.client.post('/api/integrations/tiktok/accounts/open-123/validate').status_code,200)
        with persistence.connect() as db:
            second_refresh=db.execute("SELECT refresh_token_cipher FROM tiktok_accounts WHERE open_id='open-123'").fetchone()[0]
        self.assertNotEqual(first_refresh,second_refresh);rotated.assert_called_once()
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',1,json.dumps({'name':'Dynamic'})))
        settings=publishing.PublishingSettings(enabled=True);settings.platforms['tiktok'].account_id='open-123'
        self.assertEqual(publishing.save_settings('dynamic',settings,0)['platforms']['tiktok']['account_id'],'open-123')
        self.assertEqual(self.client.post('/api/integrations/tiktok/accounts/open-123/disconnect').status_code,200)
        with persistence.connect() as db:self.assertIsNone(db.execute("SELECT refresh_token_cipher FROM tiktok_accounts WHERE open_id='open-123'").fetchone()[0])

    def test_wrong_state_redirect_and_scope_fail_closed(self):
        state=self.begin()
        with patch('backend.tiktok_auth._token_request') as token:
            self.assertEqual(self.client.post('/api/integrations/tiktok/callback',json={'callback_url':'https://evil.example/tiktok/callback?code=x&state='+state}).status_code,400)
            token.assert_not_called()
        state=self.begin()
        incomplete={**self.token(),'scope':'video.upload'}
        with patch('backend.tiktok_auth._token_request',return_value=incomplete),patch('backend.tiktok_auth._user_info') as user:
            self.assertEqual(self.client.post('/api/integrations/tiktok/callback',json={'callback_url':self.config['redirect_uri']+'?code=x&state='+state}).status_code,400)
            user.assert_not_called()
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',json={**self.config,'redirect_uri':'http://localhost/callback'}).status_code,400)

    def test_network_error_is_sanitized(self):
        with patch('backend.tiktok_auth.requests.get',side_effect=requests.Timeout('private-token')) as get:
            with self.assertRaises(tiktok_auth.TikTokError) as error:tiktok_auth._user_info('secret-token','open-123')
        self.assertNotIn('secret-token',str(error.exception));self.assertFalse(get.call_args.kwargs['allow_redirects'])
