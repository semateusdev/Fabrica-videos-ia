"""Invoke existing engine entry points in an isolated worker process."""
import sys
from pathlib import Path
from backend.config import ROOT
from backend.adapters.projects import project_path, media_path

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
        args += ['--config', str(ROOT / 'branding' / 'colombia_postproduction.json')]
    return args
