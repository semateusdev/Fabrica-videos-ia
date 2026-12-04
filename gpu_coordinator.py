"""Serialize access to the shared GPU using service state, not sleeps."""
import requests
import time

COMFY = 'http://127.0.0.1:8188'
OLLAMA = 'http://127.0.0.1:11434'


def before_ollama(comfy=COMFY, session=requests, release_timeout=20, poll_interval=0.5):
    queue = session.get(comfy + '/queue', timeout=10)
    queue.raise_for_status()
    state = queue.json()
    running, pending = state.get('queue_running'), state.get('queue_pending')
    if not isinstance(running, list) or not isinstance(pending, list):
        raise RuntimeError('Cannot verify ComfyUI queue')
    if running or pending:
        raise RuntimeError('ComfyUI queue is busy; do not unload models')
    response = session.post(comfy + '/free', json={'unload_models': True, 'free_memory': True}, timeout=30)
    response.raise_for_status()
    deadline = time.monotonic() + release_timeout
    while True:
        stats = session.get(comfy + '/system_stats', timeout=10)
        stats.raise_for_status()
        data = stats.json()
        devices = data.get('devices', [])
        cuda = [device for device in devices if device.get('type') == 'cuda']
        def released(device):
            total = device.get('torch_vram_total')
            if total == 0:
                return True
            free = device.get('torch_vram_free')
            vram_free = device.get('vram_free')
            # CUDA allocator bookkeeping can retain a small pool after /free.
            # Require bounded live allocations AND ample device memory; missing
            # or inconsistent statistics fail closed.
            return (all(isinstance(value, int) and not isinstance(value, bool)
                        for value in (total, free, vram_free))
                    and 0 <= free <= total
                    and total - free <= 64 * 1024 * 1024
                    and vram_free >= 4 * 1024 * 1024 * 1024)
        if cuda and all(released(device) for device in cuda):
            return data
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('ComfyUI model memory release cannot be verified')
        time.sleep(min(poll_interval, remaining))


def before_comfy(ollama=OLLAMA, session=requests, prompt_id=None, comfy=COMFY):
    response = session.get(ollama + '/api/ps', timeout=10)
    response.raise_for_status()
    models = response.json().get('models')
    if not isinstance(models, list):
        raise RuntimeError('Cannot verify Ollama loaded models')
    if models:
        raise RuntimeError('Ollama models remain loaded; unload before ComfyUI inference')
    queue = session.get(comfy + '/queue', timeout=10)
    queue.raise_for_status()
    state = queue.json()
    running = state.get('queue_running')
    pending = state.get('queue_pending')
    if not isinstance(running, list) or not isinstance(pending, list):
        raise RuntimeError('Cannot verify ComfyUI queue')
    for item in running + pending:
        if not isinstance(item, list) or len(item) < 2 or item[1] != prompt_id:
            raise RuntimeError('Other ComfyUI jobs are active; wait before inference')
from contextlib import contextmanager
from pathlib import Path

@contextmanager
def gpu_lock():
    """Process-scoped local lock for this factory; other apps may ignore it."""
    path = Path(__file__).resolve().parent / '.gpu-inference.lock'
    with path.open('a+b') as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if __import__('os').name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('Another factory process is using the GPU') from exc
        try:
            yield
        finally:
            handle.seek(0)
            if __import__('os').name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
