"""Start the previously used local ComfyUI server, without submitting work."""
import json
import os
import socket
import subprocess
import tempfile
import threading
import urllib.request
from pathlib import Path

_lock = threading.Lock()
_process = None

def available():
    try:
        with urllib.request.urlopen('http://127.0.0.1:8188/system_stats', timeout=2) as response:
            data = json.load(response)
            return response.status == 200 and isinstance(data, dict) and isinstance(data.get('devices'), list)
    except (OSError, ValueError):
        return False

def start():
    global _process
    with _lock:
        if available(): return 'available'
        if _process is not None and _process.poll() is None: return 'starting'
        if _process is not None:
            _process = None
            raise RuntimeError('ComfyUI se cerró durante el inicio. Revisa el registro local de inicio antes de volver a intentarlo.')
        local = os.environ.get('LOCALAPPDATA')
        if os.name != 'nt' or not local:
            raise RuntimeError('El inicio local de ComfyUI no está disponible en este equipo.')
        root = Path(local) / 'Comfy-Desktop'
        install = root / 'ComfyUI-Installs' / 'ComfyUI' / 'ComfyUI'
        python, main = install / '.venv' / 'Scripts' / 'python.exe', install / 'main.py'
        shared = root / 'ComfyUI-Shared'
        if not all(p.is_file() for p in (python, main)) or not (shared / 'models').is_dir():
            raise RuntimeError('No se encontró la instalación local de ComfyUI o su carpeta de modelos.')
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', 8188)) == 0:
                raise RuntimeError('El puerto 8188 está ocupado por un servicio que no responde como ComfyUI.')
        # JSON is valid YAML. This file contains paths only, no user commands.
        categories = ('checkpoints', 'classifiers', 'clip_vision', 'configs', 'controlnet', 'diffusers',
                      'diffusion_models', 'embeddings', 'gligen', 'hypernetworks', 'loras', 'model_patches',
                      'text_encoders', 'unet', 'upscale_models', 'vae', 'vae_approx', 'audio_encoders')
        config = {'desktop_shared': {'base_path': str(shared / 'models'), **{key: key for key in categories}}}
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.yaml', prefix='factory_comfy_', delete=False) as file:
                json.dump(config, file)
                config_path = file.name
            log_path = Path(__file__).resolve().parent.parent / 'comfy_factory_start.log'
            with log_path.open('ab') as log:
                _process = subprocess.Popen([str(python), '-u', str(main), '--listen', '127.0.0.1', '--port', '8188',
                    '--extra-model-paths-config', config_path, '--input-directory', str(shared / 'input'),
                    '--output-directory', str(shared / 'output')], cwd=str(install), stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            raise RuntimeError('No se pudo iniciar el servidor ComfyUI. Revisa el registro local de inicio.') from None
        return 'starting'
