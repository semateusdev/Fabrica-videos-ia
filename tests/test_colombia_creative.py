import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from colombia_creative import prepare

class CreativeTests(unittest.TestCase):
    def test_no_research_plans_directly(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)
            (p/'proyecto.json').write_text(json.dumps({'scenes':[]}),encoding='utf-8')
            plan={'hook':'hook','setting':'Bogota','visual_style':'film','continuity':'woman',
                  'closure':'end','uncertainties':['illustrative'],
                  'scenes':[{'id':1,'action':'walks','narration_es':'Camina.'}]}
            prompts={'scenes':[{'id':1,'prompt_en':'A woman walks through a market.'}]}
            with patch('colombia_creative.call',side_effect=[plan,prompts]) as call:
                scenes=prepare(p,'Bogota',1,5,research=False)
            instruction = call.call_args_list[0].args[2]
            self.assertIn('nostalgic documentary voice', instruction)
            self.assertIn('rather than describing the visible action', instruction)
            self.assertIn('avoid precise dates', instruction)
            self.assertIn('scene duration', instruction)
            self.assertEqual(scenes[0]['duration_seconds'],5)
            self.assertIn('not requested',json.loads((p/'creative/research.json').read_text())['limitations'][0])

if __name__ == '__main__': unittest.main()
