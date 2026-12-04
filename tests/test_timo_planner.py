import io
import json
import unittest
from unittest.mock import patch
import scene_planner

class TimoPlannerTests(unittest.TestCase):
    def test_remote_only_override_keeps_timo_local_default(self):
        from llm_provider import load_config
        fallback=load_config()['local']['model']
        self.assertEqual(scene_planner._local_model({'mode':'openrouter','remote':{'model':'remote'}}),fallback)
        self.assertEqual(scene_planner._local_model({'mode':'local','local':{'model':'custom-local'}}),'custom-local')

    def test_planner_releases_comfy_and_preserves_timo_prompt(self):
        content=json.dumps({'scenes':[{'id':1,'duration_seconds':10,'prompt':'TEST','image_prompt':'TEST'}]})
        response=io.BytesIO(json.dumps({'message':{'content':content}}).encode())
        with patch('gpu_coordinator.before_ollama') as release, patch.object(scene_planner.urllib.request,'urlopen',return_value=response) as request:
            result=scene_planner.generate_scenes('TEST',count=1,duration=10,channel='timo')
        release.assert_called_once()
        payload=json.loads(request.call_args.args[0].data)
        from llm_provider import load_config
        self.assertEqual(payload['model'],load_config()['local']['model'])
        self.assertEqual(payload['keep_alive'],0)
        self.assertIn('Timo',payload['messages'][0]['content'])
        self.assertEqual(result[0]['image_prompt'],'TEST')
