from datetime import datetime, timedelta, timezone

from backend import persistence, publishing_policy, youtube_status_monitor as monitor
from backend.publishing_adapters import PublishingError, UploadProgress
from backend.tests.test_youtube_upload_service import YouTubeUploadServiceTest


class StatusMonitorTest(YouTubeUploadServiceTest):
    def uploaded(self):
        attempt=self.client.post('/api/publishing/publications/p/youtube-approval',json=self.body).json()['id']
        publishing_policy.set_pause(False)
        url='/api/publishing/youtube-attempts/'+attempt+'/'
        self.assertEqual(self.client.post(url+'start').status_code,200)
        self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        self.assertEqual(self.client.post(url+'send-next').json()['state'],'processing')
        current=datetime.now(timezone.utc)
        self.assertFalse(monitor.process_one(current))
        return attempt,current

    def test_processing_then_confirmed_publication_notifies_once(self):
        attempt,current=self.uploaded()
        publishing_policy.set_pause(True)  # Status reads do not publish or bypass the pause.
        self.adapter.reconcile_publication.side_effect=[{'state':'processing','remote_id':'video123'},
            {'state':'published','remote_id':'video123','published_at':'2026-12-08T02:00:00Z'}]
        self.assertTrue(monitor.process_one(current+timedelta(minutes=1,seconds=1)))
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'processing')
        self.assertFalse(monitor.process_one(current+timedelta(minutes=3)))
        self.assertTrue(monitor.process_one(current+timedelta(minutes=7)))
        publication=self.client.get('/api/publishing/publications/p').json()
        self.assertEqual(publication['state'],'published')
        self.assertEqual(publication['public_url'],'https://www.youtube.com/watch?v=video123')
        self.assertEqual(publication['published_at'],'2026-12-08T02:00:00+00:00')
        self.assertFalse(monitor.process_one(current+timedelta(minutes=20)))
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='published'").fetchone()[0],1)
            self.assertEqual(db.execute('SELECT checks FROM youtube_status_monitor WHERE attempt_id=?',(attempt,)).fetchone()[0],2)

    def test_failures_are_bounded_and_recovered_reads_count(self):
        attempt,current=self.uploaded()
        self.adapter.reconcile_publication.side_effect=PublishingError('secret')
        for minute in (2,8,19): self.assertTrue(monitor.process_one(current+timedelta(minutes=minute)))
        self.assertFalse(monitor.process_one(current+timedelta(days=1)))
        self.assertEqual(self.client.get('/api/publishing/publications/p/youtube-attempt').json()['monitor']['state'],'manual_action_required')
        with persistence.connect() as db:
            row=db.execute('SELECT * FROM youtube_status_monitor WHERE attempt_id=?',(attempt,)).fetchone()
            self.assertEqual((row['state'],row['checks'],row['failures']),('manual_action_required',3,3))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='manual_action_required'").fetchone()[0],1)
            db.execute("UPDATE youtube_status_monitor SET state='checking',checks=4 WHERE attempt_id=?",(attempt,))
        monitor.recover()
        with persistence.connect() as db:
            row=db.execute('SELECT * FROM youtube_status_monitor WHERE attempt_id=?',(attempt,)).fetchone()
            self.assertEqual((row['state'],row['checks']),('pending',4))

    def test_private_video_is_not_called_published(self):
        attempt,current=self.uploaded()
        self.adapter.reconcile_publication.return_value={'state':'uploaded_private','remote_id':'video123'}
        monitor.process_one(current+timedelta(minutes=2))
        result=self.client.get('/api/publishing/publications/p').json()
        self.assertEqual(result['state'],'uploaded_private');self.assertIsNone(result['public_url'])
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='published'").fetchone()[0],0)
