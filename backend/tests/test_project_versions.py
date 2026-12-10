import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import channel_registry, persistence, project_versions
from backend.main import app


class ProjectVersionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = patch.object(persistence, 'DATABASE', self.root / 'jobs.sqlite3')
        self.database.start()
        persistence.initialize()
        self.projects = self.root / 'proyectos'
        self.projects.mkdir()
        self.adapter_projects = patch('backend.adapters.projects.PROJECTS', self.projects)
        self.route_projects = patch('backend.routes.api.PROJECTS', self.projects)
        self.adapter_projects.start()
        self.route_projects.start()
        channel_registry.initialize()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.route_projects.stop()
        self.adapter_projects.stop()
        self.database.stop()
        self.temp.cleanup()

    def project(self, name='source', *, pipeline='historical_t2v_v1'):
        path = self.projects / 'colombia_antano' / name
        for folder in ('videos', 'final', 'delivery'):
            (path / folder).mkdir(parents=True, exist_ok=True)
        states = []
        scenes = []
        for scene_id in (1, 2, 3):
            clip = path / 'videos' / f'escena_{scene_id:03d}.mp4'
            clip.write_bytes(f'clip-{scene_id}'.encode())
            states.append({
                'id': scene_id, 'status': 'completed', 'clip': f'videos/escena_{scene_id:03d}.mp4',
                'clip_sha256': hashlib.sha256(clip.read_bytes()).hexdigest(), 'prompt_id': f'prompt-{scene_id}',
                'requested_duration_seconds': 5, 'generated_duration_seconds': 5, 'revision': 1,
            })
            scenes.append({'id': scene_id, 'duration_seconds': 5, 't2v_prompt_en': f'scene {scene_id}',
                           'narration_es': f'narration {scene_id}'})
        (path / 'escenas.json').write_text(json.dumps({'scenes': scenes}), encoding='utf-8')
        (path / 'historia.txt').write_text('Historia del tema', encoding='utf-8')
        (path / 'final' / 'video_narrado_old.mp4').write_bytes(b'old-final')
        (path / 'delivery' / 'manifest.json').write_text('{}', encoding='utf-8')
        metadata = {
            'name': name, 'channel': 'colombia_antano', 'pipeline': pipeline,
            'topic': 'Tema de prueba', 'scene_count': 3, 'duration_per_scene': 5,
            'status': 'completed', 'final_video': 'final/video_narrado_old.mp4',
            'delivery_manifest': 'delivery/manifest.json', 'scenes': states,
        }
        (path / 'proyecto.json').write_text(json.dumps(metadata), encoding='utf-8')
        return path

    def test_prepare_scene_version_copies_and_resets_only_selected_scenes(self):
        source = self.project()
        original = (source / 'proyecto.json').read_text(encoding='utf-8')

        prepared = project_versions.prepare_scene_version('colombia_antano', 'source', [2])

        target = self.projects / 'colombia_antano' / 'source_v2'
        self.assertEqual(prepared['project'], 'source_v2')
        self.assertEqual(prepared['version'], 2)
        self.assertEqual((source / 'proyecto.json').read_text(encoding='utf-8'), original)
        metadata = json.loads((target / 'proyecto.json').read_text(encoding='utf-8'))
        self.assertEqual(metadata['source_project'], 'source')
        self.assertEqual(metadata['version'], 2)
        self.assertEqual(metadata['version_mode'], 'scenes')
        self.assertEqual(metadata['version_scenes'], [2])
        self.assertEqual(metadata['status'], 'version_pending')
        self.assertNotIn('final_video', metadata)
        self.assertEqual([scene['status'] for scene in metadata['scenes']], ['completed', 'pending', 'completed'])
        self.assertEqual(metadata['scenes'][0]['clip'], 'videos/escena_001.mp4')
        self.assertEqual(metadata['scenes'][2]['clip'], 'videos/escena_003.mp4')
        selected = metadata['scenes'][1]
        self.assertEqual(selected['revision'], 2)
        self.assertEqual(selected['clip'], 'videos/escena_002_r02.mp4')
        self.assertEqual(selected['generation_history'][0]['clip'], 'videos/escena_002.mp4')
        self.assertTrue((target / 'videos' / 'escena_002.mp4').is_file())
        self.assertFalse((target / 'videos' / 'escena_002_r02.mp4').exists())
        self.assertTrue((source / 'final' / 'video_narrado_old.mp4').is_file())

        next_prepared = project_versions.prepare_scene_version('colombia_antano', 'source', [1])
        self.assertEqual(next_prepared['project'], 'source_v3')

    def test_endpoint_enqueues_complete_flow_as_a_new_project(self):
        self.project()
        response = self.client.post('/api/projects/version', json={
            'channel': 'colombia_antano', 'project': 'source', 'mode': 'full', 'scenes': []})
        self.assertEqual(response.status_code, 202, response.text)
        job = response.json()
        self.assertEqual(job['kind'], 'new_video')
        self.assertEqual(job['project'], 'source_v2')
        parameters = json.loads(job['parameters'])
        self.assertEqual(parameters['text'], 'Tema de prueba')
        self.assertEqual(parameters['scenes'], 3)
        self.assertEqual(parameters['duration'], 5)
        self.assertFalse((self.projects / 'colombia_antano' / 'source_v2').exists())

    def test_endpoint_enqueues_selected_scene_version_and_rejects_incomplete_scene(self):
        self.project()
        response = self.client.post('/api/projects/version', json={
            'channel': 'colombia_antano', 'project': 'source', 'mode': 'scenes', 'scenes': [2]})
        self.assertEqual(response.status_code, 202, response.text)
        job = response.json()
        self.assertEqual(job['kind'], 'version')
        self.assertEqual(job['project'], 'source_v2')
        parameters = json.loads(job['parameters'])
        self.assertEqual(parameters['source_project'], 'source')
        self.assertEqual(parameters['scenes'], [2])
        target = self.projects / 'colombia_antano' / 'source_v2'
        self.assertTrue(target.is_dir())

        other = self.project('incomplete')
        metadata = json.loads((other / 'proyecto.json').read_text(encoding='utf-8'))
        metadata['scenes'][1]['status'] = 'technical_error'
        (other / 'proyecto.json').write_text(json.dumps(metadata), encoding='utf-8')
        rejected = self.client.post('/api/projects/version', json={
            'channel': 'colombia_antano', 'project': 'incomplete', 'mode': 'scenes', 'scenes': [2]})
        self.assertEqual(rejected.status_code, 422)

    def test_rejects_partial_version_for_non_t2v_pipeline(self):
        self.project('legacy', pipeline='legacy_story_v1')
        response = self.client.post('/api/projects/version', json={
            'channel': 'colombia_antano', 'project': 'legacy', 'mode': 'scenes', 'scenes': [1]})
        self.assertEqual(response.status_code, 422)


if __name__ == '__main__':
    unittest.main()
