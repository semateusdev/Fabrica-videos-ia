"""Execute a durable YouTube attempt only after a caller-supplied policy guard.

The explicit manual API supplies a guard that verifies consent, account scopes,
destination, pauses and policy before each remote operation.
"""
import json
from backend import youtube_upload_state as attempts
from backend.adapters.projects import media_path, project_path
from backend.persistence import connect
from backend.publishing_media import digest_file
from backend.youtube_adapter import YouTubeAdapter, YouTubeMetadata
from backend.publishing_adapters import PublishingError
from backend.publishing_policy import serialize_operation

CHUNK_SIZE = 8 * 1024 * 1024


def _snapshot(attempt_id):
    attempts.initialize()
    with connect() as db:
        row = db.execute('''SELECT a.*,p.channel_id,p.project_id,p.artifact_path FROM youtube_upload_attempts a
            JOIN publications p ON p.id=a.publication_id WHERE a.id=?''', (attempt_id,)).fetchone()
    if not row: raise attempts.AttemptConflict('Upload attempt not found')
    return dict(row)


def _verified_path(row):
    path = media_path(project_path(row['channel_id'],row['project_id']),row['artifact_path'])
    if path.stat().st_size != row['total_bytes'] or digest_file(path) != row['artifact_hash']:
        raise PublishingError('Artifact integrity verification failed')
    return path


def _guard(guard, row, phase):
    if not callable(guard): raise PublishingError('Publishing policy guard is required')
    token = guard({key:row[key] for key in ('id','publication_id','channel_id','project_id','account_id','artifact_hash','metadata_revision','state')},phase)
    if not isinstance(token,str) or not token: raise PublishingError('Publishing authorization unavailable')
    return token


@serialize_operation
def start(attempt_id, guard, adapter=None):
    row = _snapshot(attempt_id); token = _guard(guard,row,'start')
    _verified_path(row)
    metadata = YouTubeMetadata.model_validate_json(row['metadata_snapshot']).model_dump()
    attempts.begin_session(attempt_id)
    try:
        session = (adapter or YouTubeAdapter()).start_upload(token,row['account_id'],row['total_bytes'],metadata)
        return attempts.save_session(attempt_id,session)
    except Exception:
        attempts.mark_unknown(attempt_id,'starting')
        raise PublishingError('YouTube session outcome requires review') from None


@serialize_operation
def send_next(attempt_id, guard, adapter=None):
    row = _snapshot(attempt_id); token = _guard(guard,row,'upload')
    path = _verified_path(row); session = attempts.private_session(attempt_id)
    attempts.begin_chunk(attempt_id)
    try:
        with path.open('rb') as source:
            source.seek(row['offset']); data = source.read(min(CHUNK_SIZE,row['total_bytes']-row['offset']))
        progress = (adapter or YouTubeAdapter()).upload_chunk(token,session,row['account_id'],data,row['offset'],row['total_bytes'])
        return attempts.record_progress(attempt_id,progress,'sending')
    except Exception:
        attempts.mark_unknown(attempt_id,'sending')
        raise PublishingError('YouTube upload outcome requires reconciliation') from None


@serialize_operation
def reconcile(attempt_id, guard, adapter=None):
    row = _snapshot(attempt_id); token = _guard(guard,row,'reconcile')
    session = attempts.private_session(attempt_id)
    attempts.begin_reconciliation(attempt_id)
    try:
        progress = (adapter or YouTubeAdapter()).reconcile_upload(token,session,row['account_id'],row['total_bytes'])
        return attempts.record_progress(attempt_id,progress,'reconciling')
    except Exception:
        attempts.mark_unknown(attempt_id,'reconciling')
        raise PublishingError('YouTube upload status remains uncertain') from None


@serialize_operation
def check_publication(attempt_id, guard, adapter=None):
    row = _snapshot(attempt_id); token = _guard(guard,row,'status')
    if not row['remote_id']: raise PublishingError('YouTube video identifier is unavailable')
    with connect() as db:
        consent=db.execute('SELECT enabled FROM youtube_metrics_consent WHERE account_id=?',(row['account_id'],)).fetchone()
    result = (adapter or YouTubeAdapter()).reconcile_publication(token,row['account_id'],row['remote_id'],include_statistics=bool(consent and consent['enabled']))
    return attempts.record_publication_status(attempt_id,result)
