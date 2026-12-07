"""Build direct historical MiniMax H3 T2V graphs without character assets or LoRA."""
import copy
import hashlib
import json
import math
import random
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent/'workflow_api.json'


def frame_count_for_duration(duration):
    if type(duration) is not int or duration<1: raise ValueError('Invalid scene duration')
    frames=17*math.ceil(max(0,duration*24-5)/17)+5
    if frames>3600: raise ValueError('Requested clip duration exceeds MiniMax H3 frame limit')
    return frames


def build_t2v(scene, project_name, seed=None, generation_format='vertical'):
    graph = copy.deepcopy(json.loads(TEMPLATE.read_text(encoding='utf-8-sig')))
    required={'92':'SaveVideo','140:127':'UNETLoader','140:129':'RandomNoise',
              '140:131':'MiniMaxH3ImageToVideo','140:133':'PrimitiveFloat',
              '140:124':'BasicScheduler','140:126':'BasicGuider'}
    if any(graph.get(k,{}).get('class_type') != kind for k,kind in required.items()):
        raise ValueError('Incompatible MiniMax T2V workflow')
    from production_strategies import configure_generation_format
    configure_generation_format(graph, '140:131', generation_format)
    prompt=scene.get('t2v_prompt_en')
    if not isinstance(prompt,str) or not prompt.strip(): raise ValueError('Missing T2V prompt')
    duration=scene.get('duration_seconds')
    # MiniMax H3 samples 24 fps on its trained 17k+5 frame grid.
    frame_count_for_duration(duration)
    if not project_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in project_name):
        raise ValueError('Invalid project name')
    # Bypass and remove the optional turbo LoRA, switches and unused primitives.
    for node in ('140:134','140:135','140:136','140:138','140:139'):
        graph.pop(node,None)
    graph['140:124']['inputs'].update(model=['140:127',0],steps=['140:137',0])
    graph['140:137']['inputs']['value']=20
    graph['140:126']['inputs']['model']=['140:127',0]
    graph['140:131']['inputs']['prompt']=prompt.strip()
    # The installed workflow's MathExpression converts requested seconds to
    # MiniMax's valid 17k+5 frame grid. Keep seconds as a FLOAT at its input.
    graph['140:133']['class_type']='PrimitiveFloat'
    graph['140:133']['inputs']['value']=float(duration)
    graph['140:132']['inputs']['expression']='max(5, round(a * 24)) + (5 - (max(5, round(a * 24)) % 17)) % 17'
    graph['140:129']['inputs']['noise_seed']=random.randrange(2**32) if seed is None else seed
    graph['92']['inputs']['filename_prefix']=f'video/Colombia_{project_name}_escena_{scene["id"]:03d}'
    if any('lora' in str(node.get('class_type','')).casefold() for node in graph.values()):
        raise ValueError('Historical T2V graph must not contain LoRA')
    if 'image' in graph['140:131']['inputs'] or any(node.get('class_type') == 'LoadImage' for node in graph.values()):
        raise ValueError('Historical T2V graph must not contain image inputs')
    return graph
