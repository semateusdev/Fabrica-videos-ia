import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import project_manager
import recuperar_generacion
import workflow_selector


class ExistingBehaviorTests(unittest.TestCase):
    def test_project_creation_and_duplicate_guard(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(project_manager, 'PROJECTS_DIR', Path(folder)):
            project = project_manager.create_project('colombia_antano', 'Test project', 'TEST story')
            self.assertEqual(json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))['channel'], 'colombia_antano')
            with self.assertRaises(FileExistsError):
                project_manager.create_project('colombia_antano', 'Test project', 'TEST story')

    def test_reference_routes_to_i2v(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            (project / 'imagenes').mkdir()
            (project / 'imagenes' / 'test.png').write_bytes(b'TEST')
            with patch.object(workflow_selector, 'upload_reference_image', return_value='test.png'):
                workflow, mode = workflow_selector.prepare_scene_workflow({'id': 1, 'reference_image': 'test.png', 'prompt': 'TEST', 'duration_seconds': 10}, project, '')
            self.assertEqual(mode, 'I2V')
            self.assertEqual(workflow['114']['inputs']['image'], 'test.png')

    def test_missing_reference_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                workflow_selector.prepare_scene_workflow({'id': 1, 'reference_image': 'missing.png'}, folder, '')

    def test_recovery_not_found(self):
        class Response:
            def raise_for_status(self): pass
            def json(self): return {}
        with patch.object(recuperar_generacion.requests, 'get', return_value=Response()):
            self.assertEqual(recuperar_generacion.check_generation('test'), ('not_found', None))


if __name__ == '__main__':
    unittest.main()
