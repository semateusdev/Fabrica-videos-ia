"""Register the worker before entering any production code."""
import os
import runpy
import sys
import json
from pathlib import Path
from backend.adapters.runner import command
from backend.adapters.projects import project_path, media_path
from backend.config import ROOT
from backend.persistence import connect
from backend.events import emit, now

def finish_colombia(job_id, row):
    """Export only the verified audio delivery produced by the existing engine."""
    from postproduction import export
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        state = db.execute('SELECT state FROM jobs WHERE id=?', (job_id,)).fetchone()
        cancelled = state and state['state'] == 'cancellation_requested'
        if cancelled:
            db.execute("UPDATE jobs SET state='cancelled',updated_at=? WHERE id=?", (now(), job_id))
    if cancelled:
        emit(job_id, 'state', {'state': 'cancelled'})
        return
    project = project_path(row['channel'], row['project'])
    metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
    source = (project / metadata['final_video']).resolve()
    if not source.is_relative_to(project / 'final') or not source.is_file():
        raise ValueError('Missing verified audio delivery')
    if row['channel'] == 'colombia_antano':
        config = json.loads((ROOT / 'branding' / 'colombia_auto_postproduction.json').read_text(encoding='utf-8'))[row['channel']]
        if metadata.get('channel_snapshot'):
            from postproduction import colombia_postproduction_options
            config = colombia_postproduction_options(metadata['channel_snapshot'], config)
    else:
        config = {}  # New T2V channels use the engine's safe generic defaults.
    emit(job_id, 'stage', {'stage': 'postproduction'})
    return export(project, source, row['channel'], config)

def safe_error(exc):
    """Return public, sanitized diagnostics without leaking provider responses or paths."""
    text = str(exc)
    if text.startswith('La validación visual de Colombia falló:'):
        detail = text.split(':', 1)[1].strip()
        return 'El plan creativo no pasó la validación visual de Colombia: ' + detail + ' No se generó ningún video.'
    creative_errors = {'Creative plan has incorrect scene count or IDs': 'El plan creativo no tiene la cantidad de escenas solicitada.', 'Prompt count or IDs differ from plan': 'Los prompts no coinciden con las escenas del plan.', 'Empty scene action, narration or prompt': 'El plan creativo contiene una escena vacía o incompleta.'}
    if text in creative_errors:
        return creative_errors[text] + ' No se generó ningún video.'
    if 'narration cannot fit without exceeding' in text:
        return 'La narración no cabe en el video sin superar el límite de velocidad. Revisa audio/recovery.json y acorta el texto o amplía la duración.'
    if 'Narration exceeds the delivery duration' in text or 'Invalid narration timing' in text:
        return 'La narración no coincide con la duración del video. Revisa audio/recovery.json antes de reintentar.'
    from urllib.parse import urlsplit
    import requests
    chain = []
    if str(exc) == 'Subtitles require an audio delivery with narration':
        return 'La entrega seleccionada no tiene narración. Produce audio con narración o desactiva los subtítulos.'
    if str(exc) == 'Audio-only delivery requires an existing verified silent assembly':
        return 'El proyecto no tiene un montaje silencioso verificado para procesar solo el audio.'
    while exc is not None and len(chain) < 8:
        if isinstance(exc, requests.exceptions.ConnectionError):
            request = getattr(exc, 'request', None)
            url = urlsplit(getattr(request, 'url', '') or '')
            if url.hostname in ('127.0.0.1', 'localhost') and url.port == 8188:
                return 'No se pudo conectar a ComfyUI en el puerto 8188. Inícialo y revisa la recuperación del proyecto antes de continuar.'
            return 'No se pudo conectar a un servicio. Verifica su disponibilidad y revisa la recuperación del proyecto antes de continuar.'
        chain.extend(cls.__name__ for cls in type(exc).__mro__)
        exc = exc.__cause__ or exc.__context__
    if any(name in chain for name in ('ClientConnectorError', 'ClientConnectorDNSError', 'ClientConnectionError', 'TimeoutError')):
        return 'No se pudo conectar al servicio externo. Verifica la conexión y vuelve a intentar la etapa fallida.'
    if 'NoAudioReceived' in chain:
        return 'El servicio de voz no devolvió audio. Vuelve a intentar la narración.'
    return 'Falló la producción. Revisa los archivos de recuperación del proyecto.'

