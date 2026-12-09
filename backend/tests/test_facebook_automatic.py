import json
from datetime import datetime,timedelta
from unittest.mock import patch

from backend import delivery_events,facebook_auth,facebook_automatic,jobs,persistence,publishing,publishing_policy
from backend.tests.test_facebook_reels import FacebookReelsTest


class FacebookAutomaticTest(FacebookReelsTest):
    def configure(self):
        settings=publishing.PublishingSettings(enabled=True,window_start=0,window_end=24,minimum_interval_hours=0,
            maximum_daily_posts=100,agent_mode='off',audience_classification='not_made_for_kids',facebook_auto_synthetic=True)
        settings.platforms['facebook'].enabled=True;settings.platforms['facebook'].account_id='111';settings.platforms['facebook'].automatic=True
        with self.assertRaises(publishing.ConfigurationError):publishing.save_settings('dynamic',settings,1)
        return publishing.save_settings('dynamic',settings,1,facebook_automatic_consent=True)

    def delivery(self):
        job=jobs.create('new_video','dynamic','new-project',parameters={'text':'Tema original'});jobs.update(job['id'],'running')
        self.assertTrue(delivery_events.complete(job,('final/video.mp4',self.digest)))
        self.assertTrue(publishing.process_delivery())
        with persistence.connect() as db:return db.execute("SELECT id FROM publications WHERE project_id='new-project'").fetchone()[0]

    def inspect(self,ident):
        checks=('decode','video_audio','reel_dimensions','reel_aspect','reel_duration','reel_frame_rate','reel_codec')
        report={'artifact_hash':self.digest,'checks':[{'code':key,'status':'pass'} for key in checks]}
        with persistence.connect() as db:db.execute('UPDATE publications SET media_report=? WHERE id=?',(json.dumps(report),ident))

    def test_authorized_event_pause_and_no_historical_replay(self):
        self.configure();ident=self.delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.inspect):self.assertTrue(facebook_automatic.process_one())
        with persistence.connect() as db:
            queue=db.execute('SELECT * FROM facebook_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
            self.assertEqual(queue['state'],'waiting');self.assertEqual(queue['account_id'],'111')
            self.assertEqual(db.execute("SELECT COUNT(*) FROM facebook_automatic_queue WHERE publication_id='p'").fetchone()[0],0)
        due=datetime.fromisoformat(queue['next_at']);self.assertFalse(facebook_automatic.process_one(due));self.adapter.start.assert_not_called()
        publishing_policy.set_pause(False);self.assertTrue(facebook_automatic.process_one(due));self.adapter.start.assert_called_once()
        self.assertTrue(facebook_automatic.process_one(due+timedelta(seconds=1)));self.adapter.upload.assert_called_once()
        self.assertTrue(facebook_automatic.process_one(due+timedelta(seconds=2)));self.adapter.finish.assert_called_once()

    def test_revocation_prevents_upload(self):
        saved=self.configure();ident=self.delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.inspect):self.assertTrue(facebook_automatic.process_one())
        with persistence.connect() as db:queue=db.execute('SELECT * FROM facebook_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
        revision=saved.pop('revision');saved['platforms']['facebook']['automatic']=False
        publishing.save_settings('dynamic',publishing.PublishingSettings.model_validate(saved),revision)
        publishing_policy.set_pause(False);facebook_automatic.process_one(datetime.fromisoformat(queue['next_at']))
        self.adapter.start.assert_not_called()

    def test_cancellation_between_selection_and_execution_prevents_upload(self):
        self.configure();ident=self.delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.inspect):self.assertTrue(facebook_automatic.process_one())
        with persistence.connect() as db:queue=db.execute('SELECT * FROM facebook_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
        publishing_policy.set_pause(False)
        original=publishing_policy.pause_status
        def cancel_before_check(channel):
            facebook_automatic.cancel(ident)
            return original(channel)
        with patch.object(publishing_policy,'pause_status',side_effect=cancel_before_check):
            self.assertFalse(facebook_automatic.process_one(datetime.fromisoformat(queue['next_at'])))
        self.adapter.start.assert_not_called()
        with persistence.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM facebook_automatic_queue WHERE publication_id=?',(ident,)).fetchone()[0],'cancelled')

    def test_direct_page_token_supports_authorized_automatic_processing(self):
        now=int(datetime.now().timestamp())
        def graph(path,params=None,token=None):
            if path=='/me':return {'id':'111','name':'Página directa'}
            if path=='/debug_token':return {'data':{'is_valid':True,'app_id':'123456789','type':'PAGE','profile_id':'111',
                'scopes':list(facebook_auth.SCOPES),'expires_at':now+3600,'data_access_expires_at':now+86400}}
            raise AssertionError(path)
        with patch('backend.facebook_auth._get',side_effect=graph):
            facebook_auth.connect_page_token('page-token-direct-123456','123456789','secret-123456789')
        with persistence.connect() as db:
            self.assertEqual(tuple(db.execute("SELECT connection_method,publishing_ready FROM facebook_pages WHERE page_id='111'").fetchone()),('page_token',1))
        self.configure();ident=self.delivery()
        with patch('backend.publishing_media.inspect',side_effect=self.inspect):self.assertTrue(facebook_automatic.process_one())
        with persistence.connect() as db:queue=db.execute('SELECT next_at FROM facebook_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
        publishing_policy.set_pause(False)
        self.assertTrue(facebook_automatic.process_one(datetime.fromisoformat(queue['next_at'])))
        self.adapter.start.assert_called_once()

