import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import channel_registry, facebook_reels, persistence, publication_center, publishing
from backend.main import app


def make_channel(ident='sample'):
    channel_registry.create(channel_registry.ChannelCreate(id=ident, name='Canal de prueba', strategy='direct_t2v'))


class PublicationCenterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_database = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        persistence.initialize()
        self.projects = Path(self.temp.name) / 'projects'
        (self.projects / 'sample' / 'video').mkdir(parents=True)
        (self.projects / 'sample' / 'video' / 'proyecto.json').write_text(json.dumps({'name': 'Video histórico', 'status': 'completed', 'created_at': '2026-01-01T00:00:00Z'}), encoding='utf-8')
        (self.projects / 'sample' / 'video' / 'final').mkdir()
        self.artifact = self.projects / 'sample' / 'video' / 'final' / 'video_narrado.mp4'
        self.artifact.write_bytes(b'video-bytes')
        self.project_patch = patch('backend.publication_center.PROJECTS', self.projects)
        self.project_patch.start()
        self.path_patch = patch('backend.adapters.projects.PROJECTS', self.projects)
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.project_patch.stop()
        persistence.DATABASE = self.original_database
        self.temp.cleanup()

    def enable(self, **platforms):
        values = {name: publishing.PlatformSettings() for name in ('youtube', 'facebook', 'tiktok')}
        for name, options in platforms.items():
            values[name] = options
        publishing.save_settings('sample', publishing.PublishingSettings(enabled=True, platforms=values), 0)

    def connect_youtube(self):
        from backend import youtube_auth
        youtube_auth.initialize()
        with persistence.connect() as db:
            db.execute('INSERT OR REPLACE INTO youtube_app VALUES(1,1,?,?,?)', (b'id', b'secret', '2026-01-01'))
            db.execute('INSERT OR REPLACE INTO youtube_accounts VALUES(?,?,?,?,?,?,?)', ('UC1', 'Canal', 1, b'encrypted', json.dumps([youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE]), 'connected', '2026-01-01'))
        return 'UC1'

    def test_completed_export_is_discovered_without_regeneration(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'), tiktok=publishing.PlatformSettings(enabled=True))
        items = publication_center.completed_exports()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['artifact_path'], 'final/video_narrado.mp4')
        created = publication_center.prepare('sample', 'video', ['youtube', 'tiktok'])
        self.assertEqual([item['platform'] for item in created], ['youtube', 'tiktok'])
        self.assertEqual([item['state'] for item in created], ['awaiting_authorization', 'manual_action_required'])
        self.assertNotIn('artifact_path', created[0])
        self.assertEqual(publication_center.prepare('sample', 'video', ['youtube'])[0]['id'], created[0]['id'])
        self.assertEqual(len(publication_center.list_publications()), 2)

    def test_authorization_snapshot_is_invalidated_by_metadata_change(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, mode='APPROVAL_REQUIRED', account_id='UC1'))
        settings = publishing.PublishingSettings.model_validate({k: v for k, v in publishing.settings_for('sample').items() if k != 'revision'})
        settings.platforms['youtube'].account_id = 'UC1'
        publishing.save_settings('sample', settings, 1)
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', source='test')
        self.assertTrue(publication_center.verify_authorization(item['id']))
        with persistence.connect() as db:
            db.execute("UPDATE publications SET metadata_revision=metadata_revision+1, metadata=? WHERE id=?",
                       (json.dumps({'title': 'Otro título', 'description': '', 'hashtags': []}), item['id']))
        self.assertFalse(publication_center.verify_authorization(item['id']))

    def test_authorization_refreshes_stale_configuration_revision(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, mode='APPROVAL_REQUIRED', account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        current = publishing.settings_for('sample')
        model = publishing.PublishingSettings.model_validate({k: v for k, v in current.items() if k != 'revision'})
        model.audience_classification = 'not_made_for_kids'
        publishing.save_settings('sample', model, current['revision'])
        current_revision = publishing.settings_for('sample')['revision']
        self.assertNotEqual(item['configuration_revision'], current_revision)
        updated = publication_center.authorize(item['id'], confirmed=True, visibility='public', source='test')
        self.assertTrue(publication_center.verify_authorization(item['id']))
        with persistence.connect() as db:
            row = db.execute('SELECT configuration_revision,publication_revision FROM publications WHERE id=?', (item['id'],)).fetchone()
        self.assertEqual(row['configuration_revision'], current_revision)
        self.assertEqual(row['publication_revision'], 2)
        self.assertEqual(updated['configuration_revision'], current_revision)

    def test_settings_change_after_authorization_invalidates_it(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, mode='APPROVAL_REQUIRED', account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', source='test')
        self.assertTrue(publication_center.verify_authorization(item['id']))
        current = publishing.settings_for('sample')
        model = publishing.PublishingSettings.model_validate({k: v for k, v in current.items() if k != 'revision'})
        model.audience_classification = 'not_made_for_kids'
        publishing.save_settings('sample', model, current['revision'])
        self.assertFalse(publication_center.verify_authorization(item['id']))

    def test_youtube_schedule_maps_review_error_to_spanish(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, mode='APPROVAL_REQUIRED', account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        row = publication_center._execution_row(item['id'])
        settings = {'revision': row['configuration_revision'], 'audience_classification': 'not_made_for_kids'}
        with patch('backend.publication_center._ensure_media', return_value={}), \
             patch('backend.publication_center.publishing.settings_for', return_value=settings), \
             patch('backend.youtube_upload_service.approve', side_effect=RuntimeError('Publication or destination requires review')):
            with self.assertRaises(publication_center.PublicationError) as context:
                publication_center._reserve_youtube(row, 'schedule', None)
        message = str(context.exception)
        self.assertIn('Vuelve a preparar la publicación', message)
        self.assertNotIn('Publication or destination requires review', message)

    def test_multiple_platforms_create_independent_records_and_filters(self):
        make_channel()
        self.connect_youtube()
        from backend import facebook_auth
        facebook_auth.initialize()
        with persistence.connect() as db:
            db.execute('INSERT OR REPLACE INTO facebook_app(singleton,revision,app_id,app_secret,redirect_uri,updated_at) VALUES(1,1,?,?,?,?)', (b'app', b'secret', 'http://127.0.0.1/cb', '2026-01-01'))
            db.execute('''INSERT OR REPLACE INTO facebook_pages(page_id,page_name,app_revision,token_cipher,scopes,tasks,state,verified_at,user_token_cipher,connection_method,publishing_ready)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)''', ('PAGE1', 'Página', 1, b'page-token', json.dumps(['pages_manage_posts']), '[]', 'connected', '2026-01-01', b'user-token', 'oauth', 1))
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'), facebook=publishing.PlatformSettings(enabled=True, account_id='PAGE1'), tiktok=publishing.PlatformSettings(enabled=True))
        created = publication_center.prepare('sample', 'video', ['youtube', 'facebook', 'tiktok'])
        self.assertEqual(len({item['id'] for item in created}), 3)
        self.assertEqual(len(publication_center.list_publications(platform='youtube')), 1)
        self.assertEqual(publication_center.list_publications(platform='tiktok')[0]['state'], 'manual_action_required')
        self.assertEqual(len(publication_center.list_publications(state='awaiting_authorization')), 2)
        self.assertEqual(publication_center.summary(publication_center.list_publications())['awaiting_authorization'], 2)

    def test_publish_api_requires_authorization_and_never_duplicates(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        client = TestClient(app)
        payload = {'channel_id': 'sample', 'project_id': 'video', 'platforms': ['youtube']}
        first = client.post('/api/publishing/publications/prepare', json=payload)
        self.assertEqual(first.status_code, 201)
        second = client.post('/api/publishing/publications/prepare', json=payload)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(first.json()[0]['id'], second.json()[0]['id'])
        publication_id = first.json()[0]['id']
        denied = client.post(f'/api/publishing/publications/{publication_id}/publish-now', json={'confirmed': True})
        self.assertEqual(denied.status_code, 409)
        exports = client.get('/api/publishing/exports')
        self.assertEqual(exports.json()[0]['project_id'], 'video')

    def test_tiktok_upload_is_not_treated_as_publication(self):
        make_channel()
        from backend import tiktok_auth
        tiktok_auth.initialize()
        with persistence.connect() as db:
            db.execute('INSERT INTO tiktok_apps(environment,revision,client_key,client_secret,redirect_uri,scopes,updated_at) VALUES(?,?,?,?,?,?,?)',
                       ('sandbox', 1, b'key', b'secret', 'http://127.0.0.1/callback', json.dumps([tiktok_auth.UPLOAD_SCOPE, 'user.info.basic']), '2026-01-01'))
            db.execute('INSERT INTO tiktok_accounts(open_id,display_name,avatar_url,app_revision,access_token_cipher,refresh_token_cipher,access_expires_at,refresh_expires_at,scopes,state,verified_at,environment) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       ('openid', 'TikTok', '', 1, None, b'encrypted', None, None, json.dumps([tiktok_auth.UPLOAD_SCOPE, 'user.info.basic']), 'connected', '2026-01-01', 'sandbox'))
        self.enable(tiktok=publishing.PlatformSettings(enabled=True, account_id='openid'))
        item = publication_center.prepare('sample', 'video', ['tiktok'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, source='test')
        with patch('backend.publication_center._ensure_media', return_value={}), patch('backend.tiktok_upload_service.approve', return_value={'id': 'attempt'}), patch('backend.publication_center._run_tiktok', return_value={'attempt': 'attempt', 'requires_user_completion': True}):
            result = publication_center.start_tiktok(item['id'], confirmed=True)
        self.assertTrue(result['requires_user_completion'])
        self.assertNotEqual(publication_center._publication(item['id'])['state'], 'published')

    def test_publish_now_emits_one_started_notification(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', source='test')
        with patch('backend.publication_center._ensure_media', return_value={}), \
             patch('backend.publication_center._reserve_youtube', return_value={'id': 'attempt-1'}), \
             patch('backend.publication_center._run_youtube', return_value={'attempt': 'attempt-1', 'state': 'processing'}):
            publication_center.publish_now(item['id'], confirmed=True)
        with persistence.connect() as db:
            count = db.execute("SELECT COUNT(*) FROM notifications WHERE kind='uploading'").fetchone()[0]
        self.assertEqual(count, 1)

    def test_schedule_starts_upload_and_releases_unstarted_attempt(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', schedule_intent='custom', source='test')
        self.connect_youtube()
        with persistence.connect() as db:
            db.execute("""INSERT INTO youtube_upload_attempts(id,publication_id,account_id,artifact_hash,
                metadata_revision,metadata_snapshot,total_bytes,state,created_at,updated_at)
                VALUES('old-reserved',?,'UC1',?,1,'{}',1,'reserved','2026','2026')""",
                (item['id'], item['artifact_hash']))
            db.execute("UPDATE publications SET state='scheduled_local',remote_scheduled_at='2026-01-01T00:00:00+00:00' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', schedule_intent='custom', source='test')
        when = datetime.now(timezone.utc) + timedelta(days=1)
        with patch('backend.publication_center._ensure_media', return_value={}), \
             patch('backend.publication_center._reserve_youtube', return_value={'id': 'new-attempt'}), \
             patch('backend.publication_center._run_youtube', return_value={'attempt': 'new-attempt', 'state': 'processing'}) as run:
            result = publication_center.schedule(item['id'], when, confirmed=True)
        run.assert_called_once()
        self.assertEqual(result['execution'], 'started')
        self.assertEqual(result['state'], 'processing')
        with persistence.connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM youtube_upload_attempts WHERE id='old-reserved'").fetchone())
            self.assertEqual(db.execute('SELECT COUNT(*) FROM notifications WHERE kind=?', ('scheduled_local',)).fetchone()[0], 1)

    def test_youtube_run_continues_chunks_without_restarting_the_session(self):
        with patch('backend.youtube_upload_service.start', return_value={'state': 'session_ready'}) as start, \
             patch('backend.youtube_upload_service.send_next', side_effect=[{'state': 'session_ready'}, {'state': 'processing'}]) as send:
            result = publication_center._run_youtube({'id': 'p'}, {'id': 'attempt'})
        self.assertEqual(start.call_count, 1)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(result['state'], 'processing')

    def test_schedule_reopens_stale_local_schedule_without_attempt(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', schedule_intent='custom', source='test')
        with persistence.connect() as db:
            db.execute("""UPDATE publications SET state='scheduled_local',
                remote_scheduled_at='2026-01-01T00:00:00+00:00' WHERE id=?""", (item['id'],))
            self.assertIsNone(db.execute('SELECT 1 FROM youtube_upload_attempts WHERE publication_id=?',
                                         (item['id'],)).fetchone())
        when = datetime.now(timezone.utc) + timedelta(days=1)
        with patch('backend.publication_center._ensure_media', return_value={}), \
             patch('backend.publication_center._reserve_youtube', return_value={'id': 'new-attempt'}), \
             patch('backend.publication_center._run_youtube', return_value={'attempt': 'new-attempt', 'state': 'processing'}) as run:
            result = publication_center.schedule(item['id'], when, confirmed=True)
        run.assert_called_once()
        self.assertEqual(result['execution'], 'started')
        with persistence.connect() as db:
            state = db.execute('SELECT state FROM publications WHERE id=?', (item['id'],)).fetchone()[0]
        self.assertEqual(state, 'awaiting_authorization')

    def test_facebook_reservation_retries_an_unexpected_failure_once(self):
        row = {'id': 'pub', 'account_id': 'page', 'artifact_hash': 'hash', 'metadata_revision': 1,
               'configuration_revision': 1, 'publication_visibility': 'public'}
        attempt = {'id': 'attempt-1'}
        with patch('backend.publication_center._ensure_media'), \
             patch('backend.facebook_reels.approve', side_effect=[RuntimeError('database is locked'), attempt]) as approve, \
             patch('backend.facebook_reels.for_publication', return_value=None), \
             patch('backend.publication_center.time.sleep'):
            result = publication_center._reserve_facebook(
                row, 'schedule', datetime.now(timezone.utc) + timedelta(days=1))
        self.assertEqual(result, attempt)
        self.assertEqual(approve.call_count, 2)

    def test_facebook_reservation_does_not_retry_a_known_rejection(self):
        row = {'id': 'pub', 'account_id': 'page', 'artifact_hash': 'hash', 'metadata_revision': 1,
               'configuration_revision': 1, 'publication_visibility': 'public'}
        with patch('backend.publication_center._ensure_media'), \
             patch('backend.facebook_reels.approve', side_effect=facebook_reels.ReelError('Scheduled time is outside Meta limits')) as approve:
            with self.assertRaises(publication_center.PublicationError) as raised:
                publication_center._reserve_facebook(
                    row, 'schedule', datetime.now(timezone.utc) + timedelta(days=1))
        self.assertIn('entre 10 minutos y 29 dias', str(raised.exception))
        self.assertEqual(approve.call_count, 1)

    def test_destinations_report_ready_and_reasons(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'),
                    facebook=publishing.PlatformSettings(enabled=True),
                    tiktok=publishing.PlatformSettings(enabled=True))
        dest = publication_center.destinations('sample')
        self.assertTrue(dest['youtube']['ready'])
        self.assertFalse(dest['facebook']['ready'])
        self.assertTrue(dest['facebook']['preparable'])
        self.assertTrue(dest['tiktok']['preparable'])
        self.assertIsNotNone(dest['facebook']['reason'])
        item = publication_center.completed_exports()[0]
        self.assertIn('destinations', item)
        self.assertTrue(item['destinations']['youtube']['ready'])

    def test_publication_account_can_be_linked_later_and_invalidates_authorization(self):
        make_channel()
        self.connect_youtube()
        from backend import youtube_auth
        with persistence.connect() as db:
            db.execute('INSERT OR REPLACE INTO youtube_accounts VALUES(?,?,?,?,?,?,?)', ('UC2', 'Canal dos', 1, b'encrypted',
                       json.dumps([youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE]), 'connected', '2026-01-01'))
        self.enable(youtube=publishing.PlatformSettings(enabled=True, mode='APPROVAL_REQUIRED'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        self.assertIsNone(item['account_id'])
        linked = publication_center.set_account(item['id'], 'UC1', confirmed=True)
        self.assertEqual(linked['account_id'], 'UC1')
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        publication_center.authorize(item['id'], confirmed=True, visibility='public', source='test')
        self.assertTrue(publication_center.verify_authorization(item['id']))
        updated = publication_center.set_account(item['id'], 'UC2', confirmed=True)
        self.assertEqual(updated['account_id'], 'UC2')
        self.assertEqual(updated['destination_name'], 'Canal dos')
        self.assertFalse(updated['authorized'])
        self.assertFalse(publication_center.verify_authorization(item['id']))
        self.assertEqual(publishing.settings_for('sample')['platforms']['youtube']['account_id'], 'UC2')

    def test_account_listing_rejects_unknown_platform(self):
        make_channel()
        client = TestClient(app)
        self.assertEqual(client.get('/api/publishing/accounts', params={'platform': 'myspace'}).status_code, 400)

    def test_account_listing_marks_tiktok_without_upload_scope_unusable(self):
        make_channel()
        from backend import tiktok_auth
        tiktok_auth.initialize()
        with persistence.connect() as db:
            db.execute("INSERT INTO tiktok_accounts(open_id,display_name,avatar_url,app_revision,access_token_cipher,refresh_token_cipher,access_expires_at,refresh_expires_at,scopes,state,verified_at,environment) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       ('no-upload', 'TikTok manual', '', 1, None, b'encrypted', None, None, json.dumps(['user.info.basic']), 'connected', '2026-01-01', 'sandbox'))
        items = TestClient(app).get('/api/publishing/accounts', params={'channel': 'sample'}).json()['tiktok']['items']
        self.assertFalse(items[0]['usable'])
        self.assertFalse(items[0]['upload_ready'])
        self.assertIn('video.upload', items[0]['reason'])
        self.enable(tiktok=publishing.PlatformSettings(enabled=True))
        item = publication_center.prepare('sample', 'video', ['tiktok'])[0]
        with self.assertRaises(publication_center.PublicationError):
            publication_center.set_account(item['id'], 'no-upload', confirmed=True)

    def test_account_assignment_rejects_unknown_or_unusable_destination(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with self.assertRaises(publication_center.PublicationError):
            publication_center.set_account(item['id'], 'MISSING', confirmed=True)
        with persistence.connect() as db:
            db.execute("UPDATE youtube_accounts SET state='disconnected' WHERE channel_id='UC1'")
        with self.assertRaises(publication_center.PublicationError):
            publication_center.set_account(item['id'], 'UC1', confirmed=True)

    def test_account_api_lists_destinations_and_links_historical_publication(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True))
        client=TestClient(app)
        items=client.get('/api/publishing/accounts',params={'channel':'sample'}).json()
        self.assertEqual(items['youtube']['items'][0]['account_id'],'UC1')
        self.assertIsNone(items['youtube']['channel_account_id'])
        item=publication_center.prepare('sample','video',['youtube'])[0]
        response=client.put('/api/publishing/publications/'+item['id']+'/account',json={'account_id':'UC1','confirmed':True})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['account_id'],'UC1')
        self.assertEqual(publishing.settings_for('sample')['platforms']['youtube']['account_id'],'UC1')
        rejected=client.put('/api/publishing/publications/'+item['id']+'/account',json={'account_id':'UC1','confirmed':False})
        self.assertEqual(rejected.status_code,422)

    def test_manual_mode_stays_awaiting_authorization_and_defaults_to_approval(self):
        make_channel()
        self.connect_youtube()
        # New channels default to APPROVAL_REQUIRED, never automatic.
        default = publishing.PublishingSettings.model_validate({k: v for k, v in publishing.settings_for('sample').items() if k != 'revision'})
        self.assertEqual(default.platforms['youtube'].effective_mode(), 'APPROVAL_REQUIRED')
        self.enable(youtube=publishing.PlatformSettings(enabled=True, mode='MANUAL', account_id='UC1'))
        created = publication_center.prepare('sample', 'video', ['youtube'])
        self.assertEqual(created[0]['state'], 'awaiting_authorization')
        # Manual never publishes without an explicit user command.
        self.assertNotEqual(publication_center._publication(created[0]['id'])['state'], 'published')

    def test_legacy_automatic_true_is_preserved(self):
        settings = publishing.PublishingSettings()
        settings.platforms['youtube'].automatic = True
        settings.platforms['youtube'].mode = 'APPROVAL_REQUIRED'
        model = publishing.PublishingSettings.model_validate(settings.model_dump())
        self.assertEqual(model.platforms['youtube'].effective_mode(), 'AUTOMATIC')
        self.assertTrue(model.platforms['youtube'].automatic)

    def test_retry_rejects_uncertain_and_recoverable_failure_requeues(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET state='outcome_unknown' WHERE id=?", (item['id'],))
        with self.assertRaises(publication_center.PublicationError):
            publication_center.retry(item['id'], confirmed=True)
        with persistence.connect() as db:
            db.execute("UPDATE publications SET state='failed' WHERE id=?", (item['id'],))
        recovered = publication_center.retry(item['id'], confirmed=True)
        self.assertEqual(recovered['state'], 'awaiting_authorization')

    def test_duplicate_publish_now_calls_do_not_create_second_attempt(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'))
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
            db.execute("UPDATE publications SET state='published' WHERE id=?", (item['id'],))
        with self.assertRaises(publication_center.PublicationError):
            publication_center.publish_now(item['id'], confirmed=True)

    def test_platform_reservation_reads_visibility_from_sqlite_row(self):
        make_channel()
        self.connect_youtube()
        self.enable(youtube=publishing.PlatformSettings(enabled=True, account_id='UC1'),
                    facebook=publishing.PlatformSettings(enabled=True))
        youtube_item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        facebook_item = publication_center.prepare('sample', 'video', ['facebook'])[0]
        youtube_row = publication_center._execution_row(youtube_item['id'])
        facebook_row = publication_center._execution_row(facebook_item['id'])
        with patch.object(publication_center, '_ensure_media', return_value={}), \
             patch.object(publication_center.publishing, 'settings_for', return_value={'audience_classification': 'general'}), \
             patch('backend.youtube_upload_service.approve', return_value={'id': 'youtube-attempt'}) as youtube_approve:
            self.assertEqual(publication_center._reserve_youtube(youtube_row, 'schedule', None), {'id': 'youtube-attempt'})
            self.assertEqual(youtube_approve.call_args.kwargs['privacy'], 'public')
            from datetime import datetime, timedelta, timezone
            when = datetime.now(timezone.utc) + timedelta(days=1)
            self.assertEqual(publication_center._reserve_youtube(youtube_row, 'schedule', when), {'id': 'youtube-attempt'})
            self.assertEqual(youtube_approve.call_args.kwargs['privacy'], 'private')
        with patch.object(publication_center, '_ensure_media', return_value={}), \
             patch('backend.facebook_reels.approve', return_value={'id': 'facebook-attempt'}) as facebook_approve:
            self.assertEqual(publication_center._reserve_facebook(facebook_row, 'schedule', None), {'id': 'facebook-attempt'})
            self.assertEqual(facebook_approve.call_args.kwargs['video_state'], 'PUBLISHED')
