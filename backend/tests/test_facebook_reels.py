import hashlib
import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from fastapi.testclient import TestClient
from backend import facebook_auth, facebook_reels, persistence, publishing, publishing_policy
from backend.facebook_reels_adapter import FacebookReelsAdapter
from backend.main import app
from backend.publishing_adapters import OutcomeUnknown, PublishingError


class FacebookReelsTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.previous=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize();facebook_auth.initialize()
        self.project=Path(self.temp.name)/'project';(self.project/'final').mkdir(parents=True)
        self.video=self.project/'final'/'video.mp4';self.video.write_bytes(b'video');self.digest=hashlib.sha256(b'video').hexdigest()
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',1,json.dumps({'name':'Canal'})))
            db.execute('INSERT INTO facebook_app VALUES(1,1,?,?,?,?)',(b'id',b'secret','https://example.org/','2026'))
            db.execute('''INSERT INTO facebook_pages(page_id,page_name,app_revision,token_cipher,scopes,tasks,state,verified_at,user_token_cipher)
                VALUES(?,?,?,?,?,?,?,?,?)''',('111','Página',1,b'nekot',json.dumps(list(facebook_auth.SCOPES)),json.dumps(['CREATE_CONTENT']),'connected','2026',b'resu'))
        settings=publishing.PublishingSettings(enabled=True,window_start=0,window_end=24,minimum_interval_hours=0,maximum_daily_posts=100)
        settings.platforms['facebook'].enabled=True;settings.platforms['facebook'].account_id='111';publishing.save_settings('dynamic',settings,0)
        checks=('decode','video_audio','reel_dimensions','reel_aspect','reel_duration','reel_frame_rate','reel_codec')
        report={'artifact_hash':self.digest,'checks':[{'code':key,'status':'pass'} for key in checks]}
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,metadata,metadata_revision,media_report)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',('p','dynamic','project','facebook','111',self.digest,'final/video.mp4',1,'awaiting_authorization','2026','2026',
                json.dumps({'title':'Tema','description':'Texto','hashtags':['#historia']}),1,json.dumps(report)))
        self.adapter=Mock();self.adapter.start.return_value={'video_id':'123','upload_url':'https://rupload.facebook.com/video-upload/v27.0/123'}
        self.patches=[patch('backend.facebook_reels.project_path',return_value=self.project),
          patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode()),
          patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1]),
          patch('backend.facebook_auth.validate',return_value={}),patch('backend.facebook_reels.FacebookReelsAdapter',return_value=self.adapter)]
        for item in self.patches:item.start()
        self.client=TestClient(app)
        self.body={'account_id':'111','artifact_hash':self.digest,'metadata_revision':1,'configuration_revision':1,
          'is_ai_generated':True,'video_state':'PUBLISHED','scheduled_publish_time':None,'confirmed':True}

    def tearDown(self):
        self.client.close()
        for item in self.patches:item.stop()
        persistence.DATABASE=self.previous;self.temp.cleanup()

    def approve(self):
        response=self.client.post('/api/publishing/publications/p/facebook-approval',json=self.body)
        self.assertEqual(response.status_code,201);return response.json()['id']

    def test_legacy_unknown_reel_duration_inside_documented_range_is_accepted(self):
        with persistence.connect() as db:
            report=json.loads(db.execute("SELECT media_report FROM publications WHERE id='p'").fetchone()[0])
            for check in report['checks']:
                if check['code']=='reel_duration': check['status']='unknown'
            report['observed']={'duration_seconds':73.0}
            db.execute("UPDATE publications SET media_report=? WHERE id='p'",(json.dumps(report),))
        self.approve()

    def test_unknown_reel_duration_outside_documented_range_is_rejected(self):
        with persistence.connect() as db:
            report=json.loads(db.execute("SELECT media_report FROM publications WHERE id='p'").fetchone()[0])
            for check in report['checks']:
                if check['code']=='reel_duration': check['status']='unknown'
            report['observed']={'duration_seconds':120.0}
            db.execute("UPDATE publications SET media_report=? WHERE id='p'",(json.dumps(report),))
        response=self.client.post('/api/publishing/publications/p/facebook-approval',json=self.body)
        self.assertEqual(response.status_code,409)
        self.assertIn('verificacion',response.json()['detail'])

    def test_explicit_page_approval_pause_and_confirmed_publication(self):
        url='/api/publishing/publications/p/facebook-approval'
        self.assertEqual(self.client.post(url,json={**self.body,'confirmed':False}).status_code,409)
        self.assertEqual(self.client.post(url,json={**self.body,'account_id':'222'}).status_code,409)
        attempt=self.approve();action='/api/publishing/facebook-attempts/'+attempt+'/'
        self.assertEqual(self.client.post(action+'start').status_code,409);self.adapter.start.assert_not_called()
        publishing_policy.set_pause(False)
        self.assertEqual(self.client.post(action+'start').json()['state'],'session_ready')
        self.assertEqual(self.client.post(action+'upload').json()['state'],'uploaded')
        self.assertEqual(self.client.post(action+'finish').json()['state'],'processing')
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'processing')
        self.adapter.status.return_value={'state':'published','publish_time':1796760000}
        self.assertEqual(self.client.post(action+'reconcile').json()['state'],'published')
        result=self.client.get('/api/publishing/publications/p').json()
        self.assertEqual(result['state'],'published');self.assertIsNone(result['public_url'])
        self.assertNotIn('token',str(result))
        with persistence.connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='published'").fetchone()[0],1)

    def test_uncertain_transfer_requires_status_before_resume(self):
        attempt=self.approve();action='/api/publishing/facebook-attempts/'+attempt+'/'
        publishing_policy.set_pause(False);self.client.post(action+'start')
        self.adapter.upload.side_effect=OutcomeUnknown('timeout')
        self.assertEqual(self.client.post(action+'upload').status_code,409)
        self.assertEqual(self.client.post(action+'upload').status_code,409)
        self.assertEqual(self.adapter.upload.call_count,1)
        self.adapter.status.return_value={'state':'processing','offset':2,'upload_state':'in_progress'}
        result=self.client.post(action+'reconcile').json()
        self.assertEqual((result['state'],result['offset']),('session_ready',2))

    def test_confirmed_publication_time_overrides_requested_time(self):
        attempt=self.approve()
        observed=datetime.now(timezone.utc)-timedelta(hours=1)
        with persistence.connect() as db:
            db.execute("UPDATE facebook_reel_attempts SET state='published',finish_started_at=? WHERE id=?",
                ((observed-timedelta(hours=2)).isoformat(),attempt))
            db.execute("UPDATE publications SET state='published',published_at=?,updated_at=? WHERE id='p'",
                (observed.isoformat(),observed.isoformat()))
            self.assertEqual(facebook_reels._occupied(db,'111'),[observed])
            db.execute("UPDATE publications SET published_at=NULL WHERE id='p'")
            self.assertEqual(facebook_reels._occupied(db,'111'),[observed])

    def test_uncertain_finish_never_replays(self):
        attempt=self.approve();action='/api/publishing/facebook-attempts/'+attempt+'/'
        publishing_policy.set_pause(False);self.client.post(action+'start');self.client.post(action+'upload')
        self.adapter.finish.side_effect=OutcomeUnknown('timeout')
        self.assertEqual(self.client.post(action+'finish').status_code,409)
        self.adapter.status.return_value={'state':'processing','publishing_state':'not_started'}
        self.assertEqual(self.client.post(action+'reconcile').json()['state'],'outcome_unknown')
        self.assertEqual(self.client.post(action+'finish').status_code,409);self.assertEqual(self.adapter.finish.call_count,1)

    def test_interrupted_start_is_not_replayed(self):
        attempt=self.approve()
        with persistence.connect() as db:db.execute("UPDATE facebook_reel_attempts SET state='starting' WHERE id=?",(attempt,))
        facebook_reels.recover();self.assertEqual(facebook_reels.get(attempt)['state'],'outcome_unknown')
        self.assertEqual(self.client.post('/api/publishing/facebook-attempts/'+attempt+'/start').status_code,409)

    def test_scheduled_time_mismatch_requires_review(self):
        target=(datetime.now(timezone.utc)+timedelta(days=2)).replace(microsecond=0)
        self.body.update(video_state='SCHEDULED',scheduled_publish_time=target.isoformat())
        attempt=self.approve();action='/api/publishing/facebook-attempts/'+attempt+'/'
        publishing_policy.set_pause(False);self.client.post(action+'start');self.client.post(action+'upload');self.client.post(action+'finish')
        self.adapter.status.return_value={'state':'scheduled_remote','publish_time':int(target.timestamp())+3600}
        result=self.client.post(action+'reconcile').json()
        self.assertEqual(result['state'],'manual_action_required')
        self.assertIsNone(self.client.get('/api/publishing/publications/p').json()['remote_scheduled_at'])

    def test_local_meta_rate_limit_prevents_finish_request(self):
        attempt=self.approve();action='/api/publishing/facebook-attempts/'+attempt+'/'
        publishing_policy.set_pause(False);self.client.post(action+'start');self.client.post(action+'upload')
        with persistence.connect() as db:
            stamp=datetime.now(timezone.utc).isoformat()
            for index in range(30):
                db.execute('''INSERT INTO facebook_reel_attempts(id,publication_id,account_id,artifact_hash,metadata_revision,
                    configuration_revision,metadata_snapshot,total_bytes,state,finish_started_at,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(f'old-{index}',f'old-publication-{index}','111',self.digest,1,1,
                    json.dumps({'video_state':'DRAFT'}),5,'processing',stamp,stamp,stamp))
        self.assertEqual(self.client.post(action+'finish').status_code,409)
        self.adapter.finish.assert_not_called()


class FacebookAdapterTest(unittest.TestCase):
    def test_official_host_status_and_sanitized_timeout(self):
        session=Mock();adapter=FacebookReelsAdapter(session)
        session.post.return_value=Mock(status_code=200);session.post.return_value.json.return_value={'video_id':'123','upload_url':'https://rupload.facebook.com/video-upload/v27.0/123'}
        self.assertEqual(adapter.start('secret','111')['video_id'],'123')
        self.assertFalse(session.post.call_args.kwargs['allow_redirects'])
        session.post.return_value.json.return_value={'video_id':'123','upload_url':'https://evil.example/video-upload/v27.0/123'}
        with self.assertRaises(OutcomeUnknown):adapter.start('secret','111')
        session.get.return_value=Mock(status_code=200);session.get.return_value.json.return_value={'id':'123','status':{'video_status':'ready','publishing_phase':{'status':'complete','publish_status':'published'}}}
        result=adapter.status('secret','123');self.assertEqual(result['state'],'published');self.assertIsNone(result['public_url'])
        session.get.return_value.json.return_value={'id':'123','permalink_url':'https://www.facebook.com/reel/123',
            'status':{'video_status':'ready','publishing_phase':{'status':'complete','publish_status':'published'}}}
        self.assertEqual(adapter.status('secret','123')['public_url'],'https://www.facebook.com/reel/123')
        session.get.return_value.json.return_value={'id':'123','permalink_url':'https://evil.example/reel/123',
            'status':{'video_status':'ready','publishing_phase':{'status':'complete','publish_status':'published'}}}
        self.assertIsNone(adapter.status('secret','123')['public_url'])
        session.get.side_effect=requests.Timeout('secret')
        with self.assertRaises(PublishingError) as error:adapter.status('secret','123')
        self.assertNotIn('secret',str(error.exception))
