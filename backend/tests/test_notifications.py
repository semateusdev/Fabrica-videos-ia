import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import jobs, persistence, publishing, notifications, delivery_events, telegram_integration
from backend.main import app


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        persistence.initialize()
        notifications.initialize()

    def tearDown(self):
        persistence.DATABASE = self.original
        self.temp.cleanup()

    def recipient(self):
        with persistence.connect() as db:
            db.execute('''INSERT INTO telegram_integration(singleton,token_cipher,bot_id,bot_name,username,verified_chat_id,verified_chat_name,updated_at)
                VALUES(1,?,?,?,?,?,?,?)''', (b'encrypted', '10', 'bot', 'sample_bot', '20', 'Recipient', '2026-01-01'))

    def create_preparation(self, notify_completion=False):
        platforms = {name: publishing.PlatformSettings(enabled=name=='youtube') for name in ('youtube','facebook','tiktok')}
        publishing.save_settings('channel', publishing.PublishingSettings(enabled=True, platforms=platforms), 0)
        with patch.object(notifications, 'add_job_queued'):
            job = jobs.create('new_video', 'channel', 'project', parameters={'text':'A topic', 'channel_snapshot':{'name':'Example'}})
        jobs.update(job['id'], 'running')
        context = nullcontext() if notify_completion else patch.object(notifications, 'add_job_completion')
        with context:
            delivery_events.complete(job, ('postproduction/file.mp4', 'a'*64))
        publishing.process_delivery()
        return job

    def test_video_completion_notifies_without_publication_configuration(self):
        self.recipient()
        notifications.set_telegram_enabled(True)
        with patch.object(notifications, 'add_job_queued'):
            job = jobs.create('new_video', 'channel', 'project', parameters={'text':'Un video terminado', 'channel_snapshot':{'name':'Example'}})
        jobs.update(job['id'], 'running')
        self.assertTrue(delivery_events.complete(job, ('postproduction/file.mp4', 'a'*64)))
        self.assertFalse(delivery_events.complete(job, ('postproduction/file.mp4', 'a'*64)))
        items = notifications.history()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['kind'], 'production_completed')
        self.assertEqual(items[0]['telegram_state'], 'queued')
        self.assertIn('Producci\u00f3n terminada', items[0]['message'])
        self.assertIn('Archivo verificado y listo', items[0]['message'])
        with patch('backend.credential_vault.unprotect', return_value='secret'), patch.object(telegram_integration, '_call', return_value={'message_id':123}) as send:
            self.assertTrue(notifications.dispatch_one())
            self.assertFalse(notifications.dispatch_one())
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[2]['chat_id'], '20')
        self.assertEqual(notifications.history()[0]['telegram_state'], 'sent')

    def test_recovery_completion_is_notified_when_the_original_job_failed(self):
        with patch.object(notifications, 'add_job_queued'):
            recovered = jobs.create('recovery', 'channel', 'project', parameters={'text':'Un video recuperado', 'channel_snapshot':{'name':'Example'}})
        jobs.update(recovered['id'], 'running')
        self.assertTrue(delivery_events.complete(recovered))
        items = notifications.history()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['kind'], 'production_completed')
        self.assertIn('Recuperaci\u00f3n terminada', items[0]['message'])
        self.assertIsNone(items[0]['telegram_state'])

    def test_rich_director_messages_cover_queue_start_scene_and_completion(self):
        self.recipient()
        notifications.set_telegram_enabled(True)
        job = jobs.create('new_video', 'channel', 'project', parameters={
            'text': '<b>Historia & café</b>', 'scenes': 2, 'duration': 5,
            'channel_snapshot': {'name': 'Example'}})
        jobs.update(job['id'], 'running')
        self.assertTrue(notifications.add_job_started(job))
        self.assertTrue(notifications.add_scene_completed(job, 1, 2))
        self.assertTrue(delivery_events.complete(job, ('postproduction/file.mp4', 'a' * 64)))
        items = notifications.history()
        self.assertEqual({item['kind'] for item in items},
                         {'production_queued', 'production_started', 'scene_completed', 'production_completed'})
        self.assertTrue(all('Director' in item['message'] for item in items))
        with patch('backend.credential_vault.unprotect', return_value='secret'), \
             patch.object(telegram_integration, '_call', side_effect=[{'message_id': number} for number in range(1, 5)]) as send:
            for _ in range(4):
                self.assertTrue(notifications.dispatch_one())
            self.assertFalse(notifications.dispatch_one())
        payloads = [call.args[2] for call in send.call_args_list]
        self.assertTrue(all(payload['parse_mode'] == 'HTML' for payload in payloads))
        self.assertTrue(all('<b>Director</b>' in payload['text'] for payload in payloads))
        queued = next(payload for payload in payloads if 'Nueva producción en cola' in payload['text'])
        self.assertIn('&lt;b&gt;Historia &amp; café&lt;/b&gt;', queued['text'])
        self.assertNotIn('<b>Historia & café</b>', queued['text'])
        completed = next(payload for payload in payloads if 'Video final listo' in payload['text'])
        self.assertIn('<b>Estado</b>', completed['text'])
        self.assertIn('postproduction/file.mp4', completed['text'])

    def test_scene_completion_milestones_are_deduplicated(self):
        job = jobs.create('new_video', 'channel', 'project', parameters={'text':'Escenas', 'scenes':2})
        jobs.update(job['id'], 'running')
        one = [{'id': 1, 'status': 'completed'}, {'id': 2, 'status': 'pending'}]
        two = [{'id': 1, 'status': 'completed'}, {'id': 2, 'status': 'completed'}]
        jobs._notify_scene_completions(job, one, [])
        jobs._notify_scene_completions(job, two, one)
        jobs._notify_scene_completions(job, two, two)
        scenes = [item for item in notifications.history() if item['kind'] == 'scene_completed']
        self.assertEqual(len(scenes), 2)
        self.assertTrue(all('Director' in item['message'] for item in scenes))

    def test_failure_and_cancellation_are_important_movements(self):
        failed = jobs.create('new_video', 'channel', 'project', parameters={'text':'Falla'})
        jobs.update(failed['id'], 'running')
        jobs.update(failed['id'], 'failed', 'No se pudo completar')
        cancelled = jobs.create('audio', 'channel', 'audio_project')
        jobs.cancel(cancelled['id'])
        items = notifications.history()
        kinds = [item['kind'] for item in items]
        self.assertIn('production_failed', kinds)
        self.assertIn('production_cancelled', kinds)
        failed_item = next(item for item in items if item['kind'] == 'production_failed')
        self.assertIn('No se reintentó automáticamente', failed_item['message'])

    def test_persistent_deduplicated_in_app_event_default_no_telegram(self):
        self.create_preparation()
        self.assertFalse(publishing.process_delivery())
        items = notifications.history()
        self.assertEqual(len(items), 1)
        self.assertIn('Example: A topic', items[0]['message'])
        self.assertIsNone(items[0]['telegram_state'])
        with self.assertRaises(ValueError): notifications.set_telegram_enabled(True)
        self.assertEqual(len(TestClient(app).get('/api/publishing/notifications').json()), 1)

    def test_explicit_opt_in_and_successful_delivery(self):
        self.recipient()
        notifications.set_telegram_enabled(True)
        self.create_preparation()
        with patch('backend.credential_vault.unprotect', return_value='secret'), patch.object(telegram_integration, '_call', return_value={'message_id':123}) as send:
            self.assertTrue(notifications.dispatch_one())
            self.assertFalse(notifications.dispatch_one())
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[2]['chat_id'], '20')
        self.assertEqual(notifications.history()[0]['telegram_state'], 'sent')

    def test_uncertain_result_and_restart_are_never_replayed(self):
        self.recipient(); notifications.set_telegram_enabled(True); self.create_preparation()
        with patch('backend.credential_vault.unprotect', return_value='secret'), patch.object(telegram_integration, '_call', side_effect=TimeoutError('secret')) as send:
            notifications.dispatch_one()
            notifications.recover()
            self.assertFalse(notifications.dispatch_one())
            self.assertEqual(send.call_count, 1)
        self.assertEqual(notifications.history()[0]['telegram_state'], 'outcome_unknown')
        with persistence.connect() as db:
            db.execute("UPDATE notification_deliveries SET state='sending'")
        notifications.recover()
        self.assertEqual(notifications.history()[0]['telegram_state'], 'outcome_unknown')

    def test_disabling_or_disconnect_cancels_queued_delivery(self):
        self.recipient(); notifications.set_telegram_enabled(True); self.create_preparation()
        telegram_integration.disconnect()
        self.assertFalse(notifications.preferences()['telegram_enabled'])
        self.assertEqual(notifications.history()[0]['telegram_state'], 'cancelled')
        with patch.object(telegram_integration, '_call') as send:
            self.assertFalse(notifications.dispatch_one())
            send.assert_not_called()
