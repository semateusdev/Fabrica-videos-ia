"""Durable, fail-closed state for a single YouTube upload per publication revision.

This module has no network operations. Callers must enforce authorization,
media verification and pause policy before transitioning into a request state.
"""
import json
import re
import uuid
from backend import credential_vault
from backend.events import now
from backend.persistence import connect
from backend.publishing_adapters import UploadProgress
from backend.youtube_adapter import YouTubeMetadata, _session_url


class AttemptConflict(ValueError):
    pass


def initialize():
    from backend.publishing import initialize as publishing_initialize
    publishing_initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS youtube_upload_attempts (
          id TEXT PRIMARY KEY, publication_id TEXT NOT NULL UNIQUE, account_id TEXT NOT NULL,
          artifact_hash TEXT NOT NULL, metadata_revision INTEGER NOT NULL,
          metadata_snapshot TEXT NOT NULL, total_bytes INTEGER NOT NULL CHECK(total_bytes > 0),
          offset INTEGER NOT NULL DEFAULT 0 CHECK(offset >= 0 AND offset <= total_bytes),
          session_cipher BLOB, remote_id TEXT, state TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error_code TEXT)''')
        columns={row['name'] for row in db.execute('PRAGMA table_info(youtube_upload_attempts)')}
        for name in ('public_url','last_reconciled_at'):
            if name not in columns: db.execute(f'ALTER TABLE youtube_upload_attempts ADD COLUMN {name} TEXT')
        db.execute('''CREATE TABLE IF NOT EXISTS youtube_upload_attempt_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL,
          from_state TEXT, to_state TEXT NOT NULL, error_code TEXT, occurred_at TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS publication_metric_observations (
          publication_id TEXT NOT NULL,platform TEXT NOT NULL,account_id TEXT NOT NULL,
          remote_id TEXT NOT NULL,metric TEXT NOT NULL,definition TEXT NOT NULL,
          value INTEGER NOT NULL CHECK(value>=0),measured_at TEXT NOT NULL,
          PRIMARY KEY(publication_id,metric,measured_at))''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS youtube_attempt_created AFTER INSERT ON youtube_upload_attempts
          BEGIN INSERT INTO youtube_upload_attempt_events(attempt_id,from_state,to_state,error_code,occurred_at)
          VALUES(NEW.id,NULL,NEW.state,NEW.error_code,NEW.updated_at); END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS youtube_attempt_transition AFTER UPDATE OF state ON youtube_upload_attempts
          WHEN OLD.state != NEW.state BEGIN INSERT INTO youtube_upload_attempt_events(attempt_id,from_state,to_state,error_code,occurred_at)
          VALUES(NEW.id,OLD.state,NEW.state,NEW.error_code,NEW.updated_at); END''')


def reserve(publication_id, account_id, artifact_hash, metadata_revision, metadata_snapshot, total_bytes, *,
            confirmed=False, expected_configuration_revision=None, automatic_channel=None):
    """Reserve once; caller must verify consent and all platform/channel policy."""
    if (not account_id or not re.fullmatch(r'[a-f0-9]{64}', artifact_hash)
            or type(total_bytes) is not int or not 0 < total_bytes <= 256 * 1024**3):
        raise AttemptConflict('Invalid upload reservation')
    try: approved = YouTubeMetadata.model_validate(metadata_snapshot)
    except ValueError: raise AttemptConflict('Invalid approved metadata') from None
    initialize()
    if confirmed:
        from backend import publishing_policy
        publishing_policy.initialize()
    stamp = now(); ident = uuid.uuid4().hex
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        publication = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        if (not publication or publication['platform'] != 'youtube' or publication['account_id'] != account_id
                or publication['artifact_hash'] != artifact_hash or publication['metadata_revision'] != metadata_revision
                or publication['state'] not in ('awaiting_authorization','awaiting_user_approval')):
            raise AttemptConflict('Publication changed or cannot be reserved')
        if confirmed and (publication['configuration_revision'] != expected_configuration_revision
                          or publication['analysis_state'] in ('pending','running')):
            raise AttemptConflict('Configuration or metadata analysis changed')
        if automatic_channel is not None:
            authorization=db.execute('''SELECT * FROM youtube_auto_authorizations WHERE channel_id=?
                AND configuration_revision=? AND account_id=?''',(automatic_channel,expected_configuration_revision,account_id)).fetchone()
            if not confirmed or publication['channel_id']!=automatic_channel or not authorization:
                raise AttemptConflict('Automatic channel authorization changed')
        stored = json.loads(publication['metadata'] or '{}')
        tags = stored.get('hashtags', [])
        if (not isinstance(tags, list) or any(not isinstance(tag, str) or not tag.startswith('#') for tag in tags)
                or approved.title != stored.get('title') or approved.description != stored.get('description')
                or approved.tags != [tag[1:] for tag in tags]):
            raise AttemptConflict('Approved metadata does not match the publication')
        if db.execute('SELECT 1 FROM youtube_upload_attempts WHERE publication_id=?', (publication_id,)).fetchone():
            raise AttemptConflict('An upload attempt already exists for this revision')
        db.execute('''INSERT INTO youtube_upload_attempts
          (id,publication_id,account_id,artifact_hash,metadata_revision,metadata_snapshot,total_bytes,state,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,'reserved',?,?)''',
          (ident,publication_id,account_id,artifact_hash,metadata_revision,approved.model_dump_json(),total_bytes,stamp,stamp))
        if confirmed:
            db.execute('''INSERT INTO youtube_upload_approvals VALUES(?,?,?,?,?,?,?,?)''',
                (ident,publication_id,account_id,artifact_hash,metadata_revision,expected_configuration_revision,
                 publishing_policy.fingerprint(approved.model_dump(mode='json')),stamp))
        if automatic_channel is not None:
            db.execute('INSERT INTO youtube_auto_attempts VALUES(?,?,?,?)',
                       (ident,automatic_channel,expected_configuration_revision,account_id))
    return get(ident)


def get(attempt_id):
    initialize()
    with connect() as db:
        row = db.execute('''SELECT id,publication_id,account_id,artifact_hash,metadata_revision,total_bytes,offset,
            remote_id,state,created_at,updated_at,error_code,public_url,last_reconciled_at,metadata_snapshot FROM youtube_upload_attempts WHERE id=?''', (attempt_id,)).fetchone()
    if not row: return None
    result=dict(row)
    result['native_publish_at']=json.loads(result.pop('metadata_snapshot')).get('publish_at')
    return result


def for_publication(publication_id):
    initialize()
    with connect() as db:
        row = db.execute('SELECT id FROM youtube_upload_attempts WHERE publication_id=?', (publication_id,)).fetchone()
    return get(row['id']) if row else None


def history(attempt_id):
    initialize()
    with connect() as db:
        return [dict(row) for row in db.execute('''SELECT from_state,to_state,error_code,occurred_at
            FROM youtube_upload_attempt_events WHERE attempt_id=? ORDER BY id''', (attempt_id,))]


def _transition(attempt_id, source, target, error=None):
    initialize()
    with connect() as db:
        changed = db.execute('UPDATE youtube_upload_attempts SET state=?,updated_at=?,error_code=? WHERE id=? AND state=?',
                             (target,now(),error,attempt_id,source)).rowcount
    if not changed: raise AttemptConflict('Upload state changed')
    return get(attempt_id)


def begin_session(attempt_id):
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('''SELECT a.*,p.state AS publication_state,p.account_id AS destination,
            p.artifact_hash AS current_hash,p.metadata_revision AS current_revision
            FROM youtube_upload_attempts a JOIN publications p ON p.id=a.publication_id
            WHERE a.id=? AND a.state='reserved' ''', (attempt_id,)).fetchone()
        if (not row or row['publication_state'] not in ('awaiting_authorization','awaiting_user_approval')
                or row['destination'] != row['account_id'] or row['current_hash'] != row['artifact_hash']
                or row['current_revision'] != row['metadata_revision']):
            raise AttemptConflict('Publication changed before upload')
        db.execute("UPDATE youtube_upload_attempts SET state='starting',updated_at=? WHERE id=?", (now(),attempt_id))
        db.execute("UPDATE publications SET state='uploading',updated_at=? WHERE id=?", (now(),row['publication_id']))
    return get(attempt_id)
def begin_chunk(attempt_id):
    initialize()
    with connect() as db:
        changed = db.execute("""UPDATE youtube_upload_attempts SET state='sending',updated_at=?
            WHERE id=? AND state='session_ready' AND session_cipher IS NOT NULL AND offset < total_bytes""", (now(),attempt_id)).rowcount
    if not changed: raise AttemptConflict('Upload is not ready for a chunk')
    return get(attempt_id)


def begin_reconciliation(attempt_id):
    initialize()
    with connect() as db:
        changed = db.execute("""UPDATE youtube_upload_attempts SET state='reconciling',updated_at=?
            WHERE id=? AND state='outcome_unknown' AND session_cipher IS NOT NULL""", (now(),attempt_id)).rowcount
    if not changed: raise AttemptConflict('No session is available for reconciliation')
    return get(attempt_id)


def mark_unknown(attempt_id, source):
    if source not in ('starting','sending','reconciling'): raise AttemptConflict('Invalid uncertain state')
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT publication_id FROM youtube_upload_attempts WHERE id=? AND state=?', (attempt_id,source)).fetchone()
        if not row: raise AttemptConflict('Upload state changed')
        db.execute("UPDATE youtube_upload_attempts SET state='outcome_unknown',updated_at=?,error_code='remote_outcome_unconfirmed' WHERE id=?", (now(),attempt_id))
        db.execute("UPDATE publications SET state='outcome_unknown',updated_at=? WHERE id=?", (now(),row['publication_id']))
    return get(attempt_id)


def save_session(attempt_id, session_url):
    """Encrypt the resumable URL; never expose it in API-facing records."""
    _session_url(session_url)
    cipher = credential_vault.protect(session_url)
    initialize()
    with connect() as db:
        changed = db.execute('''UPDATE youtube_upload_attempts SET session_cipher=?,state='session_ready',updated_at=?,error_code=NULL
            WHERE id=? AND state='starting' AND session_cipher IS NULL''', (cipher,now(),attempt_id)).rowcount
    if not changed: raise AttemptConflict('Upload state changed')
    return get(attempt_id)


def private_session(attempt_id):
    """Internal secret accessor; never include this value in logs or API output."""
    initialize()
    with connect() as db:
        row = db.execute('SELECT session_cipher FROM youtube_upload_attempts WHERE id=?', (attempt_id,)).fetchone()
    if not row or not row['session_cipher']: raise AttemptConflict('No resumable session is available')
    return _session_url(credential_vault.unprotect(row['session_cipher']))


def record_progress(attempt_id, progress: UploadProgress, source):
    if source not in ('sending','reconciling'): raise AttemptConflict('Invalid progress transition')
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM youtube_upload_attempts WHERE id=? AND state=?', (attempt_id,source)).fetchone()
        if not row: raise AttemptConflict('Upload state changed')
        if progress.state == 'incomplete':
            offset = progress.next_offset
            if type(offset) is not int or offset < row['offset'] or offset >= row['total_bytes']:
                raise AttemptConflict('Invalid acknowledged upload offset')
            db.execute("UPDATE youtube_upload_attempts SET offset=?,state='session_ready',updated_at=?,error_code=NULL WHERE id=?", (offset,now(),attempt_id))
            db.execute("UPDATE publications SET state='uploading',updated_at=? WHERE id=?", (now(),row['publication_id']))
        elif progress.state == 'processing' and isinstance(progress.remote_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',progress.remote_id):
            db.execute("UPDATE youtube_upload_attempts SET offset=total_bytes,remote_id=?,state='processing',updated_at=?,error_code=NULL WHERE id=?", (progress.remote_id,now(),attempt_id))
            db.execute("UPDATE publications SET state='processing',updated_at=? WHERE id=?", (now(),row['publication_id']))
        else:
            raise AttemptConflict('Invalid upload progress')
    return get(attempt_id)


def record_publication_status(attempt_id, result):
    allowed=('processing','scheduled_remote','uploaded_private','uploaded_unlisted','published','failed')
    if not isinstance(result,dict) or result.get('state') not in allowed: raise AttemptConflict('Invalid publication status')
    initialize()
    from backend import notifications
    notifications.initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT * FROM youtube_upload_attempts WHERE id=?
            AND state IN ('processing','scheduled_remote','uploaded_private','uploaded_unlisted')''',(attempt_id,)).fetchone()
        if not row or result.get('remote_id')!=row['remote_id']: raise AttemptConflict('Publication identity changed')
        remote_scheduled_at=None
        if result['state']=='scheduled_remote':
            from datetime import datetime, timezone
            try:
                approved=datetime.fromisoformat(json.loads(row['metadata_snapshot'])['publish_at'].replace('Z','+00:00'))
                observed=datetime.fromisoformat(result['publish_at'].replace('Z','+00:00'))
                if approved.utcoffset() is None or observed.utcoffset() is None or approved != observed: raise ValueError()
                remote_scheduled_at=observed.astimezone(timezone.utc).isoformat()
            except (TypeError,ValueError,KeyError,AttributeError):
                result={**result,'state':'manual_action_required'}
        url='https://www.youtube.com/watch?v='+row['remote_id'] if result['state']=='published' else None
        db.execute('''UPDATE youtube_upload_attempts SET state=?,public_url=?,last_reconciled_at=?,updated_at=? WHERE id=?''',
                   (result['state'],url,now(),now(),attempt_id))
        published_at=result.get('published_at') if result['state']=='published' else None
        if published_at:
            from datetime import datetime, timezone
            try:
                instant=datetime.fromisoformat(published_at.replace('Z','+00:00'))
                published_at=instant.astimezone(timezone.utc).isoformat() if instant.utcoffset() is not None else None
            except (TypeError, ValueError, AttributeError): published_at=None
        db.execute('UPDATE publications SET state=?,updated_at=?,remote_id=?,public_url=?,published_at=?,remote_scheduled_at=? WHERE id=?',
                   (result['state'],now(),row['remote_id'],url,published_at,remote_scheduled_at,row['publication_id']))
        if result['state']=='published':
            definitions={'viewCount':'youtube.videos.statistics.viewCount',
                         'likeCount':'youtube.videos.statistics.likeCount',
                         'commentCount':'youtube.videos.statistics.commentCount'}
            metrics=result.get('metrics')
            consent=db.execute('SELECT enabled FROM youtube_metrics_consent WHERE account_id=?',(row['account_id'],)).fetchone()
            if consent and consent['enabled'] and isinstance(metrics,dict):
                measured=now()
                for key,definition in definitions.items():
                    value=metrics.get(key)
                    if type(value) is int and 0<=value<=2**63-1:
                        db.execute('''INSERT OR IGNORE INTO publication_metric_observations
                            VALUES(?,?,?,?,?,?,?,?)''',(row['publication_id'],'youtube',row['account_id'],
                            row['remote_id'],key,definition,value,measured))
            when=f' Fecha informada por YouTube: {published_at}.' if published_at else ''
            notifications.add_publication_event(db,row['publication_id'],'published',
                f'Publicación confirmada.{when} {url}',f'published:{attempt_id}')
        elif result['state']=='failed':
            notifications.add_publication_event(db,row['publication_id'],'failed',
                'YouTube informó que el video falló o fue rechazado. Revisa YouTube Studio.',f'failed:{attempt_id}')
        elif result['state']=='scheduled_remote':
            notifications.add_publication_event(db,row['publication_id'],'scheduled_remote',
                f'YouTube confirmó la programación para {remote_scheduled_at} UTC.',f'remote-scheduled:{attempt_id}')
        elif result['state']=='manual_action_required':
            notifications.add_publication_event(db,row['publication_id'],'manual_action_required',
                'La hora programada por YouTube no coincide con la aprobada; revisa YouTube Studio.',f'remote-schedule-mismatch:{attempt_id}')
    return get(attempt_id)


def recover():
    """An interrupted request is uncertain and is never automatically replayed."""
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""UPDATE publications SET state='outcome_unknown',updated_at=? WHERE state='uploading' AND id IN
            (SELECT publication_id FROM youtube_upload_attempts WHERE state IN ('starting','sending','reconciling'))""", (now(),))
        db.execute("""UPDATE youtube_upload_attempts SET state='outcome_unknown',
            error_code='interrupted_request',updated_at=? WHERE state IN ('starting','sending','reconciling')""", (now(),))
