import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import jobs, persistence
from backend.main import app

class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = patch.object(persistence, 'DATABASE', Path(self.temp.name) / 'jobs.sqlite3'); self.db.start()
        persistence.initialize()
        self.client = TestClient(app)
    def tearDown(self): self.db.stop(); self.temp.cleanup()
    def test_invalid_and_origin(self):
        self.assertEqual(self.client.post('/api/jobs/video', json={'channel':'timo','project':'../x'}).status_code, 422)
        self.assertEqual(self.client.get('/api/health', headers={'Origin':'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.get('/api/projects/timo/piloto_integral_001/media/../../../../.env').status_code, 404)
    def test_duplicate_cancel_and_recovery(self):
        first = jobs.create('audio', 'timo', 'sample')
        with self.assertRaises(Exception): jobs.create('video', 'timo', 'sample')
        self.assertEqual(jobs.cancel(first['id'])['state'], 'cancelled')
        second = jobs.create('audio', 'timo', 'sample')
        jobs.update(second['id'], 'interrupted')
        with self.assertRaises(Exception): jobs.create('recovery', 'timo', 'sample')
        self.assertTrue(jobs.acknowledge(second['id']))
        self.assertEqual(jobs.create('recovery', 'timo', 'sample')['state'], 'queued')
    def test_media_escape(self):
        from backend.adapters.projects import media_path
        with self.assertRaises(Exception): media_path(Path(self.temp.name), '../secret.mp4')
    def test_new_video_validation_and_duplicate(self):
        request = {'channel':'colombia_antano', 'project':'test_api_unique_project', 'text':'Tema de prueba', 'scenes':3, 'duration':5}
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            result = self.client.post('/api/jobs/new-video', json=request)
            self.assertEqual(result.status_code, 202)
            self.assertEqual(result.json()['state'], 'queued')
            self.assertEqual(self.client.post('/api/jobs/new-video', json=request).status_code, 409)
            for name in ('../escape', 'Invalid-Name', '_bad'):
                self.assertEqual(self.client.post('/api/jobs/new-video', json={**request, 'project':name}).status_code, 422)

if __name__ == '__main__': unittest.main()
