from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import requests

from backend import persistence, publishing, publishing_policy, youtube_auth, youtube_remote_schedule
from backend.tests.test_youtube_upload_service import YouTubeUploadServiceTest


class RemoteScheduleTest(YouTubeUploadServiceTest):
    def prepare_schedule(self):
        self.old = publishing.choose_time(publishing.PublishingSettings(), datetime.now(timezone.utc) + timedelta(days=1))
        response = self.client.post('/api/publishing/publications/p/youtube-approval',
                                    json={**self.body, 'publish_at': self.old.isoformat()})
        self.assertEqual(response.status_code, 201)
        self.attempt = response.json()['id']
        with persistence.connect() as db:
            db.execute("UPDATE youtube_accounts SET scopes=? WHERE channel_id='UC1'",
                       (json.dumps([youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE, youtube_auth.MANAGE_SCOPE]),))
            db.execute("UPDATE youtube_upload_attempts SET state='scheduled_remote',remote_id='video123' WHERE id=?", (self.attempt,))
            db.execute("UPDATE publications SET state='scheduled_remote',remote_id='video123',remote_scheduled_at=? WHERE id='p'", (self.old.isoformat(),))
        publishing_policy.set_pause(False)
        self.status = {'uploadStatus':'processed', 'privacyStatus':'private', 'publishAt':self.old.isoformat(),
                       'license':'youtube', 'embeddable':True, 'publicStatsViewable':True,
                       'selfDeclaredMadeForKids':True, 'containsSyntheticMedia':True}
        self.session = Mock()

    def response(self, status):
        result = Mock(status_code=200)
        result.json.return_value = {'items':[{'id':'video123','snippet':{'channelId':'UC1'},'status':status}]}
        return result

    def test_cancel_requires_confirmation_and_preserves_other_video_settings(self):
        self.prepare_schedule()
        self.session.get.side_effect = [self.response(self.status), self.response({k:v for k,v in self.status.items() if k != 'publishAt'})]
        self.session.put.return_value = Mock(status_code=200)
        with self.assertRaises(youtube_remote_schedule.RemoteScheduleError):
            youtube_remote_schedule.change(self.attempt, self.old, None, False, self.session)
        result = youtube_remote_schedule.change(self.attempt, self.old, None, True, self.session)
        self.assertEqual(result['state'], 'uploaded_private')
        body = self.session.put.call_args.kwargs['json']['status']
        self.assertNotIn('publishAt', body)
        self.assertEqual(body['selfDeclaredMadeForKids'], True)
        self.assertEqual(body['containsSyntheticMedia'], True)
        with persistence.connect() as db:
            self.assertIsNone(db.execute("SELECT remote_scheduled_at FROM publications WHERE id='p'").fetchone()[0])
            self.assertEqual(db.execute('SELECT state FROM youtube_remote_schedule_changes').fetchone()[0], 'confirmed')

    def test_uncertain_request_never_replays(self):
        self.prepare_schedule()
        self.session.get.return_value = self.response(self.status)
        self.session.put.side_effect = requests.Timeout()
        for _ in range(2):
            with self.assertRaises(youtube_remote_schedule.RemoteScheduleError):
                youtube_remote_schedule.change(self.attempt, self.old, None, True, self.session)
        self.assertEqual(self.session.put.call_count, 1)
        with persistence.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM youtube_remote_schedule_changes').fetchone()[0], 'outcome_unknown')

    def test_incomplete_remote_status_never_writes(self):
        self.prepare_schedule()
        del self.status['containsSyntheticMedia']
        self.session.get.return_value = self.response(self.status)
        with self.assertRaises(youtube_remote_schedule.RemoteScheduleError):
            youtube_remote_schedule.change(self.attempt, self.old, None, True, self.session)
        self.session.put.assert_not_called()

    def test_reschedule_rechecks_time_and_platform(self):
        self.prepare_schedule()
        target = publishing.choose_time(publishing.PublishingSettings(), self.old + timedelta(days=1))
        self.session.get.side_effect = [self.response(self.status), self.response({**self.status, 'publishAt':target.isoformat()})]
        self.session.put.return_value = Mock(status_code=200)
        result = youtube_remote_schedule.change(self.attempt, self.old, target, True, self.session)
        self.assertEqual(result['state'], 'scheduled_remote')
        with persistence.connect() as db:
            self.assertEqual(datetime.fromisoformat(db.execute("SELECT remote_scheduled_at FROM publications WHERE id='p'").fetchone()[0]), target)
