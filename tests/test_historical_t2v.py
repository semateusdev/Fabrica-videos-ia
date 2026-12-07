import re
import unittest
from historical_t2v_workflow import build_t2v,frame_count_for_duration


class HistoricalT2VTests(unittest.TestCase):
    def test_approved_generation_formats_change_only_the_selector(self):
        scene = {'id':1, 'duration_seconds':3, 't2v_prompt_en':'A historic street'}
        default = build_t2v(scene, 'test', seed=42)
        for format_id, expected in [('square', '1:1 (Square)'), ('horizontal', '16:9 (Widescreen)')]:
            graph = build_t2v(scene, 'test', seed=42, generation_format=format_id)
            self.assertEqual(graph['115']['inputs']['aspect_ratio'], expected)
            graph['115']['inputs']['aspect_ratio'] = default['115']['inputs']['aspect_ratio']
            self.assertEqual(graph, default)
        with self.assertRaises(ValueError):
            build_t2v(scene, 'test', generation_format='unsupported')

    def test_direct_graph_has_no_image_lora_or_dangling_links(self):
        workflow=build_t2v({'id':1,'duration_seconds':3,'t2v_prompt_en':'A historic street'},'test',seed=42)
        self.assertFalse(any('lora' in node['class_type'].lower() or node['class_type']=='LoadImage' for node in workflow.values()))
        self.assertEqual(workflow['140:126']['inputs']['model'],['140:127',0])
        self.assertEqual(workflow['140:124']['inputs']['steps'],['140:137',0])
        self.assertEqual(workflow['140:137']['inputs']['value'],20)
        self.assertEqual(workflow['140:131']['inputs']['prompt'],'A historic street')
        self.assertEqual(workflow['140:129']['inputs']['noise_seed'],42)
        self.assertEqual(workflow['140:133']['class_type'],'PrimitiveFloat')
        self.assertEqual(workflow['140:133']['inputs']['value'],3.0)
        self.assertEqual(workflow['140:132']['inputs']['values.a'],['140:133',0])
        self.assertEqual(workflow['140:131']['inputs']['length'],['140:132',1])
        self.assertEqual(frame_count_for_duration(3),73)
        self.assertEqual(frame_count_for_duration(10),243)
        self.assertNotIn('140:134',workflow)
        for node in workflow.values():
            for value in node.get('inputs',{}).values():
                if isinstance(value,list) and value and isinstance(value[0],str) and re.fullmatch(r'\d+:\d+',value[0]):
                    self.assertIn(value[0],workflow,'dangling workflow link')

    def test_empty_prompt_fails(self):
        with self.assertRaises(ValueError):
            build_t2v({'id':1,'duration_seconds':3,'t2v_prompt_en':''},'test')
