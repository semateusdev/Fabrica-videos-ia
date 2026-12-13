import hashlib
import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch

from fastapi.testclient import TestClient

from backend import persistence,publishing,publishing_policy,tiktok_auth,tiktok_upload_state
from backend.main import app
from backend.publishing_adapters import OutcomeUnknown
from backend.tiktok_adapter import TikTokSession


class TikTokUploadServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.original=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize();tiktok_auth.initialize()
        self.project=Path(self.temp.name)/'project';(self.project/'final').mkdir(parents=True)
        self.video=self.project/'final'/'video.mp4';self.video.write_bytes(b'video')
        self.hash=hashlib.sha256(b'video').hexdigest()
        self.protect=patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode())
        self.unprotect=patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1])
        self.project_patch=patch('backend.tiktok_upload_service.project_path',return_value=self.project)
        self.protect.start();self.unprotect.start();self.project_patch.start()
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',1,json.dumps({'name':'Dynamic'})))
            db.execute('INSERT INTO tiktok_apps VALUES(?,?,?,?,?,?,?)',('sandbox',1,'key12345'[::-1].encode(),
                'secret12345'[::-1].encode(),tiktok_auth.LOCAL_REDIRECT_URI,json.dumps(list(tiktok_auth.DEFAULT_SCOPES)),'2026'))
            expires=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
            db.execute('''INSERT INTO tiktok_accounts(open_id,display_name,avatar_url,app_revision,
                access_token_cipher,refresh_token_cipher,access_expires_at,refresh_expires_at,scopes,state,
                verified_at,environment) VALUES(?,?,?,?,?,?,?,?,?,?,?,'sandbox')''',('open-123','Cuenta','',1,
                b'access-token'[::-1],b'refresh-token'[::-1],expires,expires,json.dumps(list(tiktok_auth.DEFAULT_SCOPES)),'connected','2026'))
        settings=publishing.PublishingSettings(enabled=True);settings.platforms['tiktok'].enabled=True
        settings.platforms['tiktok'].account_id='open-123';publishing.save_settings('dynamic',settings,0)
        report={'artifact_hash':self.hash,'checks':[{'code':code,'status':'pass'} for code in ('decode','video_audio','api_container','api_codec','api_frame_rate','api_dimensions','api_duration','api_size')]}
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,metadata,metadata_revision,media_report)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',('p','dynamic','project','tiktok','open-123',self.hash,
                'final/video.mp4',1,'manual_action_required','2026','2026',json.dumps({'title':'Tema','description':'Texto','hashtags':['#historia']}),1,json.dumps(report)))
        publishing_policy.set_pause(False)
        self.adapter=Mock();self.adapter.initialize_upload.return_value=TikTokSession('publish-1','https://upload.example/session')
        self.adapter_patch=patch('backend.tiktok_upload_service.TikTokAdapter',return_value=self.adapter);self.adapter_patch.start()
        self.client=TestClient(app)
        self.body={'account_id':'open-123','artifact_hash':self.hash,'metadata_revision':1,'configuration_revision':1,'confirmed':True}

    def tearDown(self):
        self.client.close();self.adapter_patch.stop();self.project_patch.stop();self.protect.stop();self.unprotect.stop()
        persistence.DATABASE=self.original;self.temp.cleanup()

    def approve(self):
        return self.client.post('/api/publishing/publications/p/tiktok-approval',json=self.body)

    def test_explicit_approval_transfers_draft_and_tracks_user_completion(self):
        self.assertEqual(self.client.post('/api/publishing/publications/p/tiktok-approval',json={**self.body,'confirmed':False}).status_code,409)
        response=self.approve();self.assertEqual(response.status_code,201);attempt=response.json()['id']
        action='/api/publishing/tiktok-attempts/'+attempt+'/'
        self.assertEqual(self.client.post(action+'start').json()['state'],'session_ready')
        self.assertEqual(self.client.post(action+'send-next').json()['state'],'awaiting_status')
        self.assertEqual(self.adapter.transfer_chunk.call_count,1)
        self.adapter.fetch_status.return_value={'status':'SEND_TO_USER_INBOX','fail_reason':None}
        self.assertEqual(self.client.post(action+'check-status').json()['state'],'awaiting_user')
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'manual_action_required')
        self.adapter.fetch_status.return_value={'status':'PUBLISH_COMPLETE','fail_reason':None}
        self.assertEqual(self.client.post(action+'check-status').json()['state'],'published')
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'published')
        self.assertNotIn('access-token',response.text);self.assertNotIn('upload.example',response.text)

    def test_uncertain_chunk_is_never_replayed(self):
        attempt=self.approve().json()['id'];action='/api/publishing/tiktok-attempts/'+attempt+'/'
        self.client.post(action+'start');self.adapter.transfer_chunk.side_effect=OutcomeUnknown('timeout')
        self.assertEqual(self.client.post(action+'send-next').status_code,409)
        self.assertEqual(self.client.get('/api/publishing/publications/p/tiktok-attempt').json()['attempt']['state'],'outcome_unknown')
        self.assertEqual(self.client.post(action+'send-next').status_code,409)
        self.assertEqual(self.adapter.transfer_chunk.call_count,1)

    def test_uncertain_start_and_failed_media_never_send(self):
        attempt=self.approve().json()['id'];action='/api/publishing/tiktok-attempts/'+attempt+'/'
        self.adapter.initialize_upload.side_effect=OutcomeUnknown('timeout')
        self.assertEqual(self.client.post(action+'start').status_code,409)
        self.assertEqual(self.client.get('/api/publishing/publications/p/tiktok-attempt').json()['attempt']['state'],'outcome_unknown')
        self.adapter.initialize_upload.reset_mock(side_effect=True);self.adapter.transfer_chunk.reset_mock();self.adapter.initialize_upload.return_value=TikTokSession('publish-2','https://upload.example/session')
        with persistence.connect() as db:
            report=json.loads(db.execute("SELECT media_report FROM publications WHERE id='p'").fetchone()[0]);report['checks'][0]['status']='fail'
            db.execute('UPDATE publications SET media_report=? WHERE id=?',(json.dumps(report),'p'))
        self.assertEqual(self.approve().status_code,409);self.adapter.transfer_chunk.assert_not_called()

    def test_disconnect_revokes_future_writes(self):
        attempt=self.approve().json()['id'];action='/api/publishing/tiktok-attempts/'+attempt+'/'
        with patch('backend.tiktok_auth._revoke',return_value='confirmed'):
            delivered=tiktok_auth.disconnect('open-123')
        self.assertTrue(delivered['disconnected'])
        self.assertEqual(self.client.post(action+'start').status_code,409)
        self.adapter.initialize_upload.assert_not_called()

    def test_channel_visual_revision_does_not_block_draft_upload(self):
        with persistence.connect() as db:
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',4,json.dumps({'name':'Dynamic updated'})))
            db.execute('UPDATE channels SET revision=4 WHERE id=?',('dynamic',))
        attempt=self.approve().json()['id'];action='/api/publishing/tiktok-attempts/'+attempt+'/'
        response=self.client.post(action+'start')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['state'],'session_ready')

    def test_publishing_settings_revision_change_requires_new_authorization(self):
        attempt=self.approve().json()['id'];action='/api/publishing/tiktok-attempts/'+attempt+'/'
        with persistence.connect() as db:
            row=db.execute('SELECT settings FROM publishing_settings WHERE channel_id=?',('dynamic',)).fetchone()
            db.execute('UPDATE publishing_settings SET revision=2 WHERE channel_id=?',('dynamic',))
        response=self.client.post(action+'start')
        self.assertEqual(response.status_code,409)
        self.assertIn('configuraci',response.json()['detail'])
        self.adapter.initialize_upload.assert_not_called()

    def test_partial_permissions_keep_account_but_block_upload(self):
        scopes=[scope for scope in tiktok_auth.DEFAULT_SCOPES if scope!=tiktok_auth.UPLOAD_SCOPE]
        with persistence.connect() as db:
            db.execute('UPDATE tiktok_accounts SET scopes=? WHERE open_id=?',(json.dumps(scopes),'open-123'))
        response=self.approve()
        self.assertEqual(response.status_code,409)
        self.adapter.initialize_upload.assert_not_called()
