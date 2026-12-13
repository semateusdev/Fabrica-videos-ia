import json
import os
import sqlite3
import subprocess
import threading
import time
import uuid
import sys
from datetime import datetime, timedelta, timezone
from backend.adapters.projects import artifacts, details
from backend.config import PROJECTS, ROOT
from backend.events import emit, now
from backend.persistence import connect, initialize


def _notify(function, *args, **kwargs):
    """Milestones must never turn a successful production step into a failure."""
    try:
        from backend import notifications
        return function(notifications, *args, **kwargs)
    except Exception:
        return False

def get(job_id):
    with connect() as db:
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    return dict(row) if row else None

def update(job_id, state, error=None, pid=None):
    previous = get(job_id)
    with connect() as db:
        db.execute('UPDATE jobs SET state=?,updated_at=?,error=?,pid=? WHERE id=?', (state, now(), error, pid, job_id))
    emit(job_id, 'state', {'state': state, 'error': error})
    if state == 'failed' and (not previous or previous['state'] != 'failed'):
        _notify(lambda notifications: notifications.add_job_failure(get(job_id), error))

def create(kind, channel, project, source=None, branding=False, parameters=None, *, snapshot_channel=False, stored_snapshot=None):
    job_id = uuid.uuid4().hex
    stamp = now()
    if snapshot_channel and stored_snapshot is not None:
        raise ValueError('Choose a current or stored channel snapshot, not both')
    with connect() as db:
        if stored_snapshot is not None:
            # Recovery keeps the exact snapshot approved when the original job
            # was created, even if the channel changed or was archived since.
            from backend.channel_registry import initialize as initialize_channels
            initialize_channels()
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id FROM channels WHERE id=?', (channel,)).fetchone()
            if not row:
                raise LookupError('Channel not found')
            if not isinstance(stored_snapshot, dict) or stored_snapshot.get('id') != channel:
                raise ValueError('Invalid stored channel snapshot')
            parameters = {**(parameters or {}), 'channel_snapshot': stored_snapshot}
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
    job = get(job_id)
    _notify(lambda notifications: notifications.add_job_queued(job))
    return job

