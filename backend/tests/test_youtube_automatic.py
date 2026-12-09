import json
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from dateutil.tz import gettz

from backend import delivery_events,jobs,persistence,publishing,publishing_policy,publishing_scheduler,youtube_automatic,youtube_auth
from backend.publishing_adapters import UploadProgress
from backend.tests.test_youtube_upload_service import YouTubeUploadServiceTest


class AutomaticYouTubeTest(YouTubeUploadServiceTest):
    def configure(self):
        settings=publishing.PublishingSettings(enabled=True,window_start=0,window_end=24,minimum_interval_hours=0,
            maximum_daily_posts=100,agent_mode='off',audience_classification='made_for_kids',youtube_auto_synthetic=True)
        settings.platforms['youtube'].enabled=True;settings.platforms['youtube'].account_id='UC1';settings.platforms['youtube'].automatic=True
        with self.assertRaises(publishing.ConfigurationError):publishing.save_settings('dynamic',settings,1)
        return publishing.save_settings('dynamic',settings,1,automatic_consent=True)

    def new_delivery(self,topic='Tema original'):
        job=jobs.create('new_video','dynamic','new-project',parameters={'text':topic});jobs.update(job['id'],'running')
        self.assertTrue(delivery_events.complete(job,('final/video.mp4',self.hash)))
        self.assertTrue(publishing.process_delivery())
        with persistence.connect() as db:
            return db.execute("SELECT id FROM publications WHERE project_id='new-project'").fetchone()[0]

    def fake_inspection(self,ident):
        report={'artifact_hash':self.hash,'checks':[{'code':key,'status':'pass'} for key in ('decode','video_audio','upload_size','shorts_format')]}
        with persistence.connect() as db:db.execute('UPDATE publications SET media_report=? WHERE id=?',(json.dumps(report),ident))
        return report

    def test_new_completion_only_produces_grounded_authorized_schedule(self):
        self.configure();ident=self.new_delivery()
        with persistence.connect() as db:
            db.execute("UPDATE publications SET metadata=?,metadata_source='ollama',analysis_state='done' WHERE id=?",
                       (json.dumps({'title':'Hecho inventado','description':'Datos falsos','hashtags':['#viral']}),ident))
        with patch('backend.publishing_media.inspect',side_effect=self.fake_inspection):
            self.assertTrue(youtube_automatic.process_one());self.assertFalse(youtube_automatic.process_one())
        with persistence.connect() as db:
            pub=db.execute('SELECT * FROM publications WHERE id=?',(ident,)).fetchone()
            queue=db.execute('SELECT * FROM youtube_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
            self.assertEqual(json.loads(pub['metadata']),{'title':'Tema original','description':'','hashtags':[]})
            self.assertEqual(pub['metadata_source'],'automatic_fallback');self.assertEqual(queue['state'],'scheduled')
            self.assertEqual(db.execute("SELECT COUNT(*) FROM youtube_automatic_queue WHERE publication_id='p'").fetchone()[0],0)
            self.assertEqual(db.execute('SELECT account_id FROM youtube_auto_attempts WHERE attempt_id=?',(queue['attempt_id'],)).fetchone()[0],'UC1')
        due=datetime.fromisoformat(publishing_scheduler.get(queue['attempt_id'])['scheduled_at'])
        self.assertFalse(publishing_scheduler.process_one(due));self.adapter.start_upload.assert_not_called()
        publishing_policy.set_pause(False);self.assertTrue(publishing_scheduler.process_one(due))
        self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        self.assertTrue(publishing_scheduler.process_one(due+timedelta(seconds=1)))
        self.assertEqual(self.adapter.upload_chunk.call_count,1)

    def test_revoke_authorization_blocks_scheduled_upload(self):
        saved=self.configure();ident=self.new_delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.fake_inspection):self.assertTrue(youtube_automatic.process_one())
        with persistence.connect() as db:queue=db.execute('SELECT * FROM youtube_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
        due=datetime.fromisoformat(publishing_scheduler.get(queue['attempt_id'])['scheduled_at'])
        revision=saved.pop('revision');saved['platforms']['youtube']['automatic']=False
        publishing.save_settings('dynamic',publishing.PublishingSettings.model_validate(saved),revision)
        with persistence.connect() as db:
            self.assertEqual([r['action'] for r in db.execute('SELECT action FROM youtube_auto_authorization_history ORDER BY id')],['authorized','revoked'])
        publishing_policy.set_pause(False);self.assertTrue(publishing_scheduler.process_one(due))
        self.adapter.start_upload.assert_not_called()
        self.assertEqual(publishing_scheduler.get(queue['attempt_id'])['state'],'manual_action_required')

    def test_wrong_permissions_and_unverified_media_fail_closed(self):
        with persistence.connect() as db:db.execute('UPDATE youtube_accounts SET scopes=? WHERE channel_id=?',(json.dumps([youtube_auth.READ_SCOPE]),'UC1'))
        with self.assertRaises(publishing.ConfigurationError):self.configure()
        with persistence.connect() as db:db.execute('UPDATE youtube_accounts SET scopes=? WHERE channel_id=?',(json.dumps([youtube_auth.READ_SCOPE,youtube_auth.UPLOAD_SCOPE]),'UC1'))
        self.configure();ident=self.new_delivery()
        with patch('backend.publishing_media.inspect',side_effect=ValueError('invalid')):
            self.assertTrue(youtube_automatic.process_one())
        self.assertEqual(self.client.get('/api/publishing/publications/'+ident).json()['state'],'manual_action_required')
        self.adapter.start_upload.assert_not_called()

    def test_restart_recovers_existing_schedule_without_duplicate(self):
        self.configure();ident=self.new_delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.fake_inspection):
            self.assertTrue(youtube_automatic.process_one())
            with persistence.connect() as db:
                before=db.execute('SELECT attempt_id FROM youtube_automatic_queue WHERE publication_id=?',(ident,)).fetchone()[0]
                db.execute("UPDATE youtube_automatic_queue SET state='working' WHERE publication_id=?",(ident,))
            youtube_automatic.recover();self.assertTrue(youtube_automatic.process_one())
        with persistence.connect() as db:
            row=db.execute('SELECT * FROM youtube_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
            self.assertEqual((row['state'],row['attempt_id']),('scheduled',before))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM youtube_upload_attempts WHERE publication_id=?',(ident,)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='automatic_schedule'").fetchone()[0],1)
        self.adapter.start_upload.assert_not_called()

    def test_future_window_uses_native_platform_schedule(self):
        settings=publishing.PublishingSettings(enabled=True,window_start=0,window_end=24,minimum_interval_hours=0,maximum_daily_posts=100,
            days=[(datetime.now(timezone.utc).astimezone(gettz('America/Bogota')).weekday()+1)%7],
            agent_mode='off',audience_classification='made_for_kids',youtube_auto_synthetic=True)
        settings.platforms['youtube'].enabled=True;settings.platforms['youtube'].account_id='UC1';settings.platforms['youtube'].automatic=True
        publishing.save_settings('dynamic',settings,1,automatic_consent=True);ident=self.new_delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.fake_inspection):self.assertTrue(youtube_automatic.process_one())
        with persistence.connect() as db:
            row=db.execute('SELECT * FROM youtube_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
        self.assertEqual(row['state'],'scheduled');self.assertIsNotNone(row['publish_at'])
        self.assertGreater(datetime.fromisoformat(row['publish_at']),datetime.fromisoformat(row['upload_at'])+timedelta(minutes=5))
