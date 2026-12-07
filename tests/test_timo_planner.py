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

    def test_channel_preferences_remain_below_timo_identity_rules(self):
        content=json.dumps({'scenes':[{'id':1,'duration_seconds':10,'prompt':'TEST','image_prompt':'TEST'}]})
        response=io.BytesIO(json.dumps({'message':{'content':content}}).encode())
        with patch('gpu_coordinator.before_ollama'), patch.object(scene_planner.urllib.request,'urlopen',return_value=response) as request:
            scene_planner.generate_scenes('Un paseo', count=1, duration=10, channel='timo',
                                          channel_config={'narrative_tone':'Curioso', 'prohibited_elements':['violencia']})
        payload=json.loads(request.call_args.args[0].data)
        self.assertIn('Timo is an anthropomorphic Colombian spectacled bear', payload['messages'][0]['content'])
        self.assertIn('mandatory character, audio and safety rules', payload['messages'][0]['content'])
        data=json.loads(payload['messages'][1]['content'])
        self.assertEqual(data['channel_preferences']['narrative_tone'], 'Curioso')

    def test_timo_uses_only_configured_local_model_and_optional_token_limit(self):
        content=json.dumps({'scenes':[{'id':1,'duration_seconds':10,'prompt':'TEST','image_prompt':'TEST'}]})
        response=io.BytesIO(json.dumps({'message':{'content':content}}).encode())
        cfg={'mode':'hybrid','local':{'model':'allowed/local'},'remote':{'model':'remote/model'}}
        with patch.object(scene_planner,'load_config',return_value=cfg), patch('gpu_coordinator.before_ollama'), \
                patch.object(scene_planner.urllib.request,'urlopen',return_value=response) as request:
            scene_planner.generate_scenes('TEST',count=1,duration=10,channel='timo',
                channel_config={'llm_provider':'ollama','llm_model':'allowed/local','llm_max_tokens':512})
            payload=json.loads(request.call_args.args[0].data)
            self.assertEqual(payload['model'], 'allowed/local')
            self.assertEqual(payload['options']['num_predict'], 512)
            with self.assertRaises(ValueError):
                scene_planner.generate_scenes('TEST',channel='timo',channel_config={'llm_provider':'openrouter','llm_model':'remote/model'})

    def test_timo_channel_token_limit_cannot_exceed_configured_task_limit(self):
        content=json.dumps({'scenes':[{'id':1,'duration_seconds':10,'prompt':'TEST','image_prompt':'TEST'}]})
        cfg={'mode':'local','local':{'model':'allowed/local','max_tokens':1024},
             'tasks':{'scene_planning':{'max_tokens':512}}}
        def response(*args, **kwargs):
            return io.BytesIO(json.dumps({'message':{'content':content}}).encode())
        with patch.object(scene_planner,'load_config',return_value=cfg), patch('gpu_coordinator.before_ollama'), \
                patch.object(scene_planner.urllib.request,'urlopen',side_effect=response) as request:
            scene_planner.generate_scenes('TEST',count=1,duration=10,channel='timo',channel_config={'llm_max_tokens':4096})
            self.assertEqual(json.loads(request.call_args.args[0].data)['options']['num_predict'], 512)
            scene_planner.generate_scenes('TEST',count=1,duration=10,channel='timo',channel_config={'llm_max_tokens':256})
            self.assertEqual(json.loads(request.call_args.args[0].data)['options']['num_predict'], 256)
            scene_planner.generate_scenes('TEST',count=1,duration=10,channel='timo')
            self.assertNotIn('num_predict', json.loads(request.call_args.args[0].data)['options'])
