import json
import sqlite3
import urllib.request
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from backend import jobs
from backend.adapters.projects import CHANNELS, PROJECTS, project_path, media_path, details, artifacts
from backend.config import ROOT
from backend.events import after
from backend.persistence import connect
from backend.recycle_bin import send_to_recycle_bin
from backend.schemas import (ProductionRequest, PostproductionRequest, NewProductionRequest, ChannelCreate, ChannelDraft,
                             ChannelUpdate, ChannelRevision, ChannelDuplicate, ChannelView, ChannelRevisionView,
                             ChannelTemplateView, StrategyCapability, ChannelModelsView, ChannelAssetPage,
                             ProjectVersionRequest)
from backend import channel_registry
from backend import channel_assets
from backend import recovery as scene_recovery
from backend import project_versions
from pydantic import BaseModel, ConfigDict, Field

class SceneRetryConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scene_id: int = Field(ge=1, le=1000)
    output_absent: bool

class ProjectReference(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    channel: str = Field(pattern=r'^[a-z0-9]+(?:_[a-z0-9]+)*$', max_length=64)
    project: str = Field(pattern=r'^[a-zA-Z0-9_-]+$', max_length=80)

class ProjectDeletion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    projects: list[ProjectReference] = Field(min_length=1, max_length=200)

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

@router.post('/services/comfyui/start')
def start_comfyui():
    from backend import comfy_start
    try: return {'status': comfy_start.start()}
    except RuntimeError as exc: raise HTTPException(503, str(exc)) from None

@router.get('/providers')
def providers():
    from llm_provider import load_config
    config = load_config()
    return {'mode': config.get('mode'), 'providers': [{'name': key, 'model': config.get(key, {}).get('model'), 'reasoning_effort': config.get(key, {}).get('reasoning_effort')} for key in ('local', 'remote')]}

@router.get('/llm-options', response_model=ChannelModelsView)
def llm_options():
    from llm_provider import configured_channel_models, load_config
    return {'models': configured_channel_models(load_config())}

def validate_channel_options(request, channel_id=None):
    if channel_id != 'timo':
        from production_strategies import strategy
        capability = strategy(request.strategy)
        if not capability['available_for_new_channels'] and channel_id not in ('colombia_antano',):
            raise HTTPException(422, [{'loc':['body','strategy'], 'msg':'Production strategy is unavailable', 'type':'value_error'}])
        if request.input_type not in capability['input_types']:
            raise HTTPException(422, [{'loc':['body','input_type'], 'msg':'Input type is incompatible with the strategy', 'type':'value_error'}])
        if request.generation_format not in capability['generation_format_ids']:
            raise HTTPException(422, [{'loc':['body','generation_format'], 'msg':'Generation format is incompatible with the strategy', 'type':'value_error'}])
        limits = capability['duration_seconds']
        if not limits['min'] <= request.default_scene_duration <= limits['max']:
            raise HTTPException(422, [{'loc':['body','default_scene_duration'], 'msg':'Duration is incompatible with the strategy', 'type':'value_error'}])
        if capability.get('lora_options') and request.i2v_lora not in capability['lora_options']:
            raise HTTPException(422, [{'loc':['body','i2v_lora'], 'msg':'LoRA is incompatible with the strategy', 'type':'value_error'}])
    if request.cover: channel_assets.cover_path(request.cover)
    if request.reference_image: channel_assets.reference_path(request.reference_image)
    if request.watermark: channel_assets.watermark_path(request.watermark)
    if request.watermark_enabled and not request.watermark:
        raise HTTPException(422, [{'loc':['body','watermark'], 'msg':'Watermark image is required when enabled', 'type':'value_error'}])
    if request.ambience_asset: channel_assets.sound_path(request.ambience_asset)
    for asset in request.effect_assets.values(): channel_assets.sound_path(asset)
    if request.llm_provider or request.llm_model or request.llm_reasoning or request.llm_max_tokens is not None:
        from llm_provider import ProviderError, load_config, validate_channel_llm
        try: validate_channel_llm(load_config(), request.model_dump())
        except ProviderError as exc:
            raise HTTPException(422, [{'loc': ['body', 'llm_model'], 'msg': str(exc), 'type': 'value_error'}]) from None

@router.get('/production-strategies', response_model=list[StrategyCapability])
def production_strategies():
    from production_strategies import capabilities
    return capabilities()

@router.get('/channel-templates', response_model=list[ChannelTemplateView])
def channel_templates():
    presets = [
        ('custom', 'Canal personalizado', {}),
        ('historical', 'Reconstrucción histórica', {'theme': 'Historia', 'objectives': 'Crear reconstrucciones ilustrativas respetando lugar y época.', 'narrative_tone': 'Cercano y respetuoso'}),
        ('character', 'Animación de personajes', {'theme': 'Animación', 'input_type': 'story', 'strategy': 'reference_i2v', 'objectives': 'Contar aventuras centradas en personajes.', 'character_consistency': 'Mantener descripciones consistentes en cada escena.'}),
        ('mystery', 'Misterio y narración', {'theme': 'Misterio', 'objectives': 'Explorar preguntas y misterios sin presentar especulaciones como hechos.', 'narrative_tone': 'Curioso y evocador', 'storytelling_style': 'Planteamiento, exploración y cierre abierto'}),
    ]
    return [{'id': ident, 'name': name, 'settings': ChannelDraft(name=name, **options).model_dump()} for ident, name, options in presets]

@router.get('/channels', response_model=list[ChannelView])
def channels(): return channel_registry.list_channels()

@router.post('/channel-assets/{kind}', status_code=201)
async def upload_channel_image(kind: str, request: Request):
    if kind not in ('covers', 'references', 'watermarks', 'sounds'): raise HTTPException(404, 'Asset type not found')
    content_type = request.headers.get('content-type', '').split(';', 1)[0]
    valid_types = ('audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/flac', 'audio/x-flac', 'application/octet-stream') if kind == 'sounds' else ('image/png', 'image/jpeg', 'image/webp')
    if content_type not in valid_types: raise HTTPException(415, 'Unsupported asset content type')
    maximum = channel_assets.MAX_SOUND_BYTES if kind == 'sounds' else channel_assets.MAX_BYTES
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > maximum: raise HTTPException(413, 'Asset is too large')
    return {'id': channel_assets.save_sound(data) if kind == 'sounds' else channel_assets.save_image(data, kind)}

@router.get('/channel-assets/{kind}', response_model=ChannelAssetPage)
def list_channel_assets(kind: str, after: str | None = None, limit: int = Query(default=50, ge=1, le=100)):
    if kind not in ('covers', 'references', 'watermarks', 'sounds'): raise HTTPException(404, 'Asset type not found')
    return channel_assets.list_assets(kind, after, limit)

@router.get('/channel-assets/{kind}/{name}')
def get_channel_image(kind: str, name: str):
    if kind not in ('covers', 'references', 'watermarks', 'sounds'): raise HTTPException(404, 'Asset type not found')
    path = channel_assets.sound_path(name) if kind == 'sounds' else channel_assets.watermark_path(name) if kind == 'watermarks' else channel_assets.image_path(name, kind)
    media_type = {'.png':'image/png', '.jpg':'image/jpeg', '.webp':'image/webp', '.wav':'audio/wav', '.mp3':'audio/mpeg', '.flac':'audio/flac'}[path.suffix]
    return FileResponse(path, media_type=media_type, headers={'X-Content-Type-Options': 'nosniff'})

@router.post('/channels', status_code=201, response_model=ChannelView)
def create_channel(request: ChannelCreate):
    validate_channel_options(request, request.id)
    try: return channel_registry.create(request)
    except sqlite3.IntegrityError: raise HTTPException(409, 'Channel identifier already exists')

@router.post('/channels/validate')
def validate_channel(request: ChannelCreate):
    validate_channel_options(request, request.id)
    if channel_registry.get(request.id): raise HTTPException(409, 'Channel identifier already exists')
    return {'valid': True, 'channel': request.model_dump()}

@router.get('/channels/{channel}', response_model=ChannelView)
def channel_config(channel: str):
    result = channel_registry.get(channel)
    if result is None: raise HTTPException(404, 'Channel not found')
    return result

@router.get('/channels/{channel}/revisions', response_model=list[ChannelRevisionView])
def channel_revisions(channel: str):
    try: return channel_registry.revisions(channel)
    except KeyError: raise HTTPException(404, 'Channel not found')

@router.get('/channels/{channel}/revisions/{revision}', response_model=ChannelRevisionView)
def channel_revision(channel: str, revision: int):
    result = next((item for item in channel_revisions(channel) if item['revision'] == revision), None)
    if result is None: raise HTTPException(404, 'Channel revision not found')
    return result

@router.post('/channels/{channel}/validate')
def validate_channel_update(channel: str, request: ChannelUpdate):
    current = channel_registry.get(channel)
    if current is None: raise HTTPException(404, 'Channel not found')
    if current['revision'] != request.revision: raise HTTPException(409, 'Configuration changed; reload before saving')
    validate_channel_options(request, channel)
    try: channel_registry.validate_legacy_configuration(channel, request, current)
    except ValueError as exc:
        raise HTTPException(422, [{'loc':['body'], 'msg':str(exc), 'type':'value_error'}]) from None
    return {'valid':True}

@router.put('/channels/{channel}', response_model=ChannelView)
def update_channel(channel: str, request: ChannelUpdate):
    validate_channel_options(request, channel)
    try: return channel_registry.update(channel, request.revision, request)
    except KeyError: raise HTTPException(404, 'Channel not found')
    except ValueError as exc: raise HTTPException(422, [{'loc':['body'], 'msg':str(exc), 'type':'value_error'}]) from None
    except sqlite3.IntegrityError: raise HTTPException(409, 'Configuration changed; reload before saving')

@router.post('/channels/{channel}/duplicate', status_code=201, response_model=ChannelView)
def duplicate_channel(channel: str, request: ChannelDuplicate):
    source = channel_config(channel)
    fields = {key: source[key] for key in ChannelCreate.model_fields if key not in ('id', 'name')}
    draft = ChannelCreate(id=request.id, name=request.name, **fields)
    validate_channel_options(draft, draft.id)
    try: return channel_registry.create(draft)
    except sqlite3.IntegrityError: raise HTTPException(409, 'Channel identifier already exists')

def set_archived(channel, request, archived):
    try: return channel_registry.update(channel, request.revision, archived=archived)
    except KeyError: raise HTTPException(404, 'Channel not found')
    except sqlite3.IntegrityError: raise HTTPException(409, 'Configuration changed; reload before saving')

@router.post('/channels/{channel}/archive', response_model=ChannelView)
def archive_channel(channel: str, request: ChannelRevision): return set_archived(channel, request, True)

@router.post('/channels/{channel}/restore', response_model=ChannelView)
def restore_channel(channel: str, request: ChannelRevision): return set_archived(channel, request, False)

@router.get('/projects')
def projects():
    result = []
    for channel in (item['id'] for item in channel_registry.list_channels()):
        for p in (PROJECTS / channel).glob('*'):
            if not p.is_dir() or not (p / 'proyecto.json').is_file() or not p.resolve().is_relative_to((PROJECTS / channel).resolve()): continue
            try:
                data = json.loads((p / 'proyecto.json').read_text(encoding='utf-8'))
                images = [x for folder in ('postproduction', 'imagenes') for x in (p / folder).glob('*') if x.suffix.lower() in ('.png','.jpg','.jpeg','.webp') and x.resolve().is_relative_to(p.resolve())]
                images.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                result.append({'channel': channel, 'project': p.name, 'name': data.get('name', p.name), 'status': data.get('status'), 'thumbnail': images[0].relative_to(p).as_posix() if images else None, 'updated': (p / 'proyecto.json').stat().st_mtime})
            except (OSError, ValueError): continue
    return sorted(result, key=lambda p: p['updated'], reverse=True)

@router.post('/projects/delete')
def delete_projects(request: ProjectDeletion):
    deleted = []
    failed = []
    root = PROJECTS.resolve()
    for reference in request.projects:
        item = {'channel': reference.channel, 'project': reference.project}
        try:
            path = project_path(reference.channel, reference.project)
        except HTTPException:
            failed.append({**item, 'reason': 'not_found'})
            continue
        if not path.is_relative_to(root):
            failed.append({**item, 'reason': 'not_found'})
            continue
        try:
            with connect() as db:
                active = db.execute(
                    "SELECT state,pid FROM jobs WHERE channel=? AND project=? AND state IN "
                    "('queued','running','cancellation_requested','interrupted') "
                    "ORDER BY created_at DESC LIMIT 1",
                    (reference.channel, reference.project)
                ).fetchone()
        except sqlite3.Error:
            failed.append({**item, 'reason': 'storage_error'})
            continue
        if active and (active['state'] != 'interrupted' or (active['pid'] and jobs.pid_alive(active['pid']))):
            failed.append({**item, 'reason': 'active_job'})
            continue
        try:
            send_to_recycle_bin(path)
        except OSError:
            failed.append({**item, 'reason': 'recycle_failed'})
            continue
        deleted.append(item)
    return {'deleted': deleted, 'failed': failed}


@router.post('/projects/version', status_code=202)
def create_project_version(request: ProjectVersionRequest):
    channel_registry.initialize()
    try:
        if request.mode == 'full':
            plan = project_versions.full_version_plan(request.channel, request.project)
            return jobs.create('new_video', request.channel, plan['project'],
                               parameters={'text': plan['text'], 'scenes': plan['scenes'],
                                           'duration': plan['duration']}, snapshot_channel=True)
        prepared = project_versions.prepare_scene_version(request.channel, request.project, request.scenes)
        try:
            return jobs.create('version', request.channel, prepared['project'],
                               parameters={'source_project': request.project,
                                           'source_version': prepared['source_version'],
                                           'scenes': prepared['scene_ids']})
        except Exception:
            project_versions.discard_prepared(prepared)
            raise
    except LookupError:
        raise HTTPException(404, 'Channel not found') from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except sqlite3.IntegrityError:
        raise HTTPException(409, 'La nueva versión ya tiene un trabajo activo') from None

@router.get('/projects/{channel}/{project}')
def project_details(channel: str, project: str): return details(channel, project)

@router.get('/projects/{channel}/{project}/artifacts')
def project_artifacts(channel: str, project: str): return artifacts(channel, project)

@router.get('/projects/{channel}/{project}/media/{name:path}')
def media(channel: str, project: str, name: str): return FileResponse(media_path(project_path(channel, project), name), headers={'X-Content-Type-Options': 'nosniff'})

def _recover_missing_project(request):
    """Retry a failed new-video production that never created its project."""
    with connect() as db:
        row = db.execute(
            "SELECT parameters FROM jobs WHERE channel=? AND project=? AND kind='new_video' "
            "AND state IN ('failed','cancelled') ORDER BY created_at DESC LIMIT 1",
            (request.channel, request.project)).fetchone()
    if not row:
        raise HTTPException(409, 'No hay una producci\u00f3n fallida que se pueda reintentar para este proyecto.')
    try:
        parameters = json.loads(row['parameters'] or '{}')
    except (TypeError, ValueError):
        parameters = {}
    text, scenes, duration = parameters.get('text'), parameters.get('scenes'), parameters.get('duration')
    snapshot = parameters.get('channel_snapshot')
    valid = (isinstance(text, str) and text.strip() and type(scenes) is int and 1 <= scenes <= 20
             and type(duration) is int and 1 <= duration <= 60 and isinstance(snapshot, dict))
    if not valid:
        raise HTTPException(409, 'La producci\u00f3n anterior no conserva el tema ni la configuraci\u00f3n necesarios para reintentarse. Crea un video nuevo con el mismo tema.')
    path = PROJECTS / request.channel / request.project
    if path.exists() and not (path / 'proyecto.json').is_file():
        raise HTTPException(409, 'El proyecto qued\u00f3 parcialmente creado. Revisa su carpeta antes de reintentar la producci\u00f3n.')
    try:
        return jobs.create('new_video', request.channel, request.project,
                           parameters={'text': text.strip(), 'scenes': scenes, 'duration': duration},
                           stored_snapshot=snapshot)
    except LookupError:
        raise HTTPException(404, 'Channel not found')
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except sqlite3.IntegrityError:
        raise HTTPException(409, 'Project already has an active or interrupted job')

def submit(kind, request):
    if kind == 'recovery' and not (PROJECTS / request.channel / request.project / 'proyecto.json').is_file():
        return _recover_missing_project(request)
    project = project_path(request.channel, request.project)
    source = getattr(request, 'source', None)
    branding = getattr(request, 'use_channel_branding', False)
    if source: media_path(project_path(request.channel, request.project), source)
    if kind == 'postproduction' and (not source or not source.lower().endswith('.mp4')): raise HTTPException(422, 'An MP4 source is required')
    if branding and request.channel != 'colombia_antano': raise HTTPException(422, 'Branding profile is unavailable for this channel')
    metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
    snapshot = metadata.get('channel_snapshot')
    parameters = {'project_channel_snapshot': snapshot} if isinstance(snapshot, dict) else None
    try: return jobs.create(kind, request.channel, request.project, source, branding, parameters, snapshot_channel=True)
    except LookupError: raise HTTPException(404, 'Channel not found')
    except ValueError as exc: raise HTTPException(409, str(exc))
    except sqlite3.IntegrityError: raise HTTPException(409, 'Project already has an active or interrupted job')

@router.post('/jobs/video', status_code=202)
def video(request: ProductionRequest): return submit('video', request)

@router.post('/jobs/new-video', status_code=202)
def new_video(request: NewProductionRequest):
    if not request.text.strip(): raise HTTPException(422, 'Text is required')
    channel_registry.initialize()
    if (PROJECTS / request.channel / request.project).exists(): raise HTTPException(409, 'Project already exists')
    try: return jobs.create('new_video', request.channel, request.project, parameters={'text': request.text.strip(), 'scenes': request.scenes, 'duration': request.duration}, snapshot_channel=True)
    except LookupError: raise HTTPException(404, 'Channel not found')
    except ValueError as exc: raise HTTPException(409, str(exc))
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
@router.get('/jobs/{job_id}/diagnosis')
def job_diagnosis(job_id: str):
    job = status(job_id)
    diagnosis = None
    recovery_summary = None
    try: diagnosis = scene_recovery.diagnosis(job)
    except (OSError, ValueError, HTTPException): pass
    try: recovery_summary = scene_recovery.summary(job)
    except (OSError, ValueError, HTTPException): pass
    return {'diagnosis': diagnosis, 'recovery': recovery_summary}

@router.post('/jobs/{job_id}/prepare-scene-retry')
def prepare_scene_retry(job_id: str, request: SceneRetryConfirmation):
    return scene_recovery.prepare_retry(status(job_id), request.scene_id, request.output_absent)
@router.post('/jobs/{job_id}/cancel')
def cancel(job_id: str):
    result = jobs.cancel(job_id)
    if not result: raise HTTPException(404, 'Job not found')
    return result
@router.post('/jobs/{job_id}/acknowledge-interruption')
def acknowledge(job_id: str):
    if not jobs.acknowledge(job_id):
        job = jobs.get(job_id)
        if job and job['state'] == 'interrupted' and jobs.pid_alive(job['pid']):
            raise HTTPException(409, 'La producción sigue activa. Espera a que termine o solicita la cancelación.')
        raise HTTPException(409, 'El trabajo no está interrumpido o ya fue reconocido.')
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

@router.get('/usage/analytics')
def usage_analytics():
    from backend.analytics import summary
    return summary(ROOT / 'llm_spending.sqlite3', PROJECTS)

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
