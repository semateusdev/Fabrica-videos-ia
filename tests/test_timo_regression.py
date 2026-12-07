import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import generar_proyecto as g

class TimoRegressionTests(unittest.TestCase):
    def test_resume_before_planning_uses_saved_scene_request(self):
        import fabrica
        from project_manager import save_scenes
        with tempfile.TemporaryDirectory() as folder:
            project=Path(folder)/'timo'/'test'; (project/'final').mkdir(parents=True)
            (project/'historia.txt').write_text('Una historia', encoding='utf-8')
            snapshot={'id':'timo','revision':2,'strategy':'reference_i2v','narrative_tone':'Curioso'}
            metadata={'channel':'timo','channel_snapshot':snapshot,'production_request':{'scenes':1,'duration':5},'scenes':[]}
            (project/'proyecto.json').write_text(json.dumps(metadata),encoding='utf-8')
            final=project/'final'/'video_final.mp4'; final.write_bytes(b'fixture')
            def planning(path, count, duration):
                self.assertEqual((count,duration),(1,5))
                self.assertEqual(json.loads((path/'proyecto.json').read_text())['channel_snapshot'], snapshot)
                save_scenes(path,[{'id':1,'duration_seconds':5,'prompt':'test'}])
            with patch.object(fabrica,'plan_project',side_effect=planning) as planner, \
                    patch.object(fabrica,'generate_project'), patch('audio_production.deliver_timo_audio',return_value=(final,{})):
                self.assertEqual(fabrica.reanudar_fabrica(project), final)
                planner.assert_called_once()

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
