import json
import os
import sqlite3
import subprocess
import threading
import time
import uuid
import sys
from backend.adapters.projects import artifacts, details
from backend.config import ROOT
from backend.events import emit, now
from backend.persistence import connect, initialize

def get(job_id):
    with connect() as db:
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    return dict(row) if row else None

def update(job_id, state, error=None, pid=None):
    with connect() as db:
        db.execute('UPDATE jobs SET state=?,updated_at=?,error=?,pid=? WHERE id=?', (state, now(), error, pid, job_id))
    emit(job_id, 'state', {'state': state, 'error': error})

def create(kind, channel, project, source=None, branding=False, parameters=None, *, snapshot_channel=False):
    job_id = uuid.uuid4().hex
    stamp = now()
    with connect() as db:
        if snapshot_channel:
            # Capture the current revision and enqueue under one write lock: an
            # archive or edit cannot slip between validation and insertion.
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT c.*,r.config FROM channels c JOIN channel_revisions r ON r.channel_id=c.id AND r.revision=c.revision WHERE c.id=?', (channel,)).fetchone()
            if not row:
                raise LookupError('Channel not found')
            if row['archived']:
                raise ValueError('Archived channels cannot accept new productions')
            from backend.channel_registry import normalized_config
            snapshot = normalized_config(channel, json.loads(row['config']))
            snapshot.update(id=channel, revision=row['revision'], schema_version=1)
            if kind == 'new_video' and channel in ('timo', 'colombia_antano') and snapshot.get('generation_format') != 'vertical':
                raise ValueError('Existing channels retain their vertical generation format')
            # A resumed project uses its own immutable snapshot, not the
            # channel's potentially different current strategy or assets.
            if channel != 'timo' and kind == 'new_video':
                from production_strategies import strategy
                capability = strategy(snapshot.get('strategy'))
                if channel != 'colombia_antano' and not capability['available_for_new_channels']:
                    raise ValueError('Production strategy is unavailable')
                if snapshot.get('input_type') not in capability['input_types']:
                    raise ValueError('Input type is incompatible with the production strategy')
                if snapshot.get('generation_format') not in capability['generation_format_ids']:
                    raise ValueError('Generation format is incompatible with the production strategy')
                if capability.get('lora_options') and snapshot.get('i2v_lora') not in capability['lora_options']:
                    raise ValueError('LoRA is incompatible with the production strategy')
                duration = (parameters or {}).get('duration')
                limits = capability['duration_seconds']
                if type(duration) is not int or not limits['min'] <= duration <= limits['max']:
                    raise ValueError('Duration is incompatible with the production strategy')
                if capability['requires_reference_image']:
                    from backend.channel_assets import reference_path
                    from fastapi import HTTPException
                    try: reference_path(snapshot.get('reference_image'))
                    except HTTPException: raise ValueError('A valid reference image is required for image-to-video') from None
            if kind == 'new_video' and any(snapshot.get(key) is not None for key in ('llm_provider', 'llm_model', 'llm_reasoning', 'llm_max_tokens')):
                from llm_provider import ProviderError, load_config, validate_channel_llm
                try: validate_channel_llm(load_config(), snapshot)
                except ProviderError as exc: raise ValueError(str(exc)) from None
            parameters = {**(parameters or {}), 'channel_snapshot': snapshot}
        db.execute('INSERT INTO jobs(id,channel,project,kind,source,branding,state,created_at,updated_at,parameters) VALUES(?,?,?,?,?,?,?,?,?,?)',
                   (job_id, channel, project, kind, source, branding, 'queued', stamp, stamp, json.dumps(parameters) if parameters else None))
    emit(job_id, 'state', {'state': 'queued'})
    return get(job_id)

def cancel(job_id):
    with connect() as db:
        row = db.execute('SELECT state FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row: return None
        state = row['state']
        new = 'cancelled' if state == 'queued' else 'cancellation_requested' if state == 'running' else state
        db.execute('UPDATE jobs SET state=?,updated_at=? WHERE id=?', (new, now(), job_id))
    if new != state: emit(job_id, 'state', {'state': new})
    return get(job_id)

def pid_alive(pid):
    if not pid: return False
    if os.name == 'nt':
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle: return ctypes.windll.kernel32.GetLastError() != 87
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return not ok or code.value == 259
    try: os.kill(pid, 0); return True
    except ProcessLookupError: return False
    except PermissionError: return True

def acknowledge(job_id):
    job = get(job_id)
    if not job or job['state'] != 'interrupted' or pid_alive(job['pid']): return False
    update(job_id, 'failed', 'Interrupted; explicit recovery may be requested')
    return True

class Manager:
    def __init__(self): self.stop = threading.Event()
    def start(self):
        initialize()
        with connect() as db:
            rows = db.execute("SELECT id FROM jobs WHERE state IN ('running','queued','cancellation_requested')").fetchall()
            db.execute("UPDATE jobs SET state='interrupted', updated_at=? WHERE state IN ('running','queued','cancellation_requested')", (now(),))
        for row in rows: emit(row['id'], 'state', {'state': 'interrupted'})
        self.thread = threading.Thread(target=self.run, daemon=True); self.thread.start()
    def run(self):
        while not self.stop.wait(.3):
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                interrupted = db.execute("SELECT pid FROM jobs WHERE state='interrupted' AND pid IS NOT NULL").fetchall()
                row = None if any(pid_alive(x['pid']) for x in interrupted) else db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created_at LIMIT 1").fetchone()
                if row:
                    db.execute("UPDATE jobs SET state='running',updated_at=? WHERE id=? AND state='queued'", (now(), row['id']))
            if not row: continue
            job = dict(row); job_id = job['id']
            emit(job_id, 'state', {'state': 'running'})
            emit(job_id, 'stage', {'stage': job['kind']})
            emit(job_id, 'log', {'message': 'Production entry point started; detailed engine output is kept private.'})
            try:
                # Output is intentionally not forwarded: engine logs may contain secrets.
                proc = subprocess.Popen([sys.executable, '-u', '-m', 'backend.worker', job_id], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                previous = None
                while proc.poll() is None:
                    try:
                        scene_states = [{'id': s.get('id'), 'status': s.get('status')} for s in details(job['channel'], job['project'])['scenes']]
                        if scene_states != previous:
                            emit(job_id, 'scene_progress', {'scenes': scene_states})
                            previous = scene_states
                    except Exception: pass  # Project may not exist yet while the engine creates it.
                    time.sleep(.5)
                code = proc.returncode
                if get(job_id)['state'] in ('cancelled', 'interrupted'):
                    continue
                if code:
                    if get(job_id)['state'] != 'failed':
                        update(job_id, 'failed', 'Production process failed; inspect local engine checkpoints')
                        emit(job_id, 'error', {'message': 'Production process failed; inspect local engine checkpoints'})
                else:
                    for item in artifacts(job['channel'], job['project']): emit(job_id, 'artifact', item)
                    from backend.delivery_events import complete, verify_candidate
                    verified = None
                    if job['kind'] == 'new_video':
                        try: verified = verify_candidate(job)
                        except Exception: pass  # Missing or unverifiable delivery never triggers preparation.
                    if not complete(job, verified) and get(job_id)['state'] == 'cancellation_requested':
                        update(job_id, 'cancelled')
            except Exception:
                update(job_id, 'failed', 'Unable to execute production process')
                emit(job_id, 'error', {'message': 'Unable to execute production process'})
    def close(self): self.stop.set()
