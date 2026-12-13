import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from colombia_creative import (audit_colombia_prompts, detect_region, load_prompt_config,
                               prepare, visual_guidance, _has_explicit_year)
import colombia_creative

class CreativeTests(unittest.TestCase):
    def test_no_research_plans_directly(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)
            (p/'proyecto.json').write_text(json.dumps({'scenes':[]}),encoding='utf-8')
            plan={'hook':'hook','setting':'Bogotá, 1920s','visual_style':'film','continuity':'woman',
                  'closure':'end','uncertainties':['illustrative'],
                  'scenes':[{'id':1,'action':'A woman walks','narration_es':'Camina.'}]}
            prompts={'scenes':[{'id':1,'prompt_en':'A woman in a long wool skirt and linen blouse carries a woven basket along a cobblestone street in Bogotá in the 1920s. The camera follows at her shoulder past whitewashed adobe walls, carved wooden doors and clay roof tiles in soft morning light. Quiet footsteps and a distant cart wheel fill the cool, misty street.'}]}
            with patch('colombia_creative.call',side_effect=[plan,prompts]) as call:
                scenes=prepare(p,'Bogota',1,5,research=False)
            instruction = call.call_args_list[0].args[2]
            prompt_instruction = call.call_args_list[1].args[2]
            self.assertIn('nostalgic documentary voice', instruction)
            self.assertIn('rather than describing the visible action', instruction)
            self.assertIn('avoid precise dates', instruction)
            self.assertIn('continuous documentary narration', instruction)
            self.assertIn('consecutive parts of a single script', instruction)
            self.assertIn('across scene cuts', instruction)
            self.assertIn('Multiple sentences per scene are allowed', instruction)
            self.assertIn('opening hook', instruction)
            self.assertIn('call to action to comment or follow the channel', instruction)
            self.assertIn('natural speaking rate', instruction)
            self.assertIn('about 14 words in total across all scenes', instruction)
            for guided in (instruction, prompt_instruction):
                self.assertIn('Colombian visual authenticity guidance', guided)
                self.assertIn('recognizable Colombian place, period and community', guided)
                self.assertIn('appear only when the specific scene explicitly requires them', guided)
                self.assertIn('generic Latin American, Mexican, Caribbean-resort', guided)
                self.assertIn('Andean highlands', guided)
            self.assertEqual(scenes[0]['duration_seconds'],5)
            self.assertIn('not requested',json.loads((p/'creative/research.json').read_text())['limitations'][0])

    def test_prompt_config_is_editable_and_channel_overrides_identity(self):
        config = load_prompt_config()
        self.assertEqual(config['version'], 1)
        self.assertIn('region_specificity', config)
        self.assertIn('symbols_and_text', config)
        guided = visual_guidance({'id':'colombia_antano', 'prompt_config':{'visual_identity':'Custom coastal light.'}})
        self.assertIn('Custom coastal light.', guided)
        self.assertIn('Regional specificity:', guided)
        with patch.object(colombia_creative, 'PROMPT_CONFIG_FILE', Path('missing-colombia-prompt-config.json')):
            self.assertEqual(visual_guidance(), '')

    def test_region_detection_and_prompt_audit(self):
        config = load_prompt_config()
        self.assertEqual(detect_region(config, 'Un mercado en Barranquilla')[0], 'caribbean')
        self.assertEqual(detect_region(config, 'Lluvia en Quibdó')[0], 'pacific')
        plan = {'setting':'Bogotá, 1920s', 'visual_style':'archival film', 'continuity':'same woman',
                'scenes':[{'id':1,'action':'A woman walks','narration_es':'Camina.'}]}
        good = {'scenes':[{'id':1,'prompt_en':'A woman in a long wool skirt and linen blouse carries a basket through a cobblestone street in Bogotá in the 1920s. Whitewashed adobe walls, carved wooden doors and clay roof tiles frame the shot in soft morning light while her skirt moves with each step.'}]}
        audit = audit_colombia_prompts(plan, good, 'Bogotá')
        self.assertEqual(audit['region'], 'andean')
        self.assertEqual(audit['scenes'][0]['status'], 'passed')
        with self.assertRaisesRegex(ValueError, 'validación visual de Colombia falló'):
            audit_colombia_prompts(plan, {'scenes':[{'id':1,'prompt_en':'A woman walks through a market.'}]}, 'Bogotá')

    def test_explicit_years_from_year_one_are_periods(self):
        self.assertTrue(_has_explicit_year('Bogotá in 1884.'))
        self.assertTrue(_has_explicit_year('Bogotá in year 1.'))
        self.assertTrue(_has_explicit_year('Bogotá in 1 AD.'))
        self.assertTrue(_has_explicit_year('Bogotá in 500.'))
        self.assertFalse(_has_explicit_year('The shot lasts 7 seconds at 1080p.'))

    def test_prompt_audit_accepts_explicit_year(self):
        plan = {'setting':'Bogotá, 1884', 'visual_style':'archival film', 'continuity':'same woman',
                'scenes':[{'id':1,'action':'A woman walks','narration_es':'Camina.'}]}
        for period in ('1884', 'year 1', '1 AD'):
            prompt = ('A woman in a long wool skirt and linen blouse carries a basket through a cobblestone street in Bogotá in ' + period + '. '
                      'Whitewashed adobe walls, carved wooden doors and clay roof tiles frame the shot in soft morning light while her skirt moves with each step.')
            audit = audit_colombia_prompts(plan, {'scenes':[{'id':1,'prompt_en':prompt}]}, 'Bogotá')
            self.assertEqual(audit['scenes'][0]['status'], 'passed')

if __name__ == '__main__': unittest.main()
