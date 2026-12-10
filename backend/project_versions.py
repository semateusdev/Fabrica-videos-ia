"""Create non-destructive project versions for full or per-scene regeneration."""
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from backend.adapters.projects import project_path
from backend.persistence import connect
from generar_proyecto import save_json

SCENE_PIPELINES = ('historical_t2v_v1', 'reference_i2v_v1')
ACTIVE_STATES = ('queued', 'running', 'cancellation_requested')


def _source(channel, project):
    path = project_path(channel, project)
    try:
        metadata = json.loads((path / 'proyecto.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise HTTPException(409, 'No se pudo leer el proyecto de origen.') from None
    if not isinstance(metadata, dict):
        raise HTTPException(409, 'El proyecto de origen no es válido.')
    return path, metadata


def _reject_active_source(channel, project):
    from backend.jobs import pid_alive
    with connect() as db:
        rows = db.execute(
            "SELECT state,pid FROM jobs WHERE channel=? AND project=? AND state IN "
            "('queued','running','cancellation_requested','interrupted')",
            (channel, project),
        ).fetchall()
    if any(row['state'] in ACTIVE_STATES or (row['state'] == 'interrupted' and pid_alive(row['pid'])) for row in rows):
        raise HTTPException(409, 'El proyecto de origen tiene un trabajo activo o interrumpido.')


def _safe_slug(value):
    slug = re.sub(r'[^a-z0-9]+', '_', str(value or '').lower()).strip('_')
    slug = re.sub(r'_+', '_', slug)
    return slug or 'video'


def _base_and_version(metadata, project):
    version = metadata.get('version')
    if type(version) is not int or version < 1:
        match = re.search(r'_v(\d+)$', project)
        version = int(match.group(1)) if match else 1
    base = metadata.get('version_base')
    if not isinstance(base, str) or not base:
        base = re.sub(r'_v\d+$', '', project) if re.search(r'_v\d+$', project) else project
    return _safe_slug(base), version


def _next_target(parent, base, version):
    for number in range(version + 1, 1000):
        suffix = f'_v{number}'
        candidate = base[:max(1, 80 - len(suffix))].rstrip('_') + suffix
        if candidate != base and not (parent / candidate).exists():
            return candidate, number
    raise HTTPException(409, 'No hay un nombre libre para la nueva versión.')


def _text_value(path, metadata):
    topic = metadata.get('topic')
    if isinstance(topic, str) and topic.strip():
        return topic.strip()
    story = path / 'historia.txt'
    if story.is_file():
        return story.read_text(encoding='utf-8').strip()
    return ''


def full_version_plan(channel, project):
    """Return the request needed to run the complete creative flow again."""
    _reject_active_source(channel, project)
    source, metadata = _source(channel, project)
    text = _text_value(source, metadata)
    request = metadata.get('production_request') if isinstance(metadata.get('production_request'), dict) else {}
    scenes = metadata.get('scene_count', request.get('scenes'))
    duration = metadata.get('duration_per_scene', request.get('duration'))
    if type(scenes) is not int or not 1 <= scenes <= 20:
        scenes = len(metadata.get('scenes') or [])
    if type(duration) is not int or not 1 <= duration <= 60:
        scenes_file = source / 'escenas.json'
        try:
            planned = json.loads(scenes_file.read_text(encoding='utf-8')).get('scenes', [])
            duration = planned[0].get('duration_seconds') if planned else None
        except (OSError, ValueError, AttributeError):
            duration = None
    if not text or len(text) > 12000:
        raise HTTPException(422, 'El proyecto no tiene un tema válido para crear una versión completa.')
    if type(scenes) is not int or not 1 <= scenes <= 20 or type(duration) is not int or not 1 <= duration <= 60:
        raise HTTPException(422, 'El proyecto no tiene escenas o duración válidas para crear una versión completa.')
    base, version = _base_and_version(metadata, project)
    target, target_version = _next_target(source.parent, base, version)
    return {'project': target, 'version': target_version, 'text': text, 'scenes': scenes, 'duration': duration}


def _link_or_copy(source, target):
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def _next_clip(target, scene_id, revision):
    while revision < 1000:
        name = f'videos/escena_{scene_id:03d}_r{revision:02d}.mp4'
        if not (target / name).exists():
            return name, revision
        revision += 1
    raise HTTPException(409, 'No hay un nombre libre para el nuevo clip de escena.')


def prepare_scene_version(channel, project, scene_ids):
    """Copy a completed T2V project and reset only the selected scenes."""
    from backend.channel_registry import get
    channel_config = get(channel)
    if channel_config and channel_config.get('archived'):
        raise HTTPException(409, 'El canal está archivado; restáuralo para crear una nueva versión.')
    ids = sorted(set(scene_ids))
    if not ids or any(type(value) is not int or value < 1 for value in ids):
        raise HTTPException(422, 'Selecciona al menos una escena válida para regenerar.')
    _reject_active_source(channel, project)
    source, metadata = _source(channel, project)
    if metadata.get('pipeline') not in SCENE_PIPELINES:
        raise HTTPException(422, 'La regeneración por escenas solo está disponible para proyectos de video T2V.')
    try:
        scenes = json.loads((source / 'escenas.json').read_text(encoding='utf-8')).get('scenes', [])
    except (OSError, ValueError, AttributeError):
        raise HTTPException(422, 'El proyecto no tiene un plan de escenas válido.') from None
    plan_ids = {scene.get('id') for scene in scenes if isinstance(scene, dict) and type(scene.get('id')) is int}
    scene_by_id = {scene['id']: scene for scene in scenes if isinstance(scene, dict) and type(scene.get('id')) is int}
    states = [state for state in metadata.get('scenes', []) if isinstance(state, dict) and type(state.get('id')) is int]
    if not plan_ids or plan_ids != {state['id'] for state in states}:
        raise HTTPException(409, 'El plan de escenas y el proyecto no coinciden.')
    if not set(ids) <= plan_ids:
        raise HTTPException(422, 'Alguna escena seleccionada no existe en el proyecto.')
    by_id = {state['id']: state for state in states}
    if any(state.get('status') != 'completed' for state in states):
        raise HTTPException(422, 'La versión por escenas requiere que todas las escenas estén completadas.')
    if any(by_id[scene_id].get('status') != 'completed' for scene_id in ids):
        raise HTTPException(422, 'Solo se pueden regenerar escenas completadas.')
    for state in states:
        if state['id'] in ids or state.get('status') != 'completed':
            continue
        prompt = state.get('prompt')
        planned = scene_by_id[state['id']].get('t2v_prompt_en')
        if prompt is not None and prompt != planned:
            raise HTTPException(409, 'Una escena completada no coincide con el plan actual y se regeneraría sin haberla seleccionado.')
    for state in states:
        clip = (source / state.get('clip', f"videos/escena_{state['id']:03d}.mp4")).resolve()
        if not clip.is_relative_to(source) or not clip.is_file():
            raise HTTPException(422, 'El proyecto de origen tiene escenas completadas sin archivo verificable.')

    base, source_version = _base_and_version(metadata, project)
    target_name, target_version = _next_target(source.parent, base, source_version)
    target = source.parent / target_name
    try:
        target.mkdir()
    except FileExistsError:
        raise HTTPException(409, 'Otra solicitud reservó el nombre de la nueva versión; vuelve a intentar.') from None
    except OSError:
        raise HTTPException(409, 'No se pudo reservar el nombre de la nueva versión.') from None
    try:
        shutil.copytree(source, target, copy_function=_link_or_copy, dirs_exist_ok=True)
    except OSError:
        shutil.rmtree(target, ignore_errors=True)
        raise HTTPException(409, 'No se pudo copiar el proyecto para la nueva versión.') from None

    try:
        new_metadata = dict(metadata)
        new_metadata['name'] = f"{metadata.get('name') or project} v{target_version}"
        new_metadata['version'] = target_version
        new_metadata['version_base'] = base
        new_metadata['source_project'] = project
        new_metadata['source_version'] = source_version
        new_metadata['version_mode'] = 'scenes'
        new_metadata['version_scenes'] = ids
        new_metadata['created_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        new_metadata['status'] = 'version_pending'
        new_metadata.pop('final_video', None)
        new_metadata.pop('delivery_manifest', None)
        new_metadata.pop('error', None)
        new_states = []
        for state in states:
            if state['id'] not in ids:
                preserved = dict(state)
                if preserved.get('prompt') is None:
                    preserved['prompt'] = scene_by_id[state['id']].get('t2v_prompt_en')
                new_states.append(preserved)
                continue
            old = dict(state)
            history = list(old.pop('generation_history', []))
            history.append(old)
            revisions = [old.get('revision', 1)] + [entry.get('revision', 1) for entry in history if isinstance(entry, dict)]
            revision = max(value for value in revisions if type(value) is int) + 1
            clip_name, revision = _next_clip(target, state['id'], revision)
            new_states.append({'id': state['id'], 'status': 'pending', 'revision': revision,
                               'clip': clip_name, 'generation_history': history})
        new_metadata['scenes'] = new_states
        save_json(target / 'proyecto.json', new_metadata)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {'project': target_name, 'path': target, 'source_path': source,
            'version': target_version, 'source_version': source_version, 'scene_ids': ids}


def discard_prepared(result):
    """Remove only a copied target when its job could not be registered."""
    target = result.get('path') if isinstance(result, dict) else None
    source = result.get('source_path') if isinstance(result, dict) else None
    if (isinstance(target, Path) and isinstance(source, Path) and target.parent == source.parent
            and target.name.startswith(source.name + '_v') and target.exists()):
        shutil.rmtree(target, ignore_errors=True)
