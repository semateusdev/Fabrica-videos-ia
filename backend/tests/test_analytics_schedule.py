import json
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

from backend import analytics_schedule,persistence,publishing,youtube_automatic,youtube_upload_state
from backend.tests.test_youtube_upload_service import YouTubeUploadServiceTest


class AnalyticsScheduleTest(YouTubeUploadServiceTest):
    def setUp(self):
        super().setUp();youtube_upload_state.initialize()

    def settings(self):
        return publishing.PublishingSettings(window_start=0,window_end=24,minimum_interval_hours=0,
            maximum_daily_posts=100,horizon_days=14)

    def history(self):
        now=datetime.now(timezone.utc)
        rows=[('h1',(now-timedelta(days=7)).replace(hour=9,minute=0,second=0,microsecond=0)),
              ('h2',(now-timedelta(days=14)).replace(hour=13,minute=0,second=0,microsecond=0)),
              ('h3',(now-timedelta(days=21)).replace(hour=17,minute=0,second=0,microsecond=0))]
        with persistence.connect() as db:
            for ident,published_at in rows:
                db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                    configuration_revision,state,created_at,updated_at,metadata,metadata_revision,published_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(ident,'dynamic',ident,'youtube','UC1',self.hash,'final/video.mp4',1,
                    'published','2026','2026',json.dumps({'title':ident}),1,published_at.isoformat()))
                for metric,value in (('viewCount',100),('likeCount',3),('commentCount',1)):
                    db.execute('INSERT INTO publication_metric_observations VALUES(?,?,?,?,?,?,?,?)',
                        (ident,'youtube','UC1','remote-'+ident,metric,'youtube.'+metric,value,(published_at+timedelta(days=1)).isoformat()))

    def test_requires_three_observations_and_uses_views_before_tiebreaks(self):
        current=datetime.now(timezone.utc)+timedelta(minutes=1)
        self.assertIsNone(analytics_schedule.recommend(self.settings(),'UC1',current,[]))
        self.history()
        with persistence.connect() as db:
            db.execute("UPDATE publications SET published_at=? WHERE id='h2'",((datetime.now(timezone.utc)-timedelta(days=14)).replace(hour=9,minute=0,second=0,microsecond=0).isoformat(),))
            db.execute("UPDATE publication_metric_observations SET value=120 WHERE publication_id='h2' AND metric='likeCount'")
        plan=analytics_schedule.recommend(self.settings(),'UC1',current,[])
        self.assertEqual(plan['basis'],'analytics_informed');self.assertEqual(plan['sample_size'],3)
        self.assertGreater(plan['slot'],current);self.assertIn('likes and comments only broke view ties',analytics_schedule.rationale(plan))

    def test_automatic_queue_exposes_analytics_basis_sample_and_period(self):
        self.history()
        settings=publishing.PublishingSettings(enabled=True,window_start=0,window_end=24,minimum_interval_hours=0,
            maximum_daily_posts=100,agent_mode='off',audience_classification='made_for_kids',youtube_auto_synthetic=True)
        settings.platforms['youtube'].enabled=True;settings.platforms['youtube'].account_id='UC1';settings.platforms['youtube'].automatic=True
        publishing.save_settings('dynamic',settings,1,automatic_consent=True)
        from backend import delivery_events,jobs
        job=jobs.create('new_video','dynamic','new-project',parameters={'text':'Tema original'});jobs.update(job['id'],'running')
        self.assertTrue(delivery_events.complete(job,('final/video.mp4',self.hash)));self.assertTrue(publishing.process_delivery())
        with persistence.connect() as db:ident=db.execute("SELECT id FROM publications WHERE project_id='new-project'").fetchone()[0]
        report={'artifact_hash':self.hash,'checks':[{'code':key,'status':'pass'} for key in ('decode','video_audio','upload_size','shorts_format')]}
        with patch('backend.publishing_media.inspect',return_value=report):self.assertTrue(youtube_automatic.process_one())
        with persistence.connect() as db:
            queue=db.execute('SELECT * FROM youtube_automatic_queue WHERE publication_id=?',(ident,)).fetchone()
            rationale=db.execute('SELECT rationale FROM publications WHERE id=?',(ident,)).fetchone()[0]
        self.assertEqual((queue['recommendation_basis'],queue['analytics_sample']),('analytics_informed',3))
        self.assertTrue(queue['analytics_from']);self.assertTrue(queue['analytics_to'])
        self.assertIn('Analytics-informed',rationale)
