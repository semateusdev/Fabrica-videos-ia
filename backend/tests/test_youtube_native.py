from datetime import datetime, timedelta, timezone

from backend import persistence, publishing, publishing_policy, publishing_scheduler
from backend.publishing_adapters import UploadProgress
from backend.tests.test_youtube_upload_service import YouTubeUploadServiceTest


class NativeScheduleTest(YouTubeUploadServiceTest):
    def test_native_approval_respects_confirmed_manual_publication(self):
        publishing_scheduler.initialize()
        target=publishing.choose_time(publishing.PublishingSettings(),datetime.now(timezone.utc)+timedelta(days=1))
        previous=target-timedelta(hours=1)
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,published_at)
                SELECT 'old',channel_id,'old-project',platform,account_id,artifact_hash,artifact_path,
                configuration_revision,'published',?,?,? FROM publications WHERE id='p' ''',
                (previous.isoformat(),previous.isoformat(),previous.isoformat()))
            db.execute('''INSERT INTO youtube_upload_attempts(id,publication_id,account_id,artifact_hash,metadata_revision,
                metadata_snapshot,total_bytes,state,created_at,updated_at)
                VALUES('old-attempt','old','UC1',?,1,'{}',5,'published',?,?)''',
                (self.hash,previous.isoformat(),previous.isoformat()))
        url='/api/publishing/publications/p/youtube-approval'
        response=self.client.post(url,json={**self.body,'publish_at':target.isoformat()})
        self.assertEqual(response.status_code,409)
        with persistence.connect() as db:db.execute("UPDATE youtube_upload_attempts SET account_id='OTHER' WHERE id='old-attempt'")
        self.assertEqual(self.client.post(url,json={**self.body,'publish_at':target.isoformat()}).status_code,201)

    def test_confirmed_native_schedule_uses_background_upload(self):
        target=publishing.choose_time(publishing.PublishingSettings(),datetime.now(timezone.utc)+timedelta(days=1))
        url='/api/publishing/publications/p/youtube-approval'
        self.assertEqual(self.client.post(url,json={**self.body,'publish_at':target.isoformat(),'privacy':'public'}).status_code,409)
        self.assertEqual(self.client.post(url,json={**self.body,'publish_at':(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()}).status_code,409)
        response=self.client.post(url,json={**self.body,'publish_at':target.isoformat()})
        self.assertEqual(response.status_code,201)
        attempt=response.json()['id'];self.assertIsNotNone(response.json()['native_publish_at'])
        endpoint='/api/publishing/youtube-attempts/'+attempt+'/schedule'
        start=datetime.now(timezone.utc)+timedelta(seconds=20)
        self.assertEqual(self.client.put(endpoint,json={'scheduled_at':start.isoformat(),'confirmed':True}).status_code,200)
        publishing_policy.set_pause(False)
        self.assertTrue(publishing_scheduler.process_one(start))
        self.assertEqual(self.adapter.start_upload.call_args.args[3]['publish_at'],target)
        self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        publishing_scheduler.process_one(start+timedelta(seconds=1))
        self.adapter.reconcile_publication.return_value={'state':'scheduled_remote','remote_id':'video123','publish_at':target.isoformat()}
        action='/api/publishing/youtube-attempts/'+attempt+'/check-publication'
        self.assertEqual(self.client.post(action).json()['state'],'scheduled_remote')
        result=self.client.get('/api/publishing/publications/p').json()
        self.assertEqual(datetime.fromisoformat(result['remote_scheduled_at']),target)
        self.assertIsNone(result['public_url'])
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind='scheduled_remote'").fetchone()[0],1)

    def test_wrong_remote_time_requires_review(self):
        target=publishing.choose_time(publishing.PublishingSettings(),datetime.now(timezone.utc)+timedelta(days=1))
        attempt=self.client.post('/api/publishing/publications/p/youtube-approval',json={**self.body,'publish_at':target.isoformat()}).json()['id']
        publishing_policy.set_pause(False);action='/api/publishing/youtube-attempts/'+attempt+'/'
        self.client.post(action+'start');self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        self.client.post(action+'send-next')
        self.adapter.reconcile_publication.return_value={'state':'scheduled_remote','remote_id':'video123','publish_at':(target+timedelta(hours=1)).isoformat()}
        self.assertEqual(self.client.post(action+'check-publication').json()['state'],'manual_action_required')
        result=self.client.get('/api/publishing/publications/p').json()
        self.assertEqual(result['state'],'manual_action_required');self.assertIsNone(result['remote_scheduled_at'])
