import os
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from backend import channel_registry, credential_vault, persistence, publication_center, publishing, telegram_publication
from backend.events import now


@unittest.skipUnless(os.name == 'nt', 'Windows DPAPI is required')
class TelegramPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        persistence.initialize()
        self.projects = Path(self.temp.name) / 'projects'
        root = self.projects / 'sample' / 'video'
        (root / 'final').mkdir(parents=True)
        (root / 'proyecto.json').write_text(json.dumps({'name': 'Video listo', 'status': 'completed'}), encoding='utf-8')
        (root / 'final' / 'video.mp4').write_bytes(b'video')
        self.patches = [patch('backend.publication_center.PROJECTS', self.projects), patch('backend.adapters.projects.PROJECTS', self.projects),
                        patch.object(credential_vault, 'protect', side_effect=lambda value: ('enc:' + value).encode()),
                        patch.object(credential_vault, 'unprotect', side_effect=lambda value: bytes(value).decode().removeprefix('enc:'))]
        for item in self.patches:
            item.start()
        channel_registry.create(channel_registry.ChannelCreate(id='sample', name='Canal', strategy='direct_t2v'))
        from backend import youtube_auth
        youtube_auth.initialize()
        with persistence.connect() as db:
            db.execute('INSERT OR REPLACE INTO youtube_app VALUES(1,1,?,?,?)', (b'id', b'secret', '2026-01-01'))
            db.execute('INSERT OR REPLACE INTO youtube_accounts VALUES(?,?,?,?,?,?,?)', ('UC1', 'Canal', 1, b'encrypted', json.dumps([youtube_auth.READ_SCOPE, youtube_auth.UPLOAD_SCOPE]), 'connected', '2026-01-01'))
        values = {name: publishing.PlatformSettings() for name in ('youtube', 'facebook', 'tiktok')}
        values['youtube'] = publishing.PlatformSettings(enabled=True, account_id='UC1')
        publishing.save_settings('sample', publishing.PublishingSettings(enabled=True, platforms=values), 0)
        telegram_publication.initialize()
        with persistence.connect() as db:
            db.execute('''INSERT OR REPLACE INTO telegram_integration(singleton,token_cipher,bot_id,bot_name,username,verified_chat_id,verified_chat_name,pairing_digest,pairing_expires,candidate_chat_id,candidate_chat_name,updated_at)
                VALUES(1,?, '1','Bot','bot','44','Recipient',NULL,NULL,NULL,NULL,?)''', (credential_vault.protect('123456:' + 'A' * 30), now()))
            db.execute('UPDATE notification_preferences SET telegram_enabled=1 WHERE singleton=1')

    def tearDown(self):
        import gc
        gc.collect()
        for item in self.patches:
            item.stop()
        persistence.DATABASE = self.original
        self.temp.cleanup()

    def proposal(self):
        item = publication_center.prepare('sample', 'video', ['youtube'])[0]
        with persistence.connect() as db:
            db.execute("UPDATE publications SET analysis_state='done' WHERE id=?", (item['id'],))
        with patch('backend.telegram_integration._call', return_value={'message_id': 7}):
            result = telegram_publication.propose_video('sample', 'video')
        return item, result

    def callback(self, data, user=44, chat=44, name='cb'):
        return {'callback_query': {'id': name, 'from': {'id': user}, 'data': data, 'message': {'chat': {'id': chat}}}}

    def test_unauthorized_user_cannot_authorize(self):
        item, result = self.proposal()
        with patch('backend.telegram_integration._call') as call:
            telegram_publication.handle_callback(self.callback('auth:' + result['token'], user=99, chat=99))
        self.assertFalse(publication_center.verify_authorization(item['id']))
        self.assertTrue(any('answerCallbackQuery' == c.args[1] for c in call.call_args_list))

    def test_stale_and_replayed_callbacks_are_rejected(self):
        item, result = self.proposal()
        with persistence.connect() as db:
            db.execute("UPDATE telegram_proposals SET expires_at=? WHERE id=?", ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), result['token']))
        with patch('backend.telegram_integration._call'):
            telegram_publication.handle_callback(self.callback('auth:' + result['token']))
        self.assertFalse(publication_center.verify_authorization(item['id']))

    def test_duplicate_click_is_idempotent(self):
        item, result = self.proposal()
        calls = []
        with patch('backend.telegram_integration._call') as call:
            def answer(*args, **kwargs):
                calls.append(args[1] if len(args) > 1 else kwargs.get('method'))
                return {}
            call.side_effect = answer
            telegram_publication.handle_callback(self.callback('auth:' + result['token'], name='same-auth'))
            telegram_publication.handle_callback(self.callback('do:' + result['token'] + ':auth', name='same'))
            telegram_publication.handle_callback(self.callback('do:' + result['token'] + ':auth', name='same'))
        auths = persistence.connect().execute('SELECT count(*) FROM publication_authorizations').fetchone()[0]
        self.assertEqual(auths, 1)

    def test_confirmation_creates_authorized_scheduled_record(self):
        item, result = self.proposal()
        with patch('backend.telegram_integration._call', return_value={}):
            telegram_publication.handle_callback(self.callback('auth:' + result['token'], name='confirm-a'))
            telegram_publication.handle_callback(self.callback('do:' + result['token'] + ':auth', name='confirm-1'))
        updated = publication_center._publication(item['id'])
        self.assertTrue(updated['authorized'])
        self.assertIn(updated['state'], ('scheduled_local', 'awaiting_authorization'))
