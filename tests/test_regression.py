import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fabrica
import generar_proyecto
import generar_imagenes
import image_validator
import recuperar_generacion
import scene_planner

ROOT = Path(__file__).resolve().parents[1]


class RegressionTests(unittest.TestCase):
    def test_cli_help_and_missing_required_inputs(self):
        help_result = subprocess.run([sys.executable, str(ROOT / 'fabrica.py'), '--help'], capture_output=True, text=True)
        self.assertEqual(help_result.returncode, 0)
        for flag in ('--channel', '--resume', '--validate-images', '--no-validate-images'):
            self.assertIn(flag, help_result.stdout)
        invalid = subprocess.run([sys.executable, str(ROOT / 'fabrica.py')], capture_output=True, text=True)
        self.assertEqual(invalid.returncode, 2)

    def test_channel_rules_and_invalid_channel(self):
        self.assertIn('Timo', scene_planner.CHANNEL_RULES['timo'])
        with self.assertRaises(ValueError):
            scene_planner.generate_scenes('TEST', channel='colombia_antano')
        with self.assertRaises(ValueError):
            scene_planner.generate_scenes('TEST', channel='unknown')

    def test_resume_skips_generation_and_existing_final(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            (project / 'proyecto.json').write_text(json.dumps({'scenes': [{'id': 1, 'status': 'completed'}]}), encoding='utf-8')
            (project / 'escenas.json').write_text('{"scenes": []}', encoding='utf-8')
            (project / 'final').mkdir()
            final = project / 'final' / 'video_final.mp4'
            final.write_bytes(b'TEST')
            with patch.object(fabrica, 'generate_project') as generate, patch.object(fabrica, 'montar_video') as assemble:
                self.assertEqual(fabrica.reanudar_fabrica(project), final)
                generate.assert_not_called()
                assemble.assert_not_called()

    def test_nested_approved_sidecar_is_reused(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            images = project / 'imagenes'
            images.mkdir()
            image = images / 'scene_001_test.png'
            image.write_bytes(b'TEST IMAGE')
            report = {'prompt': 'TEST', 'profile_hash': hashlib.sha256(image_validator.PROFILE.read_bytes()).hexdigest(),
                      'image_hash': hashlib.sha256(image.read_bytes()).hexdigest(), 'evaluation': {'approved': True}}
            image.with_suffix('.validation.json').write_text(json.dumps(report), encoding='utf-8')
            with patch.object(generar_imagenes, 'generate_image') as generate, patch.object(image_validator, 'validate_image') as validate:
                self.assertEqual(generar_proyecto.select_image(project, {'id': 1, 'prompt': 'TEST'}, True), image)
                generate.assert_not_called()
                validate.assert_not_called()

    def test_recovery_api_error_propagates(self):
        with patch.object(recuperar_generacion.requests, 'get', side_effect=TimeoutError('TEST timeout')):
            with self.assertRaises(TimeoutError):
                recuperar_generacion.check_generation('test')

    def test_technical_and_quality_failures_have_distinct_states(self):
        for error in (TimeoutError('TEST timeout'), generar_proyecto.ImageQualityRejected('TEST quality rejection')):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as folder:
                project = Path(folder)
                (project / 'proyecto.json').write_text(json.dumps({'scenes': [{'id': 1, 'status': 'pending'}]}), encoding='utf-8')
                (project / 'escenas.json').write_text(json.dumps({'scenes': [{'id': 1, 'prompt': 'TEST', 'duration_seconds': 1}]}), encoding='utf-8')
                with patch('gpu_coordinator.before_comfy'), patch.object(generar_proyecto, 'load_master_prompt', return_value=''), patch.object(generar_proyecto, 'prepare_scene_workflow', side_effect=error):
                    with self.assertRaises(type(error)):
                        generar_proyecto.generate_project(project)
                result = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
                self.assertEqual(result['scenes'][0]['status'], 'rejected' if isinstance(error, generar_proyecto.ImageQualityRejected) else 'technical_error')
                self.assertEqual(result['scenes'][0]['error'], str(error))


if __name__ == '__main__':
    unittest.main()
