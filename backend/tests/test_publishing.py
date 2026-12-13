import tempfile
import unittest
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError
from fastapi.testclient import TestClient
from backend import persistence, publishing, jobs, delivery_events, youtube_auth
from backend.main import app


class PublishingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        persistence.initialize()

    def tearDown(self):
        persistence.DATABASE = self.database
        self.temp.cleanup()

    def test_independent_revisioned_settings_and_safe_default(self):
        self.assertFalse(publishing.settings_for('first')['enabled'])
        saved = publishing.save_settings('first', publishing.PublishingSettings(enabled=True), 0)
        self.assertEqual(saved['revision'], 1)
        self.assertFalse(publishing.settings_for('second')['enabled'])
        with self.assertRaises(ValueError):
            publishing.save_settings('first', publishing.PublishingSettings(), 0)
        self.assertTrue(publishing.settings_for('first')['enabled'])

    def test_mapping_requires_an_existing_connected_account_and_rejects_automatic(self):
        youtube_auth.initialize()
        with persistence.connect() as db:
            db.execute('INSERT INTO youtube_app VALUES(1,1,?,?,?)', (b'id', b'secret', '2026-01-01'))
            db.execute('INSERT INTO youtube_accounts VALUES(?,?,?,?,?,?,?)',
                       ('UC1','Example',1,b'encrypted',json.dumps([youtube_auth.READ_SCOPE]),'connected','2026-01-01'))
        settings = publishing.PublishingSettings()
        settings.platforms['youtube'].account_id = 'UC1'
        publishing.save_settings('one', settings, 0)
        self.assertEqual(publishing.settings_for('one')['platforms']['youtube']['account_id'], 'UC1')
        self.assertIsNone(publishing.settings_for('two')['platforms']['youtube']['account_id'])
        settings.platforms['youtube'].automatic = True
        with self.assertRaises(publishing.ConfigurationError): publishing.save_settings('one', settings, 1)
        settings.platforms['youtube'].automatic = False
        youtube_auth.disconnect('UC1')
        with self.assertRaises(publishing.ConfigurationError): publishing.save_settings('one', settings, 1)
        self.assertEqual(publishing.settings_for('one')['revision'], 1)
        settings.platforms['youtube'].account_id = None
        settings.platforms['facebook'].account_id = 'unverified'
        with self.assertRaises(publishing.ConfigurationError): publishing.save_settings('one', settings, 1)

    def test_cold_start_and_account_conflicts(self):
        settings = publishing.PublishingSettings()
        current = datetime(2026, 12, 7, 13, 30, tzinfo=timezone.utc)
        first = publishing.choose_time(settings, current)
        self.assertEqual(first, datetime(2026, 12, 7, 14, tzinfo=timezone.utc))
        second = publishing.choose_time(settings, current, [first])
        self.assertEqual(second, datetime(2026, 12, 8, 14, tzinfo=timezone.utc))
        inside_window = datetime(2026, 12, 7, 15, 17, tzinfo=timezone.utc)
        self.assertEqual(publishing.choose_time(settings, inside_window), inside_window)

    def test_conflict_reason_identifies_the_violated_rule(self):
        settings=publishing.PublishingSettings()
        monday=datetime(2026,12,7,14,0,tzinfo=timezone.utc)
        self.assertIsNone(publishing.conflict_reason(settings,monday))
        self.assertEqual(publishing.conflict_reason(settings,datetime(2026,12,7,23,0,tzinfo=timezone.utc)),'window')
        self.assertEqual(publishing.conflict_reason(settings,monday,[monday]),'daily_limit')
        roomy=publishing.PublishingSettings(maximum_daily_posts=5)
        self.assertEqual(publishing.conflict_reason(roomy,monday,[monday+timedelta(hours=1)]),'interval')
        self.assertEqual(publishing.conflict_reason(publishing.PublishingSettings(minimum_interval_hours=0,maximum_daily_posts=5),monday,[monday]),'existing_slot')

    def test_weekdays_persist_per_channel_and_constrain_schedule(self):
        publishing.save_settings('first',publishing.PublishingSettings(days=[0,2]),0)
        publishing.save_settings('second',publishing.PublishingSettings(days=[1]),0)
        first=publishing.PublishingSettings.model_validate({k:v for k,v in publishing.settings_for('first').items() if k!='revision'})
        second=publishing.PublishingSettings.model_validate({k:v for k,v in publishing.settings_for('second').items() if k!='revision'})
        monday=datetime(2026,12,7,15,0,tzinfo=timezone.utc)
        self.assertEqual(publishing.choose_time(first,monday),monday)
        self.assertEqual(publishing.choose_time(second,monday),datetime(2026,12,8,14,0,tzinfo=timezone.utc))
        with self.assertRaises(ValidationError):publishing.PublishingSettings(days=[])

    def test_publication_events_are_durable_and_local_origin_only(self):
        from starlette.websockets import WebSocketDisconnect
        publishing.initialize();client=TestClient(app)
        with self.assertRaises(WebSocketDisconnect):
            with client.websocket_connect('/api/publishing/events',headers={'origin':'https://evil.example'}):pass
        with client.websocket_connect('/api/publishing/events',headers={'origin':'http://localhost:4200'}) as socket:
            self.assertEqual(socket.receive_json(),{'type':'snapshot','id':0})
            with persistence.connect() as db:
                db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,
                    artifact_path,configuration_revision,state,created_at,updated_at)
                    VALUES('p','test','sample','tiktok',NULL,?,'secret/video.mp4',1,'preparing','2026','2026')''',('a'*64,))
            created=socket.receive_json();self.assertEqual(created['state'],'preparing');self.assertNotIn('secret',str(created))
            with persistence.connect() as db:db.execute("UPDATE publications SET state='manual_action_required' WHERE id='p'")
            updated=socket.receive_json();self.assertEqual(updated['previous_state'],'preparing');self.assertGreater(updated['id'],created['id'])
        with client.websocket_connect('/api/publishing/events?after_id='+str(created['id']),headers={'origin':'http://localhost:4200'}) as socket:
            self.assertEqual(socket.receive_json()['type'],'snapshot')
            self.assertEqual(socket.receive_json()['id'],updated['id'])

    def test_rejects_invalid_configuration(self):
        with self.assertRaises(ValidationError): publishing.PublishingSettings(timezone='invalid')
        with self.assertRaises(ValidationError): publishing.PublishingSettings(window_start=18, window_end=9)
        with self.assertRaises(ValidationError): publishing.PublishingSettings(days=[1, 1])
        with self.assertRaises(ValidationError): publishing.PublishingSettings(target_countries=['CO','co'])
        with self.assertRaises(ValidationError): publishing.PublishingSettings(metadata_instructions={'youtube':'x'})
        with self.assertRaises(ValidationError): publishing.PublishingSettings(publishing_language='bad language')
        with self.assertRaises(ValueError): publishing.choose_time(publishing.PublishingSettings(), datetime(2026, 1, 1))

    def test_verified_completion_creates_idempotent_isolated_tasks(self):
        platforms = {name: publishing.PlatformSettings(enabled=True) for name in ('youtube', 'facebook', 'tiktok')}
        publishing.save_settings('example', publishing.PublishingSettings(enabled=True, platforms=platforms), 0)
        job = jobs.create('new_video', 'example', 'sample')
        jobs.update(job['id'], 'running')
        self.assertTrue(delivery_events.complete(job, ('postproduction/export.mp4', 'a' * 64)))
        self.assertFalse(delivery_events.complete(job, ('postproduction/export.mp4', 'a' * 64)))
        self.assertTrue(publishing.process_delivery())
        self.assertFalse(publishing.process_delivery())
        with persistence.connect() as db:
            records = db.execute('SELECT * FROM publications ORDER BY platform').fetchall()
        self.assertEqual([r['state'] for r in records], ['awaiting_authorization', 'manual_action_required', 'awaiting_authorization'])
        self.assertTrue(all(r['configuration_revision'] == 1 for r in records))
        self.assertTrue(all(r['artifact_hash'] == 'a' * 64 for r in records))

    def test_disabled_channel_and_nonproduction_do_not_prepare(self):
        job = jobs.create('new_video', 'disabled', 'sample')
        jobs.update(job['id'], 'running')
        delivery_events.complete(job, ('final/video.mp4', 'b' * 64))
        self.assertTrue(publishing.process_delivery())
        publishing.save_settings('disabled', publishing.PublishingSettings(enabled=True), 0)
        self.assertFalse(publishing.process_delivery())
        audio = jobs.create('audio', 'disabled', 'sample')
        jobs.update(audio['id'], 'running')
        delivery_events.complete(audio, ('final/video.mp4', 'b' * 64))
        with persistence.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM publications').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM production_delivery_outbox').fetchone()[0], 1)

    def test_verification_requires_matching_checkpoint_and_running_job(self):
        project = Path(self.temp.name) / 'project'
        (project / 'postproduction').mkdir(parents=True)
        artifact = project / 'postproduction' / 'export.mp4'
        artifact.write_bytes(b'example')
        manifest = artifact.with_suffix('.json')
        manifest.write_text(json.dumps({'decode':'passed', 'fingerprint':{'channel':'example'}, 'sha256':hashlib.sha256(b'example').hexdigest()}))
        job = jobs.create('new_video', 'example', 'sample')
        jobs.update(job['id'], 'running')
        with patch('backend.delivery_events.project_path', return_value=project), patch('audio_production.probe', return_value={'streams':[{'codec_type':'video'}, {'codec_type':'audio'}], 'format':{'duration':'1'}}), patch('subprocess.run'):
            delivery_events.capture_candidate(job, artifact)
            verified = delivery_events.verify_candidate(job)
            self.assertEqual(verified[0], 'postproduction/export.mp4')
            artifact.write_bytes(b'changed')
            with self.assertRaises(ValueError): delivery_events.verify_candidate(job)
        jobs.cancel(job['id'])
        self.assertFalse(delivery_events.complete(job, verified))
        with persistence.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM production_delivery_outbox').fetchone()[0], 0)

    def test_api_settings_preview_and_publications_hide_paths(self):
        client = TestClient(app)
        with patch('backend.routes.publishing.channel_registry.get', return_value={'id': 'example'}):
            response = client.get('/api/publishing/channels/example/settings')
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()['enabled'])
            preview = client.post('/api/publishing/channels/example/schedule-preview', json={'current':'2026-12-07T13:30:00Z'})
            self.assertEqual(preview.json()['basis'], 'cold_start_heuristic')
            self.assertFalse(preview.json()['measured_data'])
            invalid = client.post('/api/publishing/channels/example/schedule-preview', json={'current':'2026-12-07T13:30:00'})
            self.assertEqual(invalid.status_code, 422)
        platforms = {name: publishing.PlatformSettings(enabled=True) for name in ('youtube', 'facebook', 'tiktok')}
        publishing.save_settings('example', publishing.PublishingSettings(enabled=True, platforms=platforms), 0)
        job = jobs.create('new_video', 'example', 'sample'); jobs.update(job['id'], 'running')
        delivery_events.complete(job, ('postproduction/private.mp4', 'a' * 64))
        publishing.process_delivery()
        response = client.get('/api/publishing/publications')
        self.assertEqual(len(response.json()), 3)
        self.assertNotIn('private.mp4', response.text)

    def test_metadata_edits_are_revision_checked_and_media_requires_hash(self):
        client = TestClient(app)
        platforms = {name: publishing.PlatformSettings(enabled=name == 'tiktok') for name in ('youtube', 'facebook', 'tiktok')}
        publishing.save_settings('example', publishing.PublishingSettings(enabled=True, platforms=platforms), 0)
        job = jobs.create('new_video', 'example', 'sample', parameters={'text':'Un tema de prueba'})
        jobs.update(job['id'], 'running')
        digest = hashlib.sha256(b'original').hexdigest()
        delivery_events.complete(job, ('postproduction/video.mp4', digest)); publishing.process_delivery()
        record = client.get('/api/publishing/publications').json()[0]
        self.assertEqual(record['state'], 'manual_action_required')
        self.assertEqual(record['metadata']['title'], 'Un tema de prueba')
        self.assertTrue(record['recommended_at'])
        url = '/api/publishing/publications/' + record['id']
        edited = client.put(url+'/metadata', json={'expected_revision':1,'title':'Título revisado','description':'Texto','hashtags':['#historia']})
        self.assertEqual(edited.json()['metadata_revision'], 2)
        self.assertEqual(client.put(url+'/metadata', json={'expected_revision':1,'title':'Obsoleto'}).status_code, 409)
        self.assertEqual(client.put(url+'/metadata', json={'expected_revision':2,'title':'<inválido>'}).status_code, 422)
        project = Path(self.temp.name) / 'sample'; (project / 'postproduction').mkdir(parents=True)
        media = project / 'postproduction' / 'video.mp4'; media.write_bytes(b'original')
        with patch('backend.adapters.projects.project_path', return_value=project):
            self.assertEqual(client.get(url+'/media').content, b'original')
            download=client.get(url+'/download')
            self.assertEqual(download.content,b'original');self.assertIn('attachment',download.headers['content-disposition'])
            with patch('backend.publishing_media.project_path', return_value=project), patch('audio_production.probe', return_value={'streams':[{'codec_type':'video','codec_name':'h264','width':576,'height':1024,'avg_frame_rate':'24/1'}, {'codec_type':'audio','codec_name':'aac'}], 'format':{'duration':'10','format_name':'mov,mp4'}}), patch('subprocess.run'):
                report = client.post(url+'/validate-media')
                self.assertEqual(report.status_code, 200)
                self.assertFalse(report.json()['platform_confirmed'])
                self.assertEqual(client.get(url).json()['media_report']['artifact_hash'], digest)
            media.write_bytes(b'changed')
            self.assertEqual(client.get(url+'/media').status_code, 409)
            with patch('backend.publishing_media.project_path', return_value=project):
                self.assertEqual(client.post(url+'/validate-media').status_code, 409)
