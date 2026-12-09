import json
from datetime import datetime, timedelta, timezone

from backend import persistence, publishing, publishing_policy, publishing_scheduler, youtube_automatic
from backend.publishing_adapters import OutcomeUnknown, UploadProgress
from backend.tests.test_youtube_upload_service import YouTubeUploadServiceTest


class LocalSchedulerTest(YouTubeUploadServiceTest):
    def test_confirmed_manual_publication_reserves_interval_and_is_not_double_counted(self):
        attempt=self.client.post('/api/publishing/publications/p/youtube-approval',json=self.body).json()['id']
        published=datetime.now(timezone.utc)-timedelta(hours=1)
        with persistence.connect() as db:
            db.execute("UPDATE youtube_upload_attempts SET state='published' WHERE id=?",(attempt,))
            db.execute("UPDATE publications SET state='published',published_at=?,updated_at=? WHERE id='p'",
                (published.isoformat(),published.isoformat()))
            occupied=publishing_scheduler.occupied_times(db,'UC1')
        self.assertEqual(occupied,[published])
        settings=publishing.PublishingSettings(window_start=0,window_end=24,minimum_interval_hours=24,maximum_daily_posts=100)
        native,upload,plan=youtube_automatic._choose(settings,'UC1')
        self.assertIsNotNone(native);self.assertGreaterEqual(native,published+timedelta(hours=24));self.assertEqual(plan['basis'],'cold_start_heuristic')
        with persistence.connect() as db:
            db.execute("UPDATE publications SET published_at=NULL WHERE id='p'")
            self.assertEqual(publishing_scheduler.occupied_times(db,'UC1'),[published])

    def _setup_schedule(self):
        attempt=self.client.post('/api/publishing/publications/p/youtube-approval',json=self.body).json()['id']
        due=publishing.choose_time(publishing.PublishingSettings(),datetime.now(timezone.utc)+timedelta(hours=1))
        endpoint='/api/publishing/youtube-attempts/'+attempt+'/schedule'
        self.assertEqual(self.client.put(endpoint,json={'scheduled_at':due.isoformat(),'confirmed':False}).status_code,409)
        result=self.client.put(endpoint,json={'scheduled_at':due.isoformat(),'confirmed':True})
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.client.get('/api/publishing/publications').json()[0]['local_scheduled_at'],due.isoformat())
        return attempt,due,endpoint

    def test_restart_pause_and_exactly_once_chunk(self):
        attempt,due,endpoint=self._setup_schedule()
        self.assertEqual(self.client.post('/api/publishing/youtube-attempts/'+attempt+'/start').status_code,409)
        self.assertFalse(publishing_scheduler.process_one(due))
        self.adapter.start_upload.assert_not_called()
        publishing_policy.set_pause(False)
        self.assertTrue(publishing_scheduler.process_one(due))
        self.assertEqual(publishing_scheduler.get(attempt)['state'],'running')
        self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        # A new scheduler instance reads the persistent state, not an in-memory timer.
        self.assertTrue(publishing_scheduler.process_one(due+timedelta(seconds=1)))
        self.assertEqual(publishing_scheduler.get(attempt)['state'],'uploaded')
        self.assertEqual(self.adapter.upload_chunk.call_count,1)
        self.assertFalse(publishing_scheduler.process_one(due+timedelta(seconds=2)))
        self.assertEqual(self.client.get(endpoint).json()['schedule']['state'],'uploaded')

    def test_missed_and_uncertain_do_not_replay(self):
        attempt,due,endpoint=self._setup_schedule()
        publishing_policy.set_pause(False)
        self.assertTrue(publishing_scheduler.process_one(due+timedelta(minutes=2)))
        self.assertEqual(publishing_scheduler.get(attempt)['reason'],'missed_schedule')
        self.adapter.start_upload.assert_not_called()
        self.assertEqual(self.client.put(endpoint,json={'scheduled_at':(due+timedelta(days=1)).isoformat(),'confirmed':True}).status_code,200)
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind='missed_schedule'").fetchone()[0],1)

    def test_recalculate_and_grace(self):
        attempt,due,endpoint=self._setup_schedule()
        with persistence.connect() as db:
            settings=json.loads(db.execute("SELECT settings FROM publishing_settings WHERE channel_id='dynamic'").fetchone()[0])
            settings['missed_policy']='recalculate'
            db.execute("UPDATE publishing_settings SET settings=? WHERE channel_id='dynamic'",(json.dumps(settings),))
        publishing_policy.set_pause(False)
        publishing_scheduler.process_one(due+timedelta(minutes=2))
        self.assertEqual(publishing_scheduler.get(attempt)['state'],'scheduled')
        self.assertGreater(datetime.fromisoformat(publishing_scheduler.get(attempt)['scheduled_at']),due)
        self.adapter.start_upload.assert_not_called()
        with persistence.connect() as db:
            settings['missed_policy']='grace';settings['grace_minutes']=15
            db.execute("UPDATE publishing_settings SET settings=? WHERE channel_id='dynamic'",(json.dumps(settings),))
            db.execute("UPDATE publishing_schedules SET scheduled_at=? WHERE attempt_id=?",(due.isoformat(),attempt))
        publishing_scheduler.process_one(due+timedelta(minutes=2))
        self.assertEqual(publishing_scheduler.get(attempt)['state'],'running')

    def test_uncertain_chunk_does_not_replay(self):
        attempt,due,endpoint=self._setup_schedule()
        publishing_policy.set_pause(False)
        publishing_scheduler.process_one(due)
        self.adapter.upload_chunk.side_effect=OutcomeUnknown('timeout')
        publishing_scheduler.process_one(due+timedelta(seconds=1))
        self.assertEqual(publishing_scheduler.get(attempt)['state'],'manual_action_required')
        self.assertFalse(publishing_scheduler.process_one(due+timedelta(seconds=2)))
        self.assertEqual(self.adapter.upload_chunk.call_count,1)
        self.assertEqual(self.client.get('/api/publishing/publications/p/youtube-attempt').json()['attempt']['state'],'outcome_unknown')

    def test_cancel_and_reschedule(self):
        attempt,due,endpoint=self._setup_schedule()
        changed=due+timedelta(days=1)
        self.assertEqual(self.client.put(endpoint,json={'scheduled_at':changed.isoformat(),'confirmed':True}).status_code,200)
        self.assertEqual(self.client.post(endpoint+'/cancel').json()['state'],'cancelled')
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'awaiting_user_approval')
        self.assertIsNone(self.client.get('/api/publishing/publications/p').json()['local_scheduled_at'])
