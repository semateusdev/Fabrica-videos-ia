import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.adapters import projects as adapter


class ProjectTimingTests(unittest.TestCase):
    def _write(self, root, scenes, metadata):
        project = root / 'colombia_antano' / 'prueba'
        (project / 'videos').mkdir(parents=True)
        (project / 'escenas.json').write_text(json.dumps({'scenes': scenes}), encoding='utf-8')
        (project / 'proyecto.json').write_text(json.dumps(metadata), encoding='utf-8')
        for scene in scenes:
            (project / 'videos' / f"escena_{scene['id']:03d}.mp4").write_bytes(b'x')
        return project

    def test_measured_scene_times_are_exposed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scenes = [{'id': 1, 'duration_seconds': 6}, {'id': 2, 'duration_seconds': 6}]
            metadata = {'name': 'Prueba', 'channel': 'colombia_antano', 'status': 'completed',
                        'created_at': '2026-12-09T00:00:00+00:00', 'scenes': [
                            {'id': 1, 'status': 'completed', 'clip': 'videos/escena_001.mp4',
                             'submitted_at': '2026-12-09T00:00:00+00:00',
                             'completed_at': '2026-12-09T00:01:00+00:00', 'generation_seconds': 60},
                            {'id': 2, 'status': 'completed', 'clip': 'videos/escena_002.mp4',
                             'submitted_at': '2026-12-09T00:01:00+00:00', 'duration_minutes': 1.5},
                        ]}
            self._write(root, scenes, metadata)
            with patch.object(adapter, 'PROJECTS', root):
                detail = adapter.details('colombia_antano', 'prueba')
            self.assertEqual([s['generation_seconds'] for s in detail['scenes']], [60, 90])
            self.assertFalse(any(s.get('generation_time_estimated') for s in detail['scenes']))
            self.assertEqual(detail['total_generation_seconds'], 150)
            self.assertEqual(detail['timed_scene_count'], 2)

    def test_missing_timestamps_are_estimated_and_marked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scenes = [{'id': 1, 'duration_seconds': 6}, {'id': 2, 'duration_seconds': 6}]
            metadata = {'name': 'Prueba', 'channel': 'colombia_antano', 'status': 'clips_completed', 'scenes': [
                {'id': 1, 'status': 'completed', 'clip': 'videos/escena_001.mp4',
                 'submitted_at': '2026-12-09T00:00:00+00:00'},
                {'id': 2, 'status': 'completed', 'clip': 'videos/escena_002.mp4',
                 'submitted_at': '2026-12-09T00:02:00+00:00'},
            ]}
            project = self._write(root, scenes, metadata)
            modified = datetime(2026, 12, 9, 0, 3, tzinfo=timezone.utc).timestamp()
            os.utime(project / 'videos' / 'escena_002.mp4', (modified, modified))
            with patch.object(adapter, 'PROJECTS', root):
                detail = adapter.details('colombia_antano', 'prueba')
            self.assertEqual([s['generation_seconds'] for s in detail['scenes']], [120, 60])
            self.assertTrue(all(s.get('generation_time_estimated') for s in detail['scenes']))
            self.assertTrue(detail['generation_time_estimated'])


if __name__ == '__main__':
    unittest.main()