def main(job_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row or row['state'] not in ('running', 'cancellation_requested'): return
        if row['state'] == 'cancellation_requested':
            db.execute("UPDATE jobs SET state='cancelled',updated_at=? WHERE id=?", (now(), job_id))
            cancelled = True
        else:
            db.execute('UPDATE jobs SET pid=? WHERE id=?', (os.getpid(), job_id))
            cancelled = False
    if cancelled:
        emit(job_id, 'state', {'state': 'cancelled'}); return
    if row['kind'] == 'version':
        params = json.loads(row['parameters'] or '{}')
        project = project_path(row['channel'], row['project'])
        metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
        if (metadata.get('version_mode') != 'scenes' or
                metadata.get('source_project') != params.get('source_project')):
            raise ValueError('Invalid scene version project')
        from historical_topic_pipeline import resume_topic
        resume_topic(project)
        delivery = finish_colombia(job_id, row)
        try:
            from backend.delivery_events import capture_candidate
            capture_candidate(row, delivery)
        except Exception:
            emit(job_id, 'publication_preparation_unavailable', {})
        return
    if row['kind'] == 'new_video':
        params = json.loads(row['parameters'])
        snapshot = params.get('channel_snapshot')
        if row['channel'] == 'colombia_antano' or (snapshot and snapshot.get('strategy') in ('direct_t2v', 'reference_i2v') and row['channel'] != 'timo'):
            from historical_topic_pipeline import produce
            produce(params['text'], name=row['project'], count=params['scenes'], duration=params['duration'],
                    channel_snapshot=snapshot)
            delivery = finish_colombia(job_id, row)
        else:
            from fabrica import ejecutar_fabrica
            delivery = ejecutar_fabrica(row['channel'], row['project'], params['text'], scenes=params['scenes'], duration=params['duration'], channel_snapshot=snapshot)
        try:
            from backend.delivery_events import capture_candidate
            capture_candidate(row, delivery)
        except Exception:
            # Publication preparation must never turn a completed production into a failed one.
            emit(job_id, 'publication_preparation_unavailable', {})
        return
    if row['kind'] in ('audio', 'postproduction'):
        params = json.loads(row['parameters'] or '{}')
        snapshot = params.get('channel_snapshot')
        if snapshot is None:
            # Jobs written by older versions keep their original CLI behavior.
            args = command(dict(row))
            sys.argv = args[2:]
            runpy.run_path(args[2], run_name='__main__')
            return
        if snapshot.get('id') != row['channel']:
            raise ValueError('Invalid channel snapshot for delivery')
        project = project_path(row['channel'], row['project'])
        if row['kind'] == 'audio':
            if row['channel'] == 'timo':
                from audio_production import deliver_timo_audio, timo_channel_audio_settings
                deliver_timo_audio(project, timo_channel_audio_settings(snapshot))
            else:
                from audio_production import channel_audio_settings
                from historical_topic_pipeline import deliver_topic_project
                deliver_topic_project(project, audio_settings=channel_audio_settings(snapshot), reuse_only=True)
        else:
            from postproduction import channel_postproduction_options, colombia_postproduction_options, export
            source = media_path(project, row['source'])
            if row['channel'] == 'colombia_antano':
                from backend.adapters.runner import branding_config
                base = json.loads(branding_config(project, source).read_text(encoding='utf-8'))[row['channel']] if row['branding'] else {}
                options = colombia_postproduction_options(snapshot, base)
                if not row['branding']: options['branding'] = None
            else:
                options = channel_postproduction_options(snapshot)
            export(project, source, row['channel'], options)
        return
    args = command(dict(row))
    sys.argv = args[2:]
    runpy.run_path(args[2], run_name='__main__')
    if row['kind'] in ('video', 'recovery'):
        project = project_path(row['channel'], row['project'])
        metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
        if row['channel'] == 'colombia_antano' or metadata.get('pipeline') in ('historical_t2v_v1', 'reference_i2v_v1'):
            finish_colombia(job_id, row)

def run_job(job_id):
    try:
        main(job_id)
    except Exception as exc:
        from backend.jobs import update
        message = safe_error(exc)
        update(job_id, 'failed', message)
        emit(job_id, 'error', {'message': message})
        raise SystemExit(1) from None

if __name__ == '__main__':
    # CLI entry points may replace sys.argv before raising an exception.
    run_job(sys.argv[1])
