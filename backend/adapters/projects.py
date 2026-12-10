import json
import math
from datetime import datetime, timezone
from pathlib import Path
from fastapi import HTTPException
from backend.config import PROJECTS
from project_manager import CHANNELS

MEDIA = {'.mp4', '.mov', '.webm', '.wav', '.mp3', '.flac', '.m4a', '.png', '.jpg', '.jpeg', '.webp', '.srt'}

def project_path(channel, project):
    from backend.channel_registry import get
    if (not channel or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_' for c in channel) or
            get(channel) is None or not project or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in project)):
        raise HTTPException(404, 'Project not found')
    root = PROJECTS.resolve()
    path = (root / channel / project).resolve()
    if not path.is_relative_to(root / channel) or not (path / 'proyecto.json').is_file():
        raise HTTPException(404, 'Project not found')
    return path

def media_path(project, name):
    path = (project / name).resolve()
    if not path.is_relative_to(project) or path.suffix.lower() not in MEDIA or not path.is_file():
        raise HTTPException(404, 'Artifact not found')
    return path

def read_json(path):
    if not path.is_file(): return {}
    return json.loads(path.read_text(encoding='utf-8'))

def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _generation_timing(state, clip, next_submitted):
    explicit = state.get('generation_seconds')
    if isinstance(explicit, (int, float)) and math.isfinite(explicit) and explicit >= 0:
        return round(float(explicit), 3), False
    minutes = state.get('duration_minutes')
    if isinstance(minutes, (int, float)) and math.isfinite(minutes) and minutes >= 0:
        return round(float(minutes) * 60, 3), False
    submitted = _timestamp(state.get('submitted_at'))
    completed = _timestamp(state.get('completed_at'))
    if submitted and completed and completed >= submitted:
        return round((completed - submitted).total_seconds(), 3), False
    if submitted and next_submitted and next_submitted >= submitted:
        return round((next_submitted - submitted).total_seconds(), 3), True
    if submitted and clip is not None and clip.is_file():
        modified = datetime.fromtimestamp(clip.stat().st_mtime, tz=timezone.utc)
        if modified >= submitted:
            return round((modified - submitted).total_seconds(), 3), True
    return None, False


def details(channel, project):
    path = project_path(channel, project)
    metadata = read_json(path / 'proyecto.json')
    scenes = read_json(path / 'escenas.json').get('scenes', [])
    states = {str(x.get('id')): x for x in metadata.get('scenes', []) if isinstance(x, dict)}
    ordered = [states.get(str(s.get('id')), {}) for s in scenes]
    enriched = []
    for index, scene in enumerate(scenes):
        state = ordered[index]
        scene_id = scene.get('id')
        clip = None
        if isinstance(scene_id, int):
            name = state.get('clip') or f'videos/escena_{scene_id:03d}.mp4'
            candidate = (path / name).resolve()
            if candidate.is_relative_to(path):
                clip = candidate
        next_submitted = None
        if index + 1 < len(ordered):
            next_submitted = _timestamp(ordered[index + 1].get('submitted_at'))
        seconds, estimated = _generation_timing(state, clip, next_submitted)
        row = {**scene, 'status': state.get('status')}
        for key in ('submitted_at', 'completed_at', 'requested_duration_seconds',
                    'generated_duration_seconds', 'duration_minutes', 'revision'):
            if state.get(key) is not None:
                row[key] = state[key]
        if seconds is not None:
            row['generation_seconds'] = seconds
            row['generation_time_estimated'] = estimated
        enriched.append(row)
    timings = [s['generation_seconds'] for s in enriched if isinstance(s.get('generation_seconds'), (int, float))]
    story = path / 'historia.txt'
    return {'channel': channel, 'project': project, 'name': metadata.get('name'),
            'status': metadata.get('status'), 'created_at': metadata.get('created_at'),
            'story': story.read_text(encoding='utf-8') if story.is_file() else '',
            'scenes': enriched,
            'total_generation_seconds': round(sum(timings), 3) if timings else None,
            'timed_scene_count': len(timings),
            'generation_time_estimated': any(s.get('generation_time_estimated') for s in enriched),
            'version': metadata.get('version', 1),
            'version_mode': metadata.get('version_mode'),
            'source_project': metadata.get('source_project'),
            'partial_version_available': metadata.get('pipeline') in ('historical_t2v_v1', 'reference_i2v_v1')}

def artifacts(channel, project):
    path = project_path(channel, project)
    return [{'path': p.relative_to(path).as_posix(), 'size': p.stat().st_size}
            for p in path.rglob('*') if p.is_file() and p.suffix.lower() in MEDIA and p.resolve().is_relative_to(path)]
