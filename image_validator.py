import argparse
import base64
import json
import urllib.request
from pathlib import Path

MODEL = 'qwen2.5vl:7b'
WEIGHTS = {'identity': 30, 'anatomy': 20, 'fur': 20, 'scene': 15, 'style': 10, 'composition': 5}
MINIMUMS = {k: (6 if k == 'composition' else 8) for k in WEIGHTS}
PROFILE = Path(__file__).with_name('character_profile.json')

# Enumerations are neutral observation categories, not acceptance rules.
FIELDS = {
    'belly_color': ['dark_brown','medium_brown','light_brown','cream','gray','black','other','not_visible','uncertain'],
    'limb_color': ['dark_brown','medium_brown','light_brown','cream','gray','black','other','not_visible','uncertain'],
    'chest_size': ['small','medium','large','absent','not_visible','uncertain'],
    'chest_shape': ['inverted_v','heart_like','zigzag','patch','other','absent','not_visible','uncertain'],
    'fur_texture': ['fine_soft','shaggy','spiky','scale_like','smooth_plastic','other','not_visible','uncertain'],
    'claw_color': ['dark','brown','cream','orange','yellow','other','not_visible','uncertain'],
    'face_mask': ['cream_around_eyes_and_muzzle','other','absent','not_visible','uncertain'],
    'eyes': ['large_brown_or_amber','other','not_visible','uncertain'],
    'body': ['compact_rounded','slender','elongated','other','not_visible','uncertain'],
    'tail': ['short','long','not_visible','uncertain'],
    'anatomical_defect': ['present','absent','uncertain'],
    'duplicate_character': ['present','absent','uncertain'],
    'render_style': ['stylized_3d','2d','photorealistic','other','uncertain'],
}

def encode_image(path):
    return base64.b64encode(Path(path).read_bytes()).decode('ascii')

def ask(url, instruction, images, schema):
    payload = {'model': MODEL, 'stream': False, 'format': schema, 'keep_alive': 0,
               'options': {'temperature': 0, 'num_predict': 1400, 'num_ctx': 4096},
               'messages': [{'role': 'user', 'content': instruction, 'images': images}]}
    req = urllib.request.Request(url.rstrip('/') + '/api/chat', data=json.dumps(payload).encode(), headers={'Content-Type':'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=600) as response:
        result = json.loads(json.load(response)['message']['content'])
    if not isinstance(result, dict):
        raise ValueError('Expected JSON object from Ollama')
    return result

def observe(url, encoded):
    instruction = ('Describe only the visible character in this single image. No intended design is known. '
                   'Inspect the belly separately from arms and chest. Describe actual colors and texture, not inferred colors. '
                   'Return JSON with observations (object containing every field below, each exactly one listed value), '
                   'and evidence (object with a short visible description for every field). '
                   'Use not_visible for occluded features and uncertain when ambiguous. '
                   'For anatomical_defect inspect extra limbs and severe deformation. Categories: ' + json.dumps(FIELDS))
    schema = {'type': 'object', 'properties': {
        'observations': {'type': 'object', 'properties': {
            k: {'type': 'string', 'enum': v} for k, v in FIELDS.items()},
            'required': list(FIELDS)},
        'evidence': {'type': 'object', 'properties': {
            k: {'type': 'string'} for k in FIELDS}}},
        'required': ['observations']}
    result = ask(url, instruction, [encoded], schema)
    raw = result.get('observations', result)
    if not isinstance(raw, dict):
        raw = {}
    obs = {k: raw.get(k) if raw.get(k) in allowed else 'uncertain'
           for k, allowed in FIELDS.items()}
    evidence = result.get('evidence', {})
    if not isinstance(evidence, dict):
        evidence = {}
    return {'observations': obs, 'evidence': {
        k: evidence[k] for k in FIELDS if isinstance(evidence.get(k), str)
        and evidence[k].strip()}}


def evaluate(observation, scene, profile, threshold=80):
    obs = observation['observations']
    scores = {k: 10 for k in WEIGHTS}
    issues, checks, unverified = [], {}, []
    critical = False
    for field, rule in profile['rules'].items():
        value = obs[field]
        if value == 'not_visible' and rule.get('allow_hidden', False):
            checks[field] = 'not_visible'; unverified.append(field); continue
        passed = value in rule['accepted']
        checks[field] = 'pass' if passed else 'fail'
        if not passed:
            category = rule['criterion']
            scores[category] = min(scores[category], 0 if value == 'uncertain' else 5)
            issues.append(f'{field}: observed {value}; expected {", ".join(rule["accepted"])}')
            critical |= value in rule.get('critical_values', [])
    for field in ('environment','pose','framing'):
        value = scene.get(field)
        if value not in ('match','mismatch','uncertain','not_requested'):
            raise ValueError(f'Invalid scene assessment: {field}')
        checks[field] = value
        if value in ('mismatch','uncertain'):
            category = 'composition' if field == 'framing' else 'scene'
            scores[category] = 0
            issues.append(f'{field}: {value}; {scene.get("evidence", {}).get(field, "")}')
    score = round(sum(scores[k]*w/10 for k,w in WEIGHTS.items()), 2)
    failed = [k for k,v in MINIMUMS.items() if scores[k] < v]
    return {'observations':obs, 'evidence':observation['evidence'], 'scene_assessment':scene,
            'checks':checks, 'unverified_features':unverified, 'scores':scores, 'critical_defect':critical,
            'issues':issues, 'feedback':'; '.join(issues), 'score':score, 'failed_criteria':failed,
            'minimum_scores':MINIMUMS.copy(), 'approved':score >= threshold and not critical and not failed and not any(v == 'uncertain' for v in obs.values()),
            'threshold':threshold}

def validate_image(image, prompt, reference, threshold=80, url='http://localhost:11434'):
    if not 0 <= threshold <= 100:
        raise ValueError('Threshold must be between 0 and 100')
    # Retained for compatibility; the canonical profile replaces visual reference comparison.
    if not Path(reference).is_file():
        raise FileNotFoundError(reference)
    profile = json.loads(PROFILE.read_text(encoding='utf-8'))
    encoded = encode_image(image)
    observation = observe(url, encoded)
    scene_fields = ('environment', 'pose', 'framing')
    scene_values = ['match', 'mismatch', 'uncertain', 'not_requested']
    scene_schema = {'type': 'object', 'properties': {
        **{k: {'type': 'string', 'enum': scene_values} for k in scene_fields},
        'evidence': {'type': 'object', 'properties': {k: {'type': 'string'} for k in scene_fields}}},
        'required': list(scene_fields)}
    scene = ask(url, 'Evaluate only environment, pose and framing in this image against the requested scene. '
                'Ignore character identity and appearance. Return JSON with environment, pose, framing each '
                'one of match, mismatch, uncertain, not_requested (only if unspecified), and evidence object '
                'with a short visible explanation for each. Requested scene: ' + prompt, [encoded], scene_schema)
    for k in scene_fields:
        if scene.get(k) not in scene_values:
            scene[k] = 'uncertain'
    if not isinstance(scene.get('evidence'), dict):
        scene['evidence'] = {}
    return evaluate(observation, scene, profile, threshold)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', required=True)
    parser.add_argument('--reference', required=True)
    parser.add_argument('--prompt', required=True)
    parser.add_argument('--threshold', type=float, default=80)
    args = parser.parse_args()
    from gpu_coordinator import before_ollama, gpu_lock
    with gpu_lock():
        before_ollama()
        print(json.dumps(validate_image(args.image, args.prompt, args.reference, args.threshold), indent=2, ensure_ascii=False))
