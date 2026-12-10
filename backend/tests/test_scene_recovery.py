import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException
from backend import jobs, persistence, recovery


class SceneRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = patch.object(persistence, 'DATABASE', self.root / 'jobs.sqlite3'); self.db.start()
        persistence.initialize()
        self.project = self.root / 'project'; self.project.mkdir()
        self.path = self.project / 'proyecto.json'
        self.original = {'pipeline': 'historical_t2v_v1', 'scenes': [{'id': 1, 'status': 'completed', 'clip': 'videos/escena_001.mp4'}, {'id': 2, 'status': 'technical_error', 'prompt_id': 'old-id', 'error': 'Existing ComfyUI job is not_found; inspect before retrying'}]}
        self.path.write_text(json.dumps(self.original), encoding='utf-8')
        self.job = jobs.create('recovery', 'colombia_antano', 'sample'); jobs.update(self.job['id'], 'failed'); self.job = jobs.get(self.job['id'])
        self.project_patch = patch.object(recovery, 'project_path', return_value=self.project); self.project_patch.start()
        self.lock = patch.object(recovery, 'gpu_lock', return_value=nullcontext()); self.lock.start()
    def tearDown(self):
        self.lock.stop(); self.project_patch.stop(); self.db.stop(); self.temp.cleanup()
    def responses(self, history=None, queue=None):
        h = Mock(); h.json.return_value = history if history is not None else {}
        q = Mock(); q.json.return_value = queue if queue is not None else {'queue_running': [], 'queue_pending': []}
        return [h, q]
    def test_confirmed_retry_preserves_evidence_and_never_submits(self):
        with patch.object(recovery.requests, 'get', side_effect=self.responses()) as get:
            self.assertTrue(recovery.prepare_retry(self.job, 2, True)['prepared'])
        self.assertEqual(get.call_count, 2)
        data = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(data['scenes'][0], self.original['scenes'][0])
        self.assertEqual(data['scenes'][1]['status'], 'pending')
        self.assertEqual(data['scenes'][1]['generation_history'][0]['prompt_id'], 'old-id')
        backup = next((self.project / 'recovery_backups').iterdir())
        self.assertEqual(json.loads(backup.read_text(encoding='utf-8')), self.original)
    def test_project_resolution_does_not_reenter_registry_under_write_lock(self):
        # Simulate the registry opening its own write transaction when resolving
        # a project; re-resolving inside prepare_retry would block or fail.
        def resolve(*_args):
            with persistence.connect() as db:
                db.execute('BEGIN IMMEDIATE')
            return self.project
        with patch.object(recovery, 'project_path', side_effect=resolve) as resolve_path, patch.object(recovery.requests, 'get', side_effect=self.responses()):
            self.assertTrue(recovery.prepare_retry(self.job, 2, True)['prepared'])
        self.assertEqual(resolve_path.call_count, 1)
    def test_rejects_without_confirmation_or_when_history_queue_or_job_active(self):
        with self.assertRaises(HTTPException): recovery.prepare_retry(self.job, 2, False)
        for history, queue in [({'old-id': {}}, None), ({}, {'queue_running': [[0, 'other']], 'queue_pending': []}), ({}, {})]:
            with patch.object(recovery.requests, 'get', side_effect=self.responses(history, queue)):
                with self.assertRaises(HTTPException): recovery.prepare_retry(self.job, 2, True)
        jobs.create('recovery', 'colombia_antano', 'sample')
        with self.assertRaises(HTTPException): recovery.prepare_retry(self.job, 2, True)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), self.original)
    def test_summary_exposes_only_public_recovery_facts(self):
        audio = self.project / 'audio'; audio.mkdir()
        (audio / 'recovery.json').write_text(json.dumps({
            'status': 'timing_error', 'scene_id': 2, 'duration': 9.2, 'available': 6.4,
            'narration_sha256': 'private', 'settings': {'token': 'private'}}), encoding='utf-8')
        backups = self.project / 'recovery_backups'; backups.mkdir()
        (backups / 'before.json').write_text('{}', encoding='utf-8')
        result = recovery.summary(self.job)
        self.assertEqual(result['audio'], {'status': 'timing_error', 'scene_id': 2, 'duration': 9.2, 'available': 6.4})
        self.assertEqual(result['recovery_backups'], 1)
        self.assertNotIn('private', json.dumps(result))
    def test_existing_clip_prevents_retry(self):
        (self.project / 'videos').mkdir(); (self.project / 'videos' / 'escena_002.mp4').write_bytes(b'existing')
        with self.assertRaises(HTTPException): recovery.prepare_retry(self.job, 2, True)

if __name__ == '__main__': unittest.main()
