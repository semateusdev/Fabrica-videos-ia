import argparse
import copy
import hashlib
import os
import tempfile
import json
import random
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
NEGATIVE = ('plush toy, duplicate character, malformed paws, extra limbs, '
            'long tail, yellow claws, cream belly, text, watermark, blurry')
IDENTITY = ('timo_bear, a young dark chocolate brown spectacled bear with '
            'large amber eyes and cream facial markings, cinematic 3D animation')


def request(base, route, payload=None):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    req = Request(base.rstrip('/') + route, data=data,
                  headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=60) as response:
        return response.read()


def _save_job(path, record):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as temp:
        name = temp.name
        try:
            json.dump(record, temp, ensure_ascii=False, indent=2)
            temp.flush()
            os.fsync(temp.fileno())
        except Exception:
            temp.close()
            os.unlink(name)
            raise
    try:
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def generate_image(prompt, project, scene, negative='', seed=None,
                   reference=None, base='http://127.0.0.1:8188',
                   workflow_path=ROOT / 'workflow_image_api.json', timeout=1800, *,
                   output_folder=None, workflow_factory=None):
    if not prompt.strip():
        raise ValueError('Empty prompt')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', project):
        raise ValueError('Project must contain only letters, digits, _ or -')
    if scene < 1:
        raise ValueError('Scene must be positive')
    folder = Path(output_folder) if output_folder is not None else ROOT / 'proyectos' / 'timo' / project / 'imagenes'
    jobs = folder / '.image_jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    unfinished = []
    for path in jobs.glob(f'scene_{scene:03d}_*.json'):
        item = json.loads(path.read_text(encoding='utf-8'))
        if item.get('state') != 'completed':
            unfinished.append((path, item))
    if len(unfinished) > 1:
        raise RuntimeError('Multiple unfinished image jobs; inspect ComfyUI before continuing')
    if unfinished:
        job_path, job = unfinished[0]
        if (job.get('prompt') != prompt or job.get('negative') != negative or job.get('reference') != reference
            or job.get('base') != base or (seed is not None and seed != job.get('seed'))):
            raise RuntimeError('Unfinished image job has different inputs; inspect it before continuing')
        seed = job['seed']
    else:
        seed = random.randrange(2**32) if seed is None else seed
        job_path = jobs / f'scene_{scene:03d}_{uuid.uuid4().hex}.json'
        job = {'schema_version': 1, 'state': 'submitting', 'prompt': prompt, 'negative': negative,
               'reference': reference, 'base': base, 'seed': seed}
    if workflow_factory is not None:
        workflow = workflow_factory(prompt, negative, reference, seed, f'{project}/scene_{scene:03d}')
    else:
        workflow = json.loads(Path(workflow_path).read_text(encoding='utf-8-sig'))
        workflow = copy.deepcopy(workflow)
        workflow['4']['inputs']['text'] = f'{prompt.strip()}, {IDENTITY}'
        workflow['5']['inputs']['text'] = ', '.join(filter(None, [NEGATIVE, negative.strip()]))
        workflow['7']['inputs']['seed'] = seed
        workflow['10']['inputs']['filename_prefix'] = f'{project}/scene_{scene:03d}'
        if reference:
            workflow['12']['inputs']['image'] = reference
    workflow_hash = hashlib.sha256(json.dumps(workflow, sort_keys=True).encode('utf-8')).hexdigest()
    if unfinished:
        if job.get('workflow_sha256') != workflow_hash:
            raise RuntimeError('Unfinished image workflow changed; inspect it before continuing')
        prompt_id = job.get('prompt_id')
        if not prompt_id:
            raise RuntimeError('Image submission outcome is unknown; inspect ComfyUI before retrying')
        if not isinstance(prompt_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', prompt_id):
            raise ValueError('Invalid stored ComfyUI prompt ID')
        history = json.loads(request(base, '/history/' + prompt_id))
        if prompt_id not in history:
            queue = json.loads(request(base, '/queue'))
            queued = queue.get('queue_running', []) + queue.get('queue_pending', [])
            if not any(isinstance(item, list) and len(item) > 1 and item[1] == prompt_id for item in queued):
                raise RuntimeError('Previous image job not found; inspect ComfyUI before retrying')
    else:
        job['workflow_sha256'] = workflow_hash
        job['workflow'] = workflow
        # Record uncertainty before the request; a timeout may hide a queued job.
        _save_job(job_path, job)
        result = json.loads(request(base, '/prompt', {'prompt': workflow, 'client_id': str(uuid.uuid4())}))
        prompt_id = result['prompt_id']
        if not isinstance(prompt_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', prompt_id):
            raise ValueError('Invalid ComfyUI prompt ID')
        job.update({'state': 'generating', 'prompt_id': prompt_id})
        _save_job(job_path, job)
    print(f'Scene {scene}: {prompt_id} | seed {seed}', flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        history = json.loads(request(base, '/history/' + prompt_id)).get(prompt_id)
        if history:
            status = history.get('status', {})
            if status.get('status_str') == 'error':
                raise RuntimeError(json.dumps(status, ensure_ascii=False))
            images = history.get('outputs', {}).get('10', {}).get('images', [])
            if images:
                info = images[0]
                query = urlencode({k: info[k] for k in ('filename', 'subfolder', 'type')})
                content = request(base, '/view?' + query)
                if not content.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise RuntimeError('Expected PNG output')
                path = folder / f'scene_{scene:03d}_{seed}_{prompt_id[:8]}.png'
                with tempfile.NamedTemporaryFile(dir=folder, delete=False) as staged:
                    staged_name = staged.name
                    try:
                        staged.write(content)
                        staged.flush()
                        os.fsync(staged.fileno())
                    except Exception:
                        staged.close()
                        os.unlink(staged_name)
                        raise
                try:
                    try:
                        os.link(staged_name, path)
                    except FileExistsError:
                        if path.read_bytes() != content:
                            raise RuntimeError('Existing image does not match recovered job output')
                finally:
                    os.unlink(staged_name)
                job.update({'state': 'completed', 'output': path.name,
                            'output_sha256': hashlib.sha256(content).hexdigest()})
                _save_job(job_path, job)
                print(f'OK: {path}', flush=True)
                return path
            if status.get('completed'):
                raise RuntimeError('Completed without SaveImage output')
        time.sleep(min(5, max(0, deadline - time.monotonic())))
    raise TimeoutError(f'ComfyUI job {prompt_id} exceeded timeout; check queue before retrying')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--scene', type=int, default=1)
    parser.add_argument('--prompt', required=True)
    parser.add_argument('--negative', default='')
    parser.add_argument('--seed', type=int)
    parser.add_argument('--reference')
    parser.add_argument('--url', default='http://127.0.0.1:8188')
    args = parser.parse_args()
    from gpu_coordinator import before_comfy, gpu_lock
    with gpu_lock():
        before_comfy(comfy=args.url)
        generate_image(args.prompt, args.project, args.scene, args.negative,
                       args.seed, args.reference, args.url)
