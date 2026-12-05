"""Register the worker before entering any production code."""
import os
import runpy
import sys
import json
from pathlib import Path
from backend.adapters.runner import command
from backend.adapters.projects import project_path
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
    config = json.loads((ROOT / 'branding' / 'colombia_auto_postproduction.json').read_text(encoding='utf-8'))
    emit(job_id, 'stage', {'stage': 'postproduction'})
    export(project, source, row['channel'], config[row['channel']])

def safe_error(exc):
    """Return public, sanitized diagnostics without leaking provider responses or paths."""
    chain = []
    while exc is not None and len(chain) < 8:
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
    if row['kind'] == 'new_video':
        params = json.loads(row['parameters'])
        if row['channel'] == 'colombia_antano':
            from historical_topic_pipeline import produce
            produce(params['text'], name=row['project'], count=params['scenes'], duration=params['duration'])
            finish_colombia(job_id, row)
        else:
            from fabrica import ejecutar_fabrica
            ejecutar_fabrica(row['channel'], row['project'], params['text'], scenes=params['scenes'], duration=params['duration'])
        return
    args = command(dict(row))
    sys.argv = args[2:]
    runpy.run_path(args[2], run_name='__main__')
    if row['channel'] == 'colombia_antano' and row['kind'] in ('video', 'recovery'):
        finish_colombia(job_id, row)

if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except Exception as exc:
        from backend.jobs import update
        message = safe_error(exc)
        update(sys.argv[1], 'failed', message)
        emit(sys.argv[1], 'error', {'message': message})
        raise SystemExit(1) from None
