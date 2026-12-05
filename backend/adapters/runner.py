"""Invoke existing engine entry points in an isolated worker process."""
import sys
import json
from pathlib import Path
from backend.config import ROOT
from backend.adapters.projects import project_path, media_path

def branding_config(project, source):
    """Keep the historic plazas crop limited to the exact disclosed master."""
    if project.name == 'plazas_50':
        try:
            audio = json.loads(source.with_suffix('.audio.json').read_text(encoding='utf-8'))
            assembly = json.loads((project / 'final' / 'video_final_reconstruccion.assembly.json').read_text(encoding='utf-8'))
            if (assembly.get('presentation_policy') == 'disclosure_mute_v1' and
                    audio['fingerprint']['base_sha256'] == assembly['final_sha256']):
                return ROOT / 'branding' / 'colombia_postproduction.json'
        except (OSError, ValueError, KeyError):
            pass
    return ROOT / 'branding' / 'colombia_auto_postproduction.json'

def command(job):
    project = project_path(job['channel'], job['project'])
    python = sys.executable
    if job['kind'] in ('video', 'recovery'):
        return [python, '-u', str(ROOT / 'fabrica.py'), '--reanudar', str(project)]
    if job['kind'] == 'audio':
        return [python, '-u', str(ROOT / 'audio_production.py'), str(project)]
    source = media_path(project, job['source'])
    args = [python, '-u', str(ROOT / 'postproduction.py'), str(project), str(source), '--channel', job['channel']]
    if job['branding']:
        args += ['--config', str(branding_config(project, source))]
    return args
