import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient
from backend import credential_vault, persistence, telegram_integration as telegram
from backend.main import app


@unittest.skipUnless(os.name == 'nt', 'Windows DPAPI is required')
class TelegramIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = persistence.DATABASE
        persistence.DATABASE = Path(self.temp.name) / 'jobs.sqlite3'
        self.client = TestClient(app)
        self.token = '123456:' + 'A' * 30
        self.bot = {'id': 123456, 'is_bot': True, 'username': 'sample_bot', 'first_name': 'Sample'}

    def tearDown(self):
        persistence.DATABASE = self.original
        self.temp.cleanup()

    def test_dpapi_roundtrip_and_pairing_requires_confirmation(self):
        encrypted = credential_vault.protect(self.token)
        self.assertNotIn(self.token.encode(), encrypted)
        self.assertEqual(credential_vault.unprotect(encrypted), self.token)
        with patch.object(telegram, '_call', return_value=self.bot):
            response = self.client.put('/api/integrations/telegram/credential', json={'token': self.token})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.token, response.text)
        self.assertFalse(response.json()['recipient_verified'])
        with persistence.connect() as db:
            stored = bytes(db.execute('SELECT token_cipher FROM telegram_integration').fetchone()[0])
        self.assertNotIn(self.token.encode(), stored)
        self.assertEqual(self.client.post('/api/integrations/telegram/test-message').status_code, 400)
        pairing = self.client.post('/api/integrations/telegram/pairing').json()
        updates = [{'message': {'chat': {'id': 44, 'type': 'private', 'first_name': 'Recipient'},
                                'from': {'id': 44}, 'text': '/start ' + pairing['code']}},
                   {'message': {'chat': {'id': 77, 'type': 'private'}, 'from': {'id': 77}, 'text': '/start'}}]
        with patch.object(telegram, '_call', return_value=updates):
            candidate = self.client.post('/api/integrations/telegram/discover').json()
        self.assertEqual(candidate['candidate']['id'], '44')
        self.assertFalse(self.client.get('/api/integrations/telegram').json()['recipient_verified'])
        self.assertEqual(self.client.post('/api/integrations/telegram/confirm', json={'chat_id':'77'}).status_code, 400)
        self.assertTrue(self.client.post('/api/integrations/telegram/confirm', json={'chat_id':'44'}).json()['recipient_verified'])
        with patch.object(telegram, '_call', return_value={'message_id':1}) as call:
            self.assertTrue(self.client.post('/api/integrations/telegram/test-message').json()['sent'])
            self.assertEqual(call.call_args.args[2]['chat_id'], '44')
        with patch.object(telegram, '_call', return_value=self.bot):
            self.client.put('/api/integrations/telegram/credential', json={'token': self.token})
        self.assertFalse(self.client.get('/api/integrations/telegram').json()['recipient_verified'])

    def test_ambiguous_and_group_updates_are_not_authorized(self):
        with patch.object(telegram, '_call', return_value=self.bot): telegram.configure(self.token)
        code = telegram.begin_pairing()['code']
        updates = [{'message':{'chat':{'id':n, 'type':'private'}, 'from':{'id':n}, 'text':'/start ' + code}} for n in (10, 11)]
        updates.append({'message':{'chat':{'id':-100, 'type':'group'}, 'from':{'id':10}, 'text':'/start ' + code}})
        with patch.object(telegram, '_call', return_value=updates):
            self.assertTrue(telegram.discover()['ambiguous'])
        with self.assertRaises(telegram.IntegrationError): telegram.confirm('10')

    def test_network_exception_never_exposes_token(self):
        with patch('requests.post', side_effect=requests.ConnectionError('https://api.telegram.org/bot' + self.token)):
            response = self.client.put('/api/integrations/telegram/credential', json={'token': self.token})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(self.token, response.text)
        self.assertFalse(self.client.get('/api/integrations/telegram').json()['configured'])
