import json
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import requests
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from backend import facebook_auth, persistence, publishing
from backend.main import app


class FacebookAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.previous=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize()
        self.protect=patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode())
        self.unprotect=patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1])
        self.protect.start();self.unprotect.start();self.client=TestClient(app)
        self.config={'app_id':'123456789','app_secret':'secret-123456789','redirect_uri':'https://example.org/oauth/callback'}

    def tearDown(self):
        self.client.close();self.protect.stop();self.unprotect.stop();persistence.DATABASE=self.previous;self.temp.cleanup()

    def mock_graph(self,path,params=None,token=None):
        scopes=list(facebook_auth.SCOPES)
        if path=='/oauth/access_token': return {'access_token':'long-user' if params.get('grant_type') else 'short-user'}
        if path=='/debug_token':
            inp=params['input_token'];data={'is_valid':True,'app_id':'123456789','scopes':scopes}
            if inp=='long-user': return {'data':{**data,'type':'USER'}}
            if inp=='page-secret': return {'data':{**data,'type':'PAGE','profile_id':'111'}}
        if path=='/me/accounts': return {'data':[{'id':'111','name':'Página real','access_token':'page-secret','tasks':['CREATE_CONTENT']}]}
        if path=='/111': return {'id':'111','name':'Página real'}
        raise AssertionError(path)

    def begin(self):
        self.assertEqual(self.client.put('/api/integrations/facebook/credentials',json=self.config).status_code,200)
        response=self.client.post('/api/integrations/facebook/authorize').json()
        return parse_qs(urlsplit(response['authorization_url']).query)['state'][0]

    def test_official_flow_verifies_and_maps_page_without_exposing_tokens(self):
        state=self.begin()
        with patch('backend.facebook_auth._get',side_effect=self.mock_graph):
            result=self.client.post('/api/integrations/facebook/callback',json={'callback_url':self.config['redirect_uri']+'?code=code123&state='+state})
            self.assertEqual(result.status_code,200);page=result.json()['pages'][0]
            self.assertEqual((page['page_id'],page['state']),('111','connected'))
            self.assertNotIn('page-secret',result.text);self.assertNotIn('secret-123456789',result.text)
            settings=publishing.PublishingSettings(enabled=True);settings.platforms['facebook'].account_id='111'
            self.assertEqual(publishing.save_settings('dynamic',settings,0)['platforms']['facebook']['account_id'],'111')
            self.assertEqual(self.client.post('/api/integrations/facebook/pages/111/validate').status_code,200)
            self.assertEqual(self.client.post('/api/integrations/facebook/pages/111/disconnect').status_code,200)
            with self.assertRaises(publishing.ConfigurationError): publishing.save_settings('other',settings,0)
        with persistence.connect() as db:
            self.assertIsNone(db.execute('SELECT token_cipher FROM facebook_pages WHERE page_id=?',('111',)).fetchone()[0])

    def test_wrong_state_or_redirect_never_exchanges_code(self):
        state=self.begin()
        with patch('backend.facebook_auth._get') as graph:
            result=self.client.post('/api/integrations/facebook/callback',json={'callback_url':'https://evil.example/oauth/callback?code=x&state='+state})
            self.assertEqual(result.status_code,400);graph.assert_not_called()
            self.assertEqual(self.client.post('/api/integrations/facebook/callback',json={'callback_url':self.config['redirect_uri']+'?code=x&state='+state}).status_code,400)
        self.assertEqual(self.client.put('/api/integrations/facebook/credentials',json={**self.config,'redirect_uri':'http://localhost/callback'}).status_code,400)

    def test_granular_permissions_and_revocation_fail_closed(self):
        state=self.begin()
        def limited(path,params=None,token=None):
            response=self.mock_graph(path,params,token)
            if path=='/debug_token' and params['input_token']=='long-user':
                response['data']['granular_scopes']=[{'scope':'pages_manage_posts','target_ids':['222']}]
            return response
        with patch('backend.facebook_auth._get',side_effect=limited):
            response=self.client.post('/api/integrations/facebook/callback',json={'callback_url':self.config['redirect_uri']+'?code=x&state='+state})
            self.assertEqual(response.json()['pages'][0]['state'],'limited')
            settings=publishing.PublishingSettings();settings.platforms['facebook'].account_id='111'
            with self.assertRaises(publishing.ConfigurationError): publishing.save_settings('dynamic',settings,0)

    def test_graph_failures_are_sanitized_and_redirects_disabled(self):
        with patch('backend.facebook_auth.requests.get',side_effect=requests.Timeout('private-token-in-error')) as get:
            with self.assertRaises(facebook_auth.FacebookError) as error:
                facebook_auth._get('/me/accounts',{'limit':100},'private-token')
            self.assertNotIn('private-token',str(error.exception))
            self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_current_page_task_is_revalidated_and_revocation_blocks_mapping(self):
        state=self.begin()
        def modern(path,params=None,token=None):
            result=self.mock_graph(path,params,token)
            if path=='/me/accounts': result['data'][0]['tasks']=['PROFILE_PLUS_CREATE_CONTENT']
            return result
        with patch('backend.facebook_auth._get',side_effect=modern):
            result=self.client.post('/api/integrations/facebook/callback',json={'callback_url':self.config['redirect_uri']+'?code=x&state='+state})
            self.assertEqual(result.json()['pages'][0]['state'],'connected')
        def revoked(path,params=None,token=None):
            result=self.mock_graph(path,params,token)
            if path=='/me/accounts': result['data'][0]['tasks']=[]
            return result
        with patch('backend.facebook_auth._get',side_effect=revoked):
            self.assertEqual(self.client.post('/api/integrations/facebook/pages/111/validate').status_code,400)
            self.assertEqual(self.client.get('/api/integrations/facebook').json()['pages'][0]['state'],'limited')

    def test_existing_oauth_schema_migrates_without_disconnecting_pages(self):
        with persistence.connect() as db:
            db.execute('DROP TABLE IF EXISTS facebook_pages')
            db.execute('''CREATE TABLE facebook_pages (
                page_id TEXT PRIMARY KEY,page_name TEXT NOT NULL,app_revision INTEGER NOT NULL,
                token_cipher BLOB,scopes TEXT NOT NULL,tasks TEXT NOT NULL,state TEXT NOT NULL,
                verified_at TEXT NOT NULL,user_token_cipher BLOB)''')
            db.execute('''INSERT INTO facebook_pages VALUES('111','Página OAuth',1,?,?,?,'connected','2026',?)''',
                       (b'token',json.dumps(list(facebook_auth.SCOPES)),json.dumps(['CREATE_CONTENT']),b'user'))
        facebook_auth.initialize()
        page=self.client.get('/api/integrations/facebook').json()['pages'][0]
        self.assertEqual((page['connection_method'],page['state'],page['publishing_ready']),('oauth','connected',True))

    def direct_graph(self,path,params=None,token=None):
        now=int(datetime.now(timezone.utc).timestamp())
        identities={'page-token-one-123456':('1301603913044510','Colombia de AntaÃ±o'),
                    'page-token-two-123456':('1301603913044511','Segunda pÃ¡gina'),
                    'expired-token-123456':('1301603913044510','Colombia de AntaÃ±o'),
                    'data-expired-token-123456':('1301603913044510','Colombia de AntaÃ±o'),
                    'user-token-123456':('999999999','Usuario')}
        if path=='/me':
            ident,name=identities.get(token,('unexpected','Unexpected'))
            return {'id':ident,'name':name}
        if path=='/debug_token':
            inp=params['input_token']
            if inp=='user-token-123456':return {'data':{'is_valid':True,'app_id':'123456789','type':'USER',
                'scopes':list(facebook_auth.SCOPES),'expires_at':now+3600}}
            if inp=='expired-token-123456':return {'data':{'is_valid':True,'app_id':'123456789','type':'PAGE',
                'profile_id':'1301603913044510','scopes':list(facebook_auth.SCOPES),'expires_at':now-60}}
            if inp=='data-expired-token-123456':return {'data':{'is_valid':True,'app_id':'123456789','type':'PAGE',
                'profile_id':'1301603913044510','scopes':list(facebook_auth.SCOPES),'expires_at':now+3600,
                'data_access_expires_at':now-60}}
            ident,name=identities.get(inp,('1301603913044510','Colombia de AntaÃ±o'))
            return {'data':{'is_valid':True,'app_id':'123456789','type':'PAGE','profile_id':ident,
                'scopes':list(facebook_auth.SCOPES),'expires_at':now+3600,'data_access_expires_at':now+86400,
                'application':{'name':'VideoFactory'}}}
        raise AssertionError(path)

    def test_direct_page_token_connects_without_redirect_and_supports_multiple_pages(self):
        with patch('backend.facebook_auth._get',side_effect=self.direct_graph):
            first=self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'page-token-one-123456','app_id':'123456789','app_secret':'secret-123456789'})
            self.assertEqual(first.status_code,200);page=first.json()['pages'][0]
            self.assertEqual(page['connection_method'],'page_token')
            self.assertEqual((page['page_id'],page['page_name'],page['state']),('1301603913044510','Colombia de AntaÃ±o','connected'))
            self.assertTrue(page['publishing_ready']);self.assertEqual(page['app_id'],'123456789')
            self.assertNotIn('page-token-one-123456',first.text);self.assertNotIn('secret-123456789',first.text)
            self.assertIsNone(first.json()['redirect_uri'])
            second=self.client.post('/api/integrations/facebook/page-token',json={'page_access_token':'page-token-two-123456'})
            self.assertEqual(second.status_code,200);self.assertEqual(len(second.json()['pages']),2)
            self.assertEqual(second.json()['direct_app_ids'],['123456789'])
            self.assertEqual(self.client.post('/api/integrations/facebook/pages/1301603913044510/validate').status_code,200)
        settings=publishing.PublishingSettings(enabled=True);settings.platforms['facebook'].account_id='1301603913044510'
        self.assertEqual(publishing.save_settings('dynamic',settings,0)['platforms']['facebook']['account_id'],'1301603913044510')
        self.assertEqual(self.client.post('/api/integrations/facebook/pages/1301603913044511/disconnect').status_code,200)
        with persistence.connect() as db:
            self.assertIsNone(db.execute("SELECT token_cipher FROM facebook_pages WHERE page_id='1301603913044511'").fetchone()[0])

    def test_direct_token_rejects_user_expired_and_restricted_tokens(self):
        with patch('backend.facebook_auth._get',side_effect=self.direct_graph):
            self.assertEqual(self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'user-token-123456','app_id':'123456789','app_secret':'secret-123456789'}).status_code,400)
            self.assertEqual(self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'expired-token-123456','app_id':'123456789','app_secret':'secret-123456789'}).status_code,400)
            self.assertEqual(self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'data-expired-token-123456','app_id':'123456789','app_secret':'secret-123456789'}).status_code,400)
            with persistence.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM facebook_pages').fetchone()[0],0)
        def limited(path,params=None,token=None):
            result=self.direct_graph(path,params,token)
            if path=='/debug_token' and params['input_token']=='page-token-one-123456':
                result['data']['scopes']=[scope for scope in result['data']['scopes'] if scope!='pages_manage_posts']
            return result
        with patch('backend.facebook_auth._get',side_effect=limited):
            response=self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'page-token-one-123456','app_id':'123456789','app_secret':'secret-123456789'})
            self.assertEqual(response.status_code,200);page=response.json()['pages'][0]
            self.assertEqual((page['state'],page['permission_state'],page['publishing_ready']),('limited','revoked',False))
        settings=publishing.PublishingSettings(enabled=True);settings.platforms['facebook'].account_id='1301603913044510'
        with self.assertRaises(publishing.ConfigurationError):publishing.save_settings('dynamic',settings,0)

    def test_direct_revalidation_marks_expired_token_and_blocks_mapping(self):
        with patch('backend.facebook_auth._get',side_effect=self.direct_graph):
            self.assertEqual(self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'page-token-one-123456','app_id':'123456789','app_secret':'secret-123456789'}).status_code,200)
        def revoked(path,params=None,token=None):
            if path=='/debug_token':
                return {'data':{'is_valid':False,'error':{'code':190,'error_subcode':463}}}
            return self.direct_graph(path,params,token)
        with patch('backend.facebook_auth._get',side_effect=revoked):
            self.assertEqual(self.client.post('/api/integrations/facebook/pages/1301603913044510/validate').status_code,400)
        page=self.client.get('/api/integrations/facebook').json()['pages'][0]
        self.assertEqual((page['state'],page['publishing_ready'],page['last_check_error']),('expired',False,'token_expired'))
        settings=publishing.PublishingSettings(enabled=True);settings.platforms['facebook'].account_id='1301603913044510'
        with self.assertRaises(publishing.ConfigurationError):publishing.save_settings('dynamic',settings,0)

    def test_direct_token_replacement_is_bound_to_the_selected_page(self):
        with patch('backend.facebook_auth._get',side_effect=self.direct_graph):
            self.assertEqual(self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'page-token-one-123456','app_id':'123456789','app_secret':'secret-123456789'}).status_code,200)
            wrong=self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'page-token-two-123456','app_id':'123456789','app_secret':'secret-123456789',
                'expected_page_id':'1301603913044510'})
            self.assertEqual(wrong.status_code,400)
            self.assertEqual(len(self.client.get('/api/integrations/facebook').json()['pages']),1)
            right=self.client.post('/api/integrations/facebook/page-token',json={
                'page_access_token':'page-token-one-123456','app_id':'123456789','app_secret':'secret-123456789',
                'expected_page_id':'1301603913044510'})
            self.assertEqual(right.status_code,200)
            self.assertEqual(right.json()['pages'][0]['page_id'],'1301603913044510')
