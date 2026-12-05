import json
import sqlite3
import urllib.request
from pathlib import Path
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from backend import jobs
from backend.adapters.projects import CHANNELS, PROJECTS, project_path, media_path, details, artifacts
from backend.config import ROOT
from backend.events import after
from backend.persistence import connect
from backend.schemas import ProductionRequest, PostproductionRequest, NewProductionRequest

router = APIRouter(prefix='/api')

@router.get('/health')
def health(): return {'status': 'ok'}

@router.get('/services')
def services():
    result = {}
    for name, url in [('comfyui', 'http://127.0.0.1:8188/system_stats'), ('ollama', 'http://127.0.0.1:11434/api/tags')]:
        try:
            with urllib.request.urlopen(url, timeout=2) as response: result[name] = {'available': response.status == 200}
        except Exception: result[name] = {'available': False}
    return result

@router.get('/providers')
def providers():
    from llm_provider import load_config
    config = load_config()
    return {'mode': config.get('mode'), 'providers': [{'name': key, 'model': config.get(key, {}).get('model'), 'reasoning_effort': config.get(key, {}).get('reasoning_effort')} for key in ('local', 'remote')]}

@router.get('/channels')
def channels(): return [channel_config(key) for key in CHANNELS]

@router.get('/channels/{channel}')
def channel_config(channel: str):
    if channel not in CHANNELS: raise HTTPException(404, 'Channel not found')
    from postproduction import DEFAULTS
    descriptions = {'timo': ('Historias de aventura, valores y naturaleza.', 'story', 'I2V y sonido ambiental'), 'colombia_antano': ('Historia, cultura y memoria de Colombia.', 'topic', 'Reconstrucción histórica T2V y narración')}
    description, input_type, strategy = descriptions[channel]
    return {'id': channel, 'name': CHANNELS[channel], 'description': description, 'input_type': input_type, 'strategy': strategy, 'postproduction': DEFAULTS[channel]}

@router.get('/projects')
def projects():
    result = []
    for channel in CHANNELS:
        for p in (PROJECTS / channel).glob('*'):
            if not p.is_dir() or not (p / 'proyecto.json').is_file() or not p.resolve().is_relative_to((PROJECTS / channel).resolve()): continue
            try:
                data = json.loads((p / 'proyecto.json').read_text(encoding='utf-8'))
                images = [x for folder in ('postproduction', 'imagenes') for x in (p / folder).glob('*') if x.suffix.lower() in ('.png','.jpg','.jpeg','.webp') and x.resolve().is_relative_to(p.resolve())]
                images.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                result.append({'channel': channel, 'project': p.name, 'name': data.get('name', p.name), 'status': data.get('status'), 'thumbnail': images[0].relative_to(p).as_posix() if images else None, 'updated': (p / 'proyecto.json').stat().st_mtime})
            except (OSError, ValueError): continue
    return sorted(result, key=lambda p: p['updated'], reverse=True)

@router.get('/projects/{channel}/{project}')
def project_details(channel: str, project: str): return details(channel, project)

@router.get('/projects/{channel}/{project}/artifacts')
def project_artifacts(channel: str, project: str): return artifacts(channel, project)

@router.get('/projects/{channel}/{project}/media/{name:path}')
def media(channel: str, project: str, name: str): return FileResponse(media_path(project_path(channel, project), name), headers={'X-Content-Type-Options': 'nosniff'})

def submit(kind, request):
    project_path(request.channel, request.project)
    source = getattr(request, 'source', None)
    branding = getattr(request, 'use_channel_branding', False)
    if source: media_path(project_path(request.channel, request.project), source)
    if kind == 'postproduction' and (not source or not source.lower().endswith('.mp4')): raise HTTPException(422, 'An MP4 source is required')
    if branding and request.channel != 'colombia_antano': raise HTTPException(422, 'Branding profile is unavailable for this channel')
    try: return jobs.create(kind, request.channel, request.project, source, branding)
    except sqlite3.IntegrityError: raise HTTPException(409, 'Project already has an active or interrupted job')

@router.post('/jobs/video', status_code=202)
def video(request: ProductionRequest): return submit('video', request)

@router.post('/jobs/new-video', status_code=202)
def new_video(request: NewProductionRequest):
    if not request.text.strip(): raise HTTPException(422, 'Text is required')
    if (PROJECTS / request.channel / request.project).exists(): raise HTTPException(409, 'Project already exists')
    try: return jobs.create('new_video', request.channel, request.project, parameters={'text': request.text.strip(), 'scenes': request.scenes, 'duration': request.duration})
    except sqlite3.IntegrityError: raise HTTPException(409, 'Project already has an active or interrupted job')
@router.post('/jobs/audio', status_code=202)
def audio(request: ProductionRequest): return submit('audio', request)
@router.post('/jobs/postproduction', status_code=202)
def postproduction(request: PostproductionRequest): return submit('postproduction', request)
@router.post('/jobs/recovery', status_code=202)
def recovery(request: ProductionRequest): return submit('recovery', request)

@router.get('/jobs')
def history():
    with connect() as db: return [dict(row) for row in db.execute('SELECT * FROM jobs ORDER BY created_at DESC LIMIT 500')]
@router.get('/jobs/{job_id}')
def status(job_id: str):
    result = jobs.get(job_id)
    if not result: raise HTTPException(404, 'Job not found')
    return result
@router.post('/jobs/{job_id}/cancel')
def cancel(job_id: str):
    result = jobs.cancel(job_id)
    if not result: raise HTTPException(404, 'Job not found')
    return result
@router.post('/jobs/{job_id}/acknowledge-interruption')
def acknowledge(job_id: str):
    if not jobs.acknowledge(job_id): raise HTTPException(409, 'Job is not interrupted or its process may still be running')
    return jobs.get(job_id)
@router.get('/jobs/{job_id}/events')
def events(job_id: str, after_id: int = 0):
    status(job_id)
    return after(job_id, after_id)

@router.get('/usage')
def usage():
    path = ROOT / 'llm_spending.sqlite3'
    if not path.exists(): return {'states': []}
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        rows = db.execute('SELECT state,COUNT(*),COALESCE(SUM(amount),0) FROM calls GROUP BY state').fetchall()
    return {'states': [{'state': x[0], 'calls': x[1], 'amount_usd': x[2]} for x in rows]}

@router.websocket('/jobs/{job_id}/events')
async def websocket(ws: WebSocket, job_id: str, after_id: int = 0):
    import asyncio
    from backend.config import ORIGINS
    if not ws.client or ws.client.host not in ('127.0.0.1', '::1', 'testclient') or ws.headers.get('origin') not in ORIGINS or ws.headers.get('host', '').split(':')[0] not in ('localhost', '127.0.0.1', 'testserver') or not jobs.get(job_id):
        await ws.close(code=1008); return
    await ws.accept()
    await ws.send_json({'type': 'snapshot', 'data': jobs.get(job_id)})
    try:
        while True:
            for event in after(job_id, after_id):
                await ws.send_json(event); after_id = event['id']
            await asyncio.sleep(.4)
    except WebSocketDisconnect: pass
