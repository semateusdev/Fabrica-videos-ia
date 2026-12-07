"""Approved engine capabilities, independent of channel identity.

Values identify installed, version-controlled workflows; they are not paths to
user-supplied executable graphs. An asset requirement is checked before enqueue.
"""
from copy import deepcopy

GENERATION_FORMATS = {
    'vertical': {'id':'vertical', 'name':'Vertical', 'aspect_ratio':'9:16', 'selector':'9:16 (Portrait Widescreen)', 'megapixels':0.4},
    'square': {'id':'square', 'name':'Cuadrado', 'aspect_ratio':'1:1', 'selector':'1:1 (Square)', 'megapixels':0.4},
    'horizontal': {'id':'horizontal', 'name':'Horizontal', 'aspect_ratio':'16:9', 'selector':'16:9 (Widescreen)', 'megapixels':0.4},
}


def configure_generation_format(graph, video_node, format_id):
    """Apply an allowlisted selector value to the fixed, linked workflow."""
    preset = GENERATION_FORMATS.get(format_id)
    selector = graph.get('115', {})
    video = graph.get(video_node, {})
    if (not preset or selector.get('class_type') != 'ResolutionSelector' or
            selector.get('inputs', {}).get('megapixels') != 0.4 or
            selector.get('inputs', {}).get('multiple') != 32 or
            selector.get('inputs', {}).get('aspect_ratio') != GENERATION_FORMATS['vertical']['selector'] or
            video.get('class_type') != 'MiniMaxH3ImageToVideo' or
            video.get('inputs', {}).get('width') != ['115', 0] or
            video.get('inputs', {}).get('height') != ['115', 1]):
        raise ValueError('Unsupported generation format or incompatible fixed workflow')
    selector['inputs']['aspect_ratio'] = preset['selector']


STRATEGIES = {
    'direct_t2v': {
        'id':'direct_t2v', 'name':'Texto a video', 'available_for_new_channels':True,
        'input_types':['topic','story'], 'workflows':['minimax_h3_t2v'],
        'models':['minimax_h3_fl2va_pruned_int8_convrot.safetensors'],
        'duration_seconds':{'min':1,'max':60}, 'requires_reference_image':False,
        'generation_format_ids':['vertical','square','horizontal'],
        'resolution':'480x864', 'aspect_ratio':'9:16',
    },
    'reference_i2v': {
        'id':'reference_i2v', 'name':'Imagen de referencia a video', 'available_for_new_channels':True,
        'input_types':['topic','story'], 'workflows':['minimax_h3_reference_i2v'],
        'models':['minimax_h3_fl2va_pruned_int8_convrot.safetensors'],
        'duration_seconds':{'min':1,'max':60}, 'requires_reference_image':True,
        'lora_options':['turbo','none'],
        'generation_format_ids':['vertical','square','horizontal'],
        'resolution':'480x864', 'aspect_ratio':'9:16',
    },
}


def capabilities():
    result = deepcopy(list(STRATEGIES.values()))
    for item in result:
        item['generation_formats'] = [{k: v for k, v in GENERATION_FORMATS[ident].items() if k != 'selector'}
                                      for ident in item.pop('generation_format_ids') if ident in GENERATION_FORMATS]
    return result


def strategy(ident):
    if ident not in STRATEGIES:
        raise ValueError('Unknown production strategy')
    return deepcopy(STRATEGIES[ident])
