"""Explicit, audited recovery of missing local ComfyUI scene submissions."""
import json
import sqlite3
import uuid
from datetime import datetime, timezone

import requests
from fastapi import HTTPException
from backend.adapters.projects import project_path
from backend.persistence import connect
from generar_proyecto import save_json
from generar_videos import COMFYUI_URL
from gpu_coordinator import gpu_lock


def diagnosis(job, *, project=None):
    if job['kind'] not in ('new_video', 'video', 'recovery', 'version') or job['state'] not in ('failed', 'cancelled'):
        return None
    if project is None:
        project = project_path(job['channel'], job['project'])
    metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
    if metadata.get('pipeline') not in ('historical_t2v_v1', 'reference_i2v_v1'):
        return None
    for scene in metadata.get('scenes', []):
        if (scene.get('status') == 'technical_error' and scene.get('prompt_id') and
                scene.get('error') == 'Existing ComfyUI job is not_found; inspect before retrying'):
            return {'code': 'comfy_job_missing', 'scene_id': scene['id']}
    return None


def summary(job):
    """Return only fixed, public facts from known project recovery files."""
    if job['kind'] not in ('new_video', 'video', 'recovery', 'version', 'audio', 'postproduction'):
        return None
    project = project_path(job['channel'], job['project'])
    result = {}
    audio = project / 'audio' / 'recovery.json'
    if audio.is_file():
        try:
            data = json.loads(audio.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            fields = {}
            for key in ('status', 'scene_id', 'duration', 'available', 'speed', 'mode'):
                value = data.get(key)
                if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                    fields[key] = value
            if fields:
                result['audio'] = fields
    manifest = project / 'delivery' / 'manifest.json'
    if manifest.is_file():
        result['delivery_manifest'] = 'delivery/manifest.json'
    research = project / 'research' / 'recovery_report.json'
    if research.is_file():
        result['research_report'] = 'research/recovery_report.json'
    backups = project / 'recovery_backups'
    if backups.is_dir():
        result['recovery_backups'] = sum(1 for item in backups.iterdir() if item.is_file())
    return result or None

def prepare_retry(job, scene_id, confirmed):
    if not confirmed:
        raise HTTPException(422, 'Debes confirmar que revisaste la salida de ComfyUI.')
    project = project_path(job['channel'], job['project'])
    path = project / 'proyecto.json'
    try:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT 1 FROM jobs WHERE channel=? AND project=? AND state IN ('queued','running','cancellation_requested','interrupted')", (job['channel'], job['project'])).fetchone()
            if active:
                raise HTTPException(409, 'Hay un trabajo activo o interrumpido para este proyecto.')
            with gpu_lock():
                # The project has already been resolved before the write lock.
                # Resolving it again initializes the registry using a second
                # SQLite connection and deadlocks against this transaction.
                current = diagnosis(job, project=project)
                if not current or current['scene_id'] != scene_id:
                    raise HTTPException(409, 'El estado de la escena cambió. Actualiza el diagnóstico.')
                data = json.loads(path.read_text(encoding='utf-8'))
                scene = next(s for s in data['scenes'] if s['id'] == scene_id)
                clip = (project / scene.get('clip', f'videos/escena_{scene_id:03d}.mp4')).resolve()
                if not clip.is_relative_to(project.resolve()) or clip.exists():
                    raise HTTPException(409, 'Ya existe un archivo de la escena o la ruta no es válida. Revisa el proyecto.')
                history = requests.get(COMFYUI_URL + '/history/' + scene['prompt_id'], timeout=10)
                history.raise_for_status()
                queue = requests.get(COMFYUI_URL + '/queue', timeout=10)
                queue.raise_for_status()
                h, q = history.json(), queue.json()
                if not isinstance(h, dict) or not isinstance(q, dict) or not all(isinstance(q.get(k), list) for k in ('queue_running', 'queue_pending')):
                    raise HTTPException(409, 'No se pudo verificar el historial y la cola de ComfyUI.')
                if scene['prompt_id'] in h or q['queue_running'] or q['queue_pending']:
                    raise HTTPException(409, 'El trabajo aparece en el historial o la cola de ComfyUI no está vacía. Vuelve a revisarlo.')
                backup = project / 'recovery_backups'
                backup.mkdir(exist_ok=True)
                backup_path = backup / ('proyecto_' + uuid.uuid4().hex + '.json')
                with backup_path.open('x', encoding='utf-8') as handle:
                    handle.write(path.read_text(encoding='utf-8'))
                old = dict(scene)
                history_entries = list(old.pop('generation_history', []))
                history_entries.append(old)
                scene.clear()
                scene.update(id=scene_id, status='pending', generation_history=history_entries,
                             recovery_note={'action': 'user_confirmed_missing_output', 'at': datetime.now(timezone.utc).isoformat(), 'job_id': job['id']})
                save_json(path, data)
    except HTTPException:
        raise
    except (requests.RequestException, OSError, RuntimeError, ValueError, sqlite3.Error):
        raise HTTPException(409, 'No se pudo verificar ComfyUI o guardar la recuperación. Comprueba la conexión y que la GPU esté libre.') from None
    return {'prepared': True, 'scene_id': scene_id}
