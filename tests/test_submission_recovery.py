import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import generar_proyecto as generator

class SubmissionRecoveryTests(unittest.TestCase):
    def test_ambiguous_submission_is_not_duplicated_on_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            (project/'proyecto.json').write_text(json.dumps({'channel':'timo', 'scenes':[{'id':1, 'status':'pending'}]}), encoding='utf-8')
            (project/'escenas.json').write_text(json.dumps({'scenes':[{'id':1, 'reference_image':'test.png', 'prompt':'TEST', 'duration_seconds':1}]}), encoding='utf-8')
            with patch('gpu_coordinator.before_comfy'), patch.object(generator, 'load_master_prompt', return_value=''), patch.object(generator, 'prepare_channel_workflow', return_value=({}, 'I2V')), patch.object(generator, 'submit_workflow', side_effect=TimeoutError('TEST')) as submit:
                with self.assertRaises(TimeoutError): generator.generate_project(project)
                self.assertTrue(json.loads((project/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]['submission_uncertain'])
                with self.assertRaisesRegex(RuntimeError, 'outcome is unknown'): generator.generate_project(project)
                submit.assert_called_once()
