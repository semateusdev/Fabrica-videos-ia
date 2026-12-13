import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import channel_registry, facebook_auth, persistence, publication_center, publishing
from backend.main import app


def make_channel():
    channel_registry.create(channel_registry.ChannelCreate(
        id='sample', name='Canal de prueba', strategy='direct_t2v'))


class SchedulingFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_database = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        persistence.initialize()
        self.projects = Path(self.temp.name) / 'projects'
        final = self.projects / 'sample' / 'video' / 'final'
        final.mkdir(parents=True)
        (self.projects / 'sample' / 'video' / 'proyecto.json').write_text(
            json.dumps({'name': 'Video', 'status': 'completed'}), encoding='utf-8')
        self.artifact = final / 'video_narrado.mp4'
        self.artifact.write_bytes(b'video-bytes-for-publication-tests')
        self.project_patch = patch('backend.publication_center.PROJECTS', self.projects)
        self.path_patch = patch('backend.adapters.projects.PROJECTS', self.projects)
        self.project_patch.start()
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.project_patch.stop()
        persistence.DATABASE = self.original_database
        self.temp.cleanup()

    def enable(self, **platforms):
        values = {name: publishing.PlatformSettings() for name in ('youtube', 'facebook', 'tiktok')}
        values.update(platforms)
        publishing.save_settings('sample', publishing.PublishingSettings(enabled=True, platforms=values), 0)

    def connect_youtube(self):
        from backend import youtube_auth
        youtube_auth.initialize()
        with persistence.connect() as db:
            db.execute('INSERT OR REPLACE INTO youtube_app VALUES(1,1,?,?,?)',
                       (b'id', b'secret', '2026-01-01'))
            db.execute('INSERT OR REPLACE INTO youtube_accounts VALUES(?,?,?,?,?,?,?)',
                       ('UC1', 'Canal', 1, b'encrypted',
                        json.dumps([youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE]),
                        'connected', '2026-01-01'))

    def connect_facebook(self):
        facebook_auth.initialize()
        with persistence.connect() as db:
            db.execute('''INSERT OR REPLACE INTO facebook_pages
                (page_id,page_name,app_revision,token_cipher,scopes,tasks,state,verified_at,
                 user_token_cipher,connection_method,publishing_ready)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                ('PAGE1', 'Pagina', 1, b'token', json.dumps(['pages_manage_posts']), '[]',
                 'connected', '2026-01-01', None, 'page_token', 1))

    def prepared(self, platform):
        item = publication_center.prepare('sample', 'video', [platform])[0]
        row = publication_center._execution_row(item['id'])
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done',metadata=?,metadata_revision=2 WHERE id=?",
                       (json.dumps({'title': 'Titulo de prueba', 'description': 'Descripcion de prueba',
                                    'hashtags': ['#Colombia', '#Historia']}, ensure_ascii=False), item['id']))
        return row, item['id']

    def facebook_report(self, artifact_hash):
        return {'artifact_hash': artifact_hash, 'observed': {'duration_seconds': 45},
                'checks': [{'code': code, 'status': 'pass'} for code in
                           ('decode', 'video_audio', 'reel_dimensions', 'reel_aspect',
                            'reel_duration', 'reel_frame_rate', 'reel_codec')],
                'assessment': 'pass'}

    def youtube_report(self, artifact_hash):
        return {'artifact_hash': artifact_hash, 'observed': {'duration_seconds': 45},
                'checks': [{'code': code, 'status': 'pass'} for code in
                           ('decode', 'video_audio', 'upload_size', 'shorts_format')],
                'assessment': 'pass'}

    def test_facebook_schedule_reserves_exact_time_and_reprograms_without_duplicates(self):
        make_channel()
        self.connect_facebook()
        self.enable(facebook=publishing.PlatformSettings(
            enabled=True, account_id='PAGE1', mode='APPROVAL_REQUIRED'))
        row, publication_id = self.prepared('facebook')
        report = self.facebook_report(row['artifact_hash'])
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=? WHERE id=?',
                       (json.dumps(report), publication_id))
        publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                     schedule_intent='custom', source='test')
        first = datetime.now(timezone.utc) + timedelta(days=1)
        first = first.replace(hour=15, minute=0, second=0, microsecond=0)
        actions = []
        with patch('backend.facebook_auth.validate'), \
             patch('backend.facebook_reels.action', side_effect=lambda attempt_id, action: actions.append(action)):
            result = publication_center.schedule(publication_id, first, confirmed=True)
        self.assertEqual(result['execution'], 'started')
        self.assertEqual(actions, ['start', 'upload', 'finish'])
        with persistence.connect() as db:
            attempts = db.execute('SELECT * FROM facebook_reel_attempts WHERE publication_id=?',
                                  (publication_id,)).fetchall()
            snap = json.loads(attempts[0]['metadata_snapshot'])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(snap['video_state'], 'SCHEDULED')
        self.assertEqual(snap['scheduled_publish_time'], int(first.timestamp()))
        second = first + timedelta(days=1)
        with patch('backend.facebook_auth.validate'), \
             patch('backend.facebook_reels.action'):
            publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                         schedule_intent='custom', source='test')
            publication_center.schedule(publication_id, second, confirmed=True)
        with persistence.connect() as db:
            attempts = db.execute('SELECT * FROM facebook_reel_attempts WHERE publication_id=?',
                                  (publication_id,)).fetchall()
            snap = json.loads(attempts[0]['metadata_snapshot'])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(snap['scheduled_publish_time'], int(second.timestamp()))

    def test_facebook_inert_reservation_does_not_block_another_publication(self):
        make_channel()
        self.connect_facebook()
        self.enable(facebook=publishing.PlatformSettings(
            enabled=True, account_id='PAGE1', mode='APPROVAL_REQUIRED'))
        row, publication_id = self.prepared('facebook')
        target = (datetime.now(timezone.utc) + timedelta(days=2)).replace(
            hour=15, minute=0, second=0, microsecond=0)
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=? WHERE id=?',
                       (json.dumps(self.facebook_report(row['artifact_hash'])), publication_id))
            db.execute('''INSERT INTO publications
                (id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                 configuration_revision,state,created_at,updated_at,metadata,metadata_revision)
                VALUES('other','sample','other','facebook','PAGE1',?,'final/video_narrado.mp4',
                       1,'scheduled_local','2026','2026',?,1)''',
                (row['artifact_hash'], json.dumps({'title': 'Otra', 'description': '', 'hashtags': []})))
            db.execute('''INSERT INTO facebook_reel_attempts
                (id,publication_id,account_id,artifact_hash,metadata_revision,configuration_revision,
                 metadata_snapshot,total_bytes,state,created_at,updated_at)
                VALUES('inert','other','PAGE1',?,2,1,?,1,'reserved','2026','2026')''',
                (row['artifact_hash'], json.dumps({'video_state': 'SCHEDULED',
                                                   'scheduled_publish_time': int(target.timestamp())})))
        publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                     schedule_intent='custom', source='test')
        with patch('backend.facebook_auth.validate'), \
             patch('backend.facebook_reels.action'):
            result = publication_center.schedule(publication_id, target, confirmed=True)
        self.assertEqual(result['execution'], 'started')

    def test_youtube_schedule_reserves_native_time_and_reprograms_without_duplicates(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(
            enabled=True, account_id='UC1', mode='APPROVAL_REQUIRED'))
        settings = publishing.settings_for('sample')
        model = publishing.PublishingSettings.model_validate(
            {k: v for k, v in settings.items() if k != 'revision'})
        model.audience_classification = 'not_made_for_kids'
        publishing.save_settings('sample', model, settings['revision'])
        row, publication_id = self.prepared('youtube')
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=?,configuration_revision=? WHERE id=?',
                       (json.dumps(self.youtube_report(row['artifact_hash'])),
                        publishing.settings_for('sample')['revision'], publication_id))
        with persistence.connect() as db:
            row = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                     schedule_intent='custom', source='test')
        first = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
            hour=15, minute=0, second=0, microsecond=0)
        with patch('backend.youtube_upload_service.start', return_value={'state': 'processing'}):
            result = publication_center.schedule(publication_id, first, confirmed=True)
        self.assertEqual(result['execution'], 'started')
        with persistence.connect() as db:
            attempts = db.execute('SELECT * FROM youtube_upload_attempts WHERE publication_id=?',
                                  (publication_id,)).fetchall()
            snap = json.loads(attempts[0]['metadata_snapshot'])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(snap['privacy'], 'private')
        self.assertEqual(datetime.fromisoformat(snap['publish_at'].replace('Z', '+00:00')),
                         first)
        second = first + timedelta(days=1)
        publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                     schedule_intent='custom', source='test')
        with patch('backend.youtube_upload_service.start', return_value={'state': 'processing'}):
            publication_center.schedule(publication_id, second, confirmed=True)
        with persistence.connect() as db:
            attempts = db.execute('SELECT * FROM youtube_upload_attempts WHERE publication_id=?',
                                  (publication_id,)).fetchall()
            snap = json.loads(attempts[0]['metadata_snapshot'])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(datetime.fromisoformat(snap['publish_at'].replace('Z', '+00:00')),
                         second)

    def test_duplicate_schedule_calls_leave_one_attempt(self):
        make_channel()
        self.connect_facebook()
        self.enable(facebook=publishing.PlatformSettings(
            enabled=True, account_id='PAGE1', mode='APPROVAL_REQUIRED'))
        row, publication_id = self.prepared('facebook')
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=? WHERE id=?',
                       (json.dumps(self.facebook_report(row['artifact_hash'])), publication_id))
        publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                     schedule_intent='custom', source='test')
        when = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
            hour=15, minute=0, second=0, microsecond=0)

        def run():
            try:
                publication_center.schedule(publication_id, when, confirmed=True)
            except publication_center.PublicationError:
                pass

        with patch('backend.facebook_auth.validate'), \
             patch('backend.facebook_reels.action'):
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda _: run(), range(2)))
        with persistence.connect() as db:
            count = db.execute('SELECT COUNT(*) FROM facebook_reel_attempts WHERE publication_id=?',
                               (publication_id,)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_restart_recovery_keeps_unstarted_reservations_recoverable(self):
        make_channel()
        self.connect_facebook()
        self.enable(facebook=publishing.PlatformSettings(
            enabled=True, account_id='PAGE1', mode='APPROVAL_REQUIRED'))
        row, publication_id = self.prepared('facebook')
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=? WHERE id=?',
                       (json.dumps(self.facebook_report(row['artifact_hash'])), publication_id))
        publication_center.authorize(publication_id, confirmed=True, visibility='public',
                                     schedule_intent='custom', source='test')
        when = (datetime.now(timezone.utc) + timedelta(days=2)).replace(
            hour=15, minute=0, second=0, microsecond=0)
        with patch('backend.facebook_auth.validate'), \
             patch('backend.facebook_reels.action'):
            publication_center.schedule(publication_id, when, confirmed=True)
        from backend import facebook_reels
        facebook_reels.recover()
        with persistence.connect() as db:
            attempt = db.execute('SELECT state FROM facebook_reel_attempts WHERE publication_id=?',
                                 (publication_id,)).fetchone()
            publication = db.execute('SELECT state FROM publications WHERE id=?',
                                     (publication_id,)).fetchone()
        self.assertEqual(attempt['state'], 'reserved')
        self.assertNotEqual(publication['state'], 'outcome_unknown')

    def test_api_authorize_and_reschedule_stale_local_publication(self):
        make_channel()
        self.connect_facebook()
        self.enable(facebook=publishing.PlatformSettings(
            enabled=True, account_id='PAGE1', mode='APPROVAL_REQUIRED'))
        row, publication_id = self.prepared('facebook')
        old = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
            hour=15, minute=0, second=0, microsecond=0)
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=?,state=?,remote_scheduled_at=? WHERE id=?',
                       (json.dumps(self.facebook_report(row['artifact_hash'])), 'scheduled_local',
                        old.isoformat(), publication_id))
            db.execute('''INSERT INTO facebook_reel_attempts
                (id,publication_id,account_id,artifact_hash,metadata_revision,configuration_revision,
                 metadata_snapshot,total_bytes,state,created_at,updated_at)
                VALUES('old-reserved',?,'PAGE1',?,2,1,?,1,'reserved','2026','2026')''',
                (publication_id, row['artifact_hash'],
                 json.dumps({'video_state': 'SCHEDULED', 'scheduled_publish_time': int(old.timestamp())})))
        target = old + timedelta(days=1)
        client = TestClient(app)
        try:
            authorized = client.post(
                f'/api/publishing/publications/{publication_id}/authorize',
                json={'confirmed': True, 'visibility': 'public', 'schedule_intent': 'custom'})
            self.assertEqual(authorized.status_code, 201, authorized.text)
            with patch('backend.facebook_auth.validate'), \
                 patch('backend.facebook_reels.action'):
                response = client.post(
                    f'/api/publishing/publications/{publication_id}/schedule',
                    json={'scheduled_at': target.isoformat(), 'confirmed': True})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['execution'], 'started')
        finally:
            client.close()
        with persistence.connect() as db:
            attempts = db.execute('SELECT * FROM facebook_reel_attempts WHERE publication_id=?',
                                  (publication_id,)).fetchall()
        self.assertEqual(len(attempts), 1)
        self.assertNotEqual(attempts[0]['id'], 'old-reserved')

    def test_running_local_schedule_is_never_released(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        row, publication_id = self.prepared('youtube')
        with persistence.connect() as db:
            db.execute('''INSERT INTO youtube_upload_attempts
                (id,publication_id,account_id,artifact_hash,metadata_revision,metadata_snapshot,
                 total_bytes,state,created_at,updated_at)
                VALUES('running-attempt',?,'UC1',?,2,'{}',1,'reserved','2026','2026')''',
                (publication_id, row['artifact_hash']))
            db.execute('''INSERT INTO publishing_schedules
                (attempt_id,publication_id,scheduled_at,state,created_at,updated_at)
                VALUES('running-attempt',?,'2026-12-14T14:00:00+00:00','running','2026','2026')''',
                (publication_id,))
        released = publication_center._release_unstarted_attempts(publication_id, 'youtube')
        self.assertEqual(released, 0)
        with persistence.connect() as db:
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM youtube_upload_attempts WHERE id='running-attempt'").fetchone())


if __name__ == '__main__':
    unittest.main()
