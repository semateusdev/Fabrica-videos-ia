"""Record the exact new-production delivery and its verified completion event."""
import hashlib
import json
import math
import subprocess
from pathlib import Path

from backend.adapters.projects import project_path
from backend.events import now
from backend.persistence import connect


def capture_candidate(job, artifact):
    """A candidate is evidence of a returned delivery, never authorization to publish."""
    if job['kind'] not in ('new_video', 'version') or artifact is None:
        return
    project = project_path(job['channel'], job['project'])
    resolved = Path(artifact).resolve(strict=True)
    if not resolved.is_relative_to(project) or resolved.suffix.lower() != '.mp4':
        raise ValueError('Invalid delivery path')
    with connect() as db:
        db.execute('INSERT OR REPLACE INTO delivery_candidates VALUES (?,?)',
                   (job['id'], resolved.relative_to(project).as_posix()))


def verify_candidate(job):
    """Validate the exact returned artifact, manifest, hash, streams and decode."""
    from audio_production import probe
    from media_tools import resolve_media_tool
    with connect() as db:
        row = db.execute('SELECT relative_path FROM delivery_candidates WHERE job_id=?', (job['id'],)).fetchone()
    if not row:
        raise ValueError('No final delivery was recorded')
    project = project_path(job['channel'], job['project'])
    path = (project / row['relative_path']).resolve(strict=True)
    if not path.is_relative_to(project) or path.suffix.lower() != '.mp4':
        raise ValueError('Invalid delivery path')
    if path.parent == project / 'postproduction':
        manifest = path.with_suffix('.json')
        digest_key = 'sha256'
    elif path.parent == project / 'final':
        manifest = path.with_suffix('.audio.json')
        digest_key = 'final_sha256'
    else:
        raise ValueError('Delivery is not a final export')
    if not manifest.resolve(strict=True).is_relative_to(project):
        raise ValueError('Invalid manifest path')
    record = json.loads(manifest.read_text(encoding='utf-8'))
    if record.get('decode') != 'passed':
        raise ValueError('Delivery checkpoint is incomplete')
    if digest_key == 'sha256' and record.get('fingerprint', {}).get('channel') != job['channel']:
        raise ValueError('Delivery channel mismatch')
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    value = digest.hexdigest()
    if value != record.get(digest_key):
        raise ValueError('Delivery checksum mismatch')
    info = probe(path)
    streams = info.get('streams', [])
    duration = float(info.get('format', {}).get('duration', 0))
    if not math.isfinite(duration) or duration <= 0 or not {'video', 'audio'} <= {s.get('codec_type') for s in streams}:
        raise ValueError('Delivery has invalid media streams')
    subprocess.run([resolve_media_tool('ffmpeg'), '-nostdin', '-v', 'error', '-i', str(path),
                    '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'],
                   check=True, capture_output=True, timeout=600)
    return row['relative_path'], value


def complete(job, verified=None):
    """Atomically complete the job, notify once and enqueue a verified delivery."""
    from backend import notifications
    notifications.initialize()
    stamp = now()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        changed = db.execute("UPDATE jobs SET state='completed',updated_at=?,error=NULL,pid=NULL WHERE id=? AND state='running'", (stamp, job['id'])).rowcount
        if not changed:
            return False
        db.execute('INSERT INTO events(job_id,type,data,created_at) VALUES(?,?,?,?)',
                   (job['id'], 'state', json.dumps({'state': 'completed', 'error': None}), stamp))
        notifications.add_job_completion(db, job, verified=verified)
        if job['kind'] in ('new_video', 'version') and verified:
            db.execute('INSERT OR IGNORE INTO production_delivery_outbox(job_id,channel,project,artifact_path,artifact_hash,created_at) VALUES(?,?,?,?,?,?)',
                       (job['id'], job['channel'], job['project'], verified[0], verified[1], stamp))
        elif job['kind'] in ('new_video', 'version'):
            db.execute('INSERT INTO events(job_id,type,data,created_at) VALUES(?,?,?,?)',
                       (job['id'], 'publication_preparation_unavailable', '{}', stamp))
    return True
