import json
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

def details(channel, project):
    path = project_path(channel, project)
    metadata = read_json(path / 'proyecto.json')
    scenes = read_json(path / 'escenas.json').get('scenes', [])
    statuses = {str(x.get('id')): x.get('status') for x in metadata.get('scenes', [])}
    story = path / 'historia.txt'
    return {'channel': channel, 'project': project, 'name': metadata.get('name'), 'status': metadata.get('status'), 'story': story.read_text(encoding='utf-8') if story.is_file() else '',
            'scenes': [{**s, 'status': statuses.get(str(s.get('id')))} for s in scenes]}

def artifacts(channel, project):
    path = project_path(channel, project)
    return [{'path': p.relative_to(path).as_posix(), 'size': p.stat().st_size}
            for p in path.rglob('*') if p.is_file() and p.suffix.lower() in MEDIA and p.resolve().is_relative_to(path)]
