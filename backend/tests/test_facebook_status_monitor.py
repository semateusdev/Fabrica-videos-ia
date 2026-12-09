from datetime import datetime,timedelta,timezone
from backend import facebook_status_monitor as monitor,persistence,publishing_policy
from backend.publishing_adapters import OutcomeUnknown,PublishingError
from backend.tests.test_facebook_reels import FacebookReelsTest


class FacebookStatusMonitorTest(FacebookReelsTest):
    def _processing(self):
        attempt=self.approve();url='/api/publishing/facebook-attempts/'+attempt+'/'
        publishing_policy.set_pause(False)
        self.client.post(url+'start');self.client.post(url+'upload');self.client.post(url+'finish')
        current=datetime.now(timezone.utc);self.assertFalse(monitor.process_one(current))
        return attempt,url,current

    def test_automatic_confirmation_uses_read_only_status_even_paused(self):
        attempt,url,current=self._processing();publishing_policy.set_pause(True)
        self.adapter.status.return_value={'state':'published','publish_time':1796760000}
        self.assertTrue(monitor.process_one(current+timedelta(minutes=2)))
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'published')
        self.assertFalse(monitor.process_one(current+timedelta(minutes=20)))
        self.assertEqual(self.adapter.finish.call_count,1)
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='published'").fetchone()[0],1)
            self.assertEqual(db.execute('SELECT checks FROM facebook_status_monitor WHERE attempt_id=?',(attempt,)).fetchone()[0],1)

    def test_failures_are_bounded_and_exposed(self):
        attempt,url,current=self._processing();self.adapter.status.side_effect=PublishingError('secret')
        for minute in (2,8,19):self.assertTrue(monitor.process_one(current+timedelta(minutes=minute)))
        self.assertFalse(monitor.process_one(current+timedelta(days=1)))
        result=self.client.get('/api/publishing/publications/p/facebook-attempt').json()['monitor']
        self.assertEqual((result['state'],result['checks'],result['failures']),('manual_action_required',3,3))
        self.assertNotIn('secret',str(result))

    def test_uncertain_upload_reconciles_without_sending_and_rearms_after_finish(self):
        attempt=self.approve();url='/api/publishing/facebook-attempts/'+attempt+'/'
        publishing_policy.set_pause(False);self.client.post(url+'start');self.adapter.upload.side_effect=OutcomeUnknown('timeout')
        self.assertEqual(self.client.post(url+'upload').status_code,409)
        current=datetime.now(timezone.utc);self.assertFalse(monitor.process_one(current))
        self.adapter.status.return_value={'state':'processing','offset':2,'upload_state':'in_progress'}
        self.assertTrue(monitor.process_one(current+timedelta(minutes=2)))
        self.assertEqual(self.client.get('/api/publishing/publications/p/facebook-attempt').json()['attempt']['state'],'session_ready')
        self.assertEqual(self.adapter.upload.call_count,1)
        self.adapter.upload.side_effect=None;self.client.post(url+'upload');self.client.post(url+'finish')
        self.assertFalse(monitor.process_one(current+timedelta(minutes=3)))
        self.adapter.status.return_value={'state':'published'}
        self.assertTrue(monitor.process_one(current+timedelta(minutes=5)))
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'published')

    def test_interrupted_read_recovers_without_resetting_count(self):
        attempt,url,current=self._processing()
        with persistence.connect() as db:
            db.execute("UPDATE facebook_status_monitor SET state='checking',checks=2 WHERE attempt_id=?",(attempt,))
        monitor.recover();result=monitor.get(attempt)
        self.assertEqual((result['state'],result['checks'],result['reason']),('pending',2,'interrupted_status_read'))

    def test_scheduled_reel_waits_until_approved_time(self):
        target=(datetime.now(timezone.utc)+timedelta(days=2)).replace(microsecond=0)
        self.body.update(video_state='SCHEDULED',scheduled_publish_time=target.isoformat())
        attempt,url,current=self._processing()
        self.adapter.status.return_value={'state':'scheduled_remote','publish_time':int(target.timestamp())}
        self.assertTrue(monitor.process_one(current+timedelta(minutes=2)))
        self.assertEqual(self.client.get('/api/publishing/publications/p').json()['state'],'scheduled_remote')
        self.assertGreaterEqual(datetime.fromisoformat(monitor.get(attempt)['next_check_at']),target)
        self.assertFalse(monitor.process_one(current+timedelta(hours=1)))
