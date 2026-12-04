import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import generar_proyecto as g

class TimoRegressionTests(unittest.TestCase):
    def test_automatic_reference_selection_reaches_video_submit(self):
        with tempfile.TemporaryDirectory() as folder:
            project=Path(folder)/'timo'/'test';(project/'imagenes').mkdir(parents=True)
            image=project/'imagenes'/'scene_001_test.png';image.write_bytes(b'TEST')
            (project/'proyecto.json').write_text(json.dumps({'channel':'timo','scenes':[{'id':1,'status':'pending'}]}),encoding='utf-8')
            (project/'escenas.json').write_text(json.dumps({'scenes':[{'id':1,'prompt':'TEST','duration_seconds':1}]}),encoding='utf-8')
            with patch('gpu_coordinator.before_comfy'), patch.object(g,'load_master_prompt',return_value=''), patch.object(g,'select_image',return_value=image), patch.object(g,'prepare_channel_workflow',return_value=({},'I2V')) as prepare, patch.object(g,'submit_workflow',return_value='TEST'), patch.object(g,'wait_for_completion',return_value={}), patch.object(g,'get_video_result',return_value={'filename':'TEST.mp4'}):
                g.generate_project(project)
            self.assertEqual(prepare.call_args.args[1]['reference_image'],image.name)
            self.assertEqual(json.loads((project/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]['status'],'completed')

    def test_three_rejected_images_persist_quality_state(self):
        with tempfile.TemporaryDirectory() as folder:
            project=Path(folder)/'timo'/'test';(project/'imagenes').mkdir(parents=True)
            for i in range(3): (project/'imagenes'/f'scene_001_test{i}.png').write_bytes(b'TEST')
            (project/'proyecto.json').write_text(json.dumps({'channel':'timo','scenes':[{'id':1,'status':'pending'}]}),encoding='utf-8')
            (project/'escenas.json').write_text(json.dumps({'scenes':[{'id':1,'prompt':'TEST','duration_seconds':1}]}),encoding='utf-8')
            with patch('gpu_coordinator.before_comfy'), patch('gpu_coordinator.before_ollama'), patch('image_validator.validate_image',return_value={'approved':False,'feedback':'TEST'}), patch.object(g,'load_master_prompt',return_value=''):
                with self.assertRaises(g.ImageQualityRejected): g.generate_project(project)
            self.assertEqual(json.loads((project/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]['status'],'rejected')
            self.assertEqual(len(list((project/'imagenes').glob('*.validation.json'))),3)
