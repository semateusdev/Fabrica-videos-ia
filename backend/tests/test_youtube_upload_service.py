import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
from backend import persistence, publishing, publishing_policy, youtube_auth, youtube_upload_state
from backend.main import app
from backend.publishing_adapters import OutcomeUnknown, UploadProgress


class YouTubeUploadServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.original=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize();youtube_auth.initialize();youtube_upload_state.initialize()
        self.project=Path(self.temp.name)/'project';(self.project/'final').mkdir(parents=True)
        self.video=self.project/'final'/'video.mp4';self.video.write_bytes(b'video')
        self.hash=hashlib.sha256(b'video').hexdigest()
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',1,json.dumps({'name':'Dynamic'})))
            db.execute('INSERT INTO youtube_app VALUES(1,1,?,?,?)',(b'id',b'secret','2026'))
            db.execute('INSERT INTO youtube_accounts VALUES(?,?,?,?,?,?,?)',('UC1','Channel',1,b'refresh',json.dumps([youtube_auth.READ_SCOPE,youtube_auth.UPLOAD_SCOPE]),'connected','2026'))
        settings=publishing.PublishingSettings(enabled=True,audience_classification='made_for_kids')
        settings.platforms['youtube'].enabled=True;settings.platforms['youtube'].account_id='UC1'
        publishing.save_settings('dynamic',settings,0)
        report={'artifact_hash':self.hash,'checks':[{'code':x,'status':'pass'} for x in ('decode','video_audio','upload_size','shorts_format')]}
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,metadata,metadata_revision,media_report)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',('p','dynamic','project','youtube','UC1',self.hash,'final/video.mp4',1,
                'awaiting_authorization','2026','2026',json.dumps({'title':'Tema','description':'Texto','hashtags':['#historia']}),1,json.dumps(report)))
        self.adapter=Mock();self.adapter.start_upload.return_value='https://www.googleapis.com/upload/youtube/v3/videos?upload_id=secret'
        self.patches=[patch('backend.youtube_upload_service.project_path',return_value=self.project),
                      patch('backend.youtube_upload_engine.project_path',return_value=self.project),
                      patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode()),
                      patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1]),
                      patch('backend.youtube_auth._post_token',return_value={'access_token':'token'}),
                      patch('backend.youtube_auth._channels',return_value=[('UC1','Channel')]),
                      patch('backend.youtube_upload_engine.YouTubeAdapter',return_value=self.adapter)]
        for p in self.patches:p.start()
        self.client=TestClient(app)
        self.body={'account_id':'UC1','artifact_hash':self.hash,'metadata_revision':1,'configuration_revision':1,
                   'category_id':'22','privacy':'private','made_for_kids':True,'contains_synthetic_media':True,'confirmed':True}

    def tearDown(self):
        self.client.close()
        for p in self.patches:p.stop()
        persistence.DATABASE=self.original;self.temp.cleanup()

    def test_explicit_approval_pause_and_confirmed_status(self):
        url='/api/publishing/publications/p/youtube-approval'
        self.assertEqual(self.client.post(url,json={**self.body,'confirmed':False}).status_code,409)
        self.assertEqual(self.client.post(url,json={**self.body,'account_id':'WRONG'}).status_code,409)
        response=self.client.post(url,json=self.body);self.assertEqual(response.status_code,201)
        attempt=response.json()['id'];action='/api/publishing/youtube-attempts/'+attempt+'/'
        self.assertEqual(self.client.post(action+'start').status_code,409);self.adapter.start_upload.assert_not_called()
        publishing_policy.set_pause(False)
        self.assertEqual(self.client.post(action+'start').json()['state'],'session_ready')
        self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        self.assertEqual(self.client.post(action+'send-next').json()['state'],'processing')
        youtube_auth.metrics_consent('UC1',True)
        self.adapter.reconcile_publication.return_value={'state':'published','remote_id':'video123','url':'https://www.youtube.com/watch?v=video123',
            'metrics':{'viewCount':17,'likeCount':0,'commentCount':None}}
        result=self.client.post(action+'check-publication').json()
        self.assertEqual(result['state'],'published');self.assertEqual(result['public_url'],'https://www.youtube.com/watch?v=video123')
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'published')
        with persistence.connect() as db:
            metrics=db.execute('SELECT metric,value,account_id,remote_id,definition,measured_at FROM publication_metric_observations ORDER BY metric').fetchall()
            self.assertEqual([(r['metric'],r['value']) for r in metrics],[('likeCount',0),('viewCount',17)])
            self.assertTrue(all(r['account_id']=='UC1' and r['remote_id']=='video123' and r['measured_at'] for r in metrics))
            db.execute("INSERT INTO publication_metric_observations VALUES('p','youtube','UC1','video123','viewCount','youtube.videos.statistics.viewCount',99,'2000-01-01T00:00:00+00:00')")
        observations=self.client.get('/api/publishing/publications/p/metrics').json()
        self.assertEqual({m['metric']:m['value'] for m in observations},{'viewCount':17,'likeCount':0})
        youtube_auth.metrics_consent('UC1',False)
        self.assertEqual(self.client.get('/api/publishing/publications/p/metrics').json(),[])
        self.assertNotIn('secret',str(result))

    def test_uncertain_upload_requires_reconciliation(self):
        attempt=self.client.post('/api/publishing/publications/p/youtube-approval',json=self.body).json()['id']
        publishing_policy.set_pause(False);action='/api/publishing/youtube-attempts/'+attempt+'/'
        self.client.post(action+'start');self.adapter.upload_chunk.side_effect=OutcomeUnknown('timeout')
        self.assertEqual(self.client.post(action+'send-next').status_code,409)
        self.assertEqual(self.client.get('/api/publishing/publications/p/youtube-attempt').json()['attempt']['state'],'outcome_unknown')
        self.assertEqual(self.client.post(action+'send-next').status_code,409)
        self.assertEqual(self.adapter.upload_chunk.call_count,1)
        self.adapter.reconcile_upload.return_value=UploadProgress('incomplete',next_offset=0)
        self.assertEqual(self.client.post(action+'reconcile').json()['state'],'session_ready')

    def test_scheduled_approval_forces_private_visibility(self):
        from datetime import datetime, timedelta, timezone
        settings= publishing.PublishingSettings.model_validate({k:v for k,v in publishing.settings_for('dynamic').items() if k!='revision'})
        when= publishing.choose_time(settings, datetime.now(timezone.utc)+timedelta(days=1))
        self.assertIsNotNone(when)
        response=self.client.post('/api/publishing/publications/p/youtube-approval',
                                  json={**self.body,'privacy':'public','publish_at':when.isoformat()})
        self.assertEqual(response.status_code,201,response.text)
        with persistence.connect() as db:
            snapshot=json.loads(db.execute('SELECT metadata_snapshot FROM youtube_upload_attempts WHERE id=?',
                                           (response.json()['id'],)).fetchone()['metadata_snapshot'])
        self.assertEqual(snapshot['privacy'],'private')
        self.assertTrue(snapshot['publish_at'])

    def _settings(self):
        return publishing.PublishingSettings.model_validate(
            {k:v for k,v in publishing.settings_for('dynamic').items() if k!='revision'})

    def _insert_attempt(self, publication_id, state, publication_state, publish_at):
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,
                artifact_path,configuration_revision,state,created_at,updated_at,metadata,metadata_revision)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (publication_id,'dynamic',publication_id,'youtube','UC1',self.hash,'final/video.mp4',1,
                 publication_state,'2026','2026',json.dumps({'title':'Tema','description':'Texto','hashtags':[]}),1))
            db.execute('''INSERT INTO youtube_upload_attempts(id,publication_id,account_id,artifact_hash,
                metadata_revision,metadata_snapshot,total_bytes,state,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',
                ('attempt-'+publication_id,publication_id,'UC1',self.hash,1,
                 json.dumps({'title':'Tema','description':'Texto','hashtags':[],'publish_at':publish_at.isoformat().replace('+00:00','Z')}),
                 1,state,'2026','2026'))

    def test_cancelled_publication_releases_its_slot(self):
        from datetime import datetime, timedelta, timezone
        slot=publishing.choose_time(self._settings(), datetime.now(timezone.utc)+timedelta(days=1))
        self.assertIsNotNone(slot)
        self._insert_attempt('old-cancelled','reserved','cancelled',slot)
        response=self.client.post('/api/publishing/publications/p/youtube-approval',
                                  json={**self.body,'publish_at':slot.isoformat()})
        self.assertEqual(response.status_code,201,response.text)

    def test_occupied_slot_reports_the_daily_limit_and_next_slot(self):
        from datetime import datetime, timedelta, timezone
        slot=publishing.choose_time(self._settings(), datetime.now(timezone.utc)+timedelta(days=1))
        self.assertIsNotNone(slot)
        self._insert_attempt('old-active','reserved','awaiting_authorization',slot)
        response=self.client.post('/api/publishing/publications/p/youtube-approval',
                                  json={**self.body,'publish_at':slot.isoformat()})
        self.assertEqual(response.status_code,409,response.text)
        detail=response.json()['detail']
        self.assertIn('por d\u00eda',detail)
        self.assertIn('pr\u00f3xima hora v\u00e1lida',detail)

    def test_invalid_title_returns_specific_spanish_error(self):
        with persistence.connect() as db:
            db.execute('UPDATE publications SET metadata=? WHERE id=?',
                       (json.dumps({'title':'x'*101,'description':'Texto','hashtags':[]}),'p'))
        response=self.client.post('/api/publishing/publications/p/youtube-approval',json=self.body)
        self.assertEqual(response.status_code,409)
        self.assertIn('t\u00edtulo de YouTube',response.json()['detail'])

    def test_unset_audience_returns_actionable_spanish_error(self):
        with persistence.connect() as db:
            row=db.execute('SELECT settings FROM publishing_settings WHERE channel_id=?',('dynamic',)).fetchone()
            settings=json.loads(row['settings']);settings['audience_classification']='unset'
            db.execute('UPDATE publishing_settings SET settings=? WHERE channel_id=?',(json.dumps(settings),'dynamic'))
        response=self.client.post('/api/publishing/publications/p/youtube-approval',json=self.body)
        self.assertEqual(response.status_code,409)
        self.assertIn('clasificaci',response.json()['detail'])
