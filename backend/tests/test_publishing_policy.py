import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
from backend import persistence, publishing, publishing_policy as policy, youtube_auth, youtube_upload_state
from backend.main import app


class PublishingPolicyTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.original=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize();youtube_auth.initialize();policy.initialize()
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic_channel',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic_channel',1,json.dumps({'name':'Dynamic'})))
            db.execute('INSERT INTO youtube_app VALUES(1,1,?,?,?)',(b'id',b'secret','2026'))
            db.execute('INSERT INTO youtube_accounts VALUES(?,?,?,?,?,?,?)',('UC1','Channel',1,b'refresh',json.dumps([youtube_auth.READ_SCOPE,youtube_auth.UPLOAD_SCOPE]),'connected','2026'))
        settings=publishing.PublishingSettings(enabled=True,audience_classification='made_for_kids')
        settings.platforms['youtube'].enabled=True;settings.platforms['youtube'].account_id='UC1'
        publishing.save_settings('dynamic_channel',settings,0)
        report={'artifact_hash':'a'*64,'checks':[{'code':x,'status':'pass'} for x in ('decode','video_audio','upload_size','shorts_format')]}
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,metadata,metadata_revision,media_report)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',('p','dynamic_channel','project','youtube','UC1','a'*64,'final/video.mp4',1,
                'awaiting_authorization','2026','2026',json.dumps({'title':'Tema','description':'','hashtags':[]}),1,json.dumps(report)))
        metadata={'title':'Tema','description':'','tags':[],'category_id':'22','privacy':'private',
                  'made_for_kids':True,'contains_synthetic_media':True}
        self.attempt=youtube_upload_state.reserve('p','UC1','a'*64,1,metadata,100)['id']
        self.row={**youtube_upload_state.get(self.attempt),'channel_id':'dynamic_channel','project_id':'project'}
        self.provider=patch('backend.youtube_auth._post_token',return_value={'access_token':'token'})
        self.channels=patch('backend.youtube_auth._channels',return_value=[('UC1','Channel')])
        self.vault=patch('backend.credential_vault.unprotect',return_value='secret')
        self.provider.start();self.channels.start();self.vault.start()

    def tearDown(self):
        self.provider.stop();self.channels.stop();self.vault.stop();persistence.DATABASE=self.original;self.temp.cleanup()

    def test_default_global_pause_and_explicit_approval(self):
        self.assertTrue(policy.pause_status()['global_paused'])
        with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'start')
        with self.assertRaises(policy.PolicyError): policy.record_approval(self.attempt,False)
        policy.record_approval(self.attempt,True)
        with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'start')
        policy.set_pause(False)
        self.assertEqual(policy.youtube_guard(self.row,'start'),'token')
        policy.set_pause(True,'dynamic_channel')
        with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'start')
        policy.set_pause(False,'dynamic_channel')
        self.assertEqual(policy.youtube_guard(self.row,'start'),'token')

    def test_approval_media_scope_and_destination_fail_closed(self):
        policy.record_approval(self.attempt,True);policy.set_pause(False)
        with persistence.connect() as db: db.execute("UPDATE publications SET metadata_revision=2 WHERE id='p'")
        with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'start')
        with persistence.connect() as db:
            db.execute("UPDATE publications SET metadata_revision=1,media_report='{}' WHERE id='p'")
        with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'start')

    def test_guard_rejects_changed_publication_state_and_account_identity(self):
        policy.record_approval(self.attempt,True);policy.set_pause(False)
        with patch('backend.youtube_auth._channels',return_value=[('OTHER','Wrong')]):
            with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'start')
        youtube_upload_state.begin_session(self.attempt)
        with patch('backend.credential_vault.protect',return_value=b'encrypted'):
            youtube_upload_state.save_session(self.attempt,'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=x')
        with persistence.connect() as db: db.execute("UPDATE publications SET state='cancelled' WHERE id='p'")
        with self.assertRaises(policy.PolicyError): policy.youtube_guard(self.row,'upload')

    def test_channel_legacy_audience_policy_is_preserved(self):
        from backend.channel_registry import normalized_config
        self.assertEqual(normalized_config('timo',{'name':'Timo'})['publication_audience_required'],'made_for_kids')
        self.assertNotIn('publication_audience_required',normalized_config('dynamic_channel',{'name':'Dynamic'}))
        settings=publishing.PublishingSettings(audience_classification='not_made_for_kids').model_dump()
        with patch('backend.routes.publishing.channel_registry.get',return_value={'publication_audience_required':'made_for_kids'}):
            result=TestClient(app).put('/api/publishing/channels/timo/settings',json={'expected_revision':0,'settings':settings})
        self.assertEqual(result.status_code,422)

    def test_pause_api_validates_and_persists(self):
        client=TestClient(app)
        self.assertTrue(client.get('/api/publishing/pause').json()['global_paused'])
        self.assertFalse(client.put('/api/publishing/pause',json={'paused':False}).json()['global_paused'])
        self.assertEqual(client.put('/api/publishing/pause',json={'paused':'false'}).status_code,422)

    def test_guarded_engine_never_calls_adapter_while_paused(self):
        from backend import youtube_upload_engine as engine
        policy.record_approval(self.attempt,True)
        adapter=Mock();adapter.start_upload.return_value='https://www.googleapis.com/upload/youtube/v3/videos?upload_id=private'
        with patch('backend.youtube_upload_engine._verified_path'),patch('backend.credential_vault.protect',return_value=b'encrypted'):
            with self.assertRaises(policy.PolicyError): engine.start(self.attempt,policy.youtube_guard,adapter)
            adapter.start_upload.assert_not_called()
            policy.set_pause(False)
            self.assertEqual(engine.start(self.attempt,policy.youtube_guard,adapter)['state'],'session_ready')
            self.assertEqual(adapter.start_upload.call_count,1)
