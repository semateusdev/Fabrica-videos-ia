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
    def test_auto_postproduction_uses_safe_profile_and_honors_cancellation(self):
        import json
        from unittest.mock import Mock
        from backend import worker
        root = Path(self.temp.name)
        project = root / 'project'; (project / 'final').mkdir(parents=True)
        source = project / 'final' / 'narrated.mp4'; source.write_bytes(b'video')
        (project / 'proyecto.json').write_text(json.dumps({'final_video':'final/narrated.mp4'}), encoding='utf-8')
        (root / 'branding').mkdir()
        (root / 'branding' / 'colombia_auto_postproduction.json').write_text(json.dumps({'colombia_antano':{'branding':'brand.png','subtitles':True}}), encoding='utf-8')
        job = jobs.create('new_video','colombia_antano','sample'); jobs.update(job['id'],'running')
        with patch.object(worker, 'ROOT', root), patch.object(worker, 'project_path', return_value=project), patch('postproduction.export') as export:
            worker.finish_colombia(job['id'], job)
            self.assertEqual(export.call_args.args[1], source.resolve())
            self.assertNotIn('remove_top_label', export.call_args.args[3])
            jobs.cancel(job['id'])
            worker.finish_colombia(job['id'], job)
            self.assertEqual(export.call_count, 1)
            self.assertEqual(jobs.get(job['id'])['state'], 'cancelled')
    def test_sanitized_network_error(self):
        import requests
        from backend.worker import safe_error
        self.assertIn('servicio externo', safe_error(TimeoutError('secret-token')))
        self.assertNotIn('secret-token', safe_error(TimeoutError('secret-token')))
        request = requests.Request('GET', 'http://127.0.0.1:8188/queue').prepare()
        error = requests.exceptions.ConnectionError('secret-token', request=request)
        self.assertIn('ComfyUI', safe_error(error))
        self.assertNotIn('secret-token', safe_error(error))
        other = requests.exceptions.ConnectionError('secret-token')
        self.assertIn('servicio', safe_error(other))
        self.assertNotIn('secret-token', safe_error(other))
    def test_branding_crop_only_for_matching_historical_master(self):
        import json
        from backend.adapters.runner import branding_config
        project = Path(self.temp.name) / 'plazas_50'; (project / 'final').mkdir(parents=True)
        source = project / 'final' / 'audio.mp4'
        source.with_suffix('.audio.json').write_text(json.dumps({'fingerprint':{'base_sha256':'original'}}),encoding='utf-8')
        assembly = project / 'final' / 'video_final_reconstruccion.assembly.json'
        assembly.write_text(json.dumps({'presentation_policy':'disclosure_mute_v1','final_sha256':'original'}),encoding='utf-8')
        self.assertEqual(branding_config(project, source).name, 'colombia_postproduction.json')
        assembly.write_text(json.dumps({'presentation_policy':'plain_mute_v1','final_sha256':'original'}),encoding='utf-8')
        self.assertEqual(branding_config(project, source).name, 'colombia_auto_postproduction.json')

if __name__ == '__main__': unittest.main()
