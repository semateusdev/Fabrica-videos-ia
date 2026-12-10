import hashlib
import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch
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
        self.config={'environment':'sandbox','client_key':'client_key_123456','client_secret':'client_secret_123456',
                     'redirect_uri':tiktok_auth.LOCAL_REDIRECT_URI,'scopes':list(tiktok_auth.DEFAULT_SCOPES)}

    def tearDown(self):
        self.client.close();self.protect.stop();self.unprotect.stop();persistence.DATABASE=self.previous;self.temp.cleanup()

    def token(self,refresh='refresh-1',access='access-1',scope=None):
        return {'access_token':access,'expires_in':7200,'open_id':'open-123','refresh_expires_in':15552000,
                'refresh_token':refresh,'scope':','.join(scope or tiktok_auth.DEFAULT_SCOPES),'token_type':'Bearer'}

    def user(self):
        return {'open_id':'open-123','display_name':'Cuenta verificada','avatar_url':'https://cdn.example/a.jpg',
                'bio_description':'Historia','is_verified':True,'follower_count':10,'likes_count':20,'video_count':3}

    def begin(self,environment='sandbox'):
        body={**self.config,'environment':environment}
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',json=body).status_code,200)
        response=self.client.post('/api/integrations/tiktok/authorize',json={'environment':environment})
        self.assertEqual(response.status_code,200)
        parsed=response.json();query=parse_qs(urlsplit(parsed['authorization_url']).query)
        state=query['state'][0];digest=hashlib.sha256(state.encode()).hexdigest()
        with persistence.connect() as db:
            flow=db.execute('SELECT * FROM tiktok_oauth_flows WHERE state_hash=?',(digest,)).fetchone()
        verifier=bytes(flow['verifier_cipher']).decode()[::-1]
        self.assertEqual(query['code_challenge'],[hashlib.sha256(verifier.encode('ascii')).hexdigest()])
        self.assertEqual(query['code_challenge_method'],['S256'])
        return parsed,state

    def complete(self,state,code='code123',redirect=None):
        with patch('backend.tiktok_auth._token_request',return_value=self.token()) as token, \
             patch('backend.tiktok_auth._user_info',return_value=self.user()):
            response=self.client.post('/api/integrations/tiktok/callback',
                json={'callback_url':(redirect or self.config['redirect_uri'])+'?code='+code+'&state='+state})
        return response,token

    def test_desktop_pkce_flow_verifies_identity_and_rotates_refresh_token(self):
        parsed,state=self.begin()
        self.assertEqual(parsed['redirect_uri'],tiktok_auth.LOCAL_REDIRECT_URI)
        result,token=self.complete(state)
        self.assertEqual(result.status_code,200);account=result.json()['accounts'][0]
        self.assertEqual((account['open_id'],account['environment'],account['state'],account['upload_ready']),
                         ('open-123','sandbox','connected',True))
        self.assertEqual(set(account['scopes']),set(tiktok_auth.DEFAULT_SCOPES))
        self.assertNotIn('access-1',result.text);self.assertNotIn('refresh-1',result.text)
        with persistence.connect() as db:
            first_refresh=db.execute("SELECT refresh_token_cipher FROM tiktok_accounts WHERE open_id='open-123'").fetchone()[0]
            db.execute("UPDATE tiktok_accounts SET access_expires_at='2000-01-01T00:00:00+00:00' WHERE open_id='open-123'")
        with patch('backend.tiktok_auth._token_request',return_value=self.token('refresh-2','access-2')) as rotated, \
             patch('backend.tiktok_auth._user_info',return_value=self.user()):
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
        with patch('backend.tiktok_auth._revoke',return_value='confirmed'):
            disconnected=self.client.post('/api/integrations/tiktok/accounts/open-123/disconnect')
        self.assertEqual(disconnected.status_code,200);self.assertEqual(disconnected.json()['revocation'],'confirmed')
        with persistence.connect() as db:self.assertIsNone(db.execute("SELECT refresh_token_cipher FROM tiktok_accounts WHERE open_id='open-123'").fetchone()[0])

    def test_environment_credentials_are_independent(self):
        sandbox=self.begin('sandbox')[0]
        body={**self.config,'environment':'production','client_key':'product_key_123456'}
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',json=body).status_code,200)
        production=self.client.post('/api/integrations/tiktok/authorize',json={'environment':'production'}).json()
        sandbox_key=parse_qs(urlsplit(sandbox['authorization_url']).query)['client_key'][0]
        production_key=parse_qs(urlsplit(production['authorization_url']).query)['client_key'][0]
        self.assertEqual(sandbox_key,'client_key_123456');self.assertEqual(production_key,'product_key_123456')
        with persistence.connect() as db:
            count=db.execute('SELECT COUNT(*) FROM tiktok_apps').fetchone()[0]
        self.assertEqual(count,2)
        body={**self.config,'environment':'production','client_key':'product_key_654321'}
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',json=body).status_code,200)
        with persistence.connect() as db:
            revision=db.execute("SELECT revision FROM tiktok_apps WHERE environment='sandbox'").fetchone()[0]
        self.assertEqual(revision,1)

    def test_wrong_state_redirect_and_partial_scopes_fail_closed_or_degrade(self):
        _,state=self.begin()
        with patch('backend.tiktok_auth._token_request') as token:
            self.assertEqual(self.client.post('/api/integrations/tiktok/callback',
                json={'callback_url':'https://evil.example/tiktok/callback?code=x&state='+state}).status_code,400)
            token.assert_not_called()
        _,state=self.begin()
        partial={'video.list','user.info.stats'}
        with patch('backend.tiktok_auth._token_request',return_value=self.token(scope=partial)), \
             patch('backend.tiktok_auth._user_info',return_value=self.user()):
            result=self.client.post('/api/integrations/tiktok/callback',
                json={'callback_url':self.config['redirect_uri']+'?code=x&state='+state})
        self.assertEqual(result.status_code,200)
        account=result.json()['accounts'][0]
        self.assertFalse(account['upload_ready']);self.assertEqual(account['token_state'],'active')
        self.assertIn('video.upload',account['missing_scopes'])
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',
            json={**self.config,'redirect_uri':'http://localhost/callback'}).status_code,400)

    def test_loopback_redirect_can_use_the_running_backend_port(self):
        body={**self.config,'redirect_uri':'http://127.0.0.1:8765/api/auth/tiktok/callback'}
        saved=self.client.put('/api/integrations/tiktok/credentials',json=body)
        self.assertEqual(saved.status_code,200)
        self.assertEqual(saved.json()['redirect_uri'],'http://127.0.0.1:8765/api/auth/tiktok/callback')
        wrong={**self.config,'redirect_uri':'http://127.0.0.1:8765/not-the-callback'}
        self.assertEqual(self.client.put('/api/integrations/tiktok/credentials',json=wrong).status_code,400)

    def test_local_callback_is_single_use(self):
        _,state=self.begin()
        with patch('backend.tiktok_auth._token_request',return_value=self.token()), \
             patch('backend.tiktok_auth._user_info',return_value=self.user()):
            first=self.client.get('/api/auth/tiktok/callback',params={'code':'code123','state':state})
        self.assertEqual(first.status_code,200);self.assertIn('TikTok conectado',first.text)
        second=self.client.get('/api/auth/tiktok/callback',params={'code':'code123','state':state})
        self.assertEqual(second.status_code,400)
        self.assertNotIn('access-1',first.text);self.assertNotIn('refresh-1',first.text)

    def test_display_api_account_and_video_errors_degrade(self):
        _,state=self.begin();self.complete(state)
        with patch('backend.tiktok_auth._user_info',return_value=self.user()):
            details=self.client.get('/api/integrations/tiktok/accounts/open-123?environment=sandbox')
        self.assertEqual(details.status_code,200);self.assertTrue(details.json()['display_available'])
        self.assertEqual(details.json()['account']['statistics']['follower_count'],10)
        response=Mock(status_code=200);response.json.return_value={'error':{'code':'ok'},'data':{
            'videos':[{'id':'v1','title':'Historia','view_count':5,'share_url':'https://tiktok.example/v1'}],
            'cursor':1,'has_more':True}}
        with patch('backend.tiktok_auth.requests.post',return_value=response) as call:
            videos=self.client.get('/api/integrations/tiktok/accounts/open-123/videos?environment=sandbox')
        self.assertTrue(videos.json()['available']);self.assertEqual(videos.json()['videos'][0]['id'],'v1')
        self.assertFalse(call.call_args.kwargs['allow_redirects'])
        denied=Mock(status_code=403);denied.json.return_value={'error':{'code':'scope_not_authorized'}}
        with patch('backend.tiktok_auth.requests.post',return_value=denied):
            error=self.client.get('/api/integrations/tiktok/accounts/open-123/videos?environment=sandbox')
        self.assertFalse(error.json()['available']);self.assertEqual(error.json()['reason'],'scope_not_authorized')
        self.assertNotIn('Bearer',error.text)

    def test_multiple_accounts_are_independent_and_assignable(self):
        _,first=self.begin();self.complete(first)
        second_url=self.client.post('/api/integrations/tiktok/authorize',json={'environment':'sandbox'}).json()['authorization_url']
        second=parse_qs(urlsplit(second_url).query)['state'][0]
        other={'access_token':'access-2','expires_in':7200,'open_id':'open-456','refresh_expires_in':15552000,
               'refresh_token':'refresh-2','scope':','.join(tiktok_auth.DEFAULT_SCOPES),'token_type':'Bearer'}
        other_user={**self.user(),'open_id':'open-456','display_name':'Segunda cuenta'}
        with patch('backend.tiktok_auth._token_request',return_value=other), \
             patch('backend.tiktok_auth._user_info',return_value=other_user):
            result=self.client.post('/api/integrations/tiktok/callback',
                json={'callback_url':self.config['redirect_uri']+'?code=code456&state='+second})
        self.assertEqual(result.status_code,200);self.assertEqual(len(result.json()['accounts']),2)
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',1,json.dumps({'name':'Dynamic'})))
        first_settings=publishing.PublishingSettings(enabled=True);first_settings.platforms['tiktok'].account_id='open-123'
        publishing.save_settings('dynamic',first_settings,0)
        second_settings=publishing.PublishingSettings(enabled=True);second_settings.platforms['tiktok'].account_id='open-456'
        self.assertEqual(publishing.save_settings('dynamic',second_settings,1)['platforms']['tiktok']['account_id'],'open-456')
        with patch('backend.tiktok_auth._revoke',return_value='not_required'):
            self.client.post('/api/integrations/tiktok/accounts/open-456/disconnect?environment=sandbox')
        accounts={item['open_id']:item for item in self.client.get('/api/integrations/tiktok').json()['accounts']}
        self.assertEqual(accounts['open-123']['state'],'connected');self.assertEqual(accounts['open-456']['state'],'disconnected')

    def test_invalid_refresh_grant_requires_reconnection(self):
        _,state=self.begin();self.complete(state)
        with persistence.connect() as db:
            db.execute("UPDATE tiktok_accounts SET access_expires_at='2000-01-01T00:00:00+00:00' WHERE open_id='open-123'")
        with patch('backend.tiktok_auth._token_request',side_effect=tiktok_auth.TikTokError('denied','invalid_grant')):
            response=self.client.post('/api/integrations/tiktok/accounts/open-123/validate?environment=sandbox')
        self.assertEqual(response.status_code,400)
        account=self.client.get('/api/integrations/tiktok').json()['accounts'][0]
        self.assertEqual((account['state'],account['token_state']),('reconnect_required','reconnect_required'))
        self.assertFalse(account['upload_ready'])

    def test_network_error_is_sanitized(self):
        with patch('backend.tiktok_auth.requests.get',side_effect=requests.Timeout('private-token')) as get:
            with self.assertRaises(tiktok_auth.TikTokError) as error:
                tiktok_auth._user_info('secret-token','open-123',set(tiktok_auth.CORE_SCOPES),strict=True)
        self.assertNotIn('secret-token',str(error.exception));self.assertFalse(get.call_args.kwargs['allow_redirects'])
