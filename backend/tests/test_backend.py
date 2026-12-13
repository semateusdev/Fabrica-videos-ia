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
    def test_comfy_start_endpoint_reports_state_without_submitting_job(self):
        from backend import comfy_start
        with patch.object(comfy_start, 'start', return_value='starting') as start:
            self.assertEqual(self.client.post('/api/services/comfyui/start').json(), {'status':'starting'})
            start.assert_called_once_with()
        with patch.object(comfy_start, 'start', side_effect=RuntimeError('No disponible')):
            response = self.client.post('/api/services/comfyui/start')
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()['detail'], 'No disponible')
        with patch.object(comfy_start, 'available', return_value=True), patch.object(comfy_start.subprocess, 'Popen') as launch:
            self.assertEqual(comfy_start.start(), 'available')
            launch.assert_not_called()
    def test_duplicate_cancel_and_recovery(self):
        first = jobs.create('audio', 'timo', 'sample')
        with self.assertRaises(Exception): jobs.create('video', 'timo', 'sample')
        self.assertEqual(jobs.cancel(first['id'])['state'], 'cancelled')
        second = jobs.create('audio', 'timo', 'sample')
        jobs.update(second['id'], 'interrupted')
        with self.assertRaises(Exception): jobs.create('recovery', 'timo', 'sample')
        self.assertTrue(jobs.acknowledge(second['id']))
        self.assertEqual(jobs.create('recovery', 'timo', 'sample')['state'], 'queued')
    def test_restart_adopts_live_worker_instead_of_interrupting(self):
        job = jobs.create('new_video', 'colombia_antano', 'adopted_live_worker')
        jobs.update(job['id'], 'running', pid=987654)
        with patch('backend.jobs.pid_alive', return_value=True), patch('backend.jobs.threading.Thread') as thread:
            manager = jobs.Manager()
            manager.start()
        self.assertEqual(jobs.get(job['id'])['state'], 'running')
        self.assertEqual(jobs.get(job['id'])['pid'], 987654)
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()

    def test_restart_interrupts_job_when_worker_is_not_alive(self):
        job = jobs.create('new_video', 'colombia_antano', 'adopted_dead_worker')
        jobs.update(job['id'], 'running', pid=987654)
        with patch('backend.jobs.pid_alive', return_value=False), patch('backend.jobs.threading.Thread'):
            jobs.Manager().start()
        self.assertEqual(jobs.get(job['id'])['state'], 'interrupted')

    def test_recovery_recreates_missing_new_video_project_without_manifest(self):
        import json
        from backend import channel_registry
        channel_registry.initialize()
        project = 'recover_missing_project'
        snapshot = {'id':'colombia_antano', 'name':'Colombia de anta\u00f1o', 'revision':7, 'strategy':'direct_t2v'}
        original = jobs.create('new_video', 'colombia_antano', project,
                               parameters={'text':'Tema recuperable', 'scenes':3, 'duration':5,
                                           'channel_snapshot':snapshot})
        jobs.update(original['id'], 'failed', 'Interrupted; explicit recovery may be requested')
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            response = self.client.post('/api/jobs/recovery',
                                        json={'channel':'colombia_antano', 'project':project})
        self.assertEqual(response.status_code, 202)
        result = response.json()
        self.assertEqual(result['kind'], 'new_video')
        self.assertEqual(result['state'], 'queued')
        params = json.loads(jobs.get(result['id'])['parameters'])
        self.assertEqual(params['text'], 'Tema recuperable')
        self.assertEqual(params['scenes'], 3)
        self.assertEqual(params['duration'], 5)
        self.assertEqual(params['channel_snapshot'], snapshot)
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            duplicate = self.client.post('/api/jobs/recovery',
                                         json={'channel':'colombia_antano', 'project':project})
        self.assertEqual(duplicate.status_code, 409)

    def test_recovery_without_source_parameters_is_explained(self):
        original = jobs.create('new_video', 'colombia_antano', 'recover_without_parameters')
        jobs.update(original['id'], 'failed', 'Interrupted')
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            response = self.client.post('/api/jobs/recovery',
                                        json={'channel':'colombia_antano', 'project':'recover_without_parameters'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('no conserva', response.json()['detail'])

    def test_recovery_prefers_existing_project_manifest(self):
        import json
        from backend import channel_registry
        channel_registry.initialize()
        root = Path(self.temp.name)
        project = root / 'colombia_antano' / 'existing_project'
        project.mkdir(parents=True)
        original_snapshot = {'id':'colombia_antano', 'name':'Colombia de anta\u00f1o', 'revision':1}
        (project / 'proyecto.json').write_text(json.dumps({'channel_snapshot':original_snapshot}), encoding='utf-8')
        with patch('backend.routes.api.PROJECTS', root), patch('backend.adapters.projects.PROJECTS', root):
            response = self.client.post('/api/jobs/recovery',
                                        json={'channel':'colombia_antano', 'project':'existing_project'})
        self.assertEqual(response.status_code, 202)
        result = response.json()
        self.assertEqual(result['kind'], 'recovery')
        params = json.loads(jobs.get(result['id'])['parameters'])
        self.assertEqual(params['project_channel_snapshot'], original_snapshot)
        self.assertEqual(params['channel_snapshot']['id'], 'colombia_antano')

    def test_restart_auto_recovers_orphan_new_video_once(self):
        import json
        from backend import channel_registry, persistence
        channel_registry.initialize()
        snapshot = {'id':'colombia_antano', 'name':'Colombia de anta\u00f1o', 'revision':7, 'strategy':'direct_t2v'}
        original = jobs.create('new_video', 'colombia_antano', 'auto_orphan',
                               parameters={'text':'Tema hu\u00e9rfano', 'scenes':2, 'duration':5,
                                           'channel_snapshot':snapshot})
        jobs.update(original['id'], 'failed', 'Interrupted; explicit recovery may be requested')
        with patch('backend.jobs.PROJECTS', Path(self.temp.name)), patch('backend.jobs.threading.Thread'):
            jobs.Manager().start()
        with persistence.connect() as db:
            recovered = db.execute('SELECT * FROM jobs WHERE project=? AND id!=?',
                                   ('auto_orphan', original['id'])).fetchall()
        self.assertEqual(len(recovered), 1)
        params = json.loads(recovered[0]['parameters'])
        self.assertEqual(params['text'], 'Tema hu\u00e9rfano')
        self.assertEqual(params['auto_recovery']['source_job'], original['id'])
        self.assertTrue(json.loads(jobs.get(original['id'])['parameters'])['auto_recovery_attempted'])
        with patch('backend.jobs.PROJECTS', Path(self.temp.name)), patch('backend.jobs.threading.Thread'):
            jobs.Manager().start()
        with persistence.connect() as db:
            recovered = db.execute('SELECT id FROM jobs WHERE project=? AND id!=?',
                                   ('auto_orphan', original['id'])).fetchall()
        self.assertEqual(len(recovered), 1)

    def test_restart_does_not_replay_old_orphan(self):
        from backend import channel_registry, persistence
        channel_registry.initialize()
        snapshot = {'id':'colombia_antano', 'name':'Colombia de anta\u00f1o', 'revision':7, 'strategy':'direct_t2v'}
        original = jobs.create('new_video', 'colombia_antano', 'old_orphan',
                               parameters={'text':'Tema antiguo', 'scenes':2, 'duration':5,
                                           'channel_snapshot':snapshot})
        jobs.update(original['id'], 'failed', 'Interrupted; explicit recovery may be requested')
        with persistence.connect() as db:
            db.execute("UPDATE jobs SET created_at='2020-01-01T00:00:00+00:00' WHERE id=?", (original['id'],))
        with patch('backend.jobs.PROJECTS', Path(self.temp.name)), patch('backend.jobs.threading.Thread'):
            jobs.Manager().start()
        with persistence.connect() as db:
            count = db.execute('SELECT COUNT(*) FROM jobs WHERE project=?', ('old_orphan',)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_restart_preserves_queued_jobs(self):
        job = jobs.create('new_video', 'colombia_antano', 'queued_survives')
        with patch('backend.jobs.threading.Thread'):
            jobs.Manager().start()
        self.assertEqual(jobs.get(job['id'])['state'], 'queued')

    def test_restart_requeues_interrupted_orphan_without_project(self):
        import json
        from backend import channel_registry, persistence
        channel_registry.initialize()
        snapshot = {'id':'colombia_antano', 'name':'Colombia de anta\u00f1o', 'revision':7, 'strategy':'direct_t2v'}
        original = jobs.create('new_video', 'colombia_antano', 'interrupted_orphan',
                               parameters={'text':'Tema interrumpido', 'scenes':2, 'duration':5,
                                           'channel_snapshot':snapshot,
                                           'auto_recovery':{'source_job':'old', 'attempt':1}})
        jobs.update(original['id'], 'running')
        jobs.update(original['id'], 'interrupted')
        with patch('backend.jobs.PROJECTS', Path(self.temp.name)), patch('backend.jobs.threading.Thread'):
            jobs.Manager().start()
        with persistence.connect() as db:
            recovered = db.execute('SELECT * FROM jobs WHERE project=? AND id!=?',
                                   ('interrupted_orphan', original['id'])).fetchall()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]['state'], 'queued')

    def test_media_escape(self):
        from backend.adapters.projects import media_path
        with self.assertRaises(Exception): media_path(Path(self.temp.name), '../secret.mp4')
    def test_usage_analytics_preserves_uncertainty_and_counts_observed_transitions(self):
        import json
        import sqlite3
        from contextlib import closing
        from backend.analytics import summary
        from backend.events import emit
        root = Path(self.temp.name)
        ledger = root / 'ledger.sqlite3'
        with closing(sqlite3.connect(ledger)) as db:
            db.execute('CREATE TABLE calls(project TEXT, day TEXT, amount REAL, state TEXT)')
            db.executemany('INSERT INTO calls VALUES(?,?,?,?)', [
                (str(root / 'projects' / 'c' / 'one'), '2026-12-01', .2, 'settled'),
                (str(root / 'projects' / 'c' / 'one'), '2026-12-01', .5, 'pending'),
                (str(root / 'private' / 'other'), '2026-12-02', .1, 'settled')])
            db.commit()
        job = jobs.create('video', 'timo', 'example')
        emit(job['id'], 'scene_progress', {'scenes':[{'id':1,'status':'completed'}, {'id':2,'status':'pending'}]})
        emit(job['id'], 'scene_progress', {'scenes':[{'id':1,'status':'completed'}, {'id':2,'status':'completed'}]})
        emit(job['id'], 'scene_progress', {'scenes':[{'id':2,'status':'completed'}]})
        result = summary(ledger, root / 'projects')
        self.assertEqual(result['projects'][0], {'channel':'c', 'project':'one', 'amount_usd':.2})
        self.assertEqual(result['projects'][1], {'channel':None, 'project':None, 'amount_usd':.1})
        self.assertEqual(result['days'][0]['amount_usd'], .2)
        self.assertEqual(sum(x['count'] for x in result['scene_days']), 1)
        self.assertNotIn(str(root), json.dumps(result))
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

    def test_creative_validation_error_is_explained(self):
        from backend.worker import safe_error
        message = safe_error(ValueError('La validación visual de Colombia falló: la escena 1 no incluye una época o periodo explícito'))
        self.assertIn('plan creativo', message)
        self.assertIn('escena 1', message)
        self.assertIn('No se generó ningún video', message)
        self.assertIn('cantidad de escenas', safe_error(ValueError('Creative plan has incorrect scene count or IDs')))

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
    def test_recovery_failure_records_original_job_after_cli_changes_argv(self):
        import sys
        import requests
        from backend import worker
        job = jobs.create('recovery', 'colombia_antano', 'sample')
        jobs.update(job['id'], 'running')
        request = requests.Request('GET', 'http://127.0.0.1:8188/queue').prepare()
        def fail_after_cli_changes_argv(_job_id):
            sys.argv = ['fabrica.py', '--reanudar', 'private-path']
            raise requests.exceptions.ConnectionError('secret-token', request=request)
        with patch.object(sys, 'argv', ['worker', job['id']]), patch.object(worker, 'main', side_effect=fail_after_cli_changes_argv):
            with self.assertRaises(SystemExit): worker.run_job(job['id'])
        saved = jobs.get(job['id'])
        self.assertEqual(saved['state'], 'failed')
        self.assertIn('ComfyUI', saved['error'])
        self.assertNotIn('secret-token', saved['error'])
        from backend.events import after
        self.assertTrue(any(e['type'] == 'error' and 'ComfyUI' in e['data']['message'] for e in after(job['id'], 0)))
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