def cancel(job_id):
    with connect() as db:
        row = db.execute('SELECT state FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row: return None
        state = row['state']
        new = 'cancelled' if state == 'queued' else 'cancellation_requested' if state == 'running' else state
        db.execute('UPDATE jobs SET state=?,updated_at=? WHERE id=?', (new, now(), job_id))
    if new != state: emit(job_id, 'state', {'state': new})
    job = get(job_id)
    if new != state:
        _notify(lambda notifications: notifications.add_job_cancelled(job, requested=new == 'cancellation_requested'))
    return job


def _scene_snapshot(job):
    try:
        return details(job['channel'], job['project'])['scenes']
    except Exception:
        return []


def _scene_signature(scenes):
    return [{'id': scene.get('id'), 'status': scene.get('status')} for scene in scenes]


def _notify_scene_completions(job, scenes, previous):
    previous_status = {str(scene.get('id')): scene.get('status') for scene in previous or []}
    total = len(scenes)
    for scene in scenes:
        scene_id = scene.get('id')
        if scene.get('status') == 'completed' and previous_status.get(str(scene_id)) != 'completed':
            _notify(lambda notifications: notifications.add_scene_completed(job, scene_id, total))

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
        interrupted, adopted = [], []
        with connect() as db:
            rows = db.execute("SELECT id,state,pid FROM jobs WHERE state IN ('running','cancellation_requested','interrupted')").fetchall()
            for row in rows:
                alive = bool(row['pid']) and pid_alive(row['pid']) and row['state'] in ('running','cancellation_requested','interrupted')
                if alive:
                    # A worker launched by a previous backend may still be
                    # producing. Adopt it instead of declaring a false interruption.
                    if row['state'] == 'interrupted':
                        db.execute("UPDATE jobs SET state='running',updated_at=? WHERE id=?", (now(), row['id']))
                        adopted.append(row['id'])
                    continue
                if row['state'] in ('running','cancellation_requested'):
                    db.execute("UPDATE jobs SET state='interrupted',updated_at=? WHERE id=?", (now(), row['id']))
                    interrupted.append(row['id'])
        for job_id in adopted:
            emit(job_id, 'state', {'state': 'running'})
        for job_id in interrupted:
            emit(job_id, 'state', {'state': 'interrupted'})
            _notify(lambda notifications, job_id=job_id: notifications.add_job_interrupted(get(job_id)))
        self._auto_recover_orphans()
        self.thread = threading.Thread(target=self.run, daemon=True); self.thread.start()

    def _auto_recover_orphans(self):
        """Requeue at most once a new video that died before creating its project.

        Project creation is the first production step, so an absent project
        directory proves no LLM, ComfyUI or paid request was started. Jobs with
        an existing project are never replayed automatically.
        """
        with connect() as db:
            rows = db.execute(
                "SELECT id,channel,project,state,error,parameters,created_at,updated_at FROM jobs "
                "WHERE kind='new_video' AND state IN ('failed','interrupted') ORDER BY created_at").fetchall()
        cutoff = timedelta(hours=2)
        age_limit = timedelta(days=2)
        for row in rows:
            try:
                current = datetime.now(timezone.utc)
                recent = (current - datetime.fromisoformat(row['updated_at']) <= cutoff and
                          current - datetime.fromisoformat(row['created_at']) <= age_limit)
            except (TypeError, ValueError):
                recent = False
            if not recent:
                continue
            try:
                parameters = json.loads(row['parameters'] or '{}')
            except (TypeError, ValueError):
                continue
            if not isinstance(parameters, dict):
                continue
            interrupted_without_work = row['state'] == 'interrupted' and not (row['error'] or '').strip()
            if row['state'] == 'failed':
                if parameters.get('auto_recovery_attempted'):
                    continue
                marker = parameters.get('auto_recovery')
                if isinstance(marker, dict) and marker.get('attempt'):
                    continue
                if 'Interrupted' not in (row['error'] or ''):
                    continue
            elif not interrupted_without_work:
                continue
            text, scenes, duration = parameters.get('text'), parameters.get('scenes'), parameters.get('duration')
            snapshot = parameters.get('channel_snapshot')
            if not (isinstance(text, str) and text.strip() and type(scenes) is int and 1 <= scenes <= 20
                    and type(duration) is int and 1 <= duration <= 60 and isinstance(snapshot, dict)):
                continue
            if (PROJECTS / row['channel'] / row['project']).exists():
                continue
            if row['state'] == 'interrupted':
                # Release the active-project uniqueness slot before enqueueing
                # the replacement. Nothing ran, so no remote result is replayed.
                with connect() as db:
                    db.execute("UPDATE jobs SET state='failed',error=?,updated_at=? WHERE id=? AND state='interrupted'",
                               ('Interrupted; explicit recovery may be requested', now(), row['id']))
                emit(row['id'], 'state', {'state': 'failed', 'error': 'Interrupted; explicit recovery may be requested'})
            try:
                create('new_video', row['channel'], row['project'],
                       parameters={'text': text.strip(), 'scenes': scenes, 'duration': duration,
                                   'auto_recovery': {'source_job': row['id'], 'attempt': 1}},
                       stored_snapshot=snapshot)
            except (LookupError, ValueError, OSError, sqlite3.Error):
                continue
            with connect() as db:
                db.execute('UPDATE jobs SET parameters=?,updated_at=? WHERE id=?',
                           (json.dumps({**parameters, 'auto_recovery_attempted': True}), now(), row['id']))

    def _live_job(self):
        with connect() as db:
            rows = db.execute("SELECT * FROM jobs WHERE state IN ('running','cancellation_requested') AND pid IS NOT NULL ORDER BY created_at").fetchall()
        for row in rows:
            if pid_alive(row['pid']):
                return dict(row)
        return None

    def _monitor_adopted(self, job):
        while not self.stop.wait(1):
            current = get(job['id'])
            if not current or current['state'] not in ('running','cancellation_requested'):
                return
            if not pid_alive(job['pid']):
                break
        current = get(job['id'])
        if not current:
            return
        if current['state'] == 'cancellation_requested':
            update(job['id'], 'cancelled')
            return
        if current['state'] != 'running':
            return
        for item in artifacts(current['channel'], current['project']):
            emit(job['id'], 'artifact', item)
        from backend.delivery_events import complete, verify_candidate
        verified = None
        if current['kind'] in ('new_video', 'version'):
            try:
                verified = verify_candidate(current)
            except Exception:
                verified = None
            if verified is None:
                message = 'Production process ended without a verifiable final delivery; inspect local checkpoints'
                update(job['id'], 'failed', message)
                emit(job['id'], 'error', {'message': message})
                return
        complete(current, verified)
    def run(self):
        while not self.stop.wait(.3):
            adopted = self._live_job()
            if adopted:
                self._monitor_adopted(adopted)
                continue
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
            _notify(lambda notifications: notifications.add_job_started(get(job_id)))
            try:
                # Output is intentionally not forwarded: engine logs may contain secrets.
                proc = subprocess.Popen([sys.executable, '-u', '-m', 'backend.worker', job_id], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                previous_scenes = _scene_snapshot(job)
                previous = _scene_signature(previous_scenes)
                while proc.poll() is None:
                    current_scenes = _scene_snapshot(job)
                    scene_states = _scene_signature(current_scenes)
                    if scene_states != previous:
                        emit(job_id, 'scene_progress', {'scenes': scene_states})
                        _notify_scene_completions(job, current_scenes, previous_scenes)
                        previous_scenes, previous = current_scenes, scene_states
                    time.sleep(.5)
                current_scenes = _scene_snapshot(job)
                scene_states = _scene_signature(current_scenes)
                if scene_states != previous:
                    emit(job_id, 'scene_progress', {'scenes': scene_states})
                    _notify_scene_completions(job, current_scenes, previous_scenes)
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
                    if job['kind'] in ('new_video', 'version'):
                        try: verified = verify_candidate(job)
                        except Exception: pass  # Missing or unverifiable delivery never triggers preparation.
                    if not complete(job, verified) and get(job_id)['state'] == 'cancellation_requested':
                        update(job_id, 'cancelled')
            except Exception:
                update(job_id, 'failed', 'Unable to execute production process')
                emit(job_id, 'error', {'message': 'Unable to execute production process'})
    def close(self): self.stop.set()
