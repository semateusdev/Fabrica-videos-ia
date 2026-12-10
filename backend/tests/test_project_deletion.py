import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import persistence
from backend.main import app


class ProjectDeletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = patch.object(persistence, 'DATABASE', Path(self.temp.name) / 'jobs.sqlite3')
        self.database.start()
        persistence.initialize()
        self.projects = Path(self.temp.name) / 'proyectos'
        self.projects.mkdir()
        self.recycled = Path(self.temp.name) / 'recycled'
        self.recycled.mkdir()
        self.adapter_projects = patch('backend.adapters.projects.PROJECTS', self.projects)
        self.route_projects = patch('backend.routes.api.PROJECTS', self.projects)
        self.adapter_projects.start()
        self.route_projects.start()
        self.recycle = patch('backend.routes.api.send_to_recycle_bin', side_effect=self.send_to_recycle_bin).start()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.recycle.stop()
        self.route_projects.stop()
        self.adapter_projects.stop()
        self.database.stop()
        self.temp.cleanup()

    def send_to_recycle_bin(self, path):
        path.rename(self.recycled / f'{path.parent.name}-{path.name}')

    def project(self, name):
        path = self.projects / 'timo' / name
        path.mkdir(parents=True)
        (path / 'proyecto.json').write_text(json.dumps({'name': name}), encoding='utf-8')
        (path / 'final').mkdir()
        (path / 'final' / 'video.mp4').write_bytes(b'media')
        return path

    def job(self, project, state, pid=None):
        with persistence.connect() as db:
            db.execute(
                'INSERT INTO jobs(id,channel,project,kind,state,created_at,updated_at,pid) VALUES(?,?,?,?,?,?,?,?)',
                (f'{project}-{state}', 'timo', project, 'new_video', state,
                 '2026-12-09T00:00:00+00:00', '2026-12-09T00:00:00+00:00', pid)
            )

    def test_moves_projects_to_windows_recycle_bin_and_blocks_active_jobs(self):
        removable = self.project('removable')
        running = self.project('running')
        interrupted = self.project('interrupted')
        self.job('running', 'running')
        self.job('interrupted', 'interrupted')

        response = self.client.post('/api/projects/delete', json={'projects': [
            {'channel': 'timo', 'project': 'removable'},
            {'channel': 'timo', 'project': 'running'},
            {'channel': 'timo', 'project': 'interrupted'},
            {'channel': 'timo', 'project': 'missing'},
        ]})

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['deleted'], [
            {'channel': 'timo', 'project': 'removable'},
            {'channel': 'timo', 'project': 'interrupted'},
        ])
        self.assertEqual(result['failed'], [
            {'channel': 'timo', 'project': 'running', 'reason': 'active_job'},
            {'channel': 'timo', 'project': 'missing', 'reason': 'not_found'},
        ])
        self.assertFalse(removable.exists())
        self.assertFalse(interrupted.exists())
        self.assertTrue(running.exists())
        self.assertEqual(self.recycle.call_count, 2)
        archived = list(self.recycled.iterdir())
        self.assertEqual(len(archived), 2)
        for folder in archived:
            self.assertTrue((folder / 'proyecto.json').is_file())
            self.assertTrue((folder / 'final' / 'video.mp4').is_file())
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE project='running'").fetchone()['state'], 'running')
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE project='interrupted'").fetchone()['state'], 'interrupted')

    def test_rejects_invalid_project_names(self):
        response = self.client.post('/api/projects/delete', json={'projects': [{'channel': 'timo', 'project': '../escape'}]})
        self.assertEqual(response.status_code, 422)


if __name__ == '__main__':
    unittest.main()
